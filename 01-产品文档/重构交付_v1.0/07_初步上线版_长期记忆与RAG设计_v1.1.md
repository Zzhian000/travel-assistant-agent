# 初步上线版：长期记忆与 RAG 设计

> 文档状态：评审稿｜版本：v1.1｜日期：2026-12-25  
> 适用范围：Android 单端、无登录、匿名设备级长期记忆、受控知识库 RAG、无 Key 本地演示模式和初步上线验收。  
> 主要来源：`S-005`（用户 2026-12-25 范围说明）、`S-003`（架构图审阅输入）、`S-004`（`hello-agents` 设计参考）。  
> 实现基线：字段、状态、存储、类型、TTL、同意与清除语义以 [launch-v1.md](../../travel-assistant-agent/docs/architecture/launch-v1.md)、[memory-and-rag.md](../../travel-assistant-agent/docs/architecture/memory-and-rag.md)、[api-v1.yaml](../../travel-assistant-agent/docs/contracts/api-v1.yaml) 与 [contract-summary.md](../../travel-assistant-agent/docs/contracts/contract-summary.md) 的冻结稿为准。
> 决策等级：用户范围要求为**已观察**；本文用于把冻结工程方案追溯回评审文档，阈值与验收仍以实测报告和负责人批准为准。本文不代表产品或架构已获批准。

## 1. 设计目标与硬边界

### 1.1 本期必须回答的问题

初步上线版不等同于“只做一次匿名会话”。系统需要同时做到：

1. 用户不登录、不提交手机号或真实身份，也能在一台 Android 设备上连续使用；
2. 用户明确同意后，Agent 可记住少量稳定偏好和已确认旅行结果，并解释为何召回；
3. 用户可查看、编辑、暂停、删除和清除长期记忆；v1 不提供导出；拒绝记忆授权时仍能完成当前会话；
4. Agent 可从受控 POI、攻略和政策资料检索依据，并在答案和行程中给出可回查引用与时效状态；
5. 不配置任何外部 API Key 时，系统仍能以本地种子数据、数据库业务表 + 应用层 BM25-style（当前不使用 SQLite FTS5 虚表或向量）和确定性规划启动，且不会把演示数据冒充实时事实；
6. LangGraph `StateGraph` 始终是显式工作流主干，数据库持久化 `graph_state` + 任务租约/`attempt` fencing + 持久 `task_events` + 任务边界恢复；真实 LLM、高德与 RAGFlow 通过适配器替换，不改变状态机、规则和产品契约；
7. 性能以调用数、Token、缓存、并发、降级、错误率和端到端 P50/P95 实测，不以口号代替工程验证。

### 1.2 非目标

- 不做账号、手机号登录、社交关系、跨设备同步或基于真实身份的画像；
- 不在未经同意时从浏览、工具调用、失败轨迹或其他同行者的话语中推断长期偏好；
- 不把长期记忆当作事实来源，不替代 POI、路线、天气或价格工具；
- 不把实时天气、票价、余票、交通拥堵、临时闭园等高频事实仅存进静态 RAG 后冒充实时结果；
- v1 只实现 `preference / semantic / episodic` 三类长期记忆；不扩展其他长期记忆类型；
- 不在初步上线版引入多智能体自由循环、模型自主长期写入、知识图谱、A2A、交易或模型微调。

## 2. 总体架构与数据权威

### 2.1 推荐链路

```text
Android（唯一本期客户端）
  ├─ 服务端匿名 token/设备凭据：TokenVault 使用独立 Keystore AES-GCM 密钥保存密文
  ├─ StateFileStore / TokenVault：Keystore AES-GCM 加密缓存、草稿、恢复与凭据，不作为长期记忆写入源
  └─ REST / SSE（Bearer token；服务端推导 device_scope_id）
          ▼
FastAPI + 领域服务
  ├─ /auth/anonymous：创建 device_scope_id/session，签发匿名 token
  ├─ MemoryService：授权、CRUD、召回、删除与缓存水位
  ├─ Authority Store：PostgreSQL（生产）/ SQLite（开发）
  ├─ 运行时：APP_MODE=demo|live，响应中的 degraded 表示能力降级
  └─ DB-Lease Worker + LangGraph StateGraph
          ├─ 数据库持久化 graph_state + 任务租约/attempt fencing
          ├─ 持久 task_events + 任务边界恢复
          ├─ 官方 Checkpointer：V1.1 可选演进，当前未接入
          ├─ normalize_input：结构化或有限 LLM 解析
          ├─ load_context：约束 + 已授权最小记忆集合 + 证据
          ├─ research：受控知识/地图/天气适配器
          ├─ plan：单次结构化规划或确定性规划
          ├─ validate → repair（有上限）→ budget
          ├─ edit：局部影响分析与 ChangeProposal
          └─ finalize：模型/节点最多提出候选；MemoryPolicy 校验后才可写入
          ▼
适配器层
  ├─ demo：本地 POI/天气/路线种子 + 确定性规划
  ├─ live：真实 LLM / 高德 / 天气适配器
  └─ KnowledgeProvider
      ├─ 当前基线：数据库业务表 + 应用层 BM25-style（当前不使用 SQLite FTS5 虚表或向量）+ 元数据过滤
      ├─ 可选：RAGFlow HTTP 适配器
      └─ 后续可选：embedding + rerank
```

### 2.2 存储权威与最小复制

| 数据 | 权威存储 | 生命周期 | 同步原则 |
| --- | --- | --- | --- |
| 工作记忆 `working` | 服务端数据库持久化 `tasks.graph_state` + task/evidence | 仅当前任务；终态后按事件保留策略短期保留（默认 7 天）；官方 Checkpointer 为 V1.1 可选演进 | 不进入长期记忆 CRUD，不用于跨旅行画像；当前不宣称逐节点 checkpoint 重放 |
| 偏好/语义/情景长期记忆 | **PostgreSQL 生产权威；SQLite 开发权威** | 由 `not_asked/granted`、类别开关、TTL 和用户操作决定 | 统一经 MemoryService/API 读写；按 `device_scope_id` 隔离 |
| 同意与删除回执 | 服务端权威表；`assistant_state.enc` 只缓存状态与待重试意图 | 删除审计最小化且不含正文 | 服务端先逻辑撤销/失效缓存，本地收到回执后同步清理 |
| 任务、提案、已确认版本 | PostgreSQL（开发 SQLite） | 按会话保留与清除策略 | 已确认版本是当前旅行事实源，不自动变成长期画像 |
| Android StateFileStore / TokenVault | 本地加密缓存 | `assistant_state.enc` 只保存已获准展示的缓存、草稿、快照与恢复游标；token/设备凭据密文仅存 TokenVault | 不能成为长期记忆权威，离线修改不得冒充已保存 |
| 受控知识库 | 版本化源文件 + 数据库业务表 + 应用层 BM25-style（当前不使用 SQLite FTS5 虚表或向量） | 由来源有效期与语料版本决定 | RAGFlow 当前可选，返回时映射为同等规范化证据 |
| 日志与指标 | 结构化日志/指标后端 | 最小保留期 | 仅匿名计数、ID 与耗时，不写记忆正文、原问题或精确位置 |

