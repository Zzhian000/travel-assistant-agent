from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from app.config import Settings
from app.database import Database
from app.graph import _make_plan, _run_multi_agent_research, _select_candidates_for_day
from app.multi_agent import AgentRun, PlannerResult, ResearchContext
from app.providers import ProviderHub
from app.unsplash_service import UnsplashService


def _settings(tmp_path: Path, **overrides):
    values = {
        "database_url": f"sqlite:///{tmp_path / 'integration.db'}",
        "app_mode": "live",
        "inline_worker": False,
        "llm_provider": "openai_compatible",
        "llm_base_url": "https://llm.invalid/v1",
        "llm_api_key": "test-llm-secret",
        "llm_model": "test-model",
        "map_provider": "amap",
        "amap_api_key": "test-amap-secret",
        "weather_provider": "open_meteo",
        "multi_agent_enabled": True,
        "llm_max_calls_per_task": 8,
        "llm_max_total_tokens_per_task": 24000,
        "max_tool_calls": 24,
    }
    values.update(overrides)
    return Settings(**values)


def test_unsplash_service_returns_attributed_photo(monkeypatch) -> None:
    import app.unsplash_service as unsplash_module

    calls: list[dict] = []

    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {
                "results": [
                    {
                        "id": "photo-1",
                        "description": "西湖雷峰塔",
                        "urls": {
                            "regular": "https://images.unsplash.com/photo-1",
                            "small": "https://images.unsplash.com/photo-1-small",
                        },
                        "user": {
                            "name": "Photo Maker",
                            "username": "maker",
                            "links": {"html": "https://unsplash.com/@maker"},
                        },
                        "links": {"html": "https://unsplash.com/photos/photo-1"},
                    }
                ]
            }

    def fake_get(url: str, **kwargs):
        calls.append({"url": url, **kwargs})
        return FakeResponse()

    monkeypatch.setattr(unsplash_module.httpx, "get", fake_get)
    settings = Settings(
        app_mode="live",
        unsplash_access_key="unsplash-test-secret",
        _env_file=None,
    )
    photo = UnsplashService(settings).get_photo("西湖 杭州 China landmark")

    assert photo is not None
    assert photo["image_url"] == "https://images.unsplash.com/photo-1"
    assert photo["image_thumb_url"] == "https://images.unsplash.com/photo-1-small"
    assert photo["image_credit"] == "Photo Maker"
    assert "utm_source=travel_assistant_agent" in photo["image_source_url"]
    assert calls[0]["params"]["client_id"] == "unsplash-test-secret"


def test_provider_hub_caches_unsplash_photo(tmp_path, monkeypatch) -> None:
    settings = _settings(tmp_path, unsplash_access_key="unsplash-secret")
    database = Database(settings)
    database.init()
    calls = 0

    def fake_get_photo(_self, query: str):
        nonlocal calls
        calls += 1
        return {
            "image_url": f"https://images.unsplash.com/{query}",
            "image_thumb_url": f"https://images.unsplash.com/{query}-thumb",
            "image_credit": "Photo Maker",
            "image_source_url": "https://unsplash.com/@maker?utm_source=travel_assistant_agent",
        }

    monkeypatch.setattr(UnsplashService, "get_photo", fake_get_photo)
    try:
        with database.session() as session:
            first = ProviderHub(
                settings,
                session,
                device_id="dsc_photo",
                session_id="sess_photo",
                trip_id="trip_photo",
                task_id="task_photo_1",
            )
            days = [[{"evidence_id": "ev_1", "name": "西湖风景名胜区"}]]
            enriched = first.enrich_places_with_photos(days, "杭州")
            assert enriched[0][0]["image_credit"] == "Photo Maker"
            assert first.metrics["tool_cache_misses"] == 1
            second = ProviderHub(
                settings,
                session,
                device_id="dsc_photo",
                session_id="sess_photo",
                trip_id="trip_photo",
                task_id="task_photo_2",
            )
            cached = second.enrich_places_with_photos(
                [[{"evidence_id": "ev_1", "name": "西湖风景名胜区"}]], "杭州"
            )
            assert cached[0][0]["image_url"].startswith("https://images.unsplash.com/")
            assert second.metrics["tool_cache_hits"] == 1
    finally:
        database.dispose()
    assert calls == 1


