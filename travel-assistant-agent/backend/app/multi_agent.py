"""HelloAgents Chapter 13 style multi-agent travel planning runtime.

The role prompts and four-agent collaboration structure are adapted from
``datawhalechina/hello-agents`` commit
``8e7cfaac1449512e12d85d8bf10271bfa39a8b9e`` (CC BY-NC-SA 4.0).

Unlike the teaching example, this module fails closed: it never invents
attractions, weather, hotels, coordinates, or prices when an Agent or MCP tool
fails. The caller can then fall back to the existing deterministic/direct
provider path.
"""

from __future__ import annotations

import asyncio
import copy
import io
import json
import os
import sys
import threading
import time
from contextlib import AsyncExitStack, redirect_stdout
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

AGENT_ROLES = (
    "attraction_search",
    "weather_query",
    "hotel_recommendation",
    "itinerary_planner",
)

ATTRACTION_AGENT_PROMPT = """你是景点搜索专家。你的任务是根据城市和用户偏好搜索合适的景点。

**重要提示:**
你必须使用工具来搜索景点!不要自己编造景点信息!

**工具调用格式:**
使用maps_text_search工具时,必须严格按照以下格式:
`[TOOL_CALL:amap_maps_text_search:keywords=景点关键词,city=城市名]`

**示例:**
用户: "搜索北京的历史文化景点"
你的回复: [TOOL_CALL:amap_maps_text_search:keywords=历史文化,city=北京]

用户: "搜索上海的公园"
你的回复: [TOOL_CALL:amap_maps_text_search:keywords=公园,city=上海]

**注意:**
1. 必须使用工具,不要直接回答
2. 格式必须完全正确,包括方括号和冒号
3. 参数用逗号分隔
"""

WEATHER_AGENT_PROMPT = """你是天气查询专家。你的任务是查询指定城市的天气信息。

**重要提示:**
你必须使用工具来查询天气!不要自己编造天气信息!

**工具调用格式:**
使用maps_weather工具时,必须严格按照以下格式:
`[TOOL_CALL:amap_maps_weather:city=城市名]`

**示例:**
用户: "查询北京天气"
你的回复: [TOOL_CALL:amap_maps_weather:city=北京]

用户: "上海的天气怎么样"
你的回复: [TOOL_CALL:amap_maps_weather:city=上海]

**注意:**
1. 必须使用工具,不要直接回答
2. 格式必须完全正确,包括方括号和冒号
"""

HOTEL_AGENT_PROMPT = """你是酒店推荐专家。你的任务是根据城市和景点位置推荐合适的酒店。

**重要提示:**
你必须使用工具来搜索酒店!不要自己编造酒店信息!

**工具调用格式:**
使用maps_text_search工具搜索酒店时,必须严格按照以下格式:
`[TOOL_CALL:amap_maps_text_search:keywords=酒店,city=城市名]`

**示例:**
用户: "搜索北京的酒店"
你的回复: [TOOL_CALL:amap_maps_text_search:keywords=酒店,city=北京]

**注意:**
1. 必须使用工具,不要直接回答
2. 格式必须完全正确,包括方括号和冒号
3. 关键词使用"酒店"或"宾馆"
"""

PLANNER_AGENT_PROMPT = """你是行程规划专家。你的任务是根据景点信息和天气信息,生成详细的旅行计划。

请严格按照以下JSON格式返回旅行计划:
```json
{
  "city": "城市名称",
  "start_date": "YYYY-MM-DD",
  "end_date": "YYYY-MM-DD",
  "days": [
    {
      "date": "YYYY-MM-DD",
      "day_index": 0,
      "description": "第1天行程概述",
      "transportation": "交通方式",
      "accommodation": "住宿类型",
      "hotel": {
        "name": "酒店名称",
        "address": "酒店地址",
        "location": {"longitude": 116.397128, "latitude": 39.916527},
        "price_range": "300-500元",
        "rating": "4.5",
        "distance": "距离景点2公里",
        "type": "经济型酒店",
        "estimated_cost": 400
      },
      "attractions": [
        {
          "name": "景点名称",
          "address": "详细地址",
          "location": {"longitude": 116.397128, "latitude": 39.916527},
          "visit_duration": 120,
          "description": "景点详细描述",
          "category": "景点类别",
          "ticket_price": 60
        }
      ],
      "meals": [
        {"type": "breakfast", "name": "早餐推荐", "description": "早餐描述", "estimated_cost": 30},
        {"type": "lunch", "name": "午餐推荐", "description": "午餐描述", "estimated_cost": 50},
        {"type": "dinner", "name": "晚餐推荐", "description": "晚餐描述", "estimated_cost": 80}
      ]
    }
  ],
  "weather_info": [
    {
      "date": "YYYY-MM-DD",
      "day_weather": "晴",
      "night_weather": "多云",
      "day_temp": 25,
      "night_temp": 15,
      "wind_direction": "南风",
      "wind_power": "1-3级"
    }
  ],
  "overall_suggestions": "总体建议",
  "budget": {
    "total_attractions": 180,
    "total_hotels": 1200,
    "total_meals": 480,
    "total_transportation": 200,
    "total": 2060
  }
}
```

**重要提示:**
1. weather_info数组必须包含每一天的天气信息
2. 温度必须是纯数字(不要带°C等单位)
3. 每天安排2-3个景点，景点名称只能来自输入的“景点信息”，不得把“慢节奏”“本地美食”等偏好词当成景点名
4. 考虑景点之间的距离和游览时间
5. 每天必须包含早中晚三餐
6. 每天的 description 写 150-250 字，说明当天路线逻辑、游玩重点、交通衔接和体力节奏
7. 每个 attraction 的 description 尽量写 80-180 字；未知门票写“待核实”，不得编造开放时间或精确价格
8. 每餐写上具体餐食类型、推荐区域/菜品、简短理由和人均估算；每顿酒店写明选择理由、位置优势和参考价格，未知字段写“待核实”
9. `overall_suggestions` 必须是一份 800-1500 字的完整中文建议，使用简洁分段和小标题，至少包含：
   - 【行程策略】为什么这样安排
   - 【往返交通】从出发地到目的地的飞机/高铁/火车等备选、优缺点和大致费用，明确“价格需在购票平台实时核实”
   - 【预算说明】交通、住宿、餐饮、门票、市内交通和机动费用如何分配
   - 【预约与避坑】必须预约的场馆、排队/闭馆/天气备选
   - 【天气与穿衣】结合天气信息给出建议
   - 【其他提醒】适合人群、步行量、省钱方法
10. **必须包含预算信息**:
   - 景点门票价格(ticket_price)
   - 餐饮预估费用(estimated_cost)
   - 酒店预估费用(estimated_cost)
   - 预算汇总(budget)包含各项总费用
11. 只返回一个合法 JSON 对象，不要输出 Markdown 代码块以外的说明文字。
"""


