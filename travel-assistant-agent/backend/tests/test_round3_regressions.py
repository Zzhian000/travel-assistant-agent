from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import admin_headers, auth_headers, authenticate, drain_worker, full_brief
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.config import Settings
from app.database import Database, utcnow
from app.main import create_app
from app.orm import EvidenceItem, RagDocument, RagIngestion, TaskRow, ToolCache
from app.providers import ProviderHub

ADMIN_TOKEN = "test-admin-token-0123456789abcdef"


def _live_settings(tmp_path: Path, name: str, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": f"sqlite:///{tmp_path / (name + '.db')}",
        "app_mode": "live",
        "inline_worker": False,
        "llm_provider": "openai_compatible",
        "llm_base_url": "https://llm.invalid/v1",
        "llm_api_key": "round3-llm-key",
        "llm_model": "round3-model",
        "llm_max_calls_per_task": 2,
        "llm_max_output_tokens": 2000,
        "llm_max_total_tokens_per_task": 8000,
        "map_provider": "amap",
        "amap_api_key": "round3-map-key",
        "weather_provider": "open_meteo",
        "open_meteo_base_url": "https://weather.invalid/v1",
        "rag_provider": "local",
        "rag_admin_token": ADMIN_TOKEN,
        "worker_lease_seconds": 30,
        "worker_task_timeout_seconds": 120,
        "tool_timeout_seconds": 5,
        "tool_concurrency": 3,
        "worker_max_attempts": 1,
    }
    values.update(overrides)
    return Settings(**values)


class _Response:
    def __init__(self, payload: Any, *, status_code: int = 200) -> None:
        self.payload = payload
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request("POST", "https://provider.invalid")
            raise httpx.HTTPStatusError(
                "provider error",
                request=request,
                response=httpx.Response(self.status_code, request=request),
            )

    def json(self) -> Any:
        return self.payload


def _install_live_provider_mocks(monkeypatch) -> None:
    def fake_get(url: str, **kwargs: Any):
        if "restapi.amap.com/v3/place/text" in url:
            return _Response(
                {
                    "status": "1",
                    "pois": [
                        {
                            "name": "西湖风景名胜区",
                            "location": "120.15,30.24",
                            "address": "杭州市西湖区",
                            "id": "poi-west-lake",
                            "type": "风景名胜",
                            "adname": "西湖区",
                            "cost": "",
                        },
                        {
                            "name": "中国丝绸博物馆",
                            "location": "120.13,30.22",
                            "address": "杭州市西湖区",
                            "id": "poi-silk",
                            "type": "博物馆",
                            "adname": "西湖区",
                            "cost": "",
                        },
                    ],
                }
            )
        if "geocoding-api.open-meteo.com" in url:
            return _Response(
                {"results": [{"latitude": 30.24, "longitude": 120.15, "name": "杭州"}]}
            )
        if url.endswith("/forecast"):
            return _Response(
                {
                    "daily": {
                        "time": ["2027-04-10", "2027-04-11"],
                        "weather_code": [1, 2],
                        "temperature_2m_max": [22, 23],
                        "temperature_2m_min": [12, 13],
                        "precipitation_probability_max": [10, 20],
                    }
                }
            )
        if "restapi.amap.com/v3/direction" in url:
            if "/transit/" in url:
                return _Response(
                    {
                        "status": "1",
                        "route": {"transits": [{"duration": "1200", "distance": "5000"}]},
                    }
                )
            return _Response(
                {"status": "1", "route": {"paths": [{"duration": "900", "distance": "3000"}]}}
            )
        raise AssertionError(f"unexpected GET {url}")

    def fake_post(url: str, **kwargs: Any):
        if url.endswith("/chat/completions"):
            return _Response(
                {
                    "usage": {"total_tokens": 15},
                    "choices": [{"message": {"content": json.dumps({"days": []})}}],
                }
            )
        raise AssertionError(f"unexpected POST {url}")

    import app.providers as providers

    monkeypatch.setattr(providers.httpx, "get", fake_get)
    monkeypatch.setattr(providers.httpx, "post", fake_post)


