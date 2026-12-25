from __future__ import annotations

import hashlib
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest
from conftest import admin_headers, auth_headers, authenticate, drain_worker, full_brief
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.budget import TaskBudget
from app.config import Settings
from app.contract_rag import search_contract
from app.contract_schemas import RagSearchRequest
from app.database import Database, utcnow
from app.main import create_app
from app.orm import Memory as MemoryRow
from app.orm import RagDocument
from app.providers import ProviderHub, RAGFlowClient
from app.worker import TaskWorker


def _app(tmp_path: Path, name: str, **overrides):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / (name + '.db')}",
        app_mode=overrides.pop("app_mode", "demo"),
        inline_worker=False,
        worker_poll_interval=0.01,
        worker_lease_seconds=2,
        worker_max_attempts=3,
        sse_poll_interval=0.01,
        sse_heartbeat_seconds=0.05,
        rag_admin_token="test-admin-token-0123456789abcdef",
        **overrides,
    )
    return create_app(settings)


def _close(app) -> None:
    app.state.worker.stop()
    app.state.database.dispose()


def _grant(client: TestClient, auth: dict, **categories) -> None:
    response = client.put(
        "/api/v1/memories/consent",
        headers=auth_headers(auth, **{"Idempotency-Key": f"review-consent-{uuid.uuid4().hex}"}),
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


def _memory_payload(key: str, *, valid_from: str | None, valid_until: str | None):
    return {
        "kind": "preference",
        "namespace": "travel.preference",
        "key": key,
        "value": {"value": key},
        "summary": key,
        "importance": 0.8,
        "valid_from": valid_from,
        "valid_until": valid_until,
        "scope_context": {},
    }


def _doc_payload(
    document_id: str,
    token: str,
    *,
    source_class: str = "official",
    valid_from: str = "2026-01-01T00:00:00Z",
    valid_until: str = "2030-12-31T00:00:00Z",
):
    content = f"{token} 杭州 官方受控资料"
    return {
        "document_id": document_id,
        "title": f"Reviewed {document_id}",
        "language": "zh-CN",
        "source_class": source_class,
        "source_uri": f"https://official.example/{document_id}",
        "license": "CC-BY-4.0",
        "publisher": "Review QA",
        "authority": "official",
        "retrieved_at": "2026-12-25T00:00:00Z",
        "valid_from": valid_from,
        "valid_until": valid_until,
        "city_codes": ["CN-330100"],
        "region_codes": ["CN-ZJ"],
        "categories": ["guide"],
        "entity_ids": [document_id],
        "review_status": "approved",
        "reviewer": "qa",
        "checksum": f"sha256:{hashlib.sha256(content.encode()).hexdigest()}",
        "content_text": content,
    }


def _ingest(client: TestClient, document: dict):
    return client.post(
        "/api/v1/rag/ingest",
        headers=admin_headers(**{"Idempotency-Key": f"review-ingest-{uuid.uuid4().hex}"}),
        json={"manifest_version": "review-manifest-v1", "documents": [document]},
    )


def _retire(client: TestClient, document_id: str, version: int = 1):
    return client.post(
        f"/api/v1/rag/documents/{document_id}/versions/{version}/retire",
        headers=admin_headers(**{"Idempotency-Key": f"review-retire-{uuid.uuid4().hex}"}),
        json={
            "reason": "review regression",
            "effective_at": (utcnow() - timedelta(minutes=1)).isoformat() + "Z",
        },
    )


def _live_rag_settings(tmp_path: Path, name: str, **overrides) -> Settings:
    values = dict(
        database_url=f"sqlite:///{tmp_path / (name + '.db')}",
        app_mode="live",
        inline_worker=False,
        llm_provider="openai_compatible",
        llm_base_url="https://llm.invalid/v1",
        llm_api_key="test",
        llm_model="test",
        map_provider="amap",
        amap_api_key="test",
        weather_provider="open_meteo",
        open_meteo_base_url="https://weather.invalid/v1",
        rag_provider="local",
        rag_admin_token="test-admin-token-0123456789abcdef",
    )
    values.update(overrides)
    return Settings(**values)


def test_stale_initial_auth_replay_after_renewal_returns_409_without_revoking_current(tmp_path):
    app = _app(tmp_path, "auth-replay-after-renewal")
    try:
        with TestClient(app) as client:
            initial_key = f"auth-initial-{uuid.uuid4().hex}"
            initial_payload = {
                "installation_id": str(uuid.uuid4()),
                "client": {
                    "platform": "android",
                    "app_version": "1.0.0",
                    "build_number": 100,
                },
            }
            first = client.post(
                "/api/v1/auth/anonymous",
                headers={"Idempotency-Key": initial_key},
                json=initial_payload,
            )
            assert first.status_code == 201
            first_auth = first.json()
            renewed = client.post(
                "/api/v1/auth/anonymous",
                headers={
                    "Idempotency-Key": f"auth-renew-{uuid.uuid4().hex}",
                    "X-Device-Credential": first_auth["device_credential"],
                },
                json=initial_payload,
            )
            assert renewed.status_code == 200
            renewed_auth = renewed.json()
            stale = client.post(
                "/api/v1/auth/anonymous",
                headers={"Idempotency-Key": initial_key},
                json=initial_payload,
            )
            assert stale.status_code == 409
            assert stale.json()["error"]["code"] == "SESSION_REPLAY_SUPERSEDED"
            assert (
                client.get(
                    "/api/v1/memories/consent",
                    headers={"Authorization": f"Bearer {renewed_auth['access_token']}"},
                ).status_code
                == 200
            )
            assert (
                client.get(
                    "/api/v1/memories/consent",
                    headers={"Authorization": f"Bearer {first_auth['access_token']}"},
                ).status_code
                == 401
            )
    finally:
        _close(app)


def test_compat_memory_put_enforces_category_consent_and_batch_atomicity(tmp_path):
    app = _app(tmp_path, "compat-consent-atomic")
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            _grant(client, auth, episodic=False, semantic=False, preference=True)
            denied = client.put(
                "/api/v1/memories",
                headers=auth_headers(auth),
                json={
                    "replace_existing": False,
                    "items": [
                        {
                            "kind": "preference",
                            "key": "allowed_but_atomic",
                            "content": "must roll back with denied batch",
                            "source": "user_explicit",
                        },
                        {
                            "kind": "semantic",
                            "key": "denied_semantic",
                            "content": "must not store",
                            "source": "user_explicit",
                        },
                    ],
                },
            )
            assert denied.status_code == 403
            assert denied.json()["error"]["code"] == "MEMORY_CONSENT_REQUIRED"
            listed = client.get("/api/v1/memories?status=active", headers=auth_headers(auth)).json()
            assert listed["items"] == []
    finally:
        _close(app)


def test_empty_itinerary_fails_and_late_window_is_explicitly_shortened(tmp_path):
    app = _app(tmp_path, "empty-and-late")
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            empty_payload = full_brief()
            empty_payload["brief"].update(
                {"must_visit": [], "avoid": ["西湖", "丝绸博物馆", "河坊街"]}
            )
            empty = client.post(
                "/api/v1/trips/plan",
                headers=auth_headers(auth, **{"Idempotency-Key": f"empty-plan-{uuid.uuid4().hex}"}),
                json=empty_payload,
            )
            drain_worker(app, empty.json()["task_id"])
            empty_task = client.get(
                f"/api/v1/tasks/{empty.json()['task_id']}", headers=auth_headers(auth)
            ).json()
            assert empty_task["status"] == "failed"
            assert "NO_ITINERARY_ITEMS" in empty_task["error"]["unmet_constraints"]

            late_payload = full_brief()
            late_payload["brief"].update(
                {
                    "start_date": "2027-04-10",
                    "end_date": "2027-04-10",
                    "must_visit": [{"name": "西湖风景名胜区"}],
                    "avoid": ["中国丝绸博物馆", "河坊街"],
                    "arrival_constraint": "杭州东站 18:30 抵达",
                    "departure_constraint": "杭州东站 19:00 返程",
                }
            )
            late = client.post(
                "/api/v1/trips/plan",
                headers=auth_headers(auth, **{"Idempotency-Key": f"late-plan-{uuid.uuid4().hex}"}),
                json=late_payload,
            )
            drain_worker(app, late.json()["task_id"])
            late_task = client.get(
                f"/api/v1/tasks/{late.json()['task_id']}", headers=auth_headers(auth)
            ).json()
            assert late_task["status"] == "succeeded", late_task
            trip = client.get(
                f"/api/v1/trips/{late.json()['trip_id']}", headers=auth_headers(auth)
            ).json()
            item = trip["plan"]["days"][0]["items"][0]
            assert (item["start_time"], item["end_time"], item["duration_minutes"]) == (
                "18:30",
                "19:00",
                30,
            )
            with app.state.database.session() as session:
                from app.orm import PlanVersion

                row = session.scalar(
                    select(PlanVersion).where(PlanVersion.trip_id == late.json()["trip_id"])
                )
                assert any(
                    "显式缩短时长" in action
                    for action in row.snapshot_json.get("repair_actions") or []
                )
    finally:
        _close(app)


def test_graph_uses_contract_rag_metadata_and_retire_invalidates_stale_cache(tmp_path):
    app = _app(tmp_path, "unified-rag")
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            token = f"unifiedtoken{uuid.uuid4().hex[:10]}"
            ingested = _ingest(client, _doc_payload("doc_unified", token, source_class="seed_demo"))
            assert ingested.status_code == 202, ingested.text
            payload = full_brief()
            payload["brief"]["preferences"] = [token]
            first = client.post(
                "/api/v1/trips/plan",
                headers=auth_headers(
                    auth, **{"Idempotency-Key": f"rag-plan-before-{uuid.uuid4().hex}"}
                ),
                json=payload,
            )
            drain_worker(app, first.json()["task_id"])
            trip_before = client.get(
                f"/api/v1/trips/{first.json()['trip_id']}", headers=auth_headers(auth)
            ).json()
            before_docs = {
                item["document_id"] for item in trip_before["evidence"] if item["document_id"]
            }
            assert "doc_unified" in before_docs
            assert "doc_unified@v1" not in before_docs
            rag_ev = next(
                item for item in trip_before["evidence"] if item["document_id"] == "doc_unified"
            )
            assert rag_ev["source_class"] == "seed_demo"
            assert rag_ev["valid_until"] is not None
            assert "freshness" in rag_ev["coverage_fields"]
            assert "authority" in rag_ev["coverage_fields"]

            assert _retire(client, "doc_unified").status_code == 200
            second = client.post(
                "/api/v1/trips/plan",
                headers=auth_headers(
                    auth, **{"Idempotency-Key": f"rag-plan-after-{uuid.uuid4().hex}"}
                ),
                json=payload,
            )
            drain_worker(app, second.json()["task_id"])
            trip_after = client.get(
                f"/api/v1/trips/{second.json()['trip_id']}", headers=auth_headers(auth)
            ).json()
            assert "doc_unified" not in {
                item["document_id"] for item in trip_after["evidence"] if item["document_id"]
            }
    finally:
        _close(app)


def test_live_readiness_excludes_seeds_and_time_sensitive_rag_is_static_unavailable(tmp_path):
    settings = _live_rag_settings(tmp_path, "live-ready")
    app = create_app(settings)
    try:
        with TestClient(app) as client:
            ready = client.get("/api/v1/ready")
            assert ready.status_code == 200, ready.text
            body = ready.json()
            assert body["capabilities"]["local_documents"] == 0
            assert body["capabilities"]["rag_ready"] is False
            assert body["checks"]["rag"]["status"] == "degraded"
            assert body["degraded"] is True
            auth = authenticate(client)
            baseline = client.post(
                "/api/v1/rag/search",
                headers=auth_headers(auth),
                json={"query": "杭州 今天天气", "top_k": 5},
            ).json()
            assert baseline["results"] == []
            assert baseline["time_sensitive_fact_status"] == "unavailable"

            token = f"weathertoken{uuid.uuid4().hex[:8]}"
            ingested = _ingest(client, _doc_payload("doc_live_official", token))
            assert ingested.status_code == 202, ingested.text
            assert client.get("/api/v1/ready").json()["capabilities"]["rag_ready"] is True
            searched = client.post(
                "/api/v1/rag/search",
                headers=auth_headers(auth),
                json={"query": f"杭州今天天气 {token}", "top_k": 5},
            ).json()
            assert searched["results"]
            assert searched["time_sensitive_fact_status"] == "unavailable"
            assert searched["degraded"] is True
            assert all(item["freshness"] == "static_reference" for item in searched["results"])
            assert all(item["source_class"] == "official" for item in searched["results"])

            with app.state.database.session() as session:
                hub = ProviderHub(
                    settings,
                    session,
                    device_id=auth["session"]["device_scope_id"],
                    session_id=auth["session"]["session_id"],
                    trip_id="trip-live-rag",
                    task_id="task-live-rag",
                )
                evidence = hub.research_rag(
                    {
                        "destination": "杭州",
                        "preferences": [token, "杭州今天天气"],
                        "dates": ["2027-04-10"],
                        "_contract_context": {"timezone": "Asia/Shanghai"},
                    }
                )
            assert evidence
            normalized = evidence[0]["normalized"]
            assert normalized["document_id"] == "doc_live_official"
            assert normalized["source_class"] == "official"
            assert normalized["authority"] == "official"
            assert normalized["valid_until"]
            assert normalized["freshness"] == "static_reference"
            assert normalized["time_sensitive_fact_status"] == "unavailable"
    finally:
        _close(app)


def test_live_ingest_rejects_seed_and_expired_documents(tmp_path):
    settings = _live_rag_settings(tmp_path, "live-ingest-governance")
    app = create_app(settings)
    try:
        with TestClient(app) as client:
            seed = _ingest(
                client,
                _doc_payload("doc_seed_live", "seed-live", source_class="seed_demo"),
            )
            assert seed.status_code == 422
            assert seed.json()["error"]["field_errors"][0]["code"] == "LIVE_SEED_SOURCE_REJECTED"
            expired = _ingest(
                client,
                _doc_payload(
                    "doc_expired_live",
                    "expired-live",
                    valid_from="2020-01-01T00:00:00Z",
                    valid_until="2021-01-01T00:00:00Z",
                ),
            )
            assert expired.status_code == 422
            assert expired.json()["error"]["field_errors"][0]["code"] == "DOCUMENT_EXPIRED"
    finally:
        _close(app)


def test_ragflow_rejects_draft_expired_seed_and_recomputes_freshness(tmp_path, monkeypatch):
    settings = _live_rag_settings(
        tmp_path,
        "ragflow-governance",
        rag_provider="ragflow",
        ragflow_base_url="https://ragflow.invalid",
        ragflow_api_key="rag-key",
        ragflow_dataset_id="dataset-1",
    )
    database = Database(settings)
    database.init()

    class Response:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

    def stale_response(*args, **kwargs):
        return Response(
            {
                "code": 0,
                "data": {
                    "index_version": "stale-index",
                    "chunks": [
                        {
                            "id": "chk_stale",
                            "document_id": "doc_stale",
                            "document_name": "Stale Draft",
                            "content": "Expired draft content presented as live.",
                            "similarity": 0.99,
                            "document_metadata": {
                                "document_version": 1,
                                "source_uri": "https://official.example/stale",
                                "source_class": "seed_demo",
                                "authority": "seed",
                                "license": "demo",
                                "review_status": "draft",
                                "city_codes": ["CN-330100"],
                                "retrieved_at": "2020-01-01T00:00:00Z",
                                "valid_from": "2019-01-01T00:00:00Z",
                                "valid_until": "2020-02-01T00:00:00Z",
                                "freshness": "live",
                            },
                        }
                    ],
                },
            }
        )

    import app.providers as providers

    monkeypatch.setattr(providers.httpx, "post", stale_response)
    try:
        with database.session() as session:
            refused = search_contract(
                settings,
                session,
                RagSearchRequest(
                    query="历史资料",
                    top_k=5,
                    filters={"city_codes": ["CN-330100"]},
                    allow_fallback=False,
                ),
                device_scope_id="scope-review",
            )
            assert refused.retrieval_mode == "ragflow"
            assert refused.degraded is True
            assert refused.results == []
            assert RAGFlowClient(settings).search("历史资料", 5, {}) == []
    finally:
        database.dispose()


def test_ragflow_ingest_metadata_roundtrip_and_retrieval_loop(tmp_path, monkeypatch):
    settings = _live_rag_settings(
        tmp_path,
        "ragflow-roundtrip",
        rag_provider="ragflow",
        ragflow_base_url="https://ragflow.invalid",
        ragflow_api_key="rag-key",
        ragflow_dataset_id="dataset-1",
    )
    app = create_app(settings)
    captured_updates: dict[str, object] = {}
    calls: list[tuple[str, str]] = []
    retrieval_bodies: list[dict[str, object]] = []

    class Response:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

    def fake_post(url, **kwargs):
        calls.append(("POST", url))
        if url.endswith("/documents"):
            return Response({"code": 0, "data": [{"id": "rag-doc-1"}]})
        if url.endswith("/chunks"):
            return Response({"code": 0, "data": {"parsed": True}})
        if url.endswith("/metadata/update"):
            for update in kwargs["json"]["updates"]:
                captured_updates[update["key"]] = update["value"]
            return Response({"code": 0, "data": {"updated": 1, "matched_docs": 1}})
        if url.endswith("/retrieval"):
            retrieval_bodies.append(kwargs["json"])
            return Response(
                {
                    "code": 0,
                    "data": {
                        "index_version": "ragflow-index-v2",
                        "chunks": [
                            {
                                "id": "chunk-roundtrip",
                                "document_id": "rag-doc-1",
                                "document_name": captured_updates.get("title", "Reviewed"),
                                "content": "roundtripofficialtoken 杭州 官方受控资料",
                                "similarity": 0.95,
                                "document_metadata": dict(captured_updates),
                            }
                        ],
                    },
                }
            )
        raise AssertionError(f"unexpected POST {url}")

    def fake_get(url, **kwargs):
        calls.append(("GET", url))
        assert url.endswith("/documents")
        return Response(
            {
                "code": 0,
                "data": {
                    "docs": [
                        {
                            "id": "rag-doc-1",
                            "document_metadata": dict(captured_updates),
                        }
                    ]
                },
            }
        )

    import app.providers as providers

    monkeypatch.setattr(providers.httpx, "post", fake_post)
    monkeypatch.setattr(providers.httpx, "get", fake_get)
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            document = _doc_payload("doc_roundtrip", "roundtripofficialtoken")
            ingested = _ingest(client, document)
            assert ingested.status_code == 202, ingested.text
            assert ingested.json()["degraded"] is False
            assert any("metadata/update" in url for _, url in calls)
            required_keys = {
                "logical_document_id",
                "title",
                "document_version",
                "source_uri",
                "source",
                "source_class",
                "authority",
                "license",
                "language",
                "valid_from",
                "valid_until",
                "review_status",
                "status",
                "city_code",
                "city_codes",
                "categories",
                "tags",
                "manifest_version",
                "checksum",
            }
            assert required_keys <= set(captured_updates)
            with app.state.database.session() as session:
                row = session.scalar(
                    select(RagDocument).where(RagDocument.logical_id == "doc_roundtrip")
                )
                assert row.external_ids_json == ["rag-doc-1"]
            searched = client.post(
                "/api/v1/rag/search",
                headers=auth_headers(auth),
                json={
                    "query": "roundtripofficialtoken",
                    "top_k": 5,
                    "filters": {
                        "city_codes": ["CN-330100"],
                        "language": "zh-CN",
                        "source_classes": ["official"],
                        "as_of_date": "2027-04-10",
                    },
                },
            )
            assert searched.status_code == 200, searched.text
            body = searched.json()
            assert body["retrieval_mode"] == "ragflow"
            assert body["degraded"] is False
            hit = body["results"][0]
            assert hit["document_id"] == "doc_roundtrip"
            assert hit["document_version"] == 1
            assert hit["source_uri"] == document["source_uri"]
            assert hit["license"] == document["license"]
            assert hit["authority"] == "official"
            assert hit["freshness"] == "static_reference"
            assert hit["valid_until"] is not None
            conditions = retrieval_bodies[0]["metadata_condition"]["conditions"]
            condition_names = {item["name"] for item in conditions}
            assert {
                "city_codes",
                "language",
                "source_class",
                "valid_from",
                "valid_until",
            } <= condition_names
            city_condition = next(item for item in conditions if item["name"] == "city_codes")
            assert city_condition["value"] == "CN-330100"
    finally:
        _close(app)


def test_total_token_budget_is_reserved_before_call_and_recovery_is_conservative(tmp_path):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'token-budget.db'}",
        app_mode="live",
        inline_worker=False,
        llm_provider="openai_compatible",
        llm_base_url="https://llm.invalid/v1",
        llm_api_key="secret",
        llm_model="model",
        llm_max_calls_per_task=3,
        llm_max_output_tokens=2000,
        llm_max_total_tokens_per_task=100,
    )
    database = Database(settings)
    database.init()
    requests: list[dict] = []

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "choices": [{"message": {"content": json.dumps({"days": []})}}],
                "usage": {"total_tokens": 90},
            }

    def fake_post(_url, **kwargs):
        requests.append(kwargs["json"])
        return Response()

    import app.providers as providers

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(providers.httpx, "post", fake_post)
    try:
        with database.session() as session:
            hub = ProviderHub(
                settings,
                session,
                device_id="scope-budget",
                session_id="sess-budget",
                trip_id="trip-budget",
                task_id="task-budget",
            )
            brief = {"destination": "杭州"}
            first = hub.maybe_plan_with_llm(brief=brief, candidates=[], dates=["2027-04-10"])
            second = hub.maybe_plan_with_llm(brief=brief, candidates=[], dates=["2027-04-10"])
            assert first.provider == "openai_compatible"
            assert second.provider == "deterministic_local"
            assert len(requests) == 1
            assert requests[0]["max_tokens"] == 100
            assert hub.metrics["model_tokens"] == 90
            assert hub.metrics["budget_rejections"] >= 1

            budget = TaskBudget(settings)
            with ThreadPoolExecutor(max_workers=2) as pool:
                allocations = list(
                    pool.map(
                        lambda _: budget.reserve_model(
                            settings.llm_max_output_tokens,
                            min_output_tokens=64,
                        ),
                        range(2),
                    )
                )
            assert sorted(value or 0 for value in allocations) == [0, 100]
            first_reserved = next(value for value in allocations if value)
            budget.finish(
                "model",
                success=True,
                tokens=90,
                latency_ms=1,
                reserved_tokens=first_reserved,
            )
            recovered = TaskBudget(
                settings,
                initial={
                    "model_tokens": 10,
                    "in_flight_model_calls": 1,
                    "in_flight_model_tokens": 80,
                },
            )
            assert recovered.metrics["model_tokens"] == 90
            assert recovered.reserve_model(2000, min_output_tokens=64) is None
    finally:
        monkeypatch.undo()
        database.dispose()


