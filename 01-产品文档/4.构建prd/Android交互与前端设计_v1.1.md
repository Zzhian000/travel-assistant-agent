# 旅行规划agent：Android 交互与前端设计

> 版本：v1.3.0 范围更新｜日期：2026-12-27｜状态：已纳入“4.构建prd”的产品文档更新稿
> 评审对象：产品范围、Agent 框架、项目结构、[后端架构评审与工程补充](../6.本地部署/后端架构评审与工程补充_v1.1.md)、`旅游规划Agent架构图.pdf` v1.0，以及 `datawhalechina/hello-agents`。
> 实现基线：[launch-v1.md](../../travel-assistant-agent/docs/architecture/launch-v1.md)、[memory.md](../../travel-assistant-agent/docs/architecture/memory.md)、[api-v1.yaml](../../travel-assistant-agent/docs/contracts/api-v1.yaml) 与 [contract-summary.md](../../travel-assistant-agent/docs/contracts/contract-summary.md) 冻结稿为客户端契约基线；长期记忆权威为 PostgreSQL（开发 SQLite），本文与实际接口、字段、状态、存储、TTL、清除或运行模式冲突时，以冻结稿为准。
> 文档边界：本文把产品流程落成 Android 交互、服务端匿名作用域记忆与授权、证据与来源展示、状态所有权、SSE 恢复、版本冲突和可访问性规范。本文仍为评审稿，不代表负责人已批准。

> **v1.2.0 界面边界**：仍只交付 Android APK，不新增 Vue/Web 前端。在线行程卡片新增可选 Unsplash 实拍图：后端返回 `image_url`、`image_thumb_url`、`image_credit`、`image_source_url`，Android 使用 Coil 展示圆角图片与摄影师署名并链接来源页；未配置 Key 或图片加载失败时不改变文字布局。界面不提供 AI 生图、相册保存、长图/海报、PDF 或图片分享。

> **v1.3.0 界面覆盖**：首页默认空态仅显示“请开始您的旅行”；有历史后依次显示“最近行程安排 / 继续安排行程 / 行程安排库”。删除本地演示模式、模式切换、设置页、记忆页与底部导航；首个页面固定为首页。行程页按时间线显示多个景点，并在每天摘要中显示餐食时间、住宿与天气，顶部显示长行前建议。

## 1. 评审结论

现有方案已经解决了“是否使用 LangGraph、是否做证据与确定性校验、是否让用户确认后再提交”等主方向问题。按用户范围，客户端还必须解决：**无登录下的匿名设备作用域、首次记忆同意、服务端长期记忆管理与双端清除、证据来源与时效、无 Key Demo 标识，以及状态如何恢复。**

本稿建议采用以下十一条前端原则：

1. **当前只做 Android 单端初步上线版**。截图中的 `frontend/package.json` 是 Vue Web 教学示例的示意结构，不是当前项目的交付形态；不维护 Web 与 Android 两套客户端。
2. **服务端已提交版本是唯一业务事实源**。`CommittedTrip` 只来自 `plan_versions`；本地编辑只进入 `draftOps`，确认前不覆盖当前版本。
3. **SSE 是变化通知，不是唯一真相**。流事件驱动页面更新，但冷启动、缺号、重连和终态都必须通过任务快照或行程版本接口对账。
4. **状态分层而不是堆在一个 `UiState`**。至少拆成简报草稿、任务快照、事件流连接、已提交行程、编辑草稿与提案、一次性 UI 事件。
5. **进度只展示真实节点**。不显示模拟百分比，不把“预计还需 10 秒”写成事实；阶段名映射必须与后端节点枚举共用契约。
6. **所有不确定性都要可见**。来源、更新时间、估算区间、`unknown` 价格、降级原因、未满足约束和锁定项必须使用文字与图标，不只依赖颜色。
7. **长期记忆由服务端权威、客户端仅缓存与提交意图**。TokenVault 使用独立 Keystore 密钥保存 token/设备凭据密文；StateFileStore 以 Keystore AES-GCM 加密整份 `assistant_state.enc`，只缓存本机状态、草稿与恢复信息。查看/编辑/删除/清空必须调用服务端；离线只读缓存，不能冒充已写入或已清除。
8. **先冻结契约和异常夹具，再画页面**。服务端与客户端共用 OpenAPI/JSON Schema；每个页面状态都能由固定测试夹具复现。
9. **无登录不等于无记忆**。`/api/v1/auth/anonymous` 创建服务端 `device_scope_id` 并签发匿名 token；长期记忆默认 `not_asked`，只有显式类别同意后才读写；不出现登录、注册或账号页。
10. **Demo 与真实能力可见**。`APP_MODE=demo` 必须无 Key 跑通并持续显示“本地演示·非实时”；`live` 由 `/api/v1/ready` 展示能力，`degraded=true` 逐项提示，不静默回落。
11. **任务恢复只承诺任务边界**。后端当前采用数据库持久化 `graph_state`、任务租约/`attempt` fencing、持久 `task_events` 与任务边界恢复；客户端只用任务快照和事件游标对账，不展示或暗示官方 Checkpointer、逐节点 checkpoint 重放。官方 Checkpointer 为 V1.1 可选演进。

## 2. 范围、角色与成功标准

### 2.1 初步上线版客户端范围

客户端完成 Android 无登录、服务端匿名作用域长期记忆、单城市规划与有限调整的初步上线闭环：

- 首次匿名初始化并将服务端 token 存入 Keystore；说明 `device_scope_id` 数据域，默认 `not_asked`，让用户选择“仅本次”或对 `preference（90 天）/ semantic（365 天）/ episodic（180 天）` 逐类授权；
- 新建、继续旅行，或经确认清除整个匿名作用域；
- 查看、编辑、暂停、删除服务端记忆，撤回同意、清空全部记忆或清除整个匿名作用域；拒绝授权仍可使用当前会话；v1 不导出；
- 表单与自然语言形成 `TripBrief`，展示记忆预填来源、默认值、推断项和待澄清项；
- 提交异步规划任务，展示真实阶段，支持取消、失败恢复和澄清后继续；
- 查看按日行程、预算口径、证据来源/更新时间/有效期、锁定项和警告；
- 对已确认行程发起调整，审阅 `ChangeProposal` 的 diff，再确认、拒绝或撤销；
- 断网或进程重启后恢复最后已确认版本、输入草稿和进行中的任务；无 Key 环境仍可进入明确标识的 Demo。

### 2.2 初步上线版明确不做

- 账号登录、账号/“我的”页、自动静默画像、跨设备同步；
- 多人实时协同、投票、CRDT、WebSocket；
- OTA 下单、支付、退改或读取用户账户；
- 客户端直连地图、天气、搜索或模型供应商；
- 模拟进度条、隐藏思维链展示、直接渲染未经净化的 Markdown/HTML；
- 在确认前把候选提案、模型草稿或失败结果写成已提交行程；
- 为了演示同时维护 Web、Android 两套正式客户端。

长期记忆属于本期范围；不做的是“没有告知和同意的画像”。`working` 仅存在于任务快照/服务端运行态，不进入记忆中心；v1 长期记忆只支持 `preference / semantic / episodic`，不建或调用其他类型。

### 2.3 前端成功标准

- 普通用户能在不阅读说明文档的情况下提交一次规划，并看懂“系统正在做什么、结果是否完整、依据来自哪里”。
- 用户在确认提案前始终能明确区分“当前版本”和“待确认版本”。
- 任意单次网络抖动、SSE 断流、页面旋转或进程被杀后，都不会重复提交任务、重复确认提案或把旧事件覆盖到新版本。
- 所有阻断级错误都有可执行下一步：修改输入、重试、放弃或清除会话。
- 关键状态通过颜色之外的文字、图标和语义标签表达；TalkBack、200% 字体缩放与横屏不遮挡主操作。
- 用户能正确区分“仅本次”“已开启记忆”“Demo 非实时”“实时来源”“历史/过期”与“未覆盖”；拒绝授权不产生功能阻断。