class MultiAgentError(RuntimeError):
    """Base exception for multi-agent execution failures."""


class MultiAgentUnavailable(MultiAgentError):
    """Raised when HelloAgents or its MCP implementation is unavailable."""


class MultiAgentTimeout(MultiAgentError):
    """Raised when one Agent exceeds its bounded execution window."""


class MultiAgentResponseError(MultiAgentError):
    """Raised when an Agent or MCP response cannot be safely interpreted."""


class _AgentLike(Protocol):
    def run(self, input_text: str, **kwargs: Any) -> str: ...

    def add_tool(self, tool: Any, auto_expand: bool = True) -> None: ...


@dataclass(slots=True)
class MCPCall:
    tool_name: str
    arguments: dict[str, Any]
    raw_result: str
    parsed_result: Any = None
    success: bool = True
    error: str | None = None
    elapsed_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class AgentRun:
    role: str
    agent_name: str
    query: str
    response: str
    calls: list[MCPCall] = field(default_factory=list)
    elapsed_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ResearchContext:
    request: dict[str, Any]
    attraction_run: AgentRun
    weather_run: AgentRun
    hotel_run: AgentRun
    attractions: list[dict[str, Any]]
    weather_forecasts: list[dict[str, Any]]
    hotels: list[dict[str, Any]]
    elapsed_ms: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class PlannerResult:
    raw_response: str
    plan: dict[str, Any]
    daily_attractions: list[dict[str, Any]]
    overall_suggestions: str
    elapsed_ms: float

    def selection_choices(
        self,
        candidates: list[dict[str, Any]],
        dates: list[str],
    ) -> list[dict[str, Any]]:
        """Map planner attraction names to evidence IDs for the existing graph."""

        by_name: dict[str, str] = {}
        for candidate in candidates:
            evidence_id = str(candidate.get("evidence_id") or "").strip()
            name = str(candidate.get("name") or "").strip()
            if evidence_id and name:
                by_name[name.casefold()] = evidence_id
        choices: list[dict[str, Any]] = []
        for index, date_value in enumerate(dates):
            day = self.daily_attractions[index] if index < len(self.daily_attractions) else {}
            evidence_ids: list[str] = []
            for raw_name in day.get("attraction_names") or []:
                name = str(raw_name).strip()
                if not name:
                    continue
                evidence_id = by_name.get(name.casefold())
                if evidence_id is None:
                    matches = [
                        candidate_id
                        for candidate_name, candidate_id in by_name.items()
                        if name.casefold() in candidate_name or candidate_name in name.casefold()
                    ]
                    evidence_id = matches[0] if len(matches) == 1 else None
                if evidence_id and evidence_id not in evidence_ids:
                    evidence_ids.append(evidence_id)
            choices.append(
                {
                    "date": day.get("date") or date_value,
                    "evidence_ids": evidence_ids,
                    "meal_recommendations": list(day.get("meals") or []),
                    "hotel": day.get("hotel"),
                }
            )
        return choices


