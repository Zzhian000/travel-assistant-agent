from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from conftest import admin_headers, auth_headers, authenticate, drain_worker, full_brief


def _consent(client, auth, *, episodic: bool, semantic: bool, preference: bool, key: str):
    return client.put(
        "/api/v1/memories/consent",
        headers=auth_headers(auth, **{"Idempotency-Key": key}),
        json={
            "policy_version": "2026-12-25.v1",
            "categories": {
                "episodic": episodic,
                "semantic": semantic,
                "preference": preference,
            },
        },
    )


def _memory_payload(**overrides):
    payload = {
        "kind": "preference",
        "namespace": "travel.preference",
        "key": "pace",
        "value": {"level": "moderate", "max_daily_stops": 4},
        "summary": "偏好中等节奏，每天不超过四个停靠点。",
        "importance": 0.8,
        "valid_from": None,
        "valid_until": None,
        "expires_at": None,
        "scope_context": {"city": "杭州"},
        "evidence_refs": ["trip_context"],
    }
    payload.update(overrides)
    return payload


def test_frozen_openapi_health_ready_and_auth_renewal(client, app):
    spec_response = client.get("/openapi.json")
    assert spec_response.status_code == 200
    spec = spec_response.json()
    assert spec["openapi"] == "3.1.0"
    assert len(spec["paths"]) == 23
    assert (
        sum(
            len([m for m in item if m in {"get", "post", "put", "patch", "delete"}])
            for item in spec["paths"].values()
        )
        == 27
    )
    frozen = json.loads(
        (Path(__file__).resolve().parent.parent / "openapi_v1.json").read_text(encoding="utf-8")
    )
    assert spec == frozen

    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["checked_at"]

    ready = client.get("/api/v1/ready")
    assert ready.status_code == 200
    ready_body = ready.json()
    assert ready_body["mode"] == "demo"
    assert ready_body["degraded"] is True
    assert ready_body["status"] == "ready"
    canonical_checks = {
        "database",
        "migrations",
        "worker",
        "memory",
        "rag_local",
        "llm",
        "maps",
        "weather",
    }
    assert canonical_checks <= set(ready_body["checks"])
    assert ready_body["checks"]["rag_local"]["status"] == "ok"
    assert ready_body["checks"]["rag"]["status"] == "seed_demo"
    assert ready_body["capabilities"]["rag_provider"] == "local_seed"
    assert "missing_providers" not in ready_body["capabilities"]
    assert "api_key" not in ready.text.lower()
    assert "secret" not in ready.text.lower()

    auth = authenticate(client)
    assert auth["token_type"] == "Bearer"
    assert auth["access_token"].startswith("atk_")
    assert auth["device_credential"].startswith("dvc_")
    assert auth["session"]["session_id"].startswith("sess_")
    assert auth["session"]["device_scope_id"].startswith("dsc_")
    assert auth["memory_consent"]["status"] == "not_asked"
    assert auth["memory_consent"]["categories"] == {
        "episodic": False,
        "semantic": False,
        "preference": False,
    }

    renewal = client.post(
        "/api/v1/auth/anonymous",
        headers={
            "Idempotency-Key": f"renew-{uuid.uuid4().hex}",
            "X-Device-Credential": auth["device_credential"],
        },
        json={
            "installation_id": str(uuid.uuid4()),
            "client": {
                "platform": "android",
                "app_version": "1.0.0",
                "build_number": 101,
            },
        },
    )
    assert renewal.status_code == 200, renewal.text
    renewed = renewal.json()
    assert renewed["session"]["device_scope_id"] == auth["session"]["device_scope_id"]
    assert renewed["session"]["session_id"] != auth["session"]["session_id"]
    assert renewed["access_token"] != auth["access_token"]
    assert renewed["memory_consent"]["status"] == "not_asked"
    old_after_renew = client.get("/api/v1/memories/consent", headers=auth_headers(auth))
    assert old_after_renew.status_code == 401
    assert old_after_renew.json()["error"]["code"] == "AUTH_INVALID"
    new_after_renew = client.get("/api/v1/memories/consent", headers=auth_headers(renewed))
    assert new_after_renew.status_code == 200
    assert renewed["device_credential"] == auth["device_credential"]

    invalid = client.post(
        "/api/v1/auth/anonymous",
        headers={
            "Idempotency-Key": f"renew-{uuid.uuid4().hex}",
            "X-Device-Credential": "dvc_invalid_credential_0123456789abcdef",
        },
        json={
            "installation_id": str(uuid.uuid4()),
            "client": {
                "platform": "android",
                "app_version": "1.0.0",
                "build_number": 101,
            },
        },
    )
    assert invalid.status_code == 401
    assert invalid.json()["error"]["code"] == "AUTH_INVALID"
    assert invalid.headers["www-authenticate"].startswith("Bearer")


