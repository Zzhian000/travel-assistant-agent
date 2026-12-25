# 旅游助手 Agent 上线 v1 架构

> 状态：实现与联调冻结稿（v1）｜日期：2026-12-25  
> 适用端：Android（Jetpack Compose）｜服务端：FastAPI + LangGraph  
> 配套契约：[API v1](../contracts/api-v1.yaml)、[开发对齐摘要](../contracts/contract-summary.md)、[记忆与 RAG](memory-and-rag.md)

## 1. 决策摘要

v1 的目标不是一次性接通所有供应商，而是交付一个**能启动、能演示、能构建、能恢复、能解释和控制数据**的 Android 首发闭环。Android 是唯一客户端；用户不登录，系统以匿名设备凭据隔离数据；用户明确同意后可以保存、查看、编辑、删除和清除长期记忆；规划与编辑证据来自受控知识库和实时工具，受控知识库以本地轻量 RAG 为必选基线，RAGFlow 为可替换 provider。

以下决策在 v1 中不可变：

1. **单一业务事实源**：已确认行程只来自不可变 `plan_versions`；PostgreSQL 是生产权威存储，开发环境默认允许 SQLite。LangGraph `StateGraph` 执行，任务表持久化 `graph_state`、租约/attempt 与领域状态，采用任务边界恢复；当前未接入 LangGraph 官方 Checkpointer，不宣称图内逐节点 Checkpoint 重放，也不让运行态替代领域表。
2. **LangGraph 显式状态机**：图、节点、迁移、预算和终态显式定义；模型只产出候选、结构化抽取和有限修复，不控制版本提交、权限或预算真相。
3. **规则先于模型结论**：日期、时间窗、交通衔接、锁定项、必去/避开、预算算术、证据有效性和版本提交由确定性代码判定。
4. **先提案、后提交**：任何改变已确认行程的修改都先生成 `ChangeProposal`；用户确认前当前版本不变。确认、拒绝、撤销和恢复不调用模型。
5. **证据与模式可见**：每个 POI/事实都能回到来源、采集时间、适用时间和状态；演示种子、静态知识、实时工具和用户输入不得互相伪装。
6. **无 Key 不阻塞、真实模式不伪装**：默认 `APP_MODE=demo` 以确定性适配器和种子数据完成主流程；`APP_MODE=live` 使用配置的真实 provider。演示数据不得冒充实时票价、天气或开放状态。
7. **接口以契约为唯一路径源**：[api-v1.yaml](../contracts/api-v1.yaml) 定义字段、状态码和事件；Android DTO 与 FastAPI Pydantic 模型从该契约校验，不各自另立命名。
8. **用户可控制**：拒绝长期记忆授权仍可使用当前会话；任何记忆写入均有来源且可管理；删除必须覆盖业务行、缓存、检索副本、任务 `graph_state` 和本地持久化。

## 2. 上线目标、范围与非目标

### 2.1 上线目标

- 本地/测试环境在无任何外部 API Key 时可直接启动，执行“匿名初始化 → 简报 → 规划 → 澄清 → 进度 → 校验/预算 → v1 → 编辑提案 → 确认/拒绝/撤销 → 清除”的可重复演示。
- 用户配置模型、地图/路线、天气、搜索等真实 provider 后，通过部署配置切换到 `live`；每个事实带真实 provider 与采集/有效期信息，失败时显式降级或阻断。
- Android 可生成 debug/release APK；Compose 页面、Keystore AES-GCM 加密整份 `assistant_state.enc`、`TokenVault` 密文 SharedPreferences、OkHttp REST/SSE 和记忆管理形成可运行闭环。
- FastAPI、Worker、数据库迁移、SSE 重放、幂等、版本并发和故障恢复可自动化验证；主流程不依赖内存中的单进程状态。
- 用户可管理匿名长期记忆和受控 RAG 使用边界；系统对“记住了什么、为什么、来自哪里、何时过期”给出可见解释。

### 2.2 v1 范围内

- Android 单端；无登录、无账号、无跨设备同步。
- 匿名会话与匿名设备作用域；匿名 access token 续期/轮换；清除后不可恢复。
- 表单、自然语言或混合旅行简报；缺关键字段时最多一次提出 3 个澄清问题。
- 首次规划异步任务、持久 SSE、取消、失败/超时、有限自动恢复和重试。
- 确定性约束校验、七类预算口径、证据引用、非阻断警告和可控失败。
- 局部/全局编辑均异步生成 `ChangeProposal`，展示 diff；确认后原子提交新版本；拒绝不改版本；撤销通过新增恢复版本保持审计链线性。
- `DEMO_MODE` 语义下的本地种子知识、确定性规划、模拟外部缺口标记；真实 provider 的 adapter 接口。
- 长期记忆最小集合：工作记忆仅任务内运行态；经用户同意的偏好、语义约束和情景摘要可长期保存；`perception` 连续感知与 `procedural` 技能库不在 v1。
- 受控 RAG：管理员/受控导入、版本化分块、应用层 BM25-style 本地 fallback、可选 RAGFlow、引用回链、缓存与下线。
- 基础观测、健康检查、备份恢复、灰度开关和回滚路径。

### 2.3 v1 非目标

- 登录、账号体系、用户画像跨设备同步、支付/下单/预订、票务库存承诺。
- 自由 ReAct/任意自主循环、自动浏览不受控网页、模型直接执行写操作、模型直接决定版本提交。
- 实时多人协作、A2A、跨语言多市场、复杂多城市长期旅行和完整行程导出分享。
- 连续位置/传感器感知、陌生人社交、广告推荐、行为画像或未经明示的推断。
- 以静态 RAG 提供“实时天气/票价/开放状态”；无实时 provider 时必须标为缺失、待核实或需要实时来源。
- 多租户 RBAC 管理后台。`rag/ingest` 只提供受控管理员入口和演示 token 边界，不是面向终端用户的管理系统。

### 2.4 成功标准

