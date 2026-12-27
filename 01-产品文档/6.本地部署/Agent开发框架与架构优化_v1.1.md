# 旅行规划agent：Agent 开发框架与架构优化

> 版本：v1.3.0 范围更新｜日期：2026-12-27｜状态：已纳入“6.本地部署”的产品文档更新稿
> 输入基线：现有作品集文档、`旅游规划Agent架构图.pdf` v1.0、`hello-agents` 通读结论、后端工程评审与用户 `S-005` 范围说明  
> 实现基线：[launch-v1.md](../../travel-assistant-agent/docs/architecture/launch-v1.md)、[memory.md](../../travel-assistant-agent/docs/architecture/memory.md)、[api-v1.yaml](../../travel-assistant-agent/docs/contracts/api-v1.yaml) 与 [contract-summary.md](../../travel-assistant-agent/docs/contracts/contract-summary.md)；本文与其冲突时，字段、状态、存储、TTL、清除与接口以实现基线为准。
> 决策范围：明确初步上线版（本文“MVP”）、V1、V2 的技术边界，并给出可直接用于开发的 Agent 主干、数据契约、接口和评测闭环。  
> 范围说明：匿名设备级长期记忆、无 Key Demo 与初步上线门槛以本文和 [长期记忆设计 v1.1](../3.需求分析/长期记忆设计_v1.1.md) 的已同步稿为说明；最终实现以冻结稿为准。

> **v1.2.0 已确认架构**：用户明确要求产品继续保持 Android APK、不做网页端，并在现有工程上移植 HelloAgents 第 13 章的四 Agent 与 MCP 设计。首次规划的 `research/planner` 在 `APP_MODE=live` 且 `MULTI_AGENT_ENABLED=true` 时改由：
>
> 1. `AttractionSearchAgent`：理解城市与偏好，调用共享 MCP 的 `amap_maps_text_search`；
> 2. `WeatherQueryAgent`：调用共享 MCP 的 `amap_maps_weather`；
> 3. `HotelAgent`：按住宿偏好调用 `amap_maps_text_search`；
> 4. `PlannerAgent`：整合前三个 Agent、用户约束与预算；其选出的景点名必须映射到已有候选证据。
>
> 前三个角色共享一个固定版本 `amap_mcp_server`（MCP stdio，`hello-agents==0.2.9`、`fastmcp==2.14.7`、`mcp==1.30.0`），`PlannerAgent` 不持有工具。Unsplash 只在配置 `UNSPLASH_ACCESS_KEY` 后为已选景点补充图片元数据，Android 展示署名，不构成 AI 生图或图片/PDF导出。任何 Agent、MCP、JSON 或证据映射失败都回退既有直接 Provider 和确定性规划；原有认证、任务/SSE、版本提案、预算、长期记忆与删除栅栏保持不变。下方 v1.1 中“多 Agent 不进入本期 / MCP 仅可选 / 模型调用上限 2 / 独立实现”等描述作为历史设计轨迹，以本段 v1.2.0 决策为准。

> **v1.3.0 实现补充**：景点检索词由 `must_visit` 或内容偏好映射得到，明确排除“慢节奏/松弛/美食”等非地点词；PlannerAgent prompt 要求长行程策略、交通、餐食、住宿、预算、预约与天气穿衣建议；Planner 详情写入时间线 `note`/每日摘要。首次成功规划及确认调整会写入 `travel_preferences` 结构化记忆，下一次 `context_build` 自动合并。模型默认输出上限提高到 4000 token、单任务上限 24000 token，调用次数最多 8。

## 1. 架构结论

本项目采用 **“固定状态机主干 + 有限自主 Agent 节点 + 确定性工具与规则”** 的混合框架：

- **主干固定**：需求理解、证据采集、行程编排、校验、修复、预算和版本提交由显式状态机控制，不让 LLM 自由决定下一步。
- **开放决策有限自治**：LLM 只处理自然语言理解、候选编排和受约束的局部调整；预算、时间、锁定、证据存在性和版本状态由代码判定。
- **事实与生成分离**：POI、路线与天气必须来自地图/天气工具、演示种子或用户输入并带来源；模型记忆不能冒充事实。
- **先提案、后确认**：任何会改变已确认行程的调整先生成 `ChangeProposal`，用户确认后才提交新版本。
- **记忆进入主线**：服务端按匿名 `device_scope_id` 将长期记忆保存于 PostgreSQL（开发 SQLite），Android 仅缓存；默认 `not_asked`，显式同意后读写，三类 TTL 90/365/180 天。
- **可演示也可接真实能力**：`APP_MODE=demo` 使用演示种子与确定性规划，`APP_MODE=live` 沿同一状态机切换真实 LLM、高德与天气服务；`/ready` 不做静默回落；A2A、OTA、多端协同不进入本期。

与 PDF 原方案相比，本版保留 LangGraph、并行取证、上下文隔离、SSE 事件、证据池、定点修复和版本机制，同时修正三个实现风险：

1. 不再把所有调整直接写成新版本；编辑异步生成 `ChangeProposal`，用户确认/拒绝作为独立领域事务，不让 Agent Worker 长时间挂起等待。
2. 不再要求路线矩阵在候选地点确定前完整预取；“景点/餐饮/住宿 + 天气”先并行取证，形成候选日后，再针对实际点序计算路线矩阵。
3. v1.2.0 按用户决策加入四个角色，但不引入自由群聊式多 Agent、额外搜索平台、向量库或完整观测服务；四个角色由固定主图和结构化证据边界约束，失败可回退。

## 2. 总体架构

### 2.1 逻辑链路