## 3. 信息架构与导航

### 3.1 页面清单

| 页面 | 路由语义 | 主要目的 | 进入条件 | 退出结果 |
| --- | --- | --- | --- | --- |
| 本次旅行 | `trip_home` | 展示空态、草稿、进行中任务或当前已确认版本 | 启动应用 | 新建简报、继续任务、查看行程或进入记忆与数据 |
| 旅行简报 | `brief_editor` | 以表单或自然语言收集与校正约束 | 新建旅行或编辑草稿 | 产生 `brief_version` 并进入规划 |
| 规划进度 | `task_progress` | 展示真实阶段、澄清问题、取消和失败恢复 | 任务为 `queued/running/awaiting_input` | 澄清恢复、取消、重试或进入可读结果 |
| 行程总览 | `trip_overview` | 按日查看时间线、地图、交通腿、锁定与警告 | 存在当前已确认版本，或用户查看明确标记的降级候选 | 发起调整、查看证据/预算或返回首页 |
| 预算与依据 | `trip_evidence` | 解释价格口径、分项、未知项、证据来源与时效 | 从行程条目或预算摘要进入 | 返回定位原条目 |
| 调整与对比 | `change_review` | 输入变化、等待提案、查看 diff 并确认/拒绝 | 对已确认版本发起调整 | 新版本生效、拒绝或处理冲突 |
| 记忆与数据 | `memory_center` | 切换三类同意，查看/编辑/暂停/删除服务端记忆，清空长期记忆或清除整个匿名作用域，查看双端进度、隐私与边界 | 任意稳定页面 | 服务端回执 + 本地清理后完成，或返回 |
| 首次记忆选择 | `memory_consent` | 首次说明无登录、服务端匿名作用域存储、`not_asked` 默认与拒绝后果 | 首次启动或撤回后重选 | 按类别授权或选择仅本次使用 |

不设置登录、注册、找回账号或“我的”页面；记忆中心只管理本安装数据。

### 3.2 导航规则

- 顶层只保留“本次旅行”和“记忆与数据”两个稳定入口；其余页面作为单向任务流，不增加复杂底部导航。
- 页面栈使用明确的业务路由，不把弹窗状态作为唯一导航状态；进程恢复后应能回到可解释页面。
- 进入结果页时保留来源页面、选中日期、地图视口和滚动位置；用户从证据详情返回时定位原条目。
- 提交规划或生成提案后，系统返回 `task_id` 才进入进度页；网络失败不会先展示“成功”页面。
- 清除会话成功后清空导航回栈，避免 `Back` 返回已删除内容；清除请求未获服务端确认前不宣称完成。
- 首次记忆选择不能通过系统返回跳过说明；选择“仅本次使用”对应 `denied`/类别全 false，进入正常规划；默认未处理状态为 `not_asked`，不得视为同意。
- 系统返回键在“确认提案”或“丢弃未保存草稿”时优先触发明确确认，但不拦截系统级无障碍返回手势。

## 4. 客户端状态模型

### 4.1 状态所有权

```text
AttachedState
├── AnonymousSessionState
│   ├── tokenRef（Keystore）/ sessionId / deviceScopeKnown
│   ├── consentStatus（not_asked/granted/denied/revoked）
│   ├── consentVersion / memoryCategories(preference,semantic,episodic)
│   └── pendingDeleteReceipt / localPurgeRequired
├── RuntimeViewState
│   ├── mode（demo/live）/ degraded
│   ├── demoBanner / capabilityStates / readyChecks
│   └── lastRuntimeSyncAt
├── MemoryViewState
│   ├── itemsById / revision / etag / conflicts / editDraft
│   ├── pendingWriteCandidates / pendingDeleteIntent
│   ├── serverReceipt / localPurgeDone / purgeDeadline
│   └── filter / lastUsedReason / cacheAsOf
├── BriefDraft
│   ├── formFields / sourceText
│   ├── inferredFields / defaultedFields
│   ├── validationErrors
│   └── dirty / persisted
├── TaskSnapshot
│   ├── taskId / tripId / kind / status
│   ├── currentStage / completedStages
│   ├── pendingInterrupt
│   ├── retryOfTaskId / resourceRef
│   └── lastEventSeq
├── StreamState
│   ├── Idle / Connecting / Connected
│   ├── Reconnecting(attempt, reason)
│   └── Stopped(terminalReason)
└── TripViewState
    ├── committedVersion / committedPlan
    ├── evidenceById / selectedDayId
    ├── draftOps / localPreview
    ├── activeProposal / expiredProposalNotice
    └── mapViewport / listScrollAnchor

EphemeralState
├── oneShotMessages / snackbar / analytics queue
└── networkAvailable / lastServerSyncAt
```

状态边界：

- `CommittedTrip` 只能由 `GET /api/v1/trips/{trip_id}`、终态后的版本对账或确认/撤销成功响应更新。
- `TaskSnapshot` 以 `GET /api/v1/tasks/{task_id}` 为准；SSE 只增量更新可由事件确认的字段。
- `StreamState` 是纯连接状态，不代表业务任务成功；`Connected` 且任务仍 `running` 时页面仍应显示处理中。
- `draftOps` 只保存本地待提交操作或后端返回但尚未确认的提案标识，不得写入 `committedPlan`。
- `selectedDayId`、`mapViewport` 和滚动锚点属于界面偏好，不进入领域版本，也不参与 diff。
- `MemoryViewState` 只缓存服务端授权返回的数据；所有新增/编辑/暂停/删除/清空先调用 `api-v1.yaml` 端点，服务端成功后刷新缓存。`consentStatus=not_asked/denied/revoked` 或类别 false 时不得召回或写入。
- `RuntimeViewState` 来自 `/api/v1/ready`：`mode` 只有 `demo/live`，能力降级由 `degraded` 表达；任何 demo 页面都必须保留固定可见标识，不能仅靠一次性提示。
- 清除完成需同时满足 `serverReceipt` 已接受逻辑删除且 `localPurgeDone=true`；任一未完成时保持待处理/阻断态。

### 4.2 业务状态机

后端任务状态沿用 `06` 的领域状态机：

```text
queued -> running -> succeeded
                    |-> failed
                    |-> cancelled
                    |-> awaiting_input -> queued/running
                                         |-> expired
                                         |-> cancelled
```

客户端页面状态机应与领域状态解耦：

```text
Home
 ├── FirstRun -> MemoryConsent -> Empty / BriefEditor
 ├── Empty -> BriefEditor
 ├── Draft -> BriefEditor
 ├── ActiveTask -> TaskProgress
 ├── CommittedPlan -> TripOverview
 └── PendingDeletion -> ReconnectToDelete

BriefEditor -> SubmittingBrief -> TaskProgress
TaskProgress
 ├── Running -> Running
 ├── AwaitingInput -> ClarificationSheet -> SubmittingAnswer -> TaskProgress
 ├── Succeeded -> ReconcilingVersion -> TripOverview
 ├── Failed -> FailureRecovery
 └── Cancelled -> TaskProgress(Cancelled)

TripOverview -> DraftingChange -> SubmittingChange -> ProposalGenerating
ProposalGenerating
 ├── Ready -> ChangeReview -> Confirming -> VersionReconciled -> TripOverview
 ├── Ready -> Rejecting -> TripOverview
 ├── Superseded/Expired -> ChangeReview(Expired)
 └── Failed -> ChangeReview(Error)

MemoryCenter
 ├── View/Create/Edit/Pause/Delete -> ServerMutation -> CacheRefresh -> Done
 ├── ClearAllMemories -> DELETE /memories?confirm=true -> LocalMemoryPurge -> DualDone
 └── ClearAnonymousScope -> DELETE /sessions/{id} -> LocalPurge + TokenDiscard -> NewScope
```