def test_model_overspend_and_missing_usage_are_counted_against_the_hard_cap(tmp_path, monkeypatch):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'token-overspend.db'}",
        app_mode="live",
        inline_worker=False,
        llm_provider="openai_compatible",
        llm_base_url="https://llm.invalid/v1",
        llm_api_key="secret",
        llm_model="model",
        llm_max_calls_per_task=3,
        llm_max_output_tokens=2000,
        llm_max_total_tokens_per_task=100,
    )
    database = Database(settings)
    database.init()
    requests: list[dict] = []

    class Response:
        def __init__(self, usage):
            self.usage = usage

        def raise_for_status(self):
            return None

        def json(self):
            payload = {
                "choices": [{"message": {"content": json.dumps({"days": []})}}],
            }
            if self.usage is not None:
                payload["usage"] = self.usage
            return payload

    def fake_post(_url, **kwargs):
        requests.append(kwargs["json"])
        if len(requests) == 1:
            return Response({"total_tokens": 120})
        return Response(None)

    import app.providers as providers

    monkeypatch.setattr(providers.httpx, "post", fake_post)
    try:
        with database.session() as session:
            overspent = ProviderHub(
                settings,
                session,
                device_id="scope-overspend",
                session_id="sess-overspend",
                trip_id="trip-overspend",
                task_id="task-overspend",
            )
            brief = {"destination": "杭州"}
            first = overspent.maybe_plan_with_llm(brief=brief, candidates=[], dates=["2027-04-10"])
            second = overspent.maybe_plan_with_llm(brief=brief, candidates=[], dates=["2027-04-10"])
            assert first.provider == second.provider == "deterministic_local"
            assert len(requests) == 1
            assert overspent.metrics["model_tokens"] == 120
            assert overspent.metrics["model_tokens_over_reservation"] == 20
            assert overspent.metrics["model_failures"] == 1

            untracked = ProviderHub(
                settings,
                session,
                device_id="scope-untracked",
                session_id="sess-untracked",
                trip_id="trip-untracked",
                task_id="task-untracked",
            )
            called = untracked.maybe_plan_with_llm(brief=brief, candidates=[], dates=["2027-04-10"])
            blocked = untracked.maybe_plan_with_llm(
                brief=brief, candidates=[], dates=["2027-04-10"]
            )
            assert called.provider == "openai_compatible"
            assert blocked.provider == "deterministic_local"
            assert len(requests) == 2
            assert untracked.metrics["model_tokens"] == 100
            assert untracked.metrics["budget_rejections"] >= 1
    finally:
        database.dispose()


