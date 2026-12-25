from __future__ import annotations

import threading
import time
from collections.abc import Generator
from datetime import UTC, datetime
from itertools import chain
from pathlib import Path
from typing import Any

from filelock import FileLock
from sqlalchemy import Engine, create_engine, event, inspect, select, text
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session, sessionmaker

from .config import Settings
from .errors import ScopeWriteFenceError
from .orm import Base, DeviceSetting


def utcnow() -> datetime:
    """Return naive UTC, which is lossless across SQLite and PostgreSQL DateTime."""

    return datetime.now(UTC).replace(tzinfo=None)


def iso_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC).isoformat().replace("+00:00", "Z")


_database_write_locks: dict[str, threading.RLock] = {}
_database_write_locks_guard = threading.Lock()


def database_write_lock(engine: Engine) -> threading.RLock:
    """Return a process-local serializer for short database write transactions."""

    if engine.dialect.name == "sqlite":
        raw = engine.url.database
        key = f"sqlite:{Path(raw).resolve()}" if raw and raw != ":memory:" else "sqlite:memory"
    else:
        key = engine.url.render_as_string(hide_password=True)
    with _database_write_locks_guard:
        return _database_write_locks.setdefault(key, threading.RLock())


def lock_writable_scope(session: Session, scope_id: str) -> DeviceSetting | None:
    """Acquire the scope fence before a scoped write transaction."""

    if session.info.get("skip_scope_fence"):
        return session.get(DeviceSetting, scope_id)
    for pending in session.new:
        if isinstance(pending, DeviceSetting) and pending.device_id == scope_id:
            return pending
    with session.no_autoflush:
        row = session.execute(
            select(DeviceSetting.device_id, DeviceSetting.cleared_at)
            .where(DeviceSetting.device_id == scope_id)
            .with_for_update(read=True)
        ).first()
    if row is not None and row.cleared_at is not None:
        raise ScopeWriteFenceError(scope_id)
    return session.get(DeviceSetting, scope_id) if row is not None else None


def _touched_scope_ids(session: Session) -> set[str]:
    scopes: set[str] = set()
    for obj in chain(session.new, session.dirty, session.deleted):
        table = str(getattr(obj, "__tablename__", ""))
        for attribute in ("device_id", "owner_key"):
            value = getattr(obj, attribute, None)
            if value and str(value) not in {"__global__"} and not str(value).startswith("admin:"):
                scopes.add(str(value))
        if table == "idempotency_keys":
            value = getattr(obj, "session_id", None)
            if value and str(value) not in {"__global__"} and not str(value).startswith("admin:"):
                scopes.add(str(value))
    return scopes


@event.listens_for(Session, "before_flush")
def _enforce_scope_delete_fence(session: Session, _flush_context: Any, _instances: Any) -> None:
    if session.info.get("skip_scope_fence"):
        return
    scopes = _touched_scope_ids(session)
    if not scopes:
        return
    with session.no_autoflush:
        rows = list(
            session.execute(
                select(DeviceSetting.device_id, DeviceSetting.cleared_at)
                .where(DeviceSetting.device_id.in_(sorted(scopes)))
                .order_by(DeviceSetting.device_id)
                .with_for_update(read=True)
            ).all()
        )
    for scope_id, cleared_at in rows:
        if cleared_at is not None:
            raise ScopeWriteFenceError(scope_id)


def build_engine(settings: Settings) -> Engine:
    url = settings.database_url or "sqlite:///./data/travel.db"
    connect_args: dict[str, Any] = {}
    if url.startswith("sqlite"):
        connect_args = {"check_same_thread": False, "timeout": 30}
        if url.startswith("sqlite:///") and not url.startswith("sqlite:///:memory:"):
            raw_path = url.removeprefix("sqlite:///")
            path = Path(raw_path)
            if not path.is_absolute():
                path = Path.cwd() / path
            path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        url,
        future=True,
        pool_pre_ping=True,
        connect_args=connect_args,
    )
    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.close()

    return engine


