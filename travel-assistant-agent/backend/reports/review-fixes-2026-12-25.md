# 第二轮、第三轮独立复审与架构 QA 修复报告

日期：2026-12-25  
范围：`backend/`、`migrations/001_initial.sql`、`infra/nginx.conf`；未修改 `android/` 与 `docs/`。

## 结论

第二轮 7 项 P1、第三轮 5 项 P1，以及架构 QA 的 6 项 P1（P1-06 与第三轮模型 token 异常记账合并）均已修复并有自动化回归；两轮全部可修 P2 已关闭。PostgreSQL 已完成 URL 编码、Compose、DDL 与静态事务路径验证，但本机仍无法执行真实 PostgreSQL 运行验收。最终全量测试为 **115 passed**，ruff、冻结契约、smoke、惰性默认入口的真实 uvicorn、benchmark 与 Compose config 均通过。

## P1 修复

### P1-1 认证幂等重放跨续期

- `POST /auth/anonymous` 重放已吊销/已被续期替代的旧 `K1` 时返回 `409 SESSION_REPLAY_SUPERSEDED`，不撤销当前 active session，也不返回吊销 token。
- 同一 active session 的幂等重放仍安全轮换当前 token；clear/expired 仍返回明确 401。
- 回归：`test_stale_initial_auth_replay_after_renewal_returns_409_without_revoking_current`。

### P1-2 兼容 `PUT /memories` 绕过分类 consent

- 兼容批量写入先整批校验长期记忆总开关、逐项 `kind` 与 `category_allowed`，再执行 clear/replace/write；写入使用单事务、末尾仅一次 `commit()`。
- 未授权类别返回 `403 MEMORY_CONSENT_REQUIRED`，批内已允许项同样回滚，不产生部分写入。
- 回归：`test_compat_memory_put_enforces_category_consent_and_batch_atomicity`。

### P1-3 空行程与时间窗静默截断

- `validate_plan` 增加硬规则 `no_itinerary_items` 与 `duration_time_mismatch`。
- 调度器不再把同一天结束时间静默截到窗口终值；`repair_plan` 对必去/锁定项显式缩短 `duration_minutes`、重写起止时间并记录 `repair_actions`，否则校验失败。
- 回归：全天无候选时任务 `failed/NO_ITINERARY_ITEMS`；18:30–19:00 晚到早返的西湖项显式缩短为 30 分钟并带复核记录。

### P1-4 规划图 RAG 旁路与缓存失效

- 规划图删除旧 `RagService.search_owned` 调用，统一走 `search_contract`。
- 规划缓存键包含 RAG index digest（manifest/version/retire/checksum/updated_at），缓存上下文包含 provider version；ingest/retire 在同一事务内删除 `rag:%` 缓存。
- 证据保留逻辑 `document_id`、版本、`source_class`、`authority`、`retrieved_at`、`valid_until` 与 `freshness`。
- 回归：首次规划引用、retire 后即时从搜索消失且新规划不再引用旧缓存。

### P1-5 Live readiness 与时效标签

- `/ready` 与 `/rag/status` 使用统一 SQL 条件：approved、未 retired、有效时间窗、live 排除 `seed_demo`；live 只有 seed 时 `local_documents=0`、`rag_ready=false`、`checks.rag.status=degraded`。
- 所有模式的天气、票价、开放/营业、库存等查询均返回 `time_sensitive_fact_status=unavailable` 与 `degraded=true`；静态 RAG 仅标 `static_reference`。
- 回归：live 空索引就绪信号、ingest 后统计、时效查询及规划图 evidence 元数据。

### P1-6 RAGFlow 治理与 ingest 元数据闭环

- 服务端拒绝 draft、过期、倒置有效期与 live `seed_demo`；freshness 按当前时间重算，不信任 provider 自报 `live`。
- RAGFlow search 传真实 `metadata_condition` 并客户端二次过滤；自入库写入并回读验证 title、logical ID、version、source、license、authority、valid window、review status、city、categories、manifest 与 checksum；回读不一致即失败。
- 回归：draft/expired/seed 拒绝、mock RAGFlow ingest→metadata update/readback→retrieval 的完整往返、filter 条件与逻辑 `document_id` 保留。

### P1-7 模型总 token 硬上限

