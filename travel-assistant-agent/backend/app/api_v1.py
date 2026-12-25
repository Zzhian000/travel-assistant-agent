from __future__ import annotations

import base64
import hmac
import json
import logging
import re
import time
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.exc import IntegrityError

from .config import Settings
from .contract_mapping import (
    legacy_brief_from_request,
    proposal_contract,
    task_accepted_contract,
    task_snapshot_contract,
    trip_snapshot_contract,
    version_summary_from_row,
)
from .contract_memory import (
    clear_memory_contract,
    consent_from_setting,
    create_memory_contract,
    delete_memory_contract,
    ensure_setting,
    get_memory_contract,
    list_memory_contract,
    memory_from_row,
    patch_memory_contract,
    update_consent,
)
from .contract_rag import (
    ingest_contract,
    ingestion_status,
    rag_document_eligibility_conditions,
    retire_document,
    search_contract,
)
from .contract_schemas import (
    AnonymousAuthRequest,
    AnonymousAuthResponse,
    AnonymousSession,
    CancelTaskAccepted,
    ClarificationSubmitRequest,
    ConfirmProposalRequest,
    DeletionReceipt,
    EditProposal,
    EditProposalCreateRequest,
    HealthResponse,
    Memory,
    MemoryConsent,
    MemoryConsentUpdateRequest,
    MemoryCreateRequest,
    MemoryList,
    MemoryPatchRequest,
    ProposalCommitResult,
    RagIngestionAccepted,
    RagIngestionStatus,
    RagIngestRequest,
    RagRetireReceipt,
    RagRetireRequest,
    RagSearchRequest,
    RagSearchResponse,
    ReadyCheck,
    ReadyResponse,
    RejectProposalRequest,
    RestoreVersionRequest,
    RestoreVersionResult,
    TaskAccepted,
    TaskSnapshot,
    TripPlanCreateRequest,
    TripSnapshot,
    VersionList,
)
from .database import Database, begin_write_transaction, utcnow
from .errors import ApiError
from .events import TERMINAL_TASK_EVENTS, append_event, event_to_dict, list_events
from .limits import client_ip, current_runtime_settings, enforce_rate_limit
from .memory_service import (
    bulk_put_memories as legacy_bulk_put_memories,
)
from .memory_service import (
    category_allowed,
    update_memory_settings,
    write_episodic_memory,
)
from .memory_service import (
    list_memories as legacy_list_memories,
)
from .memory_service import (
    search_memories as legacy_search_memories,
)
from .memory_tombstones import (
    MEMORY_WRITE_IDEM_ROUTES,
)
from .memory_tombstones import (
    memory_tombstone_response as _tombstone_memory_response,
)
from .memory_tombstones import redact_memory_idempotency as _redact_memory_idempotency
from .orm import (
    ChangeProposal,
    DeletionAudit,
    DeviceSetting,
    EvidenceItem,
    IdempotencyKey,
    MemoryRelation,
    MemoryVector,
    PlanVersion,
    RagChunk,
    RagDocument,
    SchemaMigration,
    SessionRow,
    TaskEvent,
    TaskRow,
    ToolCache,
    Trip,
    TripBriefVersion,
    WorkerHeartbeat,
)
from .orm import (
    Memory as MemoryRow,
)
from .providers import RAGFlowClient
from .retention import expire_stale_clarifications
from .schemas import (
    MemoryBulkPut as LegacyMemoryBulkPut,
)
from .schemas import (
    MemoryListResponse as LegacyMemoryListResponse,
)
from .schemas import (
    MemorySearchRequest as LegacyMemorySearchRequest,
)
from .schemas import (
    MemorySearchResponse as LegacyMemorySearchResponse,
)
from .security import (
    authenticate,
    new_device_credential,
    new_id,
    new_token,
    token_hash,
)
from .textutil import sha256_json
from .validation import date_window_errors, normalize_brief
from .worker import TERMINAL_STATUSES, close_cancelled_proposal, request_task_cancellation

router = APIRouter()
logger = logging.getLogger(__name__)

ALLOWED_EVENTS = {
    "task.queued",
    "task.started",
    "node.started",
    "node.finished",
    "clarify.required",
    "validation.failed",
    "plan.updated",
    "proposal.ready",
    "plan.completed",
    "plan.failed",
    "proposal.failed",
    "task.cancelled",
    "task.expired",
}
IDEM_RE = re.compile(r"^[A-Za-z0-9._~:-]{16,128}$")
PLAN_ETAG_RE = re.compile(r'^"plan-[1-9][0-9]*"$')
MEM_ETAG_RE = re.compile(r'^"mem-[1-9][0-9]*"$')
admin_bearer = HTTPBearer(auto_error=False)


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _db(request: Request) -> Database:
    return request.app.state.database


def _worker(request: Request) -> Any:
    return request.app.state.worker


def _validate_idem(value: str) -> str:
    if not IDEM_RE.fullmatch(value):
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "Idempotency-Key must be 16-128 URL-safe characters.",
            field_errors=[
                {
                    "path": "/headers/Idempotency-Key",
                    "code": "IDEMPOTENCY_KEY_INVALID",
                    "message": "Use 16-128 characters from A-Z a-z 0-9 . _ ~ : -.",
                }
            ],
        )
    return value


def _body_fingerprint(body: Any, extra: Any = None) -> str:
    return f"sha256:{sha256_json({'body': body, 'extra': extra})}"


def _request_fingerprint(request: Request, body: Any, extra: dict[str, Any] | None = None) -> str:
    return _body_fingerprint(
        body,
        {
            "path": dict(request.path_params),
            "query": {key: request.query_params.get(key) for key in sorted(request.query_params)},
            "extra": extra or {},
        },
    )


def _idem_lookup(
    session: Any,
    *,
    scope: str,
    route: str,
    key: str,
    fingerprint: str,
    ttl_hours: int | None = None,
) -> tuple[int, dict[str, Any]] | None:
    if ttl_hours is None:
        runtime_settings = current_runtime_settings()
        ttl_hours = runtime_settings.idempotency_ttl_hours if runtime_settings else 24
    row = session.scalar(
        select(IdempotencyKey).where(
            IdempotencyKey.session_id == scope,
            IdempotencyKey.route == route,
            IdempotencyKey.key == key,
        )
    )
    if row is None:
        return None
    now = utcnow()
    expires_at = row.expires_at or (row.created_at + timedelta(hours=max(1, ttl_hours)))
    if expires_at <= now:
        session.delete(row)
        session.flush()
        return None
    if row.request_hash != fingerprint:
        raise ApiError(
            409,
            "IDEMPOTENCY_KEY_REUSED",
            "Idempotency-Key was already used with a different request.",
            extra={"original_request_hash": row.request_hash},
        )
    stored = row.response_json or {}
    if "body" in stored and "status_code" in stored:
        return int(stored["status_code"]), dict(stored["body"] or {})
    return 202, dict(stored)


def _idem_store(
    session: Any,
    *,
    scope: str,
    route: str,
    key: str,
    fingerprint: str,
    resource_type: str,
    resource_id: str,
    status_code: int,
    body: dict[str, Any] | None,
    ttl_hours: int | None = None,
) -> None:
    if ttl_hours is None:
        runtime_settings = current_runtime_settings()
        ttl_hours = runtime_settings.idempotency_ttl_hours if runtime_settings else 24
    created_at = utcnow()
    session.add(
        IdempotencyKey(
            session_id=scope,
            route=route,
            key=key,
            request_hash=fingerprint,
            resource_type=resource_type,
            resource_id=resource_id,
            response_json={"status_code": status_code, "body": body or {}},
            created_at=created_at,
            expires_at=created_at + timedelta(hours=max(1, ttl_hours)),
        )
    )


def _memory_replay_is_live(session: Any, *, scope: str, memory_id: str) -> bool:
    row = session.get(MemoryRow, memory_id)
    if row is None or row.device_id != scope or row.status == "superseded":
        return False
    now = utcnow()
    if row.expires_at is not None and row.expires_at <= now:
        return False
    if row.valid_from is not None and row.valid_from > now:
        return False
    if row.valid_until is not None and row.valid_until <= now:
        return False
    setting = session.get(DeviceSetting, scope)
    if row.kind in {"episodic", "semantic", "preference", "profile"}:
        return setting is not None and category_allowed(setting, row.kind)
    return True


def _replay_memory_response(
    session: Any,
    *,
    scope: str,
    route: str,
    key: str,
    replay: tuple[int, dict[str, Any]],
) -> Any:
    status_code, stored = replay
    if status_code >= 400 or stored.get("tombstone") is True:
        return _json_response(status_code, stored)
    memory = stored.get("memory") or {}
    memory_id = str(memory.get("memory_id") or "")
    if not memory_id or not _memory_replay_is_live(session, scope=scope, memory_id=memory_id):
        row = session.scalar(
            select(IdempotencyKey).where(
                IdempotencyKey.session_id == scope,
                IdempotencyKey.route == route,
                IdempotencyKey.key == key,
            )
        )
        tombstone = _tombstone_memory_response()
        if row is not None:
            row.response_json = tombstone
            session.commit()
        return _json_response(int(tombstone["status_code"]), tombstone["body"])
    headers = {"ETag": stored["etag"]} if stored.get("etag") else {}
    return _json_response(status_code, stored["memory"], headers)


def _json_response(
    status_code: int, body: Any, headers: dict[str, str] | None = None
) -> JSONResponse:
    if hasattr(body, "model_dump"):
        body = body.model_dump(mode="json")
    return JSONResponse(status_code=status_code, content=body, headers=headers or {})


def _lock(database: Database, stmt: Any) -> Any:
    if database.engine.dialect.name != "sqlite":
        return stmt.with_for_update()
    return stmt


def _owned_task(session: Any, task_id: str, scope: str) -> TaskRow:
    task = session.scalar(
        select(TaskRow).where(TaskRow.task_id == task_id, TaskRow.device_id == scope)
    )
    if task is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Task was not found.")
    return task


def _owned_trip(session: Any, trip_id: str, scope: str) -> Trip:
    trip = session.scalar(select(Trip).where(Trip.trip_id == trip_id, Trip.device_id == scope))
    if trip is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Trip was not found.")
    return trip


def _active_task(session: Any, scope: str, trip_id: str | None = None) -> TaskRow | None:
    stmt = select(TaskRow).where(
        TaskRow.device_id == scope,
        TaskRow.status.in_(("queued", "running", "awaiting_input")),
    )
    if trip_id:
        stmt = stmt.where(TaskRow.trip_id == trip_id)
    return session.scalar(stmt.order_by(TaskRow.created_at.asc()))


def _release_expired_clarifications(database: Database) -> list[str]:
    session = database.session()
    try:
        begin_write_transaction(session, database.engine)
        expired = expire_stale_clarifications(session, utcnow())
        if expired:
            session.commit()
        else:
            session.rollback()
        return expired
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _expire_proposals(session: Any, trip_id: str, now: Any) -> list[ChangeProposal]:
    expired = list(
        session.scalars(
            select(ChangeProposal).where(
                ChangeProposal.trip_id == trip_id,
                ChangeProposal.status == "ready",
                ChangeProposal.expires_at <= now,
            )
        ).all()
    )
    for row in expired:
        row.status = "expired"
        row.active_key = None
        row.updated_at = now
    return expired


def _require_live_ready(settings: Settings) -> None:
    missing = settings.live_missing_capabilities()
    if missing:
        raise ApiError(
            503,
            "PROVIDER_UNAVAILABLE",
            "Live mode is missing required provider configuration.",
            extra={"capabilities": missing},
            retryable=False,
        )


def _rate_auth(request: Request, settings: Settings) -> None:
    subject = f"ip:{client_ip(request)}"
    enforce_rate_limit(
        request,
        rule="auth_minute",
        subject=subject,
        limit=settings.auth_rate_limit_per_minute,
        window_seconds=60,
    )
    enforce_rate_limit(
        request,
        rule="auth_hour",
        subject=subject,
        limit=settings.auth_rate_limit_per_hour,
        window_seconds=3600,
    )


def _rate_task_write(request: Request, auth: SessionRow) -> None:
    settings = _settings(request)
    subject = f"scope:{auth.device_id}"
    enforce_rate_limit(
        request,
        rule="task_write_minute",
        subject=subject,
        limit=settings.task_write_rate_limit_per_minute,
        window_seconds=60,
    )
    enforce_rate_limit(
        request,
        rule="task_write_hour",
        subject=subject,
        limit=settings.task_write_rate_limit_per_hour,
        window_seconds=3600,
    )


def _rate_proposal_write(request: Request, auth: SessionRow) -> None:
    enforce_rate_limit(
        request,
        rule="proposal_write_minute",
        subject=f"scope:{auth.device_id}",
        limit=_settings(request).proposal_write_rate_limit_per_minute,
        window_seconds=60,
    )


def _rate_memory_write(request: Request, auth: SessionRow) -> None:
    enforce_rate_limit(
        request,
        rule="memory_write_minute",
        subject=f"scope:{auth.device_id}",
        limit=_settings(request).memory_write_rate_limit_per_minute,
        window_seconds=60,
    )


def _rate_rag_search(request: Request, auth: SessionRow) -> None:
    settings = _settings(request)
    enforce_rate_limit(
        request,
        rule="rag_search_scope_minute",
        subject=f"scope:{auth.device_id}",
        limit=settings.rag_search_rate_limit_per_minute,
        window_seconds=60,
    )
    enforce_rate_limit(
        request,
        rule="rag_search_ip_minute",
        subject=f"ip:{client_ip(request)}",
        limit=settings.rag_search_ip_rate_limit_per_minute,
        window_seconds=60,
    )


