# 旅游助手 Agent 架构评审与开发落地决议

> 版本：v1.0（2026-12-25 初步上线版范围同步）｜日期：2026-12-25｜状态：架构决策评审稿（待负责人确认）  
> 审阅依据：`旅游规划Agent架构图.pdf` v1.0（4 页）、原作品集 v0.1、`重构交付_v1.0` 的 01–04 与 06、`datawhalechina/hello-agents` 提交 `8e7cfaac1449512e12d85d8bf10271bfa39a8b9e`。  
> 范围输入：用户 2026-12-25 “初步上线版”说明 `S-005` 与 [07_初步上线版_长期记忆与RAG设计_v1.1.md](07_初步上线版_长期记忆与RAG设计_v1.1.md)。  
> 实现基线：[launch-v1.md](../../travel-assistant-agent/docs/architecture/launch-v1.md)、[memory-and-rag.md](../../travel-assistant-agent/docs/architecture/memory-and-rag.md)、[api-v1.yaml](../../travel-assistant-agent/docs/contracts/api-v1.yaml) 与 [contract-summary.md](../../travel-assistant-agent/docs/contracts/contract-summary.md)；本文与冻结稿/契约冲突时，以实现基线为准。  
> 文档作用：这是跨产品、前端、后端与编排层的统一决策入口。它不重复 API、数据库与页面细节，而用于冻结冲突口径、确定开发主线，并明确哪些能力保留、裁剪或后置。本文“MVP”指 Android 无登录初步上线版。

## 1. 最终结论

### 1.1 推荐架构

“旅游助手 Agent”采用 **Android 客户端 + 服务端匿名长期记忆 + 模块化单体 FastAPI 后端 + LangGraph 显式状态机 + 确定性规则引擎 + PostgreSQL（开发 SQLite）权威存储 + 本地/服务端受控 RAG 基线**：

```text
Android（Jetpack Compose）
  ├─ Keystore：仅保存服务端匿名 token
  ├─ Keystore AES-GCM assistant_state.enc + TokenVault：缓存、草稿、恢复与凭据，不作长期记忆权威
  ├─ REST：匿名初始化、记忆 consent/CRUD、创建任务、提案/版本、/ready、清除
  └─ SSE：真实节点进度、澄清、完成与失败
          │
          ▼
FastAPI BFF / 任务与领域服务
  ├─ /auth/anonymous 生成 device_scope_id/session 并签发 token
  ├─ MemoryService：preference/semantic/episodic、授权、TTL、召回与删除水位
  ├─ 幂等、版本、确认/拒绝、取消、整个 scope 清除、对象归属检查
  ├─ PostgreSQL 任务租约 + 事件表（MVP 权威任务队列）
  └─ SSE 按 seq / Last-Event-ID 重放
          │
          ▼
LangGraph Runtime（同仓 Worker）
  ├─ StateGraph + 数据库持久化 graph_state
  ├─ 任务租约/attempt fencing + 持久 task_events + 任务边界恢复
  ├─ 官方 Checkpointer：V1.1 可选演进，当前未接入
  ├─ normalize_input：结构化简报与澄清中断
  ├─ load_context：GSSC 与已授权记忆编译
  ├─ research：有界并行取证（demo 种子 / 高德天气 / 应用层 BM25-style · 可选 RAGFlow）
  ├─ plan：受约束候选编排
  ├─ validate：确定性硬不变量校验
  ├─ repair：最多两轮定点修复
  ├─ budget：确定性预算重算
  ├─ editor：影响面分析，输出 ChangeProposal
  └─ finalize：模型只提 MemoryCandidate，MemoryPolicy 校验后才写服务端
          │
          ▼
ToolRegistry / Provider Adapters / 受控 RAG
  ├─ APP_MODE=demo：本地种子 + 确定性规划（无 Key）
  ├─ 高德 POI、地理编码、路线适配器
  ├─ 天气适配器
  ├─ 数据库业务表 + 应用层 BM25-style 基线（当前不使用 SQLite FTS5 虚表或向量）→ RAGFlow 可选 / embedding、rerank 后续可选
  └─ 时间、锁定、预算、校验等确定性工具
          │
          ▼
PostgreSQL（生产）/ SQLite（开发）：Memories / Consent / TripBrief / Task(graph_state/lease/attempt) / TaskEvent / Evidence / Proposal / PlanVersion
+ Redis：可选加速组件，只有压测证明必要时启用
+ 数据库业务表 + 应用层 BM25-style：词项元数据与本地检索基线
+ TokenVault 凭据密文 + Keystore AES-GCM 加密状态文件：缓存与恢复
```