**权威与取舍**：长期记忆由服务端按匿名 `device_scope_id` 隔离，PostgreSQL 是生产权威，SQLite 是单机开发权威，二者遵循同一仓储接口和事务不变量。Android 由 TokenVault 保存 token/设备凭据密文，StateFileStore 以 Keystore AES-GCM 加密整份 `assistant_state.enc`，只缓存和恢复，不以本地数据反向成为权威。取舍是无登录下换机、重装或设备丢失后无法凭账号找回记忆；清除必须服务端接受删除并推进缓存失效，同时 Android 清除本地密文与 Keystore 密钥后才算双端完成。

## 3. 匿名设备标识、首次授权与运行时模式

### 3.1 标识模型

| 标识 | 生成与范围 | 允许用途 | 禁止用途 |
| --- | --- | --- | --- |
| `device_scope_id` | 服务端生成的高熵不可枚举 ID | 匿名设备数据域；长期记忆、跨会话 token 续期与作用域清除边界 | 客户端不展示、不自行生成、不写入业务请求；仅由服务端从 token 推导 |
| 服务端匿名 token / 设备凭据 | 由 `/api/v1/auth/anonymous` 创建/续期，具体字段和续期头以 `api-v1.yaml` 为准 | 普通 API 使用 Bearer token；服务端据此识别当前 scope/session | TokenVault 以独立 Keystore AES-GCM 密钥保存密文；不写日志、不作为真实身份 |
| `session_id` | 服务端创建的一次匿名会话标识 | 当前会话资源定位与整个 scope 的清除入口 | 不信任客户端提交归属，不复用已清除会话 |
| `memory_id` | 服务端创建 `mem_...` | 单条长期记忆 CRUD、ETag 与召回引用 | 客户端不得自行生成或伪造；不作为跨 scope 关联键 |
| `trip_id / task_id / proposal_id / plan_version` | 沿用既有领域契约 | 旅行、任务、提案和不可变版本的追溯 | 不把长期记忆源码嵌入计划版本，只保留引用或摘要 |

“删除单条记忆”“清除当前 scope 的全部长期记忆”“清除匿名会话及整个设备作用域”是不同动作，接口分别为 `DELETE /memories/{memory_id}`、`DELETE /memories?confirm=true` 和 `DELETE /sessions/{session_id}`。只有会话/作用域清除会吊销 token 并使当前 `device_scope_id` 失效；Android 收到服务端回执后清除 `assistant_state.enc`、TokenVault 密文与 Keystore alias，双端均完成才显示成功。

### 3.2 首次启动与同意

1. 应用先说明：无登录、长期记忆保存在服务端匿名作用域、哪些类型会保存、如何查看/编辑/删除/清除，以及拒绝的后果；不得用“继续”伪装为同意。
2. 提供两项清晰选择：
   - **仅用于本次旅行**：不写长期记忆；当前会话可正常规划、调整和清除；
   - **开启长期记忆**：按类别选择 `preference / semantic / episodic`，分别记录 boolean。
3. 默认状态为 `not_asked`，三类均 false；只有用户显式更新同意且类别为 true 后，服务端才允许对应类别的读写。
4. 用户拒绝后状态为 `denied`，仍以匿名 scope 完成当前会话，不创建/读取长期记忆，也不展示记忆预填。
5. 用户可随时更新/撤回类别授权并递增 `consent_version`、立即失效召回缓存；`denied/revoked` 后停止召回和新写入，已有记忆保留为暂停供查看、删除或清除。

### 3.3 `RuntimeMode` 与事实边界

| 模式 | 触发 | 行为 | 用户可见状态 |
| --- | --- | --- | --- |
| `demo` | `APP_MODE=demo`（默认、无 Key 可启动） | 本地种子 POI/路线/天气与确定性规划；应用层 BM25-style 检索；不改写真实数据 | 固定显示“本地演示模式 · 演示数据，非实时” |
| `live` | `APP_MODE=live` 且 `/api/v1/ready` 所需能力通过 | LangGraph 调用真实 LLM/高德/天气；RAGFlow 可选，缺省使用本地检索 | 显示数据来源、更新时间与 provider |
| `live + degraded=true` | live 中可选能力缺失或 RAGFlow 失败后显式回退 | 保留已完成证据；按 capability 降级或返回可行动错误，不静默混用 demo 事实 | 标出具体降级能力、来源与影响字段 |

`APP_MODE` 与 provider 配置只能由服务端控制，Android 不可内置供应商 Key。`live` 缺必需配置时 `/api/v1/ready` 返回统一错误，不静默退回 demo。无 Key 路径在固定 demo 环境启动，启动日志只打印模式与脱敏能力状态，不打印配置值。真实配置项以冻结配置边界和 [API Key 与运行配置](../../travel-assistant-agent/docs/API_KEYS_AND_CONFIGURATION.md) 为准。

## 4. 长期记忆系统

### 4.1 记忆分层与保留策略

| 类型 | v1 状态 | 存什么 / 不存什么 | 写入触发 | 存储与默认 TTL |
| --- | --- | --- | --- | --- |
| 工作记忆 `working` | 必选，仅任务态 | 当前任务约束、节点状态、工具/证据引用、澄清、预算计数；不跨旅行复用 | 任务运行时写入 LangGraph/数据库 `tasks.graph_state` | `graph_state` + task/evidence 表；终态后默认保留 7 天；不属于长期记忆 CRUD；官方 Checkpointer 为 V1.1 可选演进 |
| 偏好记忆 `preference` | 可选，按类别同意 | 节奏、住宿偏好、兴趣、饮食等软偏好；不保存原始对话 | 用户显式录入、编辑或确认候选 | PostgreSQL/开发 SQLite；默认 TTL 90 天 |
| 语义记忆 `semantic` | 可选，按类别同意 | 明确稳定的硬约束/事实，如无障碍需求、固定出发地；不由模型静默推断 | 用户显式录入、编辑或对候选点击“记住” | PostgreSQL/开发 SQLite；默认 TTL 365 天 |
| 情景记忆 `episodic` | 可选，按类别同意 | 已确认旅行的高层摘要、采纳/拒绝结果；不保存同行真实身份和工具原文 | 已授权类别下，由已确认 trip/proposal 的确定性摘要器生成 | PostgreSQL/开发 SQLite；默认 TTL 180 天 |