硬规则：

- 服务端终态不可逆；客户端即使稍后收到迟到事件，也不能把终态改回 `running`。
- 取消与完成可能竞争。用户点击取消后显示“正在请求取消”，直到收到 `task.cancelled` 或快照已终态；若先收到 `plan.completed`，以服务端先提交的终态为准并进入结果对账。
- 用户重试失败任务时创建新 `task_id`，携带 `retry_of_task_id`；仅平台自动恢复同一执行时复用原任务。
- 平台自动恢复可沿用同一 `task_id` 并递增 `attempt`，Worker 从任务入口边界重新进入 `StateGraph`；进度以服务端 `task_events`/快照为准，不将 `attempt` 增长解释为前端逐节点重放。
- 进度页不能依据 `ts` 排序事件；只按同一任务内 `seq` 排序和去重。
- 清空长期记忆与清除整个 scope 必须先阻断旧缓存参与召回；完整 scope 清除必须覆盖服务端 `tasks.graph_state` 与 `checkpoint` 兼容类别数据（不代表官方 Checkpointer 已接入）。服务端回执失败不得宣称完成；只有服务端接受删除且本地缓存清理完成才显示双端动作完成，`pending_cleanup` 物理清理状态单独展示。

## 5. 页面与关键流程规范

### 5.1 启动、继续与冷启动恢复

启动时先读取 TokenVault 中的 token/设备凭据密文、待清除标记、草稿与加密状态，再调用 `/api/v1/ready` 和会话快照；在服务端响应前只展示中性恢复态。首次安装调用 `/api/v1/auth/anonymous` 得到 `device_scope_id/session_id` 与 token，再进入 `memory_consent`。

恢复顺序：

1. 读取 TokenVault 凭据密文、`assistant_state.enc` 服务端缓存、同意状态、待清除标记、已确认快照和草稿；无 token 时调用匿名初始化，首次进入 `memory_consent`。
2. 查询 `/api/v1/ready` 与会话/旅行最新快照；服务端不可达时进入只读离线态，只可查看缓存，不可假设写入/编辑/删除成功。
3. 若存在活动任务，先拉取 `GET /tasks/{task_id}`，以服务端状态、`attempt` 和最新 `last_event_seq` 渲染，再从该游标连接 SSE；若 Worker 已按任务租约回收，同一 `task_id` 可能从任务边界进入新 `attempt`，客户端不依赖或宣称逐节点 checkpoint 恢复。
4. 若本地缓存版本落后于服务端，先更新已确认版本，再恢复界面选择；若本地存在 `draftOps`，提示其基于旧版本。
5. 若存在待清除记录，按“清空全部记忆/清除整个 scope”优先重试并等待服务端回执；收到回执后清理本地，未完成前阻断旧预填、旧任务与旧缓存。

### 5.2 旅行简报

简报页支持表单与自然语言入口，共享同一个结构化结果：

- 表单必填项至少包括目的地、起止日期、人数、预算及口径；可选偏好、同行者、必去、避开、锁定和到达/返程约束。
- 仅在已授权且未撤回时，用少量记忆预填；每个字段展示“来自记忆·可修改/忘记”，当前输入覆盖历史值，不得自动写入。
- 自然语言解析成功后展示结构化摘要、`inferredFields` 和 `defaultedFields`，用户可逐项修改；解析失败不得静默填默认值。
- 阻断字段缺失时，行内解释为什么需要该信息；一次最多提交 3 个澄清问题，系统不能把不可推断字段自行补全。
- 同行偏好冲突要并列展示来源角色、冲突项和可选裁决，不只给一个笼统“偏好冲突”错误。
- 提交前展示预算口径（总额/人均、币种、包含项目）；未知价格可用“待核实”，但表单应提示它会影响预算完整性。
- 保存本地草稿只证明草稿已写入 Keystore AES-GCM 加密状态文件 `assistant_state.enc`，不得显示“已创建行程版本”。

### 5.3 任务提交、真实进度与 SSE

提交流程：

1. 用户点击提交时立即禁用重复点击，但保留可恢复的 `Idempotency-Key` 和请求体哈希。
2. 服务端返回 `202`、`task_id`、`status_url` 和 `events_url` 后进入进度页。
3. 页面先显示 `task.queued` 或任务快照中的当前阶段，再建立 SSE。
4. 每个 `node.started` 进入当前阶段，`node.finished` 标记完成；展示阶段短名和已完成的真实同步，不计算百分比。
5. 用户可取消、切到后台或返回首页；任务由服务端持续执行，不依赖页面长连接存活。

SSE 客户端要求：

- Android 使用 OkHttp 流式读取；设置连接、读写超时，并识别服务端注释心跳。心跳只刷新连接状态，不制造业务进度。
- 首次订阅不用猜测最早序号：先读取任务快照的 `last_event_seq`，再以 `Last-Event-ID`/查询游标从该位置续传；同时处理“订阅前已完成”的任务。
- 同一任务按 `seq` 去重并检查连续/单调性；发现缺号、快照状态与流状态矛盾时，关闭流、重拉任务快照和最新版本，再从确认后的游标重连。
- 重连采用指数退避并加抖动；仅网络错误、连接中断、服务端明确可重试错误触发。`401/403`、任务终态、资源不存在和应用进入不可恢复状态时不无限重试。
- 终态事件只更新任务摘要；随后必须拉取 `plan.completed` 指向的版本或旅行快照，核对成功后才切换当前页面的已提交版本。
- 流中仅消费 ID、状态、计数和安全短说明；遇到未知事件类型可记录匿名诊断并重新对账，不能崩溃或猜测 payload。

### 5.4 澄清、取消、失败与降级

**澄清**：

- `clarify.required` 中的 `pendingInterrupt` 渲染为结构化问题卡；支持选择、补充文本或“暂不回答”。
- 提交答案时使用稳定 `answer_id`，防重复点击；成功后复用同一 `task_id`、`thread_id` 恢复。
- 等待澄清不计作“失败”，展示任务已暂停、可回答或取消；过期后说明原因并允许新建任务。
- 页面不要求保持 SSE 连接等待用户数小时；提交答案后再按快照和游标续接。

**取消**：

- 入口仅对 `queued/running/awaiting_input` 显示，并说明已完成的工具结果不会变回已验证的最终计划。
- 点击后进入“取消请求中”，接口幂等；用户不能重复点击制造多个终止动作。
- 取消未完成前仍允许查看当前已确认版本；取消终态后保留草稿来源与重试入口，但不展示“成功计划”。

**失败与降级**：

- 用户可见错误分为：输入需修改、网络/连接、暂时不可用、数据覆盖不足、约束无法满足、版本/提案冲突、内部错误。
- `plan.completed` 只允许对应已通过硬校验并已提交的版本；若两轮修复后仍有阻断约束，任务以可控失败返回部分候选引用与 `unmetConstraints`，页面展示未满足约束、重试与修改条件入口，不得展示伪完整草稿或冒充已确认计划。
- 非阻断警告可以随有效版本展示，但要有数量、分类和可进入详情页的明确入口。
- `APP_MODE=demo` 固定展示“本地演示·演示数据，非实时”；`live` 下返回 `degraded=true` 时逐项说明地图、天气或模型能力缺失，禁止用演示种子补齐。
- “重试”创建带 `retry_of_task_id` 的新任务；“修改条件”返回简报或调整页；缺数据时显示具体失败范围，不提供“编几个景点继续”的兜底。