def test_memory_sql_validity_pagination_keyset_and_window_validation(tmp_path):
    app = _app(tmp_path, "memory-pagination")
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            _grant(client, auth)

            def create(key: str, valid_from: str | None, valid_until: str | None):
                return client.post(
                    "/api/v1/memories",
                    headers=auth_headers(auth, **{"Idempotency-Key": f"mem-{uuid.uuid4().hex}"}),
                    json=_memory_payload(key, valid_from=valid_from, valid_until=valid_until),
                )

            now = utcnow()
            invalid_window = create(
                "invalid_window",
                (now + timedelta(days=20)).isoformat(),
                (now + timedelta(days=10)).isoformat(),
            )
            assert invalid_window.status_code == 422
            assert (
                invalid_window.json()["error"]["field_errors"][0]["code"]
                == "INVALID_VALIDITY_WINDOW"
            )
            past = create(
                "already_expired",
                (now - timedelta(days=5)).isoformat(),
                (now - timedelta(days=1)).isoformat(),
            )
            assert past.status_code == 422
            assert past.json()["error"]["field_errors"][0]["code"] == "VALIDITY_ENDED"

            for index in range(3):
                created = create(
                    f"valid_{index}",
                    (now - timedelta(days=2)).isoformat(),
                    (now + timedelta(days=30 + index)).isoformat(),
                )
                assert created.status_code == 201, created.text
            page1 = client.get("/api/v1/memories?limit=2", headers=auth_headers(auth)).json()
            assert len(page1["items"]) == 2
            assert page1["next_cursor"]
            page2 = client.get(
                f"/api/v1/memories?limit=2&cursor={page1['next_cursor']}",
                headers=auth_headers(auth),
            ).json()
            assert len(page2["items"]) == 1
            assert page2["next_cursor"] is None
            keys = [item["key"] for item in [*page1["items"], *page2["items"]]]
            assert sorted(keys) == ["valid_0", "valid_1", "valid_2"]
            assert len(set(keys)) == 3

            utc_window = create(
                "utc_normalized",
                "2027-01-01T08:00:00+08:00",
                "2027-01-02T08:00:00+08:00",
            )
            assert utc_window.status_code == 201, utc_window.text
            assert utc_window.json()["valid_from"].startswith("2027-01-01T00:00:00")
            with app.state.database.session() as session:
                row = session.get(MemoryRow, utc_window.json()["memory_id"])
                assert row.valid_from == utcnow().replace(
                    year=2027, month=1, day=1, hour=0, minute=0, second=0, microsecond=0
                )
    finally:
        _close(app)