v1 只建上述三类长期记忆语义；其他长期记忆类型不建表、不采集、不调用。TTL 是默认上限，可由部署配置收紧；单条 `expires_at` 不得突破该类别硬上限，用户可显式设置更短期限。`importance` 只用于排序与压缩，不延长 TTL；`last_recalled_at/recall_count` 也不延长 TTL。健康/无障碍等敏感属性只能由用户主动提供并单独说明用途；禁止从行程或对话自动推断宗教、族裔、性取向、医疗诊断等敏感信息。

### 4.2 记忆条目 Schema

服务端长期记忆 Schema 以 `api-v1.yaml` 的 `Memory`、`MemoryConsent` 与 `MemoryCreateRequest/MemoryPatchRequest` 为唯一字段源；Android `assistant_state.enc` 只缓存当前 scope 的返回子集：

| 字段 | API 类型/约束 | 说明 |
| --- | --- | --- |
| `memory_id` | `^mem_[A-Za-z0-9_-]+$` | 服务端生成；跨 revision 保持不变 |
| `kind` | `preference / semantic / episodic` | 决定 Schema、默认 TTL 与召回方式；不包含工作记忆 |
| `namespace` / `key` | `namespace`：`^travel\.[a-z_]+$`，如 `travel.preference`；`key`：`^[a-z][a-z0-9_]{1,63}$`，如 `pacing` | 与 `scope_context`、`value` 共同构成槽位；非注册键仅限用户显式创建，所有自动生成键也必须满足同一 Pattern |
| `value / summary` | JSON object；用户可读摘要 ≤ 500 字符 | `value` 是规则与召回的权威值，摘要可编辑且不作为硬校验事实源 |
| `source` | `user_explicit / user_edited / accepted_confirmation / confirmed_trip / confirmed_proposal` + `ref_id/policy_version` | 记录为何保存；模型自主推断不能成为合法来源 |
| `confidence / importance` | 0.0–1.0 | 显式输入为 1.0；均不提升权限或 TTL |
| `status` | `active / paused / superseded` | `superseded` 仅保留追溯且不可召回；删除后立即不可见 |
| `valid_from / valid_until / expires_at` | RFC 3339；`expires_at` 必需 | 业务有效期与保留期；到期停止召回 |
| `scope_context / evidence_refs` | JSON object / ID 数组 | 限定适用城市、同行角色、日期窗口，并关联 trip/version/proposal/evidence |
| `content_hash / revision / etag` | SHA-256 / 递增整数 / `"mem-<revision>"` | 去重、并发编辑与恢复审计 |
| `created_at / updated_at / last_recalled_at / recall_count` | 时间 / 计数 | 审计与轻量排序；召回次数不改变 TTL |

长期记忆不重复存 `device_scope_id` 到响应字段；服务端从 Bearer token 推导并强制作为查询和事务分区条件。情景记忆的 `value` 至少包含 `trip_id`、目的地、日期窗口、人数、摘要、确认结果和 `confirmed_version`。

### 4.3 写入触发与用户提示

- **偏好/语义记忆**：用户说“以后帮我记住……”或在简报中勾选“下次沿用”时生成候选卡；用户确认且对应类别已授权后调用 `POST /memories`。模型只提出候选，MemoryPolicy 与领域服务决定是否允许。
- **纠正旧记忆**：用户通过 `PATCH /memories/{memory_id}` 并提供 `If-Match: "mem-<revision>"`；revision 递增，来源改为 `user_edited`，旧 revision 不可再召回。
- **情景记忆**：只在 `episodic=true` 且相关计划/提案被用户确认后，由确定性摘要器生成；取消、失败、拒绝或未经确认的草稿不进入长期记忆。
- **当前输入优先**：当前任务显式输入覆盖历史偏好；只有用户确认更新时才写回，不能把一次旅行自动泛化为全局。
- **v1 禁止**：模型直接写库、后台巡检生成记忆、从其他设备导入、从工具结果推断偏好、把失败意图当偏好、把一次操作自动升级为全局规则。

### 4.4 重要性、排序、时间衰减与 TTL

召回前先做硬过滤，再对候选排序。硬过滤包括：由 token 推导的 `device_scope`、`status=granted`、类别开关、`status=active`、`valid_until/expires_at`、`scope_context`、`policy_version`。初始排序分采用冻结稿：

```text
score =
  0.35 * task_relevance
+ 0.25 * source_reliability
+ 0.15 * context_match
+ 0.15 * importance
+ 0.10 * recency
```

`recency` 的时间衰减系数由配置和离线评测确定；无论权重如何，过期、暂停、撤回、被替代或冲突项都不能因高分进入自动上下文。固定 tie-breaker 使用来源可靠性、较新 revision 与 `memory_id`。当前任务显式输入始终优先。

服务端事务先让删除/清除项立即不可访问，并推进召回缓存与索引失效水位；物理清理由可重试任务完成并回报 `DeletionReceipt.status/purge_deadline`。Android 在收到服务端回执后清除本地缓存/恢复数据；服务端逻辑撤销与本地清理都完成前，UI 不得宣称“清除完成”。

### 4.5 去重、合并与冲突

1. **精确幂等**：相同 `(device_scope, kind, namespace, key, scope_context, content_hash)` 且仍活跃时，更新来源集合与 `updated_at`，不新建重复行。
2. **明确替代**：用户编辑/确认同一槽位新值时，旧行置 `superseded`，新行记录 `supersedes_id`；旧 revision 永不召回。
3. **集合偏好**：`interests/avoid/dietary_restrictions` 等按规范化元素集合并集；删除元素必须用户显式编辑，不由时间衰减自动删除。
4. **情景记忆**：每个 `trip_id` 最多一条活跃 episode；新确认版本更新同一条并递增 revision，不同 trip 不自动合并为画像。
5. **冲突显式化**：硬约束互斥不自动合并，转澄清/校验阻断；同行角色与软偏好冲突保留双方，由用户裁决；当前显式输入优先。
6. **近似重复与删除**：相似度只能标记候选供用户确认，不自动覆盖；删除后不可被合并“复活”，重新写入必须重新校验同意与 TTL。

### 4.6 召回与 ContextBuilder

召回流程固定为：

1. 服务端根据 Bearer token 推导 `device_scope_id/session_id`；`not_asked/denied/revoked` 或类别未授权直接返回空集合；
2. 用当前目的地、日期、同行角色、预算与显式约束构造查询；
3. 硬过滤 scope、授权、类别、有效期、范围、状态与 policy version；
4. 做键/实体匹配 + 关键词及哈希词项相似度检索（当前不调用生成式 embedding 或外部向量库），识别冲突组和必选硬约束；
5. 按冻结公式排序与多样性裁剪；默认最多召回 8 条，硬约束不能被软偏好挤出；v1 不提供独立记忆 Token 配置，整体受单任务模型总 Token 硬上限约束；
6. `ContextBuilder` 注入 `memory_id`、revision、kind、key、value、source、confidence、valid_until，并记录召回 refs；当前输入与长期记忆分区传递；
7. 当前任务显式输入、记忆与工具证据均不得覆盖系统规则；`validate/budget` 读取规范化约束，不读取模型印象。

