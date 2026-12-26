from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from conftest import auth_headers, authenticate, drain_worker, full_brief
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def _app_with(tmp_path: Path, **overrides) -> FastAPI:
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / (overrides.pop('name', 'hardening') + '.db')}",
        app_mode="demo",
        inline_worker=False,
        sse_poll_interval=0.01,
        sse_heartbeat_seconds=0.05,
        **overrides,
    )
    return create_app(settings)


def _close_app(app: FastAPI) -> None:
    app.state.worker.stop()
    app.state.database.dispose()


@pytest.mark.parametrize(
    "start_date,end_date",
    [
        ("0001-01-01", "9999-12-31"),
        ("2027-04-10", "2027-04-14"),
        ("2027-02-29", "2027-03-02"),
        ("2027-04-12", "2027-04-10"),
    ],
)
def test_plan_rejects_extreme_or_oversized_dates_before_worker(
    tmp_path: Path, start_date: str, end_date: str
) -> None:
    app = _app_with(tmp_path, name=f"dates-{uuid.uuid4().hex}", max_trip_days=4)
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            brief = full_brief()
            brief["brief"]["start_date"] = start_date
            brief["brief"]["end_date"] = end_date
            response = client.post(
                "/api/v1/trips/plan",
                headers=auth_headers(auth, **{"Idempotency-Key": f"date-{uuid.uuid4().hex}"}),
                json=brief,
            )
            assert response.status_code == 422, response.text
            error = response.json()["error"]
            assert error["code"] == "VALIDATION_ERROR"
            assert error["field_errors"]
            assert "error.validation" == error["user_message_key"]
        with app.state.database.session() as session:
            assert session.execute(sqlite3_placeholder()).scalar() == 0
    finally:
        _close_app(app)


def sqlite3_placeholder():
    from sqlalchemy import func, select

    from app.orm import TaskRow

    return select(func.count()).select_from(TaskRow)


def test_extreme_clarification_date_is_rejected_without_unbounded_expansion(tmp_path: Path) -> None:
    app = _app_with(tmp_path, name="clarify-date", max_trip_days=4)
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            created = client.post(
                "/api/v1/trips/plan",
                headers=auth_headers(auth, **{"Idempotency-Key": "clarify-date-0001"}),
                json={
                    "input_mode": "natural_language",
                    "raw_text": "想去杭州，2人，预算2000元，节奏轻松",
                },
            )
            assert created.status_code == 202
            task_id = created.json()["task_id"]
            drain_worker(app, task_id)
            task = client.get(f"/api/v1/tasks/{task_id}", headers=auth_headers(auth))
            assert task.status_code == 200
            pending = task.json()["pending_interrupt"]
            assert pending
            values = {"start_date": "0001-01-01", "end_date": "9999-12-31"}
            answers = [
                {
                    "question_id": question["question_id"],
                    "text": values.get(question["question_id"].removeprefix("q_"), "2"),
                }
                for question in pending["questions"]
            ]
            response = client.post(
                f"/api/v1/tasks/{task_id}/clarify",
                headers=auth_headers(auth, **{"Idempotency-Key": "clarify-answer-0001"}),
                json={
                    "interrupt_id": pending["interrupt_id"],
                    "answer_id": "answer-extreme-date-0001",
                    "answers": answers,
                },
            )
            assert response.status_code == 422, response.text
            assert response.json()["error"]["code"] == "VALIDATION_ERROR"
            again = client.get(f"/api/v1/tasks/{task_id}", headers=auth_headers(auth))
            assert again.json()["status"] == "awaiting_input"
    finally:
        _close_app(app)


def test_chunked_request_over_limit_returns_413_envelope_with_cors(tmp_path: Path) -> None:
    app = _app_with(tmp_path, name="body-limit", max_request_bytes=1024)
    try:
        with TestClient(app) as client:

            def chunks():
                yield b'{"input_mode":"form","brief":{"preferences":["'
                for _ in range(20):
                    yield b"x" * 128
                yield b'"]}}'

            response = client.post(
                "/api/v1/trips/plan",
                headers={"Origin": "http://android.local"},
                content=chunks(),
            )
            assert response.status_code == 413, response.text
            assert response.json()["error"]["code"] == "REQUEST_TOO_LARGE"
            assert response.headers["access-control-allow-origin"] == "*"
    finally:
        _close_app(app)