@pytest.mark.parametrize(
    ("tool_concurrency", "lease_seconds"),
    [(1, 30), (2, 30), (3, 30), (1, 2), (3, 2)],
)
def test_live_sqlite_parallel_research_completes_for_concurrency_and_lease(
    tmp_path, monkeypatch, tool_concurrency, lease_seconds
):
    settings = _live_settings(
        tmp_path,
        f"live-graph-c{tool_concurrency}-l{lease_seconds}",
        tool_concurrency=tool_concurrency,
        worker_lease_seconds=lease_seconds,
        worker_task_timeout_seconds=120,
    )
    app = create_app(settings)
    active = 0
    peak_active = 0
    active_lock = threading.Lock()
    arrival_barrier = threading.Barrier(2) if tool_concurrency >= 2 else None

    def delayed_call(*, join_arrival_barrier: bool = False) -> None:
        nonlocal active, peak_active
        with active_lock:
            active += 1
            peak_active = max(peak_active, active)
        try:
            if join_arrival_barrier and arrival_barrier is not None:
                arrival_barrier.wait(timeout=5)
            time.sleep(0.04)
        finally:
            with active_lock:
                active -= 1

    def fake_get(url: str, **kwargs: Any):
        if "restapi.amap.com/v3/place/text" in url:
            delayed_call(join_arrival_barrier=True)
            return _Response(
                {
                    "status": "1",
                    "pois": [
                        {
                            "name": "西湖风景名胜区",
                            "location": "120.15,30.24",
                            "address": "杭州市西湖区",
                            "id": "poi-west-lake",
                            "type": "风景名胜",
                            "adname": "西湖区",
                            "cost": "",
                        },
                        {
                            "name": "中国丝绸博物馆",
                            "location": "120.13,30.22",
                            "address": "杭州市西湖区",
                            "id": "poi-silk",
                            "type": "博物馆",
                            "adname": "西湖区",
                            "cost": "",
                        },
                    ],
                }
            )
        if "geocoding-api.open-meteo.com" in url:
            delayed_call(join_arrival_barrier=True)
            return _Response(
                {"results": [{"latitude": 30.24, "longitude": 120.15, "name": "杭州"}]}
            )
        if url.endswith("/forecast"):
            delayed_call()
            return _Response(
                {
                    "daily": {
                        "time": ["2027-04-10", "2027-04-11"],
                        "weather_code": [1, 2],
                        "temperature_2m_max": [22, 23],
                        "temperature_2m_min": [12, 13],
                        "precipitation_probability_max": [10, 20],
                    }
                }
            )
        if "restapi.amap.com/v3/direction" in url:
            time.sleep(0.03)
            if "/transit/" in url:
                return _Response(
                    {
                        "status": "1",
                        "route": {"transits": [{"duration": "1200", "distance": "5000"}]},
                    }
                )
            return _Response(
                {"status": "1", "route": {"paths": [{"duration": "900", "distance": "3000"}]}}
            )
        raise AssertionError(f"unexpected GET {url}")

    def fake_post(url: str, **kwargs: Any):
        if url.endswith("/chat/completions"):
            time.sleep(0.08)
            return _Response(
                {
                    "usage": {"total_tokens": 20},
                    "choices": [{"message": {"content": json.dumps({"days": []})}}],
                }
            )
        raise AssertionError(f"unexpected POST {url}")

    import app.providers as providers

    monkeypatch.setattr(providers.httpx, "get", fake_get)
    monkeypatch.setattr(providers.httpx, "post", fake_post)
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            accepted = client.post(
                "/api/v1/trips/plan",
                headers=auth_headers(auth, **{"Idempotency-Key": f"live-{uuid.uuid4().hex}"}),
                json=full_brief(),
            )
            assert accepted.status_code == 202, accepted.text
            assert app.state.worker.run_once() is True
            task = client.get(
                f"/api/v1/tasks/{accepted.json()['task_id']}", headers=auth_headers(auth)
            ).json()
            trip = client.get(
                f"/api/v1/trips/{accepted.json()['trip_id']}", headers=auth_headers(auth)
            ).json()
            assert task["status"] == "succeeded", task
            assert task["error"] is None
            assert trip["current_plan_version"] == 1
            with app.state.database.session() as session:
                metrics = session.get(TaskRow, accepted.json()["task_id"]).metrics_json
            assert metrics["in_flight_model_calls"] == 0
            assert metrics["in_flight_tool_calls"] == 0
            assert metrics["model_tokens"] == 20
            if tool_concurrency >= 2:
                assert peak_active >= 2
    finally:
        app.state.worker.stop()
        app.state.database.dispose()