- `TaskBudget.reserve_model()` 在调用前以 `min(llm_max_output_tokens, remaining_total)` 预留；剩余低于最小输出即阻断并回退 deterministic local。
- 预留/完成通过租约 fencing 持久化；并发分支共享同一线性化锁与持久计数；重启恢复将中断的 in-flight token/call 保守计入。
- usage 缺失时按预留量保守记账；已从响应读到 usage 的超预留或解析失败调用仍按实际用量记账，避免后续继续突破上限。
- 回归：100 总/90 已用后第二次拒绝；并发两分支仅一个获得 100；中断恢复保守；120 超预留与缺失 usage 场景。

## P2 修复

### P2-1 记忆有效期与分页

- `memories` 增加 SQL `valid_from/valid_until` 列及索引；列表先在 SQL 过滤 `expires_at/valid_from/valid_until`，再按 `(updated_at desc, memory_id desc)` keyset 分页。
- 创建/PATCH 拒绝 `valid_until <= valid_from`、已结束时间窗与超 TTL 上限，并统一规范化 UTC。
- 回归：倒置/过去窗口 422、三行两页无重复无漏行、UTC 偏移持久化。

### P2-2 编辑取消终态事件

- 编辑取消的所有终态路径统一写 `task.cancelled`、`error_code=cancelled`，并同步关闭 generating 提案；不再写 Android 未映射的 `proposal.failed`。
- 覆盖执行前、图边界、`_finalize_cancelled` 与重试/超时终结路径。
- 回归：普通编辑取消与“取消后异常进入 retry finalizer”两种路径。

### P2-3 过度声明与契约同步

- `backend/openapi_v1.json` 已从最新 `docs/contracts/api-v1.yaml` 重新生成；新增 `scripts/export_openapi.py --check` 只读门禁并在测试中执行。
- `backend/README.md` 明确：未使用官方 LangGraph Checkpointer，任务边界恢复 `graph_state`/领域状态/预算，不宣称逐节点 checkpoint 重放；同意记录字段为 `consent_version`。

### P2-4 Nginx 413

- `infra/nginx.conf` 的 1 MiB 边缘限制配置 `error_page 413` 命名 location，返回同结构 JSON `ErrorEnvelope(REQUEST_TOO_LARGE)`、CORS、`Retry-After`/`X-Request-ID` 暴露与 `nosniff`。
- 静态断言已加入回归；本机未安装/启动真实 Nginx 二进制。

### P2-5 Amap 路线模式

- walking/driving/taxi/public_transit/metro/bus/rail 分别映射 walking/driving/transit 公开 API；mode 进入路线缓存键与 provider version。
- 不支持模式明确 warning 并降级为 `demo_buffer`，记录 `requested_mode` 与 `supported_mode=false`。
- 回归：walking 缓存命中、driving、public_transit 与 unsupported cycling。

### P2-6 PostgreSQL

- Compose 使用离散 `DB_HOST/DB_PORT/DB_USER/DB_PASSWORD/DB_NAME`，由 SQLAlchemy `URL.create` 编码 `@ : # / % ?` 等密码字符；默认 SQLite 保持零配置。
- 已验证默认与 `postgres` profile 的 `docker compose config`、特殊字符密码渲染、URL 解析、重复执行 DDL 与静态 SQLAlchemy 路径。
- 本机未运行 Docker daemon/PostgreSQL，真实 PostgreSQL 迁移、并发确认与限流运行验收留给后续 CI/环境。

## 第三轮独立复审修复（R3）

### R3-P1-1 Live+SQLite 并行 research 写锁

- research 分支不再触碰主 planning Session 或带持久化回调的共享预算。每个分支使用独立短事务 Session 与提前复制参数；ToolCache/Evidence 写入经进程内 serializer 与 `BEGIN IMMEDIATE` 提交，预算回调用确认队列转交主线程，以独立短生命周期 Session 串行做 lease/预算 fencing 提交。
- 真实延迟 provider 回归覆盖 `tool_concurrency=1/2/3`、lease 30s/2s、三路分支并发与 provider 失败；任务均在单次 Worker 执行内到达终态并正确提交 v1 或安全降级。

### R3-P1-2 到期 RAG 缓存