class Database:
    _process_locks: dict[str, threading.RLock] = {}
    _process_locks_guard = threading.Lock()

    def __init__(self, settings: Settings):
        self.settings = settings
        self.sqlite_path = self._resolve_sqlite_path(settings.database_url)
        self.engine = build_engine(settings)
        self.SessionLocal = sessionmaker(
            bind=self.engine,
            class_=Session,
            expire_on_commit=False,
            autoflush=False,
            future=True,
        )

    @staticmethod
    def _resolve_sqlite_path(url: str) -> Path | None:
        if not url.startswith("sqlite:///") or url.startswith("sqlite:///:memory:"):
            return None
        raw_path = url.removeprefix("sqlite:///")
        path = Path(raw_path)
        return path.resolve() if path.is_absolute() else (Path.cwd() / path).resolve()

    def _process_lock(self, key: str) -> threading.RLock:
        with self._process_locks_guard:
            return self._process_locks.setdefault(key, threading.RLock())

    def init(self) -> None:
        """Serialize schema initialization across threads and processes."""

        if self.sqlite_path is not None:
            lock_path = Path(f"{self.sqlite_path}.migrate.lock")
            with self._process_lock(str(self.sqlite_path)):
                with FileLock(str(lock_path), timeout=120):
                    self._init_locked(sqlite_path=self.sqlite_path)
            return
        if self.engine.dialect.name == "postgresql":
            lock_id = 1414088022  # "TRAV"
            lock_connection = self.engine.connect()
            try:
                lock_connection.execute(
                    text("SELECT pg_advisory_lock(:lock_id)"), {"lock_id": lock_id}
                )
                lock_connection.commit()
                self._init_locked(sqlite_path=None)
            finally:
                try:
                    lock_connection.execute(
                        text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": lock_id}
                    )
                    lock_connection.commit()
                finally:
                    lock_connection.close()
            return
        self._init_locked(sqlite_path=None)

    def _init_locked(self, *, sqlite_path: Path | None) -> None:
        if sqlite_path is not None:
            raw = self.engine.raw_connection()
            try:
                cursor = raw.cursor()
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA synchronous=NORMAL")
                raw.commit()
                cursor.close()
            finally:
                raw.close()
        self._create_all_with_retry()
        self._apply_expand_columns()
        # Ledger completion and demo seeding share one transaction. If seeding
        # is interrupted, the marker is absent and the next startup retries the
        # whole idempotent seed sequence.
        with self.SessionLocal.begin() as session:
            from .rag_service import seed_demo_documents

            seed_demo_documents(session, self.settings)
            session.execute(
                text(
                    "INSERT INTO schema_migrations (version, applied_at) "
                    "SELECT :insert_version, :applied_at "
                    "WHERE NOT EXISTS ("
                    "SELECT 1 FROM schema_migrations WHERE version = :existing_version)"
                ),
                {
                    "insert_version": "001_initial",
                    "existing_version": "001_initial",
                    "applied_at": utcnow(),
                },
            )

    def _create_all_with_retry(self) -> None:
        for attempt in range(4):
            try:
                Base.metadata.create_all(self.engine, checkfirst=True)
                return
            except (OperationalError, ProgrammingError) as exc:
                if "already exists" not in str(exc).lower() or attempt == 3:
                    raise
                time.sleep(0.05 * (attempt + 1))

    def _apply_expand_columns(self) -> None:
        """Expand older local databases without dropping user data."""

        additions: dict[str, dict[str, str]] = {
            "device_settings": {
                "installation_id": "VARCHAR(64)",
                "device_credential_hash": "VARCHAR(64)",
                "consent_status": "VARCHAR(24) NOT NULL DEFAULT 'not_asked'",
                "consent_version": "INTEGER NOT NULL DEFAULT 0",
                "policy_version": "VARCHAR(64) NOT NULL DEFAULT 'memory-policy-v1'",
                "consent_categories_json": "JSON NOT NULL DEFAULT '{}'",
                "consent_updated_at": "TIMESTAMP DEFAULT '2026-12-25 00:00:00'",
                "cleared_at": "TIMESTAMP",
                "delete_epoch": "INTEGER NOT NULL DEFAULT 0",
            },
            "trip_brief_versions": {
                "request_hash": "VARCHAR(80) NOT NULL DEFAULT ''",
            },
            "tasks": {
                "active_key": "VARCHAR(64)",
                "status_version": "INTEGER NOT NULL DEFAULT 1",
                "retry_of_task_id": "VARCHAR(64)",
                "cancel_requested_at": "TIMESTAMP",
                "started_at": "TIMESTAMP",
                "attempt_started_at": "TIMESTAMP",
                "request_hash": "VARCHAR(80) NOT NULL DEFAULT ''",
            },
            "idempotency_keys": {
                "expires_at": "TIMESTAMP",
                "request_hash": "VARCHAR(80) NOT NULL DEFAULT ''",
                "resource_id": "VARCHAR(200) NOT NULL DEFAULT ''",
            },
            "tool_cache": {
                "owner_key": "VARCHAR(64)",
            },
            "rag_documents": {
                "logical_id": "VARCHAR(128)",
                "document_version": "INTEGER NOT NULL DEFAULT 1",
                "language": "VARCHAR(24) NOT NULL DEFAULT 'zh-CN'",
                "source_class": "VARCHAR(32) NOT NULL DEFAULT 'seed_demo'",
                "license": "VARCHAR(160) NOT NULL DEFAULT 'LicenseRef-Demo-Fixture'",
                "publisher": "VARCHAR(200) NOT NULL DEFAULT 'Travel Assistant Demo'",
                "authority": "VARCHAR(24) NOT NULL DEFAULT 'seed'",
                "retrieved_at": "TIMESTAMP",
                "valid_from": "TIMESTAMP",
                "valid_until": "TIMESTAMP",
                "city_codes_json": "JSON NOT NULL DEFAULT '[]'",
                "region_codes_json": "JSON NOT NULL DEFAULT '[]'",
                "categories_json": "JSON NOT NULL DEFAULT '[]'",
                "entity_ids_json": "JSON NOT NULL DEFAULT '[]'",
                "review_status": "VARCHAR(24) NOT NULL DEFAULT 'approved'",
                "checksum": "VARCHAR(80) NOT NULL DEFAULT ''",
                "manifest_version": "VARCHAR(80) NOT NULL DEFAULT 'seed-demo-1'",
                "external_ids_json": "JSON NOT NULL DEFAULT '[]'",
                "retired_at": "TIMESTAMP",
            },
            "memories": {
                "valid_from": "TIMESTAMP",
                "valid_until": "TIMESTAMP",
            },
            "evidence_items": {
                "title": "VARCHAR(300) NOT NULL DEFAULT ''",
            },
        }
        inspector = inspect(self.engine)
        with self.engine.begin() as connection:
            for table, columns in additions.items():
                existing = {column["name"] for column in inspector.get_columns(table)}
                for name, ddl in columns.items():
                    if name not in existing:
                        connection.execute(text(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {ddl}'))
            connection.execute(
                text("CREATE UNIQUE INDEX IF NOT EXISTS ix_tasks_active_key ON tasks (active_key)")
            )
            connection.execute(
                text("CREATE INDEX IF NOT EXISTS ix_tool_cache_owner_key ON tool_cache (owner_key)")
            )
            connection.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_idempotency_keys_expires_at "
                    "ON idempotency_keys (expires_at)"
                )
            )
            connection.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_memories_device_updated_id "
                    "ON memories (device_id, updated_at, memory_id)"
                )
            )
            connection.execute(
                text(
                    "UPDATE device_settings SET policy_version = 'memory-policy-v1' "
                    "WHERE policy_version = '2026-12-25.v1'"
                )
            )
            if connection.dialect.name == "postgresql":
                for table in ("trip_brief_versions", "tasks", "idempotency_keys"):
                    connection.execute(
                        text(f'ALTER TABLE "{table}" ALTER COLUMN request_hash TYPE VARCHAR(80)')
                    )
                connection.execute(
                    text("ALTER TABLE idempotency_keys ALTER COLUMN resource_id TYPE VARCHAR(200)")
                )
                connection.execute(
                    text("ALTER TABLE evidence_items ALTER COLUMN title TYPE VARCHAR(300)")
                )
                connection.execute(
                    text(
                        "ALTER TABLE rag_chunks "
                        "DROP CONSTRAINT IF EXISTS rag_chunks_document_id_fkey"
                    )
                )
                connection.execute(
                    text(
                        "ALTER TABLE rag_documents "
                        "ALTER COLUMN document_id TYPE VARCHAR(160), "
                        "ALTER COLUMN title TYPE VARCHAR(300)"
                    )
                )
                connection.execute(
                    text("ALTER TABLE rag_chunks ALTER COLUMN document_id TYPE VARCHAR(160)")
                )
                connection.execute(
                    text(
                        "ALTER TABLE rag_chunks "
                        "ADD CONSTRAINT rag_chunks_document_id_fkey "
                        "FOREIGN KEY (document_id) REFERENCES rag_documents(document_id) "
                        "ON DELETE CASCADE"
                    )
                )
        self._backfill_memory_validity()

    def _backfill_memory_validity(self) -> None:
        """Copy legacy JSON validity bounds into SQL-filterable columns once."""

        from sqlalchemy import or_, select

        from .orm import Memory

        with self.SessionLocal.begin() as session:
            rows = list(
                session.scalars(
                    select(Memory).where(
                        or_(
                            Memory.valid_from.is_(None),
                            Memory.valid_until.is_(None),
                        )
                    )
                ).all()
            )
            for row in rows:
                metadata = row.metadata_json or {}

                def parsed(value: Any) -> datetime | None:
                    if isinstance(value, datetime):
                        return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value
                    if isinstance(value, str) and value:
                        try:
                            parsed_value = datetime.fromisoformat(value.replace("Z", "+00:00"))
                            return (
                                parsed_value.astimezone(UTC).replace(tzinfo=None)
                                if parsed_value.tzinfo
                                else parsed_value
                            )
                        except ValueError:
                            return None
                    return None

                if row.valid_from is None:
                    row.valid_from = parsed(metadata.get("valid_from"))
                if row.valid_until is None:
                    row.valid_until = parsed(metadata.get("valid_until"))

    def dispose(self) -> None:
        self.engine.dispose()

    def session(self) -> Session:
        return self.SessionLocal()


def init_db(database: Database) -> None:
    database.init()


def begin_write_transaction(session: Session, engine: Engine) -> None:
    """Acquire the database write lock before a read-then-write domain transaction."""

    session.rollback()
    if engine.dialect.name == "sqlite":
        session.execute(text("BEGIN IMMEDIATE"))
    else:
        session.begin()


def session_dependency() -> Generator[Session, None, None]:
    raise RuntimeError("Use request.app.state.database.session()")