def _rate_rag_admin(request: Request, admin_hash: str) -> None:
    settings = _settings(request)
    enforce_rate_limit(
        request,
        rule="rag_admin_minute",
        subject=f"admin:{admin_hash[:24]}",
        limit=settings.rag_admin_rate_limit_per_minute,
        window_seconds=60,
    )
    enforce_rate_limit(
        request,
        rule="rag_admin_ip_minute",
        subject=f"ip:{client_ip(request)}",
        limit=settings.rag_admin_rate_limit_per_minute,
        window_seconds=60,
    )


def _rate_sse(request: Request, auth: SessionRow) -> None:
    enforce_rate_limit(
        request,
        rule="sse_reconnect_minute",
        subject=f"scope:{auth.device_id}",
        limit=_settings(request).sse_reconnect_rate_limit_per_minute,
        window_seconds=60,
    )


def _validate_plan_window(
    payload: TripPlanCreateRequest, legacy_brief: dict[str, Any], settings: Settings
) -> None:
    errors = date_window_errors(
        legacy_brief.get("start_date"),
        legacy_brief.get("end_date"),
        max_days=settings.max_trip_days,
    )
    if payload.brief and payload.brief.destinations and len(payload.brief.destinations) > 1:
        errors.append(
            {
                "path": "/brief/destinations",
                "code": "MULTI_CITY_UNSUPPORTED",
                "message": "v1 supports one destination per trip.",
            }
        )
    if payload.brief:
        arrival = payload.brief.arrival_constraint or ""
        departure = payload.brief.departure_constraint or ""
        arrival_time = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", arrival)
        departure_time = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", departure)
        if (
            payload.brief.start_date
            and payload.brief.end_date
            and payload.brief.start_date == payload.brief.end_date
            and arrival_time
            and departure_time
            and (int(departure_time.group(1)) * 60 + int(departure_time.group(2)))
            <= (int(arrival_time.group(1)) * 60 + int(arrival_time.group(2)))
        ):
            errors.append(
                {
                    "path": "/brief/departure_constraint",
                    "code": "ARRIVAL_DEPARTURE_CONFLICT",
                    "message": "departure time must be later than arrival time on a same-day trip.",
                }
            )
    if errors:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "One or more trip window fields are invalid.",
            field_errors=errors,
        )


def _clean_memory_support_rows(session: Any, ids: list[str]) -> None:
    if not ids:
        return
    session.execute(
        delete(MemoryRelation).where(
            or_(
                MemoryRelation.source_memory_id.in_(ids),
                MemoryRelation.target_memory_id.in_(ids),
            )
        )
    )
    session.execute(delete(MemoryVector).where(MemoryVector.memory_id.in_(ids)))


def _revoke_device_sessions(
    session: Any,
    *,
    device_scope_id: str,
    now: Any,
    except_session_id: str | None = None,
) -> int:
    """Rotate device access: previous bearer tokens stop working immediately."""

    rows = list(
        session.scalars(select(SessionRow).where(SessionRow.device_id == device_scope_id)).all()
    )
    revoked = 0
    for row in rows:
        if row.session_id == except_session_id:
            continue
        if row.revoked_at is None:
            row.revoked_at = now
            revoked += 1
        # Remove the old bearer digest so lookup cannot authenticate it again.
        row.token_hash = token_hash(f"revoked:{row.session_id}:{new_id('nonce')}")
    return revoked


@router.get("/health", response_model=HealthResponse, tags=["Operations"], operation_id="getHealth")
def health(request: Request) -> HealthResponse:
    settings = _settings(request)
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
        checked_at=utcnow(),
    )


@router.get(
    "/ready",
    response_model=ReadyResponse,
    response_model_exclude_none=True,
    tags=["Operations"],
    operation_id="getReadiness",
)
def ready(request: Request) -> ReadyResponse:
    database = _db(request)
    settings = _settings(request)
    demo = settings.app_mode == "demo"
    checked_at = utcnow()
    db_dialect = database.engine.dialect.name
    checks: dict[str, ReadyCheck] = {}

    def not_ready(
        code: str,
        message: str,
        *,
        degraded: bool,
        capabilities: dict[str, Any] | None = None,
    ) -> None:
        raise ApiError(
            503,
            code,
            message,
            extra={
                "mode": settings.app_mode,
                "degraded": degraded,
                "version": settings.app_version,
                "checked_at": checked_at.isoformat() + "Z",
                "checks": {
                    key: value.model_dump(mode="json", exclude_none=True)
                    for key, value in checks.items()
                },
                "capabilities": capabilities or {},
                "retry_after_seconds": 30,
            },
            retryable=True,
        )

    # 1. Authoritative database connectivity.
    started = time.perf_counter()
    try:
        with database.session() as session:
            session.execute(text("SELECT 1"))
        db_latency = int((time.perf_counter() - started) * 1000)
        checks["database"] = ReadyCheck(
            status="ok",
            required=True,
            latency_ms=db_latency,
            detail=f"{db_dialect} connectivity succeeded.",
        )
    except Exception as exc:  # noqa: BLE001
        checks["database"] = ReadyCheck(
            status="error",
            required=True,
            code="DEPENDENCY_NOT_READY",
            detail="Database connectivity failed.",
        )
        checks["migrations"] = ReadyCheck(
            status="skipped",
            required=True,
            code="DATABASE_UNAVAILABLE",
            detail="Migration ledger check was skipped.",
        )
        not_ready(
            "DEPENDENCY_NOT_READY",
            "Database readiness check failed.",
            degraded=False,
            capabilities={"db_dialect": db_dialect},
        )
        raise AssertionError("unreachable") from exc

    # 2. Real migration ledger/head visibility.
    migration_started = time.perf_counter()
    migration_versions: list[str] = []
    try:
        with database.session() as session:
            migration_versions = list(
                session.scalars(
                    select(SchemaMigration.version).order_by(SchemaMigration.version)
                ).all()
            )
        migration_ok = "001_initial" in migration_versions
        checks["migrations"] = ReadyCheck(
            status="ok" if migration_ok else "error",
            required=True,
            code="MIGRATION_HEAD_READY" if migration_ok else "MIGRATION_HEAD_MISSING",
            latency_ms=int((time.perf_counter() - migration_started) * 1000),
            detail=(
                f"Schema ledger head verified: {migration_versions[-1]}."
                if migration_ok
                else "Required schema migration 001_initial is missing."
            ),
        )
    except Exception:  # noqa: BLE001
        migration_ok = False
        checks["migrations"] = ReadyCheck(
            status="error",
            required=True,
            code="MIGRATION_LEDGER_UNAVAILABLE",
            detail="Schema migration ledger could not be read.",
        )
    if not migration_ok:
        not_ready(
            "DEPENDENCY_NOT_READY",
            "Database migration ledger is not ready.",
            degraded=False,
            capabilities={"db_dialect": db_dialect},
        )

    # 3. Memory storage probe.
    memory_started = time.perf_counter()
    try:
        with database.session() as session:
            session.execute(text("SELECT 1 FROM memories LIMIT 1"))
        checks["memory"] = ReadyCheck(
            status="ok",
            required=True,
            code="MEMORY_STORAGE_READY",
            latency_ms=int((time.perf_counter() - memory_started) * 1000),
            detail="Authoritative memory tables are reachable; consent defaults remain server-controlled.",
        )
    except Exception:  # noqa: BLE001
        checks["memory"] = ReadyCheck(
            status="error",
            required=True,
            code="MEMORY_STORAGE_UNAVAILABLE",
            detail="Authoritative memory tables are unavailable.",
        )

    # 4. Worker visibility: inline thread or recent standalone heartbeat.
    worker_started = time.perf_counter()
    worker_mode = "inline" if settings.inline_worker else "standalone"
    heartbeat_window = max(30.0, float(settings.worker_cleanup_interval_seconds) * 2.0)
    worker_observed = False
    heartbeat_age_ms: int | None = None
    try:
        with database.session() as session:
            heartbeat = session.scalar(
                select(WorkerHeartbeat)
                .where(
                    WorkerHeartbeat.mode == worker_mode,
                    WorkerHeartbeat.last_seen_at
                    >= checked_at - timedelta(seconds=heartbeat_window),
                )
                .order_by(WorkerHeartbeat.last_seen_at.desc())
            )
        heartbeat_age_ms = (
            max(int((checked_at - heartbeat.last_seen_at).total_seconds() * 1000), 0)
            if heartbeat is not None
            else None
        )
        if settings.inline_worker:
            thread = _worker(request)._thread
            worker_observed = bool(
                heartbeat is not None and thread is not None and thread.is_alive()
            )
        else:
            worker_observed = heartbeat is not None
    except Exception:  # noqa: BLE001
        worker_observed = False
    if worker_observed:
        checks["worker"] = ReadyCheck(
            status="ok",
            required=not demo,
            code="INLINE_WORKER_READY" if settings.inline_worker else "STANDALONE_WORKER_READY",
            latency_ms=int((time.perf_counter() - worker_started) * 1000),
            detail=(
                "Inline worker thread and heartbeat are visible."
                if settings.inline_worker
                else "A recent standalone worker heartbeat is visible."
            ),
        )
    else:
        checks["worker"] = ReadyCheck(
            status="seed_demo" if demo else "degraded",
            required=not demo,
            code="WORKER_NOT_OBSERVED",
            latency_ms=heartbeat_age_ms,
            detail=(
                "No Worker heartbeat is visible; demo uses synchronous worker runs."
                if demo
                else "No recent standalone Worker heartbeat is visible; queued tasks may wait."
            ),
        )

    # 5. Local/remote RAG baseline and explicit degraded/fallback state.
    rag_now = utcnow()
    rag_conditions = rag_document_eligibility_conditions(settings, rag_now)
    with database.session() as session:
        rag_docs = int(
            session.scalar(select(func.count()).select_from(RagDocument).where(*rag_conditions))
            or 0
        )
        rag_chunks = int(
            session.scalar(
                select(func.count())
                .select_from(RagChunk)
                .join(RagDocument, RagDocument.document_id == RagChunk.document_id)
                .where(*rag_conditions)
            )
            or 0
        )
    rag_probe: dict[str, Any] | None = None
    if not demo and settings.rag_active:
        rag_probe = RAGFlowClient(settings).probe(
            timeout_seconds=min(float(settings.ragflow_timeout_seconds), 2.0)
        )
    if not demo and settings.rag_active:
        rag_healthy = bool(rag_probe and rag_probe.get("healthy"))
        rag_ready = rag_healthy
    else:
        rag_healthy = None
        rag_ready = bool(rag_docs > 0 and rag_chunks > 0)
    rag_local_status = "ok" if rag_ready else "degraded"
    rag_detail = (
        "Local demo seed index; fixtures are explicitly non-realtime."
        if demo and rag_ready
        else (
            (
                "Configured RAGFlow provider probe succeeded."
                if rag_healthy
                else "Configured RAGFlow provider probe failed; search uses explicit local fallback."
            )
            if settings.rag_active
            else (
                "Local BM25-style index is empty in live mode; ingest reviewed documents."
                if not rag_ready
                else "Local BM25-style controlled index."
            )
        )
    )
    rag_local = ReadyCheck(
        status=rag_local_status,
        required=True,
        code="LOCAL_SEED" if demo else ("RAGFLOW" if settings.rag_active else "LOCAL_BM25"),
        latency_ms=int(rag_probe["latency_ms"]) if rag_probe is not None else None,
        detail=rag_detail,
    )
    checks["rag_local"] = rag_local
    checks["rag"] = rag_local.model_copy(
        update={"status": "seed_demo" if demo and rag_ready else rag_local.status}
    )

    # 6. Granular model/map/weather readiness; missing live requirements are explicit errors.
    missing = settings.live_missing_capabilities()
    checks["llm"] = ReadyCheck(
        status="error" if "llm" in missing else ("mock" if demo else "ok"),
        required=not demo,
        code=(
            "PROVIDER_UNAVAILABLE"
            if "llm" in missing
            else ("DETERMINISTIC_LOCAL" if demo else "OPENAI_COMPATIBLE")
        ),
        detail=(
            "Required live LLM configuration is incomplete."
            if "llm" in missing
            else (
                "Deterministic local planner; no model key required."
                if demo
                else "Configured OpenAI-compatible provider."
            )
        ),
    )
    checks["maps"] = ReadyCheck(
        status="error" if "maps" in missing else ("seed_demo" if demo else "ok"),
        required=not demo,
        code=("PROVIDER_UNAVAILABLE" if "maps" in missing else ("LOCAL_DEMO" if demo else "AMAP")),
        detail=(
            "Required live map configuration is incomplete."
            if "maps" in missing
            else (
                "Demo fixtures only; no live POI/route claims."
                if demo
                else "Configured AMap provider."
            )
        ),
    )
    checks["weather"] = ReadyCheck(
        status="error" if "weather" in missing else ("seed_demo" if demo else "ok"),
        required=not demo,
        code=(
            "PROVIDER_UNAVAILABLE"
            if "weather" in missing
            else ("LOCAL_DEMO" if demo else "OPEN_METEO")
        ),
        detail=(
            "Required live weather configuration is incomplete."
            if "weather" in missing
            else ("Weather unavailable in demo." if demo else "Configured Open-Meteo provider.")
        ),
    )
    if "rag" in missing:
        checks["rag_local"] = ReadyCheck(
            status="error",
            required=True,
            code="PROVIDER_UNAVAILABLE",
            detail="Required RAGFlow configuration is incomplete.",
        )
        checks["rag"] = checks["rag_local"]
        rag_ready = False

    rag_degraded = bool(settings.rag_active and not rag_healthy)
    local_rag_missing = bool(not demo and not settings.rag_active and not rag_ready)
    top_level_degraded = bool(demo or rag_degraded or local_rag_missing)
    capabilities: dict[str, Any] = {
        "planning": True,
        "edit_proposals": True,
        "long_term_memory": True,
        "memory": True,
        "real_time_facts": not demo,
        "db_dialect": db_dialect,
        "migration_version": migration_versions[-1] if migration_versions else None,
        "worker_inline": settings.inline_worker,
        "worker_mode": worker_mode,
        "worker_observed": worker_observed,
        "rag_provider": settings.provider_summary()["rag"]["active_provider"],
        "configured_rag_provider": settings.rag_provider,
        "retrieval_mode": (
            "ragflow" if settings.rag_active else ("local_seed" if demo else "local")
        ),
        "rag_ready": rag_ready,
        "rag_enabled": settings.rag_active,
        "rag_healthy": rag_healthy,
        "rag_fallback_active": bool(settings.rag_active and rag_healthy is False),
        "rag_probe_code": rag_probe.get("code") if rag_probe is not None else None,
        "local_documents": rag_docs,
        "local_chunks": rag_chunks,
        "live_facts": not demo,
        "sse": True,
    }
    if missing:
        not_ready(
            "PROVIDER_UNAVAILABLE",
            "Live mode is not ready because required providers are missing.",
            degraded=top_level_degraded,
            capabilities={**capabilities, "missing_providers": sorted(missing)},
        )
    if checks["memory"].status == "error":
        not_ready(
            "DEPENDENCY_NOT_READY",
            "Memory storage readiness check failed.",
            degraded=top_level_degraded,
            capabilities=capabilities,
        )
    return ReadyResponse(
        status="ready",
        mode=settings.app_mode,
        degraded=top_level_degraded,
        version=settings.app_version,
        checked_at=checked_at,
        checks=checks,
        capabilities=capabilities,
    )