1. 主流程 E2E 在 `demo` 与至少一组 `live` 配置下通过。
2. 未确认提案改变当前版本的比例为 0；任何已提交计划都必须通过硬校验和确定性预算检查。
3. 相同幂等键、并发点击、Worker 重启和终端响应丢失不会创建重复任务、重复确认或重复版本。
4. SSE 断线、缺号和订阅前已完成均可通过快照 + 持久事件恢复；客户端从不把 SSE 当作唯一事实源。
5. 长期记忆拒绝授权、用户编辑、单条删除和全部清除均有自动测试；删除后无残留可召回内容。
6. 所有事实性计划字段都可回链到证据或明确标为 `unavailable/unverified`；“种子”“估算”“实时”标签可自动断言。
7. APK 构建、后端单元/契约/迁移/恢复/E2E 测试和观测指标基线全部留存产物。

## 3. 运行模式与 provider 拓扑

### 3.1 模式矩阵

| 能力 | `APP_MODE=demo`（默认，无 Key） | `APP_MODE=live` |
| --- | --- | --- |
| LLM | `DeterministicMockLLMAdapter` 返回固定 but 合法的结构化候选 | 配置的真实结构化 LLM；模型名、提示词版本、调用次数入审计 |
| 路线/天气/开放状态 | 本地 fixture，明确 `source_class=seed_demo`；未覆盖即 `unavailable` | 真实 provider；失败按节点必需性重试、降级或阻断 |
| 知识检索 | 本地 数据库业务表 + 应用层 BM25-style + 受审 seed 文档；`retrieval_mode=local_seed` | 本地受控库或 RAGFlow；`retrieval_mode=local`/`ragflow` |
| 长期记忆 | 完整读写与用户控制；仅来自本地规则/用户显式输入，默认可关闭 | 完整读写；只读召回，模型不直接写记忆 |
| 异步任务/SSE | 真实持久任务、事件和状态机；Worker 可用进程内本地实现，但契约不变 | 独立 Worker 或同镜像 Worker 进程；共享权威数据库 |
| 输出标签 | 全局 `degraded=true`、`provenance.demo_mode=true`，候选页显式“演示数据” | 按 provider/证据真实状态标注，不因 live 自动标为可信 |

模式由部署配置固定，不在单个请求中由客户端切换。`APP_MODE=live` 缺必需配置时 `/ready` 返回 `503` 与统一错误信封（脱敏检查结果位于 `error.details`），不会静默回落到演示事实；用户可在固定 demo 环境完成无 Key 演示。部分 provider 未配置时，`/ready` 列出 capability 状态；与硬约束无关的可选能力允许 `degraded`，必需能力缺失则该类任务在开始前明确失败并给出可行动错误。

### 3.2 建议部署拓扑

```text
Android (Compose)
  ├─ REST /api/v1 ───────────────┐
  └─ SSE  /tasks/{id}/events ────┤
                                 ▼
                        Reverse Proxy / TLS
                                 │
                         FastAPI API 实例
                   ┌─────────────┼──────────────┐
                   ▼             ▼              ▼
              Auth / BFF   Domain Services   SSE Reader
                   └─────────────┬──────────────┘
                                 ▼
                    Authority Store
            PostgreSQL (prod) / SQLite (dev)
       sessions, trips, tasks, task_events, proposals,
       plan_versions, evidence, memories, idempotency
                   ▲                    ▲
                   │ leases/events      │ read
            Agent Worker          Optional Redis
             (LangGraph)        cache/wakeup only
             │      │                 │
             │      └─ Memory service │
             ├─ Deterministic rules / budget / evidence
             ├─ Local RAG (应用层 BM25-style)
             ├─ Optional RAGFlow adapter
             └─ Optional live provider adapters
                (LLM / route / weather / search)
```

- **生产权威存储**：PostgreSQL 保存所有领域状态、任务租约、幂等记录、事件、版本与记忆；SQLite 仅是单机开发默认，使用同一仓储接口和事务不变量。
- **API 与 Worker**：同一代码镜像以 `api`、`worker` 角色运行；API 只创建/读取/迁移领域状态，不执行长模型调用。Worker 通过数据库租约抢占任务，完成后原子写结果和事件。
- **导入零副作用**：模块导入与 `create_app` 工厂构造只装配对象，不得创建或迁移数据库、写 seed、清理目录或启动后台任务；数据库初始化、迁移与 seed 只在显式启动/运维命令执行。
- **SSE**：API 从持久事件表按 `seq` 重放并追尾。Redis 若启用仅做唤醒/短期缓存，不作为事件真相或必需依赖。
- **本地 RAG**：与业务同库或小型 数据库业务表 + 应用层 BM25-style 检索；seed 文档随发布物版本化。RAGFlow 是独立可选服务，故障不影响 API 进程启动。
- **外部 provider**：只经服务端 adapter 访问；Android 不持有模型、搜索、RAGFlow 或管理员密钥。任何 MCP 工具均经静态白名单 registry 包装，MVP 内部节点直接调用 adapter，不为内部节点通信额外引入 MCP。

### 3.3 配置最小边界

- `APP_MODE=demo|live`、`DATABASE_URL`、`PUBLIC_BASE_URL`、`ANONYMOUS_TOKEN_TTL_DAYS`、`TASK_EVENT_RETENTION_DAYS`、`SSE_RETENTION_DAYS`、`IDEMPOTENCY_TTL_HOURS`、`MEMORY_RETENTION_DAYS`；权威配置表见 `docs/API_KEYS_AND_CONFIGURATION.md`。
- `LLM_PROVIDER`、`MAP_PROVIDER`、`WEATHER_PROVIDER`、`RAG_PROVIDER=local|ragflow` 及对应 URL/API Key；密钥只从 secret 注入。
- `RAG_ADMIN_TOKEN` 仅在受控部署中配置；Android 构建产物不得包含该值。
- 预算与超时上限：`LLM_MAX_CALLS_PER_TASK`、`LLM_MAX_OUTPUT_TOKENS`、`LLM_MAX_TOTAL_TOKENS_PER_TASK`、`TOOL_CONCURRENCY`、`TOOL_TIMEOUT_SECONDS`、`LLM_TIMEOUT_SECONDS`。地图使用规范变量 `MAP_PROVIDER`（`MAPS_PROVIDER` 仅为弃用兼容别名）；天气使用 `WEATHER_PROVIDER`/`OPEN_METEO_BASE_URL`，不读取 `WEATHER_API_KEY`。

