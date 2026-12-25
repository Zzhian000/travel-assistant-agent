# 上线 v1 契约对齐摘要

> 给 FastAPI 与 Android 的一页式开工说明｜2026-12-25  
> 机器可读事实源：[api-v1.yaml](api-v1.yaml)｜设计与边界：[launch-v1.md](../architecture/launch-v1.md)、[memory-and-rag.md](../architecture/memory-and-rag.md)

## 1. 先冻结的 10 个不可变约定

1. **模式由部署固定**：`APP_MODE=demo` 默认无 Key 可跑，所有结果标演示来源；`APP_MODE=live` 用真实 provider，缺必需依赖时 `/ready` 为 503，不静默拿 seed 冒充实时。响应中的 `mode/degraded/status` 必须如实填写。
2. **匿名认证头**：普通 API 用 `Authorization: Bearer <access_token>`；服务端从 token 推导 `session_id/device_scope_id` 并验对象归属。只有 `/auth/anonymous` 无用户 Bearer，续期用 `X-Device-Credential`。
3. **对象归属与清除**：`session_id` 是清除边界，`device_scope_id` 是长期记忆归属。资源不属于当前 scope 返回 404（单条记忆 `DELETE` 为防枚举而幂等返回 204）；`DELETE /sessions/{session_id}` 在同一事务中提交删除栅栏（scope 置不可写并切换/递增删除 epoch）、吊销凭据、撤销活动任务，再后台清理整个 scope 的行程、任务、事件、证据、记忆、任务 `graph_state`（契约兼容类别名 `checkpoints`，不代表官方 Checkpointer）、缓存和幂等正文。回执成功即表示逻辑栅栏已生效：任何在途 HTTP 请求、Worker、research/RAG 分支、缓存或幂等写入携带旧 epoch 都必须回滚/丢弃，不得在回执后重新提交任何旧 scope 数据；`pending_cleanup` 只表示物理清理尚未完成。
4. **版本只追加**：已确认计划只来自不可变 `plan_versions`。首次规划提交 v1；确认提案提交 `current+1`；恢复历史版本也提交 `current+1` 并写 `restored_from`，不原地移动或删除历史。
5. **确认前不生效**：编辑任务只产出 ready 提案；`confirm` 才提交新版本。`confirm/reject/restore` 不调用模型。未确认提案、任务草稿和 SSE 文本不得覆盖 `current_plan_version`。
6. **版本与状态冲突分工**：计划用强 ETag `"plan-N"` 与 `If-Match`；不匹配返回 **412**。提案/任务/幂等键的状态冲突返回 **409**。记忆编辑用 `"mem-N"`，不匹配返回 **412**。不存在用 409 代替 412 的兼容分支。
7. **写请求幂等**：契约标注的 POST/DELETE/PATCH 必须带 `Idempotency-Key`（16–128 字符）；键作用域是 `scope + method + route template + key`，保留至少 24 小时。同键同请求返回原状态与业务字段；同键异请求返回 409。预先把意图和键写入 Keystore AES-GCM 加密的本地状态文件 `assistant_state.enc`，进程被杀后可重放。服务端规范化请求指纹为 `sha256:<64位小写hex>`（71 字符），数据库列必须为 `VARCHAR(80)+`/`TEXT`，不能截断为 64。删除、替换、撤回或到期清理长期记忆时，必须同步清除/不可逆脱敏包含其正文的幂等响应，旧键重放不得回显已删内容。
8. **统一错误信封**：所有非 2xx/304 都返回 `{error:{code,message,user_message_key,retryable,trace_id,details?,field_errors?}}`。Android 按 `code` 和字段分支，不解析 `message`；服务端不返回栈、提示词、raw provider payload。
9. **SSE 不是事实源**：任务/提案/版本快照才权威。SSE `id=seq` 幂等重放；客户端先 GET 快照，再带 `Last-Event-ID`（或 `after_seq`）续传；缺号/未知事件/矛盾时重拉并对账，终态后不重连。
10. **命名与金额**：公共字段严格按 OpenAPI；金额用整数最小货币单位 + ISO 4217 `currency`。未知价格必须是 `null`/`price_status=unknown`，不能写 0。日期用 RFC 3339/date，计划本地时间窗用 `HH:mm` + 目的地时区。

