# 旅游规划 Agent

> 状态（2026-12-25 更新）：**Demo 完成，生产环境已部署并进入上线前验收阶段**。阿里云深圳
> 服务器已运行 PostgreSQL、独立 API/Worker、共享 Caddy HTTPS、本地 BM25 全国知识库、
> 加密备份、恢复演练、监控与回滚演练；正式签名 APK v1.0.0 已构建。
>
> 验证：后端 166 项全量测试、Ruff、OpenAPI 通过；Android 50 项单测、lint、正式 Release 构建与 APK v2/v3 签名校验通过。
>
> 正式地址：`https://39.108.174.91/api/v1`。没有购买域名，由共享 Caddy 为静态公网 IP
> 自动申请和续期 Let’s Encrypt 短期 IP 证书；旧的 `sslip.io` 地址已弃用。
>
> 真实能力：高德 Web 服务 POI/公交路线、Open-Meteo 天气和本地 BM25 已通过生产小流量验收。
> 当前 LLM 端点从服务器访问超时，生产任务会显式标记 `degraded=true` 并回退到确定性规划器；
> 其他地图、天气与知识库证据仍正常返回。

Android 单端、无登录、匿名设备级长期记忆、受控 RAG 与可恢复规划流程的工程候选实现。

开源仓库：[Zzhian000/travel-assistant-agent](https://github.com/Zzhian000/travel-assistant-agent)；
签名 APK 见 [v1.0.0 Release](https://github.com/Zzhian000/travel-assistant-agent/releases/tag/v1.0.0)。

## 当前可运行能力

- **零 Key Demo**：默认 `APP_MODE=demo`，使用本地确定性规则、受控种子知识和 数据库业务表 + 应用层 BM25-style，不访问真实模型或外部 API。
- **匿名长期记忆**：默认 `not_asked`，用户明确授权后可记忆偏好、语义约束和情景摘要；可查看、纠正、删除、清空，服务端为权威存储。
- **本地 BM25 受控 RAG**：v1.0.0 正式使用项目数据库内 BM25-style，不依赖 RAGFlow；版本化文档、来源与相关性展示、管理员入库/下线链路保持可用。
- **全国重点旅游知识库**：1,304 份人工批准文档、1,308 个 chunks，完成 34 个省级行政区建档（32 个有本次重点资源条目），覆盖重点景区/度假区/街区/滑雪与工业旅游基地、国家一级博物馆、世界遗产和国家公园。
- **LangGraph 主干**：首次规划、澄清中断、路线/预算/证据校验、有限修复、局部编辑与提案生成。
- **安全版本流**：`ChangeProposal` 未确认前不改变当前版本；支持拒绝、撤销、恢复、`412` 版本冲突与 SSE `Last-Event-ID` 重放。
- **真实 Provider 适配**：OpenAI-compatible LLM、高德 POI/路线、Open-Meteo 天气；无 Key 可演示，配置后切换 live。
- **Android 客户端**：Jetpack Compose、Material 3、OkHttp REST/SSE、TokenVault 密文凭据、Keystore AES-GCM 加密整份 `assistant_state.enc`、长期记忆管理、预算/证据、调整 diff、版本历史与设置。

## 快速开始

### 1. 零 Key 启动后端

```powershell
Set-Location backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

验证：

```powershell
curl.exe http://127.0.0.1:8000/api/v1/health
curl.exe http://127.0.0.1:8000/api/v1/ready
```

Demo 模式 `/ready` 返回 `200`、`mode=demo`、`degraded=true`、`live_facts=false`，这是预期行为。

### 2. 构建 Android Debug APK

```powershell
Set-Location android
.\gradlew.bat testDebugUnitTest lintDebug assembleDebug
```

APK 输出：

```text
android/app/build/outputs/apk/debug/app-debug.apk
```

用 Android Studio 打开 `travel-assistant-agent/android`，或把 APK 安装到模拟器/设备。模拟器默认访问 `http://10.0.2.2:8000/api/v1`；真机请在“设置”中填写可从手机访问的 HTTPS 服务地址。

### 3. 配置真实 API Key（可选）

完整步骤与变量表见 [API Key 与运行配置](docs/API_KEYS_AND_CONFIGURATION.md)。

Live 最小组合只需要：

1. OpenAI-compatible LLM：`LLM_API_KEY` + `LLM_BASE_URL` + `LLM_MODEL`；
2. 高德 Web 服务：`AMAP_API_KEY`；
3. Open-Meteo：无需 Key；
4. 本地 BM25：`RAG_PROVIDER=local`，运行 `python scripts/import_local_kb.py` 导入获批全国知识库；正式方案不调用 RAGFlow。

第三方密钥永远只放在服务端 `.env` 或部署密钥管理，不进入 APK。

## 验证与产物

- 后端零 Key smoke：`backend/reports/smoke-demo.json`
- Demo 性能基准：`backend/reports/benchmark-demo.md`、`backend/reports/benchmark-demo.json`
- OpenAPI 3.1 冻结契约：`docs/contracts/api-v1.yaml`
- 架构与契约说明：`docs/architecture/`、`docs/contracts/`
- Android 模拟器验收产物：`android/docs/acceptance/artifacts/`

常用后端回归：

```powershell
Set-Location backend
python -m pytest
python -m ruff check app tests scripts
python scripts/smoke.py
python scripts/benchmark.py
```

## 文档导航

- [API Key 与运行配置](docs/API_KEYS_AND_CONFIGURATION.md)
- [隐私说明](docs/PRIVACY.md)
- [开源许可证（MIT）](LICENSE)
- [上线架构](docs/architecture/launch-v1.md)
- [匿名长期记忆与 RAG](docs/architecture/memory-and-rag.md)
- [RAGFlow 可选适配器运维（不属于 v1.0.0 发布依赖）](docs/RAGFLOW_CLOUD_OPERATIONS.md)
- [生产部署、备份与回滚 Runbook](docs/DEPLOYMENT_RUNBOOK.md)
- [全国旅游知识库说明](knowledge/national/README.md)
- [OpenAPI v1](docs/contracts/api-v1.yaml)
- [契约摘要](docs/contracts/contract-summary.md)
- [后端说明](backend/README.md)
- [产品文档重构交付](../01-产品文档/重构交付_v1.0/README.md)
- [可运行 Demo 验收报告](../02-交付材料/可运行Demo验收报告_2026-12-25.md)
- [正式签名 APK v1.0.0](../03-发布包/travel-assistant-agent-v1.0.0.apk)
- [历史 Demo APK](../03-发布包/旅游规划agent-demo-v1.0.0.apk)

## 上线边界

- v1.0.0 正式 RAG 固定使用本地 BM25，不调用 RAGFlow Cloud，也不进行本地 RAGFlow 部署。
- 当前生产环境已完成 PostgreSQL、独立 Worker、公开 HTTPS、备份恢复和回滚演练；LLM 外部连通性是已知运行限制，发生时 UI/API 必须展示降级，不得伪装为模型规划成功。
- 静态 RAG 不替代实时天气、票价、库存或临时闭园信息；无法核实的事实显示 `unverified` / `unavailable`。
- 无登录意味着重装、换机或设备丢失后无法恢复同一匿名设备记忆；v1 不提供长期记忆导出。
- 不包含登录/跨设备同步、预订支付、多人实时协同、A2A 或外部交易。
- 性能优化以确定性快路径、缓存、并发、单次结构化规划与条件升级为基础；对外只报告可复现的实测数据，不承诺未经测量的固定加速倍数或零缺陷。