def test_live_sqlite_parallel_research_provider_failure_has_clean_terminal(tmp_path, monkeypatch):
    settings = _live_settings(tmp_path, "live-graph-failure", tool_concurrency=3)
    app = create_app(settings)

    def failing_get(url: str, **kwargs: Any):
        time.sleep(0.12)
        raise httpx.ConnectTimeout("delayed provider failure")

    def fake_post(url: str, **kwargs: Any):
        if url.endswith("/chat/completions"):
            return _Response(
                {
                    "usage": {"total_tokens": 15},
                    "choices": [{"message": {"content": json.dumps({"days": []})}}],
                }
            )
        raise AssertionError(f"unexpected POST {url}")

    import app.providers as providers

    monkeypatch.setattr(providers.httpx, "get", failing_get)
    monkeypatch.setattr(providers.httpx, "post", fake_post)
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            accepted = client.post(
                "/api/v1/trips/plan",
                headers=auth_headers(auth, **{"Idempotency-Key": f"live-fail-{uuid.uuid4().hex}"}),
                json=full_brief(),
            ).json()
            assert app.state.worker.run_once() is True
            task = client.get(
                f"/api/v1/tasks/{accepted['task_id']}", headers=auth_headers(auth)
            ).json()
            assert task["status"] in {"succeeded", "failed"}
            assert task["error"] is None or task["error"]["code"] != "WORKER_INTERNAL_ERROR"
            if task["status"] == "succeeded":
                trip = client.get(
                    f"/api/v1/trips/{accepted['trip_id']}", headers=auth_headers(auth)
                ).json()
                assert trip["current_plan_version"] == 1
    finally:
        app.state.worker.stop()
        app.state.database.dispose()