## 2. 状态机（前后端必须使用同一枚举）

```text
Task:
queued -> running -> succeeded
                   |-> failed
                   |-> cancelled
                   |-> awaiting_input -> queued/running
                                         |-> expired
                                         |-> cancelled

Proposal:
generating -> ready -> confirmed
     |          |----> rejected
     |          |----> expired
     |          |----> superseded
     |----> failed
     |----> cancelled
```

- 任务终态：`succeeded / failed / cancelled / expired`；不可逆。`cancel_requested_at` 不是终态，取消接口 202 不等于已取消。
- 编辑任务在 `queued / awaiting_input / running` 任一阶段取消时，必须同步把对应 `generating` 提案置为 `cancelled`、释放 trip 的活动任务/提案约束并写 `task.cancelled`；不得留下永不过期的 `generating` 记录。
- 澄清提交使用稳定 UUID `answer_id`；成功后复用同一 `task_id`、`thread_id=task_id`。任务已继续或等待过期返回 409。
- 提案 `ready` 不占 Worker；默认 1 小时过期（`PROPOSAL_TTL_SECONDS=3600`，响应以 `expires_at` 为准）。一个 trip 同时最多一个活动任务；新生成请求接受时旧 `ready` 提案原子 `superseded`。
- 取消与完成竞争由数据库先提交者决定：版本提交成功则取消返回 409/原终态，绝不回滚版本。
- 编辑生成任务的事件终态是 `proposal.ready` 或 `proposal.failed`。之后的确认/拒绝不再追加到已终态任务流，由响应 + 最新提案/旅行快照同步。

## 3. 必做端点清单

路径均含 `/api/v1`；请求/响应字段以 [api-v1.yaml](api-v1.yaml) 为准。

