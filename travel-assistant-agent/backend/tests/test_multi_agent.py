from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Any

import pytest

from app.multi_agent import (
    AGENT_ROLES,
    ATTRACTION_AGENT_PROMPT,
    HOTEL_AGENT_PROMPT,
    PLANNER_AGENT_PROMPT,
    WEATHER_AGENT_PROMPT,
    MultiAgentError,
    MultiAgentResponseError,
    MultiAgentTripPlanner,
    PersistentMCPTool,
    attraction_search_keyword,
    compose_overall_suggestions,
    create_recording_mcp_tool,
    parse_mcp_json,
)


class FakeLLM:
    provider = "custom"
    model = "fake-model"


class FakeMCPTool:
    shared_instances: list[FakeMCPTool] = []

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.expandable = False
        self._available_tools = [
            {"name": "maps_text_search", "description": "", "input_schema": {}},
            {"name": "maps_weather", "description": "", "input_schema": {}},
            {"name": "maps_search_detail", "description": "", "input_schema": {}},
        ]
        self.shared_instances.append(self)

    def run(self, parameters: dict[str, Any]) -> str:
        tool_name = parameters["tool_name"]
        arguments = parameters.get("arguments") or {}
        if tool_name == "maps_text_search":
            keyword = str(arguments.get("keywords") or "")
            if "酒店" in keyword or "宾馆" in keyword or "民宿" in keyword:
                payload = {
                    "pois": [
                        {
                            "id": "hotel_sh_1",
                            "name": "上海人民广场酒店",
                            "address": "黄浦区人民大道",
                            "typecode": "100100",
                        },
                        {
                            "id": "hotel_sh_2",
                            "name": "外滩青年旅舍",
                            "address": "黄浦区中山东一路",
                            "typecode": "100100",
                        },
                    ]
                }
            else:
                payload = {
                    "pois": [
                        {
                            "id": "attr_sh_1",
                            "name": "上海博物馆",
                            "address": "黄浦区人民大道201号",
                            "typecode": "110200",
                        },
                        {
                            "id": "attr_sh_2",
                            "name": "外滩",
                            "address": "黄浦区中山东一路",
                            "typecode": "110000",
                        },
                    ]
                }
        elif tool_name == "maps_weather":
            payload = {
                "city": "上海",
                "forecasts": [
                    {
                        "date": "2027-05-01",
                        "dayweather": "晴",
                        "nightweather": "多云",
                        "daytemp": "25",
                        "nighttemp": "16",
                        "daywind": "东南风",
                        "daypower": "1-3",
                    },
                    {
                        "date": "2027-05-02",
                        "dayweather": "小雨",
                        "nightweather": "阴",
                        "daytemp": "22",
                        "nighttemp": "15",
                        "daywind": "东风",
                        "daypower": "1-2",
                    },
                ],
            }
        elif tool_name == "maps_search_detail":
            if arguments.get("id") == "attr_sh_1":
                payload = {
                    "id": "attr_sh_1",
                    "name": "上海博物馆",
                    "location": "121.475,31.228",
                    "address": "人民大道201号",
                    "business_area": "人民广场",
                    "type": "科教文化服务;博物馆",
                    "business_hours": ["09:00-17:00"],
                    "rating": "4.8",
                }
            elif arguments.get("id") == "hotel_sh_1":
                payload = {
                    "id": "hotel_sh_1",
                    "name": "上海人民广场酒店",
                    "location": "121.473,31.233",
                    "address": "人民大道",
                    "business_area": "人民广场",
                    "type": "住宿服务;宾馆酒店",
                    "cost": "420",
                    "rating": "4.6",
                }
            else:
                payload = {
                    "id": arguments.get("id"),
                    "name": "外滩" if arguments.get("id") == "attr_sh_2" else "外滩青年旅舍",
                    "location": "121.490,31.239",
                    "address": "中山东一路",
                }
        else:
            return "unsupported"
        return f"工具 '{tool_name}' 执行结果:\n{json.dumps(payload, ensure_ascii=False)}"