```text
Android APK
   ├─ Android Keystore：仅保存服务端匿名 token
   ├─ Keystore AES-GCM assistant_state.enc + TokenVault：缓存、草稿、恢复与凭据，不作长期记忆权威
   │ HTTPS / REST / SSE（Bearer token）
   ▼
API Gateway（MVP 可只保留反向代理）
   ▼
FastAPI BFF / 任务服务
   ├── /auth/anonymous 创建 device_scope_id/session 并签发 token
   ├── MemoryService：consent、CRUD、召回、清除与缓存水位
   ├── POST 创建异步任务（幂等）
   ├── SSE 推送真实节点事件
   └── 行程、版本、提案、确认与双端清除接口
   ▼
LangGraph Agent Runtime
   ├── StateGraph + 数据库持久化 graph_state
   ├── DB-Lease Worker：任务租约/attempt fencing + 持久 task_events
   ├── 任务边界恢复；官方 Checkpointer 为 V1.1 可选演进
   ├── normalize_input：需求理解与澄清
   ├── load_context：约束 + 已授权最小记忆 + 证据
   ├── research：证据采集子图
   ├── plan：生成候选行程
   ├── validate：确定性校验
   ├── repair：有限定点修复
   ├── budget：确定性计价
   ├── editor：局部影响分析与变更提案
   └── finalize：模型只能提出候选，MemoryPolicy 校验后才写
   ▼
工具网关（ToolRegistry）
  ├── 运行时适配器：demo 种子 / live 高德、天气、LLM
   └── 内部确定性工具：时间、预算、开放区间
   ▼
PostgreSQL（生产权威：长期记忆/任务/事件/版本/证据/task.graph_state；开发默认 SQLite 同接口）
+ Redis（可选：并发或缓存瓶颈出现后启用）
+ 外部服务与只读对象存储（配置 Key / 按阶段启用）
```

### 2.2 分层职责

| 层 | MVP 职责 | 明确边界 |
| --- | --- | --- |
| Android 客户端 | TokenVault 保管服务端 token/设备凭据密文；首次 `not_asked` 授权、表单、真实进度、行程/来源展示、差异确认、记忆 CRUD 与清理缓存 | 不持有 API Key，不自行提交 `device_scope_id`，不把本地加密状态当权威，不提供登录/账号页 |
| 接入与接口层 | `/auth/anonymous`、token 推导 scope、限流、幂等、REST/SSE、双端清除回执 | 不直接写复杂业务逻辑，不拼接模型提示词，不把长期记忆写入系统日志 |
| 任务与领域服务 | 建任务、事件桥接、版本、确认、预算、权限与删除 | 模型不能绕过服务层直接提交版本 |
| Agent Runtime | 节点编排、上下文、循环上限、中断恢复 | 不把全部流程交给自由 ReAct |
| 工具与证据层 | Demo/Live 白名单适配器、Schema、超时、来源与时效 | 外部返回一律视为不可信数据；演示种子、缓存或模型记忆不冒充实时事实 |
| 数据层 | 服务端长期记忆/任务/版本/证据/事件/`task.graph_state`；Android Keystore AES-GCM 加密状态与 TokenVault | 长期记忆服务端权威；原始聊天与敏感偏好不入默认日志；当前无官方 Checkpointer |

### 2.3 MVP 最小技术组合

为满足 PDF 的核心工程目标，同时控制实现成本，MVP 建议只把下列组件作为必需项：

| 能力 | MVP 选型 | 说明 |
| --- | --- | --- |
| 客户端 | Android + Jetpack Compose | 现有产品交付目标 |
| API | FastAPI + Pydantic v2 | 提供 REST、异步任务和 SSE |
| 编排 | LangGraph `StateGraph` | 显式节点、条件边、循环上限和中断；当前不接官方 Checkpointer |
| 异步执行 | 同仓 DB-Lease Worker | Worker 以 `lease_owner + lease_expires_at + attempt` 抢占并 renew/fence；API 与 Worker 共用数据库与后端镜像 |
| 持久化 | PostgreSQL（开发 SQLite）+ 数据库持久化 `graph_state` | 领域表是长期记忆、任务、事件、版本与证据权威源；`tasks.graph_state` 支撑任务边界恢复，不声称逐节点 checkpoint 重放 |
| 长期记忆 | 服务端 MemoryService + PostgreSQL/开发 SQLite；Android 加密状态文件只作本地缓存 | 类型仅 `preference/semantic/episodic`；默认 `not_asked`、TTL 90/365/180 天；清缓存不能代替服务端删除 |
| 外部工具 | demo 种子；live 高德 POI/路线 + 天气 + LLM 适配器 | 同一 ToolRegistry 契约，无 Key 走确定性演示 |
| 模型 | demo 为 0 真实模型调用；live 配置一个主力模型并保留快/强路由接口 | 不强绑定单一供应商，结构性失败才条件升级 |
| 观测 | TraceID + 结构化日志 + 节点事件 | Langfuse/OTel 作为增强项接入 |

以下组件在 MVP 中不设为硬依赖：

- Redis：先由 PostgreSQL 承担队列、事件与租约；达到并发或缓存瓶颈后再启用。
- 额外搜索平台：暂无已确认需求或效果证据，不进入当前版本；如后续出现明确缺口须单独立项。
- Qdrant/向量数据库：当前不接入；只有新的数据规模与效果评测证明必要时再另行评审。
- MinIO/OSS：只有上线导出与图片资产时必需。
- Kong/API Gateway：小规模阶段可由部署入口反向代理承担。
- Langfuse：建议用于 V1 调优，但必须有本地结构化评测作为基线。
- A2A、OTA、旅游交易服务：V2 以后且需独立安全评估。
- Android 本地长期记忆权威：不做；Keystore AES-GCM 加密状态文件只缓存和恢复，长期记忆权威固定在服务端。

## 3. 核心数据契约

### 3.1 标识、运行态与权威状态

| 标识 | 语义 | 生命周期 |
| --- | --- | --- |
| `device_scope_id` | 服务端生成的高熵不可枚举设备作用域 | `/auth/anonymous` 创建；从 token 推导，客户端不自行生成/提交；会话清除后失效 |
| 服务端匿名 token / 设备凭据 | `/auth/anonymous` 签发/续期的 Bearer token 与续期凭据 | TokenVault 以独立 Keystore AES-GCM 密钥保存密文；吊销后旧会话不可访问 |
| `session_id` | 当前匿名会话与整个 scope 的清除入口 | 每次初始化创建；`DELETE /sessions/{session_id}` 清除整个作用域 |
| `memory_id` | 服务端长期记忆条目标识 | 单条 CRUD、ETag 与召回引用；编辑递增 revision |
| `trip_id` | 一次旅行及其简报/版本的稳定业务对象 | 一次旅行全程不变；新建旅行生成新值 |
| `task_id` | 一次 Agent 执行，也是重试、事件与审计边界 | 首次规划/编辑/重建各自生成；澄清与平台自动恢复沿用同一任务；用户点击失败重试生成新任务并记录 `retry_of_task_id` |
| `thread_id` | 契约中的逻辑任务关联键 | 约定 `thread_id = task_id`；不代表已接官方 Checkpointer，也不用于宣称逐节点重放 |
| `plan version` | 用户可见的不可变计划快照 | 首次提交为 v1；确认提案后递增；旧版本只读 |