### 3.4 `/ready` 可验证口径

`GET /api/v1/ready` 的 canonical `checks` 键固定为：

- `database`：执行真实 `SELECT 1`，capabilities 暴露脱敏 `db_dialect=sqlite|postgresql`；
- `migrations`：读取真实 migration ledger 并核对期望 head，不得固定返回 ok；
- `worker`：`INLINE_WORKER=true` 时检查同进程 Worker 存活；外部 Worker 模式检查持久心跳/可用租约，未运行不得伪装 ok；
- `memory`：检查权威 memory/consent 存储可读写且策略可用；
- `rag_local`：检查本地受控知识基线/种子与索引状态（`rag` 可作兼容别名，canonical 文档只使用 `rag_local`）；
- `llm`：demo 为 `mock`，live 为真实可用 provider；
- `maps`、`weather`：demo 为 `seed_demo`，live 检查各自真实 provider。

demo 默认返回 `200 + mode=demo + degraded=true`，上述 demo 状态必须与真实实现一致；live 缺失任一必需项返回 `503` 统一错误信封。响应只暴露状态、code、延迟、required 与脱敏 capability（如 `worker_inline`、`retrieval_mode`、`rag_ready`），不返回数据库 URL、密钥、内部端点。SQLite + `INLINE_WORKER=true` 是零配置开发/演示基线；PostgreSQL + 独立 Worker 是生产拓扑，均执行同一 readiness 语义。

## 4. 领域模型、标识与归属

### 4.1 标识

| 标识 | 格式/生成 | 语义与生命周期 | 客户端规则 |
| --- | --- | --- | --- |
| `device_scope_id` | 服务端生成的高熵不可枚举 ID | 匿名设备数据域；长期记忆、跨会话令牌续期和清除边界 | 不展示、不写入业务请求；仅服务端从 token 推导 |
| `session_id` | `sess_` + ULID/UUID | 一次匿名会话；令牌过期可续期，仍关联同一 device scope | 用于展示与清除；不信任客户端提交归属 |
| `trip_id` | `trip_` + ULID/UUID | 一次旅行及版本的稳定对象 | 重试/编辑保持；新建旅行才更换 |
| `task_id` | `task_` + ULID/UUID | 一次 Agent 执行；`thread_id=task_id`；新执行生成新 ID | 只按任务内 `seq` 消费事件 |
| `proposal_id` | `prop_` + ULID/UUID | 一次编辑提案；独立于 task 和 plan version | 终态后不复用 |
| `plan_version` | 从 1 递增的整数 | 已确认计划的不可变快照；恢复也生成新版本 | 不乐观覆盖，不作为本地草稿 ID |
| `memory_id` | `mem_` + ULID/UUID | 一条长期记忆；编辑递增 `revision` | 用 `If-Match: "mem-<revision>"` 编辑 |
| `evidence_id` | `ev_` + ULID/UUID | 一次规范化事实证据 | 计划只引用 ID 与值 |
| `request_id` / `trace_id` | 服务端生成并在响应返回 | 单次请求与全链路追踪 | 客户端可记录用于报障，不携带正文 |

`thread_id` 不在公共资源 URI 中出现，客户端不持久化它。客户端生成的 `answer_id` 为 UUID；`Idempotency-Key` 为 16–128 字符高熵字符串。

### 4.2 匿名认证与设备绑定

1. 首次启动在 Android Keystore 生成不可导出的设备绑定密钥，并生成非秘密 `installation_id`。应用调用 `POST /api/v1/auth/anonymous`。
2. 服务端创建 `device_scope_id` 与 `session_id`，返回高熵匿名 access token、设备凭据与过期时间。设备凭据只能以 Keystore 保护的持久形式保存在本机；服务端只存哈希。
3. 普通 API 使用 `Authorization: Bearer <access_token>`。令牌轮换/会话续期仍调用 `/auth/anonymous`，设备凭据只允许换取同一 scope 的新 token，不可访问其他 scope。
4. 服务端从 token 推导 scope/session，再对 `trip_id/task_id/proposal_id/memory_id` 做对象归属校验；查询或更新不属于当前 scope 的资源返回 `404`，避免枚举。唯一例外是单条记忆 `DELETE`：不存在/已删除/不属当前 scope 都幂等返回 `204`，既不泄露归属也不阻断离线删除重试。
5. 首次引导明确询问长期记忆授权。拒绝不影响规划；之后可按设置页变更。授权版本与时间写入会话。
6. `DELETE /sessions/{session_id}` 在同一删除栅栏事务中锁定 scope、吊销会话/设备凭据、递增/切换删除 epoch（或等价代际标记）、撤销活动任务并置 scope 为不可写；提交栅栏后才返回成功回执，后台再物理清理缓存、检索副本、事件与任务 `graph_state`。任何已认证但在途的请求、Worker、research 分支、幂等写入或缓存更新，在提交前都必须持同一 scope 锁或校验未变化的 epoch/active 标记；栅栏一旦提交，旧 epoch 的所有写事务必须回滚/丢弃，不能在回执后重新提交 trip、task、plan、evidence、working memory、缓存或检索数据。相同 `Idempotency-Key` 重试返回同一回执，不复活会话；再次初始化得到新 `device_scope_id`。
7. 删除类接口必须复用与普通接口相同的凭据有效性检查：已过期、已吊销或已清除的 access token 不得触发破坏性删除；用户需先用仍有效的设备凭据续期，或只能重放已完成删除的受限幂等回执，不能撤销当前 scope 或恢复旧数据。

无登录系统只提供**设备持有证明级**隐私边界，不等同于实名账户安全。丢失设备时不能通过账号找回；用户必须在设备上清除。生产必须使用 TLS、Keystore、短令牌、限流与凭据轮换。

## 5. 端到端主链路

### 5.1 首次规划

