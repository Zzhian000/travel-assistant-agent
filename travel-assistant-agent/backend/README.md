# Travel Assistant Agent Backend

面向 Android 的匿名旅游规划后端。默认以 **零外部 Key、纯本地 SQLite、确定性规划器** 启动，可真实走通“匿名设备 → 规划任务 → SSE → 已确认 v1 → 异步编辑提案 → 人工确认 v2 → 拒绝/版本恢复 → 会话清除”的完整闭环。配置真实 provider 后可切换 `APP_MODE=live`，但不会在 demo 模式伪装实时数据。

机器可读唯一契约是 `../docs/contracts/api-v1.yaml`。后端保存了逐字节等价的生成物 `openapi_v1.json`，运行时 `/openapi.json` 直接使用该冻结 OpenAPI 3.1 规范；当前包含 23 个路径、27 个 operation。

运行模式、Key 申请与完整变量分级以 [`../docs/API_KEYS_AND_CONFIGURATION.md`](../docs/API_KEYS_AND_CONFIGURATION.md) 为最终入口；本文保留实现视角的启动、架构与验证说明。

## 1. 快速启动（零 Key）

要求 Python 3.11+。以下命令从 `travel-assistant-agent/backend` 执行：

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements.txt

python -m app.migrate
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

默认配置不需要创建 `.env`：

- `APP_MODE=demo`
- `DATABASE_URL=sqlite:///./data/travel.db`
- `INLINE_WORKER=true`，API 进程启动持久任务 Worker
- `MEMORY_DEFAULT_ENABLED=false`，首次记忆授权为 `not_asked`
- `ANONYMOUS_TOKEN_TTL_DAYS=90`、`MEMORY_RETENTION_DAYS=365`（所有长期记忆 TTL 的硬上限）
- `LLM_PROVIDER=deterministic_local`
- `MAP_PROVIDER=local_demo` / `WEATHER_PROVIDER=local_demo`
- `RAG_PROVIDER=local`

检查：

```bash
curl http://127.0.0.1:8000/api/v1/health
curl http://127.0.0.1:8000/api/v1/ready
```

`APP_MODE=demo` 下 `/ready` 返回 HTTP 200、`mode=demo`、`degraded=true`，不访问真实模型、地图、天气或 RAGFlow。`/docs` 与 `/openapi.json` 使用冻结契约。

仅导入 `app.main` / `create_app` 不会创建数据库或写文件；默认 `app.main:app` 是惰性 ASGI 入口，在真实服务首次启动时才按环境初始化数据库，因此测试、smoke、benchmark 与静态工具不会误触默认 `data/travel.db`。

### 独立 Worker

需要 API 与 Worker 分离时设置 `INLINE_WORKER=false` 后启动两个进程：

```bash
# Terminal 1
INLINE_WORKER=false uvicorn app.main:app --host 0.0.0.0 --port 8000

# Terminal 2
python -m app.worker
```

两者共享数据库。Worker 使用数据库租约、attempt fencing、任务边界可恢复 `graph_state` 与持久 `task_events`，不依赖 Redis。当前没有接入 LangGraph 官方 SQLite/PostgreSQL Checkpointer；租约恢复会从 attempt 边界重新进入图并复用已持久化的领域状态与预算计数，README 不宣称已实现图内逐节点 checkpoint 重放。

## 2. Docker 与 PostgreSQL

先复制环境模板；所有 Key/Token 占位均为空：

```bash
cp .env.example .env
```

### 默认 SQLite Compose

```bash
docker compose up --build
```

默认启动 `api` + 独立 `worker` 两个进程，`INLINE_WORKER=false`，数据存入命名卷 `travel_data`。健康检查访问 `/api/v1/health`。该默认编排不会同时启动 inline worker 与独立 worker。

### API + 独立 Worker

`worker` 已作为默认独立服务运行；旧脚本中的 `docker compose --profile workers up --build` 仍可选择默认 `api` + `worker`，且不会叠加 inline worker。单独运行 API 时保留 `INLINE_WORKER=true` 或显式启动 `python -m app.worker`。

### 可选 PostgreSQL profile

`.env` 建议设置 `POSTGRES_PASSWORD`（Compose 仅提供明显的本地演示默认值 `travel-local-demo-only`，共享主机/生产必须覆盖）：

