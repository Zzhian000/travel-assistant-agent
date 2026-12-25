# Travel Assistant Agent

旅行规划 Agent 的完整工程实现，包含 Android 客户端、FastAPI/LangGraph 后端、本地全国旅游知识库、部署脚本和自动化测试。

> 只安装和使用 APK 的用户可直接查看根目录 [README](../README.md)，无需运行本目录中的开发命令。

## 架构

```text
Android (Jetpack Compose)
        │ REST + SSE
        ▼
FastAPI API ─────────────┐
        │                │
        ▼                ▼
   PostgreSQL       独立 Worker
        │                │
        └────── LangGraph Agent
                    ├─ Plan-and-Execute 首次规划
                    ├─ ReAct 局部调整与有限修复
                    ├─ 高德 POI / 路线
                    ├─ Open-Meteo 天气
                    ├─ 本地 BM25 全国知识库
                    ├─ 确定性预算
                    └─ OpenAI-compatible LLM
```

## 工程目录

```text
travel-assistant-agent/
├─ android/          Android 客户端与单元测试
├─ backend/          FastAPI、LangGraph、Provider、任务与测试
├─ knowledge/        获批的全国旅游知识库快照
├─ deploy/           HTTPS、备份、恢复、监控与回滚脚本
├─ docs/             配置、部署、隐私和 API 合同
├─ migrations/       PostgreSQL 迁移
├─ docker-compose*.yml
└─ .env.example      环境变量模板
```

## 快速开始

### 零 Key 启动后端

需要 Python 3.12 或兼容版本。

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.lock
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Windows 激活虚拟环境时使用 `.venv\Scripts\activate`。默认 `APP_MODE=demo`，不调用真实模型、地图或天气服务。

导入全国知识库：

```bash
cd backend
python scripts/import_local_kb.py
```

### Docker Compose

```bash
cp .env.example .env
docker compose up --build
```

默认启动 API 与独立 Worker。生产部署、PostgreSQL、TLS、备份和回滚见
[DEPLOYMENT_RUNBOOK.md](docs/DEPLOYMENT_RUNBOOK.md)。

### 构建 Android

```bash
cd android
./gradlew testDebugUnitTest lintDebug assembleDebug
```

Windows 使用 `gradlew.bat`。Release 构建需要仓库外的签名配置与 HTTPS 服务地址，脚本位于
`android/scripts/build-release.ps1`。

## 运行模式

- `APP_MODE=demo`：本地 SQLite、演示数据和确定性规划，可离线运行。
- `APP_MODE=live`：使用真实 LLM、高德和 Open-Meteo；本地 BM25 不依赖 RAGFlow。
- 外部 Provider 失败时响应会保留状态、来源和降级标记，不用演示数据冒充实时结果。

第三方密钥只配置在服务端，不进入 Android APK。变量说明见
[API_KEYS_AND_CONFIGURATION.md](docs/API_KEYS_AND_CONFIGURATION.md)。

## 验证

```bash
cd backend
python -m pytest
python -m ruff check app tests scripts
python scripts/export_openapi.py --check

cd ../android
./gradlew testDebugUnitTest lintDebug
```

后端提供 `scripts/smoke.py`、`scripts/live_smoke.py` 与 `scripts/remote_live_smoke.py`，用于本地演示和远端 Live 验证。

## 文档

- [API Key 与运行配置](docs/API_KEYS_AND_CONFIGURATION.md)
- [生产部署与运维](docs/DEPLOYMENT_RUNBOOK.md)
- [隐私说明](docs/PRIVACY.md)
- [OpenAPI 3.1 合同](docs/contracts/api-v1.yaml)
- [上线架构](docs/architecture/launch-v1.md)
- [匿名长期记忆与 RAG 架构](docs/architecture/memory-and-rag.md)
- [契约摘要](docs/contracts/contract-summary.md)
- [Android 客户端](android/README.md)
- [后端说明](backend/README.md)
- [全国旅游知识库](knowledge/national/README.md)

第三方资料与数据许可见仓库根目录 `DATA_LICENSES.md`。