| 端点 | 认证 | 成功状态 | 后端必做语义 | Android 必做处理 |
| --- | --- | --- | --- | --- |
| `POST /auth/anonymous` | 首次无；续期 `X-Device-Credential` | 201/200 | 建/续同 scope；凭据只存哈希 | Keystore 保存凭据；`not_asked` 不读写长期记忆 |
| `POST /trips/plan` | Bearer + Idem | 202 | 建 task + trip + queued 事件；缺字段留给澄清 | 先保存键与草稿；按 `status_url/events_url` 跟踪 |
| `GET /tasks/{task_id}` | Bearer | 200 | 返回权威状态、阶段、中断、错误、`last_event_seq` | 冷启动/缺号/终态先查此接口 |
| `GET /tasks/{task_id}/events` | Bearer | 200 SSE | 持久 seq 重放 + 追尾 + 心跳；归属检查 | OkHttp 流、`Last-Event-ID`、退避、终态停连 |
| `POST /tasks/{task_id}/clarify` | Bearer + Idem | 202 | 校验 interrupt/状态；同 answer 幂等；恢复同任务 | 结构化问题卡；成功继续原任务与游标 |
| `POST /tasks/{task_id}/cancel` | Bearer + Idem | 202 | 持久取消意图；终态条件更新；编辑任务取消同步关闭 proposal 并释放 active constraint | 202 只显示“取消中”，等待终态/快照 |
| `GET /trips/{trip_id}` | Bearer | 200/304 | current 或 `?version=N` 不可变快照；返回 `ETag` | 只在核对此响应后更新已确认行程 |
| `GET /trips/{trip_id}/versions` | Bearer | 200 | version 降序分页摘要 | 历史列表；大快照按 `snapshot_url` 懒取 |
| `POST /trips/{trip_id}/edit-proposals` | Bearer + Idem | 202 | `base_version` + instruction/ops；建 task/proposal | 保存提案意图；同时只允许一个活动任务 |
| `GET /trips/{trip_id}/edit-proposals/{id}` | Bearer | 200 | 返回 ready 候选、diff、预算差、锁定/校验 | 明确区分当前版本与待确认候选 |
| `POST .../edit-proposals/{id}/confirm` | Bearer + Idem + If-Match | 200 | 原子写新版本/指针/提案终态；重放同版本 | 响应/快照对账后才切 UI；处理 412/409 |
| `POST .../edit-proposals/{id}/reject` | Bearer + Idem | 200 | 只置 rejected；当前版本不变 | 成功/重复终态均回当前行程 |
| `POST /trips/{trip_id}/versions/{version}/restore` | Bearer + Idem + If-Match | 201 | 创建新恢复版本、记录 `restored_from` | 作为新版本对账，不本地回写旧快照 |
| `GET/PUT /memories/consent` | Bearer / +Idem | 200 | 按类别授权/撤回；即时推进版本与缓存失效 | 首次清晰询问；撤回不等于自动删除 |
| `GET/POST /memories` | Bearer / +Idem | 200 / 201或200 | 仅返回长期记忆；显式来源、revision、TTL；精确去重；`paused/consent=false` 和 working memory 不占长期写入配额、不阻断规划 | 展示“记住了什么/为何/何时过期”；拒绝授权仍可规划 |
| `DELETE /memories?confirm=true` | Bearer + Idem | 200 | 清全部长期记忆；立即不可召回并后台物理清 | 收到回执后刷新记忆页；另行提示工作/行程数据仍在 |
| `PATCH/DELETE /memories/{memory_id}` | Bearer + Idem；PATCH +If-Match | 200 / 204 | 编辑递增 revision；删除幂等且不可召回；删除同时清除/脱敏含正文的幂等响应，原键重放不得回显 | 编辑冲突 412 时拉最新；删除后移出本地缓存 |
| `DELETE /sessions/{session_id}` | 有效 Bearer + Idem | 200 | 仅有效未过期/未吊销凭据可执行破坏性清除；全 scope 逻辑清除、吊销凭据、写删除回执 | 收到回执后删除 `assistant_state.enc` 并清空 `TokenVault` 密文与 Keystore 密钥；失败进入受限重试 |
| `POST /rag/search` | Bearer | 200 | 受控片段、来源/版本/有效期、degraded/fallback；选择 ragflow 但配置不完整时回退必须标 `degraded=true/fallback_from=ragflow` | 只把 RAG 知识作证据；实时事实显示“暂无/待核实” |
| `POST /rag/ingest` | AdminBearer + Idem | 202 | 校验许可/审核、版本化入库、影子发布 | Android **不得**持有 token 或调用 |
| `GET /rag/ingestions/{id}`、`POST .../retire` | AdminBearer | 200 | 查入库状态；下线后新检索失效并推进 index_version | Android 只消费搜索结果状态 |
| `GET /health`、`GET /ready` | 无 | 200；ready 可 503 | 存活/就绪分离且无秘密；demo 无 Key 可 ready。canonical checks：`database/migrations/worker/memory/rag_local/llm/maps/weather`，均为真实探针；SQLite+inline 与 PostgreSQL+外部 Worker 共用语义 | 启动诊断展示模式/能力，不显示内部 URL、密钥或数据库信息 |

## 4. 核心 Schema 与客户端持有字段

