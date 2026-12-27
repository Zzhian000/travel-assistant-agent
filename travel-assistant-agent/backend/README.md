# Backend

基于 FastAPI 与 LangGraph 的旅行规划后端，负责匿名认证、任务调度、行程规划、SSE、版本化编辑、长期记忆和证据管理。

## 核心流程

1. 接收表单或自然语言需求并组装上下文。
2. Live 且启用 `MULTI_AGENT_ENABLED` 时，景点搜索、天气查询、酒店推荐三个 HelloAgents `SimpleAgent` 并发检索并共享本地固定版 `amap_mcp_server`；景点关键词优先必去项或内容类型，不会把“慢节奏/美食”等偏好当景点名。
3. 将 MCP 返回的 POI、天气和酒店结果规范化并写入证据池；LLM、Agent 或 MCP 任一步失败时回退现有高德/Open-Meteo Provider 与确定性规划器。
4. PlannerAgent 输出行前策略、交通、每日餐食/住宿/天气和建议；后端将详情写入每日摘要与时间线说明，并尽量保证每天 3 个候选景点。
5. 配置 `UNSPLASH_ACCESS_KEY` 时，为已选景点补充 Unsplash 图片 URL、缩略图、摄影师和来源链接；同一行程避免重复图片。
6. 校验路线、预算、日期和引用。
7. 将行程版本、证据、任务事件和记忆持久化；首次成功规划与已确认调整自动写入 `travel_preferences`，下一次上下文构建自动召回。
8. 编辑请求先生成提案和 Diff，用户确认后才创建新版本。

## 本地运行

需要 Python 3.12。

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.lock
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Windows 激活命令为 `.venv\Scripts\activate`。该本地 SQLite 配置仅用于后端开发测试；Android APK 固定在线运行，不暴露本地 Demo。

健康检查：

```bash
curl http://127.0.0.1:8000/api/v1/health
curl http://127.0.0.1:8000/api/v1/ready
```

## 真实模式

在项目根目录复制 `.env.example` 为 `.env`，按照
[API_KEYS_AND_CONFIGURATION.md](../docs/API_KEYS_AND_CONFIGURATION.md) 配置：

- `LLM_PROVIDER=openai_compatible`
- `MAP_PROVIDER=amap` 与高德 Web 服务 Key
- `WEATHER_PROVIDER=open_meteo`
- `APP_MODE=live`
- `MULTI_AGENT_ENABLED=true`
- `UNSPLASH_ACCESS_KEY=<可选，留空则关闭景点图片>`

四 Agent 运行依赖固定为 `hello-agents==0.2.9`、`fastmcp==2.14.7`、`mcp==1.30.0`；高德 MCP 服务代码固定在 `app/amap_mcp_server/`，运行时不使用未固定版本的 `uvx` 动态拉取。

## API

- OpenAPI 3.1 合同：[api-v1.yaml](../docs/contracts/api-v1.yaml)
- 服务启动后可通过 `/docs` 查看交互式文档。
- 主要能力：匿名认证、四 Agent + MCP 行程规划、Unsplash 景点图片元数据、任务/SSE、编辑提案、版本恢复与长期记忆。

## 测试

```bash
python -m pytest
python -m ruff check app tests scripts
python scripts/export_openapi.py --check
```

本地与远端 Live 验证脚本位于 `scripts/smoke.py`、`scripts/live_smoke.py` 和
`scripts/remote_live_smoke.py`。

## 数据库与部署

开发环境默认使用 SQLite；生产环境使用 PostgreSQL 16、API 和独立 Worker。数据库迁移位于
[`migrations/`](../migrations/README.md)，部署与恢复步骤见
[DEPLOYMENT_RUNBOOK.md](../docs/DEPLOYMENT_RUNBOOK.md)。

## 边界

- 不代订、不支付、不购买票务。
- 演示数据与估算结果不冒充实时天气、开放时间、票价或库存。
- Provider 响应失败时明确记录降级，不伪造成功结果。
- 模型、地图、Unsplash 和数据库密钥只保存在服务端。
