# 旅行规划agent API Key 与运行配置

> 版本：v1.3.0（配置模板）｜日期：2026-12-27
> 原则：供应商密钥只配置在服务端；Android APK 不内置模型、地图、Unsplash 或管理端密钥。

## 1. 运行模式

### Demo 模式

默认 `APP_MODE=demo`，不需要任何外部 Key：

- 使用本地确定性规则和演示数据；
- 不调用真实 LLM、高德或 Open-Meteo；
- 不调用真实 LLM、高德 MCP、Open-Meteo 或 Unsplash；
- 包含已移除 RAG/知识库能力的删除迁移，不提供检索接口。

### Live 模式

在项目根目录复制 `.env.example` 为 `.env`：

```dotenv
APP_MODE=live

LLM_PROVIDER=openai_compatible
LLM_BASE_URL=https://<provider>/v1
LLM_API_KEY=<your-llm-api-key>
LLM_MODEL=<your-model-name>

MAP_PROVIDER=amap
AMAP_API_KEY=<your-amap-web-service-key>

WEATHER_PROVIDER=open_meteo
OPEN_METEO_BASE_URL=https://api.open-meteo.com/v1

MULTI_AGENT_ENABLED=true
MULTI_AGENT_TIMEOUT_SECONDS=45

# 可选：不配置时仍可规划，仅不显示 Unsplash 景点图片
UNSPLASH_ACCESS_KEY=<your-unsplash-access-key>
UNSPLASH_BASE_URL=https://api.unsplash.com
UNSPLASH_TIMEOUT_SECONDS=8
```

## 2. 服务与变量

| 服务 | 环境变量 | 用途 | 是否必需 |
| --- | --- | --- | --- |
| OpenAI-compatible LLM | `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL` | 在结构化候选内做每日编排与有限修复 | Live 必需 |
| 高德地图 Web 服务 | `AMAP_API_KEY` | POI 搜索与路线计算 | Live 必需 |
| Open-Meteo | `WEATHER_PROVIDER=open_meteo`、`OPEN_METEO_BASE_URL` | 天气查询；无需 Key | Live 必需 |
| HelloAgents 四 Agent | `MULTI_AGENT_ENABLED=true`、`MULTI_AGENT_TIMEOUT_SECONDS` | 景点、天气、酒店、行程规划四个专家；前三个共享高德 MCP | Live 推荐开启；失败自动回退 |
| Unsplash | `UNSPLASH_ACCESS_KEY`、`UNSPLASH_BASE_URL`、`UNSPLASH_TIMEOUT_SECONDS` | 获取景点实拍图 URL、缩略图、摄影师与来源页 | 可选；仅需 Access Key |

关键限制：

- `LLM_TIMEOUT_SECONDS=20`
- `LLM_MAX_CALLS_PER_TASK=8`：三个工具 Agent 的选择/总结调用加 PlannerAgent 编排调用
- `LLM_MAX_OUTPUT_TOKENS=2000`
- `LLM_MAX_TOTAL_TOKENS_PER_TASK=24000`
- `MAX_TOOL_CALLS=24`：覆盖高德 MCP 检索、POI 详情补全、路线和最多 8 张 Unsplash 查询
- `MULTI_AGENT_TIMEOUT_SECONDS=45`
- `WORKER_TASK_TIMEOUT_SECONDS=180`
- `TOOL_CONCURRENCY=3`
- `TOOL_TIMEOUT_SECONDS=8`
- `TOOL_CACHE_TTL_SECONDS=900`

四 Agent 的协作结构为：`AttractionSearchAgent`、`WeatherQueryAgent`、`HotelAgent` 并发检索，完成后由 `PlannerAgent` 整合。前三个 Agent 共享 `app.amap_mcp_server` 的 MCP stdio 服务，工具自动展开为 `amap_maps_text_search`、`amap_maps_weather`、`amap_maps_search_detail` 等；MCP Server 代码随后端镜像固定发布，不在运行时通过 `uvx` 下载最新版。v1.3.0 默认单次模型输出上限为 4000 token、单任务总上限 24000 token，景点检索词不会采用“慢节奏/美食”等偏好词。

Agent/MCP 依赖固定为 `hello-agents==0.2.9`、`fastmcp==2.14.7`、`mcp==1.30.0`、`huggingface_hub==0.36.2`。任何 Agent、MCP 或规划 JSON 失败都会回退现有受约束 Provider，不生成虚构景点、天气或价格。

## 3. 数据库与部署

开发环境默认使用 SQLite，生产环境使用 PostgreSQL。

生产密钥包括：

- `POSTGRES_PASSWORD`
- `LLM_API_KEY`
- `AMAP_API_KEY`
- `UNSPLASH_ACCESS_KEY`（启用图片时）

密钥不得进入 Android、Git、日志、截图或文档。完整模板见
[`.env.example`](../.env.example)，生产模板见
[`deploy/production.env.example`](../deploy/production.env.example)。

## 4. Android 配置

- Debug 默认地址：`http://10.0.2.2:8000/api/v1`
- Release：构建时注入 HTTPS 服务地址
- 用户安装正式 APK 后无需配置 API Key

## 5. 健康检查

```bash
curl http://127.0.0.1:8000/api/v1/health
curl http://127.0.0.1:8000/api/v1/ready
```

- Demo：`200`、`mode=demo`、`degraded=true`
- Live 缺少必需配置：`503 PROVIDER_UNAVAILABLE`
- `/ready` 额外展示 `multi_agent` 与 `photos` 的非阻断状态；Unsplash 未配置不影响 Live 就绪
- 运行时 Provider 调用失败：按任务显式标记降级

轮换 Key 后重启服务并重新检查 `/ready`，无需重新构建 APK。