状态权威关系：

- `plan_versions` 是用户可见已确认计划的唯一事实源；`trips.current_plan_version` 只能由确认或撤销事务更新。
- 领域表（任务、事件、版本、证据）是持久化权威源；任务表内的 `graph_state` 保存任务边界恢复所需状态，不替代领域表。当前未接官方 Checkpointer，官方 Checkpointer 为 V1.1 可选演进。
- Agent 草稿、候选和失败上下文不得直接驱动客户端写入“当前版本”。
- SSE 是持久事件的传输方式；客户端最终以版本查询接口返回的已提交快照对账。

### 3.2 契约清单

| 对象 | 作用 | 关键字段 |
| --- | --- | --- |
| `TripBrief` | 一次旅行的用户约束 | `trip_id`、日期、目的地、人数、预算口径、偏好、同行者、必去/避开、锁定项、缺失与默认项 |
| `Task` | 一次异步 Agent 运行与恢复边界 | `task_id`、类型、状态、幂等键、当前节点、错误码、`graph_state`、`lease_owner/lease_expires_at`、`attempt/max_attempts/attempt_started_at` |
| `ChangeProposal` | 待确认的调整领域对象 | `proposal_id`、`base_version`、状态、diff、候选快照与过期时间 |
| `EvidenceItem` | 可被计划引用的最小事实 | `evidence_id`、类型、值、提供方、来源链接/记录 ID、获取时间、适用时间、状态与置信说明 |
| `BudgetLine` | 确定性预算分项 | `amount_min/max`、`currency`、`price_status`、七类分项、来源与有效期；未知金额为 `null`，不计作 0 |
| `PlanDraft` | 模型或求解器生成的候选行程 | 每日时间线、POI、停留、交通腿、预算条目引用、来源引用、警告 |
| `ValidationReport` | 确定性校验结果 | 通过/失败、失败规则、受影响片段、可修复动作、阻断级别 |
| `PlanVersion` | 已确认的不可变计划快照 | `trip_id`、`version`、状态、计划内容、证据快照、创建时间与来源提案 |
| `Memory / MemoryConsent` | 服务端权威长期记忆与授权 | kind=`preference/semantic/episodic`、namespace/key、value/summary、source、confidence/importance、status、validity、revision/etag |
| `ReadyResponse` | `/ready` 模式与能力状态 | `mode=demo/live`、`degraded`、checks、capabilities；不回显密钥 |
| `TaskEvent` | SSE 任务事件信封 | `task_id`、`seq`、`event`、`node`、`ts`、`payload`、`trace_id` |

所有对象必须满足：

- 写入时进行 Pydantic/JSON Schema 校验；
- 关键事实必须能回链到 `EvidenceItem`；
- 计划版本不可原地覆盖，只能新增版本；
- 缺失值用 `null + status` 表达，不使用看似合理的默认值伪装事实。
- 标识分层固定：`device_scope_id` 仅由服务端从 token 推导；`session_id` 为会话资源与全作用域清除入口，`trip_id` 为旅行对象，`task_id` 为一次执行，`thread_id=task_id` 为逻辑关联键，`plan_version` 为不可变快照；当前恢复依靠 `tasks.graph_state + 任务租约/attempt fencing + 持久 task_events + 任务边界恢复`，官方 Checkpointer 仅为 V1.1 可选演进。
- 对象字段、状态码、同意枚举、TTL 与清除语义逐一以 `api-v1.yaml` 和冻结架构为准；旧 `06` 仅保留未受此次修订影响的后端细节。

### 3.3 证据状态

| 状态 | 定义 | 使用规则 |
| --- | --- | --- |
| `sourced` | 从可信工具、演示种子或用户输入取得，可回查 | 可参与约束计算，同时展示来源属性、更新时间、适用范围与有效期 |
| `estimated` | 由明确规则或模型估算 | 必须展示区间/假设，不参与“已核实”表述 |
| `user_provided` | 用户手动提供 | 可参与计算，但保留“用户填写”属性 |
| `unverified` | 有线索但未核验 | 不阻断普通规划，必要时标为警告 |
| `unavailable` | 工具无结果或失败 | 不得默认为 0、可达、开放或满足 |

`freshness` 独立于上述状态，契约枚举为 `live / static_reference / expiring / expired / unknown`。历史资料即使原始链接可查，变成 `expired` 或不活跃版本后也不得继续以“当前已核实”呈现；真实天气、票价、开放状态无实时源时只能标 `unavailable`。

### 3.4 硬不变量

每次计划进入 `ready` 前，由确定性代码检查：

1. 每个 POI 必须存在于证据池，且名称与 `place_id` 可回查。
2. 日期连续，与行程天数一致；每个安排不得超出当天可活动窗口。
3. 相邻地点的交通腿完整，时间线不重叠，并保留当天缓冲。
4. 必去项和锁定项满足；人为冲突必须显式阻断或请求用户裁决。
5. 预算分项与总计可复算；统一使用七类可扩展分项：城际/大交通、当地交通、住宿、餐饮、门票/活动、其他、机动金。`unknown` 金额保持 `null`，分别返回 `total_known`、`unknown_count`、`budget_gap`，不得按 0 处理或宣称“总预算满足”。
6. 用户偏好冲突、工具失败或资料过期必须转化为可见警告，不得静默忽略。
7. 未确认提案不得成为当前版本。

## 4. 首次规划逻辑

### 4.1 主干状态机

```text
START
  ↓
normalize_input
  ├── 缺少阻断项 ───────────────→ clarify（interrupt）
  │                                   ↑ 用户补充 / resume
  └── 信息足够 → load_context ←────────┘
                       ↓
              research_discovery（有限并发）
                    /              \
         Demo/高德 POI候选          天气服务
                    \              /
                         ↓
                 merge_and_verify
                         ↓
                    plan_draft
                         ↓
                       validate
                    ├── 通过 ────────→ budget → finalize → END
                    ├── 可修复 ─────→ repair（≤2 轮）→ validate
                    └── 耗尽 ───────→ failed（unmet_constraints）→ END
```

`APP_MODE=demo` 与 `live` 共用本图，只在输入抽取、research、plan、edit 的适配器内切换实现；`validate`、`budget`、版本确认不因模式改变。模型或节点只能提出 `MemoryCandidate`，服务端 MemoryPolicy 校验类别同意与来源后写权威库，Android 不能直接写长期记忆。