### 5.5 行程总览、地图与证据

- 顶部明确显示目的地、日期、人数、版本号和状态标签（当前已确认/待确认提案/降级草稿只允许在明确页面出现）。
- 按日分段展示时间线：地点/活动、停留、交通腿、缓冲、餐饮、住宿区域与机动建议；锁定项有文字标签和图标。
- 地图与列表围绕同一 `dayId/itemId` 联动；切换日或替换局部条目时保留可保留的视口与列表锚点，不强行回到页面顶部。
- 每条 POI 或事实都可打开证据详情：提供方、来源标题、获取/更新时间、适用时间、有效期、状态、覆盖字段和可回查链接；外部链接明确提示离开应用。
- 证据状态用文字标签表达：`sourced` 已核实来源、`estimated` 估算、`user_provided` 用户填写、`unverified` 待核实、`unavailable` 暂无数据；`freshness` 按契约表达 `live/static_reference/expiring/expired/unknown`。不得把“有来源”写成“实时绝对准确”，`expired` 或下线条目不得作为当前已核实事实。
- 预算默认以七类口径展示分项、总额、人均、已知总额、未知项数量和与预算的差额；未知价格显示 `—` 与“待核实”，绝不显示 0。
- 地图渲染失败时保留完整列表、交通腿与来源入口；初步上线版不依赖客户端截图导出含地图长图。

### 5.6 调整提案、确认、撤销与冲突

调整流程严格遵循 `proposal → 用户确认 → version`：

1. 用户从行程或“调整”入口输入自然语言或本地结构化操作，先形成 `draftOps`；页面持续展示已确认版本。
2. 提交后创建异步任务并持久化 `proposal(generating)`，复用进度、SSE、取消与断线恢复机制。
3. `proposal.ready` 只表示候选已可审阅，不改变当前版本；页面进入“调整与对比”。
4. 对比页按天展示保留、新增、删除、替换、移动，以及时间差、预算差、锁定检查和剩余警告；未受影响项明确折叠但仍可展开。
5. 用户确认时提交 `proposal_id`、`expected_current_plan_version` 和幂等键；确认接口不运行模型。
6. 成功后服务端原子提交新版本和提案终态；客户端先对账版本再切换当前行程。失败时不提前切换。
7. 拒绝只改变提案状态；用户可以继续在当前版本上提出新调整。
8. 撤销应调用恢复接口创建一个新的恢复版本，记录 `restored_from`，不在本地回写旧版本或删除历史。

冲突处理与 `06` 保持一致：

- 创建编辑任务时以 `base_version` 声明基准版本；确认时携带 `If-Match`。当前版本已变导致任一前置条件失败时返回 `412`，响应带 `latest_version`、最新快照与可选 diff；提案已过期、被替代或状态不允许时返回 `409`。
- 页面先说明“这份调整基于旧版本，未应用”，再展示最新版本与本地方案差异；提供“载入最新版本并放弃调整”和“保留我的意图，基于新版重新生成”两项明确动作，不静默合并。
- 提案生成期间出现新调整时，服务端按规则替代旧提案；客户端将旧页面标记为已过期并停止确认。
- 取消仍在 `queued` 或 `generating` 的编辑任务时，提案必须同步进入明确的取消终态并释放活动任务约束；不能出现任务已 `cancelled` 而提案永久停留 `generating`，导致后续编辑一直返回 `409`。
- 用户从后台返回时，先重新拉取当前版本与活动提案；不假设本地页面仍是权威状态。

### 5.7 服务端匿名记忆、会话与隐私

- 首次说明“无登录、长期记忆保存在服务端匿名 `device_scope_id`、默认 `not_asked`、v1 不导出、拒绝仍可用当前会话”；“仅本次使用”不授予任何类别。
- “记忆与数据”页只展示服务端 `preference / semantic / episodic`；支持三类开关、`not_asked/granted/denied/revoked`、列表、来源、到期/使用信息、编辑/暂停、单条删除、撤回同意和重新授权。
- 新增/编辑使用契约中的 `POST /memories` 与 `PATCH /memories/{id}`；编辑必须携带 `If-Match: "mem-<revision>"`，收到 `412` 重拉最新记录；`DELETE /memories/{id}` 幂等且立即从列表/缓存移除。
- “清空全部记忆”调用 `DELETE /memories?confirm=true`，服务端返回 `DeletionReceipt` 后删除旧密文、轮换 Keystore 状态密钥并重写剩余状态；“清除整个匿名作用域”调用 `DELETE /sessions/{session_id}`，服务端吊销 token 后清除 `assistant_state.enc`、备份与临时文件，清除 TokenVault 密文并删除两个 Keystore alias，再次初始化得到新 `device_scope_id`。
- 清除回执必须代表服务端已建立删除栅栏；此前已进入鉴权或正在并行 research 的请求不得在回执后重新提交行程、版本、证据、working memory 或缓存，客户端也不得以离线草稿自动复活旧 scope。
- 双端完成前显示待处理状态并阻断旧缓存继续使用；若网络失败，持久化幂等删除意图并重试；`pending_cleanup` 展示服务端物理清理状态/期限，不显示“全部物理副本已清除”。
- 日志、崩溃上报和埋点使用白名单字段及匿名 ID，不上传原始自然语言、精确位置、预算、记忆原文或个人偏好正文。
- 外部链接和工具内容均按不可信内容处理；客户端不接受模型输出的 HTML 指令，不展示隐藏思维链、系统提示词或原始工具载荷。

## 6. 前后端契约与客户端职责

### 6.1 标识与版本

| 标识 | 客户端用途 | 禁止行为 |
| --- | --- | --- |
| `device_scope_id` | 服务端在匿名会话响应中确认的匿名数据域 | 客户端不自行生成、不写入业务请求、不把本地加密状态当该作用域权威 |
| 服务端匿名 token / 设备凭据 | 普通 API Bearer 与续期凭据；TokenVault 以独立 Keystore AES-GCM 密钥保存密文 | 不写日志/页面，不作为真实身份；清除整个 scope 后吊销并丢弃 |
| `session_id` | 匿名会话与 `DELETE /sessions/{id}` 清除定位 | 不把客户端提交值信任为归属依据，不清除后复用 |
| `memory_id` | 服务端记忆查看、编辑（ETag）、删除与召回引用 | 不由客户端生成，不把候选或本地加密缓存当已保存记录 |
| `trip_id` | 一次旅行及快照的稳定定位 | 不因用户重试失败任务而换 `trip_id` |
| `task_id` | 一次执行、事件流和重试边界 | 不把多轮自然语言编辑持续挂到同一个线程 |
| `thread_id` | 契约中的逻辑任务关联键，通常与 `task_id` 对齐 | 不持久化、不推断官方 Checkpointer 或逐节点状态；官方 Checkpointer 为 V1.1 可选演进 |
| `plan_version` | 已确认快照与并发控制 | 不原地覆盖，不把提案版本当已提交版本 |
| `proposal_id` | 待确认调整及其终态 | 不在重建页面后重用已过期提案 |

### 6.2 初步上线版接口与客户端动作