def test_provider_hub_skips_generic_names_and_duplicate_photo(tmp_path, monkeypatch) -> None:
    settings = _settings(tmp_path, unsplash_access_key="unsplash-secret")
    database = Database(settings)
    database.init()
    calls: list[str] = []

    def fake_get_photo(_self, query: str):
        calls.append(query)
        return {
            "image_url": "https://images.unsplash.com/same-photo",
            "image_thumb_url": "https://images.unsplash.com/same-thumb",
            "image_credit": "Photo Maker",
            "image_source_url": "https://unsplash.com/@maker",
        }

    monkeypatch.setattr(UnsplashService, "get_photo", fake_get_photo)
    try:
        with database.session() as session:
            hub = ProviderHub(
                settings,
                session,
                device_id="dsc_photo_dedupe",
                session_id="sess_photo_dedupe",
                trip_id="trip_photo_dedupe",
                task_id="task_photo_dedupe",
            )
            days = [
                [
                    {"evidence_id": "ev_bad", "name": "复合节奏"},
                    {"evidence_id": "ev_one", "name": "西湖风景名胜区"},
                    {"evidence_id": "ev_two", "name": "灵隐寺"},
                ]
            ]
            enriched = hub.enrich_places_with_photos(days, "杭州")
            assert "image_url" not in enriched[0][0]
            assert enriched[0][1]["image_url"] == "https://images.unsplash.com/same-photo"
            assert "image_url" not in enriched[0][2]
            assert all("复合节奏" not in query for query in calls)
    finally:
        database.dispose()


def test_multi_agent_research_converts_four_agent_evidence(tmp_path) -> None:
    settings = _settings(tmp_path)
    database = Database(settings)
    database.init()

    class FakePlanner:
        def _ensure_agents(self) -> None:
            return None

        def run_research(self, _brief: dict) -> ResearchContext:
            attraction_run = AgentRun(
                role="attraction_search",
                agent_name="景点搜索专家",
                query="杭州历史文化",
                response="找到西湖和灵隐寺",
            )
            weather_run = AgentRun(
                role="weather_query",
                agent_name="天气查询专家",
                query="杭州天气",
                response="有 12 月 28 日预报",
            )
            hotel_run = AgentRun(
                role="hotel_recommendation",
                agent_name="酒店推荐专家",
                query="杭州经济型酒店",
                response="推荐西湖附近酒店",
            )
            return ResearchContext(
                request={"city": "杭州"},
                attraction_run=attraction_run,
                weather_run=weather_run,
                hotel_run=hotel_run,
                attractions=[
                    {
                        "name": "西湖风景名胜区",
                        "place_id": "poi_xihu",
                        "address": "西湖区",
                        "coordinates": [120.15, 30.25],
                        "category": "风景名胜",
                        "duration_minutes": 150,
                        "provider": "amap_mcp",
                        "status": "sourced",
                    },
                    {
                        "name": "灵隐寺",
                        "place_id": "poi_lingyin",
                        "address": "法云弄",
                        "coordinates": [120.10, 30.24],
                        "category": "寺庙",
                        "duration_minutes": 120,
                        "provider": "amap_mcp",
                        "status": "sourced",
                    },
                ],
                weather_forecasts=[
                    {
                        "date": "2026-12-28",
                        "day_weather": "晴",
                        "night_weather": "多云",
                        "day_temp": 12,
                        "night_temp": 4,
                        "wind_direction": "北风",
                        "wind_power": "1-3",
                    }
                ],
                hotels=[
                    {
                        "name": "西湖青年旅舍",
                        "place_id": "poi_hotel",
                        "address": "西湖区",
                        "price": 280,
                        "price_status": "known",
                        "provider": "amap_mcp",
                        "status": "sourced",
                    }
                ],
                elapsed_ms=1234.0,
            )

    brief = {
        "origin": "上海",
        "destination": "杭州",
        "start_date": "2026-12-28",
        "end_date": "2026-12-28",
        "dates": ["2026-12-28"],
        "preferences": ["历史文化"],
        "accommodation": "经济型酒店",
    }
    try:
        with database.session() as session:
            hub = ProviderHub(
                settings,
                session,
                device_id="dsc_agent",
                session_id="sess_agent",
                trip_id="trip_agent",
                task_id="task_agent",
            )
            runtime = SimpleNamespace(
                provider_hub=hub,
                budget=hub.budget,
                settings=settings,
                multi_agent=FakePlanner(),
            )
            result = _run_multi_agent_research(runtime, brief)
            assert result is not None
            candidates, evidence, context = result
            assert [item["name"] for item in candidates] == ["西湖风景名胜区", "灵隐寺"]
            assert {item["kind"] for item in evidence} == {"poi", "weather"}
            assert any((item["normalized"] or {}).get("role") == "hotel" for item in evidence)
            assert context["weather_forecasts"][0]["date"] == "2026-12-28"
            assert hub.metrics["model_calls"] == 6
            assert hub.metrics["tool_calls"] == 12
    finally:
        database.dispose()


