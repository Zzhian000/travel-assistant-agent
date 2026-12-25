# 旅游助手 Agent API Key 与运行配置

> 版本：v1.0｜日期：2026-12-25  
> 适用：`travel-assistant-agent/backend` 与 Android 客户端。  
> 原则：供应商密钥只配置在服务端；Android APK 不内置模型、地图、RAGFlow 或管理端密钥。

## 1. 先选运行模式

### 1.1 Demo 模式：零 Key，立即启动

```powershell
Set-Location "D:\01_ai产品经理\00_作品集\旅游规划agent\travel-assistant-agent"
Copy-Item .env.example .env
Set-Location .\backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

默认 `APP_MODE=demo`，不需要任何外部 Key：

- 不调用真实 LLM、高德、天气或 RAGFlow；
- 使用本地确定性规则、受控演示知识和 数据库业务表 + 应用层 BM25-style；
- 规划、SSE、编辑提案、确认版本、长期记忆授权/CRUD 与清除均可运行；
- 所有演示事实在 UI 和响应中明确标记 `seed_demo` / 非实时，不冒充实时天气、价格或开放状态。

本机健康检查：

- `GET http://127.0.0.1:8000/api/v1/health`
- `GET http://127.0.0.1:8000/api/v1/ready`（Demo 为 `200`，`mode=demo`、`live_facts=false`）

Android 模拟器默认访问 `http://10.0.2.2:8000/api/v1`；真机可在应用“设置”中改为局域网 HTTPS 地址。Debug 构建只对 `10.0.2.2`、`localhost`、`127.0.0.1` 放行明文 HTTP；Release 构建禁止明文。

### 1.2 Live 模式：接入真实能力

在 `travel-assistant-agent/.env` 中设置以下最小组合：

```dotenv
APP_MODE=live

# OpenAI-compatible LLM：动态规划/抽取/有限修复
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=https://<provider>/v1
LLM_API_KEY=<your-llm-api-key>
LLM_MODEL=<your-model-name>

# 高德 Web 服务：POI、地理编码、路径规划
MAP_PROVIDER=amap
AMAP_API_KEY=<your-amap-web-service-key>

# Open-Meteo：天气（公开接口，无需 Key）
WEATHER_PROVIDER=open_meteo
OPEN_METEO_BASE_URL=https://api.open-meteo.com/v1

# v1.0.0 正式方案使用本地 BM25-style，不需要 RAGFlow
RAG_PROVIDER=local
```

启动后访问 `/api/v1/ready`：

- 所有必需能力就绪：`200`；
- `APP_MODE=live` 但缺少 LLM/地图等必需配置：`503`，不会静默用演示事实冒充实时结果；
- 响应只展示脱敏后的 provider 状态，不回显任何 Key。

## 2. 需要你主动申请的第三方 Key

| 优先级 | 服务 | 环境变量 | 用途 | 是否必需 |
| --- | --- | --- | --- | --- |
| P0 | OpenAI-compatible LLM | `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL` | 自然语言理解、受约束行程规划、有限修复与解释；可通过兼容接口使用 Qwen、DeepSeek 等支持 OpenAI Chat Completions 的模型 | Live 必需；Demo 不需要 |
| P0 | 高德地图 Web 服务 | `AMAP_API_KEY` | POI 搜索/详情、地理编码、路径与距离；必须申请“Web 服务 API”类型 Key | Live 必需；Demo 不需要 |
| 本地 BM25-style | 本地知识库 | `RAG_PROVIDER=local`；无需第三方 RAG Key | 全国 1,304 条已审批文档在项目数据库中切块并做受控词法检索 | v1.0.0 正式方案，无需申请 Key |

不需要用户申请 Key 的外部服务：

- Open-Meteo 天气：`WEATHER_PROVIDER=open_meteo`，默认 `OPEN_METEO_BASE_URL=https://api.open-meteo.com/v1`；
- 本地 RAG：`RAG_PROVIDER=local`；
- 本地规划：`APP_MODE=demo` 或 live 中的确定性规则兜底（降级会显式标记）。

已移除无效变量：

- `WEATHER_API_KEY` 不再使用；Open-Meteo 免费接口不读取该变量，请勿配置。

## 3. 本地 BM25-style 知识库

v1.0.0 采用本地 BM25-style，不调用 RAGFlow Cloud，也不在服务器或本机部署 RAGFlow：

```dotenv
RAG_PROVIDER=local
RAGFLOW_BASE_URL=
RAGFLOW_API_KEY=
RAGFLOW_DATASET_ID=
RAGFLOW_ASSISTANT_ID=
```

说明：

- 全国快照导入命令为 `python scripts/import_local_kb.py`，获批文档 1,304 条、约 1,308
  个 chunks；重复执行按 checksum 幂等跳过；