def test_edit_cancel_terminal_event_is_task_cancelled(tmp_path):
    app = _app(tmp_path, "edit-cancel-event")
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            planned = client.post(
                "/api/v1/trips/plan",
                headers=auth_headers(auth, **{"Idempotency-Key": f"plan-{uuid.uuid4().hex}"}),
                json=full_brief(),
            ).json()
            drain_worker(app, planned["task_id"])
            trip = client.get(
                f"/api/v1/trips/{planned['trip_id']}", headers=auth_headers(auth)
            ).json()
            target = next(
                item
                for day in trip["plan"]["days"]
                for item in day["items"]
                if "丝绸博物馆" in item["title"]
            )
            proposal = client.post(
                f"/api/v1/trips/{planned['trip_id']}/edit-proposals",
                headers=auth_headers(auth, **{"Idempotency-Key": f"edit-{uuid.uuid4().hex}"}),
                json={
                    "base_version": 1,
                    "ops": [
                        {
                            "op_id": "op_cancel_review",
                            "type": "remove_item",
                            "item_id": target["item_id"],
                            "payload": {},
                        }
                    ],
                },
            ).json()
            task_id = proposal["task_id"]
            worker = TaskWorker(
                app.state.settings,
                app.state.database,
                worker_id="review-cancel-worker",
            )
            assert worker.claim_task() == task_id
            cancelled = client.post(
                f"/api/v1/tasks/{task_id}/cancel",
                headers=auth_headers(auth, **{"Idempotency-Key": f"cancel-{uuid.uuid4().hex}"}),
            )
            assert cancelled.status_code == 202
            assert cancelled.json()["status"] == "running"
            worker.execute(task_id)
            snapshot = client.get(f"/api/v1/tasks/{task_id}", headers=auth_headers(auth)).json()
            events_text = client.get(
                f"/api/v1/tasks/{task_id}/events?once=true", headers=auth_headers(auth)
            ).text
            events = [
                json.loads(line.removeprefix("data: "))
                for line in events_text.splitlines()
                if line.startswith("data: ")
            ]
            assert snapshot["status"] == "cancelled"
            assert events[-1]["event"] == "task.cancelled"
            assert events[-1]["payload"]["error_code"] == "cancelled"
    finally:
        _close(app)