class FakeSimpleAgent:
    instances: list[FakeSimpleAgent] = []

    def __init__(
        self,
        *,
        name: str,
        llm: Any,
        system_prompt: str,
    ) -> None:
        self.name = name
        self.llm = llm
        self.system_prompt = system_prompt
        self._history: list[Any] = []
        self.tool: Any | None = None
        self.add_tool_calls = 0
        self.instances.append(self)

    def add_tool(self, tool: Any, auto_expand: bool = True) -> None:
        self.tool = tool
        self.add_tool_calls += 1

    def run(self, input_text: str, **kwargs: Any) -> str:
        self._history.append({"input": input_text, **kwargs})
        if self.name == "景点搜索专家":
            match = re.search(r"city=([^,\]]+)", input_text)
            city = match.group(1) if match else "上海"
            assert self.tool is not None
            self.tool.run(
                {
                    "action": "call_tool",
                    "tool_name": "maps_text_search",
                    "arguments": {"keywords": "历史文化", "city": city},
                }
            )
            return "已按偏好找到上海博物馆和外滩。"
        if self.name == "天气查询专家":
            match = re.search(r"查询(.+?)的天气", input_text)
            city = match.group(1) if match else "上海"
            assert self.tool is not None
            self.tool.run(
                {
                    "action": "call_tool",
                    "tool_name": "maps_weather",
                    "arguments": {"city": city},
                }
            )
            return "上海未来两天晴转小雨。"
        if self.name == "酒店推荐专家":
            assert self.tool is not None
            self.tool.run(
                {
                    "action": "call_tool",
                    "tool_name": "maps_text_search",
                    "arguments": {"keywords": "经济型酒店", "city": "上海"},
                }
            )
            return "推荐上海人民广场酒店和外滩青年旅舍。"
        if self.name == "行程规划专家":
            plan = {
                "city": "上海",
                "start_date": "2027-05-01",
                "end_date": "2027-05-02",
                "days": [
                    {
                        "date": "2027-05-01",
                        "day_index": 0,
                        "description": "城市文化线",
                        "transportation": "公共交通",
                        "accommodation": "经济型酒店",
                        "hotel": {"name": "上海人民广场酒店"},
                        "attractions": [
                            {"name": "上海博物馆"},
                            {"name": "外滩"},
                        ],
                        "meals": [
                            {"type": "lunch", "name": "本帮菜"},
                        ],
                    },
                    {
                        "date": "2027-05-02",
                        "day_index": 1,
                        "description": "滨江漫步",
                        "transportation": "步行",
                        "accommodation": "经济型酒店",
                        "hotel": {"name": "上海人民广场酒店"},
                        "attractions": [{"name": "外滩"}],
                        "meals": [],
                    },
                ],
                "weather_info": [],
                "overall_suggestions": "提前预约博物馆。",
                "budget": {"total": 0},
            }
            return f"```json\n{json.dumps(plan, ensure_ascii=False)}\n```"
        raise AssertionError(f"unexpected agent: {self.name}")