@router.post(
    "/auth/anonymous",
    response_model=AnonymousAuthResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Auth"],
    operation_id="bootstrapAnonymousSession",
)
def bootstrap_anonymous_session(
    payload: AnonymousAuthRequest,
    request: Request,
    response: Response,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    device_credential: str | None = Header(default=None, alias="X-Device-Credential"),
) -> Any:
    key = _validate_idem(idempotency_key)
    database = _db(request)
    settings = _settings(request)
    _rate_auth(request, settings)
    credential_hash = token_hash(device_credential) if device_credential else None
    fingerprint = _request_fingerprint(
        request,
        payload.model_dump(mode="json"),
        {"credential_hash": credential_hash},
    )
    route = "POST /api/v1/auth/anonymous"
    scope_for_idem = (
        f"credential:{credential_hash[:32]}"
        if credential_hash
        else f"installation:{payload.installation_id}"
    )
    session = database.session()
    try:
        begin_write_transaction(session, database.engine)
        replay = _idem_lookup(
            session,
            scope=scope_for_idem,
            route=route,
            key=key,
            fingerprint=fingerprint,
        )
        now = utcnow()
        if replay:
            stored_status, stored = replay
            old_session = session.get(SessionRow, stored["session_id"])
            setting = session.get(DeviceSetting, stored["device_scope_id"])
            if old_session is None or setting is None or setting.cleared_at is not None:
                raise ApiError(401, "SESSION_CLEARED", "This device scope has been cleared.")
            newer_active = session.scalar(
                select(SessionRow)
                .where(
                    SessionRow.device_id == old_session.device_id,
                    SessionRow.session_id != old_session.session_id,
                    SessionRow.revoked_at.is_(None),
                    SessionRow.cleared_at.is_(None),
                    SessionRow.expires_at > now,
                )
                .order_by(SessionRow.created_at.desc())
            )
            if old_session.revoked_at is not None or newer_active is not None:
                # An initial auth replay can arrive long after an explicit
                # renewal. Never rotate backwards or revoke the current session.
                raise ApiError(
                    409,
                    "SESSION_REPLAY_SUPERSEDED",
                    "This idempotent authorization request was superseded by a newer renewal; "
                    "use the current access token or renew with the device credential.",
                    extra={"current_session_id": newer_active.session_id}
                    if newer_active is not None
                    else {},
                )
            if old_session.cleared_at is not None:
                raise ApiError(401, "SESSION_CLEARED", "This anonymous session has been cleared.")
            if old_session.expires_at <= now:
                raise ApiError(401, "SESSION_EXPIRED", "This anonymous session has expired.")
            access_token = new_token()
            old_session.token_hash = token_hash(access_token)
            old_session.last_seen_at = now
            _revoke_device_sessions(
                session,
                device_scope_id=old_session.device_id,
                now=now,
                except_session_id=old_session.session_id,
            )
            returned_credential = device_credential
            if returned_credential is None:
                returned_credential = new_device_credential()
                setting.device_credential_hash = token_hash(returned_credential)
            body = AnonymousAuthResponse(
                access_token=access_token,
                token_type="Bearer",
                expires_at=old_session.expires_at,
                device_credential=returned_credential,
                session=AnonymousSession(
                    session_id=old_session.session_id,
                    device_scope_id=old_session.device_id,
                    status="active",
                    created_at=old_session.created_at,
                    expires_at=old_session.expires_at,
                ),
                memory_consent=consent_from_setting(setting),
            )
            session.commit()
            response.headers["Cache-Control"] = "no-store"
            return _json_response(stored_status, body, {"Cache-Control": "no-store"})

        renewing = credential_hash is not None
        if renewing:
            setting = session.scalar(
                select(DeviceSetting).where(DeviceSetting.device_credential_hash == credential_hash)
            )
            if setting is None:
                raise ApiError(401, "AUTH_INVALID", "Device credential is invalid.")
            if setting.cleared_at is not None:
                raise ApiError(401, "SESSION_CLEARED", "Device scope has been cleared.")
            device_scope_id = setting.device_id
            _revoke_device_sessions(
                session,
                device_scope_id=device_scope_id,
                now=now,
            )
        else:
            device_scope_id = new_id("dsc")
            credential = new_device_credential()
            setting = DeviceSetting(
                device_id=device_scope_id,
                memory_enabled=False,
                installation_id=payload.installation_id,
                device_credential_hash=token_hash(credential),
                consent_status="not_asked",
                consent_version=0,
                policy_version=settings.memory_policy_version,
                consent_categories_json={
                    "episodic": False,
                    "semantic": False,
                    "preference": False,
                },
                updated_at=now,
                consent_updated_at=now,
            )
            session.add(setting)
        session_id = new_id("sess")
        access_token = new_token()
        expires_at = now + timedelta(days=settings.anonymous_token_ttl_days)
        session_row = SessionRow(
            session_id=session_id,
            device_id=device_scope_id,
            token_hash=token_hash(access_token),
            created_at=now,
            last_seen_at=now,
            expires_at=expires_at,
            memory_enabled=setting.memory_enabled,
        )
        session.add(session_row)
        session.flush()
        returned_credential = device_credential if renewing else credential
        auth_body = AnonymousAuthResponse(
            access_token=access_token,
            token_type="Bearer",
            expires_at=expires_at,
            device_credential=returned_credential,
            session=AnonymousSession(
                session_id=session_id,
                device_scope_id=device_scope_id,
                status="active",
                created_at=now,
                expires_at=expires_at,
            ),
            memory_consent=consent_from_setting(setting),
        )
        stored_status = 200 if renewing else 201
        redacted = {
            "session_id": session_id,
            "device_scope_id": device_scope_id,
        }
        _idem_store(
            session,
            scope=scope_for_idem,
            route=route,
            key=key,
            fingerprint=fingerprint,
            resource_type="session",
            resource_id=session_id,
            status_code=stored_status,
            body=redacted,
        )
        session.commit()
        headers = {"Cache-Control": "no-store"}
        if stored_status == 201:
            headers["Location"] = f"/api/v1/sessions/{session_id}"
        response.status_code = stored_status
        return _json_response(stored_status, auth_body, headers)
    except IntegrityError as exc:
        session.rollback()
        raise ApiError(
            409,
            "IDEMPOTENCY_IN_PROGRESS",
            "Concurrent idempotent request is in progress.",
        ) from exc
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.get(
    "/memories/consent",
    response_model=MemoryConsent,
    tags=["Memories"],
    operation_id="getMemoryConsent",
)
def get_memory_consent(request: Request, auth: SessionRow = Depends(authenticate)) -> MemoryConsent:
    with _db(request).session() as session:
        setting = ensure_setting(session, auth.device_id, _settings(request))
        session.commit()
        return consent_from_setting(setting)


@router.put(
    "/memories/consent",
    response_model=MemoryConsent,
    tags=["Memories"],
    operation_id="updateMemoryConsent",
)
def put_memory_consent(
    payload: MemoryConsentUpdateRequest,
    request: Request,
    auth: SessionRow = Depends(authenticate),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
) -> Any:
    key = _validate_idem(idempotency_key)
    _rate_memory_write(request, auth)
    database = _db(request)
    route = "PUT /api/v1/memories/consent"
    fingerprint = _request_fingerprint(request, payload.model_dump(mode="json"))
    session = database.session()
    try:
        begin_write_transaction(session, database.engine)
        replay = _idem_lookup(
            session, scope=auth.device_id, route=route, key=key, fingerprint=fingerprint
        )
        if replay:
            return _json_response(replay[0], replay[1])
        setting = ensure_setting(session, auth.device_id, _settings(request))
        previous_categories = dict(setting.consent_categories_json or {})
        requested_categories = payload.categories.model_dump()
        disabled_kinds = [
            kind
            for kind, enabled in requested_categories.items()
            if not enabled
            and (previous_categories.get(kind) or setting.consent_status == "granted")
        ]
        consent = update_consent(session, setting=setting, payload=payload)
        if disabled_kinds:
            revoked_kinds = [
                *disabled_kinds,
                *(["profile"] if "preference" in disabled_kinds else []),
            ]
            memory_ids = list(
                session.scalars(
                    select(MemoryRow.memory_id).where(
                        MemoryRow.device_id == auth.device_id,
                        MemoryRow.kind.in_(revoked_kinds),
                    )
                ).all()
            )
            _redact_memory_idempotency(
                session,
                scope=auth.device_id,
                memory_ids=memory_ids,
            )
        body = consent.model_dump(mode="json")
        _idem_store(
            session,
            scope=auth.device_id,
            route=route,
            key=key,
            fingerprint=fingerprint,
            resource_type="memory_consent",
            resource_id=auth.device_id,
            status_code=200,
            body=body,
        )
        session.commit()
        return _json_response(200, body)
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.get(
    "/memories",
    response_model=MemoryList,
    tags=["Memories"],
    operation_id="listMemories",
)
def get_memories(
    request: Request,
    kind: str | None = Query(default=None),
    memory_status: str = Query(default="active", alias="status"),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    auth: SessionRow = Depends(authenticate),
) -> MemoryList:
    if kind not in {None, "preference", "semantic", "episodic"}:
        raise ApiError(400, "BAD_REQUEST", "Unsupported memory kind.")
    if memory_status not in {"active", "paused", "superseded"}:
        raise ApiError(400, "BAD_REQUEST", "Unsupported memory status.")
    with _db(request).session() as session:
        result = list_memory_contract(
            session,
            settings=_settings(request),
            device_scope_id=auth.device_id,
            kind=kind,
            status=memory_status,
            cursor=cursor,
            limit=limit,
        )
        session.commit()
        return result