```text
启动
  → POST /auth/anonymous（得到匿名 token / session / 记忆授权状态）
  → 填写或口述 TripBrief（本地草稿）
  → POST /trips/plan + Idempotency-Key
  → 202 {task_id, trip_id, status_url, events_url}
  → GET /tasks/{task_id} 获取快照与 last_event_seq
  → GET /tasks/{task_id}/events（Last-Event-ID）
      → 缺关键字段：clarify.required / awaiting_input
          → POST /tasks/{task_id}/clarify + answer_id
          → 同一 task/thread 恢复，继续 SSE
      → 研究/规划/校验/预算/最多两轮有限修复
      → 成功后原子提交 plan_version=1、current pointer、task=succeeded、plan.completed
      → 客户端对账 GET /trips/{trip_id}
  → 展示行程、预算、证据、警告与数据来源模式
```

客户端提交后先渲染服务端快照；节点进度来自真实持久事件，不显示伪百分比。订阅前任务已完成时，仍先查任务再按终态对账，不永久等待 SSE。缺字段属于业务澄清，不返回泛化 `422`；结构损坏、未知枚举或非法日期格式返回 `422`。

### 5.2 图与阶段

最小 LangGraph 节点：

1. `normalize_input`：确定性规范化表单/文本；校验结构，识别必要澄清。
2. `load_context`：并行加载任务允许的长期记忆与受控 RAG；记录使用的 memory/evidence ID 与版本。
3. `research`：按城市、日期、约束和预算并行检索静态知识、路线/天气等工具；硬约束依赖的证据显式保留。
4. `plan`：一次结构化规划调用（demo 走确定性候选器），输出结构化草稿和 evidence 引用。
5. `validate`：确定性硬规则、开闭/时间窗、相邻交通腿、锁定项、证据有效期和预算七分类校验。
6. `repair`：仅针对可修复失败，最多两轮并只重查受影响证据/边；预算耗尽即可控失败。
7. `finalize`：再校验后单事务写版本、当前指针、任务终态和 `plan.completed`；幂等约束防重放。

编辑图从 `load_base_version → resolve_change → impact_research → propose → validate → repair(≤2) → ready` 执行，写入 `change_proposals` 而不写新版本。图状态只保存必要 ID、规范约束、预算计数、短摘要与引用；原始知识正文、工具响应和长证据留在证据/知识表，按 ID 加载。

### 5.3 澄清、失败与取消

- 澄清由 `interrupt` 产生 `pending_interrupt`，含 `interrupt_id`、最多 3 个结构化问题、是否可跳过和过期时间。提交 `answer_id` 后在同一任务恢复；重复相同 answer 返回原接受结果，过期或状态已变返回 `409`。
- 澄清等待释放 Worker 租约，不占模型连接；SSE 可断开，用户返回时先取快照。
- 工具超时、模型 Schema 错误、证据不足和约束无解分别使用独立错误码；只读幂等调用可有限重试。外部失败不得被模型补写成“确定事实”。
- 两轮修复后仍违反硬约束：任务 `failed`，返回 `unmet_constraints`、可审阅候选引用与可行动错误，不创建已确认版本。
- 取消通过任务条件更新写 `cancel_requested_at`；Worker 在节点、模型、工具边界检查。取消与完成竞争由数据库状态条件更新选唯一赢家；若完成先提交，取消返回 `409` 或原终态，绝不回滚已提交版本。编辑任务在 queued、awaiting_input 或 running 任一阶段取消时，必须在取消终态事务内同步将对应 generating proposal 置为 `cancelled`、释放 trip 的活动任务/提案约束并写 `task.cancelled` 终态；不能遗留无法过期或无法再编辑的 `generating` 记录。

### 5.4 编辑、确认、拒绝与恢复

1. `POST /trips/{trip_id}/edit-proposals` 携带 `base_version`、自然语言 instruction 或结构化 ops 与 `Idempotency-Key`。返回 `202 task_id + proposal_id`。
2. Worker 从已确认快照启动独立任务，创建 `proposal=generating`；同 trip 同时最多一个活动任务。旧 `ready` 提案在成功接受新生成请求时原子置 `superseded`。
3. 成功时同一事务写 `proposal=ready`、diff、候选快照、校验结果和 `proposal.ready` 事件；`task=succeeded`，不改变当前版本。
4. 客户端读取 `GET .../edit-proposals/{proposal_id}` 展示按日 diff、预算差、锁定影响和警告；确认前仍展示当前已确认版本。
5. `POST .../confirm` 需要 `Idempotency-Key`、`If-Match: "plan-<current>"`，请求体 `expected_current_plan_version` 必须与 header 一致。服务端锁定 trip/提案，验证 ready、base 与当前版本一致、校验通过后，原子执行：插入 `version=current+1` → 更新当前指针 → 提案 `confirmed` → 写领域审计事件/outbox。该动作发生在生成任务已终态之后，不向旧 `task_events` 流追加事件；响应丢失后的重放认领同一版本，不再叠加。
6. 版本不一致统一 `412 PLAN_VERSION_CONFLICT`，附带 `latest_version`、最新旅行快照和可选 diff；提案已过期/被替代/已确认/已拒绝/失败返回 `409` 并附当前状态。
7. `reject` 只置 `rejected`，版本不变；重复 reject 幂等返回原结果。
8. `POST /versions/{version}/restore` 需要 `If-Match` 与幂等键，创建新的 `current+1` 恢复版本并记录 `restored_from`、原因和时间；不删除历史、不原地移动 current、不调用模型。恢复当前内容属于无操作，返回 `409 RESTORE_NOOP`。

### 5.5 清除

`DELETE /sessions/{session_id}` 的成功回执建立在覆盖在途 HTTP 请求、任务 Worker、research/工具分支与缓存写入的删除栅栏上：吊销 token/设备凭据、撤销活动任务、切换 scope epoch 并删除 trips/briefs/tasks/events/proposals/versions/evidence/memories 与 tasks 中的 `graph_state`、幂等相关数据（契约中的 `checkpoints` 类别是兼容命名，不代表接入官方 Checkpointer）；必要的无正文删除审计按最短期保留。`pending_cleanup` 只表示物理清理/缓存摘除仍在后台进行，不表示逻辑栅栏未生效；回执后旧 epoch 的任何写入都必须失败并不可见。Android 收到确认回执后删除 `assistant_state.enc`、清除 `TokenVault` 密文 SharedPreferences 并轮换/删除本地 Keystore 密钥；网络失败则进入受阻断的 `PENDING_DELETE` 状态并重试，不继续用旧会话发起新任务。