def test_edit_cancel_via_retry_finalizer_closes_proposal_with_task_cancelled(tmp_path, monkeypatch):
    app = _app(tmp_path, "edit-cancel-retry-finalizer")
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            planned = client.post(
                "/api/v1/trips/plan",
                headers=auth_headers(auth, **{"Idempotency-Key": f"plan-{uuid.uuid4().hex}"}),
                json=full_brief(),
            ).json()
            drain_worker(app, planned["task_id"])
            trip = client.get(
                f"/api/v1/trips/{planned['trip_id']}", headers=auth_headers(auth)
            ).json()
            target = trip["plan"]["days"][0]["items"][0]
            proposal = client.post(
                f"/api/v1/trips/{planned['trip_id']}/edit-proposals",
                headers=auth_headers(auth, **{"Idempotency-Key": f"edit-{uuid.uuid4().hex}"}),
                json={
                    "base_version": 1,
                    "ops": [
                        {
                            "op_id": "op_cancel_retry",
                            "type": "remove_item",
                            "item_id": target["item_id"],
                            "payload": {},
                        }
                    ],
                },
            ).json()
            task_id = proposal["task_id"]
            worker = TaskWorker(
                app.state.settings,
                app.state.database,
                worker_id="review-cancel-retry-finalizer",
            )
            assert worker.claim_task() == task_id
            client.post(
                f"/api/v1/tasks/{task_id}/cancel",
                headers=auth_headers(auth, **{"Idempotency-Key": f"cancel-{uuid.uuid4().hex}"}),
            )

            import app.worker as worker_module

            def fail_edit(*args, **kwargs):
                raise RuntimeError("injected edit failure after cancellation")

            monkeypatch.setattr(worker_module, "run_edit_graph", fail_edit)
            worker.execute(task_id)

            snapshot = client.get(f"/api/v1/tasks/{task_id}", headers=auth_headers(auth)).json()
            events_text = client.get(
                f"/api/v1/tasks/{task_id}/events?once=true", headers=auth_headers(auth)
            ).text
            events = [
                json.loads(line.removeprefix("data: "))
                for line in events_text.splitlines()
                if line.startswith("data: ")
            ]
            closed = client.get(
                f"/api/v1/trips/{planned['trip_id']}/edit-proposals/{proposal['proposal_id']}",
                headers=auth_headers(auth),
            ).json()
            assert snapshot["status"] == "cancelled"
            assert closed["status"] == "cancelled"
            assert events[-1]["event"] == "task.cancelled"
            assert events[-1]["payload"]["error_code"] == "cancelled"
    finally:
        _close(app)


