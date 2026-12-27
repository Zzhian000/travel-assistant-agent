# Travel Assistant Agent

旅行规划 Agent 的完整工程实现，包含 Android 客户端、FastAPI/LangGraph 后端、HelloAgents 四 Agent 编排、高德 MCP、Unsplash 景点图片、部署脚本和自动化测试。产品只做 Android APK，不维护独立 Web 前端。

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
                    ├─ AttractionSearchAgent / WeatherQueryAgent / HotelAgent
                    │    └─ 共享 amap_mcp_server（MCP stdio）
                    ├─ PlannerAgent：整合景点、天气、酒店与用户约束
                    ├─ 高德 POI / 路线、Open-Meteo 备用天气
                    ├─ 自动偏好记忆：写入并可被下一次规划召回
                    ├─ Unsplash 景点图片（可选，展示署名）
                    ├─ 确定性预算
                    └─ 确定性校验、有限修复与失败回退
```

## 工程目录

```text
travel-assistant-agent/
├─ android/          Android 客户端与单元测试
├─ backend/          FastAPI、LangGraph、Provider、任务与测试
├─ deploy/           HTTPS、备份、恢复、监控与回滚脚本
├─ docs/             配置、部署、隐私和 API 合同
├─ migrations/       PostgreSQL 迁移
├─ docker-compose*.yml
└─ .env.example      环境变量模板
```

## 快速开始

### 开发者无 Key 测试后端

需要 Python 3.12 或兼容版本。

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.lock
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Windows 激活虚拟环境时使用 `.venv\Scripts\activate`。该命令仅用于开发者接口测试，不调用真实模型、地图或天气服务；Android APK 不提供本地演示模式，始终连接在线后端。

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

- `APP_MODE=demo`：仅供后端自动化测试和开发调试，不作为 Android 产品能力。
- `APP_MODE=live`：APK 唯一运行方式；配置 LLM 与高德后启用 4 Agent/MCP，异常自动回退现有 Provider。
- Android 首页无行程时只显示“请开始您的旅行”；有历史后显示最近行程、继续安排和行程安排库，不提供设置/记忆页或底部导航。
- 长期记忆由客户端自动开启并锁定；后端从旅行简报和已确认调整中提炼偏好，下一次规划自动召回。
- `UNSPLASH_ACCESS_KEY` 为可选图片能力；未配置不影响规划，配置后后端返回图片 URL 与署名，Android 使用 Coil 展示。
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
- [匿名长期记忆架构](docs/architecture/memory.md)
- [契约摘要](docs/contracts/contract-summary.md)
- [Android 客户端](android/README.md)
- [后端说明](backend/README.md)

第三方资料与数据许可见仓库根目录 `DATA_LICENSES.md` 与 [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)。