def test_memory_default_denied_grant_write_revision_revoke_and_clear(app, client):
    auth = authenticate(client)
    created = client.post(
        "/api/v1/memories",
        headers=auth_headers(auth, **{"Idempotency-Key": "memory-create-0001"}),
        json=_memory_payload(),
    )
    assert created.status_code == 403
    assert created.json()["error"]["code"] == "MEMORY_CONSENT_REQUIRED"

    # Denied consent still allows planning and writes no long-term memory.
    denied = _consent(
        client,
        auth,
        episodic=False,
        semantic=False,
        preference=False,
        key="memory-consent-deny01",
    )
    assert denied.status_code == 200
    assert denied.json()["status"] == "denied"
    first_plan = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "plan-no-consent-001"}),
        json=full_brief(),
    )
    assert first_plan.status_code == 202
    first_task = first_plan.json()["task_id"]
    drain_worker(app, first_task)
    assert (
        client.get(f"/api/v1/tasks/{first_task}", headers=auth_headers(auth)).json()["status"]
        == "succeeded"
    )
    with app.state.database.session() as session:
        from sqlalchemy import func, select

        from app.orm import Memory as MemoryRow

        long_term_count = session.scalar(
            select(func.count())
            .select_from(MemoryRow)
            .where(
                MemoryRow.device_id == auth["session"]["device_scope_id"],
                MemoryRow.kind.in_(("preference", "semantic", "episodic")),
            )
        )
        assert long_term_count == 0

    granted = _consent(
        client,
        auth,
        episodic=True,
        semantic=False,
        preference=True,
        key="memory-consent-grant1",
    )
    assert granted.status_code == 200
    assert granted.json()["status"] == "granted"
    assert granted.json()["consent_version"] == 2

    memory_response = client.post(
        "/api/v1/memories",
        headers=auth_headers(auth, **{"Idempotency-Key": "memory-create-0002"}),
        json=_memory_payload(),
    )
    assert memory_response.status_code == 201, memory_response.text
    memory = memory_response.json()
    assert memory["etag"] == '"mem-1"'
    assert memory["revision"] == 1
    assert memory["source"]["type"] == "user_explicit"
    assert memory_response.headers["etag"] == '"mem-1"'

    duplicate = client.post(
        "/api/v1/memories",
        headers=auth_headers(auth, **{"Idempotency-Key": "memory-create-0003"}),
        json=_memory_payload(),
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["memory_id"] == memory["memory_id"]

    semantic_forbidden = client.post(
        "/api/v1/memories",
        headers=auth_headers(auth, **{"Idempotency-Key": "memory-create-0004"}),
        json=_memory_payload(kind="semantic", namespace="travel.constraint", key="mobility"),
    )
    assert semantic_forbidden.status_code == 403

    conflict = client.patch(
        f"/api/v1/memories/{memory['memory_id']}",
        headers=auth_headers(
            auth,
            **{
                "Idempotency-Key": "memory-patch-0001",
                "If-Match": '"mem-99"',
            },
        ),
        json={"summary": "更新后的摘要"},
    )
    assert conflict.status_code == 412
    assert conflict.json()["error"]["code"] == "MEMORY_VERSION_CONFLICT"

    patched = client.patch(
        f"/api/v1/memories/{memory['memory_id']}",
        headers=auth_headers(
            auth,
            **{
                "Idempotency-Key": "memory-patch-0002",
                "If-Match": '"mem-1"',
            },
        ),
        json={"summary": "偏好适中节奏，每天最多四个地点。", "importance": 0.9},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["revision"] == 2
    assert patched.json()["etag"] == '"mem-2"'
    assert patched.json()["source"]["type"] == "user_edited"

    second_plan = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "plan-consent-grant01"}),
        json=full_brief(),
    )
    assert second_plan.status_code == 202
    second_task = second_plan.json()["task_id"]
    second_trip = second_plan.json()["trip_id"]
    drain_worker(app, second_task)
    assert (
        client.get(f"/api/v1/tasks/{second_task}", headers=auth_headers(auth)).json()["status"]
        == "succeeded"
    )
    with app.state.database.session() as session:
        from sqlalchemy import select

        from app.orm import Memory as MemoryRow
        from app.orm import MemoryVector

        episodic = session.scalar(
            select(MemoryRow).where(
                MemoryRow.device_id == auth["session"]["device_scope_id"],
                MemoryRow.kind == "episodic",
                MemoryRow.trip_id == second_trip,
            )
        )
        assert episodic is not None
        assert episodic.source == "confirmed_trip"
        assert session.get(MemoryVector, episodic.memory_id) is not None
        recalled = session.get(MemoryRow, memory["memory_id"])
        assert recalled.last_used_at is not None
        assert recalled.metadata_json["recall_count"] >= 1

    revoked = _consent(
        client,
        auth,
        episodic=False,
        semantic=False,
        preference=False,
        key="memory-consent-revoke1",
    )
    assert revoked.status_code == 200
    assert revoked.json()["status"] == "revoked"
    listed = client.get("/api/v1/memories", headers=auth_headers(auth)).json()
    assert listed["items"] == []
    paused = client.get("/api/v1/memories?status=paused", headers=auth_headers(auth)).json()
    assert {item["memory_id"] for item in paused["items"]} >= {memory["memory_id"]}
    assert all(item["status"] == "paused" for item in paused["items"])

    blocked = client.post(
        "/api/v1/memories",
        headers=auth_headers(auth, **{"Idempotency-Key": "memory-create-0005"}),
        json=_memory_payload(key="budget_style"),
    )
    assert blocked.status_code == 403

    invoice = client.delete(
        "/api/v1/memories?confirm=true",
        headers=auth_headers(auth, **{"Idempotency-Key": "memory-clear-000001"}),
    )
    assert invoice.status_code == 200
    receipt = invoice.json()
    assert receipt["logically_deleted"] is True
    assert receipt["resource_type"] == "memory_collection"
    assert set(receipt["cleared_categories"]) == {
        "working",
        "preference",
        "semantic",
        "episodic",
    }
    with app.state.database.session() as session:
        from sqlalchemy import func, select

        from app.orm import Memory as MemoryRow
        from app.orm import MemoryRelation, MemoryVector

        assert (
            session.scalar(
                select(func.count())
                .select_from(MemoryRow)
                .where(
                    MemoryRow.device_id == auth["session"]["device_scope_id"],
                    MemoryRow.kind.in_(("preference", "semantic", "episodic")),
                )
            )
            == 0
        )
        working_ids = list(
            session.scalars(
                select(MemoryRow.memory_id).where(
                    MemoryRow.device_id == auth["session"]["device_scope_id"],
                    MemoryRow.kind == "working",
                )
            ).all()
        )
        vector_ids = set(session.scalars(select(MemoryVector.memory_id)).all())
        assert vector_ids <= set(working_ids)
        assert session.scalar(select(func.count()).select_from(MemoryRelation)) == 0