```bash
docker compose --profile postgres up --build \
  postgres api-postgres worker-postgres
```

`api-postgres` 暴露 8001，API 与 Worker 通过离散 `DB_HOST/DB_PORT/DB_USER/DB_PASSWORD/DB_NAME` 连接 `postgres:5432`；Settings 使用 SQLAlchemy `URL.create` 安全编码密码，避免 `@ : # / % ?` 等字符破坏 URL。也可提供完整已编码的 `POSTGRES_DATABASE_URL`/`DATABASE_URL` 覆盖。默认 SQLite 路径仍是零配置主路径。生产建议前置 TLS 反向代理，示例见 `../infra/nginx.conf`；`FORWARDED_ALLOW_IPS` 默认仅信任本机回环，需按实际代理网段配置。
请保留上面命令末尾的 `postgres api-postgres worker-postgres` 服务名，确保该次 Compose 调用只启动 PostgreSQL 栈；默认 SQLite 的 `api` + `worker` 仍是无 profile 的零配置主路径。

## 3. 核心架构

```text
Android / HTTP / SSE
        │
        ▼
FastAPI 契约层（api_v1.py）
  ├─ 匿名设备凭据、按 device_scope 归属校验
  ├─ 16–128 字符 Idempotency-Key 与请求指纹
  ├─ 强 ETag / If-Match → 412；领域状态冲突 → 409
  ├─ 统一 ErrorEnvelope、1 MiB 流式请求上限与数据库固定窗口限流
  └─ 持久 SSE：seq、Last-Event-ID、after_seq、once、心跳、终态关闭
        │
        ▼
领域服务 + LangGraph StateGraph + DB-Lease Worker
  ├─ 首次规划：normalize_input → load_context → research
  │             → plan → validate → repair(≤2) → finalize
  ├─ 编辑提案：resolve_change → load_context → propose
  │             → validate → repair(≤2) → finalize
  ├─ research 三路独立依赖用独立短事务 Session 并行；SQLite 写事务串行，
  │  工作线程不触碰主 planning Session，预算/lease 提交由主线程串行确认
  └─ 路线只在候选相邻边确定后查询，并进入 scoped 精确缓存
        │
        ▼
SQLite（默认）/ PostgreSQL（可选）
  sessions / device_settings / idempotency_keys
  trips / trip_brief_versions / plan_versions
  tasks / task_events / change_proposals / evidence_items
  memories / memory_vectors / memory_relations
  rag_documents / rag_chunks / rag_ingestions / tool_cache
```

### 任务、事件与版本不变量

- 任务状态：`queued → running → succeeded | failed | cancelled | awaiting_input/expired`；终态不可逆。
- Worker 以 `lease_owner + lease_expires_at + attempt` 抢占；崩溃后由租约回收，复用同一 `task_id`。
- `task_events` 唯一键 `(task_id, seq)`；`plan.completed`、`task.cancelled`、`proposal.ready` 等终态事件与领域结果同事务提交；queued/awaiting/running 的编辑取消统一原子关闭提案为 `cancelled`、释放 `active_key` 并写 `task.cancelled`（payload 含 `error_code=cancelled`），不会留下 generating 锁或 Android 未映射事件；超时/重试终结路径同样收敛。
- 确认提案时，新版本、当前指针、提案终态与幂等回执同事务提交；不向已终态的生成任务事件流追加事件。
- `If-Match: "plan-N"` 或记忆 `"mem-N"` 不匹配返回 412；提案过期/被替代/非 ready、已有活动任务等返回 409。
- 同一设备 scope 同时只允许一个活动任务；同一 trip 至多一个 `generating/ready` 提案，新编辑请求将旧 ready 提案原子标为 `superseded`。
- `confirm`、`reject`、`restore` 不调用模型；恢复生成 `current+1` 并保留线性历史。

### 匿名设备与长期记忆