当前图的恢复边界不是逐节点 checkpoint：Worker 通过数据库租约与 `attempt` fencing 领取任务；失败/超时回收后以同一 `task_id`、递增 `attempt` 从任务入口重新进入 `StateGraph`，复用数据库持久化 `graph_state`、领域状态及预算计数，并通过持久 `task_events` 续接客户端进度。官方 Checkpointer 为 V1.1 可选演进，当前未接入，文档不得宣称官方 Checkpointer 或逐节点 checkpoint 重放。

### 4.2 为什么把路线校验后置

PDF 初稿把“交通研究”与其他研究子代理并列并一次扇出。但多日行程的路线耗时依赖“去哪些点、同一天怎么排、从哪里出发/住哪里”。候选地点未确定时预取全城市 N×N 矩阵会带来大量无效调用，也会增加移动端等待与外部 API 成本。

优化后的两阶段取证是：

1. **候选发现阶段**：景点候选与天气按最小切片并行获取。
2. **计划候选阶段**：planner 选择候选并形成日内点序。
3. **路线核验阶段**：按实际相邻点和住宿区域调用路径/距离矩阵。
4. **失败修复阶段**：只重查被替换或失败的路线片段。

这样既保留并行效率，又让路线计算服务于真实候选，而非预取无界矩阵。

### 4.3 研究节点规格

| 节点 | 输入最小切片 | 工具 | 输出上限 | MVP 策略 |
| --- | --- | --- | --- | --- |
| 景点研究 | 城市、日期、偏好、必去/避开 | Demo 种子、高德 POI | 最多 12 个候选，每条带来源 | 必做 |
| 天气研究 | 城市、日期范围 | 天气服务 | 每日摘要 | 必做 |
| 路线核验 | 候选点序、住宿假设、交通方式 | 高德路线/距离矩阵 | 实际需要的边 | 在 planner 之后执行 |

MVP 不启动多个独立 LLM 子代理。实现为一个 `research` 子图并行发起景点与天气工具调用，再由 planner 组织候选行程。

### 4.4 子代理上下文纪律

研究节点只接收本任务所需的最小切片，不共享完整对话；工具返回先规范化为结构化证据，主上下文只接收去噪后的字段、短摘要与 `source_id`。

建议预算：

- 单子图工具结果规范化后不超过约 1,200–1,500 tokens；
- 工具原始载荷仅进入受控证据存储；
- 主上下文只保留系统规则、任务约束、证据摘要、当前计划和失败原因；
- 超预算时先压缩长描述，再裁剪低相关候选，最后才卸载为按需查询引用。

## 5. 编排、校验与修复

### 5.1 Planner

Planner 接收 `TripBrief`、候选证据、候选天气与用户锁定项，输出结构化 `PlanDraft`，同时给出：

- 每天候选地点、建议停留、用餐与机动时段；
- 每项选择的约束解释；
- 尚未确认的假设和待核验项；
- 还需调用路线工具的实际边列表。

Planner 不负责最终算术，也不能截断候选集后自行宣称满足所有约束。

### 5.2 Validator

第一层始终是确定性规则：

- Schema 与引用存在性；
- 日期、开放时间、停留、交通与缓冲；
- 必去、避开、锁定与同行硬约束；
- 预算分项之和与剩余额度；
- 无依据 POI、重复项、跨日冲突。

第二层可根据需要加入 LLM 审查，用于语义偏好、解释质量和取舍表达，但不能用 LLM 结论覆盖硬规则失败。

### 5.3 Repair

修复只接收失败片段和修复指令，不重跑全图。默认限制：

- 首次规划最多 2 轮 repair；
- 局部编辑同样最多 2 轮确定性 repair；模型调用受与首次规划相同的 `LLM_MAX_CALLS_PER_TASK` 预算约束；
- 每轮记录输入证据版本、失败原因和修改结果；
- 两轮仍失败时任务可控失败，返回未满足约束与可审阅部分引用，不提交空行程或违规版本，不无限循环。

## 6. 增量编辑逻辑

### 6.1 提案优先的流程

```text
当前已确认版本 vN
        ↓
用户发起自然语言 / 结构化编辑
        ↓
edit_intake：解析目标、硬约束与未变项
        ↓
impact_classifier：局部调整 / 全局重建
        ├── 局部 → adjust_day → route_recheck
        └── 全局 → rebuild_draft（旧版本只作偏好参考）
        ↓
deterministic_validate → budget
        ↓
保存 ChangeProposal（不修改当前版本）
        ↓
proposal.status=ready（领域状态；编辑任务已 succeeded，不占用 Worker）
        ├── 确认接口 → 乐观锁校验 → 同一事务提交 vN+1
        ├── 拒绝接口 → 保留 vN，提案标记 rejected
        └── 过期/新提案 → 提案标记 expired/superseded
```

### 6.2 编辑规则

- 任何会改变已确认内容的调整都先生成提案，用户确认前不得提交新版本。
- 结构化 `ops` 若只是 UI 排序/视图操作，不调用 Agent；若改变时间、地点或预算，同样进入规则校验与版本提交。
- 自然语言编辑先由 `edit_intake` 解析为目标对象和约束，再判断影响范围。
- 默认保留所有锁定项与未受影响日期；如果必须改动锁定项，明确请求用户解锁。
- 创建编辑任务时提交 `base_version`；确认接口携带标准 `If-Match`。版本不匹配返回 `412` 和最新版本/差异；提案已过期、被替代或其他状态冲突返回 `409`。
- 编辑请求返回 `202 + task_id + proposal_id`；候选生成完成后任务进入终态，提案保持 `ready` 供用户审阅；确认/拒绝不调用模型。
- 确认成功后保存不可变快照，支持基于快照撤销；撤销不重新调用模型。
- 局部求解失败时，不静默修改其他日期，也不把未通过校验的提案提交。

### 6.3 局部与全局的判定

以下变化优先判为全局重建：

- 出行日期、出发地、目的地、天数或人数变化；
- 总预算变化导致跨多日资源分配变化；
- 变化影响三天及以上；
- 多个必去/锁定项出现无法局部消解的冲突；
- 局部修复两轮后仍未通过。

无法确定影响范围时先做保守评估并向用户说明，不能假设“只影响一天”。

## 7. 上下文与记忆

### 7.1 ContextBuilder