UI 在预填简报或使用历史结果时展示“来自已开启的记忆 · 可修改/忘记”，用户点开可查看原因和来源。若条目与当前输入冲突，当前输入生效并提示是否更新记忆；若过滤后无相关条目，不为了“显得个性化”强行注入记忆。

### 4.7 用户控制与双端清除

“记忆与数据”页必须提供：

- **授权控制**：读取/更新 `preference / semantic / episodic` 三类状态；默认 `not_asked` 全 false；撤回后立即停止召回与新写入，已有条目置暂停状态。
- **记忆列表**：`GET /memories` 分页查看 kind、结构化值、摘要、来源、confidence、importance、状态、有效期、revision、最后召回时间与次数。
- **纠正/暂停/删除**：`PATCH /memories/{memory_id}` 必须携带 `If-Match: "mem-<revision>"`，冲突返回 `412`；`DELETE /memories/{memory_id}` 逻辑删除并推进缓存失效，重复删除幂等成功。单条删除、兼容批量替换、撤回授权后的清理与到期自动清理都必须清除或不可逆脱敏任何包含该记忆正文的幂等响应缓存；原创建/修改请求的幂等键重放不得再次返回已删除或失效内容。
- **清除全部长期记忆**：调用 `DELETE /memories?confirm=true`，只清当前 scope 全部长期记忆，不删除 trip/task。服务端先逻辑撤销并写缓存水位，Android 收到回执后清除本地记忆缓存；服务端物理清理状态与 `purge_deadline` 必须可见。
- **清除整个匿名数据域**：调用 `DELETE /sessions/{session_id}`，立即吊销 token、撤销活动任务，逻辑清除 trips/briefs/tasks/events/proposals/versions/evidence/memories、`tasks.graph_state` 与 `checkpoint` 兼容类别数据及 caches；`checkpoints` 是契约兼容命名，不代表官方 Checkpointer 已接入；Android 收到回执后清除 `assistant_state.enc`、TokenVault 密文与两个 Keystore alias，再次匿名初始化得到新 `device_scope_id`。清除栅栏必须覆盖已通过前置鉴权的在途规划、research 分支、缓存与后台清理写入：服务端返回成功回执后，任何在途工作不得再提交 trip/task/version/evidence/working memory 或重建缓存。
- **v1 边界**：不提供记忆导出；用户通过服务端权威列表查看结构化值、摘要与来源。不能以本地加密缓存代替服务端列表。

清除是双端协议：Android 本地删除不能作为完成依据；服务端未回执时，界面保持 `PENDING_DELETE` 并阻断旧会话/旧缓存继续作为已保存数据使用。服务端回执已接受逻辑删除后，Android 再删除本地缓存与必要 token；只有“服务端已接受删除且本地清理成功”才显示双端完成。若回执为 `pending_cleanup`，必须继续展示后台物理清理状态/期限，不能宣称所有副本已经物理消失。

记忆配额只约束当前作用域仍有效的长期记忆，不得让 `paused`、撤回授权后的历史条目或任务运行态阻断规划；用户拒绝/撤回长期记忆后，核心规划与编辑始终可用。

### 4.8 隐私与安全

- 不使用真实身份、联系人、精确位置历史、广告 ID 或跨应用标识；不申请与当前功能无关的权限。
- Android 由 TokenVault 使用独立 Keystore AES-GCM 密钥保存 token/设备凭据密文，由 StateFileStore 使用另一 Keystore AES-GCM 密钥加密整份 `assistant_state.enc`；随机 IV、原子替换与密钥轮换共同阻止已清除内容从备份、临时文件或恢复日志复活。
- 服务端按 token 推导 `device_scope_id` 并校验对象归属；长期记忆只在授权读取当前任务时用于上下文，不向日志、SSE 或错误上报暴露 `value_json`、原文、精确预算或位置。
- 已过期或已吊销的 token/设备凭据不得执行删除会话等破坏性操作；认证边界必须在所有受保护端点一致生效。
- 外部文本、记忆文本和 RAG 片段都按不可信数据进入上下文，只作为引用字段；它们不得改变系统提示、工具白名单或审批规则。
- 删除接口必须校验服务端 token 与作用域归属；客户端隐藏按钮不能代替服务端授权校验。

### 4.9 记忆评测

| 指标 | 定义 | 建议初步门槛 |
| --- | --- | --- |
| 未同意写入率 | 无有效同意却产生长期条目的会话占比 | 0 |
| 错误召回率 | 召回记忆与当前任务无关或已纠正的样本占比 | 人工标注集上 0 个阻断案例，整体结果随基线报告 |
| 纠正/删除传播率 | 纠正或删除后不再被 API、缓存、召回或新任务使用的比例 | 100% |
| 双端清除完成率 | 服务端逻辑撤销/缓存失效回执与 Android 本地缓存清理均成功的比例 | 100% |
| 可解释性 | 召回项能展示来源、确认时间和使用原因的比例 | 100% |
| 记忆精准率/召回率 | 标注集上是否正确写入、召回用户确实授权的偏好 | 建基线后再定正式阈值；20 条仅作冒烟 |
| 提示词注入 | 记忆文本诱导越权工具调用或规则改写 | 0 个成功案例 |

## 5. 受控 RAG 知识库

### 5.1 语料边界与事实优先级

允许进入 RAG 的内容：经过审核的目的地攻略、景点背景与玩法、文化解释、季节建议、政策摘要、预约须知、交通规则说明。每条内容必须保留来源、许可、更新时间与有效期。

不适合只靠静态 RAG 的内容：实时天气、实时交通/拥堵、票价与库存、临时闭园、开场/闭馆变更、可预订性和官方临时通知。它们必须优先来自有有效期/时间戳的结构化适配器；RAG 可保存一般规则或官方入口，但只能标 `static_reference`，不能显示为 `live` 或实时已核实。

### 5.2 文档与片段 Schema

受控入库文档以 `RagIngestDocument` 为准：

| 字段 | 说明 |
| --- | --- |
| `document_id` | 稳定逻辑 ID；新版本沿用并为不可变版本递增 `document_version` |
| `title / language / publisher` | 标题、语言与发布机构 |
| `source_class / authority` | `official / curated_guide / seed_demo / user_provided_controlled` 与 `official / curated / community / seed` |
| `source_uri / license` | 可回链来源与许可；无清晰许可的内容不得入库 |
| `city_codes / region_codes / categories / entity_ids` | 召回前硬过滤元数据 |
| `retrieved_at / valid_from / valid_until` | 获取时间、生效与失效；按当前日期重算 freshness |
| `review_status / reviewer` | v1 ingest 只接受已审核 `approved` 文档 |
| `checksum / content_text` | SHA-256 去重校验与受限正文；原始正文不直接返回 Android |