- `RAGFLOW_*` 在正式环境保持空白，避免误调用付费套餐；
- 若未来重新选择 RAGFlow，可参考 [RAGFlow 云端知识库运维](RAGFLOW_CLOUD_OPERATIONS.md)，
  但它不属于 v1.0.0 上线依赖；
- 入库/下线属于受控管理动作，使用单独的 `RAG_ADMIN_TOKEN`，Android 匿名 token 无权调用：
  - `POST /api/v1/rag/ingest`
  - `GET /api/v1/rag/ingestions/{ingestion_id}`
  - `POST /api/v1/rag/documents/{document_id}/versions/{document_version}/retire`
- `RAG_ADMIN_TOKEN` 是部署时由你生成的高熵随机 secret，不是第三方 API Key；Android 不持有该值。

## 4. 完整配置分组

唯一模板是仓库根目录 [`.env.example`](../.env.example)。空白值表示使用代码默认值；请复制为 `.env` 后只填写需要启用的项。

### 4.1 运行与数据库

| 变量 | 默认值/建议 | 说明 |
| --- | --- | --- |
| `APP_NAME`、`APP_VERSION` | 产品默认值 | 服务标识 |
| `APP_MODE` | `demo` | `demo` 或 `live`，只能由服务端配置 |
| `ENVIRONMENT` | `development` | 部署环境标识 |
| `API_PREFIX` | `/api/v1` | 契约前缀 |
| `DATABASE_URL` | SQLite `./data/travel.db` | 生产可改用 `postgresql+psycopg://...` |
| `PUBLIC_BASE_URL` | `http://localhost:8000` | 对外服务地址 |
| `DATA_DIR` | `./data` | SQLite、报告与运行数据目录 |
| `LOG_LEVEL` | `INFO` | 日志级别；日志不得记录 Key 或原始敏感正文 |
| `CORS_ORIGINS` | `*` | 生产建议收敛到实际来源 |
| `MAX_REQUEST_BYTES` | `1048576` | 请求体大小上限 |

PostgreSQL 仅作为生产 profile 时，还需部署侧设置：

```dotenv
POSTGRES_USER=travel
POSTGRES_PASSWORD=<set-a-strong-db-password>
POSTGRES_DB=travel_assistant
DATABASE_URL=postgresql+psycopg://travel:<password>@<host>:5432/travel_assistant
```

### 4.2 匿名认证、任务与保留

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `ANONYMOUS_TOKEN_TTL_DAYS` | `90` | 匿名 access token 有效期 |
| `TASK_EVENT_RETENTION_DAYS` | `7` | 任务/SSE 事件保留上限 |
| `SSE_RETENTION_DAYS` | `7` | SSE 事件清理窗口 |
| `IDEMPOTENCY_TTL_HOURS` | `24` | 幂等键保留时间 |
| `INLINE_WORKER` | `true` | 单进程演示时为 true；拆分 Worker 时 false |
| `WORKER_POLL_INTERVAL` | `0.25` | 任务轮询间隔（秒） |
| `WORKER_LEASE_SECONDS` | `30` | Worker 租约时长 |
| `WORKER_MAX_ATTEMPTS` | `3` | 自动恢复尝试上限 |
| `WORKER_TASK_TIMEOUT_SECONDS` | `120` | 单任务总时长上限 |
| `SSE_POLL_INTERVAL` | `0.1` | 事件追尾间隔（秒） |
| `SSE_HEARTBEAT_SECONDS` | `15` | 心跳间隔（秒） |
| `PROPOSAL_TTL_SECONDS` | `3600` | 待确认提案过期时间 |

### 4.3 长期记忆

默认采用 `not_asked`：用户未明确开启前不读写长期记忆；拒绝授权仍可完成当前会话。Android token 存 Keystore，本机状态文件用 Keystore AES-GCM 加密；服务端是长期记忆权威存储。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `MEMORY_DEFAULT_ENABLED` | `false` | 默认关闭；只能由用户显式授权开启 |
| `MEMORY_POLICY_VERSION` | `2026-12-25.v1` | 同意文案/策略版本 |
| `MEMORY_PREFERENCE_TTL_DAYS` | `90` | 偏好记忆 TTL |
| `MEMORY_SEMANTIC_TTL_DAYS` | `365` | 语义记忆 TTL |
| `MEMORY_EPISODIC_TTL_DAYS` | `180` | 情景记忆 TTL |
| `MEMORY_RETENTION_DAYS` | `365` | 所有类别 TTL 与实例 `expires_at` 的全局硬上限 |
| `MAX_MEMORY_ROWS` | `5000` | 单设备作用域有效长期记忆容量上限；暂停、撤回授权后的历史条目不得因此阻断规划 |

兼容别名（不推荐新配置使用）：