def _doc_payload(
    document_id: str,
    token: str,
    *,
    source_class: str = "official",
    valid_from: str = "2026-01-01T00:00:00Z",
    valid_until: str = "2030-12-31T00:00:00Z",
) -> dict[str, Any]:
    content = f"{token} 杭州官方受控资料"
    return {
        "document_id": document_id,
        "title": f"Reviewed {document_id}",
        "language": "zh-CN",
        "source_class": source_class,
        "source_uri": f"https://official.example/{document_id}",
        "license": "CC-BY-4.0",
        "publisher": "Round3 QA",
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


def _ingest_doc(client: TestClient, document: dict[str, Any]):
    return client.post(
        "/api/v1/rag/ingest",
        headers=admin_headers(**{"Idempotency-Key": f"r3-ingest-{uuid.uuid4().hex}"}),
        json={"manifest_version": "round3-manifest-v1", "documents": [document]},
    )


def test_rag_plan_cache_is_bounded_by_document_valid_until_and_rechecked(tmp_path, monkeypatch):
    settings = _live_settings(tmp_path, "rag-cache-expiry")
    app = create_app(settings)
    _install_live_provider_mocks(monkeypatch)
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            token = f"expirytoken{uuid.uuid4().hex[:8]}"
            expires_at = utcnow() + timedelta(seconds=2)
            ingested = _ingest_doc(
                client,
                _doc_payload(
                    "doc_round3_expiry",
                    token,
                    valid_until=expires_at.isoformat() + "Z",
                ),
            )
            assert ingested.status_code == 202, ingested.text
            brief = full_brief()
            brief["brief"]["preferences"] = [token]
            first = client.post(
                "/api/v1/trips/plan",
                headers=auth_headers(
                    auth, **{"Idempotency-Key": f"expiry-before-{uuid.uuid4().hex}"}
                ),
                json=brief,
            )
            assert first.status_code == 202, first.text
            drain_worker(app, first.json()["task_id"])
            trip_before = client.get(
                f"/api/v1/trips/{first.json()['trip_id']}", headers=auth_headers(auth)
            ).json()
            assert "doc_round3_expiry" in {
                item["document_id"] for item in trip_before["evidence"] if item["document_id"]
            }
            with app.state.database.session() as session:
                cached = list(
                    session.scalars(
                        select(ToolCache).where(ToolCache.provider == "rag:contract_search")
                    ).all()
                )
            assert cached
            assert all(row.expires_at <= expires_at for row in cached)

            time.sleep(2.3)
            direct = client.post(
                "/api/v1/rag/search",
                headers=auth_headers(auth),
                json={"query": token, "top_k": 5},
            ).json()
            assert direct["results"] == []

            second = client.post(
                "/api/v1/trips/plan",
                headers=auth_headers(
                    auth, **{"Idempotency-Key": f"expiry-after-{uuid.uuid4().hex}"}
                ),
                json=brief,
            )
            assert second.status_code == 202, second.text
            drain_worker(app, second.json()["task_id"])
            trip_after = client.get(
                f"/api/v1/trips/{second.json()['trip_id']}", headers=auth_headers(auth)
            ).json()
            assert "doc_round3_expiry" not in {
                item["document_id"] for item in trip_after["evidence"] if item["document_id"]
            }
    finally:
        app.state.worker.stop()
        app.state.database.dispose()


def test_ragflow_ingest_retire_blocks_stale_remote_results_in_search_and_graph(
    tmp_path, monkeypatch
):
    settings = _live_settings(
        tmp_path,
        "ragflow-retire-chain",
        rag_provider="ragflow",
        ragflow_base_url="https://ragflow.invalid",
        ragflow_api_key="round3-ragflow-key",
        ragflow_dataset_id="dataset-1",
    )
    app = create_app(settings)
    remote_metadata: dict[str, Any] = {}
    stale_override: dict[str, Any] | None = None
    calls: list[str] = []

    def fake_post(url: str, **kwargs: Any):
        calls.append(url)
        if url.endswith("/documents"):
            return _Response({"code": 0, "data": [{"id": "rag-doc-retire-1"}]})
        if url.endswith("/chunks"):
            return _Response({"code": 0, "data": {"parsed": True}})
        if url.endswith("/metadata/update"):
            updates = kwargs["json"]["updates"]
            if any(
                update["key"] == "review_status" and update["value"] == "retired"
                for update in updates
            ):
                # Keep the original approved snapshot separately so we can
                # simulate a stale external index after local retire.
                pass
            for update in updates:
                remote_metadata[update["key"]] = update["value"]
            return _Response({"code": 0, "data": {"updated": 1, "matched_docs": 1}})
        if url.endswith("/retrieval"):
            metadata = stale_override if stale_override is not None else remote_metadata
            return _Response(
                {
                    "code": 0,
                    "data": {
                        "index_version": "ragflow-round3-index",
                        "chunks": [
                            {
                                "id": "chunk-retire-1",
                                "document_id": "rag-doc-retire-1",
                                "document_name": "Round3 RAGFlow Doc",
                                "content": "round3retiretoken 杭州官方资料",
                                "similarity": 0.95,
                                "document_metadata": dict(metadata),
                            }
                        ],
                    },
                }
            )
        raise AssertionError(f"unexpected POST {url}")

    def fake_get(url: str, **kwargs: Any):
        calls.append(url)
        assert url.endswith("/documents")
        return _Response(
            {
                "code": 0,
                "data": {
                    "docs": [
                        {
                            "id": "rag-doc-retire-1",
                            "document_metadata": dict(remote_metadata),
                        }
                    ]
                },
            }
        )

    def unexpected_delete(*args: Any, **kwargs: Any):
        raise AssertionError("delete fallback should not be needed for successful readback")

    import app.providers as providers

    monkeypatch.setattr(providers.httpx, "post", fake_post)
    monkeypatch.setattr(providers.httpx, "get", fake_get)
    monkeypatch.setattr(providers.httpx, "delete", unexpected_delete)
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            token = "round3retiretoken"
            ingested = _ingest_doc(client, _doc_payload("d1", token))
            assert ingested.status_code == 202, ingested.text
            before = client.post(
                "/api/v1/rag/search",
                headers=auth_headers(auth),
                json={"query": token, "top_k": 5},
            ).json()
            assert any(item["document_id"] == "d1" for item in before["results"])
            approved_snapshot = dict(remote_metadata)
            assert approved_snapshot["review_status"] == "approved"

            retired = client.post(
                "/api/v1/rag/documents/d1/versions/1/retire",
                headers=admin_headers(**{"Idempotency-Key": f"retire-{uuid.uuid4().hex}"}),
                json={
                    "reason": "round3 retire",
                    "effective_at": (utcnow() - timedelta(minutes=1)).isoformat() + "Z",
                },
            )
            assert retired.status_code == 200, retired.text
            assert retired.json()["status"] == "retired"
            assert remote_metadata["review_status"] == "retired"
            assert remote_metadata["status"] == "retired"
            assert remote_metadata["retired_at"]
            assert remote_metadata["valid_until"]

            stale_override = approved_snapshot
            after = client.post(
                "/api/v1/rag/search",
                headers=auth_headers(auth),
                json={"query": token, "top_k": 5},
            ).json()
            assert after["results"] == []
            assert after["degraded"] is True
            with app.state.database.session() as session:
                graph_evidence = ProviderHub(
                    settings,
                    session,
                    device_id=auth["session"]["device_scope_id"],
                    session_id=auth["session"]["session_id"],
                    trip_id="trip-retire",
                    task_id="task-retire",
                ).research_rag(
                    {
                        "destination": "杭州",
                        "preferences": [token],
                        "dates": ["2027-04-10"],
                        "_contract_context": {"timezone": "Asia/Shanghai"},
                    }
                )
            assert graph_evidence == []
    finally:
        app.state.worker.stop()
        app.state.database.dispose()


def test_natural_language_time_sensitive_queries_and_hybrid_raw_text_are_unavailable(
    tmp_path, monkeypatch
):
    settings = _live_settings(tmp_path, "rag-natural-language")
    app = create_app(settings)
    _install_live_provider_mocks(monkeypatch)
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            token = f"raintoken{uuid.uuid4().hex[:8]}"
            ingested = _ingest_doc(client, _doc_payload("doc_rain_rule", token))
            assert ingested.status_code == 202, ingested.text
            queries = [
                f"杭州 {token} 明天会下雨吗",
                f"杭州 {token} 降雨",
                f"明天下雨 {token} 杭州",
                f"Hangzhou {token} Will it rain tomorrow",
                f"杭州 {token} 明天适合逛博物馆吗",
                f"杭州 {token} 现在开放吗",
            ]
            for query in queries:
                body = client.post(
                    "/api/v1/rag/search",
                    headers=auth_headers(auth),
                    json={"query": query, "top_k": 5},
                ).json()
                assert body["results"], query
                assert body["time_sensitive_fact_status"] == "unavailable", query
                assert body["degraded"] is True, query
                assert all(item["freshness"] == "static_reference" for item in body["results"])

            hybrid = full_brief()
            hybrid["input_mode"] = "hybrid"
            hybrid["raw_text"] = f"杭州 {token} 明天会下雨吗"
            accepted = client.post(
                "/api/v1/trips/plan",
                headers=auth_headers(auth, **{"Idempotency-Key": f"hybrid-{uuid.uuid4().hex}"}),
                json=hybrid,
            )
            assert accepted.status_code == 202, accepted.text
            drain_worker(app, accepted.json()["task_id"])
            trip = client.get(
                f"/api/v1/trips/{accepted.json()['trip_id']}", headers=auth_headers(auth)
            ).json()
            rag_evidence = [item for item in trip["evidence"] if item.get("document_id")]
            assert any(item["document_id"] == "doc_rain_rule" for item in rag_evidence)
            with app.state.database.session() as session:
                stored_evidence = list(
                    session.scalars(
                        select(EvidenceItem).where(
                            EvidenceItem.trip_id == accepted.json()["trip_id"]
                        )
                    ).all()
                )
                rag_rows = [
                    row
                    for row in stored_evidence
                    if (row.normalized_json or {}).get("document_id") == "doc_rain_rule"
                ]
                assert rag_rows
                assert all(
                    row.normalized_json.get("freshness") == "static_reference"
                    and row.normalized_json.get("time_sensitive_fact_status") == "unavailable"
                    for row in rag_rows
                )
                evidence = ProviderHub(
                    settings,
                    session,
                    device_id=auth["session"]["device_scope_id"],
                    session_id=auth["session"]["session_id"],
                    trip_id="trip-raw-text",
                    task_id="task-raw-text",
                ).research_rag(
                    {
                        "destination": "杭州",
                        "preferences": [token],
                        "natural_language": "明天会下雨吗",
                        "dates": ["2027-04-10"],
                    }
                )
            assert evidence
            assert evidence[0]["normalized"]["time_sensitive_fact_status"] == "unavailable"
            assert evidence[0]["normalized"]["freshness"] == "static_reference"
    finally:
        app.state.worker.stop()
        app.state.database.dispose()


@pytest.mark.parametrize(
    "failure_kind",
    ["timeout", "status_500", "bad_json", "bad_content", "empty_usage", "over_reservation"],
)
def test_model_failures_conservatively_consume_reservation_and_block_second_call(
    tmp_path, monkeypatch, failure_kind
):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / (failure_kind + '.db')}",
        app_mode="live",
        inline_worker=False,
        llm_provider="openai_compatible",
        llm_base_url="https://llm.invalid/v1",
        llm_api_key="fault-test-key",
        llm_model="fault-model",
        llm_max_calls_per_task=3,
        llm_max_output_tokens=2000,
        llm_max_total_tokens_per_task=100,
    )
    database = Database(settings)
    database.init()
    requests: list[dict[str, Any]] = []

    class FaultResponse(_Response):
        def json(self):
            if failure_kind == "bad_json":
                raise ValueError("broken provider json")
            if failure_kind == "empty_usage":
                return {
                    "choices": [{"message": {"content": json.dumps({"days": []})}}],
                    "usage": {},
                }
            if failure_kind == "bad_content":
                return {
                    "choices": [{"message": {"content": "not-json"}}],
                    "usage": {"total_tokens": 90},
                }
            if failure_kind == "over_reservation":
                return {
                    "choices": [{"message": {"content": json.dumps({"days": []})}}],
                    "usage": {"total_tokens": 150},
                }
            return {
                "choices": [{"message": {"content": json.dumps({"days": []})}}],
                "usage": {"total_tokens": 90},
            }

    def fake_post(url: str, **kwargs: Any):
        requests.append(kwargs["json"])
        if failure_kind == "timeout":
            request = httpx.Request("POST", url)
            raise httpx.ReadTimeout("provider timeout", request=request)
        if failure_kind == "status_500":
            return FaultResponse({}, status_code=500)
        return FaultResponse({})

    import app.providers as providers

    monkeypatch.setattr(providers.httpx, "post", fake_post)
    try:
        with database.session() as session:
            hub = ProviderHub(
                settings,
                session,
                device_id=f"scope-{failure_kind}",
                session_id="sess-fault",
                trip_id="trip-fault",
                task_id="task-fault",
            )
            brief = {"destination": "杭州"}
            first = hub.maybe_plan_with_llm(brief=brief, candidates=[], dates=["2027-04-10"])
            second = hub.maybe_plan_with_llm(brief=brief, candidates=[], dates=["2027-04-10"])
            metrics = hub.budget.snapshot()
            assert len(requests) == 1
            assert requests[0]["max_tokens"] == 100
            assert second.provider == "deterministic_local"
            assert metrics["in_flight_model_tokens"] == 0
            assert metrics["in_flight_model_calls"] == 0
            if failure_kind == "empty_usage":
                assert first.provider == "openai_compatible"
                assert metrics["model_tokens"] == 100
                assert metrics["model_failures"] == 0
            elif failure_kind == "bad_content":
                assert first.provider == "deterministic_local"
                assert metrics["model_tokens"] == 90
                assert metrics["model_failures"] == 1
            elif failure_kind == "over_reservation":
                assert first.provider == "deterministic_local"
                assert metrics["model_tokens"] == 150
                assert metrics["model_tokens_over_reservation"] == 50
                assert metrics["model_failures"] == 1
            else:
                assert first.provider == "deterministic_local"
                assert metrics["model_tokens"] == 100
                assert metrics["model_failures"] == 1
            assert metrics["budget_rejections"] >= 1
    finally:
        database.dispose()