| Schema | 服务端真相/约束 | Android 最小持有 |
| --- | --- | --- |
| `AnonymousAuthResponse` | `access_token/device_credential/expires_at/session/memory_consent` | `TokenVault` 用 Keystore AES-GCM 密文保护凭据；加密状态文件存 session ID 与到期时间；不显示 token |
| `TripBriefInput` | 允许部分字段；缺目的地、日期、人数、预算/口径等由澄清补齐 | 加密状态文件存用户草稿、inferred/defaulted 标记；保存本地≠建版本 |
| `TaskSnapshot` | `status/status_version/current_stage/pending_interrupt/error/last_event_seq/resource_refs/mode/degraded` | 本地只存任务 ID、快照摘要、游标与资源 URI |
| `ItineraryPlan` | `plan_version/idempotent source/restored_from`；days/items、七类预算、evidence IDs、warnings、validation | 结构化渲染；未知值显示 `—/待核实`；不把自由文本当行程真相 |
| `BudgetSummary` | `lines` 恰好七类；`total_known/unknown_count/budget_gap/within_budget` 分开 | 有未知项时 `within_budget=null`，不能显示“预算满足” |
| `EvidenceItem` | `source_type/source_class/provider/retrieved_at/valid_until/status/mode/degraded` | 可打开来源详情；种子/估算/实时/待核实标签不可丢 |
| `EditProposal` | `base_version/etag/status/candidate/diff/validation/expires_at` | 只进 proposal state；候选不能写入 committed plan |
| `VersionSummary` | `version/source_kind/restored_from/is_current` | 历史列表；从不原地 mutate 本地缓存的旧版本 |
| `Memory` | `kind/key/value/source/confidence/importance/TTL/revision/etag`；`key` 必须匹配 `^[a-z][a-z0-9_]{1,63}$`，自动 episodic key 也不得使用冒号 | 显示来源、摘要、有效期；编辑带旧 ETag，删除清缓存 |
| `SseEventEnvelope` | `task_id/seq/event/node/ts/payload/trace_id/attempt` | 只消费已知类型与白名单字段；未知类型重拉快照 |
| `ReadyResponse`（503 时为 `ErrorEnvelope.error.details`） | `mode/degraded/checks/capabilities`，无密钥/内部 URL | 仅设置/诊断页展示，用于解释 demo/live 与缺口 |

## 5. 幂等、并发与恢复实现清单

后端：

- [ ] 建任务、建记忆、删除等先落幂等记录/唯一键；同键并发由 DB 约束兜底，不靠“先查后写”。
- [ ] 建任务、写版本、置任务/提案终态、终态事件同一事务；提交前不可从 SSE 看到。
- [ ] 完成规划用 `unique(created_by_task_id)`；确认用 `unique(source_proposal_id)`；cancel/confirm/expire 用条件更新。
- [ ] queued/awaiting/running 编辑取消与 proposal=cancelled、active constraint 释放同事务；取消后同一 trip 可再次发起编辑。
- [ ] 删除栅栏与所有 scoped write 用同一锁序/epoch CAS 线性化；DELETE 先提交栅栏再返回成功，在途已鉴权请求、research 分支、worker 落库、cache/RAG 索引与幂等响应写旧 epoch 均失败；清除回执后不存在可再提交/可见的旧 scope 数据。
- [ ] Worker 租约 + attempt fencing + 数据库 `graph_state`；当前由 `finish_node` 记录 `node.finished` 与指标，领域变化/`graph_state` 在任务边界及提交事务中持久化，重启从任务边界恢复；不宣称全量单事务原子性或 LangGraph 官方逐节点 Checkpoint 重放；只读外调有限重试。
- [ ] SSE 从持久 `task_events` 读取，`unique(task_id, seq)`；终态后 7 天保留；Redis 只能做 wakeup。
- [ ] 删除先逻辑不可访问并推进 watermark/缓存失效，再后台物理清除；单条删除、全量清除、兼容 `/memories` 批量撤回/替换、到期自动清理与 session 清除均需同步清除或不可逆脱敏幂等响应正文，旧键重放不得回显已删内容；失败重试并告警。
- [ ] 过期/吊销/已清 Bearer 不得执行 DELETE `/sessions/{id}`；删除授权检查与普通认证一致，仅授权窗口内可重放已完成删除的幂等回执。
- [ ] 长期记忆配额取运行配置，只约束长期记忆写入；working memory、paused、consent=false 和未授权类别不得阻断规划。
- [ ] 模型请求一旦发出，超时/断连/坏 JSON/缺 usage 均按预留量保守记账；未发出才释放预留。
- [ ] 所有 RFC 3339 时间先规范化 UTC 再存储/比较；naive+aware 混用或非法窗口返回 422，禁止直接 compare 或剥离正确时区偏移。
- [ ] 幂等请求指纹使用 `sha256:<64位hex>` 71 字符格式，ORM 与 PostgreSQL/SQLite 迁移列均为 `VARCHAR(80)+` 或 `TEXT`，并有超 64 字符写入回归。
- [ ] 时效识别覆盖中英文天气/雨雪/票价/开放/库存同义词，并按 fail-closed 处理未知表达；命中或不确定项不得标 `not_time_sensitive`。