| 接口 | 客户端使用点 | 客户端必须处理 |
| --- | --- | --- |
| `POST /api/v1/auth/anonymous` | 首次初始化/续期 | 不自行提交 scope；保存响应 token 到 Keystore，读取 consent 初始 `not_asked` |
| `GET /api/v1/ready` | 启动和页面刷新 | 显示 `mode=demo/live`、`degraded`、checks/capabilities；Demo 固定横条；不读取密钥 |
| `GET/PUT /api/v1/memories/consent` | 首次授权和记忆设置 | 默认 `not_asked`；三类分别授权；撤回立即停召回/写入并刷新缓存 |
| `GET/POST /api/v1/memories` | 查看与用户显式新增 | 只列/写 `preference/semantic/episodic`；写前确认类别为 true；服务端成功后刷新缓存 |
| `PATCH /api/v1/memories/{memory_id}`、`DELETE /api/v1/memories/{memory_id}` | 编辑/暂停或删除单条 | PATCH 带 `If-Match`，处理 412；DELETE 后从服务端列表与本地缓存移除 |
| `DELETE /api/v1/memories?confirm=true` | 清空全部长期记忆 | 处理 `DeletionReceipt`、物理清理期限；收到回执后清除本地加密记忆缓存 |
| `POST /api/v1/trips/plan` | 简报提交 | 持久幂等键、`202`、`task_id`、无响应重试前先查原任务 |
| `GET /api/v1/tasks/{task_id}` | 冷启动、SSE 缺号、后台恢复 | 以服务端终态和游标为准，不展示内部推理 |
| `GET /api/v1/tasks/{task_id}/events` | 规划与调整任务进度 | `Last-Event-ID`、心跳、断线退避、终态停流 |
| `POST /api/v1/tasks/{task_id}/clarify` | 回答澄清卡 | 稳定 `answer_id`、同一任务恢复、过期与重复提交 |
| `POST /api/v1/tasks/{task_id}/cancel` | 取消任务 | `202` 不等于已取消，等待终态/快照 |
| `GET /api/v1/trips/{trip_id}` | 结果页、确认后、冷启动对账 | 只更新已提交版本；保留本地草稿并标注基准版本 |
| `POST /api/v1/trips/{trip_id}/edit-proposals` | 生成调整提案 | 同样异步，处理 `task_id + proposal_id` 和幂等键 |
| `POST .../edit-proposals/{id}/confirm` | 用户确认提案 | 携带期望版本；412/409 处理冲突与状态变化 |
| `POST .../edit-proposals/{id}/reject` | 放弃提案 | 当前版本不变，终态可幂等重试 |
| `POST .../versions/{version}/restore` | 撤销到历史版本 | 将结果视作新版本并重新对账 |
| `DELETE /api/v1/sessions/{session_id}` | 清除匿名会话及整个 device scope | 先服务端回执，再清 `assistant_state.enc`、TokenVault 密文与两个 Keystore alias；离线保留待删除标记，不继续普通请求 |

注：表格中的通用路径均应带 `/api/v1` 前缀，以 OpenAPI 为唯一路径生成源。

### 6.3 SSE 事件到 UI 的映射

| 事件 | UI 行为 | 是否改变已提交版本 |
| --- | --- | --- |
| `task.queued` | 进入排队态，显示等待原因 | 否 |
| `node.started` / `node.finished` | 更新对应真实阶段与安全摘要 | 否 |
| `clarify.required` | 打开澄清卡，进入等待输入 | 否 |
| `validation.failed` | 显示“正在调整”及面向用户的约束类别 | 否 |
| `plan.updated` | 更新进度/安全摘要或候选预览引用 | 否 |
| `plan.completed` | 拉取并核对 `plan_version` 快照后进入结果 | 仅在服务端事务已提交后可展示 |
| `plan.failed` | 进入恢复页，按错误码提供修改/重试/取消 | 否 |
| `task.cancelled` / `task.expired` | 停止流并进入对应终态页 | 否 |
| `proposal.ready` | 拉取完整提案与 diff，进入对比页 | 否 |
| `proposal.confirmed` / `proposal.rejected` | 对账提案终态和当前版本 | 仍以旅行快照为准 |
| `heartbeat`（SSE 注释） | 仅更新连接活跃时间 | 否 |

事件载荷只保留 ID、状态、计数与短文案键；详细证据通过独立接口获取。客户端不得尝试从事件文本中恢复完整计划或提示词。

## 7. Android 客户端技术方案

### 7.1 技术栈与架构

- Kotlin + Jetpack Compose + Material 3；
- MVVM + 单向数据流，`StateFlow<FeatureUiState>` 暴露不可变状态，`ViewModel` 消费用例；
- Navigation Compose + 类型安全路由参数；
- OkHttp 直接处理 REST 与流式 SSE，Kotlinx Serialization 处理契约 DTO；Android 不持有模型、地图、天气、搜索或管理端密钥；
- `TokenVault` 以独立 Keystore AES-GCM 密钥将匿名 token/设备凭据密文写入私有 SharedPreferences；`StateFileStore` 以另一 Keystore AES-GCM 密钥加密整份 `assistant_state.enc`，承载同意状态缓存、待删除意图、记忆缓存、已确认快照、草稿、任务快照和事件游标；
- 当前单模块实现不引入 Room、DataStore 或 WorkManager；SSE 断线恢复使用任务快照 + 持久事件游标，清除和删除按当前前台流程及受限重试执行；
- 当前 v1 不集成地图/崩溃/埋点供应商 SDK；未来接入时通过适配接口隔离，领域层不直接依赖供应商 SDK。

依赖方向：

```text
ui -> domain -> domain/model
ui -> data/remote -> domain/model
ui -> data/local + security -> domain/model
data/remote 使用冻结契约 DTO 与显式映射；领域层不依赖 Compose 或传输实现
```

### 7.2 当前 Android 目录（2026-12-25 冻结）

```text
android/
├── app/                                      # 单一 Android 应用模块
│   ├── src/main/java/com/tripassistant/app/
│   │   ├── TravelAssistantApplication.kt
│   │   ├── MainActivity.kt
│   │   ├── data/
│   │   │   ├── demo/                         # 离线演示夹具与确定性执行器
│   │   │   ├── local/StateFileStore.kt       # Keystore AES-GCM 加密整份状态
│   │   │   └── remote/                       # OkHttp REST/SSE、DTO、契约映射
│   │   ├── domain/                           # 简报/预算/编辑/记忆/SSE/恢复状态机与模型
│   │   ├── security/                         # TokenVault 与 Keystore aliases
│   │   └── ui/                               # AppViewModel、Compose 页面与通用组件
│   ├── src/test/                             # 状态机、存储、预算、契约与恢复回归
│   └── build.gradle.kts
├── docs/acceptance/                          # 模拟器截图、联调与验收记录
├── build.gradle.kts
└── README.md
```

### 7.3 模块边界

- `domain/model` 定义不可变客户端模型；`data/remote` 对冻结契约 DTO 做显式映射，领域层不依赖 OkHttp 或 Compose。
- `data/remote` 独占 HTTP、SSE 解析、重连、认证头、幂等键与错误码映射；页面不直接调用网络。
- `data/local` 与 `security` 只保存 TokenVault 凭据密文、`assistant_state.enc` 状态缓存、草稿与游标；长期记忆新增/编辑/删除先调用服务端，成功后刷新缓存，不能本地先改再假称成功。
- `ui/AppViewModel` 统合任务与页面状态；`domain/TaskStateMachine`、`TaskRecoveryPolicy` 与 `EditEngine` 约束终态、取消、SSE 对账和提案生命周期。
- `MemoryManager` 与记忆页拥有默认 `not_asked` 首次引导与三类授权；`not_asked/denied/revoked` 或类别 false 时不向简报/上下文提供召回；清空或 scope 清除先阻断旧缓存并等待服务端回执。
- `EditScreen` 不直接应用 diff；只提交提案、确认提案并以服务端新版本替换状态。
- `ui/components` 提供统一证据标签、警告、锁定标记和 diff 组件，避免不同页面语义漂移。