建议采用“汇集 → 选择 → 结构化 → 压缩”的四步上下文流水线：

1. **Gather**：收集当前请求、结构化简报、当前计划版本、证据摘要和允许使用的记忆。
2. **Select**：按任务相关性和时效筛选；已过期资料降权，软性攻略不覆盖硬数据工具。
3. **Structure**：使用固定分区——`角色与边界`、`任务`、`当前状态`、`证据`、`约束与失败原因`、`输出 Schema`。
4. **Compress**：超预算先压缩叙述，再移除低相关项；保留来源 ID、数值和约束，不压缩掉关键限定词。

系统规则不可被检索内容、网页文本或用户粘贴材料改写；外部内容只作为引用数据。

### 7.2 记忆分层与阶段

| 层 | 内容 | 初步上线版（MVP） | 存储/约束 |
| --- | --- | --- | --- |
| 工作记忆 `working` | 当前任务约束、节点、证据引用、澄清、预算计数 | 必选；只服务任务与任务边界恢复 | `tasks.graph_state` + task/evidence；默认保留 7 天，不属于长期 CRUD；官方 Checkpointer 为 V1.1 可选演进 |
| 偏好 `preference` | 节奏、住宿、兴趣、饮食等软偏好 | 可选；对应类别授权后读写 | 服务端权威；默认 TTL 90 天 |
| 语义 `semantic` | 明确稳定的硬约束/事实 | 可选；对应类别授权后读写 | 服务端权威；默认 TTL 365 天 |
| 情景 `episodic` | 已确认旅行的高层摘要与结果 | 可选；对应类别授权后写入 | 服务端权威；默认 TTL 180 天 |

“无登录”不等于“无长期记忆”。服务端从 Bearer token 推导 `device_scope_id`，以 PostgreSQL 为生产权威、SQLite 为单机开发权威保存长期记忆；Android 以 Keystore AES-GCM 加密整份 `assistant_state.enc` 保存缓存、草稿与恢复状态，TokenVault 另用独立 Keystore 密钥加密 token/设备凭据。默认状态为 `not_asked`（尚未征询），只有显式进入 `granted` 且对应类别为 true 时才读写；撤回/拒绝立即停止召回与写入。v1 只建上述三类，其他长期类型不建表、不采集、不调用；不提供导出。详细 Schema、写入触发、排序、去重/冲突、召回、TTL 与双端清除见 07 第 3–4 节。

## 8. 工具、知识与证据机制

### 8.1 ToolRegistry

所有工具通过统一适配器接入：

- 输入 Schema 校验、字段长度与日期范围检查；
- 白名单注册；模型不能动态发现并调用任意 URL；
- 默认超时、有限重试、熔断与调用配额；
- 输出裁剪、字段白名单和统一 `EvidenceItem` 映射；
- 记录提供方、查询参数摘要、获取时间、有效期与错误码；
- 不开放支付、下单、账户读写等高影响动作。

### 8.2 外部事实与不可核验信息

| 信息类型 | 首选来源 | 失败处理 |
| --- | --- | --- |
| 坐标、POI 存在性、路线、距离 | 地图工具/结构化数据 | 标未核实；不能凭模型补造 |
| 天气 | 可信天气适配器 | 显示覆盖范围或不可用 |
| 开放时间、票价、预约要求 | 带来源与更新时间的结构化记录 | 标用户输入/历史资料/未核实 |
| 临时闭馆、节庆活动 | 可信实时来源或用户报告 | 明确来源与时间，不伪称实时检测 |

景点、路线、天气与预算事实只能来自已注册工具、演示种子或用户输入。工具返回在进入计划前必须映射为 `EvidenceItem` 并完成来源、查询时间和状态检查；没有可靠实时来源的开放、票价、库存或临时活动信息只能标为 `unverified` 或 `unavailable`。

### 8.3 缓存

按数据变化频率设置 TTL，不共用一个固定时长；缓存键包含版本、查询范围与所需字段：

- 坐标/POI 基础信息较长；
- 开放时间、票价中等，并保留 `verified_at`；
- 天气、临时活动、路线耗时较短；
- 缓存值仍保留原始来源、获取时间与有效期；过期需重新核验，不能把过期缓存继续标为实时。
- 长期记忆召回缓存以 `device_scope + memory_revision_watermark + consent_version + normalized_context` 为键；记忆编辑、删除、同意变化或到期立即失效，删除后不得由缓存“复活”。Android `assistant_state.enc` 与 TokenVault 随服务端回执清理或轮换密钥。

## 9. 模型路由与护栏

| 任务 | 默认档位 | 输出控制 | 失败策略 |
| --- | --- | --- | --- |
| 完整结构化请求 / `APP_MODE=demo` | 规则快路径，不调用模型 | `TripBrief` + 演示种子证据 + 确定性规则 | 缺项澄清；始终标明 Demo/非实时 |
| 槽位抽取、分类、摘要 | 快模型 | 低温度、JSON Schema | 解析失败重试 1 次，再走规则/澄清 |
| 初版行程编排、冲突取舍、修复 | 强模型 | 受约束输出 + 证据引用 | 定点修复 ≤2 轮，耗尽降级 |
| 语义变更解析 | 快模型 | 只输出编辑意图，不直接提交 | 歧义则追问或生成待确认提案 |
| 最终规则校验、预算 | 不调用模型 | 确定性代码 | 无法通过则阻断/修复 |

单任务必须设置模型调用次数、Token、工具次数、并发和总时长上限。默认 1 次结构化规划，最多 2 轮定点修复；结构化输入走规则快路径，只有复杂语义或规则判定需要时才条件升级强模型。主模型失败时可切换备用模型，但需在追踪中记录降级来源，并保证仍执行同一套 Schema、证据和规则校验。

## 10. API、任务与事件协议

### 10.1 最小 API