### 1.2 六项不可变原则

1. **状态机优先**：主流程由 LangGraph 显式节点与条件边控制，`APP_MODE=demo/live` 共用主图；不把核心业务交给自由 ReAct、群聊式多 Agent 或模型自报“完成”。
2. **事实和生成分离**：POI、路线、天气、开放/价格等事实来自可追溯适配器或未过期受控知识；静态 RAG 不冒充实时事实，模型只负责理解、候选组合、排序与解释。
3. **规则先于模型结论**：日期、时间窗、路线、锁定项、证据存在性、预算算术和版本提交全部由确定性代码判定；结构化快路径不调用模型。
4. **先提案、后提交**：任何改变已确认行程的编辑先生成 `ChangeProposal`；用户确认前当前版本不变，确认动作不调用模型。
5. **无登录不等于无记忆**：服务端生成匿名 `device_scope_id` 并签发 token；`working` 服务当前任务，`preference/semantic/episodic` 默认 `not_asked`，显式同意类别后读写，TTL 90/365/180 天，拒绝仍可用当前会话。
6. **无 Key 可起步、按瓶颈增设施**：数据库业务表 + 应用层 BM25-style（当前不使用 SQLite FTS5 虚表或向量）与 `APP_MODE=demo` 是启动基线；`live` 通过 `/ready` 后使用真实 LLM/高德；Redis、RAGFlow、Qdrant、Langfuse、对象存储、多城市和 A2A 均按配置或实测瓶颈决定。

## 2. 证据结论与设计取舍

### 2.1 从 PDF 保留什么

| PDF 设计 | 决策 | 落地方式 |
| --- | --- | --- |
| Android APK、`202 + task_id + SSE` | 保留 | 首次规划与局部编辑均为异步任务；显示真实节点事件并支持断线续传 |
| LangGraph 固定状态机、澄清中断、有限修复 | 保留 | 图状态显式化；仅澄清使用 `interrupt`；修复最多 2 轮 |
| 证据池、`source_id`、上下文隔离 | 保留 | 计划中的事实字段必须回链 `EvidenceItem`；研究节点只接收最小上下文 |
| 确定性预算与硬约束校验 | 保留 | 未知价格为 `null`，不按 0；算术误差、锁定项误改和硬约束违规目标为 0 |
| `ChangeProposal`、diff、版本快照、乐观锁 | 保留 | 编辑异步生成提案；确认/拒绝/过期是领域事务；版本不匹配返回 `412` |
| 路线、天气、开放状态、预算共同约束 | 保留 | Planner 形成点序后只计算实际相邻边；失败只重查受影响片段 |
| 真实进度、Trace 与离线评测 | 保留 | `task_events` 持久化；黄金集从首个纵向切片建立，不用演示日志代替评测 |

### 2.2 对 PDF 的必要裁剪与修正

1. PDF 第 1 页把 MVP、V1、V2 基础设施画在同一张目标全景中，不能整体照搬为 MVP 清单。
2. 5 路研究在逻辑上保留领域边界，但 MVP 只为已验证的数据源启用适配器；首批重点是 POI/景点、天气、受控知识库与路线。餐饮、住宿实时检索在字段与许可验证后再开启。
3. MCP 是可选适配协议，不是内部节点调用标准。首选 `ToolRegistry + typed Provider Adapter`；已有成熟 MCP Server 时再包一层适配。
4. RAGFlow、embedding/rerank、Qdrant、MinIO/OSS、Langfuse 不进入初步上线硬依赖；数据库业务表 + 应用层 BM25-style 受控检索是必需基线，按召回、容量或观测瓶颈扩展。
5. PDF 的 `P95 ≤ 35s`、POI 可验证率 100%、约束满足率 ≥90%、人工可用率 ≥80% 均为待校准目标，不得在原型测试前写成已达成承诺；性能改用模型/工具调用、Token、缓存、降级、错误率与端到端 P50/P95 实测。
6. 第 3 页把局部编辑画为同步 `PATCH`，本项目改为异步提案任务；确认接口只做数据库事务，避免 Worker 长挂等待用户点击。
7. 长期记忆、RAG 与无 Key Demo 进入初步上线，但冻结实现采用服务端匿名作用域权威、Android 缓存式客户端与双端清除，不引入登录/账号体系。

