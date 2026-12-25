from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from conftest import admin_headers, auth_headers, authenticate, drain_worker, full_brief
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, RefResolver
from sqlalchemy import func, insert, select

from app.config import Settings
from app.database import utcnow
from app.main import create_app
from app.orm import ChangeProposal, IdempotencyKey, RagDocument, SessionRow, TaskRow
from app.orm import Memory as MemoryRow
from app.worker import TaskWorker

ADMIN_TOKEN = "test-admin-token-0123456789abcdef"
BACKEND = Path(__file__).resolve().parent.parent


def _app(tmp_path: Path, name: str, **overrides: Any):
    values: dict[str, Any] = {
        "database_url": f"sqlite:///{tmp_path / (name + '.db')}",
        "app_mode": "demo",
        "inline_worker": False,
        "worker_poll_interval": 0.01,
        "worker_lease_seconds": 2,
        "worker_max_attempts": 3,
        "sse_poll_interval": 0.01,
        "sse_heartbeat_seconds": 0.05,
        "rag_admin_token": ADMIN_TOKEN,
        "llm_provider": "deterministic_local",
        "map_provider": "local_demo",
        "weather_provider": "local_demo",
        "rag_provider": "local",
    }
    values.update(overrides)
    return create_app(Settings(**values))


def _close(app) -> None:
    app.state.worker.stop()
    app.state.database.dispose()


def _grant(client: TestClient, auth: dict[str, Any], **categories: bool) -> None:
    response = client.put(
        "/api/v1/memories/consent",
        headers=auth_headers(auth, **{"Idempotency-Key": f"qa-consent-{uuid.uuid4().hex}"}),
        json={
            "policy_version": "memory-policy-v1",
            "categories": {
                "episodic": categories.get("episodic", True),
                "semantic": categories.get("semantic", True),
                "preference": categories.get("preference", True),
            },
        },
    )
    assert response.status_code == 200, response.text


def _revoke(client: TestClient, auth: dict[str, Any]) -> None:
    response = client.put(
        "/api/v1/memories/consent",
        headers=auth_headers(auth, **{"Idempotency-Key": f"qa-revoke-{uuid.uuid4().hex}"}),
        json={
            "policy_version": "memory-policy-v1",
            "categories": {"episodic": False, "semantic": False, "preference": False},
        },
    )
    assert response.status_code == 200, response.text


def _memory_payload(key: str, sentinel: str) -> dict[str, Any]:
    return {
        "kind": "preference",
        "namespace": "travel.preference",
        "key": key,
        "value": {"level": "moderate", "private_note": sentinel},
        "summary": sentinel,
        "importance": 0.8,
        "scope_context": {},
    }


def _create_memory(client: TestClient, auth: dict[str, Any], key: str, sentinel: str, idem: str):
    return client.post(
        "/api/v1/memories",
        headers=auth_headers(auth, **{"Idempotency-Key": idem}),
        json=_memory_payload(key, sentinel),
    )


def _assert_no_idempotency_sentinel(app, sentinel: str) -> None:
    with app.state.database.session() as session:
        rows = list(session.scalars(select(IdempotencyKey)).all())
    assert rows
    assert all(sentinel not in json.dumps(row.response_json, ensure_ascii=False) for row in rows)