@router.post(
    "/memories",
    response_model=Memory,
    status_code=status.HTTP_201_CREATED,
    tags=["Memories"],
    operation_id="createMemory",
)
def post_memory(
    payload: MemoryCreateRequest,
    request: Request,
    response: Response,
    auth: SessionRow = Depends(authenticate),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
) -> Any:
    key = _validate_idem(idempotency_key)
    _rate_memory_write(request, auth)
    database = _db(request)
    route = "POST /api/v1/memories"
    fingerprint = _request_fingerprint(request, payload.model_dump(mode="json"))
    session = database.session()
    try:
        begin_write_transaction(session, database.engine)
        replay = _idem_lookup(
            session, scope=auth.device_id, route=route, key=key, fingerprint=fingerprint
        )
        if replay:
            return _replay_memory_response(
                session,
                scope=auth.device_id,
                route=route,
                key=key,
                replay=replay,
            )
        memory, created = create_memory_contract(
            session,
            settings=_settings(request),
            device_scope_id=auth.device_id,
            session_id=auth.session_id,
            payload=payload,
        )
        status_code = 201 if created else 200
        body = memory.model_dump(mode="json")
        _idem_store(
            session,
            scope=auth.device_id,
            route=route,
            key=key,
            fingerprint=fingerprint,
            resource_type="memory",
            resource_id=memory.memory_id,
            status_code=status_code,
            body={"memory": body, "etag": memory.etag},
        )
        session.commit()
        response.headers["ETag"] = memory.etag
        response.headers["Location"] = f"/api/v1/memories/{memory.memory_id}"
        response.status_code = status_code
        return memory
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.patch(
    "/memories/{memory_id}",
    response_model=Memory,
    tags=["Memories"],
    operation_id="updateMemory",
)
def patch_memory(
    memory_id: str,
    payload: MemoryPatchRequest,
    request: Request,
    response: Response,
    auth: SessionRow = Depends(authenticate),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    if_match: str | None = Header(default=None, alias="If-Match"),
) -> Any:
    key = _validate_idem(idempotency_key)
    _rate_memory_write(request, auth)
    if not if_match:
        raise ApiError(412, "ETAG_REQUIRED", "If-Match is required for memory updates.")
    if not MEM_ETAG_RE.fullmatch(if_match):
        raise ApiError(400, "BAD_REQUEST", 'If-Match must use "mem-<revision>".')
    database = _db(request)
    route = "PATCH /api/v1/memories/{memory_id}"
    fingerprint = _request_fingerprint(request, payload.model_dump(mode="json"))
    session = database.session()
    try:
        begin_write_transaction(session, database.engine)
        replay = _idem_lookup(
            session, scope=auth.device_id, route=route, key=key, fingerprint=fingerprint
        )
        if replay:
            return _replay_memory_response(
                session,
                scope=auth.device_id,
                route=route,
                key=key,
                replay=replay,
            )
        memory = patch_memory_contract(
            session,
            settings=_settings(request),
            device_scope_id=auth.device_id,
            memory_id=memory_id,
            if_match=if_match,
            payload=payload,
        )
        body = memory.model_dump(mode="json")
        _idem_store(
            session,
            scope=auth.device_id,
            route=route,
            key=key,
            fingerprint=fingerprint,
            resource_type="memory",
            resource_id=memory.memory_id,
            status_code=200,
            body={"memory": body, "etag": memory.etag},
        )
        session.commit()
        response.headers["ETag"] = memory.etag
        return memory
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.delete(
    "/memories/{memory_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["Memories"],
    operation_id="deleteMemory",
)
def delete_memory_item(
    memory_id: str,
    request: Request,
    auth: SessionRow = Depends(authenticate),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
) -> Response:
    key = _validate_idem(idempotency_key)
    _rate_memory_write(request, auth)
    database = _db(request)
    route = "DELETE /api/v1/memories/{memory_id}"
    fingerprint = _request_fingerprint(request, {})
    session = database.session()
    try:
        begin_write_transaction(session, database.engine)
        replay = _idem_lookup(
            session, scope=auth.device_id, route=route, key=key, fingerprint=fingerprint
        )
        if replay:
            session.rollback()
            return Response(status_code=204)
        delete_memory_contract(session, device_scope_id=auth.device_id, memory_id=memory_id)
        _redact_memory_idempotency(
            session,
            scope=auth.device_id,
            memory_ids=[memory_id],
        )
        _idem_store(
            session,
            scope=auth.device_id,
            route=route,
            key=key,
            fingerprint=fingerprint,
            resource_type="memory",
            resource_id=memory_id,
            status_code=204,
            body={},
        )
        session.commit()
        return Response(status_code=204)
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.delete(
    "/memories",
    response_model=DeletionReceipt,
    tags=["Memories"],
    operation_id="clearMemories",
)
def clear_memories_endpoint(
    request: Request,
    confirm: bool = Query(...),
    auth: SessionRow = Depends(authenticate),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
) -> Any:
    if confirm is not True:
        raise ApiError(400, "BAD_REQUEST", "confirm=true is required to clear memories.")
    key = _validate_idem(idempotency_key)
    _rate_memory_write(request, auth)
    database = _db(request)
    route = "DELETE /api/v1/memories"
    fingerprint = _request_fingerprint(request, {"confirm": True})
    session = database.session()
    try:
        begin_write_transaction(session, database.engine)
        replay = _idem_lookup(
            session, scope=auth.device_id, route=route, key=key, fingerprint=fingerprint
        )
        if replay:
            return _json_response(replay[0], replay[1])
        now = utcnow()
        cleared, categories = clear_memory_contract(
            session, device_scope_id=auth.device_id, settings=_settings(request)
        )
        active_tasks = list(
            session.scalars(
                select(TaskRow).where(
                    TaskRow.device_id == auth.device_id,
                    TaskRow.status.in_(("queued", "running", "awaiting_input")),
                )
            ).all()
        )
        for task in active_tasks:
            task.cancellation_requested = True
            task.status = "cancelled"
            task.active_key = None
            task.pending_interrupt = None
            task.graph_state = {}
            task.status_version += 1
            task.error_code = "cancelled"
            task.completed_at = now
            task.lease_owner = None
            task.lease_expires_at = None
            task.updated_at = now
            close_cancelled_proposal(session, task, now=now)
            append_event(
                session,
                task,
                event="task.cancelled",
                node="privacy_clear",
                payload={"reason": "memory_collection_cleared", "error_code": "cancelled"},
            )
        private_doc_ids = select(RagDocument.document_id).where(
            RagDocument.device_id == auth.device_id
        )
        session.execute(delete(RagChunk).where(RagChunk.document_id.in_(private_doc_ids)))
        session.execute(delete(RagDocument).where(RagDocument.device_id == auth.device_id))
        cleared_cache = (
            session.execute(delete(ToolCache).where(ToolCache.owner_key == auth.device_id)).rowcount
            or 0
        )
        # Preserve content-free memory-write tombstones so replaying an old POST
        # or PATCH key cannot recreate or reveal deleted/revoked content.
        _redact_memory_idempotency(
            session,
            scope=auth.device_id,
            all_records=True,
        )
        session.execute(
            delete(IdempotencyKey).where(
                IdempotencyKey.session_id == auth.device_id,
                ~(
                    IdempotencyKey.resource_type == "memory"
                    and IdempotencyKey.route.in_(MEMORY_WRITE_IDEM_ROUTES)
                ),
            )
        )
        receipt = DeletionReceipt(
            deletion_id=new_id("del"),
            resource_type="memory_collection",
            resource_id=auth.device_id,
            status="completed",
            logically_deleted=True,
            accepted_at=now,
            purge_deadline=now + timedelta(hours=24),
            cleared_categories=categories,
        )
        body = receipt.model_dump(mode="json")
        counts = {
            "memories": cleared,
            "active_tasks_cancelled": len(active_tasks),
            "tool_cache_entries": cleared_cache,
        }
        session.add(
            DeletionAudit(
                deletion_id=receipt.deletion_id,
                device_id=auth.device_id,
                resource_type=receipt.resource_type,
                resource_id=auth.device_id,
                accepted_at=now,
                cleared_categories_json=categories,
                counts_json=counts,
            )
        )
        _idem_store(
            session,
            scope=auth.device_id,
            route=route,
            key=key,
            fingerprint=fingerprint,
            resource_type="memory_collection",
            resource_id=auth.device_id,
            status_code=200,
            body=body,
        )
        session.commit()
        return _json_response(200, body)
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _session_from_raw_token(request: Request, session: Any) -> SessionRow:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise ApiError(401, "AUTH_REQUIRED", "A bearer token is required.")
    token = header.split(" ", 1)[1].strip()
    row = session.scalar(select(SessionRow).where(SessionRow.token_hash == token_hash(token)))
    if row is None:
        raise ApiError(401, "AUTH_INVALID", "The anonymous session token is invalid.")
    return row


