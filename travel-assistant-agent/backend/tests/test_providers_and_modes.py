from __future__ import annotations

import json
import logging
from pathlib import Path

from conftest import auth_headers, authenticate, drain_worker, full_brief
from fastapi.testclient import TestClient

from app.config import Settings
from app.contract_memory import _ttl_days
from app.database import Database
from app.graph import _schedule_day
from app.main import create_app
from app.providers import ProviderHub


def test_environment_overrides_canonical_names_aliases_and_secret_redaction(monkeypatch):
    managed_keys = {
        "MAP_PROVIDER",
        "MAPS_PROVIDER",
        "ANONYMOUS_TOKEN_TTL_DAYS",
        "ANON_TOKEN_TTL_DAYS",
        "ANON_TOKEN_TTL",
        "MEMORY_RETENTION_DAYS",
        "TASK_EVENT_RETENTION_DAYS",
        "APP_MODE",
        "LLM_PROVIDER",
        "LLM_BASE_URL",
        "LLM_API_KEY",
        "LLM_MODEL",
        "AMAP_API_KEY",
        "WEATHER_PROVIDER",
        "OPEN_METEO_BASE_URL",
    }
    for key in managed_keys:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("APP_MODE", "live")
    monkeypatch.setenv("MAP_PROVIDER", "amap")
    monkeypatch.setenv("ANONYMOUS_TOKEN_TTL_DAYS", "42")
    monkeypatch.setenv("MEMORY_RETENTION_DAYS", "120")
    monkeypatch.setenv("TASK_EVENT_RETENTION_DAYS", "9")
    monkeypatch.setenv("LLM_PROVIDER", "openai_compatible")
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example.invalid/v1")
    monkeypatch.setenv("LLM_API_KEY", "env-llm-secret-001")
    monkeypatch.setenv("LLM_MODEL", "env-model")
    monkeypatch.setenv("AMAP_API_KEY", "env-amap-secret-001")
    monkeypatch.setenv("WEATHER_PROVIDER", "open_meteo")
    monkeypatch.setenv("OPEN_METEO_BASE_URL", "https://weather.example.invalid/v1")

    settings = Settings(_env_file=None)
    assert settings.map_provider == "amap"
    assert settings.maps_provider == "amap"
    assert settings.anonymous_token_ttl_days == 42
    assert settings.memory_retention_days == 120
    assert settings.task_event_retention_days == 9
    assert settings.llm_base_url == "https://llm.example.invalid/v1"
    assert settings.llm_model == "env-model"
    assert settings.amap_api_key.get_secret_value() == "env-amap-secret-001"
    assert settings.weather_provider == "open_meteo"
    assert settings.provider_summary()["llm"]["active_provider"] == "openai_compatible"
    assert settings.provider_summary()["maps"]["active_provider"] == "amap"
    assert settings.provider_summary()["weather"]["active_provider"] == "open_meteo"
    assert _ttl_days(settings, "preference") == 90
    assert _ttl_days(settings, "semantic") == 120
    assert _ttl_days(settings, "episodic") == 120
    safe_text = json.dumps(settings.provider_summary(), ensure_ascii=False) + repr(settings)
    for secret in [
        "env-llm-secret-001",
        "env-amap-secret-001",
    ]:
        assert secret not in safe_text

    monkeypatch.delenv("MAP_PROVIDER")
    monkeypatch.setenv("MAPS_PROVIDER", "amap")
    monkeypatch.delenv("ANONYMOUS_TOKEN_TTL_DAYS")
    monkeypatch.setenv("ANON_TOKEN_TTL_DAYS", "17")
    alias_one = Settings(_env_file=None)
    assert alias_one.map_provider == "amap"
    assert alias_one.maps_provider == "amap"
    assert alias_one.anonymous_token_ttl_days == 17

    monkeypatch.delenv("ANON_TOKEN_TTL_DAYS")
    monkeypatch.setenv("ANON_TOKEN_TTL", "23")
    alias_two = Settings(_env_file=None)
    assert alias_two.anonymous_token_ttl_days == 23
    assert alias_two.map_provider == "amap"

    for key in managed_keys:
        monkeypatch.delenv(key, raising=False)
    blank_template = Settings(_env_file=Path(__file__).resolve().parents[2] / ".env.example")
    assert blank_template.app_mode == "demo"
    assert blank_template.map_provider == "local_demo"
    assert blank_template.anonymous_token_ttl_days == 90
    assert blank_template.memory_default_enabled is False
    assert blank_template.memory_retention_days == 365