### 2.3 从 `hello-agents` 借鉴什么

| 可借鉴点 | 来源证据 | 本项目采用方式 |
| --- | --- | --- |
| 结构化旅行契约 | 第 13 章 `models/schemas.py`、`frontend/src/types`、Extra12“产品协议” | 形成唯一版本化 `TripBrief / ItineraryPlan / EvidenceItem / ChangeProposal` 契约，前后端与 DB 映射共用语义 |
| 显式工作流与有界并行 | 第 14 章 `agent.py::run_stream`、typed state | 固定图主干 + 有界研究扇出，每个任务记录超时、错误、来源与状态 |
| PlannerContext / GSSC | 第 9 章 `ContextBuilder`、第 14 章搜索/笔记服务 | 按 Gather → Select → Structure → Compress 编译最小上下文，候选以稳定 ID 回传 |
| 工具注册与多源回退 | 第 4、7、10、14 章工具注册、MCP 与搜索服务 | `ToolRegistry` 统一 Schema、超时、重试、熔断、配额、来源与错误；不静默改事实源 |
| 候选 grounding | 第 14 章搜索规划链路、Extra12 Bad Case | 模型只能引用候选池 ID；事实字段不能由模型补造 |
| 确定性预算和业务规则 | Extra12 预算/路线/餐饮 bad cases | 代码重算住宿、门票、交通、餐饮及人数关系，模型不承担最终算术 |
| 冻结评测与分层指标 | 第 12 章、Extra12 冻结评测 | 规则、grounding、预算、偏好、LLM Judge 与人工抽检分层；20 条只作冒烟，放行前扩到 50–100 条 |
| 真实事件与可恢复降级 | 第 14 章事件流、ToolCallTracker | 持久化节点事件；失败返回已完成部分、缺失项与下一步，不输出虚构兜底 |

### 2.4 不照搬 `hello-agents`

- 不把第 13 章四个 `SimpleAgent` 顺序调用包装成“生产级多智能体”，也不采用自由群聊替代主流程。
- 不使用正则解析 `[TOOL_CALL:...]` 作为核心协议，采用原生 tool calling / JSON Schema / Pydantic 校验。
- 不复制虚构景点、固定北京坐标、未知价格默认 0、模型自由预算等教学 Demo fallback。
- 初步上线版不照搬教学示例的自动记忆反思、知识图谱、全量向量库、A2A/ANP 或 SFT/DPO/GRPO；只实现冻结稿定义的 `preference/semantic/episodic` 与显式同意、服务端权威长期记忆。
- `hello-agents` 根许可为 CC BY-NC-SA 4.0，且第 14 章子项目、外部包和网盘数据许可不同；本项目独立实现思想，不复制正文、代码、图片或提示词，商业使用前另行确认许可。

## 3. 跨模块契约冻结

### 3.1 标识与状态权威

| 标识 | 语义 | 生命周期 |
| --- | --- | --- |
| `device_scope_id` | 服务端生成的高熵匿名设备数据域 | `/auth/anonymous` 创建；客户端不生成/提交，仅由服务端从 token 推导；清除整个 scope 后失效 |
| 服务端匿名 token / 设备凭据 | 服务端签发/续期的 Bearer token 与续期凭据 | TokenVault 以独立 Keystore AES-GCM 密钥保存密文；吊销后旧会话不可访问 |
| `session_id` | 一次匿名会话及整个 scope 的清除入口 | 会话创建至 `DELETE /sessions/{id}`；不能跨清除复用 |
| `memory_id` | 服务端长期记忆条目 | 单条 CRUD、ETag/revision 与召回引用 |
| `trip_id` | 一次旅行及其简报/版本的稳定业务对象 | 一次旅行全程不变 |
| `task_id` | 一次异步 Agent 执行 | 每次首次规划/编辑/重建新建；自动恢复同一执行沿用；用户重试生成新任务并记录 `retry_of_task_id` |
| `thread_id` | 契约中的逻辑任务关联键 | 固定与 `task_id` 对齐，仅表示任务关联；不代表已接官方 Checkpointer，也不宣称逐节点重放 |
| `proposal_id` | 一次待确认调整 | 由编辑任务创建，独立于任务与计划版本 |
| `plan_version` | 用户可见的不可变计划快照 | 首次确认生成 v1；确认提案后递增；旧版本只读 |