@router.delete(
    "/sessions/{session_id}",
    response_model=DeletionReceipt,
    tags=["Auth"],
    operation_id="deleteAnonymousSession",
)
def delete_anonymous_session(
    session_id: str,
    request: Request,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
) -> Any:
    key = _validate_idem(idempotency_key)
    settings = _settings(request)
    enforce_rate_limit(
        request,
        rule="session_delete_minute",
        subject=f"ip:{client_ip(request)}",
        limit=settings.memory_write_rate_limit_per_minute,
        window_seconds=60,
    )
    database = _db(request)
    route = "DELETE /api/v1/sessions/{session_id}"
    fingerprint = _request_fingerprint(request, {"session_id": session_id})
    categories = [
        "trips",
        "tasks",
        "events",
        "evidence",
        "memories",
        "checkpoints",
        "caches",
        "idempotency",
    ]
    session = database.session()
    session.info["skip_scope_fence"] = True
    try:
        begin_write_transaction(session, database.engine)
        auth = _session_from_raw_token(request, session)
        scope = auth.device_id
        now = utcnow()
        stored_delete = session.scalar(
            select(IdempotencyKey).where(
                IdempotencyKey.session_id == scope,
                IdempotencyKey.route == route,
                IdempotencyKey.key == key,
            )
        )
        # The only post-clear replay allowed is the exact receipt from this
        # session's own successful deletion. It is content-free and performs no
        # further deletion or state restoration.
        exact_receipt_replay = bool(
            stored_delete is not None
            and stored_delete.request_hash == fingerprint
            and stored_delete.resource_type == "session_scope"
            and stored_delete.resource_id == session_id
            and auth.session_id == session_id
            and (stored_delete.expires_at is None or stored_delete.expires_at > now)
        )
        if exact_receipt_replay:
            replay = _idem_lookup(
                session,
                scope=scope,
                route=route,
                key=key,
                fingerprint=fingerprint,
            )
            if replay is not None:
                session.rollback()
                return _json_response(replay[0], replay[1])
        if auth.cleared_at is not None or auth.revoked_at is not None:
            raise ApiError(401, "SESSION_CLEARED", "The anonymous session has been cleared.")
        if auth.expires_at <= now:
            raise ApiError(401, "SESSION_EXPIRED", "The anonymous session token has expired.")
        if auth.session_id != session_id:
            raise ApiError(403, "FORBIDDEN", "A token may only clear its own session.")
        replay = _idem_lookup(session, scope=scope, route=route, key=key, fingerprint=fingerprint)
        if replay:
            session.rollback()
            return _json_response(replay[0], replay[1])

        # Phase 1: persist the logical deletion fence and content-free receipt.
        # Every other scoped writer validates this row in its before_flush fence.
        setting = session.scalar(
            select(DeviceSetting)
            .where(DeviceSetting.device_id == scope)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if setting is None:
            setting = DeviceSetting(
                device_id=scope,
                memory_enabled=False,
                consent_status="revoked",
                consent_version=0,
                policy_version=settings.memory_policy_version,
                consent_categories_json={
                    "episodic": False,
                    "semantic": False,
                    "preference": False,
                },
                updated_at=now,
                consent_updated_at=now,
            )
            session.add(setting)
        setting.cleared_at = now
        setting.delete_epoch = int(setting.delete_epoch or 0) + 1
        setting.memory_enabled = False
        setting.consent_status = "revoked"
        setting.device_credential_hash = None
        setting.updated_at = now
        setting.consent_updated_at = now
        for row in session.scalars(select(SessionRow).where(SessionRow.device_id == scope)).all():
            row.revoked_at = now
            row.cleared_at = now
        session.flush()

        trip_ids = list(session.scalars(select(Trip.trip_id).where(Trip.device_id == scope)).all())
        task_ids = list(
            session.scalars(select(TaskRow.task_id).where(TaskRow.device_id == scope)).all()
        )
        memory_ids = list(
            session.scalars(select(MemoryRow.memory_id).where(MemoryRow.device_id == scope)).all()
        )
        cleared_cache = int(
            session.scalar(
                select(func.count()).select_from(ToolCache).where(ToolCache.owner_key == scope)
            )
            or 0
        )
        pending_receipt = DeletionReceipt(
            deletion_id=new_id("del"),
            resource_type="session_scope",
            resource_id=session_id,
            status="pending_cleanup",
            logically_deleted=True,
            accepted_at=now,
            purge_deadline=now + timedelta(hours=24),
            cleared_categories=categories,
        )
        pending_body = pending_receipt.model_dump(mode="json")
        session.add(
            DeletionAudit(
                deletion_id=pending_receipt.deletion_id,
                device_id=scope,
                resource_type=pending_receipt.resource_type,
                resource_id=session_id,
                accepted_at=now,
                cleared_categories_json=categories,
                counts_json={
                    "trips": len(trip_ids),
                    "tasks": len(task_ids),
                    "memories": len(memory_ids),
                    "tool_cache_entries": cleared_cache,
                },
            )
        )
        _idem_store(
            session,
            scope=scope,
            route=route,
            key=key,
            fingerprint=fingerprint,
            resource_type="session_scope",
            resource_id=session_id,
            status_code=200,
            body=pending_body,
        )
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise ApiError(
            409,
            "IDEMPOTENCY_IN_PROGRESS",
            "Concurrent idempotent request is in progress.",
        ) from exc
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

    # Phase 2: physical cleanup happens only after the durable fence commit.
    completed_body = pending_body
    cleanup = database.session()
    cleanup.info["skip_scope_fence"] = True
    try:
        begin_write_transaction(cleanup, database.engine)
        _redact_memory_idempotency(cleanup, scope=scope, all_records=True)
        if task_ids:
            cleanup.execute(delete(TaskEvent).where(TaskEvent.task_id.in_(task_ids)))
            cleanup.execute(delete(TaskRow).where(TaskRow.task_id.in_(task_ids)))
        if trip_ids:
            cleanup.execute(delete(ChangeProposal).where(ChangeProposal.trip_id.in_(trip_ids)))
            cleanup.execute(delete(PlanVersion).where(PlanVersion.trip_id.in_(trip_ids)))
            cleanup.execute(delete(TripBriefVersion).where(TripBriefVersion.trip_id.in_(trip_ids)))
            cleanup.execute(delete(Trip).where(Trip.trip_id.in_(trip_ids)))
        cleanup.execute(delete(EvidenceItem).where(EvidenceItem.device_id == scope))
        cleanup.execute(delete(MemoryRow).where(MemoryRow.device_id == scope))
        cleanup.execute(
            delete(RagChunk).where(
                RagChunk.document_id.in_(
                    select(RagDocument.document_id).where(RagDocument.device_id == scope)
                )
            )
        )
        cleanup.execute(delete(RagDocument).where(RagDocument.device_id == scope))
        cleanup.execute(delete(ToolCache).where(ToolCache.owner_key == scope))
        cleanup.execute(
            delete(IdempotencyKey).where(
                IdempotencyKey.session_id == scope,
                ~(
                    ((IdempotencyKey.route == route) & (IdempotencyKey.key == key))
                    | (
                        (IdempotencyKey.resource_type == "memory")
                        & IdempotencyKey.route.in_(MEMORY_WRITE_IDEM_ROUTES)
                    )
                ),
            )
        )
        completed_receipt = pending_receipt.model_copy(update={"status": "completed"})
        completed_body = completed_receipt.model_dump(mode="json")
        stored_receipt = cleanup.scalar(
            select(IdempotencyKey).where(
                IdempotencyKey.session_id == scope,
                IdempotencyKey.route == route,
                IdempotencyKey.key == key,
            )
        )
        if stored_receipt is not None:
            stored_receipt.response_json = {"status_code": 200, "body": completed_body}
        cleanup.commit()
    except Exception as exc:  # noqa: BLE001
        cleanup.rollback()
        logger.error(
            "Session cleanup deferred scope=%s error_type=%s",
            scope,
            type(exc).__name__,
        )
    finally:
        cleanup.close()
    return _json_response(200, completed_body)


@router.post(
    "/trips/plan",
    response_model=TaskAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["Planning"],
    operation_id="createTripPlanTask",
)
def create_trip_plan(
    payload: TripPlanCreateRequest,
    request: Request,
    response: Response,
    auth: SessionRow = Depends(authenticate),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
) -> Any:
    key = _validate_idem(idempotency_key)
    _rate_task_write(request, auth)
    settings = _settings(request)
    _require_live_ready(settings)
    legacy_brief = legacy_brief_from_request(payload)
    _validate_plan_window(payload, legacy_brief, settings)
    database = _db(request)
    route = "POST /api/v1/trips/plan"
    fingerprint = _request_fingerprint(request, payload.model_dump(mode="json"))
    _release_expired_clarifications(database)
    session = database.session()
    try:
        begin_write_transaction(session, database.engine)
        replay = _idem_lookup(
            session, scope=auth.device_id, route=route, key=key, fingerprint=fingerprint
        )
        if replay:
            session.rollback()
            return _json_response(replay[0], replay[1], {"Location": replay[1]["status_url"]})
        active = _active_task(session, auth.device_id)
        if active:
            raise ApiError(
                409,
                "ACTIVE_TASK_CONFLICT",
                "Only one active task is allowed per anonymous device scope.",
                extra={"current_task_id": active.task_id, "current_status": active.status},
            )
        now = utcnow()
        trip: Trip | None = None
        if payload.trip_id:
            trip = session.scalar(
                select(Trip).where(
                    Trip.trip_id == payload.trip_id,
                    Trip.device_id == auth.device_id,
                )
            )
            if trip is None:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "Trip was not found.")
        if trip is None:
            trip = Trip(
                trip_id=new_id("trip"),
                session_id=auth.session_id,
                device_id=auth.device_id,
                title=f"{legacy_brief.get('destination') or '待确认目的地'} 旅行",
                status="active",
                current_plan_version=None,
                created_at=now,
                updated_at=now,
            )
            session.add(trip)
            session.flush()
        brief_version = (
            int(
                session.scalar(
                    select(func.coalesce(func.max(TripBriefVersion.version), 0)).where(
                        TripBriefVersion.trip_id == trip.trip_id
                    )
                )
                or 0
            )
            + 1
        )
        session.add(
            TripBriefVersion(
                trip_id=trip.trip_id,
                version=brief_version,
                brief_json=legacy_brief,
                raw_input=payload.raw_text,
                request_hash=fingerprint,
                created_at=now,
            )
        )
        task = TaskRow(
            task_id=new_id("task"),
            trip_id=trip.trip_id,
            proposal_id=None,
            session_id=auth.session_id,
            device_id=auth.device_id,
            kind="plan",
            status="queued",
            active_key=auth.device_id,
            idempotency_key=key,
            request_hash=fingerprint,
            request_payload={
                "brief": legacy_brief,
                "brief_version": brief_version,
                "contract_brief": payload.brief.model_dump(mode="json") if payload.brief else None,
            },
            graph_state={},
            attempt=0,
            max_attempts=settings.worker_max_attempts,
            status_version=1,
            available_at=now,
            progress=0.0,
            metrics_json={},
            trace_id=new_id("trace"),
            retry_of_task_id=payload.retry_of_task_id,
            created_at=now,
            updated_at=now,
        )
        session.add(task)
        session.flush()
        accepted = TaskAccepted(**task_accepted_contract(task)).model_dump(mode="json")
        _idem_store(
            session,
            scope=auth.device_id,
            route=route,
            key=key,
            fingerprint=fingerprint,
            resource_type="task",
            resource_id=task.task_id,
            status_code=202,
            body=accepted,
        )
        append_event(
            session,
            task,
            event="task.queued",
            node="normalize_input",
            payload={"kind": "initial_plan", "trip_id": trip.trip_id},
            attempt=1,
        )
        session.commit()
        response.headers["Location"] = accepted["status_url"]
        _worker(request).wake()
        return TaskAccepted(**accepted)
    except IntegrityError as exc:
        session.rollback()
        with database.session() as retry_session:
            replay = _idem_lookup(
                retry_session,
                scope=auth.device_id,
                route="POST /api/v1/trips/plan",
                key=key,
                fingerprint=fingerprint,
            )
            if replay:
                return _json_response(replay[0], replay[1], {"Location": replay[1]["status_url"]})
        raise ApiError(
            409,
            "ACTIVE_TASK_CONFLICT",
            "A concurrent request already created the active task.",
        ) from exc
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.get(
    "/tasks/{task_id}",
    response_model=TaskSnapshot,
    tags=["Planning"],
    operation_id="getTask",
)
def get_task(
    task_id: str, request: Request, auth: SessionRow = Depends(authenticate)
) -> TaskSnapshot:
    with _db(request).session() as session:
        task = _owned_task(session, task_id, auth.device_id)
        return task_snapshot_contract(session, task, _settings(request))


@router.get(
    "/tasks/{task_id}/events",
    tags=["Planning"],
    operation_id="streamTaskEvents",
)
async def stream_task_events(
    task_id: str,
    request: Request,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    after_seq: int = Query(default=0, ge=0),
    once: bool = Query(default=False),
    auth: SessionRow = Depends(authenticate),
) -> StreamingResponse:
    _rate_sse(request, auth)
    database = _db(request)
    settings = _settings(request)
    cursor = after_seq
    if last_event_id is not None:
        try:
            cursor = int(last_event_id)
        except ValueError as exc:
            raise ApiError(400, "BAD_REQUEST", "Last-Event-ID must be an integer.") from exc
        if cursor < 0:
            raise ApiError(400, "BAD_REQUEST", "Last-Event-ID must be non-negative.")
    with database.session() as session:
        _owned_task(session, task_id, auth.device_id)

    async def stream():
        nonlocal cursor
        heartbeat_at = time.monotonic()
        while True:
            if await request.is_disconnected():
                return
            with database.session() as session:
                task = session.scalar(
                    select(TaskRow).where(
                        TaskRow.task_id == task_id, TaskRow.device_id == auth.device_id
                    )
                )
                if task is None:
                    return
                events = [
                    row
                    for row in list_events(session, task_id, cursor)
                    if row.event in ALLOWED_EVENTS
                ]
                task_status = task.status
            if events:
                for row in events:
                    cursor = row.seq
                    data = event_to_dict(row)
                    data["node"] = data.get("node") or "normalize_input"
                    yield (
                        f"id: {row.seq}\n"
                        f"event: {row.event}\n"
                        f"data: {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}\n\n"
                    )
                    heartbeat_at = time.monotonic()
                    if row.event in TERMINAL_TASK_EVENTS:
                        return
                if once:
                    # A once replay returns the current durable tail even if non-terminal.
                    with database.session() as session:
                        latest = session.scalar(
                            select(func.coalesce(func.max(TaskEvent.seq), 0)).where(
                                TaskEvent.task_id == task_id
                            )
                        )
                    if cursor >= int(latest or 0):
                        return
                continue
            if once or task_status in TERMINAL_STATUSES:
                return
            if time.monotonic() - heartbeat_at >= settings.sse_heartbeat_seconds:
                yield ": heartbeat\n\n"
                heartbeat_at = time.monotonic()
            import asyncio

            await asyncio.sleep(settings.sse_poll_interval)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post(
    "/tasks/{task_id}/clarify",
    response_model=TaskAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["Planning"],
    operation_id="answerTaskClarification",
)
def clarify_task(
    task_id: str,
    payload: ClarificationSubmitRequest,
    request: Request,
    response: Response,
    auth: SessionRow = Depends(authenticate),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
) -> Any:
    key = _validate_idem(idempotency_key)
    _rate_task_write(request, auth)
    database = _db(request)
    route = "POST /api/v1/tasks/{task_id}/clarify"
    fingerprint = _request_fingerprint(request, payload.model_dump(mode="json"))
    session = database.session()
    try:
        begin_write_transaction(session, database.engine)
        replay = _idem_lookup(
            session, scope=auth.device_id, route=route, key=key, fingerprint=fingerprint
        )
        if replay:
            session.rollback()
            return _json_response(replay[0], replay[1])
        task = session.scalar(_lock(database, select(TaskRow).where(TaskRow.task_id == task_id)))
        if task is None or task.device_id != auth.device_id:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "Task was not found.")
        if task.answer_id == payload.answer_id:
            accepted = TaskAccepted(**_accepted_fields(task, "queued")).model_dump(mode="json")
            session.rollback()
            return _json_response(202, accepted)
        now = utcnow()
        pending = task.pending_interrupt or {}
        if task.status == "awaiting_input" and pending.get("expires_at"):
            expiry_raw = pending["expires_at"]
            expiry = (
                expiry_raw.replace(tzinfo=None)
                if isinstance(expiry_raw, datetime)
                else datetime.fromisoformat(str(expiry_raw).replace("Z", "+00:00")).replace(
                    tzinfo=None
                )
            )
            if expiry <= now:
                task.status = "expired"
                task.active_key = None
                task.pending_interrupt = None
                task.completed_at = now
                task.status_version += 1
                task.updated_at = now
                append_event(
                    session,
                    task,
                    event="task.expired",
                    node="clarify",
                    payload={"reason": "clarification_timeout"},
                )
                session.commit()
                raise ApiError(
                    409,
                    "CLARIFY_EXPIRED",
                    "Clarification expired; create a new task.",
                    extra={"current_status": "expired"},
                )
        if task.status != "awaiting_input":
            raise ApiError(
                409,
                "TASK_NOT_AWAITING_INPUT",
                "Task is not awaiting clarification.",
                extra={"current_status": task.status},
            )
        if payload.interrupt_id != pending.get("interrupt_id"):
            raise ApiError(
                409,
                "INVALID_STATE_TRANSITION",
                "interrupt_id does not match the active clarification.",
                extra={"current_status": task.status},
            )
        questions = {item["question_id"]: item for item in pending.get("questions") or []}
        answers_map: dict[str, Any] = {}
        for answer in payload.answers:
            question = questions.get(answer.question_id)
            if question is None:
                raise ApiError(422, "VALIDATION_ERROR", "Unknown question_id.")
            if answer.skipped:
                if question.get("required", True):
                    raise ApiError(
                        422, "VALIDATION_ERROR", "Required clarification cannot be skipped."
                    )
                continue
            raw_value: Any = answer.text
            if raw_value is None and answer.choice_ids:
                raw_value = answer.choice_ids[0]
            if raw_value is None:
                raise ApiError(422, "VALIDATION_ERROR", "Clarification answer text is required.")
            field = answer.question_id.removeprefix("q_")
            if field == "end_date" and re.fullmatch(r"\d+", str(raw_value).strip()):
                answers_map["days"] = int(str(raw_value).strip())
            elif question["type"] == "integer":
                try:
                    answers_map[field] = int(str(raw_value))
                except ValueError as exc:
                    raise ApiError(422, "VALIDATION_ERROR", "Answer must be an integer.") from exc
            elif question["type"] == "number":
                try:
                    answers_map[field] = float(str(raw_value))
                except ValueError as exc:
                    raise ApiError(422, "VALIDATION_ERROR", "Answer must be numeric.") from exc
            else:
                answers_map[field] = str(raw_value)
        missing = [
            qid
            for qid, question in questions.items()
            if question.get("required", True) and qid.removeprefix("q_") not in answers_map
        ]
        if missing:
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                "Required clarification answers are missing.",
                extra={"missing_question_ids": missing},
            )
        raw_brief = dict(task.request_payload.get("brief") or {})
        try:
            normalized = normalize_brief(raw_brief, answers_map)
        except (ValueError, TypeError) as exc:
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                f"Invalid clarification answers: {exc}",
                field_errors=[
                    {
                        "path": "/answers",
                        "code": "CLARIFICATION_VALUE_INVALID",
                        "message": str(exc),
                    }
                ],
            ) from exc
        window_errors = date_window_errors(
            normalized.get("start_date"),
            normalized.get("end_date"),
            days=normalized.get("days"),
            max_days=_settings(request).max_trip_days,
        )
        if window_errors:
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                "Clarification produced an invalid trip window.",
                field_errors=[
                    {**error, "path": f"/answers{error['path']}"} for error in window_errors
                ],
            )
        if normalized.get("missing_questions"):
            raise ApiError(422, "VALIDATION_ERROR", "Clarification answers are incomplete.")
        graph_state = dict(task.graph_state or {})
        graph_state["answers"] = answers_map
        task.graph_state = graph_state
        task.answer_id = payload.answer_id
        task.status = "queued"
        task.pending_interrupt = None
        task.available_at = now
        task.status_version += 1
        task.updated_at = now
        accepted = TaskAccepted(**_accepted_fields(task, "queued")).model_dump(mode="json")
        _idem_store(
            session,
            scope=auth.device_id,
            route=route,
            key=key,
            fingerprint=fingerprint,
            resource_type="task",
            resource_id=task.task_id,
            status_code=202,
            body=accepted,
        )
        session.commit()
        response.headers["Location"] = accepted["status_url"]
        _worker(request).wake()
        return _json_response(202, accepted)
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _accepted_fields(task: TaskRow, status_value: str | None = None) -> dict[str, Any]:
    body = task_accepted_contract(task)
    if status_value:
        body["status"] = status_value
    return body