- 首次 `POST /api/v1/auth/anonymous` 返回匿名 access token、设备凭据、`session_id`、`device_scope_id`。服务端只保存 token/凭据哈希。
- `X-Device-Credential` 仅可续期原 `device_scope_id`；续期（含同一 Idempotency-Key 重放）立即轮换并撤销该设备旧 access token，只允许新 token 使用。旧设备 scope 清除后凭据不可恢复。
- 首次认证 key `K1` 在设备用 `K2` 续期成功后再次重放时返回 `409 SESSION_REPLAY_SUPERSEDED`，不会撤销当前会话或返回吊销 token；同一 active session 内的幂等重放仍会安全轮换。
- `DELETE /sessions/{session_id}` 与普通认证执行相同的 cleared/revoked/expired 校验；过期或已撤销 token 无法清 scope。只有该会话自己在有效窗口内成功删除后的完全相同 `Idempotency-Key` 可重放无正文回执，不会再次删除或恢复状态。
- 默认同意状态为 `not_asked`，长期记忆类别全部关闭。未授权时规划仍正常完成，但不召回且不写 episodic/preference/semantic。
- `PUT /memories/consent` 显式 grant 后才写入；`revoke`/`deny` 会立即停止召回/写入并把已有活跃长期记忆置为 `paused`。
- 长期记忆支持分类 TTL 上限、结构化 `value`、来源、confidence、importance、revision/ETag、精确去重、查看、编辑、暂停、逐条删除与全部清除。删除覆盖关系表和向量/词法索引表。
- 各分类默认 TTL 与 `MEMORY_RETENTION_DAYS` 取 `min()`，内存实例的 `expires_at` 不得突破全局上限。
- 冻结列表先按 SQL 过滤 `expires_at/valid_from/valid_until`，再用稳定 `(updated_at desc, memory_id desc)` keyset cursor 分页；创建/修改拒绝 `valid_until <= valid_from` 或已过期窗口，并统一规范为 UTC。
- 工作记忆仅保存任务状态摘要；`DELETE /memories` 清长期与工作记忆、关联/索引、私有 RAG、该 scope 缓存并取消活动任务，`DELETE /sessions/{session_id}` 清整个 scope（含任务、事件、证据、记忆、缓存与幂等正文）。两者保留无用户正文的 `deletion_audits` 与删除回执用于审计。
- 长期记忆配额只统计当前已同意、有效且 `active` 的长期记忆，使用 `MAX_MEMORY_ROWS`；paused/revoked/未同意与 working memory 不占用配额，也不得阻断规划；自动 episodic 达到上限时跳过而不回滚已确认行程。自动 episodic key 采用符合冻结 Schema 的 `episode_<trip_id>_v<version>`。
- 兼容 `PUT /memories` 会在清空/写入前整批校验显式同意与每个类别授权，逐项复用 `category_allowed` 约束并在末尾单次提交；未授权类别返回 `403 MEMORY_CONSENT_REQUIRED`，批内不会留下部分写入。撤回后 `PATCH` 也不能重新激活未授权类别。
- 单条删除、全部清除与 consent 撤回会把关联 memory POST/PATCH 的幂等响应替换为不含正文的 tombstone；旧键重放返回 `409 MEMORY_TOMBSTONED`，不会重新暴露或复活已删除内容。
- Android 当前请求直接发送 `arrival_constraint` / `departure_constraint`，显式 `place/day/date` 锁必须匹配真实计划项。滚动升级仅当顶层抵达/返程文本匹配时，把旧版 synthetic `locked_1@抵达`、`locked_2@返程` 映射为时间约束；其他 `locked_N` 不降级、不放宽。

### 本地 RAG 与可插拔 RAGFlow