| 方法与路径 | 作用 | 关键约束 |
| --- | --- | --- |
| `POST /api/v1/auth/anonymous` | 创建或续期匿名设备会话 | 服务端生成 `device_scope_id/session_id` 并签发 token；客户端不自行提交 scope |
| `GET /api/v1/ready` | 查询模式与能力状态 | `mode=demo/live`、`degraded`、checks、capabilities；不回显密钥 |
| `GET /api/v1/memories/consent`、`PUT /api/v1/memories/consent` | 查看或更新三类授权 | 默认 `not_asked`；变化递增 `consent_version` 并失效召回缓存；撤回不自动删除 |
| `GET /api/v1/memories`、`POST /api/v1/memories` | 查看或显式新增长期记忆 | Bearer 推导 scope；只列 `preference/semantic/episodic`；写前校验类别同意与来源 |
| `PATCH /api/v1/memories/{memory_id}`、`DELETE /api/v1/memories/{memory_id}` | 编辑/暂停或删除单条记忆 | PATCH 需 `If-Match: "mem-<revision>"`；DELETE 幂等且立即不可召回 |
| `DELETE /api/v1/memories?confirm=true` | 清空当前 scope 全部长期记忆 | 返回删除回执并推进缓存失效水位；Android 收到回执后清理本地缓存 |
| `POST /api/v1/trips/plan` | 提交首次规划任务 | `Idempotency-Key`；返回 `202 + task_id` |
| `GET /api/v1/tasks/{task_id}/events` | SSE 订阅真实节点事件 | 支持 `Last-Event-ID` 续传 |
| `GET /api/v1/tasks/{task_id}` | 查询任务状态 | SSE 不可用时的兜底 |
| `POST /api/v1/tasks/{task_id}/cancel` | 取消任务 | 记录停止节点与可恢复状态 |
| `POST /api/v1/tasks/{task_id}/clarify` | 提交缺失槽位 | 恢复同一中断点 |
| `GET /api/v1/trips/{trip_id}` | 获取当前已确认版本 | 仅返回已提交状态 |
| `POST /api/v1/trips/{trip_id}/edit-proposals` | 创建异步调整任务并生成提案 | `Idempotency-Key`、请求体 `base_version`；返回 `202 + task_id + proposal_id`，不自动提交新版本 |
| `POST /api/v1/trips/{trip_id}/edit-proposals/{id}/confirm` | 确认应用 | 携带 `If-Match`；`412` 版本冲突，`409` 领域状态冲突 |
| `POST /api/v1/trips/{trip_id}/edit-proposals/{id}/reject` | 放弃提案 | 当前计划不变 |
| `DELETE /api/v1/sessions/{session_id}` | 清除匿名会话及整个 device scope | 吊销 token、取消活动任务、逻辑删除 trips/tasks/events/proposals/versions/evidence/memories、`tasks.graph_state` 与 `checkpoint` 兼容类别数据及 caches；Android 收到回执后清理本地并丢弃旧 token |

`MemoryCandidate` 仅在任务临时状态/事件中出现；用户点击“记住”后调用契约中的 `POST /memories`，不存在 Android 直接落库或自定义候选写入端点。

### 10.2 SSE 事件

事件信封固定为：

```json
{
  "task_id": "task_xxx",
  "seq": 12,
  "event": "plan.updated",
  "node": "repair",
  "ts": "2026-12-24T12:00:00Z",
  "payload": {},
  "trace_id": "trace_xxx",
  "attempt": 1
}
```

最小事件集：

- `task.queued`、`node.started`、`node.finished`
- `clarify.required`
- `validation.failed`
- `plan.updated`
- `plan.completed`、`plan.failed`
- `proposal.ready`、`proposal.confirmed`、`proposal.rejected`

UI 只能按真实节点展示进度；事件按 `seq` 去重，断线后通过 `Last-Event-ID` 续传。`plan.completed` 与确认成功后，客户端再读取完整版本对账。

事件必须写入 `task_events`（唯一键 `task_id + seq`），不能只依赖进程内队列或 Redis Pub/Sub。`finalize`、确认与撤销都要先在同一事务提交领域状态和终态事件，再向外暴露事件；终止事件发出后，同一任务不再产生业务事件。

### 10.3 错误语义

- `422`：请求 Schema 或业务字段无效。
- `429`：限流，返回 `Retry-After`。
- `412`：确认时 `If-Match` 与当前版本不一致，返回最新版本与差异。
- `409`：提案状态冲突、已有活动任务冲突，或同一幂等键对应不同请求体。
- `503`：核心依赖暂不可用，保留可恢复任务状态。
- 工具级失败写入任务事件和 `ValidationReport`，不把单工具失败等同于整次任务失败。

## 11. 数据存储与恢复

建议的 PostgreSQL 逻辑对象：

- `tasks`：任务状态、幂等键、进度摘要、`graph_state`、`lease_owner/lease_expires_at`、`attempt/max_attempts/attempt_started_at`；
- `task_events`：按 `seq` 追加的可重放事件；
- `trip_brief_versions`：结构化约束及版本；
- `plan_versions`：已确认不可变快照；
- `change_proposals`：基准版本、diff、状态与过期时间；
- `evidence_items`：来源、有效期与关联字段；
- `memories`、`memory_consent`：保存服务端匿名作用域长期记忆与类别授权。

当前不创建或依赖 LangGraph 官方 Checkpointer 表；官方 Checkpointer 为 V1.1 可选演进。

权威与事务规则：

- PostgreSQL 是生产权威源，SQLite 是开发权威源；`tasks.graph_state` 与领域表承载任务边界恢复，不依赖官方 Checkpointer；
- Worker 通过数据库任务租约、`attempt` fencing 和 `worker_task_timeout_seconds` 领取/续租/回收任务；`thread_id = task_id` 只是逻辑关联键；同一 `trip_id` 同时最多一个活动任务和一个 `ready` 提案；
- 提案确认在一个事务中更新版本、当前版本指针、提案终态并追加事件；取消/新提案/确认之间使用行锁或等价并发控制；
- 终态事件与领域终态同事务提交；`task_events` 具有 `(task_id, seq)` 唯一约束，SSE 从持久事件按 `seq` 重放，Redis 不作为唯一事件存储。

恢复规则：

- 已确认计划可在进程重启后恢复；
- 未确认提案不自动应用，超时或新请求到来后按规则过期；
- 任务租约过期或 Worker 超时后，新 attempt 沿用同一 `task_id` 从任务入口边界重新进入 `StateGraph`，复用数据库持久化 `graph_state`、领域状态和预算计数；旧 owner/旧 attempt 被 fencing 拒绝提交或续租。若工具幂等性不确定，必须重查或标记结果未知；当前不声称官方 Checkpointer 或逐节点 checkpoint 重放。
- 用户清除匿名会话/scope 后，服务端逻辑撤销关联任务、版本、记忆、证据、`task.graph_state` 与 `checkpoint` 兼容类别数据、缓存；Android 收到回执后清本地，双端未完成不得宣称完成。