def test_schedule_day_preserves_candidate_coordinates_for_live_route_lookup():
    calls: list[dict[str, object]] = []

    class FakeHub:
        def estimate_route(self, origin, destination, date_value, *, mode, city):
            calls.append(
                {
                    "origin": origin,
                    "destination": destination,
                    "date": date_value,
                    "mode": mode,
                    "city": city,
                }
            )
            return {
                "provider": "amap",
                "status": "sourced",
                "duration_minutes": 20,
                "distance_meters": 1500,
                "mode": mode,
            }

    scheduled, legs = _schedule_day(
        [
            {
                "evidence_id": "ev_1",
                "name": "西湖",
                "coordinates": [120.15, 30.25],
                "duration_minutes": 60,
            },
            {
                "evidence_id": "ev_2",
                "name": "浙江省博物馆",
                "coordinates": [120.16, 30.26],
                "duration_minutes": 90,
            },
        ],
        day_index=1,
        date_value="2027-04-10",
        brief={
            "destination": "杭州",
            "start_date": "2027-04-10",
            "end_date": "2027-04-10",
            "transport_modes": ["public_transit"],
        },
        hub=FakeHub(),
    )

    assert scheduled["items"][0]["coordinates"] == [120.15, 30.25]
    assert calls[0]["origin"]["coordinates"] == [120.15, 30.25]
    assert calls[0]["destination"]["coordinates"] == [120.16, 30.26]
    assert legs[0]["provider"] == "amap"


def test_openai_planner_accepts_fenced_json_from_compatible_model(tmp_path, monkeypatch):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'fenced-llm.db'}",
        app_mode="live",
        inline_worker=False,
        llm_provider="openai_compatible",
        llm_base_url="https://llm.example.invalid/v1",
        llm_api_key="test-model-key",
        llm_model="test-model",
        map_provider="amap",
        amap_api_key="test-map-key",
        weather_provider="open_meteo",
    )
    database = Database(settings)
    database.init()

    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "usage": {"total_tokens": 80},
                "choices": [
                    {
                        "message": {
                            "content": (
                                "```json\n"
                                '{"days":[{"date":"2027-04-10","evidence_ids":["ev_1"]}]}'
                                "\n```"
                            )
                        }
                    }
                ],
            }

    import app.providers as providers

    monkeypatch.setattr(providers.httpx, "post", lambda *args, **kwargs: FakeResponse())
    try:
        with database.session() as session:
            hub = ProviderHub(
                settings,
                session,
                device_id="dsc_fenced",
                session_id="sess_fenced",
                trip_id="trip_fenced",
                task_id="task_fenced",
            )
            result = hub.maybe_plan_with_llm(
                brief={"destination": "杭州"},
                candidates=[{"evidence_id": "ev_1", "name": "西湖"}],
                dates=["2027-04-10"],
            )
    finally:
        database.dispose()

    assert result.provider == "openai_compatible"
    assert result.status == "sourced"
    assert result.choices == [{"date": "2027-04-10", "evidence_ids": ["ev_1"]}]


def test_app_suppresses_http_client_urls_that_can_contain_api_keys(tmp_path):
    logger_names = ("httpx", "httpcore", "httpx2", "httpcore2")
    for logger_name in logger_names:
        logging.getLogger(logger_name).setLevel(logging.INFO)
    create_app(
        Settings(
            database_url=f"sqlite:///{tmp_path / 'http-logging.db'}",
            app_mode="demo",
        )
    )

    assert all(logging.getLogger(name).level == logging.WARNING for name in logger_names)