**权威源**：PostgreSQL 是生产权威，SQLite 是开发环境权威，覆盖 `tasks(含 graph_state/租约/attempt) / task_events / change_proposals / plan_versions / evidence / memories / memory_consent`。Worker 以任务租约/`attempt` fencing + 持久 `task_events` + 任务边界恢复运行，当前不依赖官方 Checkpointer；官方 Checkpointer 为 V1.1 可选演进。受控知识以版本化源文件 + 数据库业务表 + 应用层 BM25-style 为当前基线，当前不使用 SQLite FTS5 虚表或向量，RAGFlow 为当前可选。Android 的 `assistant_state.enc` 与 TokenVault 只是加密缓存/恢复载体；旧 `06` 不再作为此次身份、记忆与清除边界依据。

### 3.2 任务、提案与确认分层

```text
首次规划：task queued → running → succeeded/failed/cancelled；成功事务写 v1
编辑任务：task queued → running → succeeded/failed/cancelled
          proposal generating → ready / failed
用户动作：ready → confirmed（事务提交 vN+1）
          ready → rejected / expired / superseded
```

- 只有“继续执行图才能推进”的缺槽澄清使用 `interrupt`。
- 编辑完成后任务直接 `succeeded`，`ChangeProposal=ready` 是领域状态，不占用 Worker 或租约。
- 确认、拒绝、撤销、过期不调用模型；确认成功在单一事务中写新版本、更新当前指针、置提案终态并追加事件。
- 清除时必须删除任务 `graph_state` 与 `checkpoint` 兼容类别数据；`checkpoints` 只是删除回执/契约的兼容命名，不代表存在官方 Checkpointer 表，也不得因命名兼容而漏删任务运行态。

### 3.3 HTTP 与事件语义

- 首次规划与局部编辑均返回 `202 + task_id`；编辑额外返回 `proposal_id` 与 `events_url`。
- 同一 `Idempotency-Key` 且请求体相同返回原响应；请求体哈希不同返回 `409`。
- 创建编辑任务时提交 `base_version`；确认接口使用标准 `If-Match`。版本不一致统一返回 `412`，附 `latest_version`、最新快照和可选 diff。
- 提案已过期/被替代/已确认/已拒绝、活动任务冲突等状态冲突返回 `409`。
- SSE 信封固定 `task_id / seq / event / node / ts / payload / trace_id / attempt`；终态与领域变更的事务提交后追加事件；重放以 PostgreSQL `task_events` 为准。

### 3.4 预算与证据口径

- 唯一预算模型采用七类可扩展分项：城际/大交通、当地交通、住宿、餐饮、门票/活动、其他、机动金。
- 金额字段使用 `amount_min / amount_max / currency / price_status`；`unknown` 必须为 `null`，不得为 0。
- 返回 `total_known / unknown_count / budget_gap`；存在未知必需项时不得宣称“总预算满足”。
- 每个 POI 与硬事实字段必须回链证据；证据状态固定为 `sourced / estimated / user_provided / unverified / unavailable`。
- RAG 片段额外携带 `chunk_id`、`source_class/authority`、来源/许可、时间、有效期与 `freshness`；`expired` 或非活跃版本不得冒充当前已核实事实，实时字段不得由静态 RAG 生成。
- 外部文本视为不可信数据；工具白名单、参数 Schema、出站域限制、超时、有限重试和配额由适配器执行。
- 长期记忆条目必须带显式来源、同意版本、TTL 与替代关系；未同意写入率和纠正/删除传播失败率目标为 0。

