from __future__ import annotations

import json
import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from conftest import auth_headers, authenticate, full_brief
from fastapi.testclient import TestClient
from sqlalchemy import select

import app.api_v1 as api_module
import app.retention as retention_module
from app.orm import EvidenceItem, IdempotencyKey, TaskRow, ToolCache, Trip
from app.orm import Memory as MemoryRow
from app.providers import ProviderHub


def _grant(client: TestClient, auth: dict[str, Any]) -> None:
    response = client.put(
        "/api/v1/memories/consent",
        headers=auth_headers(auth, **{"Idempotency-Key": f"round4-consent-{uuid.uuid4().hex}"}),
        json={
            "policy_version": auth["memory_consent"]["policy_version"],
            "categories": {
                "episodic": True,
                "semantic": True,
                "preference": True,
            },
        },
    )
    assert response.status_code == 200, response.text


def _memory_payload(key: str, sentinel: str) -> dict[str, Any]:
    return {
        "kind": "preference",
        "namespace": "travel.preference",
        "key": key,
        "value": {"text": sentinel},
        "summary": sentinel,
        "importance": 0.8,
        "scope_context": {},
    }


def _assert_idempotency_has_no_sentinel(app: Any, sentinel: str) -> None:
    with app.state.database.session() as session:
        rows = list(
            session.scalars(
                select(IdempotencyKey).where(IdempotencyKey.route == "POST /api/v1/memories")
            ).all()
        )
    assert rows
    assert all(sentinel not in json.dumps(row.response_json, ensure_ascii=False) for row in rows)


def test_compat_memory_revoke_redacts_idempotency_body_and_blocks_replay(app, client: TestClient):
    auth = authenticate(client)
    _grant(client, auth)
    sentinel = f"COMPAT_REVOKE_SENTINEL_{uuid.uuid4().hex}"
    create_key = f"compat-revoke-{uuid.uuid4().hex}"

    created = client.post(
        "/api/v1/memories",
        headers=auth_headers(auth, **{"Idempotency-Key": create_key}),
        json=_memory_payload("compat_revoke", sentinel),
    )
    assert created.status_code == 201, created.text

    revoked = client.put(
        "/api/v1/memories",
        headers=auth_headers(auth),
        json={"memory_enabled": False},
    )
    assert revoked.status_code == 200, revoked.text
    assert sentinel not in revoked.text
    assert {item["status"] for item in revoked.json()["items"]} == {"paused"}
    _assert_idempotency_has_no_sentinel(app, sentinel)

    replay = client.post(
        "/api/v1/memories",
        headers=auth_headers(auth, **{"Idempotency-Key": create_key}),
        json=_memory_payload("compat_revoke", sentinel),
    )
    assert replay.status_code == 409, replay.text
    assert replay.json()["error"]["code"] == "MEMORY_TOMBSTONED"
    assert sentinel not in replay.text


def test_compat_memory_replace_redacts_removed_item_and_blocks_replay(app, client: TestClient):
    auth = authenticate(client)
    _grant(client, auth)
    sentinel = f"COMPAT_REPLACE_SENTINEL_{uuid.uuid4().hex}"
    create_key = f"compat-replace-{uuid.uuid4().hex}"

    created = client.post(
        "/api/v1/memories",
        headers=auth_headers(auth, **{"Idempotency-Key": create_key}),
        json=_memory_payload("compat_replace_old", sentinel),
    )
    assert created.status_code == 201, created.text

    replacement = client.put(
        "/api/v1/memories",
        headers=auth_headers(auth),
        json={
            "replace_existing": True,
            "items": [
                {
                    "kind": "preference",
                    "key": "compat_replace_new",
                    "content": "replacement content",
                    "source": "user_explicit",
                }
            ],
        },
    )
    assert replacement.status_code == 200, replacement.text
    listed = client.get("/api/v1/memories", headers=auth_headers(auth)).json()["items"]
    assert "compat_replace_old" not in {item["key"] for item in listed}
    _assert_idempotency_has_no_sentinel(app, sentinel)

    replay = client.post(
        "/api/v1/memories",
        headers=auth_headers(auth, **{"Idempotency-Key": create_key}),
        json=_memory_payload("compat_replace_old", sentinel),
    )
    assert replay.status_code == 409, replay.text
    assert replay.json()["error"]["code"] == "MEMORY_TOMBSTONED"
    assert sentinel not in replay.text


def test_expired_memory_cleanup_redacts_idempotency_body_and_blocks_replay(
    app, client: TestClient, monkeypatch
):
    auth = authenticate(client)
    _grant(client, auth)
    sentinel = f"RETENTION_EXPIRY_SENTINEL_{uuid.uuid4().hex}"
    create_key = f"retention-create-{uuid.uuid4().hex}"
    now = datetime.now(UTC).replace(tzinfo=None)
    payload = _memory_payload("retention_expiry", sentinel)
    payload["expires_at"] = (now + timedelta(hours=1)).isoformat() + "Z"

    created = client.post(
        "/api/v1/memories",
        headers=auth_headers(auth, **{"Idempotency-Key": create_key}),
        json=payload,
    )
    assert created.status_code == 201, created.text
    memory_id = created.json()["memory_id"]

    monkeypatch.setattr(retention_module, "utcnow", lambda: now + timedelta(hours=2))
    cleanup = app.state.worker.run_cleanup()
    assert cleanup["memories_expired"] == 1
    assert client.get("/api/v1/memories", headers=auth_headers(auth)).json()["items"] == []
    with app.state.database.session() as session:
        assert session.get(MemoryRow, memory_id) is None
    _assert_idempotency_has_no_sentinel(app, sentinel)

    replay = client.post(
        "/api/v1/memories",
        headers=auth_headers(auth, **{"Idempotency-Key": create_key}),
        json=payload,
    )
    assert replay.status_code == 409, replay.text
    assert replay.json()["error"]["code"] == "MEMORY_TOMBSTONED"
    assert sentinel not in replay.text