def test_ragflow_ready_probe_distinguishes_healthy_and_degraded_fallback(tmp_path, monkeypatch):
    settings = _live_settings(
        tmp_path,
        "ragflow-ready-probe",
        rag_provider="ragflow",
        ragflow_base_url="https://ragflow.invalid",
        ragflow_api_key="probe-ragflow-key",
        ragflow_dataset_id="dataset-1",
        ragflow_timeout_seconds=12,
    )
    app = create_app(settings)
    probe_timeouts: list[float] = []

    def healthy_post(url: str, **kwargs: Any):
        if url.endswith("/retrieval"):
            probe_timeouts.append(float(kwargs["timeout"]))
            return _Response({"code": 0, "data": {"chunks": []}})
        raise AssertionError(f"unexpected POST {url}")

    import app.providers as providers

    monkeypatch.setattr(providers.httpx, "post", healthy_post)
    try:
        with TestClient(app) as client:
            ready = client.get("/api/v1/ready")
            assert ready.status_code == 200, ready.text
            healthy = ready.json()
            assert healthy["capabilities"]["rag_ready"] is True
            assert healthy["capabilities"]["rag_healthy"] is True
            assert healthy["capabilities"]["rag_fallback_active"] is False
            assert healthy["checks"]["rag"]["status"] == "ok"
            assert healthy["degraded"] is False
            assert probe_timeouts and max(probe_timeouts) <= 2.0

            auth = authenticate(client)
            status = client.get("/api/v1/rag/status", headers=auth_headers(auth)).json()
            assert status["ready"] is True
            assert status["health"] == "healthy"

            def failing_post(url: str, **kwargs: Any):
                request = httpx.Request("POST", url)
                raise httpx.ConnectError("ragflow unreachable", request=request)

            monkeypatch.setattr(providers.httpx, "post", failing_post)
            degraded = client.get("/api/v1/ready").json()
            assert degraded["capabilities"]["rag_ready"] is False
            assert degraded["capabilities"]["rag_healthy"] is False
            assert degraded["capabilities"]["rag_fallback_active"] is True
            assert degraded["checks"]["rag"]["status"] == "degraded"
            assert degraded["degraded"] is True

            searched = client.post(
                "/api/v1/rag/search",
                headers=auth_headers(auth),
                json={"query": "杭州 博物馆", "top_k": 5},
            ).json()
            assert searched["retrieval_mode"] == "local"
            assert searched["provider"] == "local_bm25"
            assert searched["degraded"] is True
            assert searched["fallback_from"] == "ragflow"

            status = client.get("/api/v1/rag/status", headers=auth_headers(auth)).json()
            assert status["ready"] is False
            assert status["degraded"] is True
            assert status["health"] == "degraded_fallback"
            assert status["fallback_active"] is True
    finally:
        app.state.worker.stop()
        app.state.database.dispose()