## 4. 文档权威关系与阅读顺序

| 文档 | 唯一职责 | 冲突时处理 |
| --- | --- | --- |
| `01_产品重构方案` | 产品定位、用户、范围、功能、页面与产品验收 | 范围与优先级以 01 为准 |
| `02_开发框架与架构优化` | 概念架构、主干状态机、模块职责与分阶段路线 | 作为架构基线；与其他专项冲突时以 05 和对应专项为准 |
| `03_项目结构说明` | 参考图还原、Android 适配目录、模块边界与最小骨架 | 目录边界以 03 为准 |
| `04_前端交互与开发设计` | 页面状态、交互、SSE、错误与清除会话契约 | 客户端交互以 04 为准 |
| `05_架构评审与开发落地决议`（本文） | 证据合并、跨模块冲突裁决、ADR 与开发主线 | 架构口径以 05 为准 |
| `06_后端架构评审与工程补充` | 后端标识、任务/事件、事务、API、测试与落地顺序 | 未受 2026-12-25 范围修订影响的后端细节以 06 为准 |
| `07_初步上线版_长期记忆与RAG设计` | `device_scope_id`、服务端权威长期记忆、同意与双端清除、受控 RAG、Demo/Live、性能与门槛 | 上述专项已完成同步；如与冻结架构/契约冲突，以冻结基线为准 |
| `参考依据/` | PDF、原作品集与 `hello-agents` 的完整证据索引 | 用于复核来源，不替代已确认需求 |

## 5. 推荐落地顺序与退出条件

### S0：冻结契约（1–2 天）

- 以 `api-v1.yaml` 校验 `device_scope_id`、服务端 token、`Memory/MemoryConsent`、`RetrievedChunk/RagSearchResponse`、`ReadyResponse`、`DeletionReceipt`、错误码、预算七类与事件 Schema，不另立字段。
- 产出最小 OpenAPI、JSON Schema 与样例：首次规划、澄清恢复、编辑确认、记忆授权/清除、Demo/Live 状态。
- 退出条件：Android/FastAPI DTO 与契约一致；状态图、接口、PostgreSQL/开发 SQLite 迁移一致；与 `06` 冲突项均以实现基线为准。

### S1：无 Key 可恢复骨架（2–3 天）

- 完成 FastAPI、PostgreSQL/开发 SQLite 迁移、`tasks.graph_state`、任务租约、`attempt` fencing、幂等键、持久 `task_events`、Worker 取消与 SSE 重放。
- 完成 `APP_MODE=demo`、版本化种子、确定性规划、`/ready` 自检，以及 TokenVault 密文凭据 + Keystore AES-GCM 加密状态文件缓存骨架。
- 用 Fake Graph 验证 Worker 租约过期/超时、旧 attempt fencing、任务边界恢复、重连、重启、重复提交、拒绝授权和清除中断恢复；不宣称官方 Checkpointer 或逐节点 replay。
- 退出条件：断网/禁外呼可启动；重复请求不创建第二任务；断线可续传；重启不重复提交版本或未同意记忆。

### S2：确定性工具与规则（3–5 天）

- 构建数据库业务表 + 应用层 BM25-style（当前不使用 SQLite FTS5 虚表或向量）、元数据与时效过滤；实现预算、日期、路线、开放区间、锁定和证据校验。
- 接入 `APP_MODE=live` 的真实高德/天气/LLM 适配器与可选 RAGFlow；统一 `KnowledgeProvider`，验证数据库业务表 + 应用层 BM25-style 回退。
- 用真实供应商样本核对字段、时效、错误、费用与许可；字段不稳定的能力不进入主链。
- 退出条件：无来源 POI、未知价格、缺失路线均被阻断或明确警告；`expired`/不活跃版本不冒充实时；`/ready` 能力状态可见；规则和属性测试通过。

### S3：LangGraph 主图（3–5 天）

- 接入 `normalize_input → load_context → research → plan → validate → repair≤2 → budget → finalize`；`APP_MODE=demo/live` 共用图，模型只提记忆候选。
- 使用数据库持久化 `graph_state` + 任务租约/`attempt` fencing + 持久 `task_events` + 任务边界恢复；将真实节点映射为持久 SSE 事件。当前不接官方 Checkpointer，官方 Checkpointer 为 V1.1 可选演进。
- 退出条件：两轮修复上限有效；模型无效输出不能进入计划版本；20 条冒烟集通过硬规则。