## 8. 本地数据、离线与生命周期

### 8.1 本地加密状态最小数据

| 数据 | 保留策略 | 用途 |
| --- | --- | --- |
| 服务端匿名 token 与设备凭据 | TokenVault 以独立 Keystore AES-GCM 密钥保存密文；scope 清除成功后清除密文并删除 alias，过期按契约续期 | 普通 API Bearer/续期；不保存/不推导自有 scope ID |
| 同意缓存 | 缓存服务端 `MemoryConsent`；`not_asked/granted/denied/revoked`、三类开关与版本 | 离线展示最后已知状态；联网以服务端为准 |
| 长期记忆缓存 `Memory` | 只缓存服务端返回的 `preference/semantic/episodic` 字段、revision/etag 与 `cacheAsOf`；按服务端变更/删除/TTL 清理 | 离线只读；不得作为新增/编辑/删除权威 |
| 记忆候选与待确认操作 | 候选只在当前任务/审批 UI；确认时调用 `POST /memories`；未确认清理 | 防止静默写入或本地伪造已保存 |
| 当前/最近已确认行程快照 | 至少保留当前版本；可保留少量历史供离线只读 | 离线查看与版本对账 |
| 简报草稿 | 用户输入期间定期保存，清除会话时删除 | 进程恢复 |
| 活动任务快照 | 仅保留 ID、状态、游标、安全摘要与资源引用 | 冷启动恢复与 SSE 续传 |
| 本地编辑草稿 `draftOps` | 绑定 `base_version`，清除或成功应用后删除 | 冲突提示与重放意图 |
| 待清除标记与删除回执 | 服务端逻辑撤销前阻断旧数据；收到回执后清本地，物理清理由回执期限跟踪 | 确保双端清除可恢复、可解释 |
| 埋点队列 | 仅白名单非敏感事件，数量与 TTL 有上限 | 网络恢复后补报 |

### 8.2 离线行为矩阵

| 用户动作 | 离线行为 |
| --- | --- |
| 查看已确认行程、证据快照 | 允许，明确显示“离线，来源可能过期” |
| 查看已缓存记忆 | 允许只读并显示“缓存时间 + 可能过期”，禁止显示为已保存最新状态 |
| 新增/编辑/暂停/删除记忆 | 禁止伪装成功；保存幂等意图，联网重试，成功回执后刷新缓存 |
| 清空全部记忆 / 清除整个 scope | 本地阻断旧缓存并保存待删除意图；联网取得服务端回执后清理本地，双端均完成后显示成功 |
| 编辑/保存简报草稿 | 允许，只保存本地，不创建任务 |
| 提交首次规划或调整 | 禁止伪装提交；保留待发送意图，联网并连接后再发 |
| 查看运行中任务 | 显示“连接已断开”，可读取最后快照但不得推定当前进度 |
| 回答澄清、取消任务 | 保留为显式重连动作；以服务端接收回执为准 |
| 确认提案、撤销版本 | 禁止离线确认；联网后重新拉取版本并处理冲突 |
| 行程图片（v1.2.0） | 仅展示在线返回的 Unsplash 图片与署名；离线 Demo 使用现有文字卡片，不提供相册保存、长图/海报、PDF 或图片分享 |

### 8.3 生命周期测试点

- 旋转、深色模式、字体缩放和分屏不重建重复任务提交；
- 进入后台不取消服务端任务，返回时先读任务快照再续流；
- 进程在提交请求返回前被杀，重开时使用原幂等键或先查会话中的活动任务；
- 进程在提案确认响应前被杀，重开时拉取旅行与提案状态，不能重复确认；
- 服务端回执后清本地；清除中断重启时读取待删除意图与回执，不得恢复已删除缓存/旧 token；
- 清空长期记忆与清除整个 scope 区分执行；后者完成后旧 token 不可继续使用，再次匿名初始化得到新 scope。

## 9. 视觉语义、可访问性与安全

### 9.1 关键组件语义

- **证据标签**：状态文字 + 图标 + 更新/有效时间短文本；可回查项展示来源入口，`expired` 单独提示；颜色仅做辅助。
- **Demo 标识**：固定横条“本地演示·非实时”；所有结果页、证据页与记忆页持续可见。
- **记忆标签**：展示“来自记忆/用户确认/到期时间”，允许直接“修改/忘记”，不用模糊星标代替控制。
- **预算项**：金额、币种、口径、状态、来源入口同时出现；未知项不参与已知总额的确定表述。
- **差异卡片**：使用“保留/新增/删除/替换/移动”文字标签；删除不只用红线，新增不只用绿色。
- **锁定项**：显示“已锁定，本次调整保留”及可查看约束；若冲突必须写清解锁动作由用户发起。
- **阶段进度**：当前阶段使用 `aria/liveRegion` 等价的 Compose 语义播报；避免每次心跳重复播报。
- **错误与降级**：标题说明发生了什么，正文说明用户资料是否受影响，提供至多两个主操作。

### 9.2 可访问性门槛

- 触控目标至少满足 Android 可访问性建议尺寸；主操作在 200% 字体缩放与横屏下仍可见。
- TalkBack 能读出来源状态、预算单位、锁定、diff 类型和按钮结果；装饰图表不重复占用焦点。
- 页面结构使用正确语义角色与焦点顺序；弹窗打开后焦点受限，关闭后回到触发点。
- 支持系统动态字体与深浅色；对比度达到 WCAG AA 目标。
- 动画遵守系统减弱动态效果设置；加载动画不成为唯一进度表达。

### 9.3 客户端安全

- 不内置任何地图、模型、搜索、天气或对象存储密钥；不直连供应商接口。
- TokenVault 与 StateFileStore 使用两个独立 Keystore AES-GCM 密钥；整份 `assistant_state.enc` 采用随机 IV、原子替换与备份恢复，不保存明文、真实身份或可推导 `device_scope_id` 的硬件标识；v1 不提供本地导出。
- 仅对外部 URL 使用系统浏览器或经过白名单/HTTPS 校验的打开方式；来源标题和摘要按纯文本渲染。
- 不记录完整用户请求、精确位置、预算、同行偏好到默认日志；调试开关不能在生产包静默启用。
- 不显示模型系统提示词、原始工具 JSON、隐藏思维链或内部校验栈；只显示安全错误码和用户可行动说明。
- 生命周期清除、scope 清除、版本恢复、提案确认等关键操作有服务端 token 与 scope 归属校验；客户端隐藏按钮不等于权限控制。
- 外部工具载荷、服务端记忆候选和用户输入都按不可信数据渲染；不得借记忆内容修改系统提示或工具权限。

## 10. 测试与验收

### 10.1 测试分层

