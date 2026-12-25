# Backend

基于 FastAPI 与 LangGraph 的旅行规划后端，负责匿名认证、任务调度、行程规划、SSE、版本化编辑、长期记忆、本地知识检索和证据管理。

## 核心流程

1. 接收表单或自然语言需求并组装上下文。
2. 从高德、Open-Meteo 和本地 BM25 知识库获取证据。
3. 使用 LLM 做受约束选择，不可用时回退到确定性规划器并标记降级。
4. 校验路线、预算、日期和引用。
5. 将行程版本、证据、任务事件和记忆持久化。
6. 编辑请求先生成提案和 Diff，用户确认后才创建新版本。

## 本地运行

需要 Python 3.12。

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.lock
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Windows 激活命令为 `.venv\Scripts\activate`。默认使用内存依赖之外的本地 SQLite Demo 配置，不需要任何 Key。

健康检查：

```bash
curl http://127.0.0.1:8000/api/v1/health
curl http://127.0.0.1:8000/api/v1/ready
```

## 真实模式

在项目根目录复制 `.env.example` 为 `.env`，按照
[API_KEY_AND_CONFIGURATION.md](../docs/API_KEYS_AND_CONFIGURATION.md) 配置：

- `LLM_PROVIDER=openai_compatible`
- `MAP_PROVIDER=amap` 与高德 Web 服务 Key
- `WEATHER_PROVIDER=open_meteo`
- `RAG_PROVIDER=local`
- `APP_MODE=live`

本地全国知识库：

```bash
python scripts/import_local_kb.py
```

## API

- OpenAPI 3.1 合同：[api-v1.yaml](../docs/contracts/api-v1.yaml)
- 服务启动后可通过 `/docs` 查看交互式文档。
- 主要能力：匿名认证、行程规划、任务/SSE、编辑提案、版本恢复、长期记忆与 RAG 检索。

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
- 静态知识不冒充实时天气、开放时间、票价或库存。
- Provider 响应失败时明确记录降级，不伪造成功结果。
- 模型、地图、数据库和 RAG 管理密钥只保存在服务端。