def _settings(**overrides: Any) -> SimpleNamespace:
    values = {
        "llm_model": "fake-model",
        "llm_base_url": "https://llm.invalid/v1",
        "llm_api_key": "fake-secret",
        "amap_api_key": "fake-amap",
        "llm_timeout_seconds": 2.0,
        "llm_max_output_tokens": 1000,
        "multi_agent_timeout_seconds": 2.0,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _planner() -> tuple[MultiAgentTripPlanner, Any]:
    tool = create_recording_mcp_tool(
        FakeMCPTool,
        name="amap",
        description="高德地图服务",
        server_command=["python", "-m", "app.amap_mcp_server"],
        env={"AMAP_MAPS_API_KEY": "fake-amap"},
        auto_expand=True,
    )
    planner = MultiAgentTripPlanner(
        _settings(),
        llm=FakeLLM(),
        mcp_tool=tool,
        simple_agent_cls=FakeSimpleAgent,
        agent_timeout_seconds=2,
    )
    return planner, tool


def _brief() -> dict[str, Any]:
    return {
        "destination": "上海",
        "start_date": "2027-05-01",
        "end_date": "2027-05-02",
        "dates": ["2027-05-01", "2027-05-02"],
        "preferences": ["历史文化", "美食"],
        "must_visit": ["上海博物馆"],
        "accommodation": "经济型酒店",
        "transport_modes": ["public_transit"],
        "travelers": 2,
    }


def test_four_agents_share_one_recording_mcp_tool() -> None:
    FakeSimpleAgent.instances.clear()
    planner, tool = _planner()
    planner._ensure_agents()

    assert tuple(planner.agents) == AGENT_ROLES
    assert [agent.name for agent in FakeSimpleAgent.instances] == [
        "景点搜索专家",
        "天气查询专家",
        "酒店推荐专家",
        "行程规划专家",
    ]
    assert [agent.system_prompt for agent in FakeSimpleAgent.instances] == [
        ATTRACTION_AGENT_PROMPT,
        WEATHER_AGENT_PROMPT,
        HOTEL_AGENT_PROMPT,
        PLANNER_AGENT_PROMPT,
    ]
    tool_agents = FakeSimpleAgent.instances[:3]
    assert all(agent.tool is tool for agent in tool_agents)
    assert all(agent.add_tool_calls == 1 for agent in tool_agents)
    assert FakeSimpleAgent.instances[3].tool is None
    assert FakeSimpleAgent.instances[3].add_tool_calls == 0
    assert tool.__class__.__name__ == "RecordingMCPTool"
    assert tool.kwargs["server_command"][-2:] == ["-m", "app.amap_mcp_server"]
    assert tool.kwargs["auto_expand"] is True
    assert tool.kwargs["env"] == {"AMAP_MAPS_API_KEY": "fake-amap"}
    assert tool.expandable is True


def test_research_runs_three_specialists_and_enriches_real_mcp_json() -> None:
    planner, tool = _planner()
    context = planner.run_research_sync(_brief())

    assert context.request["city"] == "上海"
    assert [item["name"] for item in context.attractions] == ["上海博物馆", "外滩"]
    assert context.attractions[0]["coordinates"] == [121.475, 31.228]
    assert context.attractions[0]["opening_hours"] == "09:00-17:00"
    assert context.attractions[0]["must_visit"] is True
    assert context.attractions[1]["coordinates"] == [121.49, 31.239]
    assert [item["name"] for item in context.hotels] == [
        "上海人民广场酒店",
        "外滩青年旅舍",
    ]
    assert context.hotels[0]["price"] == 420
    assert context.hotels[0]["rating"] == 4.6
    assert context.weather_forecasts[0] == {
        "date": "2027-05-01",
        "day_weather": "晴",
        "night_weather": "多云",
        "day_temp": 25,
        "night_temp": 16,
        "wind_direction": "东南风",
        "wind_power": "1-3",
    }
    assert len(context.attraction_run.calls) == 1
    assert context.attraction_run.calls[0].tool_name == "maps_text_search"
    assert context.weather_run.calls[0].tool_name == "maps_weather"
    assert context.hotel_run.calls[0].tool_name == "maps_text_search"
    assert [record.tool_name for record in tool.records].count("maps_search_detail") == 4
    assert all(record.success for record in tool.records)
    assert all(agent._history == [] for agent in FakeSimpleAgent.instances[-4:])


def test_planner_maps_daily_attractions_to_existing_candidate_ids() -> None:
    planner, _tool = _planner()
    context = planner.run_research_sync(_brief())
    result = planner.run_planner_sync(_brief(), context)

    assert result.plan["days"][0]["attractions"][0]["name"] == "上海博物馆"
    assert result.daily_attractions[0]["attraction_names"] == ["上海博物馆", "外滩"]
    assert result.overall_suggestions == "提前预约博物馆。"
    candidates = [
        {"evidence_id": "ev_museum", "name": "上海博物馆"},
        {"evidence_id": "ev_bund", "name": "外滩"},
    ]
    choices = result.selection_choices(candidates, ["2027-05-01", "2027-05-02"])
    assert choices[0]["date"] == "2027-05-01"
    assert choices[0]["evidence_ids"] == ["ev_museum", "ev_bund"]
    assert choices[1]["evidence_ids"] == ["ev_bund"]
    assert choices[0]["hotel"]["name"] == "上海人民广场酒店"


def test_attraction_keyword_never_treats_pace_or_food_mood_as_place() -> None:
    request = {
        "preferences": ["慢节奏", "本地美食"],
        "must_visit": [],
    }
    assert attraction_search_keyword(request) == "景点"
    assert attraction_search_keyword({"preferences": ["慢节奏"], "must_visit": []}) == "景点"
    assert (
        attraction_search_keyword({"preferences": ["慢节奏"], "must_visit": ["西湖风景名胜区"]})
        == "西湖风景名胜区"
    )


def test_compose_overall_suggestions_keeps_rich_sections() -> None:
    composed = compose_overall_suggestions(
        {
            "overall_suggestions": "总体建议",
            "trip_overview": "每天按片区安排，减少折返。",
            "transport_advice": ["高铁约 3 小时", "票价以12306为准"],
            "key_tips": ["热门场馆提前预约"],
        }
    )
    assert "【行程策略】" in composed
    assert "【往返交通】" in composed
    assert "【关键提醒】" in composed


def test_mcp_json_parser_accepts_wrapped_and_nested_json() -> None:
    wrapped = '工具 \'maps_weather\' 执行结果:\n{"forecasts":[{"date":"2027-05-01"}]}'
    assert parse_mcp_json(wrapped) == {"forecasts": [{"date": "2027-05-01"}]}
    nested = 'prefix {"days":[{"attractions":[{"name":"外滩"}]}]} suffix'
    assert parse_mcp_json(nested)["days"][0]["attractions"][0]["name"] == "外滩"
    with pytest.raises(MultiAgentResponseError):
        parse_mcp_json("not json")


def test_research_fails_closed_when_agent_returns_no_pois() -> None:
    class EmptyAttractionAgent(FakeSimpleAgent):
        def run(self, input_text: str, **kwargs: Any) -> str:
            if self.name == "景点搜索专家":
                return "没有找到结果"
            return super().run(input_text, **kwargs)

    class EmptySearchMCP(FakeMCPTool):
        def run(self, parameters: dict[str, Any]) -> str:
            if parameters.get("tool_name") == "maps_text_search":
                return json.dumps({"pois": []}, ensure_ascii=False)
            return super().run(parameters)

    tool = create_recording_mcp_tool(EmptySearchMCP, name="amap")
    planner = MultiAgentTripPlanner(
        _settings(),
        llm=FakeLLM(),
        mcp_tool=tool,
        simple_agent_cls=EmptyAttractionAgent,
        agent_timeout_seconds=2,
    )
    with pytest.raises(MultiAgentResponseError, match="未返回任何可用景点"):
        planner.run_research_sync(_brief())


def test_agent_error_does_not_leak_provider_exception_text() -> None:
    class FailingAgent(FakeSimpleAgent):
        def run(self, input_text: str, **kwargs: Any) -> str:
            raise RuntimeError("secret-provider-key-must-not-leak")

    tool = create_recording_mcp_tool(FakeMCPTool, name="amap")
    planner = MultiAgentTripPlanner(
        _settings(),
        llm=FakeLLM(),
        mcp_tool=tool,
        simple_agent_cls=FailingAgent,
        agent_timeout_seconds=2,
    )
    with pytest.raises(MultiAgentError) as exc_info:
        planner.run_research_sync(_brief())
    assert "secret-provider-key-must-not-leak" not in str(exc_info.value)


def test_persistent_mcp_tool_reuses_one_async_client_for_concurrent_agents(
    monkeypatch,
) -> None:
    import fastmcp

    state = {
        "instances": 0,
        "active": 0,
        "max_active": 0,
        "calls": [],
        "closed": 0,
    }
    guard = threading.Lock()

    class FakeAsyncClient:
        def __init__(self, _transport: Any) -> None:
            with guard:
                state["instances"] += 1

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            with guard:
                state["closed"] += 1
            return False

        async def list_tools(self):
            return [
                SimpleNamespace(
                    name="maps_text_search",
                    description="搜索地点",
                    inputSchema={"properties": {"keywords": {"type": "string"}}},
                ),
                SimpleNamespace(
                    name="maps_weather",
                    description="查询天气",
                    inputSchema={"properties": {"city": {"type": "string"}}},
                ),
                SimpleNamespace(
                    name="maps_search_detail",
                    description="详情",
                    inputSchema={"properties": {"id": {"type": "string"}}},
                ),
            ]

        async def call_tool(
            self,
            tool_name: str,
            arguments: dict[str, Any],
            **_kwargs: Any,
        ):
            with guard:
                state["active"] += 1
                state["max_active"] = max(state["max_active"], state["active"])
                state["calls"].append((tool_name, arguments))
            try:
                await __import__("asyncio").sleep(0.08)
                payload = {
                    "tool": tool_name,
                    "echo": arguments,
                    "pois": [{"id": "p1", "name": "西湖", "address": "杭州"}],
                }
                return SimpleNamespace(
                    data=payload,
                    structured_content=payload,
                    content=[],
                    is_error=False,
                )
            finally:
                with guard:
                    state["active"] -= 1

    monkeypatch.setattr(fastmcp, "Client", FakeAsyncClient)
    tool = PersistentMCPTool(
        name="amap",
        server_command=["python", "-m", "app.amap_mcp_server"],
        env={"AMAP_MAPS_API_KEY": "fake"},
        call_timeout=2,
        start_timeout=2,
    )
    try:
        tool.start()
        assert [item["name"] for item in tool._available_tools] == [
            "maps_text_search",
            "maps_weather",
            "maps_search_detail",
        ]
        expanded = tool.get_expanded_tools()
        assert [item.name for item in expanded] == [
            "amap_maps_text_search",
            "amap_maps_weather",
            "amap_maps_search_detail",
        ]
        expanded_response = expanded[1].run({"city": "成都"})
        assert "maps_weather" in expanded_response
        started = time.perf_counter()
        with ThreadPoolExecutor(max_workers=3) as pool:
            responses = list(
                pool.map(
                    lambda city: tool.run(
                        {
                            "action": "call_tool",
                            "tool_name": "maps_weather",
                            "arguments": {"city": city},
                        }
                    ),
                    ["杭州", "上海", "北京"],
                )
            )
        elapsed = time.perf_counter() - started
        assert len(responses) == 3
        assert all("maps_weather" in response for response in responses)
        assert state["instances"] == 1
        assert state["max_active"] >= 2
        assert len(state["calls"]) == 4
        assert len(tool.records) == 4
        assert all(record.success for record in tool.records)
        # Three 80ms calls should overlap rather than serialising through
        # three fresh server processes.
        assert elapsed < 0.8
    finally:
        tool.close()
    assert state["closed"] == 1