class RecordingMCPToolMixin:
    """Mixin that records each HelloAgents MCPTool call and parsed result."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._recording_lock = threading.Lock()
        self._mcp_calls: list[MCPCall] = []
        self._recording_local = threading.local()
        super().__init__(*args, **kwargs)

    @property
    def records(self) -> list[MCPCall]:
        with self._recording_lock:
            return list(self._mcp_calls)

    def clear_records(self) -> None:
        with self._recording_lock:
            self._mcp_calls.clear()

    def start_capture(self) -> None:
        self._recording_local.capture = []

    def finish_capture(self) -> list[MCPCall]:
        captured = list(getattr(self._recording_local, "capture", []) or [])
        self._recording_local.capture = []
        return captured

    def _record_call(self, call: MCPCall) -> None:
        captured = getattr(self._recording_local, "capture", None)
        if isinstance(captured, list):
            captured.append(call)
        with self._recording_lock:
            self._mcp_calls.append(call)

    def run(self, parameters: dict[str, Any]) -> str:
        started = time.perf_counter()
        tool_name = str(parameters.get("tool_name") or parameters.get("action") or "mcp")
        arguments = (
            dict(parameters.get("arguments") or {})
            if isinstance(parameters.get("arguments"), dict)
            else {}
        )
        try:
            # HelloAgents prints emoji status lines that can fail on non-UTF-8
            # Windows consoles; the parent process never needs those banners.
            with redirect_stdout(io.StringIO()):
                raw = super().run(parameters)
        except Exception as exc:  # noqa: BLE001 - recorded for the caller's fallback
            elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
            self._record_call(
                MCPCall(
                    tool_name=tool_name,
                    arguments=arguments,
                    raw_result="",
                    success=False,
                    error=type(exc).__name__,
                    elapsed_ms=elapsed_ms,
                )
            )
            raise
        text = raw if isinstance(raw, str) else str(raw)
        parsed = try_parse_mcp_json(text)
        error = _extract_error_message(parsed)
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        self._record_call(
            MCPCall(
                tool_name=tool_name,
                arguments=arguments,
                raw_result=text,
                parsed_result=parsed,
                success=parsed is not None and error is None,
                error=error,
                elapsed_ms=elapsed_ms,
            )
        )
        return text


def create_recording_mcp_tool(base_cls: type[Any], **kwargs: Any) -> Any:
    """Create a RecordingMCPTool instance without importing HelloAgents eagerly."""

    recording_cls = type("RecordingMCPTool", (RecordingMCPToolMixin, base_cls), {})
    with redirect_stdout(io.StringIO()):
        tool = recording_cls(**kwargs)
    # HelloAgents' MCPTool discovers expandable tools but leaves Tool.expandable
    # false. The upstream chapter explicitly flips this flag so SimpleAgent gets
    # the 16 prefixed `amap_*` sub-tools instead of one opaque tool.
    if hasattr(tool, "expandable"):
        tool.expandable = True
    return tool


class PersistentMCPTool:
    """HelloAgents-compatible MCPTool backed by one reusable FastMCP Client.

    HelloAgents 0.2.9 opens and closes a fresh stdio MCP server for every tool
    call. That makes three concurrent specialists unnecessarily expensive.
    This adapter keeps one FastMCP Client connected on a dedicated event-loop
    thread and exposes the same expanded-tool/recording surface used by
    ``SimpleAgent``. Calls from worker threads are bridged safely with
    ``run_coroutine_threadsafe``.
    """

    def __init__(
        self,
        *,
        name: str = "amap",
        description: str = "高德地图服务",
        server_command: list[str] | None = None,
        env: dict[str, str] | None = None,
        auto_expand: bool = True,
        call_timeout: float = 20.0,
        start_timeout: float = 15.0,
    ) -> None:
        command = list(server_command or [])
        if not command:
            raise MultiAgentUnavailable("MCP server command is empty.")
        self.name = name
        self.description = description
        self.server_command = command
        self.kwargs = {
            "name": name,
            "description": description,
            "server_command": command,
            "env": dict(env or {}),
            "auto_expand": auto_expand,
        }
        self.auto_expand = auto_expand
        self.prefix = f"{name}_" if auto_expand else ""
        self.expandable = auto_expand
        self.call_timeout = max(0.1, float(call_timeout))
        self.start_timeout = max(0.1, float(start_timeout))
        self._server_env = {**os.environ, **dict(env or {})}
        self._available_tools: list[dict[str, Any]] = []
        self._mcp_calls: list[MCPCall] = []
        self._recording_lock = threading.Lock()
        self._recording_local = threading.local()
        self._lifecycle_lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._client: Any = None
        self._exit_stack: AsyncExitStack | None = None
        self._stop_event: asyncio.Event | None = None
        self._ready = threading.Event()
        self._connect_error: BaseException | None = None
        self._started = False

    @property
    def records(self) -> list[MCPCall]:
        with self._recording_lock:
            return list(self._mcp_calls)

    def clear_records(self) -> None:
        with self._recording_lock:
            self._mcp_calls.clear()

    def start_capture(self) -> None:
        self._recording_local.capture = []

    def finish_capture(self) -> list[MCPCall]:
        captured = list(getattr(self._recording_local, "capture", []) or [])
        self._recording_local.capture = []
        return captured

    def _record_call(self, call: MCPCall) -> None:
        captured = getattr(self._recording_local, "capture", None)
        if isinstance(captured, list):
            captured.append(call)
        with self._recording_lock:
            self._mcp_calls.append(call)

    def start(self) -> None:
        with self._lifecycle_lock:
            if self._thread is not None and self._thread.is_alive() and self._started:
                return
            self._ready.clear()
            self._connect_error = None
            self._thread = threading.Thread(
                target=self._thread_main,
                name=f"mcp-{self.name}",
                daemon=True,
            )
            self._thread.start()
        if not self._ready.wait(timeout=self.start_timeout):
            self.close()
            raise MultiAgentTimeout("MCP 工具服务启动超时。")
        if self._connect_error is not None or not self._started:
            error_type = type(self._connect_error).__name__ if self._connect_error else "Unknown"
            self.close()
            raise MultiAgentUnavailable(f"MCP 工具服务启动失败（{error_type}）。")

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._serve())
        except BaseException as exc:  # noqa: BLE001 - surfaced as sanitized lifecycle error
            self._connect_error = exc
            self._ready.set()
        finally:
            pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()
            self._started = False

    async def _serve(self) -> None:
        from fastmcp import Client
        from fastmcp.client.transports import StdioTransport

        self._stop_event = asyncio.Event()
        stack = AsyncExitStack()
        self._exit_stack = stack
        try:
            transport = StdioTransport(
                command=self.server_command[0],
                args=self.server_command[1:],
                env=self._server_env,
                keep_alive=True,
            )
            client = Client(transport)
            await stack.enter_async_context(client)
            discovered = await client.list_tools()
            if hasattr(discovered, "tools"):
                discovered = discovered.tools
            self._available_tools = [
                {
                    "name": str(getattr(tool, "name", "") or ""),
                    "description": str(getattr(tool, "description", "") or ""),
                    "input_schema": (
                        getattr(tool, "inputSchema", None)
                        or getattr(tool, "input_schema", None)
                        or {}
                    ),
                }
                for tool in discovered or []
                if getattr(tool, "name", "")
            ]
            self._client = client
            self._started = True
            self._ready.set()
            await self._stop_event.wait()
        except BaseException as exc:  # noqa: BLE001 - close/start reports only the type
            self._connect_error = exc
            self._ready.set()
        finally:
            self._client = None
            self._exit_stack = None
            try:
                await stack.aclose()
            except BaseException:  # noqa: BLE001 - shutdown must not mask the request failure
                pass

    def get_expanded_tools(self) -> list[Any]:
        if not self.auto_expand:
            return []
        from hello_agents.tools.builtin.mcp_wrapper_tool import MCPWrappedTool

        return [
            MCPWrappedTool(mcp_tool=self, tool_info=tool, prefix=self.prefix)
            for tool in self._available_tools
        ]

    def run(self, parameters: dict[str, Any]) -> str:
        started = time.perf_counter()
        action = str(parameters.get("action") or "").lower()
        tool_name = str(parameters.get("tool_name") or action or self.name)
        arguments = (
            dict(parameters.get("arguments") or {})
            if isinstance(parameters.get("arguments"), dict)
            else {}
        )
        if not action and parameters.get("tool_name"):
            action = "call_tool"
        try:
            self.start()
            if action == "list_tools":
                payload: Any = self._available_tools
                text = json.dumps(payload, ensure_ascii=False)
                tool_name = "list_tools"
            elif action == "call_tool":
                payload = self._submit(self._call_tool_async(tool_name, arguments))
                text = f"工具 '{tool_name}' 执行结果:\n{json.dumps(payload, ensure_ascii=False)}"
            else:
                raise MultiAgentUnavailable(f"Unsupported MCP action: {action or 'missing'}")
        except Exception as exc:  # noqa: BLE001 - record sanitized failure for fallback
            elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
            self._record_call(
                MCPCall(
                    tool_name=tool_name,
                    arguments=arguments,
                    raw_result="",
                    success=False,
                    error=type(exc).__name__,
                    elapsed_ms=elapsed_ms,
                )
            )
            raise
        parsed = try_parse_mcp_json(text)
        error = _extract_error_message(parsed)
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        self._record_call(
            MCPCall(
                tool_name=tool_name,
                arguments=arguments,
                raw_result=text,
                parsed_result=parsed,
                success=parsed is not None and error is None,
                error=error,
                elapsed_ms=elapsed_ms,
            )
        )
        return text

    async def _call_tool_async(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        if self._client is None:
            raise RuntimeError("mcp_client_not_connected")
        result = await self._client.call_tool(
            tool_name,
            arguments,
            timeout=self.call_timeout,
            raise_on_error=False,
        )
        payload = _fastmcp_result_payload(result)
        if getattr(result, "is_error", False):
            if isinstance(payload, dict):
                payload.setdefault("error", "mcp_tool_error")
            else:
                payload = {"error": str(payload or "mcp_tool_error")}
        return payload

    def _submit(self, coroutine: Any) -> Any:
        loop = self._loop
        if loop is None or not loop.is_running():
            raise RuntimeError("mcp_event_loop_not_running")
        if threading.current_thread() is self._thread:
            raise RuntimeError("mcp_call_from_event_loop_thread")
        future = asyncio.run_coroutine_threadsafe(coroutine, loop)
        try:
            return future.result(timeout=self.call_timeout + 1.0)
        except TimeoutError:
            future.cancel()
            raise MultiAgentTimeout("MCP 工具调用超时。") from None

    def close(self) -> None:
        with self._lifecycle_lock:
            loop = self._loop
            thread = self._thread
            stop_event = self._stop_event
            if loop is not None and loop.is_running() and stop_event is not None:
                loop.call_soon_threadsafe(stop_event.set)
            self._loop = None
            self._thread = None
            self._stop_event = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5.0)

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:  # noqa: BLE001 - best effort during interpreter shutdown
            pass


def _fastmcp_result_payload(result: Any) -> Any:
    """Extract a JSON-serializable payload from FastMCP CallToolResult."""

    structured = getattr(result, "structured_content", None)
    if structured is not None:
        return _unwrap_mcp_result(_json_safe(structured))
    data = getattr(result, "data", None)
    if data is not None:
        return _unwrap_mcp_result(_json_safe(data))
    content = getattr(result, "content", None)
    if not content:
        return {}
    texts: list[str] = []
    for block in content:
        if isinstance(block, dict):
            text = block.get("text")
            if text is not None:
                texts.append(str(text))
                continue
        text = getattr(block, "text", None)
        if text is not None:
            texts.append(str(text))
            continue
        data_value = getattr(block, "data", None)
        if data_value is not None:
            return _unwrap_mcp_result(_json_safe(data_value))
    if len(texts) == 1:
        parsed = try_parse_mcp_json(texts[0])
        return parsed if parsed is not None else texts[0]
    return texts


def _unwrap_mcp_result(payload: Any) -> Any:
    """Unwrap FastMCP's generated ``{"result": ...}`` output model."""

    if isinstance(payload, dict) and set(payload) == {"result"}:
        inner = payload["result"]
        if isinstance(inner, str):
            parsed = try_parse_mcp_json(inner)
            if parsed is not None:
                return parsed
        return _json_safe(inner)
    return payload