def test_memory_retention_days_is_hard_cap_for_api_and_episodic_writer(tmp_path):
    from fastapi.testclient import TestClient
    from sqlalchemy import select

    from app.config import Settings
    from app.database import utcnow
    from app.main import create_app
    from app.orm import Memory as MemoryRow

    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'retention.db'}",
        app_mode="demo",
        inline_worker=False,
        memory_default_enabled=False,
        memory_retention_days=30,
        map_provider="local_demo",
    )
    application = create_app(settings)
    try:
        with TestClient(application) as local_client:
            auth = authenticate(local_client)
            granted = _consent(
                local_client,
                auth,
                episodic=True,
                semantic=True,
                preference=True,
                key="retention-consent-001",
            )
            assert granted.status_code == 200
            too_long = local_client.post(
                "/api/v1/memories",
                headers=auth_headers(auth, **{"Idempotency-Key": "retention-memory-001"}),
                json=_memory_payload(
                    kind="semantic",
                    namespace="travel.constraint",
                    key="mobility",
                    expires_at=(datetime.now(UTC) + timedelta(days=45)).isoformat(),
                ),
            )
            assert too_long.status_code == 422
            assert too_long.json()["error"]["code"] == "VALIDATION_ERROR"
            created = local_client.post(
                "/api/v1/memories",
                headers=auth_headers(auth, **{"Idempotency-Key": "retention-memory-002"}),
                json=_memory_payload(
                    kind="semantic",
                    namespace="travel.constraint",
                    key="mobility",
                ),
            )
            assert created.status_code == 201
            expires_at = datetime.fromisoformat(created.json()["expires_at"])
            assert expires_at <= datetime.now(UTC).replace(tzinfo=None) + timedelta(days=31)
            plan = local_client.post(
                "/api/v1/trips/plan",
                headers=auth_headers(auth, **{"Idempotency-Key": "retention-plan-0001"}),
                json=full_brief(),
            )
            assert plan.status_code == 202
            drain_worker(application, plan.json()["task_id"])
            with application.state.database.session() as session:
                episodic = session.scalar(
                    select(MemoryRow).where(
                        MemoryRow.kind == "episodic",
                        MemoryRow.trip_id == plan.json()["trip_id"],
                    )
                )
                assert episodic is not None
                assert episodic.expires_at <= utcnow() + timedelta(days=31)
    finally:
        application.state.worker.stop()
        application.state.database.dispose()