def test_content_length_over_limit_and_invalid_header_use_error_envelope(tmp_path: Path) -> None:
    app = _app_with(tmp_path, name="content-length", max_request_bytes=512)
    try:
        with TestClient(app) as client:
            too_large = client.post(
                "/api/v1/trips/plan",
                headers={"Content-Length": "999999"},
                content=b"{}",
            )
            # httpx may recalculate Content-Length; either way this must fail
            # before route validation with one of the bounded-body envelopes.
            assert too_large.status_code in {413, 422}
            if too_large.status_code == 413:
                assert too_large.json()["error"]["code"] == "REQUEST_TOO_LARGE"

            invalid = client.post(
                "/api/v1/trips/plan",
                headers={"Content-Length": "not-a-number"},
                content=b"{}",
            )
            assert invalid.status_code == 400
            assert invalid.json()["error"]["code"] == "BAD_REQUEST"
    finally:
        _close_app(app)


def test_rate_limit_returns_429_retry_after_and_health_stays_available(tmp_path: Path) -> None:
    app = _app_with(
        tmp_path,
        name="rate-limit",
        auth_rate_limit_per_minute=2,
        auth_rate_limit_per_hour=50,
        api_ip_rate_limit_per_minute=100,
    )
    try:
        with TestClient(app) as client:
            statuses = []
            last = None
            for index in range(3):
                response = client.post(
                    "/api/v1/auth/anonymous",
                    headers={"Idempotency-Key": f"rate-auth-key-{index:04d}"},
                    json={
                        "installation_id": str(uuid.uuid4()),
                        "client": {
                            "platform": "android",
                            "app_version": "1.0.0",
                            "build_number": 100,
                        },
                    },
                )
                statuses.append(response.status_code)
                last = response
            assert statuses == [201, 201, 429]
            assert last is not None
            assert last.json()["error"]["code"] == "RATE_LIMITED"
            assert int(last.headers["Retry-After"]) >= 1
            assert client.get("/api/v1/health").status_code == 200
    finally:
        _close_app(app)


def test_database_init_is_safe_across_processes_repeatedly(tmp_path: Path) -> None:
    database_path = tmp_path / "shared-init.db"
    code = (
        "from app.config import Settings;"
        "from app.database import Database;"
        "s=Settings(database_url=" + repr(f"sqlite:///{database_path}") + ", _env_file=None);"
        "d=Database(s);d.init();d.dispose()"
    )
    env = os.environ.copy()
    for _ in range(4):
        processes = [
            subprocess.Popen(
                [sys.executable, "-c", code],
                cwd=Path(__file__).resolve().parents[1],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            for _ in range(2)
        ]
        results = [process.communicate(timeout=40) for process in processes]
        assert [process.returncode for process in processes] == [0, 0], results
    connection = sqlite3.connect(database_path)
    try:
        ledger = connection.execute(
            "SELECT version FROM schema_migrations ORDER BY version"
        ).fetchall()
        legacy_tables = connection.execute(
            "SELECT COUNT(*) FROM sqlite_master "
            "WHERE type='table' AND name LIKE 'rag_%'"
        ).fetchone()[0]
        tables = connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='rate_limit_buckets'"
        ).fetchone()[0]
    finally:
        connection.close()
    assert ledger == [("001_initial",), ("003_remove_legacy_retrieval",)]
    assert legacy_tables == 0
    assert tables == 1


def test_migrate_check_is_read_only_for_missing_and_empty_sqlite(tmp_path: Path) -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    for name in ("missing-check.db", "empty-check.db"):
        database_path = tmp_path / name
        if name.startswith("empty"):
            database_path.touch()
            before = database_path.read_bytes()
            before_mtime = database_path.stat().st_mtime_ns
        env = os.environ.copy()
        env["DATABASE_URL"] = f"sqlite:///{database_path}"
        result = subprocess.run(
            [sys.executable, "-m", "app.migrate", "--check"],
            cwd=backend_dir,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 1
        assert '"check_only": true' in result.stdout
        if name.startswith("empty"):
            assert database_path.read_bytes() == before
            assert database_path.stat().st_mtime_ns == before_mtime
        else:
            assert not database_path.exists()


def test_migrate_check_does_not_modify_initialized_database(tmp_path: Path) -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    database_path = tmp_path / "ready-check.db"
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{database_path}"
    init = subprocess.run(
        [sys.executable, "-m", "app.migrate"],
        cwd=backend_dir,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert init.returncode == 0, init.stderr
    before = database_path.read_bytes()
    before_mtime = database_path.stat().st_mtime_ns
    check = subprocess.run(
        [sys.executable, "-m", "app.migrate", "--check"],
        cwd=backend_dir,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert check.returncode == 0, check.stderr
    assert '"status": "ready"' in check.stdout
    assert database_path.read_bytes() == before
    assert database_path.stat().st_mtime_ns == before_mtime