def test_demo_ignores_keys_and_live_readiness_fails_closed(tmp_path):
    demo = Settings(
        database_url=f"sqlite:///{tmp_path / 'demo.db'}",
        app_mode="demo",
        llm_provider="openai_compatible",
        llm_base_url="https://llm.invalid/v1",
        llm_api_key="super-secret-demo-key",
        llm_model="demo-model",
        map_provider="amap",
        amap_api_key="secret-amap-key",
        weather_provider="open_meteo",
    )
    summary = demo.provider_summary()
    assert summary["llm"]["active_provider"] == "deterministic_local"
    assert summary["maps"]["active_provider"] == "local_demo"
    assert summary["weather"]["active_provider"] == "local_demo"
    serialized = json.dumps(summary, ensure_ascii=False)
    assert "super-secret-demo-key" not in serialized
    assert "secret-amap-key" not in serialized

    live_missing = Settings(
        database_url=f"sqlite:///{tmp_path / 'live-missing.db'}",
        app_mode="live",
        llm_provider="deterministic_local",
        map_provider="local_demo",
        weather_provider="local_demo",
    )
    missing_app = create_app(live_missing)
    try:
        with TestClient(missing_app) as client:
            response = client.get("/api/v1/ready")
            assert response.status_code == 503
            error = response.json()["error"]
            assert error["code"] == "PROVIDER_UNAVAILABLE"
            details = error["details"]
            assert details["capabilities"]["missing_providers"] == ["llm", "maps", "weather"]
            for capability in ("llm", "maps", "weather"):
                assert details["checks"][capability]["status"] == "error"
                assert details["checks"][capability]["code"] == "PROVIDER_UNAVAILABLE"
            assert "super-secret" not in response.text
            task = client.post(
                "/api/v1/trips/plan",
                headers={
                    "Authorization": "Bearer invalid",
                    "Idempotency-Key": "live-blocked-plan-0001",
                },
                json=full_brief(),
            )
            assert task.status_code == 401
    finally:
        missing_app.state.worker.stop()
        missing_app.state.database.dispose()

    live_ready = Settings(
        database_url=f"sqlite:///{tmp_path / 'live-ready.db'}",
        app_mode="live",
        llm_provider="openai_compatible",
        llm_base_url="https://llm.invalid/v1",
        llm_api_key="test-live-model-secret",
        llm_model="live-model",
        map_provider="amap",
        amap_api_key="test-amap-secret",
        weather_provider="open_meteo",
    )
    ready_app = create_app(live_ready)
    try:
        with TestClient(ready_app) as client:
            response = client.get("/api/v1/ready")
            assert response.status_code == 200
            body = response.json()
            assert body["mode"] == "live"
            assert body["degraded"] is False
            assert body["capabilities"]["planning"] is True
            assert body["capabilities"]["long_term_memory"] is True
            assert "test-live-model-secret" not in response.text
    finally:
        ready_app.state.worker.stop()
        ready_app.state.database.dispose()