- 默认 `RAG_PROVIDER=local`：文档/分块与可复现中文字符/英文词项频次保存在数据库，检索是**应用层 BM25-style 评分 + 元数据硬过滤 + authority 加权**。它不使用 SQLite FTS5，也不使用向量模型/向量数据库；同一 scope 的精确查询可进入有界工具缓存。
- `demo_seed` 文档明确标为非实时演示资料；实时天气/票价/营业状态类查询在 demo 模式返回 `unavailable` 与 `degraded=true`，不从 seed 补造事实。
- `POST /rag/search` 返回版本化片段、分数、来源 URI、license、retrieved/valid_until、freshness、检索模式与索引版本。
- 规划图已删除旧 `RagService.search_owned` 旁路，统一调用冻结 `search_contract`；证据保留逻辑 `document_id`、版本、`source_class`、`authority`、`retrieved_at`、`valid_until` 与 `freshness`。工具缓存键包含静态与当前有效索引摘要及分钟时间桶，写入 TTL 裁剪到 `min(cache_ttl, valid_until)`；命中返回前复核当前时间、retire、source class 与有效期并重算 freshness，ingest/retire 在事务内失效缓存。
- `POST /rag/ingest` 与下线接口使用独立 `AdminBearer`（`RAG_ADMIN_TOKEN`），拒绝 Android 匿名 token；入库先验证 manifest/checksum/来源 URI/文档与分块硬上限，再在单事务 shadow 写入，校验 SHA-256、版本递增、去重、latest-only 检索与 retired 立即失效。live 模式拒绝 `seed_demo`、草稿和过期文档；naive datetime 按 UTC 解释，aware 与 `+08:00` 统一转换到 UTC，不再出现 naive/aware 比较 500。
- `APP_MODE=live` 的 `/ready` 与 `/rag/status` 只统计 approved、未过期、未下线的非 seed 本地文档；仅 seed 时 `rag_ready=false`。RAGFlow 启用时 readiness 执行受 2 秒上限约束的 retrieval probe，区分 healthy 与显式 degraded/fallback，不再仅凭“已配置”报告可用。
- 时效识别在所有模式 fail-closed：覆盖“明天下雨/降雨/明天会下雨吗/现在开放吗/Will it rain tomorrow”等中英语义与未来/当前时间词；规划图把 `raw_text`、偏好、必须/避开项、硬约束、无障碍/饮食与到离约束纳入 RAG 查询。静态 RAG 只能作为 `static_reference` 背景，时效事实标 `unavailable`，不能冒充实时结果。
- 配置 `RAG_PROVIDER=ragflow` 后，adapter 调用 RAGFlow 公开的 assistant 查询（如需由 `RAGFLOW_ASSISTANT_ID` 解析 dataset）、`/api/v1/retrieval`、dataset documents、chunks 与 metadata update API；filters 以真实 `metadata_condition`（`city_codes/language/source_class/valid_from/valid_until` 等）传入并在客户端二次硬过滤。自入库严格走 staging → readback → approved → readback；失败时更新为 retired 或删除补偿，补偿无法确认则返回 `503 RAGFLOW_CLEANUP_PENDING` 且不提交本地版本。retire 会通知远端并回读验证，检索结果返回前按 logical ID/version/checksum/manifest/source 回查本地当前 approved 与有效期，retired/expired 一律硬拒绝。

### 真实 Provider 配置

demo 下所有配置均可留空；live 只填写下表与最小组合中明确要求的值，且只在明确启用时访问真实服务。
`.env.example` 中的空值占位会被 Settings 当作“未设置”并回落到代码默认值，因此直接复制为 `.env` 不会覆盖默认行为。

| 能力 | 环境变量 | 无 Key/失败行为 |
| --- | --- | --- |
| OpenAI-compatible LLM | `LLM_PROVIDER=openai_compatible`、`LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL` | demo 永不调用；live 调用失败回退 `deterministic_local` 并在指标/警告中标记 |
| 高德 POI/路线 | `MAP_PROVIDER=amap`、`AMAP_API_KEY` | 地图失败回退带 `seed_demo`/`unverified` 标签的演示候选；路线按 `walking/driving(含 taxi)/public_transit(含 metro/bus/rail)` 调用对应 API，缓存键含 mode，不支持的模式显式降级为 `demo_buffer` |
| Open-Meteo 天气 | `WEATHER_PROVIDER=open_meteo`、`OPEN_METEO_BASE_URL` | 默认 `local_demo`，天气证据标 `unverified`/`unavailable`；Open-Meteo 使用其 geocoding + forecast 公开接口 |
| RAGFlow | `RAG_PROVIDER=ragflow`、`RAGFLOW_BASE_URL`、`RAGFLOW_API_KEY`、`RAGFLOW_DATASET_ID` 或 `RAGFLOW_ASSISTANT_ID` | 显式 `degraded=true` + `fallback_from=ragflow` 或 503 |
| RAG 管理端 | `RAG_ADMIN_TOKEN` | 未配置时 ingest/status/retire 返回 `401/403 ADMIN_AUTH_REQUIRED` |

`APP_MODE=live` 时，LLM、地图、天气必需配置缺失会让 `/ready` 返回 `503 PROVIDER_UNAVAILABLE`；请求不会静默拿 seed 结果假成功。API Key、Token 不会进入日志、响应或 Provider 状态摘要。