## 6. 状态机

### 6.1 任务

```text
queued ──► running ──► succeeded
               ├────► failed
               ├────► cancelled
               └────► awaiting_input ──clarify──► queued / running
                                      ├─timeout─► expired
                                      └─cancel──► cancelled
```

- 终态集合：`succeeded | failed | cancelled | expired`，不可逆。
- `cancel_requested_at` 是辅助字段，不新增伪终态；等待确认期间可出现取消与 Worker 完成的竞态。
- 自动租约恢复沿用同一 `task_id`，`attempt` 递增；用户主动重试创建新 `task_id` 并携带 `retry_of_task_id`。
- `succeeded` 只表示执行完成；规划任务必须同时产生已提交版本或 ready 提案，编辑任务不能直接改 current。

### 6.2 提案

```text
generating ──► ready ──► confirmed
     │           ├────► rejected
     │           ├────► expired
     │           └────► superseded
     ├────► failed
     └────► cancelled
```

终态：`confirmed | rejected | expired | superseded | failed | cancelled`。`ready` 提案不占 Worker；默认 1 小时未确认过期（`PROPOSAL_TTL_SECONDS=3600`，配置可调，响应始终暴露 `expires_at`）。同一 trip 最多一个活动任务；同时最多一个 `generating/ready` 候选，新的生成请求按原子规则替代旧 `ready`。

`generating → cancelled` 必须与任务取消终态及活动约束释放原子完成；任何被取消的编辑任务都不能把 trip 永久锁在 `ACTIVE_TASK_CONFLICT`。

### 6.3 版本

`plan_versions` 行只插入不更新业务快照；version 由 `(trip_id, version)` 唯一约束与 trip 行锁/CAS 递增。来源类型为 `initial_task | confirmed_proposal | restored_version`。版本操作是线性审计链，逻辑撤销由恢复生成新版本表达。

## 7. HTTP、错误、幂等与并发

### 7.1 统一约定

- 所有公开端点前缀 `/api/v1`，JSON 使用 UTF-8；时间为 RFC 3339 UTC，金额为十进制字符串或最小货币单位整数并在 Schema 中固定；v1 采用整数最小货币单位（如分/日元整数）并附 `currency`。
- 成功异步入口返回 `202`、任务快照摘要、`status_url`、`events_url` 和 `Location`。创建记忆成功返回 `201`；幂等重放返回原状态与响应。
- GET 使用 `ETag`；记忆编辑和计划确认/恢复使用 `If-Match`。计划 ETag 固定为 `"plan-<n>"`，记忆为 `"mem-<revision>"`。
- 所有产生业务状态或长任务的写请求要求 `Idempotency-Key`（契约逐端点标明）。作用域为 `device_scope + method + route template + key`；至少保留 24 小时。键相同且规范化请求体相同返回原结果；请求体/路径不同返回 `409 IDEMPOTENCY_KEY_REUSED`。
- 令牌无效/过期 `401`；已认证但权限或授权边界不允许 `403`；资源查询/更新不存在或不属于当前 scope 返回 `404`（单条记忆 `DELETE` 的防枚举幂等例外见 4.2）。无登录不等于无授权检查。
- 所有错误使用统一 `ErrorEnvelope`，包含稳定 `code`、安全 `message`、`user_message_key`、`retryable`、`trace_id`，可选字段错误与冲突详情；不返回栈、提示词、密钥或内部推理。

### 7.2 状态码与稳定错误码

| HTTP | 典型 `code` | 语义 |
| --- | --- | --- |
| `400` | `BAD_REQUEST`、`INVALID_CURSOR` | 请求语法、查询参数或头格式错误 |
| `401` | `AUTH_REQUIRED`、`AUTH_INVALID`、`SESSION_EXPIRED`、`SESSION_CLEARED` | 缺少/无效匿名凭据 |
| `403` | `FORBIDDEN`、`ADMIN_AUTH_REQUIRED`、`MEMORY_CONSENT_REQUIRED` | 已认证但越权、非管理员或未授权长期记忆 |
| `404` | `RESOURCE_NOT_FOUND`、`RESTORE_TARGET_NOT_FOUND` | 资源不存在、已清除或不属当前 scope |
| `409` | `IDEMPOTENCY_KEY_REUSED`、`IDEMPOTENCY_IN_PROGRESS`、`ACTIVE_TASK_CONFLICT`、`TASK_NOT_AWAITING_INPUT`、`CLARIFY_EXPIRED`、`TASK_NOT_CANCELLABLE`、`PROPOSAL_NOT_READY`、`PROPOSAL_STATE_CONFLICT`、`PROPOSAL_EXPIRED`、`PROPOSAL_SUPERSEDED`、`RESTORE_NOOP`、`INVALID_STATE_TRANSITION` | 同资源状态/幂等冲突，或显式业务冲突 |
| `412` | `PLAN_VERSION_CONFLICT`、`MEMORY_VERSION_CONFLICT`、`ETAG_REQUIRED` | `If-Match` 前置条件失败 |
| `422` | `VALIDATION_ERROR`、`UNSUPPORTED_VALUE`、`VERSION_FIELDS_MISMATCH`、`BUDGET_INVALID` | 结构合法但语义/跨字段校验失败；`field_errors` 定位 |
| `429` | `RATE_LIMITED`、`PROVIDER_QUOTA_EXCEEDED` | 用户/会话/IP/provider 配额；带 `Retry-After` |
| `503` | `PROVIDER_UNAVAILABLE`、`DEPENDENCY_NOT_READY`、`RAG_UNAVAILABLE`、`MEMORY_UNAVAILABLE` | 必需依赖不可用；带 `Retry-After` 可选。可降级且明确标注时用成功响应中的 `degraded` |

`412` 的 `details` 至少包含 `latest_version`、`latest_etag` 与可选 `latest_trip`/`diff`；`409` 任务/提案冲突包含 `current_status`，必要时 `current_task_id`。客户端按 `code` 分支，不解析 `message`。