def test_amap_route_modes_are_passed_cached_and_unsupported_degrades(tmp_path, monkeypatch):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'amap-modes.db'}",
        app_mode="live",
        inline_worker=False,
        map_provider="amap",
        amap_api_key="amap-secret",
    )
    database = Database(settings)
    database.init()
    calls: list[tuple[str, dict]] = []

    class Response:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        if url.endswith("/walking") or url.endswith("/driving"):
            return Response(
                {
                    "status": "1",
                    "route": {"paths": [{"duration": "1200", "distance": "1800"}]},
                }
            )
        return Response(
            {
                "status": "1",
                "route": {"transits": [{"duration": "1800", "distance": "6000"}]},
            }
        )

    import app.providers as providers

    monkeypatch.setattr(providers.httpx, "get", fake_get)
    origin = {"name": "A", "evidence_id": "ev-a", "coordinates": [120.1, 30.2]}
    destination = {"name": "B", "evidence_id": "ev-b", "coordinates": [120.2, 30.3]}
    try:
        with database.session() as session:
            hub = ProviderHub(
                settings,
                session,
                device_id="route-scope",
                session_id="route-session",
                trip_id="route-trip",
                task_id="route-task",
            )
            walking = hub.estimate_route(origin, destination, "2027-04-10", mode="walking")
            walking_cached = hub.estimate_route(origin, destination, "2027-04-10", mode="walking")
            driving = hub.estimate_route(
                origin, destination, "2027-04-10", mode="driving", city="杭州"
            )
            transit = hub.estimate_route(
                origin,
                destination,
                "2027-04-10",
                mode="public_transit",
                city="杭州",
            )
            unsupported = hub.estimate_route(
                origin, destination, "2027-04-10", mode="cycling", city="杭州"
            )
            assert walking["mode"] == walking_cached["mode"] == "walking"
            assert driving["mode"] == "driving"
            assert transit["mode"] == "public_transit"
            assert transit["api_mode"] == "transit"
            assert unsupported["mode"] == "demo_buffer"
            assert unsupported["requested_mode"] == "cycling"
            assert unsupported["supported_mode"] is False
            assert [url.rsplit("/", 1)[-1] for url, _ in calls] == [
                "walking",
                "driving",
                "integrated",
            ]
            assert calls[2][1]["params"]["city"] == "杭州"
            assert any("cycling" in warning for warning in hub.metrics["warnings"])
    finally:
        database.dispose()


def test_nginx_413_envelope_and_openapi_diff_gate():
    root = Path(__file__).resolve().parents[2]
    nginx = (root / "infra" / "nginx.conf").read_text(encoding="utf-8")
    assert "error_page 413 = @request_too_large" in nginx
    assert "location @request_too_large" in nginx
    assert '"code":"REQUEST_TOO_LARGE"' in nginx
    assert "Access-Control-Allow-Origin" in nginx
    assert "X-Content-Type-Options" in nginx
    import subprocess
    import sys

    result = subprocess.run(
        [sys.executable, "scripts/export_openapi.py", "--check"],
        cwd=root / "backend",
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert '"in_sync": true' in result.stdout