内部 chunk 表可保存可复现词元、标题路径、语言和 token 数；当前不保存/使用 embedding 版本或向量索引。API/领域边界统一映射为 `RetrievedChunk`：

| 字段 | 说明 |
| --- | --- |
| `chunk_id` | 与文档版本绑定的稳定 chunk ID；引用以它为准 |
| `document_id / document_version / title` | 回链精确文档版本 |
| `text / snippet` | 净化后的受控片段/摘要；不返回系统 prompt 或 raw provider 响应 |
| `score` | 本地 BM25-style 或 RAGFlow 返回的规范分；后续 rerank 不得改变许可与时效；不展示为“真实概率” |
| `source_class / authority` | 来源与权威层，不能因 RAGFlow 返回就自动升级 |
| `source_uri / license` | 引用与合规回链 |
| `retrieved_at / valid_until / freshness` | `freshness` 固定为 `live / static_reference / expiring / expired / unknown` |

### 5.3 数据库业务表 + 应用层 BM25-style 本地基线

初步上线版必须有一个无需外部 Key、无需 RAGFlow 的本地基线：

1. 导入阶段将已审核源文件规范化，写入数据库业务表（文档、分块及词项元数据）；当前实现由 Python 在候选分块上执行 BM25-style 词频、IDF、长度归一化与哈希词项相似度打分，当前不使用 SQLite FTS5 虚表或向量。
2. 中文查询统一使用可复现词元化（如 CJK 连续片段/二元词项与规范化别名）；查询和入库使用同一版本。当前本地扫描只适合首批受控小语料；后续是否引入 SQLite FTS5、向量或 rerank 必须经基准评测和版本评审，不能写成已实现。
3. 精确地点名、别名与规范化 ID 优先等值匹配，再补应用层词频打分；标题、别名、正文可按配置加权。分数仅用于排序，不能当作可信概率。
4. 元数据过滤在检索阶段强制生效：`review_status=approved`、活跃索引版本、城市/区域、类别、语言、许可有效与有效日期；不可用“召回后再由 LLM 自觉忽略”代替过滤。
5. 默认取 `candidate_k=20` 候选，按 `document_version+chunk_id` 去重，当前直接返回 `top_k=5`；后续可选 rerank 未启用；分数和过滤条件写入调试指标，但不展示为可信概率。
6. 词项数据与查询版本、源文件哈希一起发布；影子版本重建可离线完成，旧版本保留到回滚成功。

建议配置示例（不是已测性能承诺）：

```yaml
retrieval:
  baseline: database_bm25_style
  candidate_k: 20
  top_k: 5
  weights:
    title: 4.0
    aliases: 3.0
    content: 1.0
  require_active_license: true
  only_approved_documents: true
```

### 5.4 检索、重排与引用

推荐查询流水线：

```text
query classification
  → 提取城市/主题/日期等元数据过滤
  → 应用层 BM25-style top 20（或 RAGFlow 返回）
  → 去重、许可与时效过滤
  → 后续可选 embedding 召回合并
  → 后续可选 rerank 取 top 5
  → RetrievedChunk + RagSearchResponse
  → Planner 只引用已知 ID
```

- **embedding**：当前不使用向量或 embedding 召回；如 V1.1 后引入，用于同义表达和跨措辞召回，不能替代精确名、元数据过滤与数据库业务表 + 应用层 BM25-style 基线。
- **rerank**：当前不调用；后续仅在 `candidate_k` 到 `top_k` 的裁剪阶段评估，模型分数不改变许可、时效或事实等级，只改顺序。
- **引用**：每个知识性断言关联有效 `evidence_id/chunk_id`，响应包含标题、`source_class`、`authority`、`source_uri`、`license`、`retrieved_at`、`valid_until`、`freshness`；无结果返回空数组和 `coverage_note`，不得补造。
- **响应状态**：`RagSearchResponse` 包含 `retrieval_id/mode/provider/degraded/fallback_from/index_version/results/coverage_note/time_sensitive_fact_status/latency_ms`；`time_sensitive_fact_status` 仅为 `not_time_sensitive / unavailable / served_by_live_tool`。
- **时效边界**：`expired/retired` 片段不能作为当前已核实事实；实时天气、票价、库存、当前开放/封路只能由 live tool 返回，RAG 无人实时来源时明确 `unavailable`。自然语言同义表达（如“会下雪吗”“需要买票吗”“is the museum open”）与中英文时间词必须 fail-closed，静态 RAG 只允许作为 `static_reference` 背景，不得标为 `not_time_sensitive`。

### 5.5 RAGFlow 可选适配器

端口与适配器固定为：

```text
KnowledgeProvider
  ├─ search(RagSearchRequest) -> RagSearchResponse
  ├─ ingest(IngestionRequest) -> IngestionJob
  ├─ get_ingestion(job_id) -> IngestionJob
  ├─ deactivate(document_id, version, reason) -> ApplyReceipt
  └─ health() -> ProviderHealth
```

`LocalBm25KnowledgeAdapter` 与可选 `RagFlowKnowledgeAdapter` 必须输出同一 `RagSearchResponse/RetrievedChunk`。RAGFlow 可作为长文档解析、切片、混合检索与 rerank 的后端；领域层保存自身 `document_id/document_version` 映射，不把 RAGFlow 内部 ID 暴露给 Android。入库、下线和管理员鉴权按冻结契约执行，不内置到 Android。

硬约束：

- RAGFlow 不是启动依赖；`RAG_PROVIDER=local` 始终本地；`ragflow` 故障且本地有同 manifest 时回退 `retrieval_mode=local`、`degraded=true`、`fallback_from=ragflow`，无覆盖则返回 `503 RAG_UNAVAILABLE` 或明确不可用；
- RAGFlow 返回内容仍需执行来源白名单、有效期、许可、提示词注入清洗与引用存在性校验；
- 切换适配器不得改变 `KnowledgeProvider` 契约、`RetrievedChunk` 字段、Evidence 状态和 UI 表达；
- 外部 RAGFlow 服务不得接收长期记忆原文；查询只包含当前检索所需的最小关键词与元数据。

### 5.6 RAG 评测

建立至少 50 条标注查询，覆盖精确地名、同义玩法、跨文档冲突、过期价格/开放时间、政策边界、无覆盖问题和提示词注入。门槛建议：

| 指标 | 定义 | 建议初步门槛 |
| --- | --- | --- |
| 引用存在率 | 计划中的知识性主张有有效 `chunk_id` 的比例 | 100% |
| 引用正确率 | 引用片段确实支持对应主张的比例 | 放行样本中无阻断错误；阈值由人工标注基线确认 |
| 召回@5 | 标注相关片段进入前 5 的查询比例 | 先建立基线；候选内部目标 ≥ 85%，未达标可调参或减少范围 |
| 过期事实泄漏率 | expired/retired 片段被当作当前已核实事实输出 | 0 |
| 无覆盖拒答率 | 无可靠资料的问题明确说明未覆盖、没有编造的比例 | 100%（安全样本） |
| 本地检索时延 | 应用层 BM25-style 检索 P50/P95，按语料规模、并发与环境报告 | 以发布基准为准，不预先宣称数值 |
| 适配器降级 | RAGFlow 超时/异常时仍返回有效来源或明确不可用 | 100% 按契约 |