### S4：提案与版本事务（1–4 天；重点夹具 2–4 天）

- 完成异步编辑任务、`ChangeProposal`、diff、确认、拒绝、过期、撤销及 `412/409` 冲突。
- 完成确认/新提案/取消并发竞态测试。
- 退出条件：未确认提案不改变当前版本；冲突不静默覆盖；撤销不调用模型。

### S5：Android 与放行验证

- 完成默认 `not_asked` 三类授权、服务端记忆 CRUD、清空全部记忆、清除整个 scope 与双端清理进度，以及简报、进度、RAG 引用、diff 确认、Demo/Live 与弱网恢复。
- 黄金集扩到 50–100 条，执行真机、隐私/清除、故障注入、模型/工具调用、Token、缓存、降级率、错误率和 P50/P95 基线，完成备份恢复、回滚、灰度、开源与 APK 发布演练。
- 退出条件：07 第 8 节门槛通过；硬不变量错误、预算算术误差、锁定项误改、未确认生效和隐私清除失败均为 0；其余阈值基于可复现实验报告确认。

## 6. 评测与验收口径

| 分层 | 必测内容 | 判定原则 |
| --- | --- | --- |
| 契约与静态规则 | Schema、事件信封、幂等键、版本、状态迁移 | 自动测试必须断言失败；不以 `print` 或人工观察代替 |
| 确定性规则 | 日期/天数、时间窗、实际路线、开放、锁定、预算、来源 | 硬不变量违反 0；预算算术误差 0；未知值不得伪装为 0 |
| 记忆与隐私 | 默认 `not_asked`、拒绝、三类授权、TTL 90/365/180 天、ETag 冲突、CRUD、清空全部记忆、清除整个 scope、双端清理 | 无授权 0 读写；拒绝仍可用；纠正/删除传播与双端清除完成 100%；v1 不导出；缓存不得复活 |
| 受控 RAG | 数据库业务表 + 应用层 BM25-style（当前不使用 SQLite FTS5 虚表或向量）、元数据/许可/时效；RAGFlow 当前可选，embedding/rerank 后续可选；无覆盖、注入 | 引用存在 100%；`expired`/retired 冒充实时 0；RAGFlow 异常按契约回退并标 `degraded=true` |
| Demo 与真实适配 | `APP_MODE=demo` 禁外呼、标识、`live` `/ready` 自检、`degraded`、可选 RAGFlow 缺失 | 无 Key 全流程可启动；演示事实冒充实时 0；`live` 缺必需能力 503 不静默回落 |
| Agent 黄金集 | 正常、硬约束冲突、天气/闭馆、预算收紧、工具失败、提示注入、记忆误召回 | 20 条用于迭代冒烟；正式放行前扩到 50–100 条并冻结数据/模型/提示词版本 |
| 编辑事务 | 未受影响项、锁定项、确认/拒绝/过期、`412/409`、撤销 | 未确认不生效 100%；锁定/未受影响项误改 0 |
| 端到端与恢复 | 真机、SSE 断线、Worker 租约过期/超时、旧 attempt fencing、任务边界恢复、取消、清空长期记忆、清除整个 scope、故障注入 | 重启/恢复后不重复提交；清除 `graph_state`/checkpoint 兼容数据后不恢复已删除数据 |
| 体验、性能与成本 | 来源/估算/锁定理解、人工可用性、端到端 P50/P95、模型/工具调用、Token、并发、缓存命中、降级率、错误率 | 报告样本量、环境、日期、冷热缓存与路径；每场景至少 100 次自动化基准；PDF 数值仅作初始目标，不写不可证倍增口号 |

## 7. 需负责人最终确认

### 7.1 已由用户明确、纳入本轮修订

以下为 `S-005` 用户输入，作为当前修订依据；在负责人完成正式审批前，文档仍标记为评审稿：