规范环境变量优先使用 `MAP_PROVIDER`、`ANONYMOUS_TOKEN_TTL_DAYS` 与 `MEMORY_RETENTION_DAYS`。兼容别名 `MAPS_PROVIDER`、`ANON_TOKEN_TTL_DAYS`、`ANON_TOKEN_TTL` 仍被 Settings 接受；其中两个 token TTL 别名与规范名一样均按“天”解释，文档与交付配置不混用单位。`MAPS_PROVIDER` 只用于兼容旧部署，新配置统一写 `MAP_PROVIDER`。

### 配置分级与最小组合

| 使用场景 | 用户必填 | 可选或按能力追加 | 是否涉及外部 Key |
| --- | --- | --- | --- |
| 本地 demo（默认） | 无 | 全部可省略；只有调用 `/rag/ingest`、`/rag/ingestions/{id}`、`/rag/.../retire` 时需自生成 `RAG_ADMIN_TOKEN` | 否，零 Key 可完成规划、SSE、编辑确认、记忆与本地 RAG 检索 |
| 单机/内部 live | `APP_MODE=live`；真实 LLM 四项；AMap 两项；Open-Meteo 两项；`RAG_PROVIDER=local` | 数据库默认 SQLite；可追加 `DATABASE_URL`、代理/TLS、限额与缓存参数 | 是：LLM 与地图第三方 Key |
| live + RAGFlow | 在上一行基础上追加 `RAG_PROVIDER=ragflow`、`RAGFLOW_BASE_URL`、`RAGFLOW_API_KEY`，以及 `RAGFLOW_DATASET_ID` 或 `RAGFLOW_ASSISTANT_ID` | 可配置 `RAGFLOW_TIMEOUT_SECONDS` 与重排/fallback 行为 | 是：RAGFlow 第三方 Key |
| 管理端受控入库 | 用户自行生成至少 32 字节随机 `RAG_ADMIN_TOKEN`，以 `Authorization: Bearer ...` 调用 | Android 构建与运行环境不得持有该值 | 自生成 secret，不是第三方 Key |

**live 最小配置组合（可复制到 `.env` 后填值；尖括号内容不是仓库密钥）：**

```dotenv
APP_MODE=live

LLM_PROVIDER=openai_compatible
LLM_BASE_URL=<OpenAI-compatible /v1 base URL>
LLM_API_KEY=<third-party LLM API key>
LLM_MODEL=<model name>

MAP_PROVIDER=amap
AMAP_API_KEY=<third-party AMap Web Service key>

WEATHER_PROVIDER=open_meteo
OPEN_METEO_BASE_URL=https://api.open-meteo.com/v1

RAG_PROVIDER=local
```

- Open-Meteo 公开接口不需要 API Key；旧 `WEATHER_API_KEY` 已移除，不应再配置。
- 若使用 PostgreSQL，可提供完整已编码 `DATABASE_URL=postgresql+psycopg://...`，或使用 Compose 离散 `DB_HOST/DB_PORT/DB_USER/DB_PASSWORD/DB_NAME`（由 Settings 自动编码）。这是连接配置，不是第三方 API Key；共享环境必须覆盖 Compose 的本地演示默认密码。
- 若使用 RAGFlow，将 `RAG_PROVIDER` 改为 `ragflow`，并追加 `RAGFLOW_BASE_URL`、`RAGFLOW_API_KEY`、`RAGFLOW_DATASET_ID`（或 `RAGFLOW_ASSISTANT_ID`）。
- `/rag/ingest` 与 `/rag/.../retire` 始终要求独立的 `RAG_ADMIN_TOKEN`；它是服务端自行生成的管理 secret，不是供应商 Key，也不得进入 Android。未生成时这些管理接口返回 `401 ADMIN_AUTH_REQUIRED`，不影响匿名用户规划与 `/rag/search`。
- 第三方凭据只有 `LLM_API_KEY`、`AMAP_API_KEY`、按需的 `RAGFLOW_API_KEY`。`RAG_ADMIN_TOKEN` 是自生成 secret；匿名 access token 与 device credential 均由服务端运行时生成且只存哈希，不属于环境变量。
- `WEATHER_API_KEY` 不在 `Settings`、`.env.example` 或 Compose 中；当前天气 adapter 只实现无需 Key 的 Open-Meteo。
- LLM 预算默认值：`LLM_MAX_CALLS_PER_TASK=2`、`LLM_MAX_OUTPUT_TOKENS=2000`、`LLM_MAX_TOTAL_TOKENS_PER_TASK=8000`。每次调用前按 `min(单次输出上限, 任务剩余总量)` 预留；provider 返回 `usage.total_tokens` 后按实际输入+输出总量结算，剩余额度不足最小输出时不再发起调用。若 provider 未返回 usage，则保守计入预留量；若真实总量高于预留量，报告 `model_tokens_over_reservation` 并阻止后续调用，不能把该值再用于超发预算。