def test_openai_and_amap_failures_degrade_without_leaking_secrets(tmp_path, monkeypatch):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'providers.db'}",
        app_mode="live",
        llm_provider="openai_compatible",
        llm_base_url="https://llm.invalid/v1",
        llm_api_key="never-log-this-llm-key",
        llm_model="model-x",
        map_provider="amap",
        amap_api_key="never-log-this-map-key",
        weather_provider="open_meteo",
        worker_max_attempts=1,
    )
    database = Database(settings)
    database.init()
    try:
        import app.providers as providers

        def fail_request(*args, **kwargs):
            raise RuntimeError("provider timeout key=secret-value")

        monkeypatch.setattr(providers.httpx, "get", fail_request)
        monkeypatch.setattr(providers.httpx, "post", fail_request)
        with database.session() as session:
            hub = ProviderHub(
                settings,
                session,
                device_id="dsc_provider_test",
                session_id="sess_provider_test",
                trip_id="trip_provider_test",
                task_id="task_provider_test",
            )
            brief = {
                "destination": "杭州",
                "preferences": ["博物馆"],
                "must_visit": ["西湖风景名胜区"],
                "avoid": [],
                "dates": ["2027-04-10"],
            }
            candidates = hub.discover_pois(brief)
            assert candidates
            assert all(item["provider"] in {"local_demo", "user_input"} for item in candidates)
            assert any(item["status"] == "demo" for item in candidates)
            assert hub.metrics["provider_errors"]
            llm = hub.maybe_plan_with_llm(brief=brief, candidates=candidates, dates=["2027-04-10"])
            assert llm.provider == "deterministic_local"
            assert llm.status == "unavailable"
            assert llm.calls == 1
            assert "密钥" in (llm.warning or "")
            blob = json.dumps(hub.metrics, ensure_ascii=False)
            assert "never-log-this" not in blob
            assert "secret-value" not in blob
            assert "never-log-this" not in str(llm)
    finally:
        database.dispose()


def test_open_meteo_real_shape(tmp_path, monkeypatch):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'weather.db'}",
        app_mode="live",
        llm_provider="openai_compatible",
        llm_base_url="https://llm.invalid/v1",
        llm_api_key="model-key",
        llm_model="model",
        map_provider="amap",
        amap_api_key="map-key",
        weather_provider="open_meteo",
    )
    database = Database(settings)
    database.init()
    try:
        import app.providers as providers

        calls = []

        class FakeResponse:
            def __init__(self, payload):
                self.payload = payload

            def raise_for_status(self):
                return None

            def json(self):
                return self.payload

        def fake_get(url, **kwargs):
            calls.append((url, kwargs))
            if "geocoding" in url:
                return FakeResponse(
                    {"results": [{"latitude": 30.27, "longitude": 120.15, "name": "杭州"}]}
                )
            return FakeResponse(
                {
                    "daily": {
                        "time": ["2027-04-10"],
                        "weather_code": [2],
                        "temperature_2m_max": [22.5],
                        "temperature_2m_min": [14.2],
                        "precipitation_probability_max": [20],
                    }
                }
            )

        monkeypatch.setattr(providers.httpx, "get", fake_get)
        with database.session() as session:
            hub = ProviderHub(
                settings,
                session,
                device_id="dsc_weather_test",
                session_id="sess_weather_test",
                trip_id="trip_weather_test",
                task_id="task_weather_test",
            )
            ev = hub.weather({"destination": "杭州", "dates": ["2027-04-10"]})[0]
            assert ev["provider"] == "open_meteo"
            assert ev["status"] == "sourced"
            assert ev["normalized"]["forecast"][0]["temperature_max_c"] == 22.5
            assert "api.open-meteo.com" in calls[0][0]
            assert any("forecast" in url for url, _ in calls)
    finally:
        database.dispose()


def test_same_scope_tool_cache_hits_on_second_plan(app, client):
    auth = authenticate(client)
    first = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "cache-first-plan-001"}),
        json=full_brief(),
    )
    assert first.status_code == 202
    drain_worker(app, first.json()["task_id"])
    second = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "cache-second-plan-01"}),
        json=full_brief(),
    )
    assert second.status_code == 202
    drain_worker(app, second.json()["task_id"])
    with app.state.database.session() as session:
        from app.orm import TaskRow

        first_task = session.get(TaskRow, first.json()["task_id"])
        second_task = session.get(TaskRow, second.json()["task_id"])
        assert first_task.metrics_json["tool_cache_hits"] == 0
        assert second_task.metrics_json["tool_cache_hits"] >= 1
        assert second_task.metrics_json["model_calls"] == 0
        assert second_task.metrics_json["cache_hit_rate"] > 0