1. 当前只考虑 Android，不同时交付 Web 客户端；
2. 先做无登录模式，不引入账号、注册或“我的”页面；
3. 必须有匿名设备级长期记忆与受控 RAG，记忆默认遵守最小化、可解释、可控制，明确同意后写入，可查看、编辑、暂停、删除与双端清除，拒绝仍可使用当前会话；工程冻结稿明确 v1 不导出；
4. 无 API Key 时可通过 `APP_MODE=demo` 免 Key 演示，真实 Key 由用户最终配置；`live` 不以静默降级混入演示事实；
5. 目标提升为可初步上线，并用可测性能、测试、APK、隐私/清除、日志、监控、备份、回滚、灰度与已知限制证明；
6. 继续采用 LangGraph 显式工作流主干；RAGFlow 等作为可选适配器，不成为启动硬依赖。

### 7.2 仍需确认

1. 首批 1–2 个城市、单城市 1–4 日允许范围（推荐 2–4 日）及知识库治理负责人；
2. 敏感类别边界、授权文案与服务端容量/保留配置；`not_asked`、三类记忆、90/365/180 天 TTL 与服务端权威已冻结；
3. 真实 LLM、高德、天气与 RAGFlow 的账号申请、额度、正式 secret 注入责任人与生产测速（变量命名与无 Key/Live 最小组合已收口至 [API Key 与运行配置](../../travel-assistant-agent/docs/API_KEYS_AND_CONFIGURATION.md)）；
4. 开放时间、票价、天气、临时闭馆的权威源、时间戳、有效期与不可核实文案；
5. 七类预算中总价/人均、多人均摊、人民币及外币在初步上线版的边界；
6. 真机矩阵、部署/备份/回滚/灰度负责人、初步上线时间，以及 50–100 条黄金集与每场景 100 次性能基线的正式阈值；
7. 继续确认“所有已确认行程变更需提案确认”“不交易、不代下单/支付”、PostgreSQL 任务/版本权威及 Redis 可选等未被 `S-005` 修改的原则。

## 8. 证据索引

- PDF：`旅游规划Agent架构图.pdf` v1.0，第 1–4 页。
- 原作品集：`项目背景/`、`挖掘痛点/`、`需求分析/`、`构建prd/MVP产品需求文档.md`、`竞品调研/`、`评测/README.md`。
- 独立本地审阅：[本地资料与PDF审阅报告](参考依据/本地资料与PDF审阅报告.md)。
- GitHub 通读：[hello-agents-analysis](参考依据/hello-agents-analysis.md)，审阅提交 `8e7cfaac1449512e12d85d8bf10271bfa39a8b9e`。
- 前端与后端专项：[前端交互与开发设计](04_旅游助手Agent_前端交互与开发设计_v1.0.md)、[后端架构评审与工程补充](06_后端架构评审与工程补充_v1.0.md)。
- 长期记忆、RAG、Demo 与初步上线专项：[初步上线版：长期记忆与 RAG 设计 v1.1](07_初步上线版_长期记忆与RAG设计_v1.1.md)。
- 冻结实现基线：[launch-v1.md](../../travel-assistant-agent/docs/architecture/launch-v1.md)、[memory-and-rag.md](../../travel-assistant-agent/docs/architecture/memory-and-rag.md)、[api-v1.yaml](../../travel-assistant-agent/docs/contracts/api-v1.yaml)、[contract-summary.md](../../travel-assistant-agent/docs/contracts/contract-summary.md)。
- 后端实现证据：[backend/README.md](../../travel-assistant-agent/backend/README.md)，明确官方 Checkpointer 未接入、`graph_state` + 租约/`attempt` fencing + `task_events` + 任务边界恢复，以及本地 BM25-style、无 FTS5/向量。
- 最新用户范围：[来源与证据登记](../1.项目背景/来源与证据登记.md) `S-005`。

**修订记录（2026-12-25）**：依据用户最新范围、冻结架构/契约与后端确认实现，统一匿名作用域记忆、运行模式与双端清除；任务恢复统一为数据库持久化 `graph_state` + 任务租约/`attempt` fencing + 持久 `task_events` + 任务边界恢复，本地 RAG 统一为数据库业务表 + 应用层 BM25-style；旧 `06` 和参考报告不改写。