def test_importing_main_factory_is_io_free_in_empty_working_directory(tmp_path):
    workdir = tmp_path / "empty-cwd"
    workdir.mkdir()
    environment = os.environ.copy()
    for key in (
        "DATABASE_URL",
        "DB_HOST",
        "DB_PORT",
        "DB_USER",
        "DB_PASSWORD",
        "DB_NAME",
        "POSTGRES_DATABASE_URL",
    ):
        environment.pop(key, None)
    environment["PYTHONPATH"] = str(BACKEND)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    result = subprocess.run(
        [sys.executable, "-c", "from app.main import create_app; assert callable(create_app)"],
        cwd=workdir,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert not any(workdir.rglob("*")), "importing app.main must not create files or databases"


def test_expired_revoked_and_invalid_tokens_cannot_clear_scope_but_exact_receipt_replays(
    tmp_path,
):
    app = _app(tmp_path, "session-delete-auth")
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            _grant(client, auth)
            created = _create_memory(
                client,
                auth,
                "protected_item",
                "DELETE_AUTH_SENTINEL",
                f"create-{uuid.uuid4().hex}",
            )
            assert created.status_code == 201
            memory_id = created.json()["memory_id"]
            session_id = auth["session"]["session_id"]
            with app.state.database.session() as session:
                row = session.get(SessionRow, session_id)
                original_expiry = row.expires_at
                row.expires_at = utcnow() - timedelta(minutes=1)
                session.commit()

            assert (
                client.get("/api/v1/memories/consent", headers=auth_headers(auth)).status_code
                == 401
            )
            expired_delete = client.delete(
                f"/api/v1/sessions/{session_id}",
                headers=auth_headers(auth, **{"Idempotency-Key": f"expired-{uuid.uuid4().hex}"}),
            )
            assert expired_delete.status_code == 401
            assert expired_delete.json()["error"]["code"] == "SESSION_EXPIRED"
            with app.state.database.session() as session:
                assert session.get(MemoryRow, memory_id) is not None

            with app.state.database.session() as session:
                row = session.get(SessionRow, session_id)
                row.expires_at = original_expiry
                row.revoked_at = utcnow()
                session.commit()
            revoked_delete = client.delete(
                f"/api/v1/sessions/{session_id}",
                headers=auth_headers(auth, **{"Idempotency-Key": f"revoked-{uuid.uuid4().hex}"}),
            )
            assert revoked_delete.status_code == 401
            assert revoked_delete.json()["error"]["code"] == "SESSION_CLEARED"

            invalid = client.delete(
                f"/api/v1/sessions/{session_id}",
                headers={
                    "Authorization": "Bearer invalid-delete-token",
                    "Idempotency-Key": f"invalid-{uuid.uuid4().hex}",
                },
            )
            assert invalid.status_code == 401
            assert invalid.json()["error"]["code"] == "AUTH_INVALID"

            with app.state.database.session() as session:
                session.get(SessionRow, session_id).revoked_at = None
                session.commit()
            delete_key = f"delete-valid-{uuid.uuid4().hex}"
            deleted = client.delete(
                f"/api/v1/sessions/{session_id}",
                headers=auth_headers(auth, **{"Idempotency-Key": delete_key}),
            )
            assert deleted.status_code == 200, deleted.text
            assert deleted.json()["logically_deleted"] is True
            with app.state.database.session() as session:
                assert session.get(MemoryRow, memory_id) is None

            replay = client.delete(
                f"/api/v1/sessions/{session_id}",
                headers=auth_headers(auth, **{"Idempotency-Key": delete_key}),
            )
            assert replay.status_code == 200
            assert replay.json() == deleted.json()
            after_clear = client.delete(
                f"/api/v1/sessions/{session_id}",
                headers=auth_headers(
                    auth, **{"Idempotency-Key": f"after-clear-{uuid.uuid4().hex}"}
                ),
            )
            assert after_clear.status_code == 401
            assert after_clear.json()["error"]["code"] == "SESSION_CLEARED"
    finally:
        _close(app)


def test_queued_and_awaiting_edit_cancel_closes_proposal_and_releases_active_key(tmp_path):
    app = _app(tmp_path, "edit-cancel-closure")
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            planned = client.post(
                "/api/v1/trips/plan",
                headers=auth_headers(auth, **{"Idempotency-Key": f"plan-{uuid.uuid4().hex}"}),
                json=full_brief(),
            ).json()
            drain_worker(app, planned["task_id"])
            trip_id = planned["trip_id"]

            for index, status_override in enumerate([None, "awaiting_input"]):
                created = client.post(
                    f"/api/v1/trips/{trip_id}/edit-proposals",
                    headers=auth_headers(
                        auth, **{"Idempotency-Key": f"edit-{index}-{uuid.uuid4().hex}"}
                    ),
                    json={"base_version": 1, "instruction": "删除一个景点"},
                )
                assert created.status_code == 202, created.text
                proposal = created.json()
                if status_override:
                    with app.state.database.session() as session:
                        task_row = session.get(TaskRow, proposal["task_id"])
                        task_row.status = status_override
                        session.commit()
                cancelled = client.post(
                    f"/api/v1/tasks/{proposal['task_id']}/cancel",
                    headers=auth_headers(
                        auth, **{"Idempotency-Key": f"cancel-{index}-{uuid.uuid4().hex}"}
                    ),
                )
                assert cancelled.status_code == 202, cancelled.text
                task = client.get(
                    f"/api/v1/tasks/{proposal['task_id']}", headers=auth_headers(auth)
                ).json()
                closed = client.get(
                    f"/api/v1/trips/{trip_id}/edit-proposals/{proposal['proposal_id']}",
                    headers=auth_headers(auth),
                ).json()
                assert task["status"] == "cancelled"
                assert closed["status"] == "cancelled"
                with app.state.database.session() as session:
                    row = session.get(ChangeProposal, proposal["proposal_id"])
                    assert row.active_key is None
                    assert row.error_code == "cancelled"
            following = client.post(
                f"/api/v1/trips/{trip_id}/edit-proposals",
                headers=auth_headers(
                    auth, **{"Idempotency-Key": f"edit-follow-{uuid.uuid4().hex}"}
                ),
                json={"base_version": 1, "instruction": "删除第一天第一个景点"},
            )
            assert following.status_code == 202, following.text
    finally:
        _close(app)


def test_edit_cancel_and_claim_race_has_one_terminal_state_and_releases_proposal(tmp_path):
    app = _app(tmp_path, "edit-cancel-claim-race")
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            planned = client.post(
                "/api/v1/trips/plan",
                headers=auth_headers(auth, **{"Idempotency-Key": f"plan-{uuid.uuid4().hex}"}),
                json=full_brief(),
            ).json()
            drain_worker(app, planned["task_id"])
            trip_id = planned["trip_id"]
            for iteration in range(3):
                created = client.post(
                    f"/api/v1/trips/{trip_id}/edit-proposals",
                    headers=auth_headers(
                        auth, **{"Idempotency-Key": f"race-edit-{iteration}-{uuid.uuid4().hex}"}
                    ),
                    json={"base_version": 1, "instruction": "删除第一天第一个景点"},
                )
                assert created.status_code == 202, created.text
                proposal = created.json()
                task_id = proposal["task_id"]
                worker = TaskWorker(
                    app.state.settings,
                    app.state.database,
                    worker_id=f"race-worker-{iteration}",
                )

                def cancel_request(task_id=task_id, iteration=iteration):
                    return client.post(
                        f"/api/v1/tasks/{task_id}/cancel",
                        headers=auth_headers(
                            auth,
                            **{"Idempotency-Key": f"race-cancel-{iteration}-{uuid.uuid4().hex}"},
                        ),
                    )

                with ThreadPoolExecutor(max_workers=2) as pool:
                    cancel_future = pool.submit(cancel_request)
                    claim_future = pool.submit(worker.claim_task)
                    cancel_response = cancel_future.result()
                    claimed = claim_future.result()
                assert cancel_response.status_code == 202, cancel_response.text
                if claimed is not None:
                    assert claimed == task_id
                    worker.execute(task_id)
                task = client.get(f"/api/v1/tasks/{task_id}", headers=auth_headers(auth)).json()
                closed = client.get(
                    f"/api/v1/trips/{trip_id}/edit-proposals/{proposal['proposal_id']}",
                    headers=auth_headers(auth),
                ).json()
                events = client.get(
                    f"/api/v1/tasks/{task_id}/events?once=true", headers=auth_headers(auth)
                ).text
                event_rows = [
                    json.loads(line.removeprefix("data: "))
                    for line in events.splitlines()
                    if line.startswith("data: ")
                ]
                assert task["status"] == "cancelled"
                assert closed["status"] == "cancelled"
                assert event_rows[-1]["event"] == "task.cancelled"
                with app.state.database.session() as session:
                    assert session.get(ChangeProposal, proposal["proposal_id"]).active_key is None
    finally:
        _close(app)


def test_single_delete_clear_and_revoke_redact_memory_idempotency_and_block_revival(tmp_path):
    app = _app(tmp_path, "memory-idempotency-redaction")
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            _grant(client, auth)
            sentinel = "QA_SENSITIVE_SENTINEL_DELETE"
            create_key = f"mem-create-{uuid.uuid4().hex}"
            created = _create_memory(client, auth, "pace", sentinel, create_key)
            assert created.status_code == 201, created.text
            memory_id = created.json()["memory_id"]
            patch_key = f"mem-patch-{uuid.uuid4().hex}"
            patch_payload = {"summary": sentinel + "_PATCHED"}
            patched = client.patch(
                f"/api/v1/memories/{memory_id}",
                headers=auth_headers(
                    auth,
                    **{"Idempotency-Key": patch_key, "If-Match": '"mem-1"'},
                ),
                json=patch_payload,
            )
            assert patched.status_code == 200, patched.text
            deleted = client.delete(
                f"/api/v1/memories/{memory_id}",
                headers=auth_headers(auth, **{"Idempotency-Key": f"mem-del-{uuid.uuid4().hex}"}),
            )
            assert deleted.status_code == 204
            assert (
                client.get(f"/api/v1/memories/{memory_id}", headers=auth_headers(auth)).status_code
                == 404
            )
            assert client.get("/api/v1/memories", headers=auth_headers(auth)).json()["items"] == []
            _assert_no_idempotency_sentinel(app, sentinel)
            create_replay = client.post(
                "/api/v1/memories",
                headers=auth_headers(auth, **{"Idempotency-Key": create_key}),
                json=_memory_payload("pace", sentinel),
            )
            assert create_replay.status_code == 409
            assert create_replay.json()["error"]["code"] == "MEMORY_TOMBSTONED"
            assert sentinel not in create_replay.text
            patch_replay = client.patch(
                f"/api/v1/memories/{memory_id}",
                headers=auth_headers(
                    auth,
                    **{"Idempotency-Key": patch_key, "If-Match": '"mem-1"'},
                ),
                json=patch_payload,
            )
            assert patch_replay.status_code == 409
            assert patch_replay.json()["error"]["code"] == "MEMORY_TOMBSTONED"

            clear_sentinel = "QA_SENSITIVE_SENTINEL_CLEAR"
            clear_create_key = f"mem-clear-create-{uuid.uuid4().hex}"
            clear_created = _create_memory(
                client, auth, "pace_clear", clear_sentinel, clear_create_key
            )
            assert clear_created.status_code == 201
            clear_key = f"mem-clear-{uuid.uuid4().hex}"
            cleared = client.delete(
                "/api/v1/memories?confirm=true",
                headers=auth_headers(auth, **{"Idempotency-Key": clear_key}),
            )
            assert cleared.status_code == 200, cleared.text
            _assert_no_idempotency_sentinel(app, clear_sentinel)
            clear_replay = client.post(
                "/api/v1/memories",
                headers=auth_headers(auth, **{"Idempotency-Key": clear_create_key}),
                json=_memory_payload("pace_clear", clear_sentinel),
            )
            assert clear_replay.status_code == 409
            assert clear_replay.json()["error"]["code"] == "MEMORY_TOMBSTONED"
            receipt_replay = client.delete(
                "/api/v1/memories?confirm=true",
                headers=auth_headers(auth, **{"Idempotency-Key": clear_key}),
            )
            assert receipt_replay.status_code == 200
            assert receipt_replay.json() == cleared.json()

            revoked_sentinel = "QA_SENSITIVE_SENTINEL_REVOKE"
            revoke_auth = authenticate(client)
            _grant(client, revoke_auth)
            revoke_create_key = f"mem-revoke-create-{uuid.uuid4().hex}"
            revoke_created = _create_memory(
                client, revoke_auth, "pace_revoke", revoked_sentinel, revoke_create_key
            )
            assert revoke_created.status_code == 201
            revoke_patch_key = f"mem-revoke-patch-{uuid.uuid4().hex}"
            revoke_patch_payload = {"summary": revoked_sentinel + "_PATCH"}
            revoke_patch = client.patch(
                f"/api/v1/memories/{revoke_created.json()['memory_id']}",
                headers=auth_headers(
                    revoke_auth,
                    **{"Idempotency-Key": revoke_patch_key, "If-Match": '"mem-1"'},
                ),
                json=revoke_patch_payload,
            )
            assert revoke_patch.status_code == 200
            _revoke(client, revoke_auth)
            _assert_no_idempotency_sentinel(app, revoked_sentinel)
            replay_after_revoke = client.patch(
                f"/api/v1/memories/{revoke_created.json()['memory_id']}",
                headers=auth_headers(
                    revoke_auth,
                    **{"Idempotency-Key": revoke_patch_key, "If-Match": '"mem-1"'},
                ),
                json=revoke_patch_payload,
            )
            assert replay_after_revoke.status_code == 409
            assert replay_after_revoke.json()["error"]["code"] == "MEMORY_TOMBSTONED"
    finally:
        _close(app)


def test_paused_and_nonconsented_rows_do_not_count_toward_memory_quota_or_block_planning(
    tmp_path,
):
    app = _app(tmp_path, "memory-cap-paused", max_memory_rows=2)
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            scope = auth["session"]["device_scope_id"]
            now = utcnow()
            rows = [
                {
                    "memory_id": f"mem_paused_{index:05d}",
                    "device_id": scope,
                    "session_id": auth["session"]["session_id"],
                    "trip_id": None,
                    "kind": "preference",
                    "key": f"paused_{index}",
                    "content": "old fixture",
                    "structured_json": {"value": index},
                    "source": "user_explicit",
                    "source_ref": None,
                    "confidence": 1.0,
                    "consent": False,
                    "status": "paused",
                    "metadata_json": {"revision": 1},
                    "created_at": now,
                    "updated_at": now,
                    "last_used_at": None,
                    "expires_at": now + timedelta(days=30),
                    "valid_from": None,
                    "valid_until": None,
                }
                for index in range(5000)
            ]
            with app.state.database.session() as session:
                session.execute(insert(MemoryRow), rows)
                session.commit()
            planned = client.post(
                "/api/v1/trips/plan",
                headers=auth_headers(auth, **{"Idempotency-Key": f"cap-plan-{uuid.uuid4().hex}"}),
                json=full_brief(),
            )
            assert planned.status_code == 202, planned.text
            drain_worker(app, planned.json()["task_id"])
            task = client.get(
                f"/api/v1/tasks/{planned.json()['task_id']}", headers=auth_headers(auth)
            ).json()
            assert task["status"] == "succeeded", task
            with app.state.database.session() as session:
                working_count = session.scalar(
                    select(func.count())
                    .select_from(MemoryRow)
                    .where(MemoryRow.device_id == scope, MemoryRow.kind == "working")
                )
            assert working_count == 1
    finally:
        _close(app)


def test_active_long_term_quota_uses_settings_and_working_memory_is_exempt(tmp_path):
    app = _app(tmp_path, "memory-cap-active", max_memory_rows=2)
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            _grant(client, auth)
            for index in range(2):
                created = _create_memory(
                    client,
                    auth,
                    f"active_{index}",
                    f"active sentinel {index}",
                    f"active-create-{index}-{uuid.uuid4().hex}",
                )
                assert created.status_code == 201, created.text
            blocked = _create_memory(
                client,
                auth,
                "active_over",
                "over quota",
                f"active-over-{uuid.uuid4().hex}",
            )
            assert blocked.status_code == 429
            assert blocked.json()["error"]["code"] == "RATE_LIMITED"
            planned = client.post(
                "/api/v1/trips/plan",
                headers=auth_headers(
                    auth, **{"Idempotency-Key": f"cap-active-plan-{uuid.uuid4().hex}"}
                ),
                json=full_brief(),
            )
            assert planned.status_code == 202, planned.text
            drain_worker(app, planned.json()["task_id"])
            task = client.get(
                f"/api/v1/tasks/{planned.json()['task_id']}", headers=auth_headers(auth)
            ).json()
            assert task["status"] == "succeeded", task
            with app.state.database.session() as session:
                scope = auth["session"]["device_scope_id"]
                assert (
                    session.scalar(
                        select(func.count())
                        .select_from(MemoryRow)
                        .where(MemoryRow.device_id == scope, MemoryRow.kind == "working")
                    )
                    == 1
                )
                # Automatic episodic write is skipped at the configured active cap.
                assert (
                    session.scalar(
                        select(func.count())
                        .select_from(MemoryRow)
                        .where(MemoryRow.device_id == scope, MemoryRow.kind == "episodic")
                    )
                    == 0
                )
            _revoke(client, auth)
            _grant(client, auth)
            fresh = _create_memory(
                client,
                auth,
                "after_regrant",
                "fresh after regrant",
                f"fresh-{uuid.uuid4().hex}",
            )
            assert fresh.status_code == 201, fresh.text
    finally:
        _close(app)


def test_automatic_episodic_key_validates_against_frozen_memory_schema(tmp_path):
    app = _app(tmp_path, "episodic-key-schema")
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            _grant(client, auth)
            planned = client.post(
                "/api/v1/trips/plan",
                headers=auth_headers(
                    auth, **{"Idempotency-Key": f"episodic-plan-{uuid.uuid4().hex}"}
                ),
                json=full_brief(),
            ).json()
            drain_worker(app, planned["task_id"])
            listed = client.get("/api/v1/memories?kind=episodic", headers=auth_headers(auth))
            assert listed.status_code == 200
            items = listed.json()["items"]
            assert len(items) == 1
            assert re.fullmatch(r"^[a-z][a-z0-9_]{1,63}$", items[0]["key"])
            assert items[0]["key"].startswith("episode_trip_")
            spec = json.loads((BACKEND / "openapi_v1.json").read_text(encoding="utf-8"))
            schema = {"$ref": "#/components/schemas/Memory", "components": spec["components"]}
            validator = Draft202012Validator(schema, resolver=RefResolver.from_schema(schema))
            assert list(validator.iter_errors(items[0])) == []
    finally:
        _close(app)


def test_rag_mixed_naive_aware_datetimes_normalize_and_retire_preserves_utc_offset(tmp_path):
    app = _app(tmp_path, "rag-datetime-normalization")
    try:
        with TestClient(app) as client:
            content = "杭州官方受控资料日期测试"
            checksum = f"sha256:{hashlib.sha256(content.encode()).hexdigest()}"
            document = {
                "document_id": "doc_datetime_qa",
                "title": "Datetime QA",
                "language": "zh-CN",
                "source_class": "official",
                "source_uri": "https://example.invalid/datetime-qa",
                "license": "CC-BY-4.0",
                "publisher": "QA",
                "authority": "official",
                "retrieved_at": "2026-12-25T00:00:00",
                "valid_until": "2027-12-25T00:00:00Z",
                "city_codes": ["CN-330100"],
                "categories": ["guide"],
                "review_status": "approved",
                "checksum": checksum,
                "content_text": content,
            }
            ingested = client.post(
                "/api/v1/rag/ingest",
                headers=admin_headers(**{"Idempotency-Key": f"dt-ingest-{uuid.uuid4().hex}"}),
                json={"manifest_version": "dt-v1", "documents": [document]},
            )
            assert ingested.status_code == 202, ingested.text
            with app.state.database.session() as session:
                row = session.scalar(
                    select(RagDocument).where(RagDocument.logical_id == "doc_datetime_qa")
                )
                assert row.retrieved_at == datetime(2026, 12, 25, 0, 0)
                assert row.valid_until == datetime(2027, 12, 25, 0, 0)
            plus_eight = timezone(timedelta(hours=8))
            effective = datetime(2030, 1, 1, 8, 0, tzinfo=plus_eight)
            retired = client.post(
                "/api/v1/rag/documents/doc_datetime_qa/versions/1/retire",
                headers=admin_headers(**{"Idempotency-Key": f"dt-retire-{uuid.uuid4().hex}"}),
                json={"reason": "timezone test", "effective_at": effective.isoformat()},
            )
            assert retired.status_code == 200, retired.text
            assert retired.json()["status"] == "retiring"
            returned = datetime.fromisoformat(retired.json()["effective_at"].replace("Z", "+00:00"))
            assert returned == effective.astimezone(UTC)
            with app.state.database.session() as session:
                row = session.scalar(
                    select(RagDocument).where(RagDocument.logical_id == "doc_datetime_qa")
                )
                assert row.retired_at == datetime(2030, 1, 1, 0, 0)

            inverted = dict(document)
            inverted["document_id"] = "doc_datetime_inverted"
            inverted["retrieved_at"] = "2028-01-01T01:00:00"
            inverted["valid_until"] = "2028-01-01T00:00:00Z"
            invalid_window = client.post(
                "/api/v1/rag/ingest",
                headers=admin_headers(**{"Idempotency-Key": f"dt-invalid-{uuid.uuid4().hex}"}),
                json={"manifest_version": "dt-v2", "documents": [inverted]},
            )
            assert invalid_window.status_code == 422, invalid_window.text
            assert (
                invalid_window.json()["error"]["field_errors"][0]["code"]
                == "INVALID_VALIDITY_WINDOW"
            )
            broken = dict(document)
            broken["document_id"] = "doc_datetime_broken"
            broken["valid_until"] = "not-a-date"
            broken_response = client.post(
                "/api/v1/rag/ingest",
                headers=admin_headers(**{"Idempotency-Key": f"dt-broken-{uuid.uuid4().hex}"}),
                json={"manifest_version": "dt-v3", "documents": [broken]},
            )
            assert broken_response.status_code == 422
            assert broken_response.json()["error"]["code"] == "VALIDATION_ERROR"
    finally:
        _close(app)