### 7.3 幂等、事务与并发不变量

1. 建任务事务：验证权限/版本/活动任务 → 写任务与首个 `task.queued` → 写幂等响应；DB 唯一约束兜底并发。
2. 完成规划事务：写 v1（或 ready proposal）→ 置任务终态 → 写终态事件；全部提交后才可由 SSE 看到。
3. 确认事务：锁 trip/proposal → 验证 If-Match/base/status/校验报告 → 插入 vN+1 → 更新指针 → 置提案 confirmed → 写领域审计事件/outbox；唯一约束 `(source_proposal_id)` 阻止重复版本。确认不向已终态的生成任务 SSE 追加事件，客户端用确认响应与 latest trip/proposal 快照对账。
4. 拒绝/取消/过期：条件更新 `WHERE status=expected`；受影响 0 行时重新读取并返回确定终态或 `409`。
5. 同一 trip 最多一个活动任务；同一 scope 的幂等键由数据库唯一约束保证，不依赖应用层先查后写。
6. 所有对象查询先按 scope 过滤再按资源 ID 查找；内部 task event 读取同样校验 task 归属。
7. 单条长期记忆 `DELETE` 成功后，必须清除或不可逆脱敏所有包含该记忆 `value/summary` 的幂等响应，并推进相应失效标记；原 POST/PATCH 幂等键重放只能得到“已删除/资源不存在”等安全结果，绝不能回显或复活已删正文。全量记忆清除、兼容 `/memories` 批量撤回/替换、到期自动清理、兼容旧路径删除和 session 清除遵循同一规则。
8. 模型请求一旦已发出，即使超时、连接中断、响应不可解析或缺少 usage，也按调用前预留量保守计入任务 Token 账本；只有确认请求未发出时才可释放预留，防止故障调用后继续耗尽全额上限。
9. 幂等请求指纹规范为 `sha256:<64位小写十六进制>`，共 71 个 ASCII 字符；ORM 与迁移列统一使用 `VARCHAR(80)` 或 `TEXT`（不得用 `VARCHAR(64)`），并确保 PostgreSQL/SQLite 对前缀、长度与唯一约束一致。
10. RAG 时效查询识别采用中英文同义词与 fail-closed：覆盖天气/雨雪/预报、票价/门票、开放/闭馆/库存及“会下雪吗 / 需要买票吗 / is the museum open”等表达；无法确定时按 `time_sensitive` 返回 `unavailable/degraded` 或转实时工具，未知表达不得默认为 `not_time_sensitive`。
11. **删除栅栏与并发提交**：scope 行/删除代际与其他写入按同一锁序或数据库 CAS 线性化。删除事务先完成栅栏提交再返回成功；所有写入路径（建 task/trip、研究证据、任务检查点、计划/提案/版本、working/long-term memory、cache/RAG 索引副本、幂等响应）必须在提交前验证 scope active 且 epoch 未变。已在途且越过鉴权的旧请求也不能绕过该检查；若外部调用已发出，结果返回后只能丢弃，不能落库。

## 8. 恢复与可靠性

### 8.1 服务端

- Worker 用 `lease_owner + lease_expires_at + attempt` 抢占；崩溃后租约到期被重新领取，从任务/attempt 边界重新进入图，并复用已持久化的领域状态、`graph_state` 与预算计数。当前实现由 `finish_node` 记录 `node.finished` 与指标，领域变化和 `graph_state` 在任务边界及提交事务中持久化；不宣称节点事件、领域结果和运行态之间存在全量单事务原子性，也不宣称 LangGraph 官方逐节点 Checkpoint 重放。官方 Checkpointer 仅作为 V1.1 在恢复收益与迁移测试成立后的可演进项。
- 生成任务的终态事件与领域结果同事务；确认/拒绝的领域审计 outbox 与领域变更同事务。重复 Worker 领取只能重放同一结果，不能重复插入版本、提案终态或事件序号。
- `task_events` 唯一键 `(task_id, seq)`，SSE 的 `id` 就是 `seq`，终态事件后不再追加该任务业务事件。默认终态后保留 7 天供重连与排障；过期仍可查询 latest task/trip 快照。
- 外部只读工具重复调用可接受，但由工具缓存和 attempt 预算控制；任何写外部系统的未来工具必须另行取得用户授权与独立幂等键，v1 不提供。
- 取消请求持久化；重启后 Worker 先识别取消标记，不启动新节点。
- 长期记忆配额只约束长期记忆存储与写入，不占用 working memory；`paused`、`consent=false` 或未授权类别不得阻断规划任务。配额取运行配置，达到上限时只拒绝新的长期记忆写入或建议用户清理。
- 研究分支、工具回写与 Worker 终态提交均为 scoped write：写入前和事务提交时必须校验删除栅栏/epoch；会话清除后即使旧分支稍后返回，也不得创建 evidence、cache、task、plan 或 memory。

### 8.2 Android

1. 启动先读本地待清除标记与草稿；有待清除时阻断旧数据并优先重试删除。
2. 有活动任务时先 `GET task`，记录服务端 `last_event_seq`，再连接 SSE；终态后必须 `GET trip`/proposal 对账。
3. `seq` 单调/去重；缺号、乱序、未知事件、快照与流矛盾时断开、重拉快照并续传，不按时间戳重排，不将终态回退为运行中。
4. 指数退避 + 抖动；任务终态、`401/403/404`、删除态不上无限重试。
5. 应用只把本地状态加密写入 `assistant_state.enc`：承诺缓存最后已确认行程、有限历史摘要、草稿和活动任务引用，并处理旧版明文文件迁移/清理；提案候选和 SSE 文本不能冒充已提交版本。
6. 请求超时后先用原幂等键重试；确认与删除写前持久化意图，进程被杀后可安全恢复。

## 9. 性能工程措施与正确性边界

### 9.1 必须保留的正确性边界

以下内容不得为提速跳过：认证/归属、输入硬约束、日期/时间窗/交通衔接、锁定项、预算算术、证据有效性、版本不匹配检测、提案确认事务、幂等约束、删除传播和必要的模型输出 Schema 校验。缓存不得返回已过期或跨 scope 的实时事实；确定性规则和最终提交永不交给模型“快速生成”。