## 4. 端点清单

冻结 OpenAPI 路径（均带 `/api/v1`）：

| 分组 | 路径 |
| --- | --- |
| Auth | `POST /auth/anonymous`、`DELETE /sessions/{session_id}` |
| Planning | `POST /trips/plan`、`GET /tasks/{task_id}`、`GET /tasks/{task_id}/events`、`POST /tasks/{task_id}/clarify`、`POST /tasks/{task_id}/cancel` |
| Trips | `GET /trips/{trip_id}`、`GET /trips/{trip_id}/versions`、`POST /trips/{trip_id}/edit-proposals`、`GET /trips/{trip_id}/edit-proposals/{proposal_id}`、`POST .../{proposal_id}/confirm`、`POST .../{proposal_id}/reject`、`POST /trips/{trip_id}/versions/{version}/restore` |
| Memories | `GET/PUT /memories/consent`、`GET/POST/DELETE /memories`、`PATCH/DELETE /memories/{memory_id}` |
| RAG | `POST /rag/search`、`POST /rag/ingest`、`GET /rag/ingestions/{ingestion_id}`、`POST /rag/documents/{document_id}/versions/{document_version}/retire` |
| Operations | `GET /health`、`GET /ready` |

兼容旧 Android 冻结请求的非契约别名仍可用，但不列入冻结 OpenAPI：`GET/PUT /memories/{id}`、`POST /memories/search`、`GET /edit-proposals/{id}`、`GET /rag/status`。

`GET /tasks/{id}/events` 接受标准 `Last-Event-ID` 或 `after_seq`；`once=true` 重放到当前持久尾部后关闭，普通追尾在终态后关闭，空档发送 `: heartbeat`。

## 5. 测试、契约与冒烟

从 `backend` 执行：

自动化与基准应显式使用临时数据库，避免触碰开发数据；例如 PowerShell 先设置 `$env:DATABASE_URL="sqlite:///D:/codex_file/travel-assistant-test.db"`。仅导入 `app.main` 已保证零 I/O，smoke/benchmark 也会自行创建临时库。

```bash
ruff format --check app scripts tests
ruff check app scripts tests
python scripts/export_openapi.py --check
pytest -q
python scripts/smoke.py
python scripts/benchmark.py --samples 12
```

测试分层：