def _json_safe(value: Any) -> Any:
    """Convert FastMCP output models/dataclasses into plain JSON values."""

    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            return model_dump(mode="json")
        except TypeError:
            return model_dump()
    if hasattr(value, "__dataclass_fields__"):
        return _json_safe(asdict(value))
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if hasattr(value, "__dict__"):
        return {
            str(key): _json_safe(item)
            for key, item in vars(value).items()
            if not str(key).startswith("_")
        }
    return str(value)


def parse_mcp_json(raw: Any) -> Any:
    """Parse JSON returned inside an MCPTool text wrapper.

    The MCP server returns a JSON object as text. HelloAgents wraps that text
    with a short prefix, and different FastMCP versions may use a list of text
    parts. This parser accepts all those shapes while rejecting non-JSON prose.
    """

    parsed = try_parse_mcp_json(raw)
    if parsed is None:
        raise MultiAgentResponseError("MCP 工具未返回可解析的 JSON。")
    return parsed


def try_parse_mcp_json(raw: Any) -> Any:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, list):
        if raw and all(isinstance(item, dict) and "text" in item for item in raw):
            raw = "".join(str(item.get("text") or "") for item in raw)
        else:
            return raw
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    starts = [index for index in (text.find("{"), text.find("[")) if index >= 0]
    if not starts:
        return None
    start = min(starts)
    decoder = json.JSONDecoder()
    try:
        parsed, _end = decoder.raw_decode(text[start:])
    except json.JSONDecodeError:
        return None
    return parsed


def extract_json_object(text: str) -> dict[str, Any]:
    parsed = try_parse_mcp_json(text)
    if isinstance(parsed, dict):
        return parsed
    raise MultiAgentResponseError("规划 Agent 未返回完整的 JSON 行程对象。")