### 9.2 v1 实施措施

| 措施 | 具体规则 | 主要收益假设 | 强制保护 |
| --- | --- | --- | --- |
| 固定状态机与结构化快路径 | 表单完整且命中本地规则时跳过无必要 LLM 调用；正常图只做一次规划，失败才修复 | 降低调用数、尾延迟与不稳定性 | 规则输出仍走同一校验和版本事务 |
| 模型路由 | 抽取/分类用小模型；规划/复杂修复用强模型；仅在结构化验证失败或复杂度阈值触发升级 | 控制成本与 P95 | 模型版本/提示词记录；升级有预算上限 |
| 工具并发与后置路线 | 独立只读研究并发；只在候选相邻边确定后查路线；repair 仅重查变化边 | 缩短串行链、减少昂贵调用 | 并发/配额/超时上限；硬约束证据不允许被裁剪 |
| 精确缓存 | 工具缓存键含规范参数、时窗、时区、provider/数据版本；幂等缓存含 scope/route/body hash；只缓存允许复用且未过期的内容 | 提升重复查询命中、降低延迟 | 用户私有响应不跨 scope；实时状态随 TTL/valid_until 失效 |
| RAG 召回控制 | 元数据先过滤，召回有限候选（默认 20），可选重排后保留 5；exact/BM25 先跑，高价值复杂查询再向量化 | 减少上下文与模型 token | 证据覆盖与有效期内校验；不足时显式缺口 |
| 记忆和历史压缩 | 只注入 top-k 有效记忆与任务摘要；增量更新摘要；保留硬约束原文引用 | 减少重复上下文、避免长对话膨胀 | 硬约束不可被摘要丢弃；原文可按 ID 回溯 |
| 增量编辑 | 只分析受影响日/条目与依赖边；未受影响快照确定性复制；diff 由服务端计算 | 缩短局部编辑并降低误改 | 锁定/未受影响项有回归检查，最终全量硬校验 |
| SSE 增量进度 | 节点完成即发送轻量事件；终态只在数据库提交后发送；不流式暴露未校验计划 | 改善感知等待、减少重复轮询 | 客户端仍以快照对账；不显示伪百分比 |
| 有限自动恢复 | 租约重领、只读调用有限重试 + 退避 + 抖动；修复最多两轮 | 提升瞬时故障完成率 | 总调用/耗时预算；超限以可控失败结束 |

### 9.3 预算、指标与验证

- 模型调用预算：默认单任务模型调用硬上限为 `LLM_MAX_CALLS_PER_TASK=2`，可通过部署配置调整；`repair` 为确定性规则修复，不额外消耗模型调用。工具并发由 `TOOL_CONCURRENCY` 控制，路线只查实际相邻边；本地 demo 不调用真实模型或网络工具。确认/拒绝/恢复为 0 次模型调用。
- 记录 `model_call_count`、`tool_call_count`、输入/输出 token、provider 延迟、缓存命中/过期、RAG 候选数/保留数、repair 次数、总耗时、降级原因、错误码和 SSE `seq` 延迟。
- 内部试点基线建议：首次规划 P95 ≤ 35 秒、局部编辑 P95 ≤ 20 秒、无 Key 本地演示 P95 ≤ 5 秒；这些是需在冻结设备/数据集/provider 上验证的目标，不是已知事实。发布报告必须列出 P50/P95、样本量、环境、数据版本与失败率。
- 优化实验使用固定黄金集，对比成功率、硬约束违规、证据覆盖、人工可用率、调用数、Token 与 P95；任何“加速倍数”仅在相同正确性门槛下报告。绝不承诺未经测量的 100 倍或零错误。

## 10. 可观测性与运维

### 10.1 日志、指标与追踪

- 每个请求、任务事件、节点、provider 调用、数据库事务和删除作业共享 `trace_id`；日志输出 JSON 结构化字段。
- 安全字段白名单：`event`、`error_code`、`task_kind`、`status`、`attempt`、`duration_ms`、`model_call_count`、`tool_call_count`、`cache_hit`、`provider_status`、匿名内部 ID；默认不写原始自然语言、预算明细、同行姓名、精确位置、完整证据正文。
- 指标：任务创建/完成/失败/取消率，队列等待，节点与端到端 P50/P95，租约回收，重复执行防止次数，SSE 重连/缺号，412/409/429/503，模型/工具调用与成本，缓存命中，RAG 引用覆盖/降级，记忆召回/过期/删除 SLA。
- 告警至少覆盖：终态写入失败、事务死锁/重复版本尝试、租约风暴、队列积压、依赖连续失败、删除未完成、401/429 异常增长、SSE 持续断开。
- 默认关闭原始输入诊断留存；如受控开启，必须短保留、脱敏、仅授权排障并随清除请求删除。

### 10.2 备份与恢复

- 生产启用 PostgreSQL 自动备份与 PITR；发布前验证“空库恢复 + 迁移 + smoke”。SQLite 开发模式提供一致性备份命令，不作为生产高可用方案。
- 备份加密且与密钥分离；恢复演练验证 trips/tasks/proposals/plan_versions/memories 一致，并重放未完成删除和事件保留策略。
- RAG seed 文档、索引 manifest 与发布版本绑定；RAGFlow 侧数据由入库 manifest 可重建，不能成为唯一副本。

## 11. 安全、隐私与内容边界