def test_provider_summary_exposes_four_roles_without_secrets(tmp_path) -> None:
    settings = _settings(
        tmp_path,
        unsplash_access_key="unsplash-hidden-secret",
    )
    summary = settings.provider_summary()
    assert summary["multi_agent"]["active"] is True
    assert summary["multi_agent"]["roles"] == [
        "AttractionSearchAgent",
        "WeatherQueryAgent",
        "HotelAgent",
        "PlannerAgent",
    ]
    assert summary["photos"]["active_provider"] == "unsplash"
    assert "test-llm-secret" not in str(summary)
    assert "test-amap-secret" not in str(summary)
    assert "unsplash-hidden-secret" not in str(summary)


def test_planner_agent_selection_feeds_existing_graph(tmp_path) -> None:
    settings = _settings(tmp_path, unsplash_access_key=None)
    database = Database(settings)
    database.init()

    class FakePlanner:
        def run_planner(self, _brief: dict, _context: dict) -> PlannerResult:
            plan = {
                "city": "杭州",
                "start_date": "2026-12-28",
                "end_date": "2026-12-28",
                "days": [
                    {
                        "date": "2026-12-28",
                        "day_index": 0,
                        "attractions": [{"name": "西湖风景名胜区"}],
                        "meals": [{"type": "lunch", "name": "杭帮菜"}],
                        "hotel": {"name": "西湖青年旅舍"},
                    }
                ],
                "overall_suggestions": "提前预约并穿舒适的鞋。",
            }
            return PlannerResult(
                raw_response="{}",
                plan=plan,
                daily_attractions=[
                    {
                        "date": "2026-12-28",
                        "attraction_names": ["西湖风景名胜区"],
                        "meals": plan["days"][0]["meals"],
                        "hotel": plan["days"][0]["hotel"],
                    }
                ],
                overall_suggestions="提前预约并穿舒适的鞋。",
                elapsed_ms=10.0,
            )

    state = {
        "brief": {
            "destination": "杭州",
            "dates": ["2026-12-28"],
            "must_visit": [],
            "avoid": [],
            "pace": "balanced",
        },
        "candidates": [
            {"evidence_id": "ev_xihu", "name": "西湖风景名胜区"},
            {"evidence_id": "ev_lingyin", "name": "灵隐寺"},
        ],
        "multi_agent_context": {"request": {"city": "杭州"}},
    }
    try:
        with database.session() as session:
            hub = ProviderHub(
                settings,
                session,
                device_id="dsc_planner",
                session_id="sess_planner",
                trip_id="trip_planner",
                task_id="task_planner",
            )
            runtime = SimpleNamespace(
                settings=settings,
                provider_hub=hub,
                budget=hub.budget,
                multi_agent=FakePlanner(),
            )
            selected_days, info = _select_candidates_for_day(state, runtime)
            assert info["provider"] == "hello_agents_multi_agent"
            assert info["status"] == "sourced"
            assert [[item["evidence_id"] for item in day] for day in selected_days] == [
                ["ev_xihu", "ev_lingyin"]
            ]
            assert hub.metrics["model_calls"] == 1
    finally:
        database.dispose()