- `tests/test_e2e.py`：零 Key 规划、澄清恢复、编辑确认、SSE 重放、幂等与活动任务冲突。
- `tests/test_contract_auth_memory_rag.py`：冻结 OpenAPI、认证续期、consent 默认关闭/授权/撤回、记忆 CRUD、RAG 入库/去重/过滤/下线、跨设备隔离与清除、兼容别名。
- `tests/test_contract_validation.py`：用 `jsonschema` 按冻结 OpenAPI 3.1 逐项验证主要成功响应。
- `tests/test_proposal_lifecycle.py`：412/409、确认重放、拒绝、替代、过期、锁定与恢复版本。
- `tests/test_reliability.py`：取消竞争、租约过期恢复、双 Worker 抢占、并发幂等/确认、错误信封。
- `tests/test_rules.py`：日期/时间连续、证据引用、必去/避开/锁定、修正上限、七类预算与未知价。
- `tests/test_providers_and_modes.py`：demo/live readiness、OpenAI/AMap 降级、Open-Meteo、RAGFlow adapter/fallback、精确缓存。
- `tests/test_hardening_p0.py`：极端日期、chunked 1 MiB、全局限流/429、多进程 SQLite 初始化与只读迁移检查。
- `tests/test_launch_hardening.py`：Android 新旧 locked payload、真实 place/day/date 锁与解锁、consent 生命周期、scope/TTL 召回、清除审计、租约 fencing、超时恢复、预算预留与 scope/时区/窗口/版本缓存隔离。
- `tests/test_launch_security_rag.py`：RAG 城市码/filter/limit/retire、RAGFlow 真实元数据与拒绝伪造、状态 DTO、SSRF URL、统一 400/4xx/500/503 错误信封和脱敏。
- `tests/test_deployment_contract.py`：`.env.example`/Compose 漂移、特殊字符 PostgreSQL 密码编码、workers/postgres profile、TLS nginx 与重复执行 SQL 静态检查。
- `tests/test_review_regressions.py`：第二轮独立复审回归，覆盖旧认证 key 重放、兼容记忆授权原子性、空行程与显式缩短时长、RAG 旧缓存失效、live readiness/时效标签、RAGFlow 拒绝与 metadata 往返、总 token 硬预留/超预留/缺失 usage 记账、记忆 SQL 有效期分页、编辑取消终态及重试终结路径、Amap 三种路线模式与 unsupported 降级、Nginx 413 与 OpenAPI diff 门禁。
- `tests/test_round3_regressions.py`：第三轮独立复审回归，覆盖 live+SQLite research 在 `tool_concurrency=1/2/3`、lease 30s/2s 与延迟 provider 下完整提交、RAG 到期缓存裁剪/重检、RAGFlow ingest→retire→search/plan 负向链路、自然语言/hybrid 时效 fail-closed、模型 timeout/5xx/坏 JSON/空 usage/超预留保守记账、readiness probe 与 staging 补偿。
- `tests/test_architecture_qa_regressions.py`：架构 QA 回归，覆盖模块导入零 I/O、过期/撤销 token 删除拦截与精确回执重放、queued/awaiting/claim-cancel 编辑取消、单条/清除/撤回后幂等正文脱敏、5000 行 paused 不阻断规划、活跃配额与 working exempt、episodic key Schema、RAG naive/aware/+08:00 时间规范化。

最近一次实际执行结果记录在 `reports/`：

- `smoke-demo.json`：`python scripts/smoke.py`，零 Key、零网络调用，状态 `passed`。
- `benchmark-demo.json` / `benchmark-demo.md`：12 冷 + 12 热样本；实际结果以文件中时间戳为准。
- 当前本地 12 样本实测：冷 P50 133.603 ms / P95 153.516 ms，热 P50 126.600 ms / P95 158.512 ms；两档模型调用均为 0，热缓存命中率 100%。benchmark 使用显式、有限的基准配额（记录在报告 JSON），不关闭生产限流；本地零模型路径已足够快，热缓存收益主要体现在避免重复外部工具调用，报告不宣称未经稳定复测的加速倍数。
- 全量自动化回归：`166 passed`（含单元、契约、集成、E2E、恢复、并发、安全、迁移、部署、第四轮竞态/记忆/时效/字段宽度回归、provider 适配器与敏感 HTTP 日志回归）；所有最终命令均显式指向临时 `DATABASE_URL`。

这些数值来自当前 Windows/Python/SQLite 机器的确定性 demo 快路径，只说明可测量基线；不构成对真实 LLM 无条件“100 倍”加速或 SLA 的承诺。

## 6. 性能与可靠性边界

- 完整结构化约束走确定性强路径；统一 `TaskBudget` 跨主图与并行分支在调用前预留 tool/model 配额，记录成功/失败、token、provider 延迟与拒绝次数，修复最多 2 轮。模型总 token 上限在请求前按 `min(llm_max_output_tokens, remaining_total)` 分配，剩余低于最小输出直接阻断；预留值默认保守记账，只有响应明确返回较低 usage 才下调；timeout、5xx、坏 JSON、空 usage 或解析失败保留预留量或已观测高值，超预留按实际值记账并阻止后续调用。
- 相同 scope + 规范化参数的工具查询进入带 TTL、条目上限和 scope 隔离的 `tool_cache`；测试证明第二个同类任务命中缓存。
- 路线后置，只计算实际相邻边；独立 research 分支使用各自短事务 Session 与进程内写 serializer，固定合并顺序保证结果可复现。工作线程不访问主 planning Session：缓存/证据写事务短生命周期提交，预算与 lease 通过队列在主线程逐条用独立 Session 提交；live SQLite 在默认 lease 与并发 1/2/3 下已验证不会出现 PendingRollbackError 或 `database is locked`。
- RAG 与记忆排序均使用确定性 tie-breaker；不重复调用 LLM 做摘要、重排或预算算术。
- SSE/任务/版本/记忆/缓存均有持久化与上限；任务租约、attempt fencing、`worker_task_timeout_seconds`、调用预算、缓存条目与各类 retention 均由环境变量控制。固定窗口限流对匿名认证、任务写、提案写、记忆写、RAG search/admin 与 SSE 重连分 scope/IP 落库；健康/就绪检查不受限流阻塞。
- 后端 1 MiB 限制采用流式累计计数并在超限时立即返回统一 `413 REQUEST_TOO_LARGE`；`infra/nginx.conf` 的 1 MiB 边缘限制也配置同结构 JSON `ErrorEnvelope`、CORS、`nosniff` 与 SSE 无缓冲转发。