- 规划缓存键加入静态/当前有效索引摘要与分钟时间桶；缓存 `expires_at` 裁剪为 `min(now+cache_ttl, valid_until)`；命中前复核有效期、retire、source class 并重算 `freshness=static_reference`。
- 回归覆盖入库 → 首次规划 → 越过 `valid_until` → 直接检索为空 → 第二次规划不再引用。

### R3-P1-3 RAGFlow retire 与远端治理

- 新增 RAGFlow `deactivate`/metadata retire/delete 补偿与回读验证；retire 先确认远端停用/删除，再提交本地状态。
- RAGFlow 搜索结果返回前按 logical ID、version、checksum、manifest、source、license 回查本地当前 approved/有效期；本地 retired/expired 强制拒绝，即使远端仍返回旧 approved snapshot。
- 回归覆盖 ingest → 首次检索/evidence → retire → 远端元数据验证 → 强制陈旧远端 snapshot 下 `/rag/search` 与规划图均不再返回。

### R3-P1-4 自然语言时效与 raw_text/hybrid

- 时效识别扩展中英天气、降雨、温度、票价、开放/闭馆、库存、预约、交通等词族，并对现在/今天/明天/周末/current/tomorrow 等时间词 fail-closed。
- 规划图 RAG 查询纳入 `raw_text`、目的地、偏好、必去/避开、硬约束、无障碍/饮食与到离约束；回归覆盖“明天会下雨吗/降雨/明天下雨/Will it rain tomorrow/现在开放吗”及 hybrid `raw_text`，结果只标 `static_reference/unavailable`。

### R3-P1-5 模型异常 token 记账（与 QA P1-06 合并）

- 调用前预留值立即作为保守账本；仅在响应明确返回较低 usage 时下调。ReadTimeout、5xx、坏 JSON、内容解析失败与空/无效 usage 均按预留量或已观测高值结算，over-reservation 按实际高值记账并计入超预留。
- 回归覆盖 timeout、HTTP 500、非法响应 JSON、坏内容 JSON、空 usage、150 超 100 预留与并发共享计数；失败后第二次请求在调用前被阻断。

### R3-P2-1/2/3

- `/ready` 与 `/rag/status` 对 RAGFlow 执行最多 2 秒的 retrieval probe，区分 healthy、degraded/fallback 与未配置；不可达时不再报告 `ready=true`。
- RAGFlow ingest 走 staging → readback → approved → readback；失败执行 retired/delete 补偿，无法确认时返回 `503 RAGFLOW_CLEANUP_PENDING`，不提交本地版本，也不返回 completed。
- 本修复报告已按当前设计文档状态更新；Android 残留 `local_fts5` 死值由前端 worker 修复并已确认清理，本 worker 未直接修改 `android/`。

## 架构独立 QA 修复

### P1-01 模块导入零 I/O

- `app.main:app` 改为惰性 ASGI 代理，只有真实服务首次进入 ASGI 生命周期时才创建应用并初始化数据库；显式 `create_app(settings)` 仍可直接用于测试与工具。
- 空临时 cwd、未设置 `DATABASE_URL` 的子进程导入回归确认不创建 `data/` 或 DB；真实 `uvicorn app.main:app` 默认入口验证 health/ready/OpenAPI 正常。

### P1-02 会话删除鉴权

- `DELETE /sessions/{session_id}` 执行与普通认证一致的 cleared/revoked/expired 校验；过期、撤销与无效 token 均 401 且不清理 scope。
- 仅允许同一会话在有效窗口内成功删除后的完全相同幂等键重放无正文回执；clear 后新键拒绝，不重新执行或恢复状态。

### P1-03 编辑取消状态机

- queued/awaiting/running 及重试终结/内存清除等所有取消路径均在一个事务内将对应 proposal 置为 `cancelled`、释放 `active_key`、写 `task.cancelled`。
- 回归覆盖 queued、awaiting、取消/claim 双线程竞态；取消后新 edit 立即可创建。

### P1-04 记忆删除幂等正文清理

- 单条删除、全部清除与 consent 撤回将关联 memory POST/PATCH 幂等响替换为无正文 tombstone；旧键重放返回 `409 MEMORY_TOMBSTONED`，不重新暴露/复活内容。
- 回归扫描整张幂等表确认 sentinel 不存在，并验证单条、clear/receipt replay 与撤回后重放。