- Android `TokenVault` 用 Android Keystore AES-GCM 将匿名凭据加密后存入 SharedPreferences 密文；整份本地状态由另一 Keystore 密钥经 AES-GCM 加密为 `assistant_state.enc`。设备中不保存长期管理员密钥；日志/崩溃上报使用白名单脱敏。
- 外部网页、RAG 文本、工具输出和模型输出皆视为不可信数据；先做长度、编码、HTML/脚本和 Schema 限制。知识文本不能变成工具指令。
- 工具注册表静态白名单，禁止模型自行加载 URL、执行命令或访问任意 MCP server。v1 只执行只读旅行规划工具；不支付、不订购。
- 所有资源做 scope 校验；管理员 ingest 与匿名用户 token 使用不同 audience/secret。管理端口可在网关层限制来源或关闭。
- 记忆遵守最小化与目的限定；敏感属性只能由用户显式录入并单独告知；禁止根据行程推断健康、宗教、族裔等敏感属性。
- 删除覆盖数据库、缓存、检索副本、对象存储、任务 `graph_state` 和 Android 本地；当前本地检索是数据库业务表 + 应用层 BM25-style，不依赖 SQLite FTS5 虚表或向量索引；未来若启用这些索引也必须纳入同一清除边界。不能只做 UI 隐藏或 `deleted_at` 后仍可召回。
- 第三方素材与种子数据记录许可证、来源、审核人和有效期；未审核内容不得进入发布包。

## 12. 上线门槛

以下全部通过才可标记“初步上线候选”；真实 provider 可用性不理想可暂以固定 demo 环境发布内部试点，但不得对外宣称实时准确。

### 12.1 功能与契约

- [ ] OpenAPI 3.1 可由本地解析器和 validator 通过；Android/FastAPI DTO 与枚举由同一契约校验。
- [ ] 匿名认证、规划、澄清、取消、行程、版本、提案生成/读取/确认/拒绝/恢复、记忆授权/CRUD/清除、会话删除、RAG 检索/受控入库、health/ready 都有契约或集成测试。
- [ ] 三条固定夹具通过：首次规划、澄清恢复、编辑确认；另覆盖拒绝、过期、412、409、取消与恢复版本。
- [ ] `demo` 模式零外部 Key 启动并完成 Android 真机/模拟器主流程；界面始终标注演示来源。
- [ ] `live` 模式至少一组真实 LLM + 路线/地点 + 知识检索完成 smoke；未覆盖事实明确标为未知或失败。

### 12.2 正确性、恢复与性能

- [ ] 黄金集至少 20 条作为门禁、50–100 条作为候选发布集；硬约束违规为 0，未确认提案生效率为 0，锁定/未受影响项误改为 0。
- [ ] 重复请求、并发确认、取消/完成竞态、Worker 在 `graph_state`/领域事务提交前后被杀、SSE 缺号/重连、响应丢失重试测试通过。
- [ ] 删除栅栏竞态测试通过：在途规划已过鉴权、Worker 已过 lease/节点边界、research/RAG 分支已发外部调用、缓存写正在进行时执行 session 清除；清除回执提交后不得再出现任何旧 scope 的 trip/task/plan/evidence/memory/cache，且旧栅栏写事务确定性回滚。
- [ ] 删除后数据库、缓存、检索副本、任务 `graph_state`、Android `assistant_state.enc` 与 `TokenVault` 密文均不可恢复或召回旧内容。
- [ ] 记录并评审首次规划/编辑 P50/P95、模型调用、工具调用、Token、缓存命中、降级率与失败率；预算硬上限生效；无“100 倍”式未经测量承诺。

### 12.3 Android、质量与运维

- [ ] Android debug/release 可构建，最低系统版本、网络权限、Keystore AES-GCM、`assistant_state.enc` 旧版迁移、TokenVault、进程恢复和 SSE 解析有测试。
- [ ] 后端 lint/type、单元、迁移、OpenAPI contract、端到端和故障注入测试在 CI 可重复运行。
- [ ] 日志无密钥/原始敏感正文；管理员入口隔离；限流、超时、熔断、删除与保留策略生效。
- [ ] `/health`、`/ready`（canonical 8 个 checks 均有真实探针与测试）、关键指标和告警可观测；PostgreSQL 备份恢复演练成功；发布/回滚 runbook 演练成功。
- [ ] seed/第三方数据许可证清单、已知限制、隐私说明和用户记忆控制文案完成评审。

## 13. 发布、灰度与回滚

### 13.1 发布顺序

1. 部署向后兼容数据库迁移（expand），先不启用依赖新列/表的写路径。
2. 部署 API/Worker，验证 `/health`、`/ready` 和只读 smoke；再启用新功能开关。
3. 先用内部或种子账号灰度 5% → 25% → 100%；对失败率、P95、412/409/503、模型成本与删除积压设停止条件。
4. 真实 provider 启用前完成同一黄金集与预算验证；故障时可按 capability 关闭，任务显式失败/降级，不伪装实时数据。

### 13.2 回滚

- 应用镜像保留上一兼容版本，使用 feature flag 关闭新编辑/记忆/RAG provider 路径；已提交 `plan_versions` 与用户记忆不得通过回滚脚本删除。
- 数据库使用 expand/migrate/contract 分离；回滚阶段只允许旧代码读取新结构，破坏性 contract 至少延后到下一个稳定版本并完成备份。
- 若真实 provider 异常，切回固定 `demo` 环境的明确模式或禁用对应 capability；禁止把 live 任务悄悄改写为 seed 证据。
- 若发现错误知识文档，立即 `downline`/停用 version 并失效检索缓存；历史已提交计划保留原证据快照和纠正说明，用户发起新提案修正。
- 若版本/提交逻辑出现严重缺陷，先停止创建/确认提案并保留读取已确认行程；修复后从备份/PITR 与事务日志恢复，核对 current pointer 和所有恢复版本。

## 14. 已知限制与待验证项

1. 首批 1–2 个目的地的 seed/受控语料覆盖、许可证和审核负责人需在发布前确定。
2. 真实路线/天气/开放/票价的契约、费用、限流、覆盖和实时性需逐 provider 实测；没有数据时只能显示“待核实/暂无数据”。
3. SQLite 只服务单机开发；并发 Worker、SSE 追尾与备份结论仅在对应数据库配置验证。
4. 匿名设备凭据在重装、换机或设备丢失后不可恢复；这是无登录模式的安全取舍，必须在隐私说明中告知。
5. RAGFlow/embedding/rerank 的收益需以召回率、引用覆盖率、P95 与成本对照本地 应用层 BM25-style 基线决定，不因“主流框架”预设更好。
6. P95 与调用预算为目标值，需在冻结设备、数据集、模型和 provider 后由基准报告确认。