1. **状态机单测**：验证任务、页面、连接状态迁移，终态不可逆，取消/完成/失败竞态。
2. **契约测试**：OpenAPI/JSON Schema 与 DTO 对齐；未知事件、缺字段、非法状态拒绝进入 UI。
3. **SSE 夹具测试**：订阅前已完成、重复、乱序、缺号、心跳、断流、重连、鉴权失败、取消与完成竞争。
4. **本地加密状态/生命周期测试**：AES-GCM 随机 IV、损坏重置、备份恢复、密钥轮换、旋转、进程恢复、离线、缓存版本落后、待清除记录。
5. **记忆控制测试**：默认 `not_asked`/拒绝、三类授权、无授权 0 读写、ETag 编辑、冲突 412、单条删除、清空全部记忆与清除整个 scope、双端回执失败重试和缓存不复活。
6. **运行时与工具测试**：`APP_MODE=demo` 固定标识与禁外呼、证据来源与时效、`APP_MODE=live` `/ready` 状态、工具降级与 `degraded=true`。
7. **Compose UI 测试**：授权、记忆中心、表单校验、澄清、证据来源详情、预算未知项、diff、冲突、TalkBack 语义与字体缩放。
8. **端到端测试**：真机从匿名初始化、首次选择、新建、规划、澄清、结果、调整、确认、撤销到服务端记忆管理与双端清除，并核对服务端版本与本地缓存。
9. **故障注入**：地图/天气工具超时、空结果、模型 Schema 错误、版本 412、提案 409、目标依赖 503、清除接口失败。

### 10.2 前端验收清单

| 编号 | 验收场景 | 通过标准 | 关联需求 |
| --- | --- | --- | --- |
| FE-01 | 首次规划主流程 | 简报提交后 2 秒内出现真实阶段；结果包含按日行程、预算口径和来源入口 | F-01、F-04、F-06、F-10 |
| FE-02 | 澄清恢复 | 缺字段只问必要问题；回答后复用同一 `task_id`；重复提交不重复运行 | F-01、F-10 |
| FE-03 | 订阅前已完成 | 冷启动先查任务快照，再对账最终版本；不因错过 SSE 卡在生成中 | F-10、F-11 |
| FE-04 | SSE 异常 | 重复/乱序不倒退，缺号触发快照对账；终态后停止重连并释放连接 | F-10、F-11 |
| FE-05 | 取消与超时 | 请求取消不立即宣称成功；终态以服务端为准；失败页有可执行下一步 | F-10、F-11 |
| FE-06 | 不确定性与证据 | 未知价格不为 0；来源、估算、未核实、过期和降级均有文字与图标 | F-03、F-06、F-07、F-14 |
| FE-07 | 提案确认 | 确认前当前版本不变；确认成功并对账后才显示新版本；拒绝保持原版本 | F-08、F-09 |
| FE-08 | 版本冲突 | 412/409 时显示未应用原因和最新版本差异；无静默覆盖或错误地重放确认 | F-09、F-11 |
| FE-09 | 撤销 | 新恢复版本出现并记录来源；离线或冲突时不伪称成功 | F-09 |
| FE-10 | 进程/离线恢复 | 杀死进程后只展示最后已确认版本与可解释任务状态；草稿可恢复但不自动提交 | F-11、F-12 |
| FE-11 | 清除整个匿名作用域 | `DELETE /sessions/{id}` 前不宣称成功；收到删除回执后清除 `assistant_state.enc`、TokenVault 密文与 Keystore alias，旧 scope 不可再访问 | F-12 |
| FE-12 | 可访问性 | TalkBack、200% 字体、横屏、深色模式可完成主流程；状态不只依赖颜色 | F-14 |
| FE-13 | 安全渲染 | 客户端无供应商密钥；外部内容纯文本显示；无隐藏思维链、原始提示词或工具载荷 | F-12、F-14 |
| FE-14 | 故障恢复 | 地图或单个工具失败时仍可读取其他内容和错误范围，不出现空白页或假地点 | F-03、F-11 |
| FE-15 | 首次记忆授权 | 初始 `not_asked` 三类 false；仅本次=denied；三类逐项授权/撤回；拒绝后不读不写且可完成全流程 | F-12、F-16 |
| FE-16 | 记忆管理与双端清除 | 服务端列表/来源/期限；编辑 412、暂停/删除/清空正常；服务端回执 + 本地清理完成才成功；v1 不导出 | F-12 |
| FE-17 | 证据来源与时效 | 四 Agent/MCP 产出的景点、酒店、天气与用户输入可查看来源/更新/有效期；`expired/未覆盖/不可用` 表达明确；实时字段不靠模型补齐 | F-03、F-07、F-15 |
| FE-18 | Demo 与真实模式 | `APP_MODE=demo` 可跑通并显示演示条；`live` 由 `/ready` 判能力，四 Agent/MCP/Unsplash 状态可见，失败时明确标记并显示 `degraded` | F-11、F-16 |
| FE-19 | Unsplash 景点图 | 图片显示在对应行程项；展示摄影师与来源链接；无 Key、空 URL、加载失败和仅缩略图时布局不崩、文字信息完整 | F-17 |

### 10.3 固定夹具最小集合

- 正常规划：`queued → node.started/finished → plan.completed`；
- 澄清规划：`clarify.required → 等待 → clarify 提交 → 同任务继续 → completed`；
- 缺号流：故意缺少中间 `seq`，验证触发快照并对账；
- 重复/乱序流：同一事件重复及后到旧 `seq` 不改变终态；
- 取消竞态：取消请求与 `plan.completed` 同时出现；
- 提案生命周期：`ready → confirmed/rejected/expired/superseded`；
- 版本冲突：确认请求收到 412，并返回最新快照与 diff；
- 清除离线：本地已有待清除标记，重启后先完成服务器清除。
- 记忆冲突/清除：默认 `not_asked`、ETag 412、离线修改待重试、清空记忆与清除 scope 中断重开、服务端回执失败与成功、双端清理完成。
- Demo/Live：`APP_MODE=demo` 禁外呼、`/ready` 503/降级、地图或天气工具超时按能力缺口处理。

## 11. 待确认事项与风险

| 编号 | 待确认事项/风险 | 影响 | 建议 |
| --- | --- | --- | --- |
| FE-Q1 | Android-only 已由 `S-005` 明确；首批机型矩阵未定 | 影响真机与 APK 放行证据 | 本期只做 Android；负责人确定机型、系统版本与发布负责人 |
| FE-Q2 | 首个城市与地图/天气供应条款 | 地图 SDK、缓存与离线能力可能变化 | 先抽象 `MapRenderer`/Provider Adapter，并完成商用与署名核验 |
| FE-Q3 | 阻断约束耗尽后的呈现归宿 | 关系 `plan.failed` 是否携带降级草稿引用 | 在契约中冻结 `NEEDS_USER_DECISION`、候选引用与 `unmetConstraints`，禁止作为已确认版本 |
| FE-Q4 | 事件通知是否继续只用 SSE | 影响重连与后台恢复实现 | 初步上线版沿用 SSE；客户端仍以快照为权威，不依赖 WebSocket |
| FE-Q5 | 同意文案、敏感类别边界与服务端容量/保留配置 | 影响合规文案与保留体验；默认/TTL 已冻结 | 采用 `not_asked` 与 90/365/180 天；负责人确认文案、敏感类别与部署上限 |
| FE-Q6 | 无登录下 token 失效、清除请求 401/403 或长期离线 | 无法凭账号找回旧 scope；可能停留待清除态 | 本地阻断与幂等重试；说明需重新匿名初始化且旧数据不可恢复；不假称完成 |
| FE-R1 | 把 SSE 当唯一事实源或无游标重连 | 丢事件、页面卡住或版本倒退 | 强制“快照先行 + 游标续传 + 终态对账” |
| FE-R2 | 本地乐观覆盖已确认行程 | 用户误认为调整已生效、冲突时丢数据 | 只保留 `draftOps` 和候选预览，确认成功后再切换版本 |
| FE-R3 | 伪进度、假兜底地点与默认 0 价格 | 破坏可信度并可能误导用户 | 只渲染服务端真实事件；未知值保持未知；禁止伪造兜底 |
| FE-R4 | 第三方内容注入客户端 UI | 可能触发恶意链接、错误指令或数据泄露 | 纯文本渲染、URL 白名单、无密钥、无原始提示词和思维链 |
| FE-R5 | 同意/撤回状态与服务端写入竞态 | 未授权或撤回后仍写记忆 | 服务端按 token scope 与当前 consent 再校验；客户端撤回后刷新 Consent 并失效缓存 |
| FE-R6 | 外部工具结果过期、缺失或不覆盖 | 把历史价格/开放时间当实时事实 | 展示来源、查询时间与有效期；失效、缺失或不可用结果不得进入已确认事实 |
| FE-R7 | Demo 数据被误当真实结果 | 演示价格/雨天/路线误导决策 | 固定 Demo 横条、禁外呼、种子 fixture 标记与发布清单检查 |