### P1-05 记忆配额

- 配额只统计当前已同意、有效、active 的长期记忆并使用 `MAX_MEMORY_ROWS`；paused、未同意、expired 与 working memory 不占额度。
- 自动 episodic 达到上限时跳过并保留已确认行程；测试验证 5000 条 paused 不阻断 planning、配置上限为 2 时第三活跃行 429、working/episodic 行为正确。

### P2-01 / P2-02 / P2-03

- 自动 episodic key 改为 `episode_<trip_id>_v<version>`，Pydantic 响应与冻结 OpenAPI Schema 均通过；旧 `trip:` 行在读取/重写时安全兼容。
- RAG ingest 的 naive datetime 明确按 UTC 解释，aware 与 `+08:00` 统一转 UTC；验证混合 naive/aware、倒置窗口 422 与 `+08:00` retire 保留真实 UTC 时刻。
- 显式 `RAG_PROVIDER=ragflow` 但配置不完整时，`/ready` 503 且 `/rag/search` 明确 `retrieval_mode=local`、`provider=local_bm25`、`degraded=true`、`fallback_from=ragflow`。

## 验证结果

| 检查 | 结果 |
| --- | --- |
| `ruff format --check app scripts tests` | `45 files already formatted` |
| `ruff check app scripts tests` | `All checks passed!` |
| `pytest -q -p no:cacheprovider`（显式临时 `DATABASE_URL`） | **115 passed, 103 warnings, 39.35s** |
| 契约测试 | **7 passed, 9 warnings** |
| `python scripts/export_openapi.py --check` | `in_sync=true`，`source_sha256=f80a51e041c728f391cbecd0c1f9cd6fe9f2572c87bb3f0b6d4dfd309f4dd957`，23 paths/27 operations，OpenAPI 3.1.0 |
| `python scripts/smoke.py` | passed，0 external keys，0 network calls，8/8 steps（显式临时 DB） |
| 真实惰性 `uvicorn app.main:app` | health ok，mode=demo，`/openapi.json` 200（23 paths）；未操作 PID 5256 |
| `python scripts/benchmark.py --samples 12` | 冷 P50/P95 `120.703/150.636ms`；热 `120.054/149.573ms`；模型调用 0；热缓存命中率 100% |
| Compose config | 默认 SQLite 与 `--profile postgres` 均 exit 0 |
| 架构 QA 独立探针（`qa_independent_probes.py`） | 8/8 项旧缺陷断言均已反转：queued edit cancelled、expired delete 401、episodic key Schema 通过、naive/aware 202、unknown usage 只发 1 次且记 100、5000 paused 规划成功、幂等无正文/409、incomplete RAGFlow 显式 fallback |

## 未覆盖边界与文档当前状态

- 未覆盖真实 PostgreSQL 运行、真实第三方 LLM/Amap/Open-Meteo/RAGFlow 网络调用与真实 Nginx 二进制运行；相关适配器通过确定性 mock、降级和静态契约测试验证。
- 本轮未对任何既有联调服务执行停止或重启；任务开始时指定 PID 5256，结束时系统查询该 PID 已不存在，仅检测到另一既有 uvicorn（PID 8424，port 18000）且未操作。请协调者重启/刷新 Android 联调后端后再验收新代码。
- 设计文档已由对应 owner 同步：`docs/architecture/launch-v1.md` 当前明确 `finish_node` 只写事件/指标并否认逐节点全量原子持久化；`docs/architecture/memory-and-rag.md` 当前写 `consent_version` 且明确无 `consent_id`、无 SQLite FTS5。第二轮报告中的“文档仍过度声明”段落已过时，本节已更正；本 worker 未修改 `docs/`。
- 冻结 `docs/contracts/api-v1.yaml` 已同步删除授权、编辑取消、memory key 与 RAGFlow fallback description；`backend/openapi_v1.json` 已重新导出并通过 `--check`，最新 `source_sha256` 为 `f80a51e041c728f391cbecd0c1f9cd6fe9f2572c87bb3f0b6d4dfd309f4dd957`。
- Android 的 `local_fts5` 死标签/默认值已由前端 worker 于 2026-12-25 07:56 清理并完成检索确认，现统一为 `local_bm25/local` + BM25-style；该变更不在本 worker 的写入范围。
