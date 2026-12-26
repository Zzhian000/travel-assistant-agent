from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import auth_headers, authenticate, full_brief
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import Database
from app.main import create_app
from app.orm import TaskRow
from app.providers import ProviderHub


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