@router.post(
    "/tasks/{task_id}/cancel",
    response_model=CancelTaskAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["Planning"],
    operation_id="cancelTask",
)
def cancel_task(
    task_id: str,
    request: Request,
    response: Response,
    auth: SessionRow = Depends(authenticate),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
) -> Any:
    key = _validate_idem(idempotency_key)
    _rate_task_write(request, auth)
    database = _db(request)
    route = "POST /api/v1/tasks/{task_id}/cancel"
    fingerprint = _request_fingerprint(request, {})
    with database.session() as session:
        replay = _idem_lookup(
            session, scope=auth.device_id, route=route, key=key, fingerprint=fingerprint
        )
        if replay:
            return _json_response(replay[0], replay[1])
    accepted: dict[str, CancelTaskAccepted] = {}

    def finalize_cancel(session: Any, result: dict[str, Any]) -> None:
        body = CancelTaskAccepted(
            task_id=result["task_id"],
            status=result["status"],
            cancel_requested_at=result["cancel_requested_at"],
            status_url=result["status_url"],
            events_url=result["events_url"],
        )
        accepted["body"] = body
        _idem_store(
            session,
            scope=auth.device_id,
            route=route,
            key=key,
            fingerprint=fingerprint,
            resource_type="task",
            resource_id=task_id,
            status_code=202,
            body=body.model_dump(mode="json"),
        )

    try:
        result = request_task_cancellation(
            database,
            task_id=task_id,
            device_id=auth.device_id,
            finalize=finalize_cancel,
            replay=lambda replay_session: _idem_lookup(
                replay_session,
                scope=auth.device_id,
                route=route,
                key=key,
                fingerprint=fingerprint,
            ),
        )
    except IntegrityError as exc:
        with database.session() as replay_session:
            replay = _idem_lookup(
                replay_session,
                scope=auth.device_id,
                route=route,
                key=key,
                fingerprint=fingerprint,
            )
            if replay:
                return _json_response(replay[0], replay[1], {"Location": replay[1]["status_url"]})
        raise ApiError(
            409,
            "IDEMPOTENCY_IN_PROGRESS",
            "Concurrent idempotent cancellation is in progress.",
        ) from exc
    if isinstance(result, tuple):
        return _json_response(result[0], result[1], {"Location": result[1]["status_url"]})
    body = accepted["body"]
    response.headers["Location"] = body.status_url
    _worker(request).wake()
    return body


@router.get(
    "/trips/{trip_id}",
    response_model=TripSnapshot,
    tags=["Trips"],
    operation_id="getTrip",
)
def get_trip(
    trip_id: str,
    request: Request,
    response: Response,
    version: int | None = Query(default=None, ge=1),
    if_none_match: str | None = Header(default=None, alias="If-None-Match"),
    auth: SessionRow = Depends(authenticate),
) -> Any:
    with _db(request).session() as session:
        trip = _owned_trip(session, trip_id, auth.device_id)
        snapshot = trip_snapshot_contract(
            session, trip, settings=_settings(request), requested_version=version
        )
        response.headers["ETag"] = snapshot.etag
        if if_none_match == snapshot.etag:
            return Response(status_code=304, headers={"ETag": snapshot.etag})
        return snapshot


@router.get(
    "/trips/{trip_id}/versions",
    response_model=VersionList,
    tags=["Trips"],
    operation_id="listTripVersions",
)
def list_trip_versions(
    trip_id: str,
    request: Request,
    cursor: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    auth: SessionRow = Depends(authenticate),
) -> VersionList:
    try:
        offset = (
            int(base64.urlsafe_b64decode(cursor.encode("ascii")).decode("ascii")) if cursor else 0
        )
        if offset < 0:
            raise ValueError
    except Exception as exc:  # noqa: BLE001
        raise ApiError(400, "INVALID_CURSOR", "cursor is invalid.") from exc
    with _db(request).session() as session:
        trip = _owned_trip(session, trip_id, auth.device_id)
        rows = list(
            session.scalars(
                select(PlanVersion)
                .where(PlanVersion.trip_id == trip_id)
                .order_by(PlanVersion.version.desc())
                .offset(offset)
                .limit(limit + 1)
            ).all()
        )
        has_more = len(rows) > limit
        rows = rows[:limit]
        next_cursor = (
            base64.urlsafe_b64encode(str(offset + limit).encode("ascii"))
            .decode("ascii")
            .rstrip("=")
            if has_more
            else None
        )
        return VersionList(
            items=[version_summary_from_row(row, trip) for row in rows],
            next_cursor=next_cursor,
        )


def _legacy_ops(payload: EditProposalCreateRequest) -> list[dict[str, Any]]:
    ops: list[dict[str, Any]] = []
    for op in payload.ops:
        data = op.model_dump(mode="json")
        kind = op.type
        target = op.target_item_id or op.item_id or op.day_id
        day_no = None
        if op.day_id and re.fullmatch(r"day_(\d+)", op.day_id):
            day_no = int(op.day_id.split("_", 1)[1])
        if kind == "add_item":
            name = op.payload.get("name") or op.payload.get("title")
            ops.append(
                {
                    "type": "add",
                    "target": name,
                    "item": {"name": name, **op.payload},
                    "day": day_no or op.payload.get("day", 1),
                }
            )
        elif kind == "remove_item":
            ops.append({"type": "remove", "target": target})
        elif kind == "replace_item":
            ops.append(
                {
                    "type": "replace",
                    "target": target,
                    "replacement": op.payload.get("name")
                    or op.payload.get("title")
                    or op.payload.get("replacement"),
                }
            )
        elif kind == "move_item":
            new_day = op.payload.get("day")
            if not new_day and op.day_id:
                new_day = day_no
            ops.append({"type": "move", "target": target, "new_day": new_day})
        elif kind == "lock_item":
            ops.append({"type": "lock", "target": target})
        elif kind == "unlock_item":
            ops.append({"type": "unlock", "target": target})
        elif kind == "set_preference":
            ops.append({"type": "set_preference", "value": op.payload})
        elif kind == "set_transport":
            ops.append({"type": "set_transport", "value": op.payload})
        else:
            ops.append({"type": "unresolved_instruction", **data})
    return ops


@router.post(
    "/trips/{trip_id}/edit-proposals",
    response_model=TaskAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["Trips"],
    operation_id="createEditProposalTask",
)
def create_edit_proposal(
    trip_id: str,
    payload: EditProposalCreateRequest,
    request: Request,
    response: Response,
    auth: SessionRow = Depends(authenticate),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
) -> Any:
    key = _validate_idem(idempotency_key)
    _rate_task_write(request, auth)
    settings = _settings(request)
    _require_live_ready(settings)
    database = _db(request)
    route = "POST /api/v1/trips/{trip_id}/edit-proposals"
    fingerprint = _request_fingerprint(request, payload.model_dump(mode="json"))
    _release_expired_clarifications(database)
    session = database.session()
    try:
        begin_write_transaction(session, database.engine)
        replay = _idem_lookup(
            session, scope=auth.device_id, route=route, key=key, fingerprint=fingerprint
        )
        if replay:
            session.rollback()
            return _json_response(replay[0], replay[1], {"Location": replay[1]["status_url"]})
        trip = session.scalar(
            select(Trip).where(Trip.trip_id == trip_id, Trip.device_id == auth.device_id)
        )
        if trip is None:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "Trip was not found.")
        if trip.current_plan_version is None:
            raise ApiError(
                409,
                "INVALID_STATE_TRANSITION",
                "A confirmed plan is required before editing.",
                extra={"current_status": trip.status},
            )
        now = utcnow()
        _expire_proposals(session, trip_id, now)
        latest = session.scalar(
            select(PlanVersion).where(
                PlanVersion.trip_id == trip_id,
                PlanVersion.version == trip.current_plan_version,
            )
        )
        if payload.base_version != trip.current_plan_version:
            raise ApiError(
                412,
                "PLAN_VERSION_CONFLICT",
                "base_version does not match the current plan version.",
                extra={
                    "expected_version": payload.base_version,
                    "latest_version": trip.current_plan_version,
                    "latest_etag": f'"plan-{trip.current_plan_version}"',
                    "latest_trip_url": f"/api/v1/trips/{trip_id}",
                    "latest_diff_available": bool(latest),
                },
            )
        active = _active_task(session, auth.device_id, trip_id)
        if active:
            raise ApiError(
                409,
                "ACTIVE_TASK_CONFLICT",
                "This trip already has an active task.",
                extra={"current_task_id": active.task_id, "current_status": active.status},
            )
        ready_rows = list(
            session.scalars(
                select(ChangeProposal).where(
                    ChangeProposal.trip_id == trip_id,
                    ChangeProposal.status == "ready",
                )
            ).all()
        )
        for ready in ready_rows:
            ready.status = "superseded"
            ready.active_key = None
            ready.updated_at = now
        proposal_id = new_id("prop")
        task_id = new_id("task")
        legacy_ops = _legacy_ops(payload)
        task = TaskRow(
            task_id=task_id,
            trip_id=trip_id,
            proposal_id=proposal_id,
            session_id=auth.session_id,
            device_id=auth.device_id,
            kind="edit",
            status="queued",
            active_key=auth.device_id,
            idempotency_key=key,
            request_hash=fingerprint,
            request_payload={
                "instruction": payload.instruction,
                "ops": legacy_ops,
                "contract_ops": [op.model_dump(mode="json") for op in payload.ops],
                "preserve_locked": payload.preserve_locked,
            },
            graph_state={},
            attempt=0,
            max_attempts=settings.worker_max_attempts,
            status_version=1,
            available_at=now,
            progress=0.0,
            metrics_json={},
            trace_id=new_id("trace"),
            created_at=now,
            updated_at=now,
        )
        proposal = ChangeProposal(
            proposal_id=proposal_id,
            trip_id=trip_id,
            task_id=task_id,
            base_version=payload.base_version,
            instruction=payload.instruction,
            ops_json=[op.model_dump(mode="json") for op in payload.ops],
            active_key=trip_id,
            status="generating",
            candidate_json=None,
            diff_json=[],
            validation_json={},
            created_at=now,
            updated_at=now,
            expires_at=now + timedelta(seconds=settings.proposal_ttl_seconds),
        )
        session.add_all([proposal, task])
        session.flush()
        accepted = TaskAccepted(**task_accepted_contract(task)).model_dump(mode="json")
        _idem_store(
            session,
            scope=auth.device_id,
            route=route,
            key=key,
            fingerprint=fingerprint,
            resource_type="proposal",
            resource_id=proposal_id,
            status_code=202,
            body=accepted,
        )
        append_event(
            session,
            task,
            event="task.queued",
            node="resolve_change",
            payload={"kind": "edit_proposal", "proposal_id": proposal_id},
            attempt=1,
        )
        session.commit()
        response.headers["Location"] = accepted["status_url"]
        _worker(request).wake()
        return TaskAccepted(**accepted)
    except IntegrityError as exc:
        session.rollback()
        with database.session() as retry_session:
            replay = _idem_lookup(
                retry_session,
                scope=auth.device_id,
                route="POST /api/v1/trips/{trip_id}/edit-proposals",
                key=key,
                fingerprint=fingerprint,
            )
            if replay:
                return _json_response(replay[0], replay[1], {"Location": replay[1]["status_url"]})
        raise ApiError(
            409,
            "ACTIVE_TASK_CONFLICT",
            "A concurrent request already created an active task or proposal.",
        ) from exc
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _get_proposal_row(session: Any, trip_id: str, proposal_id: str, scope: str) -> ChangeProposal:
    proposal = session.scalar(
        select(ChangeProposal).where(
            ChangeProposal.proposal_id == proposal_id,
            ChangeProposal.trip_id == trip_id,
        )
    )
    trip = session.get(Trip, trip_id)
    if proposal is None or trip is None or trip.device_id != scope:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Edit proposal was not found.")
    return proposal