## 12. 对目录图与交付文档的对应关系

用户截图中的结构可按职责还原为：

```text
helloagents-trip-planner/
├── backend/                    # 后端代码
│   ├── app/
│   │   ├── agents/             # 智能体实现
│   │   ├── api/                # API 路由
│   │   ├── models/             # 数据模型
│   │   ├── services/           # 服务层
│   │   └── config.py           # 配置文件
│   └── requirements.txt        # Python 依赖
└── frontend/                   # Web 示例前端
    ├── src/
    │   ├── views/              # 页面组件
    │   ├── services/           # API 服务
    │   ├── types/              # 类型定义
    │   └── router/             # 路由配置示意
    └── package.json            # npm 依赖
```

其中 `router/` 是该职责示意的还原；`hello-agents` 当前仓库的案例并非完整路由器实现，也不包含本项目的异步任务、版本提案、证据与恢复能力。本项目的正式结构见 `03` 与本文第 7.2 节：用 `android/` 承接截图中 `frontend/` 的职责，用 `contracts/`、`domain/model` 和 OpenAPI/JSON Schema 确保两端一致。

## 13. 实施顺序与退出条件

### P0：契约与状态骨架

- 以 `api-v1.yaml` 冻结 `TripBrief`、`TaskSnapshot`、`PlanVersion`、`ChangeProposal`、`Memory/MemoryConsent`、`EvidenceItem`、`ReadyResponse`、`DeletionReceipt`、`SseEvent` 与错误码；
- 建立固定 SSE 序列、版本冲突、`not_asked`/拒绝/授权、ETag 冲突、双端清除、`APP_MODE` 与工具降级夹具；
- 完成 OkHttp REST/SSE、TokenVault 密文凭据、Keystore AES-GCM 加密状态文件、`/ready` 状态与关键页面状态机，不接真实模型。

退出条件：所有状态夹具通过；未同意 0 写入；进程重启和缺号事件不会重复提交、误写记忆或误切换版本。

### P1：主流程页面

- 完成默认 `not_asked` 初启、记忆中心、首页、简报、真实进度、澄清、结果、证据来源/时效与预算页；
- 先接入 `APP_MODE=demo` 演示种子，固定展示演示标识；再接入 `/ready`、真实地图/天气/模型适配器与 `degraded`；
- 真机验证服务端权威记忆 CRUD、取消、失败、离线只读、恢复和双端清除。

退出条件：FE-01 至 FE-06、FE-10、FE-12 至 FE-18 中属本阶段项通过。

### P2：调整与版本闭环

- 完成 `draftOps`、提案生成、diff、确认、拒绝、412/409 冲突和恢复版本；
- 对接后端原子提交与提案终态事件；
- 完成清空全部记忆、清除整个 scope、旧 token 失效、离线恢复，以及备份/回滚/灰度前置演练；
- 完成 50–100 条黄金集、性能/Token/调用、APK 与初步上线材料联调。

退出条件：FE-07 至 FE-09、FE-11 与全部 FE 用例通过；07 第 8 节初步上线门槛无阻断缺陷。

## 14. 可借鉴与不照搬

### 14.1 从 `hello-agents` 借鉴

- 第 13 章旅行助手案例的页面分区、结构化请求/响应模型和前后端类型对齐方式；
- 第 14 章的任务阶段归一化、流式事件和工具调用状态提示；
- 仓库中 `WBoxian-OfferNote` 的 `start/delta/done/error` 终态思想、业务键共享在途流、幂等键与刷新恢复思路；
- 第 4、9、10、12 章对有限循环、上下文裁剪、协议边界和评测分层的工程意识。

### 14.2 不直接照搬

- 不在 Android 复刻 Vue 教学示例的同步串行接口；
- 不使用定时器制造进度、百分比或“完成”状态；
- 不接受模型生成的假地点、缺价默认 0、模型自算预算；
- 不在本地内存直接交换/删除行程后跳过路线、预算和锁校验；
- 不把第 12/13 章示例中的未净化 HTML、简单 SSE 片段或客户端密钥写法带入正式版本；
- 按用户 v1.2.0 决策移植第 13 章四 Agent 角色、提示词与共享 MCP 协作结构；对应 `multi_agent.py` 遵循 CC BY-NC-SA 4.0 并保留署名。高德 MCP 固定副本为 MIT，原创 Android/后端仍为 MIT；不复制上游 Vue 页面、图片或教学 fallback。

## 15. 来源与追踪

- 产品范围、功能编号与验收原则：[产品重构方案](产品重构方案_v1.1.md)；
- Agent 主干、数据契约与阶段边界：[Agent 开发框架与架构优化](../6.本地部署/Agent开发框架与架构优化_v1.1.md)；
- 项目目录与模块职责：[项目结构说明](../6.本地部署/项目结构说明_v1.1.md)；
- 后端状态、事件、冲突与清除契约：[后端架构评审与工程补充](../6.本地部署/后端架构评审与工程补充_v1.1.md)；
- 冻结实现基线：[launch-v1.md](../../travel-assistant-agent/docs/architecture/launch-v1.md)、[memory.md](../../travel-assistant-agent/docs/architecture/memory.md)、[api-v1.yaml](../../travel-assistant-agent/docs/contracts/api-v1.yaml)、[contract-summary.md](../../travel-assistant-agent/docs/contracts/contract-summary.md)；
- 当前后端实现证据：[backend/README.md](../../travel-assistant-agent/backend/README.md)（数据库持久化 `graph_state`、任务租约/`attempt` fencing、持久 `task_events`、任务边界恢复）；
- 长期记忆、Demo 与初步上线专项：[长期记忆设计 v1.1](../3.需求分析/长期记忆设计_v1.1.md)；
- 最新范围输入：`S-005`，见 [来源与证据登记](../1.项目背景/来源与证据登记.md)；
- 用户本地输入：`旅游规划Agent架构图.pdf` v1.0；
- 开源参考：`https://github.com/datawhalechina/hello-agents`，审阅提交 `8e7cfaac1449512e12d85d8bf10271bfa39a8b9e`。

本文中的实现方式、页面状态与验收条目均为基于已观察输入形成的评审建议；用户访谈、真实工具时延、供应商授权、设备性能与触达指标仍属于“未覆盖 / 待确认”，需在 P0/P1 原型中验证。

**修订记录（2026-12-25）**：依据用户范围、冻结架构/契约与后端确认实现，统一匿名作用域记忆、运行时和双端清除，并明确客户端只依赖任务快照、`task_events` 与任务边界恢复；不宣称官方 Checkpointer 或逐节点 checkpoint 重放；不引入登录/账号页面。
**修订记录（2026-12-26）**：移除早期静态资料检索功能及对应页面、字段和测试，只保留地图、天气、预算、用户记忆与证据来源展示。
**修订记录（2026-12-26，v1.2.0）**：保持 Android-only；增加四项 Agent/MCP 状态与 Unsplash 图片卡片验收；明确没有 Web 前端及图片/PDF 导出。