Android：

- [ ] 每次用户动作生成并持久化幂等键；收到结果前不换键；重试复用同键与同 canonical body。
- [ ] 冷启动：`PENDING_DELETE → GET task → GET trip/proposal → SSE`；不能只依赖上次 SSE。
- [ ] `seq` 去重/连续性检查；缺号、乱序、未知事件、终态与快照矛盾时关闭流、重拉、再续传。
- [ ] 确认/恢复前持久化意图；412 重新拉 current 与提案 diff，不静默合并；409 按当前状态收敛。
- [ ] `assistant_state.enc` 与 `TokenVault` 密文只保存契约允许字段；删除回执后轮换/删除密钥并清除文件与 SharedPreferences，离线删除阻断旧数据继续使用。

本地 RAG 口径：当前为数据库业务表 + 应用层 BM25-style 与元数据过滤，中文规范化词元由应用层可复现实现；不依赖 SQLite FTS5 虚表，也未启用本地向量模型。RAGFlow、embedding、rerank 均为可选 provider。

同意记录口径：公开 DTO/ORM 使用 `consent_version`、`policy_version`、类别开关与时间，不定义 `consent_id`；任何类别变化递增 `consent_version` 并使召回缓存失效。

## 6. 错误分支速查

| 场景 | HTTP / `code` | 客户端行为 |
| --- | --- | --- |
| 缺/过期/已清 token | 401 `AUTH_REQUIRED/AUTH_INVALID/SESSION_EXPIRED/SESSION_CLEARED` | 普通状态用设备凭据续期；已清 scope 不得恢复旧数据 |
| 非当前 scope / 资源已清 | 404 `RESOURCE_NOT_FOUND`（单条记忆 DELETE 仍 204） | 清理本地失效引用，不枚举重试 |
| 未授权写/读某类记忆 | 403 `MEMORY_CONSENT_REQUIRED` | 打开授权说明；未同意时保持仅当前会话 |
| 同键异请求 | 409 `IDEMPOTENCY_KEY_REUSED` | 生成新键仅用于新意图；不自动重发原 body |
| 已有活动任务 | 409 `ACTIVE_TASK_CONFLICT` + `current_task_id/status` | 跳转/恢复现有任务 |
| 澄清过期/状态已变 | 409 `CLARIFY_EXPIRED/TASK_NOT_AWAITING_INPUT` | 拉任务快照；过期则引导新建任务 |
| 任务已终结 | 409 `TASK_NOT_CANCELLABLE` | 以快照终态为准；成功则对账版本 |
| 提案过期/被替代/非 ready | 409 `PROPOSAL_EXPIRED/SUPERSEDED/STATE_CONFLICT` | 标“未应用”，保留当前版本；按意图重新生成 |
| 已取消编辑的提案/任务 | 409 `PROPOSAL_STATE_CONFLICT/TASK_NOT_CANCELLABLE`（视动作） | 以 task/proposal 快照核对 cancelled；应可重新发起编辑，不得停留 generating |
| 计划版本不匹配 | 412 `PLAN_VERSION_CONFLICT` + latest | 展示新旧差异/未应用，要求用户重新选择 |
| 记忆编辑冲突 | 412 `MEMORY_VERSION_CONFLICT` | 拉最新记忆并让用户确认，不后写覆盖 |
| Schema/跨字段错误 | 422 `VALIDATION_ERROR` + `field_errors` | 字段级提示；不要重试同 body |
| 限流/依赖不可用 | 429/503 + `Retry-After` | 仅在 `retryable=true` 时有上限退避；保留草稿和幂等键 |