@router.get(
    "/trips/{trip_id}/edit-proposals/{proposal_id}",
    response_model=EditProposal,
    tags=["Trips"],
    operation_id="getEditProposal",
)
def get_edit_proposal(
    trip_id: str,
    proposal_id: str,
    request: Request,
    auth: SessionRow = Depends(authenticate),
) -> EditProposal:
    database = _db(request)
    session = database.session()
    try:
        begin_write_transaction(session, database.engine)
        proposal = _get_proposal_row(session, trip_id, proposal_id, auth.device_id)
        expired = _expire_proposals(session, trip_id, utcnow())
        if expired:
            session.commit()
            proposal = _get_proposal_row(session, trip_id, proposal_id, auth.device_id)
        else:
            session.rollback()
        return proposal_contract(session, proposal, settings=_settings(request))
    finally:
        session.close()


@router.post(
    "/trips/{trip_id}/edit-proposals/{proposal_id}/confirm",
    response_model=ProposalCommitResult,
    tags=["Trips"],
    operation_id="confirmEditProposal",
)
def confirm_edit_proposal(
    trip_id: str,
    proposal_id: str,
    payload: ConfirmProposalRequest,
    request: Request,
    response: Response,
    auth: SessionRow = Depends(authenticate),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    if_match: str | None = Header(default=None, alias="If-Match"),
) -> Any:
    key = _validate_idem(idempotency_key)
    _rate_proposal_write(request, auth)
    if not if_match:
        raise ApiError(412, "ETAG_REQUIRED", "If-Match is required to confirm a proposal.")
    if not PLAN_ETAG_RE.fullmatch(if_match):
        raise ApiError(400, "BAD_REQUEST", 'If-Match must use "plan-<version>".')
    header_version = int(if_match.split("-", 1)[1].strip('"'))
    if header_version != payload.expected_current_plan_version:
        raise ApiError(
            422,
            "VERSION_FIELDS_MISMATCH",
            "If-Match and expected_current_plan_version must match.",
            field_errors=[
                {
                    "path": "/expected_current_plan_version",
                    "code": "VERSION_FIELDS_MISMATCH",
                    "message": "Header and body plan versions differ.",
                }
            ],
        )
    database = _db(request)
    settings = _settings(request)
    route = "POST /api/v1/trips/{trip_id}/edit-proposals/{proposal_id}/confirm"
    fingerprint = _request_fingerprint(
        request, payload.model_dump(mode="json"), {"if_match": if_match}
    )
    session = database.session()
    try:
        begin_write_transaction(session, database.engine)
        replay = _idem_lookup(
            session, scope=auth.device_id, route=route, key=key, fingerprint=fingerprint
        )
        if replay:
            body = replay[1]
            body["replayed"] = True
            session.rollback()
            return _json_response(200, body, {"ETag": body["trip"]["etag"]})
        proposal = session.scalar(
            _lock(database, select(ChangeProposal).where(ChangeProposal.proposal_id == proposal_id))
        )
        trip = session.scalar(_lock(database, select(Trip).where(Trip.trip_id == trip_id)))
        if (
            proposal is None
            or trip is None
            or proposal.trip_id != trip_id
            or trip.device_id != auth.device_id
        ):
            raise ApiError(404, "RESOURCE_NOT_FOUND", "Edit proposal was not found.")
        now = utcnow()
        if proposal.status == "ready" and proposal.expires_at <= now:
            proposal.status = "expired"
            proposal.active_key = None
            proposal.updated_at = now
            session.commit()
            raise ApiError(
                409,
                "PROPOSAL_EXPIRED",
                "The edit proposal has expired and was not applied.",
                extra={"current_status": "expired"},
            )
        if proposal.status != "ready":
            state_code = {
                "superseded": "PROPOSAL_SUPERSEDED",
                "expired": "PROPOSAL_EXPIRED",
            }.get(proposal.status, "PROPOSAL_STATE_CONFLICT")
            raise ApiError(
                409,
                state_code,
                "Only a ready proposal can be confirmed.",
                extra={
                    "current_status": proposal.status,
                    "latest_version": trip.current_plan_version,
                },
            )
        latest_version = trip.current_plan_version
        if header_version != latest_version or proposal.base_version != latest_version:
            raise ApiError(
                412,
                "PLAN_VERSION_CONFLICT",
                "The trip changed after this proposal was created.",
                extra={
                    "expected_version": header_version,
                    "latest_version": latest_version,
                    "latest_etag": f'"plan-{latest_version}"',
                    "latest_trip_url": f"/api/v1/trips/{trip_id}",
                    "latest_diff_available": True,
                },
            )
        validation = proposal.validation_json or {}
        if not validation.get("passed"):
            raise ApiError(
                409,
                "PROPOSAL_STATE_CONFLICT",
                "Proposal did not pass deterministic validation.",
                extra={"current_status": proposal.status},
            )
        candidate = dict(proposal.candidate_json or {})
        new_version = int(latest_version or 0) + 1
        candidate["version"] = new_version
        candidate["status"] = "confirmed"
        candidate["source"] = "edit_proposal"
        candidate["source_proposal_id"] = proposal_id
        candidate["committed_at"] = now.isoformat()
        row = PlanVersion(
            trip_id=trip_id,
            version=new_version,
            brief_version=1,
            snapshot_json=candidate,
            evidence_json=list(candidate.get("evidence") or []),
            validation_json=validation,
            created_by_task_id=proposal.task_id,
            source_proposal_id=proposal_id,
            created_at=now,
        )
        session.add(row)
        trip.current_plan_version = new_version
        trip.updated_at = now
        proposal.status = "confirmed"
        proposal.active_key = None
        proposal.updated_at = now
        write_episodic_memory(
            session,
            device_id=auth.device_id,
            session_id=auth.session_id,
            trip_id=trip_id,
            version=new_version,
            summary=f"{trip.title} v{new_version} 已确认编辑：{proposal.instruction or '结构化调整'}。",
            source_ref=f"proposal:{proposal_id}:plan_version:{new_version}",
            default_enabled=settings.memory_default_enabled,
            retention_days=min(
                settings.memory_episodic_ttl_days,
                settings.memory_retention_days,
            ),
            max_rows=settings.max_memory_rows,
        )
        session.flush()
        result = ProposalCommitResult(
            proposal=proposal_contract(session, proposal, settings=settings),
            trip=trip_snapshot_contract(session, trip, settings=settings),
            committed_version=new_version,
            replayed=False,
        )
        body = result.model_dump(mode="json")
        _idem_store(
            session,
            scope=auth.device_id,
            route=route,
            key=key,
            fingerprint=fingerprint,
            resource_type="plan_version",
            resource_id=str(new_version),
            status_code=200,
            body=body,
        )
        # Version, current pointer, proposal terminal state and receipt commit atomically.
        session.commit()
        response.headers["ETag"] = result.trip.etag
        return result
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.post(
    "/trips/{trip_id}/edit-proposals/{proposal_id}/reject",
    response_model=EditProposal,
    tags=["Trips"],
    operation_id="rejectEditProposal",
)
def reject_edit_proposal(
    trip_id: str,
    proposal_id: str,
    payload: RejectProposalRequest,
    request: Request,
    auth: SessionRow = Depends(authenticate),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
) -> Any:
    key = _validate_idem(idempotency_key)
    _rate_proposal_write(request, auth)
    database = _db(request)
    route = "POST /api/v1/trips/{trip_id}/edit-proposals/{proposal_id}/reject"
    fingerprint = _request_fingerprint(request, payload.model_dump(mode="json"))
    session = database.session()
    try:
        begin_write_transaction(session, database.engine)
        replay = _idem_lookup(
            session, scope=auth.device_id, route=route, key=key, fingerprint=fingerprint
        )
        if replay:
            session.rollback()
            return _json_response(replay[0], replay[1])
        proposal = session.scalar(
            _lock(database, select(ChangeProposal).where(ChangeProposal.proposal_id == proposal_id))
        )
        trip = session.get(Trip, trip_id)
        if (
            proposal is None
            or trip is None
            or proposal.trip_id != trip_id
            or trip.device_id != auth.device_id
        ):
            raise ApiError(404, "RESOURCE_NOT_FOUND", "Edit proposal was not found.")
        now = utcnow()
        if proposal.status == "ready" and proposal.expires_at <= now:
            proposal.status = "expired"
            proposal.active_key = None
            proposal.updated_at = now
            session.commit()
            raise ApiError(
                409,
                "PROPOSAL_EXPIRED",
                "The edit proposal has expired.",
                extra={"current_status": "expired"},
            )
        if proposal.status not in {"ready", "rejected"}:
            state_code = {
                "superseded": "PROPOSAL_SUPERSEDED",
                "expired": "PROPOSAL_EXPIRED",
            }.get(proposal.status, "PROPOSAL_STATE_CONFLICT")
            raise ApiError(
                409,
                state_code,
                "Only a ready proposal can be rejected.",
                extra={"current_status": proposal.status},
            )
        if proposal.status == "ready":
            proposal.status = "rejected"
            proposal.active_key = None
            proposal.updated_at = now
        session.flush()
        result = proposal_contract(session, proposal, settings=_settings(request))
        body = result.model_dump(mode="json")
        _idem_store(
            session,
            scope=auth.device_id,
            route=route,
            key=key,
            fingerprint=fingerprint,
            resource_type="proposal",
            resource_id=proposal_id,
            status_code=200,
            body=body,
        )
        session.commit()
        return result
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.post(
    "/trips/{trip_id}/versions/{version}/restore",
    response_model=RestoreVersionResult,
    status_code=status.HTTP_201_CREATED,
    tags=["Trips"],
    operation_id="restoreTripVersion",
)
def restore_version(
    trip_id: str,
    version: int,
    payload: RestoreVersionRequest,
    request: Request,
    response: Response,
    auth: SessionRow = Depends(authenticate),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    if_match: str | None = Header(default=None, alias="If-Match"),
) -> Any:
    key = _validate_idem(idempotency_key)
    _rate_proposal_write(request, auth)
    if not if_match:
        raise ApiError(412, "ETAG_REQUIRED", "If-Match is required to restore a version.")
    if not PLAN_ETAG_RE.fullmatch(if_match):
        raise ApiError(400, "BAD_REQUEST", 'If-Match must use "plan-<version>".')
    header_version = int(if_match.split("-", 1)[1].strip('"'))
    if header_version != payload.expected_current_plan_version:
        raise ApiError(
            422,
            "VERSION_FIELDS_MISMATCH",
            "If-Match and expected_current_plan_version must match.",
        )
    database = _db(request)
    settings = _settings(request)
    route = "POST /api/v1/trips/{trip_id}/versions/{version}/restore"
    fingerprint = _request_fingerprint(
        request, payload.model_dump(mode="json"), {"if_match": if_match}
    )
    _release_expired_clarifications(database)
    session = database.session()
    try:
        begin_write_transaction(session, database.engine)
        replay = _idem_lookup(
            session, scope=auth.device_id, route=route, key=key, fingerprint=fingerprint
        )
        if replay:
            body = replay[1]
            body["replayed"] = True
            session.rollback()
            return _json_response(201, body, {"ETag": body["trip"]["etag"]})
        trip = session.scalar(_lock(database, select(Trip).where(Trip.trip_id == trip_id)))
        if trip is None or trip.device_id != auth.device_id:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "Trip was not found.")
        source = session.scalar(
            select(PlanVersion).where(
                PlanVersion.trip_id == trip_id,
                PlanVersion.version == version,
            )
        )
        if source is None:
            raise ApiError(404, "RESTORE_TARGET_NOT_FOUND", "The source version was not found.")
        now = utcnow()
        _expire_proposals(session, trip_id, now)
        active = _active_task(session, auth.device_id, trip_id)
        if active:
            raise ApiError(
                409,
                "ACTIVE_TASK_CONFLICT",
                "An active task prevents restoring a version.",
                extra={"current_task_id": active.task_id, "current_status": active.status},
            )
        pending = session.scalar(
            select(ChangeProposal).where(
                ChangeProposal.trip_id == trip_id,
                ChangeProposal.active_key.is_not(None),
                ChangeProposal.status.in_(("generating", "ready")),
            )
        )
        if pending:
            raise ApiError(
                409,
                "PROPOSAL_STATE_CONFLICT",
                "Resolve the active proposal before restoring a version.",
                extra={"current_status": pending.status, "proposal_id": pending.proposal_id},
            )
        if header_version != trip.current_plan_version:
            raise ApiError(
                412,
                "PLAN_VERSION_CONFLICT",
                "The current version changed.",
                extra={
                    "expected_version": header_version,
                    "latest_version": trip.current_plan_version,
                    "latest_etag": f'"plan-{trip.current_plan_version}"',
                    "latest_trip_url": f"/api/v1/trips/{trip_id}",
                    "latest_diff_available": True,
                },
            )
        if version == trip.current_plan_version:
            raise ApiError(
                409,
                "RESTORE_NOOP",
                "The requested version is already current.",
                extra={"current_status": "current", "latest_version": trip.current_plan_version},
            )
        previous = trip.current_plan_version
        new_version = int(previous or 0) + 1
        snapshot = dict(source.snapshot_json)
        snapshot["version"] = new_version
        snapshot["status"] = "confirmed"
        snapshot["source"] = "restore"
        snapshot["restored_from_version"] = version
        snapshot["committed_at"] = now.isoformat()
        row = PlanVersion(
            trip_id=trip_id,
            version=new_version,
            brief_version=source.brief_version,
            snapshot_json=snapshot,
            evidence_json=list(source.evidence_json or []),
            validation_json=dict(source.validation_json or {}),
            created_by_task_id=None,
            source_proposal_id=None,
            restored_from_version=version,
            created_at=now,
        )
        session.add(row)
        trip.current_plan_version = new_version
        trip.updated_at = now
        write_episodic_memory(
            session,
            device_id=auth.device_id,
            session_id=auth.session_id,
            trip_id=trip_id,
            version=new_version,
            summary=f"{trip.title} 从 v{version} 恢复生成 v{new_version}：{payload.reason}",
            source_ref=f"restore:{version}:to:{new_version}",
            default_enabled=settings.memory_default_enabled,
            retention_days=min(
                settings.memory_episodic_ttl_days,
                settings.memory_retention_days,
            ),
            max_rows=settings.max_memory_rows,
        )
        session.flush()
        result = RestoreVersionResult(
            trip=trip_snapshot_contract(session, trip, settings=settings),
            committed_version=new_version,
            restored_from=version,
            replayed=False,
        )
        body = result.model_dump(mode="json")
        _idem_store(
            session,
            scope=auth.device_id,
            route=route,
            key=key,
            fingerprint=fingerprint,
            resource_type="plan_version",
            resource_id=str(new_version),
            status_code=201,
            body=body,
        )
        session.commit()
        response.headers["ETag"] = result.trip.etag
        return result
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.post(
    "/rag/search",
    response_model=RagSearchResponse,
    tags=["RAG"],
    operation_id="searchControlledKnowledge",
)
def rag_search(
    payload: RagSearchRequest,
    request: Request,
    auth: SessionRow = Depends(authenticate),
) -> RagSearchResponse:
    _rate_rag_search(request, auth)
    with _db(request).session() as session:
        return search_contract(_settings(request), session, payload, device_scope_id=auth.device_id)