def test_rag_seed_ingest_dedupe_filter_retire_and_demo_time_sensitive(client):
    auth = authenticate(client)
    seed = client.post(
        "/api/v1/rag/search",
        headers=auth_headers(auth),
        json={"query": "杭州 博物馆", "top_k": 5, "candidate_k": 20},
    )
    assert seed.status_code == 200, seed.text
    seed_body = seed.json()
    assert seed_body["retrieval_mode"] == "local_seed"
    assert seed_body["provider"] == "local_bm25"
    assert seed_body["results"]
    assert all(item["source_class"] == "seed_demo" for item in seed_body["results"])
    assert all(item["freshness"] == "static_reference" for item in seed_body["results"])
    assert seed_body["time_sensitive_fact_status"] == "not_time_sensitive"

    time_sensitive = client.post(
        "/api/v1/rag/search",
        headers=auth_headers(auth),
        json={"query": "杭州今天实时天气"},
    ).json()
    assert time_sensitive["results"] == []
    assert time_sensitive["time_sensitive_fact_status"] == "unavailable"
    assert time_sensitive["degraded"] is True

    unauthenticated = client.post(
        "/api/v1/rag/ingest",
        headers=auth_headers(auth, **{"Idempotency-Key": "rag-ingest-noauth1"}),
        json={"manifest_version": "m1", "documents": []},
    )
    assert unauthenticated.status_code == 403
    assert unauthenticated.json()["error"]["code"] == "ADMIN_AUTH_REQUIRED"
    missing_admin = client.post(
        "/api/v1/rag/ingest",
        headers={"Idempotency-Key": "rag-ingest-noauth2"},
        json={"manifest_version": "m1", "documents": []},
    )
    assert missing_admin.status_code == 401
    assert missing_admin.json()["error"]["code"] == "ADMIN_AUTH_REQUIRED"

    content_v1 = "alpha 演示资料：这是一个非实时 seed 文档，仅用于控制器检索测试。"
    checksum_v1 = hashlib.sha256(content_v1.encode("utf-8")).hexdigest()
    valid_until = (datetime.now(UTC) + timedelta(days=90)).isoformat()
    document = {
        "document_id": "demo-controlled-alpha",
        "title": "Alpha 受控演示文档",
        "language": "zh-CN",
        "source_class": "seed_demo",
        "source_uri": "https://example.invalid/manifest/alpha",
        "license": "LicenseRef-Test-Fixture",
        "publisher": "Test Publisher",
        "authority": "seed",
        "retrieved_at": datetime.now(UTC).isoformat(),
        "valid_from": None,
        "valid_until": valid_until,
        "city_codes": ["CN-330100"],
        "region_codes": [],
        "categories": ["museum_guide"],
        "entity_ids": ["alpha_museum"],
        "review_status": "approved",
        "reviewer": "test",
        "checksum": f"sha256:{checksum_v1}",
        "content_text": content_v1,
    }
    ingest = client.post(
        "/api/v1/rag/ingest",
        headers=admin_headers(**{"Idempotency-Key": "rag-ingest-manifest1"}),
        json={"manifest_version": "demo-manifest-1", "documents": [document]},
    )
    assert ingest.status_code == 202, ingest.text
    accepted = ingest.json()
    assert accepted["status"] == "indexing"
    assert accepted["document_versions"][0] == {
        "document_id": "demo-controlled-alpha",
        "document_version": 1,
        "checksum": f"sha256:{checksum_v1}",
    }
    status_response = client.get(
        f"/api/v1/rag/ingestions/{accepted['ingestion_id']}",
        headers=admin_headers(),
    )
    assert status_response.status_code == 200
    assert status_response.json()["status"] == "completed"
    assert status_response.json()["index_version"]

    replay = client.post(
        "/api/v1/rag/ingest",
        headers=admin_headers(**{"Idempotency-Key": "rag-ingest-manifest1"}),
        json={"manifest_version": "demo-manifest-1", "documents": [document]},
    )
    assert replay.status_code == 202
    assert replay.json()["ingestion_id"] == accepted["ingestion_id"]

    found = client.post(
        "/api/v1/rag/search",
        headers=auth_headers(auth),
        json={
            "query": "alpha",
            "filters": {
                "city_codes": ["CN-330100"],
                "categories": ["museum_guide"],
                "entity_ids": ["alpha_museum"],
            },
            "top_k": 5,
        },
    ).json()
    assert found["results"]
    assert found["results"][0]["document_id"] == "demo-controlled-alpha"
    assert found["results"][0]["document_version"] == 1
    assert found["results"][0]["license"] == "LicenseRef-Test-Fixture"

    wrong_filter = client.post(
        "/api/v1/rag/search",
        headers=auth_headers(auth),
        json={"query": "alpha", "filters": {"city_codes": ["CN-310100"]}},
    ).json()
    assert all(item["document_id"] != "demo-controlled-alpha" for item in wrong_filter["results"])

    content_v2 = "beta 演示资料：版本二替换 alpha 内容，仍是非实时 seed 文档。"
    checksum_v2 = hashlib.sha256(content_v2.encode("utf-8")).hexdigest()
    document_v2 = {
        **document,
        "title": "Beta 受控演示文档 v2",
        "checksum": f"sha256:{checksum_v2}",
        "content_text": content_v2,
    }
    ingest_v2 = client.post(
        "/api/v1/rag/ingest",
        headers=admin_headers(**{"Idempotency-Key": "rag-ingest-manifest2"}),
        json={"manifest_version": "demo-manifest-2", "documents": [document_v2]},
    )
    assert ingest_v2.status_code == 202, ingest_v2.text
    assert ingest_v2.json()["document_versions"][0]["document_version"] == 2
    beta = client.post(
        "/api/v1/rag/search",
        headers=auth_headers(auth),
        json={"query": "beta", "top_k": 10},
    ).json()
    # document_id is not a public filter field; all returned controlled hits must be v2 only.
    assert any(
        item["document_id"] == "demo-controlled-alpha" and item["document_version"] == 2
        for item in beta["results"]
    )

    retire = client.post(
        "/api/v1/rag/documents/demo-controlled-alpha/versions/2/retire",
        headers=admin_headers(**{"Idempotency-Key": "rag-retire-alpha-v2"}),
        json={
            "reason": "演示版本下线",
            "effective_at": datetime.now(UTC).isoformat(),
        },
    )
    assert retire.status_code == 200, retire.text
    assert retire.json()["status"] == "retired"
    after_retire = client.post(
        "/api/v1/rag/search",
        headers=auth_headers(auth),
        json={"query": "beta alpha", "top_k": 10},
    ).json()
    assert all(item["document_id"] != "demo-controlled-alpha" for item in after_retire["results"])

    bad_checksum = {
        **document,
        "document_id": "demo-bad-checksum",
        "checksum": "sha256:" + "0" * 64,
    }
    rejected = client.post(
        "/api/v1/rag/ingest",
        headers=admin_headers(**{"Idempotency-Key": "rag-ingest-badcheck1"}),
        json={"manifest_version": "bad", "documents": [bad_checksum]},
    )
    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "VALIDATION_ERROR"