## 7. Mock、本地 RAG 与真实 Provider 降级规则

| 条件 | 必须返回/表现 | 禁止行为 |
| --- | --- | --- |
| `APP_MODE=demo`，无任何 Key | `/health` 200；`/ready` 200/`mode=demo`/`degraded=true`；规划可完成并标 `source_class=seed_demo` | 不访问真实模型/路线；不宣称实时 |
| demo 查询实时天气/票价/当前开放（含“会下雪吗 / 需要买票吗 / is the museum open”及同类中英文表达） | 任务/证据 `unavailable`、`degraded=true`；“暂无实时数据”；未知时效表达按 fail-closed 归入本行 | 不从 seed RAG 生成确定事实；不得误标 `not_time_sensitive` |
| `APP_MODE=live` 缺必需 Key | `/ready` 503 的统一错误信封中列 capability 错误码；不接受会假成功的任务 | 不静默降级为 demo |
| `live` 的 RAGFlow 不可用，本地有同 manifest 静态库 | `degraded=true`、`fallback_from=ragflow`、`retrieval_mode=local/local_seed`、保留真实引用 | 不伪装成 RAGFlow 结果；无覆盖不补造 |
| `live` 选择 `RAG_PROVIDER=ragflow` 但缺配置 | `/ready` 报缺失 capability；搜索若回退本地必须 `degraded=true/fallback_from=ragflow` | 不得把配置不完整的回退标成 `degraded=false` |
| `live` 实时 tool 部分失败 | 与硬约束无关项可标 `unverified/unavailable` 并继续；关键事实缺失可 `PROVIDER_UNAVAILABLE`/可控失败 | 不改写已完成证据、不用模型猜值 |
| 两轮修复后仍违硬约束 | 任务 `failed`；返回 `unmet_constraints/partial_refs`；不建已确认版本 | 不返回 `plan.completed` 或伪装成功 |
| 编辑任务成功 | `proposal.ready`、当前版本不变；确认后才有 vN+1 | 不在 `proposal.ready` 时改 Trip.current |
| 用户拒绝记忆授权 | 仍可规划、查看/编辑/删除；只不启用跨任务召回/写入 | 不把当前会话输入静默长期保存 |

## 8. 两端联调 Definition of Done

- **契约测试**：从 `api-v1.yaml` 生成/校验 DTO；后端响应通过 Schema；Android fixture 使用同一枚举与错误码；OpenAPI 3.1 validator 通过。
- **固定样例**：表单首次规划、缺字段澄清恢复、取消/完成竞态、编辑 ready→确认、拒绝、过期/替代、412、409、恢复版本、记忆拒绝/授权/编辑/删除/清除、会话清除、RAG seed/fallback、SSE 重放。
- **删除并发夹具**：规划已过鉴权、worker 已过节点边界、research/RAG 外部调用已发出、memory/cache 写入进行中时同时执行 session 清除；回执后旧 epoch 的所有提交均失败且不可查询/召回。
- **演示路径**：无 Key 本地启动 → Android 主流程 → 确认版本 → 编辑提案 → 拒绝或确认 → 恢复 → 清除；每一步都能从服务端快照复核。
- **性能口径**：记录首次规划/编辑 P50/P95、模型与工具调用、token、缓存命中、RAG top-k/rerank、修复次数与降级率；正确性门禁不通过时不得发布加速对比结论。