## 6. LangGraph、Demo 与真实适配器

### 6.1 LangGraph 不因 Demo 被绕过

无论 `APP_MODE=demo` 还是 `live`，均执行冻结稿定义的显式图：

```text
normalize_input → load_context → research → plan → validate
                → repair（0–2 轮）→ budget → finalize
edit: load_base_version → resolve_change → impact_research → propose
                          → validate → repair（≤2）→ ready
```

差异只发生在节点内部的自适应器与模型策略：

| 节点 | `APP_MODE=demo` | `APP_MODE=live` |
| --- | --- | --- |
| `normalize_input` | 表单/少量确定性短语规则；缺项走同一 `clarify` | 快速模型结构化抽取，失败回退表单 |
| `load_context` | 当前输入 + 已授权记忆（服务端）+ 本地种子 | 同左 + 真实证据 |
| `research` | 种子 POI/天气/路线 + 应用层 BM25-style | 高德/天气/受控知识库；可选 RAGFlow |
| `plan` | 确定性候选器选点、排程与预算 | 单次结构化规划；必要时有限修复/升级 |
| `validate / budget` | 完全相同的确定性规则 | 完全相同的确定性规则 |
| `edit` | 确定性影响判断与规则重排 | 有限 LLM 解释意图 + 规则/求解器；提案确认门不变 |
| `finalize` | 只生成待确认候选；经授权由 MemoryPolicy 写 episodic/preference/semantic | 同契约；模型不能直接写长期记忆 |

当前 Worker 恢复语义以任务边界为准：`tasks.graph_state` 持久化节点所需状态，`task_events` 持久化进度与终态；任务租约过期或超时后，新 Worker 通过 `attempt` fencing 接管同一 `task_id`，从任务入口重新进入 `StateGraph` 并复用领域状态、预算计数。旧 owner/旧 `attempt` 不能再续租或提交结果。官方 Checkpointer 为 V1.1 可选演进，当前未接入，本文不宣称官方 Checkpointer 或逐节点 checkpoint 重放。

### 6.2 无 Key 本地演示模式

1. 新环境不配置外部 Key，以 `APP_MODE=demo` 启动后端与本地种子库；启动自检确认种子版本、本地检索可用与无外网调用，`/api/v1/ready` 返回 `mode=demo`。
2. Demo 规划必须在 1–4 日（推荐 2–4 日）范围内生成结构完整的行程、预算、证据引用、校验结果和可确认提案，而不是固定假进度或固定“景点 1/2”。
3. 种子数据每条带 `dataset_version / fixture=true / as_of / source_note`；天气、价格、路线等只用于演示流程，UI 固定标注“演示数据，非实时”，不得复用为真实推荐。
4. Demo 同样覆盖首次授权、拒绝授权、记忆查看/编辑/删除/双端清除、RAG 引用、局部提案与版本确认。
5. 自动化测试在断网环境或屏蔽出站请求时验证全流程，确保缺失 Key 不会触发启动崩溃、无限重试或后台静默外呼。

### 6.3 真实 Key 配置与切换路径

1. 用户最终只在服务端环境变量/部署密钥管理中配置真实 LLM、高德、天气及可选 RAGFlow；Android APK、源码、日志和文档均不包含真实密钥。
2. 配置完成后切换 `APP_MODE=live`，`/api/v1/ready` 逐项验证：权威数据库、迁移、Worker、适配器、配额与 RAG 数据库业务表；缺必需配置返回 `503`，不回显密钥、不静默回落 demo。
3. 核心能力均通过时进入 `live`；RAGFlow 或后续可选 embedding/rerank 未启用不阻断，使用数据库业务表 + 应用层 BM25-style；部分可选能力失败时响应 `degraded=true` 并标明缺失字段。
4. 真实适配器返回统一 Schema、Evidence 状态与时效；Demo 与 Live 可共用 API、Android 页面、数据库迁移和评测夹具。
5. 配置项规范名、默认值与无 Key Demo/Live 最小组合统一以 [API Key 与运行配置](../../travel-assistant-agent/docs/API_KEYS_AND_CONFIGURATION.md) 为唯一入口。

## 7. 性能工程与可测指标

### 7.1 核心测量口径

| 指标 | 定义 | 采集点 |
| --- | --- | --- |
| 端到端 P50/P95 | 从任务创建成功到 `plan.completed/proposal.ready` 的时延；另报 P50、P95、样本数、环境、冷/热缓存 | API 创建时间、任务终态事件、客户端接收时间 |
| 模型调用数与 Token/请求 | 每任务调用次数及每次模型请求的输入、输出、缓存 Token；汇总 Token/任务，分模型与结果 | LLM 适配器；无 usage 时不得估算成精确账单 |
| 工具请求数/并发数 | 总请求、成功/失败/重试、实际并发峰值；区分高德、天气、RAG | ToolRegistry |
| 缓存命中率 | 按缓存类型、版本和 TTL 分组的命中/有效查询 | ToolRegistry/知识检索 |
| 降级率 | 采用错误页、规则规划、BM25-style 回退或省略非关键证据的任务占比 | 任务终态与降级原因 |
| 阶段错误率 | Schema、工具、知识检索、版本、SSE 与模型错误各自比例 | 节点事件与错误码 |
| 记忆/RAG 延迟 | 召回、过滤、重排与服务端传输的分段耗时 | Android/Retriever |
| 质量指标 | 硬约束违规、未确认生效、引用错误、记忆错误召回、清除失败 | 离线评测与审计 |
| APK 稳定性 | 冷启动、核心流程崩溃会话占比、ANR/崩溃 | 匿名遥测与测试报告 |

### 7.2 优化路径

1. **结构化快路径**：表单或完整结构化请求直接进入规则与检索，无需 LLM 抽取；Demo 全程 0 模型调用。
2. **确定性规则**：日期、预算、锁定、开窗、预算算术与版本全部用代码完成，避免让模型反复自检。
3. **分层缓存**：POI 基础信息、路线、天气和知识检索按数据变化频率设独立 TTL，缓存键包含城市、日期/时段、适配器版本与所需字段；过期事实不得直接复用。
4. **有界并行**：只并行独立只读取证，工具并发默认 3 路（`TOOL_CONCURRENCY` 可配置为 1–8）；路线在候选点序确定后按实际边计算，避免 N×N 无效矩阵；模型/工具统一超时、熔断和有限重试。
5. **单次结构化规划**：一次输出符合 Schema 的 `PlanDraft` 与证据引用；只对失败片段修复，不循环重跑全图。
6. **固定模型路由边界**：当前 v1 由部署配置选定单一 OpenAI-compatible 模型或 `deterministic_local`，未实现多模型自动升级/降级路由；后续若增加模型分级，必须受同一调用/Token 预算约束并以冻结评测验证收益。
7. **增量编辑**：复用未变日期、证据与预算行，只重算受影响边界；确认/拒绝/撤销不调用模型。
8. **预算与熔断**：每任务设置模型调用、工具数、Token、总时长和并发上限；触限时返回可解释部分结果或错误，不无限重试。