class MultiAgentTripPlanner:
    """Four HelloAgents SimpleAgents coordinating through one shared MCP tool."""

    def __init__(
        self,
        settings: Any,
        *,
        llm: Any | None = None,
        mcp_tool: Any | None = None,
        simple_agent_cls: type[Any] | None = None,
        mcp_tool_cls: type[Any] | None = None,
        agent_timeout_seconds: float | None = None,
        max_detail_enrichments: int = 4,
    ) -> None:
        self.settings = settings
        self._llm = llm
        self._simple_agent_cls = simple_agent_cls
        self._mcp_tool_cls = mcp_tool_cls
        self._provided_mcp_tool = mcp_tool
        configured_timeout = getattr(
            settings,
            "multi_agent_timeout_seconds",
            getattr(settings, "llm_timeout_seconds", 45.0),
        )
        self.agent_timeout_seconds = max(
            1.0,
            float(agent_timeout_seconds or configured_timeout or 45.0),
        )
        self.max_detail_enrichments = max(0, int(max_detail_enrichments))
        self.llm: Any | None = None
        self.mcp_tool: Any | None = None
        self.attraction_agent: _AgentLike | None = None
        self.weather_agent: _AgentLike | None = None
        self.hotel_agent: _AgentLike | None = None
        self.planner_agent: _AgentLike | None = None
        self.agents: dict[str, _AgentLike] = {}

    @property
    def initialized(self) -> bool:
        return len(self.agents) == 4 and self.mcp_tool is not None

    def _ensure_agents(self) -> None:
        if self.initialized:
            return
        simple_agent_cls = self._simple_agent_cls
        hello_llm_cls: type[Any] | None = None
        mcp_tool_cls = self._mcp_tool_cls
        if simple_agent_cls is None:
            try:
                from hello_agents import HelloAgentsLLM, SimpleAgent
            except ImportError as exc:
                raise MultiAgentUnavailable(
                    "HelloAgents 或 MCP 协议依赖未安装，无法启动 4 Agent。"
                ) from exc
            simple_agent_cls = SimpleAgent
            hello_llm_cls = HelloAgentsLLM
        if self._llm is None:
            if hello_llm_cls is None:
                try:
                    from hello_agents import HelloAgentsLLM
                except ImportError as exc:
                    raise MultiAgentUnavailable("HelloAgentsLLM 依赖未安装。") from exc
                hello_llm_cls = HelloAgentsLLM
            self.llm = hello_llm_cls(
                model=getattr(self.settings, "llm_model", None) or os.getenv("LLM_MODEL_ID"),
                api_key=_secret_value(getattr(self.settings, "llm_api_key", None))
                or os.getenv("LLM_API_KEY"),
                base_url=getattr(self.settings, "llm_base_url", None) or os.getenv("LLM_BASE_URL"),
                provider="custom",
                temperature=0.1,
                max_tokens=int(getattr(self.settings, "llm_max_output_tokens", 2000)),
                timeout=max(
                    1,
                    int(float(getattr(self.settings, "llm_timeout_seconds", 20.0))),
                ),
            )
        else:
            self.llm = self._llm

        if self._provided_mcp_tool is not None:
            self.mcp_tool = self._provided_mcp_tool
            starter = getattr(self.mcp_tool, "start", None)
            if callable(starter):
                starter()
        else:
            amap_api_key = _secret_value(getattr(self.settings, "amap_api_key", None))
            if not amap_api_key:
                raise MultiAgentUnavailable("AMAP_API_KEY 未配置，无法启动高德 MCP。")
            if mcp_tool_cls is not None:
                self.mcp_tool = create_recording_mcp_tool(
                    mcp_tool_cls,
                    name="amap",
                    description="高德地图服务",
                    server_command=[sys.executable, "-m", "app.amap_mcp_server"],
                    env={"AMAP_MAPS_API_KEY": amap_api_key},
                    auto_expand=True,
                )
            else:
                configured_timeout = float(
                    getattr(
                        self.settings,
                        "tool_timeout_seconds",
                        self.agent_timeout_seconds,
                    )
                )
                self.mcp_tool = PersistentMCPTool(
                    name="amap",
                    description="高德地图服务",
                    server_command=[sys.executable, "-m", "app.amap_mcp_server"],
                    env={"AMAP_MAPS_API_KEY": amap_api_key},
                    auto_expand=True,
                    call_timeout=max(5.0, configured_timeout),
                    start_timeout=max(5.0, min(20.0, self.agent_timeout_seconds)),
                )
                self.mcp_tool.start()

        self.attraction_agent = simple_agent_cls(
            name="景点搜索专家",
            llm=self.llm,
            system_prompt=ATTRACTION_AGENT_PROMPT,
        )
        self.weather_agent = simple_agent_cls(
            name="天气查询专家",
            llm=self.llm,
            system_prompt=WEATHER_AGENT_PROMPT,
        )
        self.hotel_agent = simple_agent_cls(
            name="酒店推荐专家",
            llm=self.llm,
            system_prompt=HOTEL_AGENT_PROMPT,
        )
        self.planner_agent = simple_agent_cls(
            name="行程规划专家",
            llm=self.llm,
            system_prompt=PLANNER_AGENT_PROMPT,
        )
        with redirect_stdout(io.StringIO()):
            self.attraction_agent.add_tool(self.mcp_tool)
            self.weather_agent.add_tool(self.mcp_tool)
            self.hotel_agent.add_tool(self.mcp_tool)
        self.agents = {
            "attraction_search": self.attraction_agent,
            "weather_query": self.weather_agent,
            "hotel_recommendation": self.hotel_agent,
            "itinerary_planner": self.planner_agent,
        }

    async def run_research(self, brief: dict[str, Any]) -> ResearchContext:
        """Run the three specialist Agents concurrently over one shared MCP session."""

        await asyncio.to_thread(self._ensure_agents)
        request = normalize_request(brief)
        city = request["city"]
        keyword = attraction_search_keyword(request)
        attraction_query = (
            f"请使用amap_maps_text_search工具搜索{city}的{keyword}相关景点。\n"
            f"[TOOL_CALL:amap_maps_text_search:keywords={keyword},city={city}]"
        )
        weather_query = f"请查询{city}的天气信息"
        hotel_query = f"请搜索{city}的{request['accommodation']}酒店"

        started = time.perf_counter()
        attraction_run, weather_run, hotel_run = await asyncio.gather(
            self._run_agent_async(
                self.attraction_agent,
                role="attraction_search",
                agent_name="景点搜索专家",
                query=attraction_query,
            ),
            self._run_agent_async(
                self.weather_agent,
                role="weather_query",
                agent_name="天气查询专家",
                query=weather_query,
            ),
            self._run_agent_async(
                self.hotel_agent,
                role="hotel_recommendation",
                agent_name="酒店推荐专家",
                query=hotel_query,
            ),
        )
        attraction_payload = self._tool_result_or_direct(
            attraction_run,
            tool_name="maps_text_search",
            arguments={"keywords": keyword, "city": city},
        )
        attractions = self._normalize_pois(
            attraction_payload,
            city=city,
            role="attraction",
            must_visit=request["must_visit"],
            enrich=self.max_detail_enrichments > 0,
        )
        if not attractions:
            raise MultiAgentResponseError("景点搜索 Agent 未返回任何可用景点。")

        weather_payload = self._tool_result_or_direct(
            weather_run,
            tool_name="maps_weather",
            arguments={"city": city},
        )
        weather_forecasts = normalize_weather_payload(weather_payload)
        if not weather_forecasts:
            raise MultiAgentResponseError("天气查询 Agent 未返回可用天气预报。")

        hotel_payload = self._tool_result_or_direct(
            hotel_run,
            tool_name="maps_text_search",
            arguments={
                "keywords": accommodation_search_keyword(request["accommodation"]),
                "city": city,
            },
        )
        hotels = self._normalize_pois(
            hotel_payload,
            city=city,
            role="hotel",
            must_visit=[],
            enrich=self.max_detail_enrichments > 0,
        )
        if not hotels:
            raise MultiAgentResponseError("酒店推荐 Agent 未返回任何可用酒店。")

        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        return ResearchContext(
            request=request,
            attraction_run=attraction_run,
            weather_run=weather_run,
            hotel_run=hotel_run,
            attractions=attractions,
            weather_forecasts=weather_forecasts,
            hotels=hotels,
            elapsed_ms=elapsed_ms,
        )

    def run_research_sync(self, brief: dict[str, Any]) -> ResearchContext:
        """Compatibility wrapper for synchronous callers and deterministic tests."""

        return _run_coroutine_sync(self.run_research(brief))

    async def run_planner(
        self,
        brief: dict[str, Any],
        research_context: ResearchContext | dict[str, Any],
    ) -> PlannerResult:
        """Run the planning Agent over the three specialist results."""

        await asyncio.to_thread(self._ensure_agents)
        request = normalize_request(brief)
        context = research_context
        if isinstance(context, ResearchContext):
            context_dict = context.to_dict()
        else:
            context_dict = dict(research_context)
        attraction_run = context_dict.get("attraction_run") or {}
        weather_run = context_dict.get("weather_run") or {}
        hotel_run = context_dict.get("hotel_run") or {}
        attraction_text = _planner_context_text(
            str(attraction_run.get("response") or ""),
            "结构化景点数据",
            context_dict.get("attractions"),
        )
        weather_text = _planner_context_text(
            str(weather_run.get("response") or ""),
            "结构化天气数据",
            context_dict.get("weather_forecasts"),
        )
        hotel_text = _planner_context_text(
            str(hotel_run.get("response") or ""),
            "结构化酒店数据",
            context_dict.get("hotels"),
        )
        planner_query = build_planner_query(
            request,
            attractions=attraction_text,
            weather=weather_text,
            hotels=hotel_text,
        )
        run = await self._run_agent_async(
            self.planner_agent,
            role="itinerary_planner",
            agent_name="行程规划专家",
            query=planner_query,
        )
        plan = extract_json_object(run.response)
        raw_days = plan.get("days")
        if not isinstance(raw_days, list) or not raw_days:
            raise MultiAgentResponseError("规划 Agent 返回的 days 为空。")
        daily_attractions: list[dict[str, Any]] = []
        for index, raw_day in enumerate(raw_days):
            if not isinstance(raw_day, dict):
                raise MultiAgentResponseError("规划 Agent 返回了无效的日行程。")
            fallback_date = request["dates"][index] if index < len(request["dates"]) else ""
            attractions = raw_day.get("attractions")
            if not isinstance(attractions, list):
                attractions = []
            names = [
                str(item.get("name") or "").strip()
                for item in attractions
                if isinstance(item, dict) and str(item.get("name") or "").strip()
            ]
            daily_attractions.append(
                {
                    "date": str(raw_day.get("date") or fallback_date),
                    "day_index": raw_day.get("day_index", index),
                    "attraction_names": names,
                    "attractions": copy.deepcopy(attractions),
                    "meals": copy.deepcopy(raw_day.get("meals") or []),
                    "hotel": copy.deepcopy(raw_day.get("hotel")),
                    "description": str(raw_day.get("description") or ""),
                    "transportation": str(raw_day.get("transportation") or ""),
                    "accommodation": str(raw_day.get("accommodation") or ""),
                }
            )
        if not any(day["attraction_names"] for day in daily_attractions):
            raise MultiAgentResponseError("规划 Agent 未给出任何景点名称。")
        overall_suggestions = compose_overall_suggestions(plan)
        return PlannerResult(
            raw_response=run.response,
            plan=plan,
            daily_attractions=daily_attractions,
            overall_suggestions=overall_suggestions,
            elapsed_ms=run.elapsed_ms,
        )

    def run_planner_sync(
        self,
        brief: dict[str, Any],
        research_context: ResearchContext | dict[str, Any],
    ) -> PlannerResult:
        """Compatibility wrapper for synchronous callers and deterministic tests."""

        return _run_coroutine_sync(self.run_planner(brief, research_context))

    def _run_agent(
        self,
        agent: _AgentLike | None,
        *,
        role: str,
        agent_name: str,
        query: str,
    ) -> AgentRun:
        if agent is None:
            raise MultiAgentUnavailable(f"{agent_name} 尚未初始化。")
        before_count = len(getattr(self.mcp_tool, "records", []))
        use_capture = self.mcp_tool is not None and callable(
            getattr(self.mcp_tool, "start_capture", None)
        )
        started = time.perf_counter()
        calls: list[MCPCall] = []
        response: Any = ""
        if use_capture:
            self.mcp_tool.start_capture()
        try:
            response = agent.run(query)
        except Exception as exc:  # noqa: BLE001 - sanitize provider errors
            raise MultiAgentError(f"{agent_name} 执行失败（{type(exc).__name__}）。") from None
        finally:
            if use_capture:
                calls = list(self.mcp_tool.finish_capture())
            else:
                calls = list(getattr(self.mcp_tool, "records", []))[before_count:]
            _clear_agent_history(agent)
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        return AgentRun(
            role=role,
            agent_name=agent_name,
            query=query,
            response=response if isinstance(response, str) else str(response),
            calls=list(calls),
            elapsed_ms=elapsed_ms,
        )

    async def _run_agent_async(
        self,
        agent: _AgentLike | None,
        *,
        role: str,
        agent_name: str,
        query: str,
    ) -> AgentRun:
        if agent is None:
            raise MultiAgentUnavailable(f"{agent_name} 尚未初始化。")
        started = time.perf_counter()
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(
                    self._run_agent,
                    agent,
                    role=role,
                    agent_name=agent_name,
                    query=query,
                ),
                timeout=self.agent_timeout_seconds,
            )
        except TimeoutError as exc:
            raise MultiAgentTimeout(f"{agent_name} 执行超时。") from exc
        except MultiAgentError:
            raise
        except Exception as exc:  # noqa: BLE001 - sanitize provider errors
            raise MultiAgentError(f"{agent_name} 执行失败（{type(exc).__name__}）。") from None
        result.elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        return result

    def _tool_result_or_direct(
        self,
        run: AgentRun,
        *,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> Any:
        for call in reversed(run.calls):
            if call.tool_name == tool_name and call.success and call.parsed_result is not None:
                return call.parsed_result
        if self.mcp_tool is None:
            raise MultiAgentResponseError(f"{run.agent_name} 没有可用 MCP 工具。")
        before_count = len(getattr(self.mcp_tool, "records", []))
        try:
            self.mcp_tool.run(
                {
                    "action": "call_tool",
                    "tool_name": tool_name,
                    "arguments": arguments,
                }
            )
        except Exception as exc:  # noqa: BLE001 - normalize into clear error
            raise MultiAgentError(
                f"{run.agent_name} 的 MCP 工具 {tool_name} 调用失败（{type(exc).__name__}）。"
            ) from None
        calls = list(getattr(self.mcp_tool, "records", []))[before_count:]
        run.calls.extend(calls)
        for call in reversed(calls):
            if call.tool_name == tool_name and call.parsed_result is not None:
                return call.parsed_result
        if calls and calls[-1].error:
            raise MultiAgentError(
                f"{run.agent_name} 的 MCP 工具 {tool_name} 返回错误：{calls[-1].error}"
            )
        raise MultiAgentResponseError(
            f"{run.agent_name} 的 MCP 工具 {tool_name} 未返回 JSON 数据。"
        )

    def _normalize_pois(
        self,
        payload: Any,
        *,
        city: str,
        role: str,
        must_visit: list[str],
        enrich: bool,
    ) -> list[dict[str, Any]]:
        raw_pois = payload.get("pois") if isinstance(payload, dict) else None
        if not isinstance(raw_pois, list):
            return []
        results: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw in raw_pois:
            if not isinstance(raw, dict):
                continue
            name = str(raw.get("name") or "").strip()
            if not name or name.casefold() in seen:
                continue
            seen.add(name.casefold())
            poi_id = str(raw.get("id") or raw.get("place_id") or "").strip()
            item = _normalize_poi(
                raw,
                city=city,
                role=role,
                must_visit=must_visit,
            )
            if enrich and poi_id and len(results) < self.max_detail_enrichments:
                detail = self._fetch_detail(poi_id)
                if detail:
                    item = _normalize_poi(
                        {**raw, **detail},
                        city=city,
                        role=role,
                        must_visit=must_visit,
                    )
            results.append(item)
        return results

    def _fetch_detail(self, poi_id: str) -> dict[str, Any] | None:
        if self.mcp_tool is None:
            return None
        before_count = len(getattr(self.mcp_tool, "records", []))
        try:
            self.mcp_tool.run(
                {
                    "action": "call_tool",
                    "tool_name": "maps_search_detail",
                    "arguments": {"id": poi_id},
                }
            )
        except Exception:  # noqa: BLE001 - enrichment is best effort
            return None
        calls = list(getattr(self.mcp_tool, "records", []))[before_count:]
        for call in reversed(calls):
            if (
                call.tool_name == "maps_search_detail"
                and call.success
                and isinstance(call.parsed_result, dict)
                and not call.parsed_result.get("error")
            ):
                return call.parsed_result
        return None

    def close(self) -> None:
        """Stop the shared MCP client/thread owned by this planner."""

        closer = getattr(self.mcp_tool, "close", None)
        if callable(closer):
            closer()


def normalize_request(brief: dict[str, Any]) -> dict[str, Any]:
    city = str(
        brief.get("destination")
        or brief.get("city")
        or _first_destination_name(brief.get("destinations"))
        or ""
    ).strip()
    if not city:
        raise MultiAgentResponseError("旅行简报缺少目的地城市。")
    preferences = [
        str(item).strip() for item in brief.get("preferences") or [] if str(item).strip()
    ]
    must_visit = [
        str(item.get("name") if isinstance(item, dict) else item).strip()
        for item in brief.get("must_visit") or []
        if str(item.get("name") if isinstance(item, dict) else item).strip()
    ]
    dates = [str(item) for item in brief.get("dates") or [] if str(item).strip()]
    start_date = str(brief.get("start_date") or (dates[0] if dates else "")).strip()
    end_date = str(brief.get("end_date") or (dates[-1] if dates else start_date)).strip()
    if not dates and start_date and end_date:
        dates = _date_range(start_date, end_date)
    accommodation = str(brief.get("accommodation") or "交通便利的酒店").strip()
    transport_modes = brief.get("transport_modes") or brief.get("transport") or []
    if isinstance(transport_modes, str):
        transport_modes = [transport_modes]
    free_text_parts = [
        str(brief.get("natural_language") or "").strip(),
        *[str(item).strip() for item in brief.get("hard_constraints") or []],
    ]
    if must_visit:
        free_text_parts.append(f"必去：{'、'.join(must_visit)}")
    avoid = [str(item).strip() for item in brief.get("avoid") or [] if str(item).strip()]
    if avoid:
        free_text_parts.append(f"避开：{'、'.join(avoid)}")
    return {
        "city": city,
        "origin": str(brief.get("origin") or "").strip(),
        "start_date": start_date,
        "end_date": end_date,
        "dates": dates,
        "travel_days": len(dates) or int(brief.get("days") or 1),
        "pace": str(brief.get("pace") or "balanced").strip(),
        "transportation": "、".join(str(item) for item in transport_modes) or "公共交通",
        "accommodation": accommodation,
        "preferences": preferences,
        "must_visit": must_visit,
        "free_text_input": "；".join(item for item in free_text_parts if item),
        "travelers": int(brief.get("travelers") or brief.get("traveler_count") or 1),
        "budget_total": brief.get("budget_total"),
        "dietary": [str(item).strip() for item in brief.get("dietary") or [] if str(item).strip()],
    }


def attraction_search_keyword(request: dict[str, Any]) -> str:
    """Choose a POI lookup keyword without treating mood/preferences as places."""

    must_visit = [
        str(item).strip() for item in request.get("must_visit") or [] if str(item).strip()
    ]
    if must_visit:
        return must_visit[0].split("（", 1)[0].split("(", 1)[0][:24]
    preference_text = " ".join(str(item) for item in request.get("preferences") or [])
    keyword_map = (
        (("博物馆", "美术馆", "展馆"), "博物馆"),
        (("历史", "文化", "古迹", "古建"), "历史文化"),
        (("公园", "自然", "徒步", "风景"), "公园"),
        (("亲子", "带娃", "孩子"), "亲子景点"),
        (("夜景", "夜游"), "夜景"),
    )
    for needles, keyword in keyword_map:
        if any(needle in preference_text for needle in needles):
            return keyword
    return "景点"


def compose_overall_suggestions(plan: dict[str, Any]) -> str:
    """Combine both the terse legacy response and the richer planning fields."""

    sections: list[str] = []
    base = str(plan.get("overall_suggestions") or "").strip()
    if base:
        sections.append(base)
    extra = (
        ("trip_overview", "【行程策略】"),
        ("transport_advice", "【往返交通】"),
        ("budget_advice", "【预算说明】"),
        ("key_tips", "【关键提醒】"),
    )
    for schema_field, heading in extra:
        value = plan.get(schema_field)
        if isinstance(value, list):
            text = "\n".join(f"- {str(item).strip()}" for item in value if str(item).strip())
        else:
            text = str(value or "").strip()
        if text and text not in base:
            sections.append(f"{heading}\n{text}")
    return "\n\n".join(sections)[:6000]


def build_planner_query(
    request: dict[str, Any],
    *,
    attractions: str,
    weather: str,
    hotels: str,
) -> str:
    query = f"""请根据以下信息生成{request["city"]}的{request["travel_days"]}天旅行计划:

**基本信息:**
- 出发地: {request.get("origin") or "未明确，请给出交通方式通用建议"}
- 城市: {request["city"]}
- 日期: {request["start_date"]} 至 {request["end_date"]}
- 天数: {request["travel_days"]}天
- 人数: {request["travelers"]}人
- 总预算: {request["budget_total"] if request.get("budget_total") not in (None, "") else "未明确"}
- 节奏: {request["pace"]}
- 交通方式: {request["transportation"]}
- 住宿: {request["accommodation"]}
- 偏好: {", ".join(request["preferences"]) if request["preferences"] else "无"}
- 饮食/禁忌: {", ".join(request.get("dietary") or []) or "无"}

**景点信息:**
{attractions}

**天气信息:**
{weather}

**酒店信息:**
{hotels}

**要求:**
1. 每天安排2-3个来自景点信息的真实景点，不能把偏好或节奏词当景点名
2. 每天必须包含早中晚三餐
3. 每天推荐一个具体的酒店(从酒店信息中选择)
4. 考虑景点之间的距离、游览时长和交通方式
5. 返回完整的JSON格式数据
6. 景点的经纬度坐标要真实准确；未知价格明确写“待核实”
7. 每天描述要具体，包含上午、午餐、下午、晚餐与晚上的节奏
8. overall_suggestions 写足量、可执行的长建议，包含交通、预算、预约、天气穿衣和避坑
"""
    if request.get("free_text_input"):
        query += f"\n**额外要求:** {request['free_text_input']}"
    return query


def _planner_context_text(
    raw_response: str,
    label: str,
    structured: Any,
) -> str:
    if not structured:
        return raw_response
    serialized = json.dumps(structured, ensure_ascii=False, separators=(",", ":"))
    prefix = raw_response.strip()
    return f"{prefix}\n{label}: {serialized}" if prefix else f"{label}: {serialized}"


def normalize_weather_payload(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        raw_forecasts = payload
    elif isinstance(payload, dict):
        raw_forecasts = payload.get("forecasts") or payload.get("casts") or []
    else:
        raw_forecasts = []
    if not isinstance(raw_forecasts, list):
        return []
    forecasts: list[dict[str, Any]] = []
    for raw in raw_forecasts:
        if not isinstance(raw, dict):
            continue
        date_value = str(raw.get("date") or "").strip()
        if not date_value:
            continue
        forecasts.append(
            {
                "date": date_value,
                "day_weather": str(raw.get("dayweather") or raw.get("day_weather") or ""),
                "night_weather": str(raw.get("nightweather") or raw.get("night_weather") or ""),
                "day_temp": _temperature(raw.get("daytemp") or raw.get("day_temp")),
                "night_temp": _temperature(raw.get("nighttemp") or raw.get("night_temp")),
                "wind_direction": str(raw.get("daywind") or raw.get("wind_direction") or ""),
                "wind_power": str(raw.get("daypower") or raw.get("wind_power") or ""),
            }
        )
    return forecasts


def accommodation_search_keyword(accommodation: str) -> str:
    cleaned = str(accommodation or "").strip()
    if not cleaned:
        return "酒店"
    if any(token in cleaned for token in ("酒店", "宾馆", "民宿", "旅馆", "青旅")):
        return cleaned
    return f"{cleaned} 酒店"


def _normalize_poi(
    raw: dict[str, Any],
    *,
    city: str,
    role: str,
    must_visit: list[str],
) -> dict[str, Any]:
    name = str(raw.get("name") or "").strip()
    poi_id = str(raw.get("id") or raw.get("place_id") or "").strip() or None
    location = _coordinates(raw.get("location") or raw.get("coordinates"))
    address = str(raw.get("address") or "").strip() or None
    area = str(raw.get("business_area") or raw.get("adname") or raw.get("area") or "").strip()
    category = str(raw.get("type") or raw.get("typecode") or role).strip()
    price = _number(raw.get("cost") or raw.get("price"))
    if price is not None and price <= 0:
        # AMap commonly uses 0/blank to mean "not provided"; never turn that
        # into a verified free ticket or room.
        price = None
    opening_hours = raw.get("business_hours") or raw.get("opentime")
    if isinstance(opening_hours, list):
        opening_hours = "；".join(str(item) for item in opening_hours if str(item).strip())
    return {
        "name": name,
        "place_id": poi_id,
        "address": address,
        "city": city,
        "area": area,
        "category": category,
        "role": role,
        "duration_minutes": 90 if role == "attraction" else 0,
        "opening_hours": str(opening_hours).strip() if opening_hours else None,
        "price": price,
        "price_status": "known" if price is not None else "unknown",
        "currency": "CNY" if price is not None else None,
        "rating": _number(raw.get("rating")),
        "coordinates": list(location) if location is not None else None,
        "provider": "amap_mcp",
        "status": "sourced",
        "must_visit": name in must_visit,
    }


def _coordinates(value: Any) -> tuple[float, float] | None:
    if isinstance(value, dict):
        longitude = _number(value.get("longitude") or value.get("lng"))
        latitude = _number(value.get("latitude") or value.get("lat"))
        if longitude is not None and latitude is not None:
            return longitude, latitude
        return None
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        longitude = _number(value[0])
        latitude = _number(value[1])
        if longitude is not None and latitude is not None:
            return longitude, latitude
        return None
    if isinstance(value, str) and "," in value:
        left, right = value.split(",", 1)
        longitude = _number(left)
        latitude = _number(right)
        if longitude is not None and latitude is not None:
            return longitude, latitude
    return None


def _number(value: Any) -> float | int | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    return int(numeric) if numeric.is_integer() else numeric


def _temperature(value: Any) -> int | str:
    if value is None:
        return 0
    if isinstance(value, str):
        cleaned = value.replace("°C", "").replace("℃", "").replace("°", "").strip()
        number = _number(cleaned)
        return int(number) if number is not None else 0
    number = _number(value)
    return int(number) if number is not None else 0


def _extract_error_message(parsed: Any) -> str | None:
    if isinstance(parsed, dict) and parsed.get("error"):
        text = str(parsed["error"])
        return text[:240]
    return None


def _secret_value(value: Any) -> str:
    if value is None:
        return ""
    getter = getattr(value, "get_secret_value", None)
    if callable(getter):
        return str(getter())
    return str(value)


def _first_destination_name(value: Any) -> str:
    if isinstance(value, list) and value:
        first = value[0]
        if isinstance(first, dict):
            return str(first.get("name") or "")
        return str(first)
    if isinstance(value, dict):
        return str(value.get("name") or "")
    return ""


def _date_range(start_date: str, end_date: str) -> list[str]:
    from datetime import date, timedelta

    try:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
    except ValueError:
        return [start_date] if start_date else []
    if end < start:
        return [start_date]
    return [
        (start + timedelta(days=offset)).isoformat() for offset in range((end - start).days + 1)
    ]


def _clear_agent_history(agent: Any) -> None:
    history = getattr(agent, "_history", None)
    if isinstance(history, list):
        history.clear()


def _run_coroutine_sync(coroutine: Any) -> Any:
    """Run a coroutine from synchronous code, even if a loop already exists."""

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    outcome: dict[str, Any] = {}

    def runner() -> None:
        try:
            outcome["result"] = asyncio.run(coroutine)
        except BaseException as exc:  # noqa: BLE001 - re-raised in caller thread
            outcome["error"] = exc

    thread = threading.Thread(target=runner, name="multi-agent-sync-bridge")
    thread.start()
    thread.join()
    if "error" in outcome:
        raise outcome["error"]
    return outcome.get("result")


def create_multi_agent_planner(settings: Any) -> MultiAgentTripPlanner:
    """Factory used by the FastAPI task runtime."""

    return MultiAgentTripPlanner(settings)