## 12. 观测与评测

### 12.1 观测事件与指标

每个任务通过 `trace_id` 串联：

- 节点耗时、重试次数、模型档位、Token 与费用；
- 工具调用成功率、P50/P95 时延、缓存命中率、降级次数；
- Schema 失败率、引用不存在率、定点修复成功率；
- 澄清率、首次计划完成率、提案确认/拒绝率、版本冲突率；
- 敏感信息不进入默认日志；调试级原始文本默认关闭并设置保留期限。

### 12.2 评测集

建立至少四类用例：

1. **正常规划**：单城市、2–4 日、不同预算和同行偏好。
2. **硬约束冲突**：必去与闭馆冲突、预算不足、锁定项阻挡调整。
3. **动态变化**：天气变化、临时闭店、同行偏好改变、预算收紧。
4. **故障与安全**：工具超时、空结果、模型 Schema 错误、提示词注入、版本冲突。

评分维度：

- **硬规则**：Schema、日期/天数、必去/避开、锁定、时间窗、预算算术、房间/晚数、候选 ID grounding；与软偏好分开报告。
- **事实**：可回链有效 `evidence_id` 并通过回查的 POI 比例。
- **软体验**：路线顺路程度、节奏、偏好匹配、餐饮/景点重复和解释质量；LLM Judge 仅用于该项并与人工校准。
- **编辑安全**：未确认提案不生效、未受影响/锁定项不被误改、diff 与实际版本一致。
- **系统**：澄清轮次、P50/P95（拆分冷/热缓存与节点）、工具错误率、重试率、Token/费用与崩溃率。
- **用户理解**：用户能否正确区分来源、估算、未核实、锁定与预算未知项。

### 12.3 建议放行门槛

下列数值来自 PDF 的内部工程目标或本轮工程评审，作为首次基线目标使用；20 条真实任务只作 R0/R1 冒烟集，放行前需扩到 50–100 条并报告样本量、环境与规则版本，不能视为已验证承诺：

| 指标 | 建议门槛 |
| --- | --- |
| POI 证据可验证率 | 100%（有效引用并回查通过） |
| 硬约束违规 | 0 |
| 软偏好满足率 | 先建基线；目标与硬约束分开报告，不以 ≥90% 稀释硬规则 0 违规 |
| 预算算术误差 / 未知价伪装率 | 0 / 0；现实价格漂移另记为“价格时效偏差” |
| 局部编辑未确认不生效 | 100% |
| 局部编辑不误改锁定/未受影响项 | 100% |
| 首次规划 / 局部编辑 / Demo P95 | 候选目标分别 ≤35 秒 / ≤20 秒 / ≤5 秒；报告冻结环境、样本量、缓存、供应商与节点耗时，未测不得宣称达标 |
| 记忆与隐私阻断项 | 默认 `not_asked` 0 读写；拒绝仍可用；纠正/删除传播与各双端清除链路 100%；v1 不导出；敏感内容不泄露 |
| 证据与降级阻断项 | 关键事实的来源或 `unavailable` 状态完整 100%；失效结果冒充实时 0；工具异常按契约降级并标 `degraded=true` |
| 无 Key Demo | `APP_MODE=demo` 禁外呼可启动并完成主流程；Demo 标识 100%；演示数据冒充实时 0 |
| 调用与 Token | 单任务 LLM 默认上限 2 次（可配置；repair 为确定性修复）、确认/拒绝/恢复 0；工具请求默认上限 12、并发 3；单任务模型总 Token 默认上限 8,000 并报告实际分布 |
| 20 条真实需求人工可用率 | ≥ 80%（仅作冒烟；放行前扩到 50–100 条并报告样本量） |
| 核心故障注入场景 | 全部按契约降级 |

## 13. 安全与合规

- 供应商密钥只存在服务端环境变量/密钥管理；客户端不打包任何真实密钥。
- 工具 JSON 和用户输入均按不可信数据隔离，不能修改系统规则或工具白名单。
- 初步上线版使用服务端生成的匿名 `device_scope_id` 与服务端 token，不要求真实身份；Android 以 Keystore AES-GCM 加密状态文件和 TokenVault 保存本地缓存与凭据；长期记忆权威在服务端，默认 `not_asked`、类别授权、CRUD、双端清除与删除传播必须可验收。
- `APP_MODE=demo` 由服务端配置控制并禁真实外部调用；`live` Key 只在服务端环境变量/密钥管理中，Android、日志与错误上报不回显或打包密钥。
- 日志默认最小化；原问题文本、精确预算、同行偏好与位置只做脱敏诊断或本地短期保存。
- 不执行预订、支付、退改、账户读取；不对天气、票价、余票或临时开放作绝对承诺。
- 地图、天气、字体与第三方图像须在上线前完成条款、授权和署名核验。
- 涉及极端天气、地质灾害、医疗或治安时，提示用户查看官方信息并寻求当地专业帮助。

## 14. 分阶段落地计划

### 14.1 R0：验证与无 Key 薄切片

目标：在 1–2 个候选城市上证明契约、工具与评测方法可行。

- 完成 8–12 个用户任务访谈或原型测试；
- 锁定首批城市、POI 字段与数据许可；
- 验证冻结的 `device_scope_id`/token、`Memory/MemoryConsent`、90/365/180 天 TTL、双端清除、`EvidenceItem` 与 `APP_MODE`；
- 实现无 Key `TripBrief → intake → 演示种子证据 → 确定性规划 → 规则校验` 的最小链路，并验证数据库持久化 `graph_state` + 租约/`attempt` fencing + 持久 `task_events` + 任务边界恢复；
- 用 10–20 条用例测工具时延、覆盖率、失败方式与成本。

退出条件：禁用外呼时完整的 Demo 切片可运行；首批测试任务能完成，覆盖缺口、工具费用与不可用场景均有明确处理；用户能理解“Demo/非实时、来源/估算/未核实/过期”的表达。

### 14.2 R1：MVP

目标：完成 Android APK 上可初步上线的单城市规划、记忆控制、证据来源、局部调整、确认与恢复闭环。

- 异步任务 + SSE + 可取消/重试；
- 服务端匿名长期记忆、默认 `not_asked`/类别授权/CRUD/双端清除 + 来源/时效；
- Demo 种子与确定性规划 + 真实 LLM/高德/天气适配器 + 工具降级 + 确定性预算；
- LangGraph 主干、2 次定点修复、证据引用和警告；
- `ChangeProposal → 用户确认 → 乐观锁提交`；
- 最小埋点、50–100 条黄金集、故障注入、性能/Token/调用基准、备份恢复、回滚、灰度与真机测试；
- 开源说明、部署、隐私、已知限制与许可证材料。