## 7. 已知限制与上线前待办

- SQLite 适合单机开发与内部试点，live 并行 research 已通过显式短事务加串行写保护；多实例、高并发与 PITR 仍应使用 PostgreSQL profile，并完成真实压测和备份恢复演练。
- 默认 seed POI/攻略是非实时演示资料；没有真实 provider 时，天气、票价、开放状态与路线只能是 `unknown`/`unverified`，出行前必须核验官方信息。
- 匿名设备凭据无法跨设备找回；丢失设备只能停止使用旧设备或依赖服务端保留/清除策略。
- 当前内置限流为数据库固定窗口（并非滑动窗口/令牌桶），多实例 PostgreSQL 可共享；面向公网前建议在反向代理/WAF 增加边缘限流、TLS、告警与集中日志治理。
- 生产已完成 PostgreSQL、独立 Worker、共享 Caddy HTTPS、高德 Web POI/路线、Open-Meteo 与本地 BM25 小流量 live smoke；LLM 当前从服务器访问超时会显式降级，尚未完成高并发/SLA 压测与外部监控 Webhook。
- 仓库自动化测试使用临时 SQLite 与确定性 mock；真实供应商的账号配额、地域覆盖、计费、延迟和稳定性仍可能随外部条件变化，不能由 `/ready` 中“已配置”状态单独证明。
- 性能报告是本地 demo 基线，不是线上 SLA；真实 LLM/地图/天气的 P50/P95、token、成本与失败率需在冻结环境复测。SQLite FTS5 与向量检索均未实现，不应对外宣称。
- v1 不做预订、支付、票务库存、多人实时协作或跨设备同步；模型结果不得替代官方开放、票价、天气与安全信息。

## 8. 目录

```text
travel-assistant-agent/
├── .env.example                  # 所有可选变量空占位，无真实密钥
├── .dockerignore                 # 排除密钥、移动端、文档、本地 DB 与缓存
├── docker-compose.yml            # 默认 SQLite API+Worker；postgres profile
├── migrations/
│   ├── README.md
│   └── 001_initial.sql           # 可重复 PostgreSQL 基线 DDL
├── infra/nginx.conf              # 可选 TLS/SSE 反代示例
└── backend/
    ├── app/
    │   ├── api_v1.py             # 冻结契约 REST/SSE 适配层
    │   ├── contract_*.py         # 契约 DTO、映射、记忆与 RAG 服务
    │   ├── graph.py              # 真实 LangGraph StateGraph 与编辑子图
    │   ├── worker.py             # DB 租约 Worker、取消、恢复与事务提交
    │   ├── providers.py          # LLM/AMap/Open-Meteo/RAGFlow adapters
    │   ├── budget.py             # 确定性七类预算
    │   ├── validation.py         # 日期/时间/来源/锁定/路线硬规则
    │   ├── orm.py / database.py  # SQLAlchemy 2 ORM 与可重复初始化
    │   └── main.py / migrate.py  # FastAPI app 与迁移入口
    ├── openapi_v1.json           # 冻结契约的运行时 JSON
    ├── scripts/                  # OpenAPI 导出、零 Key smoke、benchmark
    ├── reports/                  # 可复现 smoke 与性能实测输出
    ├── tests/                    # 单元/契约/集成/E2E/可靠性/安全
    ├── Dockerfile
    ├── pyproject.toml
    └── requirements.txt
```