def test_incomplete_ragflow_config_marks_search_as_explicit_fallback(tmp_path):
    settings = _live_settings(
        tmp_path,
        "ragflow-incomplete",
        rag_provider="ragflow",
        ragflow_base_url=None,
        ragflow_api_key=None,
        ragflow_dataset_id=None,
        ragflow_assistant_id=None,
    )
    app = create_app(settings)
    try:
        with TestClient(app) as client:
            ready = client.get("/api/v1/ready")
            assert ready.status_code == 503
            error = ready.json()["error"]
            assert error["code"] == "PROVIDER_UNAVAILABLE"
            details = error["details"]
            assert "rag" in details["capabilities"]["missing_providers"]
            assert details["checks"]["rag_local"]["status"] == "error"
            assert details["checks"]["rag"]["status"] == "error"
            auth = authenticate(client)
            searched = client.post(
                "/api/v1/rag/search",
                headers=auth_headers(auth),
                json={"query": "杭州 博物馆", "top_k": 5},
            )
            assert searched.status_code == 200
            body = searched.json()
            assert body["retrieval_mode"] == "local"
            assert body["provider"] == "local_bm25"
            assert body["degraded"] is True
            assert body["fallback_from"] == "ragflow"
    finally:
        app.state.worker.stop()
        app.state.database.dispose()