@pytest.mark.parametrize(
    "phrase",
    [
        "会下雪吗",
        "需要买票吗",
        "is the museum open",
        "should I pack an umbrella",
        "适合穿短袖吗",
    ],
)
def test_natural_language_time_sensitive_synonyms_fail_closed(client: TestClient, phrase: str):
    auth = authenticate(client)
    response = client.post(
        "/api/v1/rag/search",
        headers=auth_headers(auth),
        json={"query": f"杭州 {phrase}", "top_k": 5},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["time_sensitive_fact_status"] == "unavailable"
    assert body["degraded"] is True
    assert body["results"] == []
    assert "实时" in body["coverage_note"]


def test_session_delete_blocks_an_already_authenticated_plan_write(app, monkeypatch):
    original_map = api_module.legacy_brief_from_request
    entered = threading.Event()
    release = threading.Event()
    first_call = [True]

    def delayed_map(*args: Any, **kwargs: Any):
        if first_call[0]:
            first_call[0] = False
            entered.set()
            release.wait(timeout=10)
        return original_map(*args, **kwargs)

    monkeypatch.setattr(api_module, "legacy_brief_from_request", delayed_map)
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            scope = auth["session"]["device_scope_id"]
            result: dict[str, Any] = {}

            def submit_plan() -> None:
                response = client.post(
                    "/api/v1/trips/plan",
                    headers=auth_headers(
                        auth,
                        **{"Idempotency-Key": f"round4-plan-{uuid.uuid4().hex}"},
                    ),
                    json=full_brief(),
                )
                result["response"] = response

            thread = threading.Thread(target=submit_plan)
            thread.start()
            assert entered.wait(timeout=10), "plan request did not pause after authentication"

            deleted = client.delete(
                f"/api/v1/sessions/{auth['session']['session_id']}",
                headers=auth_headers(
                    auth,
                    **{"Idempotency-Key": f"round4-delete-{uuid.uuid4().hex}"},
                ),
            )
            assert deleted.status_code == 200, deleted.text
            release.set()
            thread.join(timeout=15)
            assert not thread.is_alive()

            response = result["response"]
            assert response.status_code == 409, response.text
            assert response.json()["error"]["code"] == "SESSION_CLEARED"
            with app.state.database.session() as session:
                assert (
                    list(session.scalars(select(Trip).where(Trip.device_id == scope)).all()) == []
                )
                assert (
                    list(session.scalars(select(TaskRow).where(TaskRow.device_id == scope)).all())
                    == []
                )
                assert (
                    list(
                        session.scalars(
                            select(EvidenceItem).where(EvidenceItem.device_id == scope)
                        ).all()
                    )
                    == []
                )
                assert (
                    list(
                        session.scalars(select(MemoryRow).where(MemoryRow.device_id == scope)).all()
                    )
                    == []
                )
    finally:
        release.set()


def test_session_delete_discards_in_flight_research_writes(app, monkeypatch):
    original_add = ProviderHub.add_evidence
    entered = threading.Event()
    release = threading.Event()
    first_call = [True]

    def delayed_add(self: ProviderHub, **kwargs: Any):
        if first_call[0]:
            first_call[0] = False
            entered.set()
            release.wait(timeout=10)
        return original_add(self, **kwargs)

    monkeypatch.setattr(ProviderHub, "add_evidence", delayed_add)
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            scope = auth["session"]["device_scope_id"]
            planned = client.post(
                "/api/v1/trips/plan",
                headers=auth_headers(
                    auth,
                    **{"Idempotency-Key": f"round4-research-{uuid.uuid4().hex}"},
                ),
                json=full_brief(),
            )
            assert planned.status_code == 202, planned.text
            task_id = planned.json()["task_id"]
            worker = app.state.worker
            assert worker.claim_task() == task_id
            worker_errors: list[BaseException] = []

            def run_worker() -> None:
                try:
                    worker.execute(task_id)
                except BaseException as exc:  # noqa: BLE001
                    worker_errors.append(exc)

            thread = threading.Thread(target=run_worker)
            thread.start()
            assert entered.wait(timeout=10), "research branch did not reach evidence write"

            deleted = client.delete(
                f"/api/v1/sessions/{auth['session']['session_id']}",
                headers=auth_headers(
                    auth,
                    **{"Idempotency-Key": f"round4-delete-research-{uuid.uuid4().hex}"},
                ),
            )
            assert deleted.status_code == 200, deleted.text
            release.set()
            thread.join(timeout=15)
            assert not thread.is_alive()
            assert worker_errors == []

            with app.state.database.session() as session:
                assert session.get(TaskRow, task_id) is None
                assert (
                    list(
                        session.scalars(
                            select(EvidenceItem).where(EvidenceItem.device_id == scope)
                        ).all()
                    )
                    == []
                )
                assert (
                    list(
                        session.scalars(select(ToolCache).where(ToolCache.owner_key == scope)).all()
                    )
                    == []
                )
    finally:
        release.set()