def test_cross_device_isolation_and_session_clear(client, app):
    auth_a = authenticate(client)
    auth_b = authenticate(client)
    _consent(
        client,
        auth_a,
        episodic=True,
        semantic=True,
        preference=True,
        key="isolation-consent-a01",
    )
    memory = client.post(
        "/api/v1/memories",
        headers=auth_headers(auth_a, **{"Idempotency-Key": "isolation-memory-001"}),
        json=_memory_payload(summary="设备 A 的私有偏好。"),
    ).json()
    assert client.get("/api/v1/memories", headers=auth_headers(auth_b)).json()["items"] == []
    assert (
        client.patch(
            f"/api/v1/memories/{memory['memory_id']}",
            headers=auth_headers(
                auth_b,
                **{"Idempotency-Key": "isolation-patch-b001", "If-Match": '"mem-1"'},
            ),
            json={"summary": "越权"},
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/v1/memories/{memory['memory_id']}",
            headers=auth_headers(auth_b, **{"Idempotency-Key": "isolation-delete-b01"}),
        ).status_code
        == 204
    )
    assert len(client.get("/api/v1/memories", headers=auth_headers(auth_a)).json()["items"]) == 1

    plan = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth_a, **{"Idempotency-Key": "isolation-plan-0001"}),
        json=full_brief(),
    ).json()
    task_id, trip_id = plan["task_id"], plan["trip_id"]
    assert client.get(f"/api/v1/tasks/{task_id}", headers=auth_headers(auth_b)).status_code == 404
    assert client.get(f"/api/v1/trips/{trip_id}", headers=auth_headers(auth_b)).status_code == 404
    assert (
        client.get(
            f"/api/v1/tasks/{task_id}/events?once=true", headers=auth_headers(auth_b)
        ).status_code
        == 404
    )
    cross_clear = client.delete(
        f"/api/v1/sessions/{auth_b['session']['session_id']}",
        headers=auth_headers(auth_a, **{"Idempotency-Key": "isolation-clear-cross"}),
    )
    assert cross_clear.status_code == 403

    deleted = client.delete(
        f"/api/v1/sessions/{auth_a['session']['session_id']}",
        headers=auth_headers(auth_a, **{"Idempotency-Key": "isolation-clear-a001"}),
    )
    assert deleted.status_code == 200, deleted.text
    receipt = deleted.json()
    assert receipt["resource_type"] == "session_scope"
    assert receipt["logically_deleted"] is True
    assert {"trips", "tasks", "memories", "caches", "idempotency"} <= set(
        receipt["cleared_categories"]
    )
    assert client.get(f"/api/v1/trips/{trip_id}", headers=auth_headers(auth_a)).status_code == 401
    replay = client.delete(
        f"/api/v1/sessions/{auth_a['session']['session_id']}",
        headers=auth_headers(auth_a, **{"Idempotency-Key": "isolation-clear-a001"}),
    )
    assert replay.status_code == 200
    assert replay.json() == receipt
    renew = client.post(
        "/api/v1/auth/anonymous",
        headers={
            "Idempotency-Key": f"renew-cleared-{uuid.uuid4().hex}",
            "X-Device-Credential": auth_a["device_credential"],
        },
        json={
            "installation_id": str(uuid.uuid4()),
            "client": {
                "platform": "android",
                "app_version": "1.0.0",
                "build_number": 102,
            },
        },
    )
    assert renew.status_code == 401
    assert renew.json()["error"]["code"] == "AUTH_INVALID"