def test_make_plan_keeps_agent_suggestions_and_photo_fields(tmp_path) -> None:
    settings = _settings(tmp_path, unsplash_access_key=None)
    database = Database(settings)
    database.init()
    brief = {
        "origin": "上海",
        "destination": "杭州",
        "start_date": "2026-12-28",
        "end_date": "2026-12-28",
        "dates": ["2026-12-28"],
        "daily_start_time": "09:00",
        "daily_end_time": "19:00",
        "transport_modes": ["walking"],
    }
    state = {"trip_id": "trip_summary", "brief": brief, "memory_context": []}
    candidate = {
        "evidence_id": "ev_xihu",
        "name": "西湖风景名胜区",
        "category": "风景名胜",
        "duration_minutes": 120,
        "price": None,
        "price_status": "unknown",
        "coordinates": None,
        "provider": "amap_mcp",
        "status": "sourced",
        "image_url": "https://images.unsplash.com/photo",
        "image_thumb_url": "https://images.unsplash.com/photo-thumb",
        "image_credit": "Photo Maker",
        "image_source_url": "https://unsplash.com/@maker",
    }
    llm_info = {
        "provider": "hello_agents_multi_agent",
        "status": "sourced",
        "agent_day_details": [
            {
                "date": "2026-12-28",
                "description": "西湖文化线",
                "transportation": "地铁到龙翔桥后步行，下午环湖不折返。",
                "attractions": [
                    {
                        "name": "西湖风景名胜区",
                        "description": "从湖滨沿白堤慢走，避开正午人流。",
                        "visit_duration": 120,
                        "ticket_price": 0,
                        "best_time": "上午",
                    }
                ],
                "hotel": {
                    "name": "西湖青年旅舍",
                    "type": "青年旅舍",
                    "estimated_cost": 180,
                    "why": "靠近地铁且方便第二天继续游览。",
                },
                "meals": [
                    {
                        "type": "lunch",
                        "name": "杭帮菜",
                        "description": "选择本地小馆",
                        "estimated_cost": 60,
                    }
                ],
            }
        ],
        "overall_suggestions": "提前预约并轻装出行。",
    }
    try:
        with database.session() as session:
            hub = ProviderHub(
                settings,
                session,
                device_id="dsc_summary",
                session_id="sess_summary",
                trip_id="trip_summary",
                task_id="task_summary",
            )
            runtime = SimpleNamespace(provider_hub=hub)
            plan = _make_plan(state, runtime, [[candidate]], llm_info)
            day = plan["days"][0]
            assert "西湖文化线" in day["summary"]
            assert "交通安排：" in day["summary"]
            assert "西湖青年旅舍" in day["summary"]
            assert "杭帮菜" in day["summary"]
            assert "午餐建议（约 12:00）：" in day["summary"]
            assert "从湖滨沿白堤慢走" in day["items"][0]["basis"]
            assert "西湖风景名胜区" in day["title"]
            assert plan["title"] == "上海出发 · 杭州 1 日行程"
            assert day["items"][0]["image_credit"] == "Photo Maker"
            assert plan["generation"]["overall_suggestions"] == "提前预约并轻装出行。"
    finally:
        database.dispose()