- `MAPS_PROVIDER` → 请使用 `MAP_PROVIDER`；
- `ANON_TOKEN_TTL_DAYS` → 请使用 `ANONYMOUS_TOKEN_TTL_DAYS`；
- `ANON_TOKEN_TTL` → 请使用 `ANONYMOUS_TOKEN_TTL_DAYS`（单位仍为天）。

### 4.4 工具、RAG 与外部供应商

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `LLM_PROVIDER` | `deterministic_local` | Live 使用 `openai_compatible` |
| `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL` | 空 | OpenAI-compatible 配置；Key 仅服务端 |
| `LLM_TIMEOUT_SECONDS` | `20` | 模型调用超时 |
| `LLM_MAX_CALLS_PER_TASK` | `2` | 单任务 LLM 调用上限；repair 为确定性规则修复，不额外调用模型 |
| `LLM_MAX_OUTPUT_TOKENS` | `2000` | 单次结构化输出上限 |
| `LLM_MAX_TOTAL_TOKENS_PER_TASK` | `8000` | 单任务输入+输出总 Token 硬上限；调用前按剩余额度预留，usage 缺失时保守计账，超预留后阻断后续调用 |
| `MAP_PROVIDER` | `local_demo` | Live 使用 `amap` |
| `AMAP_API_KEY` | 空 | 高德 Web 服务 Key |
| `WEATHER_PROVIDER` | `local_demo` | Live 使用 `open_meteo` |
| `OPEN_METEO_BASE_URL` | `https://api.open-meteo.com/v1` | 免费天气接口 |
| `RAG_PROVIDER` | `local` | `local` 或 `ragflow` |
| `RAGFLOW_BASE_URL`、`RAGFLOW_API_KEY`、`RAGFLOW_DATASET_ID`、`RAGFLOW_ASSISTANT_ID` | 空 | 可选 RAGFlow 适配 |
| `RAG_ADMIN_TOKEN` | 空 | 管理端 ingest/retire secret；不是用户端 Key |
| `MAX_TOOL_CALLS` | `12` | 单任务工具调用预算 |
| `TOOL_CONCURRENCY` | `3` | 只读工具并发上限 |
| `TOOL_TIMEOUT_SECONDS` | `8` | 单工具超时 |
| `TOOL_CACHE_TTL_SECONDS` | `900` | 工具缓存 TTL |
| `TOOL_CACHE_MAX_ENTRIES` | `1000` | 工具缓存容量 |
| `MAX_RAG_DOCUMENTS` | `2000` | RAG 文档数上限 |
| `MAX_RAG_CHUNKS` | `20000` | RAG 分块数上限 |
| `MAX_RAG_CHUNK_CHARS` | `1000` | 单分块字符上限 |
| `RAG_CHUNK_OVERLAP_CHARS` | `120` | 分块重叠字符数 |

## 5. Android 端配置

Android 端不配置任何第三方 API Key。你只需确认服务地址：

1. 启动后端并确保手机/模拟器可访问；
2. 模拟器默认使用 `http://10.0.2.2:8000/api/v1`；
3. 真机在应用“设置 → 服务端地址”中填写可从手机访问的 HTTPS 地址；
4. Release 构建仅允许 HTTPS；
5. 配置变更后可点击“重新连接”，应用会通过 `GET /health` 与匿名初始化验证服务。

## 6. 启动自检与排错

```powershell
curl.exe -i http://127.0.0.1:8000/api/v1/health
curl.exe -i http://127.0.0.1:8000/api/v1/ready
```

常见状态：

- `demo` + `200` + `degraded=true`：正常演示模式，不是故障；
- `live` + `503 PROVIDER_UNAVAILABLE`：补齐 `LLM_*`、`AMAP_API_KEY` 或天气配置；
- `RAG_UNAVAILABLE`：检查 RAGFlow URL/Key/dataset；或改回 `RAG_PROVIDER=local`；
- `ADMIN_AUTH_REQUIRED`：管理端入库/下线缺少或错误配置 `RAG_ADMIN_TOKEN`；
- Android 无法连接：模拟器用 `10.0.2.2`，真机用局域网 HTTPS；检查后端监听地址和防火墙。

## 7. 安全要求

- 将 `.env` 加入 `.gitignore`，绝不提交真实 Key；
- `LLM_API_KEY`、`AMAP_API_KEY`、`RAGFLOW_API_KEY`、`RAG_ADMIN_TOKEN`、`POSTGRES_PASSWORD` 仅存在服务端环境变量/部署密钥管理；
- 不要把 Key 写入 Android `BuildConfig`、`local.properties`、README、日志、截图或聊天记录；
- 轮换 Key 后重启服务并用 `/ready` 验证，不需要重新构建 APK；
- Demo 数据、静态知识与真实 provider 数据必须按其来源标签展示，互不冒充。