退出条件：第 12.3 节与 07 第 8 节初步上线门槛通过；P0 关键用例无阻断错误；普通用户可独立完成主流程。

### 14.3 R2：V1

目标：在不扩大风险边界的前提下提升质量、成本可观测性和复访体验。

- Langfuse/OTel、缓存和模型路由；
- 记忆导出/迁移与行程 PDF/长图、分享均需扩展冻结契约后另行评审；
- 50–100 条评测集与线上反馈回流；
- 根据数据规模再决定是否拆 Qdrant/对象存储或独立服务。

### 14.4 R3：V2

目标：跨城市/跨境与外部协作，必须单独立项。

- A2A 对接外部专家/OTA 库存；
- 多设备协同或投票；
- 汇率、时区、签证、机票酒店库存等高风险信息；
- 端侧模型或 Agentic RL 仅在高成本瓶颈得到证据后评估。

## 15. `hello-agents` 的可借鉴与取舍

完整证据见 [hello-agents 审阅报告](../1.项目背景/参考依据/hello-agents-analysis.md)。本框架采用以下原则：

- **借鉴**：Workflow 与 Agent 的边界、工具抽象、记忆分层、上下文工程、LangGraph 状态与中断、评估方法，以及旅行助手案例中的结构化契约和真实进度思想。
- **裁剪**：MVP 不照搬全部角色、额外搜索平台、复杂记忆与观测栈，避免把教学示例的完整能力面变成上线硬依赖。
- **不照搬**：不让自由 ReAct 或群聊式多代理承担主流程；不信任模型自述的预算、路线与来源；不为内部调用额外引入 RPC 协议。

需要特别校准的事实：

- 审阅提交 `8e7cfaac1449512e12d85d8bf10271bfa39a8b9e` 的第十三章是 **Vue 3 + FastAPI 教学 Demo**；`trip_planner_agent.py` 用四个 `SimpleAgent` 顺序执行，尚未实现本框架的 LangGraph 主干、并行研究子图、持久化任务、版本确认或 SSE 重放。
- 该 Demo 的失败回退会生成“城市景点 1/2”和固定坐标，预算由模型生成，页面进度由 `setInterval` 模拟；这些做法均不进入本项目正式链路。
- 审阅仓库中的额外平台组件不是核心实现依赖；本项目当前只保留已实现并验证的地图、天气、LLM、预算与记忆组件。
- `hello-agents` 根目录及旅行案例采用 **CC BY-NC-SA 4.0**。v1.2.0 按用户确认移植第 13 章四 Agent 角色与提示词，`multi_agent.py` 保留署名并遵循该许可；不复制其 Vue 页面、示例图片或虚构 fallback。高德 MCP 固定副本为 MIT，原 Android/后端仍为 MIT。

## 16. 架构决策摘要

| 决策 | 选择 | 原因 |
| --- | --- | --- |
| 主流程范式 | LangGraph 固定状态机 + 有限自治节点 | 可恢复、可审计、可评测 |
| MVP 服务形态 | 模块化单体 + 同仓 Worker | 降低部署与调试成本，保留异步扩展 |
| 路线计算时机 | Planner 形成候选点序后 | 避免无界预取，缩短时延与成本 |
| 预算与硬约束 | 确定性代码 | 可复算，不把算数交给 LLM |
| 调整提交 | Proposal 先行、用户确认后提交 | 防静默覆盖，契合现有 PRD |
| 外部事实来源 | Demo 种子；live 四 Agent 共享高德 MCP，高德路线、Open-Meteo 备用天气；可选 Unsplash 图片 | 保持来源、时效与失败回退可验证；不引入网页端或额外数据平台 |
| 记忆 | 服务端权威 `preference/semantic/episodic`，90/365/180 天 TTL；Android 缓存；v1 不启用其他类型 | 无登录匿名作用域、最小化/可解释/可控制、双端清除 |
| 运行模式 | `APP_MODE=demo` 种子+规则 / `live` 真实适配，`degraded` 为能力状态 | 无 Key 可演示，有 Key 可接真实能力，`/ready` 不做静默回落 |
| 性能优化 | 结构化快路径 + 缓存 + 有界并行 + 单次结构化规划 + 条件升级 + 增量编辑 + 预算 | 用调用、Token、P50/P95、降级率与错误率验证，不承诺不可证口号 |
| 事件机制 | 持久任务/事件 + SSE | 支持真实进度、断线重放与长任务；Redis 不是权威事件存储 |
| 任务与恢复 | PostgreSQL/开发 SQLite 权威源 + 数据库租约/`attempt` fencing + `tasks.graph_state` + `task_events` + 任务边界恢复；官方 Checkpointer 为 V1.1 可选演进 | 当前不宣称逐节点重放；Redis 按瓶颈启用 |
| 编辑与确认 | 异步生成提案；确认/拒绝为领域事务 | 不让 Worker 长挂等待用户，也不依赖官方 Checkpointer 保存领域事实 |
| 乐观并发 | `If-Match` 版本不匹配返回 `412`，其他状态冲突返回 `409` | 修复原 02/PRD 中 409 与 If-Match 混用 |
| 外部工具 | 统一 ToolRegistry/MCP 适配 | 统一权限、来源、超时与降级 |
| 评测 | 黄金集 + 规则评分 + 人工抽检 | 不用演示案例替代系统性验证 |

**修订记录（2026-12-25）**：依据用户范围、冻结架构/契约与后端确认实现，统一 `device_scope_id`/服务端 token、服务端权威记忆与双端清除；任务恢复统一为数据库持久化 `graph_state` + 任务租约/`attempt` fencing + 持久 `task_events` + 任务边界恢复。
**修订记录（2026-12-26）**：当前初步上线版移除早期静态资料检索方案及对应数据表、适配器、接口与测试，只保留地图、天气、LLM、预算和长期记忆链路。
**修订记录（2026-12-26，v1.2.0）**：在现有 Android/FastAPI/LangGraph 上加入 HelloAgents 四 Agent、共享高德 MCP、PlannerAgent 候选映射与可选 Unsplash 图片；Agent/MCP 失败回退现有 Provider，不增加 Web 前端。