def require_admin(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(admin_bearer),
) -> str:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise ApiError(
            401,
            "ADMIN_AUTH_REQUIRED",
            "A separate admin bearer token is required.",
        )
    settings = _settings(request)
    expected = (
        settings.rag_admin_token.get_secret_value()
        if settings.rag_admin_token is not None
        else None
    )
    if not expected:
        raise ApiError(
            401,
            "ADMIN_AUTH_REQUIRED",
            "RAG_ADMIN_TOKEN is not configured; admin ingest is disabled.",
            retryable=False,
        )
    if not hmac.compare_digest(credentials.credentials, expected):
        raise ApiError(
            403,
            "ADMIN_AUTH_REQUIRED",
            "The supplied token is not the RAG admin credential.",
        )
    return token_hash(credentials.credentials)


@router.post(
    "/rag/ingest",
    response_model=RagIngestionAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["RAG"],
    operation_id="ingestControlledKnowledge",
)
def rag_ingest(
    payload: RagIngestRequest,
    request: Request,
    response: Response,
    admin_hash: str = Depends(require_admin),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
) -> Any:
    key = _validate_idem(idempotency_key)
    _rate_rag_admin(request, admin_hash)
    database = _db(request)
    route = "POST /api/v1/rag/ingest"
    scope = f"admin:{admin_hash[:24]}"
    fingerprint = _request_fingerprint(request, payload.model_dump(mode="json"))
    session = database.session()
    try:
        begin_write_transaction(session, database.engine)
        replay = _idem_lookup(session, scope=scope, route=route, key=key, fingerprint=fingerprint)
        if replay:
            session.rollback()
            return _json_response(replay[0], replay[1])
        accepted = ingest_contract(_settings(request), session, payload, owner_key=admin_hash[:32])
        body = accepted.model_dump(mode="json")
        _idem_store(
            session,
            scope=scope,
            route=route,
            key=key,
            fingerprint=fingerprint,
            resource_type="rag_ingestion",
            resource_id=accepted.ingestion_id,
            status_code=202,
            body=body,
        )
        session.commit()
        response.headers["Location"] = accepted.status_url
        return accepted
    except IntegrityError as exc:
        session.rollback()
        raise ApiError(
            409, "IDEMPOTENCY_IN_PROGRESS", "Concurrent idempotent request is in progress."
        ) from exc
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.get(
    "/rag/ingestions/{ingestion_id}",
    response_model=RagIngestionStatus,
    tags=["RAG"],
    operation_id="getKnowledgeIngestion",
)
def get_rag_ingestion(
    ingestion_id: str,
    request: Request,
    _admin_hash: str = Depends(require_admin),
) -> RagIngestionStatus:
    _rate_rag_admin(request, _admin_hash)
    with _db(request).session() as session:
        return ingestion_status(session, ingestion_id)


@router.post(
    "/rag/documents/{document_id}/versions/{document_version}/retire",
    response_model=RagRetireReceipt,
    tags=["RAG"],
    operation_id="retireKnowledgeDocumentVersion",
)
def retire_rag_document(
    document_id: str,
    document_version: int,
    payload: RagRetireRequest,
    request: Request,
    _admin_hash: str = Depends(require_admin),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
) -> Any:
    key = _validate_idem(idempotency_key)
    _rate_rag_admin(request, _admin_hash)
    database = _db(request)
    route = "POST /api/v1/rag/documents/{document_id}/versions/{document_version}/retire"
    scope = f"admin:{_admin_hash[:24]}"
    fingerprint = _request_fingerprint(request, payload.model_dump(mode="json"))
    session = database.session()
    try:
        begin_write_transaction(session, database.engine)
        replay = _idem_lookup(session, scope=scope, route=route, key=key, fingerprint=fingerprint)
        if replay:
            session.rollback()
            return _json_response(replay[0], replay[1])
        receipt = retire_document(
            session,
            settings=_settings(request),
            document_id=document_id,
            document_version=document_version,
            payload=payload,
        )
        body = receipt.model_dump(mode="json")
        _idem_store(
            session,
            scope=scope,
            route=route,
            key=key,
            fingerprint=fingerprint,
            resource_type="rag_document",
            resource_id=f"{document_id}:{document_version}",
            status_code=200,
            body=body,
        )
        session.commit()
        return receipt
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


# ---------------------------------------------------------------------------
# Compatibility aliases retained for the Android client's earlier freeze.
# They are intentionally omitted from the frozen /openapi.json contract.
# ---------------------------------------------------------------------------


@router.put("/memories", response_model=LegacyMemoryListResponse, include_in_schema=False)
def compat_put_memories(
    payload: dict[str, Any],
    request: Request,
    auth: SessionRow = Depends(authenticate),
) -> LegacyMemoryListResponse:
    _rate_memory_write(request, auth)
    settings = _settings(request)
    database = _db(request)
    with database.session() as session:
        setting = ensure_setting(session, auth.device_id, settings)
        if set(payload) == {"memory_enabled"}:
            update_memory_settings(
                session,
                device_id=auth.device_id,
                default_enabled=settings.memory_default_enabled,
                enabled=bool(payload["memory_enabled"]),
            )
            setting = ensure_setting(session, auth.device_id, settings)
            listing = legacy_list_memories(
                session,
                device_id=auth.device_id,
                kind=None,
                status=None,
                trip_id=None,
                memory_enabled=setting.memory_enabled,
            )
            if payload["memory_enabled"] is False:
                listing = listing.model_copy(
                    update={
                        "items": [
                            item.model_copy(
                                update={
                                    "content": "[redacted]",
                                    "structured": None,
                                    "metadata": {},
                                }
                            )
                            for item in listing.items
                        ]
                    }
                )
            return listing
        legacy_payload = LegacyMemoryBulkPut(**payload)
        return legacy_bulk_put_memories(
            session,
            device_id=auth.device_id,
            session_id=auth.session_id,
            payload=legacy_payload,
            max_rows=settings.max_memory_rows,
            memory_enabled=setting.memory_enabled,
        )


@router.get("/memories/{memory_id}", response_model=Memory, include_in_schema=False)
def compat_get_memory(
    memory_id: str,
    request: Request,
    response: Response,
    auth: SessionRow = Depends(authenticate),
) -> Memory:
    with _db(request).session() as session:
        row = get_memory_contract(session, auth.device_id, memory_id)
        memory = memory_from_row(row)
        response.headers["ETag"] = memory.etag
        return memory


@router.put("/memories/{memory_id}", response_model=Memory, include_in_schema=False)
def compat_put_memory(
    memory_id: str,
    payload: MemoryPatchRequest,
    request: Request,
    response: Response,
    auth: SessionRow = Depends(authenticate),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    if_match: str | None = Header(default=None, alias="If-Match"),
) -> Any:
    return patch_memory(
        memory_id,
        payload,
        request,
        response,
        auth,
        idempotency_key,
        if_match,
    )


@router.post(
    "/memories/search",
    response_model=LegacyMemorySearchResponse,
    include_in_schema=False,
)
def compat_search_memories(
    payload: LegacyMemorySearchRequest,
    request: Request,
    auth: SessionRow = Depends(authenticate),
) -> LegacyMemorySearchResponse:
    settings = _settings(request)
    with _db(request).session() as session:
        setting = ensure_setting(session, auth.device_id, settings)
        result = legacy_search_memories(
            session,
            device_id=auth.device_id,
            payload=payload,
            memory_enabled=setting.memory_enabled,
        )
        session.commit()
        return result


@router.get("/edit-proposals/{proposal_id}", response_model=EditProposal, include_in_schema=False)
def compat_get_proposal(
    proposal_id: str,
    request: Request,
    auth: SessionRow = Depends(authenticate),
) -> EditProposal:
    with _db(request).session() as session:
        proposal = session.get(ChangeProposal, proposal_id)
        trip = session.get(Trip, proposal.trip_id) if proposal else None
        if proposal is None or trip is None or trip.device_id != auth.device_id:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "Edit proposal was not found.")
        return proposal_contract(session, proposal, settings=_settings(request))


@router.get("/rag/status", include_in_schema=False)
def compat_rag_status(
    request: Request,
    auth: SessionRow = Depends(authenticate),
) -> dict[str, Any]:
    settings = _settings(request)
    with _db(request).session() as session:
        rag_now = utcnow()
        rag_conditions = rag_document_eligibility_conditions(settings, rag_now)
        docs = session.scalar(select(func.count()).select_from(RagDocument).where(*rag_conditions))
        chunks = session.scalar(
            select(func.count())
            .select_from(RagChunk)
            .join(RagDocument, RagDocument.document_id == RagChunk.document_id)
            .where(*rag_conditions)
        )
        latest = session.scalar(select(func.max(RagDocument.updated_at)).where(*rag_conditions))
        doc_count = int(docs or 0)
        chunk_count = int(chunks or 0)
        index_stamp = int(latest.timestamp()) if latest else 0
        index_version = f"local-{doc_count}-{index_stamp}"
        configured = settings.rag_active
        demo = settings.app_mode == "demo"
        probe = (
            RAGFlowClient(settings).probe(
                timeout_seconds=min(float(settings.ragflow_timeout_seconds), 2.0)
            )
            if configured
            else None
        )
        rag_healthy = bool(probe and probe.get("healthy")) if configured else None
        fallback_active = bool(configured and rag_healthy is False)
        provider = (
            "ragflow" if configured else ("local_seed" if demo and doc_count else "local_bm25")
        )
        retrieval_mode = (
            "local"
            if fallback_active
            else ("ragflow" if configured else ("local_seed" if demo and doc_count else "local"))
        )
        ready = bool(rag_healthy) if configured else bool(doc_count > 0 and chunk_count > 0)
        degraded = bool(
            fallback_active
            or (settings.rag_provider == "ragflow" and not configured)
            or (not configured and not ready)
        )
        warnings = (
            [
                "RAGFlow 已配置且探测健康。"
                if rag_healthy
                else "RAGFlow 探测失败；当前显式降级到本地 BM25。"
            ]
            if configured
            else (
                ["RAGFlow 配置不完整，当前明确使用本地 BM25；未伪装为 RAGFlow。"]
                if settings.rag_provider == "ragflow"
                else (
                    ["当前使用本地示例索引（demo_seed，非实时资料）。"]
                    if demo and ready
                    else ["本地受控知识库为空；实时检索未就绪。"]
                )
            )
        )
        return {
            "provider": provider,
            "retrieval_mode": retrieval_mode,
            "degraded": degraded,
            "ready": ready,
            "configured_provider": settings.rag_provider,
            "active_provider": "local_bm25" if fallback_active else provider,
            "configured": configured,
            "health": (
                "healthy" if rag_healthy else ("degraded_fallback" if configured else "local")
            ),
            "fallback_active": fallback_active,
            "probe_code": probe.get("code") if probe is not None else None,
            "local_documents": doc_count,
            "local_chunks": chunk_count,
            "index_version": index_version,
            "filters": [
                "tags",
                "source",
                "version",
                "document_id",
                "is_demo_seed",
                "provider",
                "city_codes",
                "region_codes",
                "categories",
                "entity_ids",
                "language",
                "as_of_date",
                "source_classes",
            ],
            "warnings": warnings,
        }