@pytest.mark.parametrize("compensation_succeeds", [True, False])
def test_ragflow_ingest_staging_failure_rolls_back_and_compensates(
    tmp_path, monkeypatch, compensation_succeeds
):
    settings = _live_settings(
        tmp_path,
        f"ragflow-stage-{'clean' if compensation_succeeds else 'pending'}",
        rag_provider="ragflow",
        ragflow_base_url="https://ragflow.invalid",
        ragflow_api_key="stage-secret-key",
        ragflow_dataset_id="dataset-1",
    )
    app = create_app(settings)
    remote_metadata: dict[str, Any] = {}
    update_modes: list[str] = []
    delete_called = 0

    def fake_post(url: str, **kwargs: Any):
        if url.endswith("/documents"):
            return _Response({"code": 0, "data": [{"id": "rag-doc-stage-1"}]})
        if url.endswith("/chunks"):
            return _Response({"code": 0, "data": {"parsed": True}})
        if url.endswith("/metadata/update"):
            updates = kwargs["json"]["updates"]
            meta = {item["key"]: item["value"] for item in updates}
            mode = str(meta.get("review_status"))
            update_modes.append(mode)
            if mode == "approved":
                return _Response({"code": 1, "data": {"updated": 0}})
            if mode == "retired" and not compensation_succeeds:
                return _Response({"code": 1, "data": {"updated": 0}})
            remote_metadata.update(meta)
            return _Response({"code": 0, "data": {"updated": 1, "matched_docs": 1}})
        raise AssertionError(f"unexpected POST {url}")

    def fake_get(url: str, **kwargs: Any):
        assert url.endswith("/documents")
        return _Response(
            {
                "code": 0,
                "data": {
                    "docs": [
                        {
                            "id": "rag-doc-stage-1",
                            "document_metadata": dict(remote_metadata),
                        }
                    ]
                },
            }
        )

    def fake_delete(url: str, **kwargs: Any):
        nonlocal delete_called
        delete_called += 1
        if not compensation_succeeds:
            raise httpx.ConnectError(
                "cleanup unavailable",
                request=httpx.Request("DELETE", url),
            )
        return _Response({"code": 0, "data": {"deleted": 1}})

    import app.providers as providers

    monkeypatch.setattr(providers.httpx, "post", fake_post)
    monkeypatch.setattr(providers.httpx, "get", fake_get)
    monkeypatch.setattr(providers.httpx, "delete", fake_delete)
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/rag/ingest",
                headers=admin_headers(**{"Idempotency-Key": f"stage-{uuid.uuid4().hex}"}),
                json={
                    "manifest_version": "stage-manifest-v1",
                    "documents": [_doc_payload("doc_stage_fail", "stagefailuretoken")],
                },
            )
            assert response.status_code == 503, response.text
            error = response.json()["error"]
            assert "stage-secret-key" not in response.text
            assert update_modes[:2] == ["staging", "approved"]
            if compensation_succeeds:
                assert error["code"] == "RAGFLOW_INGEST_FAILED"
                assert error["details"]["cleanup_pending"] is False
                assert remote_metadata["review_status"] == "retired"
                assert delete_called == 0
            else:
                assert error["code"] == "RAGFLOW_CLEANUP_PENDING"
                assert error["details"]["cleanup_pending"] is True
                assert delete_called == 1
            with app.state.database.session() as session:
                assert (
                    session.scalar(
                        select(func.count())
                        .select_from(RagDocument)
                        .where(RagDocument.logical_id == "doc_stage_fail")
                    )
                    == 0
                )
            with app.state.database.session() as session:
                assert session.scalar(select(func.count()).select_from(RagIngestion)) == 0
    finally:
        app.state.worker.stop()
        app.state.database.dispose()
