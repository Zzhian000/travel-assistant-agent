# 旅游助手 Agent 产品重构交付

> 版本：v1.0（评审基线）｜范围同步：v1.1｜日期：2026-12-25｜状态：评审稿

> 实现基线（2026-12-25 工程冻结）：Android、服务端、数据与接口实现以 [launch-v1.md](../../travel-assistant-agent/docs/architecture/launch-v1.md)、[memory-and-rag.md](../../travel-assistant-agent/docs/architecture/memory-and-rag.md)、[api-v1.yaml](../../travel-assistant-agent/docs/contracts/api-v1.yaml) 和 [contract-summary.md](../../travel-assistant-agent/docs/contracts/contract-summary.md) 为基线。本文及 01–05、07 中关于匿名设备作用域、token、长期记忆权威存储、类型/TTL、同意、RAG 字段、清除和运行模式的表述如与冻结稿/契约冲突，以实现基线为准。

本目录基于现有产品文档、`旅游规划Agent架构图.pdf` v1.0、`datawhalechina/hello-agents` 的开源实践，以及 2026-12-25 用户明确的“初步上线版”范围，对“旅游助手 Agent”的产品范围、Agent 开发框架和项目结构进行统一重构。原有 v0.1 文档与 `参考依据/` 报告保持不动，用于追溯历史判断。

> 范围同步说明：当前只考虑 Android 与无登录模式；服务端为匿名 `device_scope_id` 维护长期记忆，PostgreSQL 是生产权威、SQLite 是开发权威；Android 以 Keystore 独立密钥将匿名 token 加密保存于 TokenVault 私有 SharedPreferences，并以 Keystore AES-GCM 加密整份 `assistant_state.enc` 保存缓存、草稿与恢复状态，不以本地数据作为服务端权威。长期记忆只含 `preference / semantic / episodic`，默认 `not_asked`，显式同意后才读写，TTL 为 90 / 365 / 180 天；`working` 仅存在于任务态，v1 不启用其他长期记忆类型。清除必须双端完成；拒绝授权仍可使用当前会话。API Key 最终由用户配置，无 Key 时进入 Demo。本文中的“MVP”均指“初步上线版”。

## 阅读顺序

1. [产品重构方案](01_旅游助手Agent_产品重构方案_v1.0.md)：回答“为谁做、做什么、首版不做什么、如何验收”。
2. [开发框架与架构优化](02_旅游助手Agent_开发框架与架构优化_v1.0.md)：回答“状态机怎么跑、工具和证据如何管理、版本如何确认、分阶段怎么落地”。
3. [项目结构说明](03_旅游助手Agent_项目结构说明.md)：给出参考目录图的文字化还原，以及适配 Android 目标后的推荐目录。
4. [前端交互与开发设计](04_旅游助手Agent_前端交互与开发设计_v1.0.md)：统一首次记忆授权、记忆中心、RAG 引用、页面状态、SSE、异步编辑、冲突与清除的客户端契约。
5. [架构评审与开发落地决议](05_旅游助手Agent_架构评审与开发落地决议_v1.0.md)：汇总 PDF、`hello-agents` 与跨模块证据，裁决冲突口径并列出开发顺序和退出条件。
6. [后端架构评审与工程补充](06_后端架构评审与工程补充_v1.0.md)：保留未受本轮范围修订影响的任务/事件、事务、API 与后端工程细节；其中旧标识与记忆边界不再作为当前依据，以冻结架构与契约字段为准。
7. [初步上线版：长期记忆与 RAG 设计 v1.1](07_初步上线版_长期记忆与RAG设计_v1.1.md)：定义 `device_scope_id`、服务端长期记忆、用户控制、SQLite/PostgreSQL 检索基线、RAGFlow 适配、Demo/真实模式切换与初步上线门槛。
8. [API Key 与运行配置](../../travel-assistant-agent/docs/API_KEYS_AND_CONFIGURATION.md)：用户最终配置 Key、Demo/Live 模式与 Android 服务地址的唯一入口。
9. `参考依据/`：保存[本地资料与 PDF 审阅报告](参考依据/本地资料与PDF审阅报告.md)和 [hello-agents 架构调研](参考依据/hello-agents-analysis.md)，供逐项复核；这些报告记录的是历史输入，不作为新范围冲突时的裁判。

文档职责：产品范围以 01 为准，架构冲突以 05 为评审入口，记忆/RAG/Demo/初步上线说明以 07 为准，客户端以 04 为准，目录边界以 03 为准；最终实现、接口字段、状态码、TTL、清除和存储口径以 `travel-assistant-agent/docs/architecture` 与 `docs/contracts` 冻结稿为准。由于本次保留 `06` 与 `参考依据/` 不动，凡其中旧表述均不再作为当前实现依据。

## 核心结论

