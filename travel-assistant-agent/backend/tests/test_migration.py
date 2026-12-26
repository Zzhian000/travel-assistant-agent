from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from sqlalchemy import inspect, select

from app.config import Settings
from app.database import Database
from app.orm import Base, SchemaMigration, ToolCache


def test_migration_is_repeatable_and_expands_legacy_sqlite(tmp_path):
    database_path = tmp_path / "legacy.db"
    connection = sqlite3.connect(database_path)
    connection.execute(
        """
        CREATE TABLE device_settings (
            device_id VARCHAR(64) PRIMARY KEY,
            memory_enabled BOOLEAN NOT NULL,
            updated_at TIMESTAMP NOT NULL
        )
        """
    )
    connection.execute(
        "INSERT INTO device_settings(device_id, memory_enabled, updated_at) VALUES (?, ?, ?)",
        ("dsc_legacy", 1, "2026-12-01T00:00:00"),
    )
    connection.execute(
        """
        CREATE TABLE tool_cache (
            cache_key VARCHAR(64) PRIMARY KEY,
            owner_key VARCHAR(64),
            provider VARCHAR(64) NOT NULL,
            value_json JSON NOT NULL,
            created_at TIMESTAMP NOT NULL,
            expires_at TIMESTAMP NOT NULL,
            hits INTEGER NOT NULL,
            last_hit_at TIMESTAMP
        )
        """
    )
    connection.execute(
        "INSERT INTO tool_cache VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "legacy-rag-cache",
            "dsc_legacy",
            "rag:contract_search",
            "{}",
            "2026-12-01T00:00:00",
            "2027-12-01T00:00:00",
            0,
            None,
        ),
    )
    for table in ("rag_documents", "rag_chunks", "rag_ingestions"):
        connection.execute(f"CREATE TABLE {table} (id VARCHAR(64) PRIMARY KEY)")
    connection.commit()
    connection.close()

    settings = Settings(
        database_url=f"sqlite:///{database_path}",
        app_mode="demo",
        inline_worker=False,
    )
    database = Database(settings)
    try:
        database.init()
        database.init()
        columns = {
            column["name"] for column in inspect(database.engine).get_columns("device_settings")
        }
        assert {
            "device_credential_hash",
            "consent_status",
            "consent_version",
            "policy_version",
            "consent_categories_json",
            "consent_updated_at",
            "cleared_at",
        } <= columns
        task_columns = {column["name"] for column in inspect(database.engine).get_columns("tasks")}
        assert {"active_key", "status_version", "cancel_requested_at", "started_at"} <= task_columns
        assert not {
            "rag_documents",
            "rag_chunks",
            "rag_ingestions",
        } & set(inspect(database.engine).get_table_names())
        with database.session() as session:
            migrations = list(session.scalars(select(SchemaMigration)).all())
            assert [row.version for row in migrations] == [
                "001_initial",
                "003_remove_legacy_retrieval",
            ]
            assert session.scalars(select(ToolCache)).all() == []
    finally:
        database.dispose()


def test_sql_baseline_contains_repeatable_guards():
    sql = (
        __import__("pathlib").Path(__file__).resolve().parents[2] / "migrations" / "001_initial.sql"
    ).read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS" in sql
    assert "CREATE INDEX IF NOT EXISTS" in sql
    assert "ON CONFLICT (version) DO NOTHING" in sql
    for table in [
        "sessions",
        "trips",
        "tasks",
        "task_events",
        "plan_versions",
        "change_proposals",
        "memories",
        "idempotency_keys",
    ]:
        assert f"CREATE TABLE IF NOT EXISTS {table}" in sql
    assert "rag_documents" not in sql.lower()
    assert "rag_chunks" not in sql.lower()
    assert "rag_ingestions" not in sql.lower()


def test_postgresql_hash_resource_and_evidence_widths_match_orm_and_forward_migration():
    migrations = Path(__file__).resolve().parents[2] / "migrations"
    baseline = (migrations / "001_initial.sql").read_text(encoding="utf-8")
    forward = (migrations / "002_round4_fences_and_widths.sql").read_text(encoding="utf-8")
    required_widths = {
        ("trip_brief_versions", "request_hash"): 80,
        ("tasks", "request_hash"): 80,
        ("idempotency_keys", "request_hash"): 80,
        ("idempotency_keys", "resource_id"): 200,
        ("evidence_items", "title"): 300,
    }

    orm_widths = {
        (table.name, column.name): column.type.length
        for table in Base.metadata.sorted_tables
        for column in table.columns
        if getattr(column.type, "length", None) is not None
    }

    baseline_widths: dict[tuple[str, str], int] = {}
    for table_name in {table for table, _ in required_widths}:
        block_match = re.search(
            rf"CREATE TABLE IF NOT EXISTS {table_name}\s*\((.*?)\n\);",
            baseline,
            re.S,
        )
        assert block_match is not None, f"missing baseline table {table_name}"
        for column, width in re.findall(
            r"^\s*(\w+)\s+VARCHAR\((\d+)\)", block_match.group(1), re.M
        ):
            baseline_widths[(table_name, column)] = int(width)

    forward_widths: dict[tuple[str, str], int] = {}
    for statement in re.split(r";\s*", forward):
        table_match = re.search(r"ALTER TABLE\s+(\w+)(.*)", statement, re.S | re.I)
        if table_match is None:
            continue
        table_name = table_match.group(1)
        for column, width in re.findall(
            r"ALTER COLUMN\s+(\w+)\s+TYPE\s+VARCHAR\((\d+)\)",
            table_match.group(2),
            re.I,
        ):
            forward_widths[(table_name, column)] = int(width)

    for target, minimum in required_widths.items():
        assert orm_widths[target] >= minimum
        assert baseline_widths[target] >= minimum
        assert forward_widths[target] >= minimum