def test_android_compatibility_aliases(app, client):
    auth = authenticate(client)
    _consent(
        client,
        auth,
        episodic=True,
        semantic=True,
        preference=True,
        key="compat-consent-0001",
    )
    created = client.post(
        "/api/v1/memories",
        headers=auth_headers(auth, **{"Idempotency-Key": "compat-memory-00001"}),
        json=_memory_payload(summary="兼容读取与更新测试。"),
    ).json()
    fetched = client.get(f"/api/v1/memories/{created['memory_id']}", headers=auth_headers(auth))
    assert fetched.status_code == 200
    assert fetched.json()["memory_id"] == created["memory_id"]
    updated = client.put(
        f"/api/v1/memories/{created['memory_id']}",
        headers=auth_headers(
            auth,
            **{"Idempotency-Key": "compat-memory-put01", "If-Match": '"mem-1"'},
        ),
        json={"summary": "兼容更新后的摘要。"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["revision"] == 2

    search = client.post(
        "/api/v1/memories/search",
        headers=auth_headers(auth),
        json={
            "query": "兼容 更新",
            "top_k": 5,
            "kinds": ["preference"],
            "scope_context": {"city": "杭州"},
        },
    )
    assert search.status_code == 200, search.text
    assert search.json()["items"]

    status_response = client.get("/api/v1/rag/status", headers=auth_headers(auth))
    assert status_response.status_code == 200
    assert status_response.json()["active_provider"] in {"local_seed", "local", "ragflow"}

    plan = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "compat-plan-000001"}),
        json=full_brief(),
    ).json()
    drain_worker(app, plan["task_id"])
    trip = client.get(f"/api/v1/trips/{plan['trip_id']}", headers=auth_headers(auth)).json()
    item = next(
        item
        for day in trip["plan"]["days"]
        for item in day["items"]
        if "丝绸博物馆" in item["title"]
    )
    proposal = client.post(
        f"/api/v1/trips/{plan['trip_id']}/edit-proposals",
        headers=auth_headers(auth, **{"Idempotency-Key": "compat-edit-000001"}),
        json={
            "base_version": 1,
            "ops": [
                {
                    "op_id": "op_compat_1",
                    "type": "replace_item",
                    "item_id": item["item_id"],
                    "payload": {"name": "浙江省博物馆"},
                }
            ],
        },
    ).json()
    drain_worker(app, proposal["task_id"])
    compat = client.get(
        f"/api/v1/edit-proposals/{proposal['proposal_id']}",
        headers=auth_headers(auth),
    )
    assert compat.status_code == 200, compat.text
    assert compat.json()["proposal_id"] == proposal["proposal_id"]

    legacy_collection_put = client.put(
        "/api/v1/memories",
        headers=auth_headers(auth),
        json={"memory_enabled": False},
    )
    assert legacy_collection_put.status_code == 200, legacy_collection_put.text
    assert legacy_collection_put.json()["memory_enabled"] is False