- **产品定位**：面向预算有限的在校大学生，解决短途结伴旅行中的规划、预算、来源可信与变化重排问题；MVP 仍以 Android APK 和开源交付为目标。
- **初步上线范围**：仅 Android、无登录；完成“匿名初始化 → 首次记忆授权 → 简报 → 规划/RAG 引用 → 预算/依据 → 局部提案 → 用户确认 → 版本 → 记忆管理/双端清除”闭环。长期记忆由服务端按 `device_scope_id` 管理，账号登录、跨设备同步、多人实时协同、A2A、交易闭环后置。
- **Agent 主干**：采用 LangGraph 固定状态机，LLM 只承担需求理解、候选编排和有限修复；预算、时间、锁定、来源与版本提交由确定性规则控制。
- **关键产品门**：任何会改动已确认行程的调整，必须先形成 `ChangeProposal`，用户确认后才提交新版本。
- **工程基线**：Android + FastAPI + PostgreSQL（开发环境 SQLite）+ LangGraph `StateGraph`。当前 Worker 使用数据库持久化 `graph_state` + 任务租约/`attempt` fencing + 持久 `task_events` + 任务边界恢复；官方 Checkpointer 为 V1.1 可选演进，尚未接入、不宣称逐节点 checkpoint 重放；清除必须删除 `graph_state/checkpoint` 兼容数据。
- **本地 RAG 基线**：数据库业务表 + 应用层 BM25-style（当前不使用 SQLite FTS5 虚表或向量）；RAGFlow 为当前可选适配器，embedding/rerank 与 Qdrant 等为后续可选；Redis、Langfuse、对象存储按真实瓶颈接入。
- **记忆与隐私**：服务端创建不可枚举的 `device_scope_id` 并签发匿名 token；Android Keystore 为 token 与整份状态分别提供不可导出的 AES-GCM 密钥，TokenVault 保存 token 密文，`assistant_state.enc` 保存加密后的本机缓存、草稿与恢复状态。长期记忆只有 `preference / semantic / episodic`，默认 `not_asked`，显式同意后才读写，默认 TTL 分别 90 / 365 / 180 天；支持查看、编辑、暂停、删除与清除，v1 不做导出。拒绝授权仍可用当前会话。
- **Demo 与真实模式**：无 Key 且 `APP_MODE=demo` 时使用本地种子数据和确定性规划，完整跑通流程并明确标记“演示/非实时”；`APP_MODE=live` 经 `/api/v1/ready` 后切换真实 LLM/高德及可选 RAGFlow，能力降级以 `degraded` 明示，缺必需能力不静默回落。
- **性能与可靠性**：以结构化快路径、确定性规则、缓存、并行只读工具、单次结构化规划和条件升级减少调用与 Token；用调用数、Token、缓存命中、工具并发、降级率、错误率和端到端 P50/P95 实测，不承诺不可验证的加速倍数或零缺陷。
- **可靠交付**：首次规划与局部编辑均为异步任务，SSE 以持久事件和 `Last-Event-ID` 重放；版本不匹配返回 `412`，其他状态冲突返回 `409`。
- **目录决策**：保留参考图 `backend/app/{agents,api,models,services}` 的分层，把示例的 Web `frontend/` 映射为 Android 客户端目录，避免技术栈与交付目标错位。
- **开源边界**：`hello-agents` 为教学材料，根目录及旅行案例采用 CC BY-NC-SA 4.0；本项目独立实现其设计思想，不直接复制代码、正文、图片或提示词。

## 已明确输入与仍需确认

以下已由用户在 2026-12-25 明确为本次修订输入，仍须在负责人审批后形成正式基线：Android 单端、无登录、匿名设备级长期记忆、受控 RAG、可初步上线、无 Key 可启动 Demo、性能指标必须可测量。

仍需确认或由后续专项评审收口：

1. 首批 1–2 个目的地及知识库治理负责人；
2. 首次授权文案、敏感类别边界与部署侧容量/保留上限调整；
3. 无 Key Demo 的使用边界和真实 LLM、高德、RAGFlow 配置项已由 [API Key 与运行配置](../../travel-assistant-agent/docs/API_KEYS_AND_CONFIGURATION.md) 收口；用户只需在服务端配置第三方 Key；
4. 性能、质量、成本门槛的基准样本、真机矩阵与正式放行阈值；
5. 部署、备份、回滚、灰度负责人及初步上线时间。

完整的已明确输入与待确认决策见 [架构评审与开发落地决议](05_旅游助手Agent_架构评审与开发落地决议_v1.0.md#7-需负责人最终确认)。

## 修订边界

- 本目录为新增评审稿，不覆盖原 `项目背景/`、`需求分析/`、`构建prd/` 等文件；
- `参考依据/` 中的 PDF、作品集与 `hello-agents` 均按设计参考输入记录，不等于已批准需求或已验证事实；
- 文档保留“已观察 / 推断 / 待确认 / 未覆盖”的证据意识；
- 所有供应商、费用、覆盖率、性能指标与首版范围在实现前需再次核验；
- 不含任何 API Key、Token 或个人信息。

## 2026-12-25 变更说明

- 将 01–03、05 与 07 中与冻结架构不一致的存储权威、作用域标识、记忆类型/TTL、首次同意状态和清除顺序统一到 `api-v1.yaml`。
- 第 7 号专项设计同步为 `device_scope_id`、三类长期记忆、`not_asked` 默认、90 / 365 / 180 天 TTL、服务端权威存储、缓存式客户端及服务端+本地双端清除。
- 根据后端确认实现，统一任务恢复与 RAG 口径：数据库持久化 `graph_state` + 任务租约/`attempt` fencing + 持久 `task_events` + 任务边界恢复；本地 RAG 为数据库业务表 + 应用层 BM25-style，当前无 SQLite FTS5 虚表或向量。
- 根据 Android 实际落地修正本地存储口径：Keystore AES-GCM 加密整份 `assistant_state.enc` + TokenVault 密文 SharedPreferences，不再描写 Room/DataStore；并同步当前 OkHttp + `com.tripassistant.app` 单模块实现与规范环境变量。
- `06` 与 `参考依据/` 保留历史评审上下文；API Key 配置已单独收口到 `travel-assistant-agent/docs/API_KEYS_AND_CONFIGURATION.md`。发生范围冲突时以实现基线、冻结架构与 `api-v1.yaml` 为准。