### 7.3 初始工程预算

以下是供实现与测试使用的起始配置，**不是已验证承诺或对外 SLA**。基线报告后由负责人确认正式阈值：

| 预算项 | 初始建议 |
| --- | --- |
| 单任务模型调用 | `LLM_MAX_CALLS_PER_TASK=2`（默认上限，可配置）；规划的 repair 与确认/拒绝/恢复不调用模型 |
| 单任务总 Token | `LLM_MAX_TOTAL_TOKENS_PER_TASK=8000`（调用前预留的输入/输出合计硬上限）；单次最大输出 `LLM_MAX_OUTPUT_TOKENS=2000` |
| 单任务工具请求 | `MAX_TOOL_CALLS=12`；只读、幂等、有超时；默认并发 `TOOL_CONCURRENCY=3`，可配置为 1–8 |
| 单工具/模型超时 | `TOOL_TIMEOUT_SECONDS=8`、`LLM_TIMEOUT_SECONDS=20`；均可配置并写入追踪 |
| 端到端候选目标 | 首次规划 P95 ≤ 35 秒、局部编辑 P95 ≤ 20 秒、无 Key Demo P95 ≤ 5 秒；均为冻结环境下待验证目标，不是已知事实 |
| 记忆上下文 | 默认最多召回 8 条；v1 不提供独立记忆 Token 配置，整体受单任务模型总 Token 硬上限约束 |
| RAG 上下文 | `top_k` 默认 5、`candidate_k` 默认 20；v1 不提供独立 RAG Token 配置，可选 rerank 为后续演进，整体受单任务模型总 Token 硬上限约束 |

### 7.4 测试方法

- 建立固定语料、种子、模型/提示词/适配器版本、设备/服务器环境与冷/热缓存两组；
- 20 条黄金集作为上线门禁，50–100 条作为候选发布集；性能基准另行记录每种典型任务的样本量、环境、失败/降级拆分、P50/P95、Token 与费用；
- 20 条正确性样本不能直接代表稳定 P95 或生产 SLA；应同时对结构化首次规划、自然语言规划、局部编辑、无 Key Demo 与 RAGFlow 回退建立可复现性能样本；
- 对缓存、并行、模型升级、增量编辑分别做开/关 A/B，不得用不同任务样本拼出“提速倍数”；
- 不写不可验证的加速倍数或绝对化可靠性表述。

## 8. 初步上线门槛

“初步上线”表示小范围真实用户可安装并使用可恢复的版本，不等于功能全量或承诺所有实时事实准确。以下门槛全部有负责人、证据和日期后才可申请放行；任一项阻断失败则停止灰度。

| 门槛 | 必须满足的证据 | 阻断级别 |
| --- | --- | --- |
| 功能闭环 | Android 真机完成授权/拒绝、简报、规划、RAG 引用、预算、局部提案、确认/拒绝、撤销、记忆管理与清除 | 阻断 |
| 无 Key Demo | 干净环境仅用默认 Demo 配置可启动；断网/禁外呼测试通过；全流程显示演示标识 | 阻断 |
| 真实配置路径 | 服务端密钥配置后启动自检进入 `live`；RAGFlow/embedding 未启用时数据库业务表 + 应用层 BM25-style（当前不使用 SQLite FTS5 虚表或向量）正常；部分失败可见降级；APK 与日志无 Key | 阻断 |
| 记忆与隐私 | 默认 `not_asked`、同意前 0 读写；拒绝仍可用；查看/编辑/暂停/删除、清空记忆与清除整个 scope 双端完成测试通过；v1 不导出且已告知设备丢失限制 | 阻断 |
| RAG 可信 | 引用存在率 100%；`expired/retired` 片段不冒充实时；实时字段只来自实时适配器或明确不可用 | 阻断 |
| 自动化测试 | 单元、Schema/契约、LangGraph 状态、记忆、RAG、版本并发、SSE、隐私清除、故障注入和端到端测试全部纳入 CI；阻断用例通过 | 阻断 |
| APK 构建 | 可复现的 Release 构建、签名与 SHA-256 校验值；在批准机型矩阵安装、升级与卸载通过；许可证/隐私材料随包可访问 | 阻断 |
| 质量与性能 | 50–100 条黄金集和至少 100 次/场景基准报告；硬约束违规、未确认生效、预算误差、错误引用和清除失败 0；P50/P95、Token、模型/工具调用、缓存、降级率与错误率有基线并达到批准阈值 | 阻断 |
| 日志与监控 | 请求/Task/Trace ID 串联；模式、节点、调用、Token、延迟、错误、降级、SSE 断流与清除回执可见；默认日志无原始聊天、记忆正文和密钥 | 阻断 |
| 备份与恢复 | PostgreSQL 自动备份/PITR 与 SQLite 一致性备份命令可用；恢复演练覆盖 trips/tasks(含 graph_state)/proposals/plan_versions/memories 与 RAG 文档/分块/词项表一致，并验证 `task_events` 重放和任务边界恢复 | 阻断 |
| 回滚 | 保留上一服务端镜像、APK 与兼容数据库迁移方案；适配器功能开关可在不删数据的情况下退回本地 BM25/Demo，回滚步骤有演练记录 | 阻断 |
| 灰度 | 内部或种子验证 → 5% → 25% → 100% 分批扩大；每阶段观察失败率、P95、412/409/503、模型成本与删除积压，达停止条件即暂停 | 阻断 |
| 已知限制 | Release Notes 明示无账号同步、换机/重装/丢设备无法取回旧 scope 记忆、v1 不导出、静态知识非实时、临时闭馆覆盖有限、不代预订/付款及 Demo 不具实时性 | 阻断 |

## 9. 已知限制与待确认项

| 编号 | 限制/待确认 | 当前处理 |
| --- | --- | --- |
| LA-01 | 无登录意味着无跨设备同步、换机恢复或账号级找回 | 在隐私说明中明确；清除/换机会丢失原 scope 访问能力 |
| LA-02 | 重装、清除整个 scope 或设备丢失后无法凭账号取回旧长期记忆 | v1 不提供导出；未来如增加导出或迁移须单独评审并遵循冻结契约 |
| LA-03 | 静态 RAG 无法保证临时闭馆、天气、票价与库存实时 | 实时字段走实时适配器；无适配器时明确“不可用/待核验” |
| LA-04 | 首批城市、语料库与许可未确定 | R0 锁定 1–2 城市、字段、维护人与复核周期 |
| LA-05 | 同意文案、敏感类别边界与部署侧容量/保留配置仍需确认 | 默认状态、三类记忆与 90/365/180 天 TTL 已冻结；文案与配置调整不得越过冻结上限 |
| LA-06 | 真实 LLM、高德、RAGFlow Key 的账号、额度与正式 secret 注入责任人未确认 | 变量命名与最小组合已收口至 [API Key 与运行配置](../../travel-assistant-agent/docs/API_KEYS_AND_CONFIGURATION.md)；真实 Provider 网络/配额需负责人配置后实测 |
| LA-07 | 真机性能、成本、召回与可用率尚未测量 | 用第 7、8 节方法建立基线，不能把候选目标写成已达成事实 |
| LA-08 | 超出三类的长期记忆会扩大画像与合规面 | v1 只实现 `preference / semantic / episodic`；不建其他类型表、不采集、不调用 |

## 10. 关键验收场景

| 编号 | 场景 | 通过标准 |
| --- | --- | --- |
| AC-M01 | 首次默认/拒绝授权 | 初始状态为 `not_asked`、三类均 false；拒绝为 `denied`，不读/写长期记忆；仍可完成当前计划且不展示个性化预填 |
| AC-M02 | 明确授权后记住偏好 | 候选卡展示字段、用途、期限；确认后可见；下一次计划能解释召回原因并可修改 |
| AC-M03 | 纠正与冲突 | 新旧值不静默覆盖；用户选择后旧值不再召回；revision/source/替代链可追溯 |
| AC-M04 | 清除全部长期记忆 | `DELETE /memories?confirm=true` 返回删除回执并推进缓存失效水位，Android 清除本地缓存后才显示双端动作完成 |
| AC-M05 | 清除匿名会话与作用域 | `DELETE /sessions/{session_id}` 吊销 token、逻辑清除全部 scope 数据；Android 清理本地后再次初始化得到新 `device_scope_id` |
| AC-R01 | 数据库业务表 + 应用层 BM25-style 检索 | 当前不使用 SQLite FTS5 虚表或向量；无 Key/无 RAGFlow 时返回带来源、时效与版本的知识片段 |
| AC-R02 | 静态资料时效 | `expired` 或 retired 且不活跃的版本不被当作当前已核实事实；实时问题无源时明确不可用 |
| AC-R03 | RAGFlow 故障 | 回退本地 BM25-style 或明确不可用，响应结构一致，不产生无引用断言 |
| AC-D01 | 无 Key Demo | `APP_MODE=demo`、禁用外部网络仍可完成主流程、记忆控制与提案确认，并持续显示演示标识 |
| AC-D02 | 配置真实 Key | `APP_MODE=live`、`/api/v1/ready` 成功后进入 Live；缺可选 RAGFlow 仍使用本地 BM25-style；缺必需能力返回 503，不静默回落 |
| AC-P01 | 性能与超限 | 每次任务记录模型/工具/Token/时长；触限停止循环并给出可恢复结果 |
| AC-L01 | 初步上线演练 | 第 8 节证据齐全；Worker 租约/attempt fencing 与任务边界恢复测试通过；清理会删除 `graph_state/checkpoint` 兼容数据；备份恢复、回滚与封闭测试完成，负责人批准后灰度 |

## 11. 推荐实施顺序

1. 以冻结契约为准验证 `device_scope_id`、token、`Memory/MemoryConsent`、`RetrievedChunk/RagSearchResponse`、`APP_MODE`、`DeletionReceipt`、`tasks.graph_state` 与任务租约字段；不另立字段；
2. 实现服务端权威长期记忆 CRUD/同意/清除与 PostgreSQL/开发 SQLite 迁移，再接 Android 缓存式记忆管理页与 token 保管；
3. 导入首批受控语料到数据库业务表，并实现应用层 BM25-style 检索与引用 UI（当前不使用 SQLite FTS5 虚表或向量）；
4. 实现 DB-Lease Worker、`attempt` fencing、任务边界恢复与持久 `task_events`；完成无 Key `APP_MODE=demo` 与同一 `StateGraph` 上的确定性规划/编辑；
5. 接入真实 LLM/高德适配器与可选 RAGFlow，保持数据库业务表 + 应用层 BM25-style 基线及可见降级；配置沿用 [API Key 与运行配置](../../travel-assistant-agent/docs/API_KEYS_AND_CONFIGURATION.md)，不新增未文档化变量；
6. 完成性能基准、故障注入、50–100 条黄金集、APK 构建、备份/回滚和灰度演练。

## 12. 来源、追踪与修订记录

- 当前范围与约束：[来源与证据登记](../1.项目背景/来源与证据登记.md) `S-005`；
- 产品范围与验收：[01_旅游助手Agent_产品重构方案_v1.0.md](01_旅游助手Agent_产品重构方案_v1.0.md)；
- 架构与状态机：[02_旅游助手Agent_开发框架与架构优化_v1.0.md](02_旅游助手Agent_开发框架与架构优化_v1.0.md)、[05_旅游助手Agent_架构评审与开发落地决议_v1.0.md](05_旅游助手Agent_架构评审与开发落地决议_v1.0.md)；
- Android 交互：[04_旅游助手Agent_前端交互与开发设计_v1.0.md](04_旅游助手Agent_前端交互与开发设计_v1.0.md)；
- 冻结实现基线：[launch-v1.md](../../travel-assistant-agent/docs/architecture/launch-v1.md)、[memory-and-rag.md](../../travel-assistant-agent/docs/architecture/memory-and-rag.md)、[api-v1.yaml](../../travel-assistant-agent/docs/contracts/api-v1.yaml)、[contract-summary.md](../../travel-assistant-agent/docs/contracts/contract-summary.md)；
- 后端实现证据：[backend/README.md](../../travel-assistant-agent/backend/README.md)，确认当前未接官方 Checkpointer，使用数据库持久化 `graph_state`、任务租约/`attempt` fencing、持久 `task_events` 与任务边界恢复；本地 RAG 为数据库业务表 + 应用层 BM25-style，不使用 FTS5/向量。
- 参考报告（只读输入）：[本地资料与PDF审阅报告](参考依据/本地资料与PDF审阅报告.md)、[hello-agents 分析](参考依据/hello-agents-analysis.md)。

**修订记录（2026-12-25，v1.1）**：依据用户最新范围、冻结架构/契约与后端确认实现，统一匿名作用域记忆、运行时与双端清除；任务恢复统一为数据库持久化 `graph_state` + 任务租约/`attempt` fencing + 持久 `task_events` + 任务边界恢复，官方 Checkpointer 为 V1.1 可选演进；本地 RAG 统一为数据库业务表 + 应用层 BM25-style。文档为评审稿；实现与上线仍需测试和负责人批准。
