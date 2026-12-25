# 旅游助手 Agent 项目结构说明

> 版本：v1.0（2026-12-25 初步上线版范围同步）｜日期：2026-12-25｜状态：评审稿  
> 用途：统一参考目录图、研发目录骨架与模块边界，避免把开源示例的 Web 前端目录机械复制到 Android 产品中。
>
> 实现基线：[launch-v1.md](../../travel-assistant-agent/docs/architecture/launch-v1.md)、[memory-and-rag.md](../../travel-assistant-agent/docs/architecture/memory-and-rag.md)、[api-v1.yaml](../../travel-assistant-agent/docs/contracts/api-v1.yaml) 与 [contract-summary.md](../../travel-assistant-agent/docs/contracts/contract-summary.md) 为目录落地的已冻结基线；本文只描述职责，不表示已有实现。
>
> 实际代码说明：当前 `travel-assistant-agent/backend/app/` 采用扁平模块（如 `api_v1.py`、`graph.py`、`worker.py`、`contract_memory.py`、`contract_rag.py` 等）承载下列职责，本节目录树是后续分层整理的目标结构，不应当作当前文件清单；Android 当前实际目录见第 3 节 Android 子树与 `04` 的冻结结构。
>
> 当前边界：Android 单端、无登录；服务端以 `device_scope_id` 管理 `preference / semantic / episodic` 长期记忆（PostgreSQL 生产/开发 SQLite），默认 `not_asked`、TTL 90/365/180 天，v1 不建其他长期类型表；Android 只缓存与恢复；支持受控 RAG 与无 Key Demo。

## 1. 对参考图的文字化还原

用户提供的参考图来自 `hello-agents` 的 Web 全栈案例 `helloagents-trip-planner`。它的原始层级可以还原为：

```text
helloagents-trip-planner/
├── backend/                         # 后端代码
│   ├── app/
│   │   ├── agents/                 # 智能体实现
│   │   ├── api/                    # API 路由
│   │   ├── models/                 # 数据模型
│   │   ├── services/               # 服务层
│   │   └── config.py               # 配置文件
│   └── requirements.txt            # Python 依赖
└── frontend/                        # 前端代码
    ├── src/
    │   ├── views/                  # 页面组件
    │   ├── services/               # API 服务
    │   ├── types/                  # 类型定义
    │   └── router/                 # 路由配置
    └── package.json                # npm 依赖
```

这张图的职责划分是合理的：**后端按“Agent 编排、接口、模型、服务”分层；客户端按“页面、接口访问、类型、路由”分层**。但它只展示了最小 Web 示例的目录，不包含 Android、工具适配、评测、知识库治理和部署等本项目必需内容。

> 事实校准：上面的树按用户提供截图还原，属于职责示意。`hello-agents` 审阅提交中的旅行助手当前是 **Vue 3 Web 案例**，`frontend/src` 实际有 `App.vue`、`views/`、`services/`、`types/`，当前代码中未发现截图所写的 `router/`；不能把该树当作已完成的生产 Android 基线。

## 2. 本项目的关键结构决策

结合现有作品集中的确定约束，本项目继续采用 **Android APK + FastAPI + LangGraph**，因此推荐主仓使用 `android/` 作为客户端目录，而不是照搬参考图的 `frontend/`。

推荐原则如下：

1. 保留参考图的 `backend/app/{agents,api,models,services}` 主干，便于团队理解和复用 `hello-agents` 案例。
2. 为工程风险最高的能力增加一级目录：`tools/`（工具契约）、`policies/`（校验与护栏）、`evals/`（离线评测）。
3. 将参考图的 `frontend/` 职责映射到 `android/`：`views/` 与 `router/` → `ui/`（路由集中在 `TravelAssistantApp` 与 `AppViewModel`），`services/` → `data/remote/`，`types/` → `domain/model/`。
4. 项目采用模块化单体，不按架构图拆成多个独立微服务；需要异步执行的部分由同一个后端镜像中的 API 与 Worker 进程承担。
5. `docs/`、`data/`、`evals/`、`infra/` 与代码同仓维护，保证产品契约、知识库版本、评测结果和部署配置可追溯。
6. 长期记忆由服务端 MemoryService 保存于 PostgreSQL（开发 SQLite）；Android 以 Keystore AES-GCM 加密整份 `assistant_state.enc` 保存缓存、草稿与恢复状态，TokenVault 使用独立 Keystore 密钥保存 token/设备凭据密文。
7. 知识检索以数据库业务表 + 应用层 BM25-style 为当前基线（当前不使用 SQLite FTS5 虚表或向量）；RAGFlow 为当前可选适配器，embedding/rerank 为后续可选；无 Key 时使用版本化种子与确定性规划。
8. `working` 只保存在 task/evidence 与数据库持久化 `graph_state`，不进入长期记忆表、长期 CRUD 或 Android 权威缓存；Worker 使用任务租约/`attempt` fencing、持久 `task_events` 和任务边界恢复，官方 Checkpointer 为 V1.1 可选演进。

## 3. 推荐项目目录

```text
travel-assistant-agent/
├── backend/                                  # 后端代码
│   ├── app/
│   │   ├── agents/                           # Agent 节点、子图与编排入口
│   │   │   ├── intake.py                     # 旅行简报解析与缺失项判断
│   │   │   ├── research.py                   # 候选景点、餐饮、住宿等取证子图
│   │   │   ├── planner.py                    # 行程候选编排
│   │   │   ├── validator.py                  # 规则校验与修复指令生成
│   │   │   ├── editor.py                     # 局部调整与变更提案
│   │   │   ├── memory.py                     # 召回切片校验与待确认写入候选
│   │   │   └── graph.py                      # LangGraph StateGraph 注册
│   │   ├── api/                              # API 路由
│   │   │   ├── auth.py                        # /auth/anonymous、device_scope 与 token 签发/续期
│   │   │   ├── memories.py                    # consent、Memory CRUD、双端清除回执
│   │   │   ├── trips.py                      # 行程、版本与提案接口
│   │   │   ├── tasks.py                      # 异步任务、取消与 SSE
│   │   │   └── sessions.py                   # 会话清除与数据控制
│   │   ├── models/                           # Pydantic 领域/API 契约（不耦合 ORM）
│   │   │   ├── trip.py                       # TripBrief、TripPlan、ChangeProposal
│   │   │   ├── evidence.py                   # EvidenceItem、SourceRef
│   │   │   ├── memory.py                     # Memory、MemoryConsent、DeletionReceipt 契约
│   │   │   ├── knowledge.py                  # RagIngestDocument、RetrievedChunk、RagSearchResponse
│   │   │   └── events.py                     # 任务事件信封
│   │   ├── services/                         # 领域服务
│   │   │   ├── task_service.py               # 任务创建、幂等、事件流
│   │   │   ├── trip_service.py               # 版本、确认、撤销与锁
│   │   │   ├── budget_service.py             # 确定性预算计算
│   │   │   ├── memory_service.py             # 权威 CRUD、类别同意、TTL、召回水位与清除回执
│   │   │   ├── runtime_service.py            # APP_MODE 与 /ready 能力自检、degraded 标志
│   │   │   └── purge_service.py              # 后台物理清理与删除队列；v1 不实现导出
│   │   ├── tools/                            # 工具适配与注册
│   │   │   ├── registry.py                   # ToolRegistry 与白名单
│   │   │   ├── maps.py                       # POI、地理编码、路径规划
│   │   │   ├── weather.py                    # 天气与覆盖范围
│   │   │   ├── demo_adapters.py              # 种子 POI/路线/天气与确定性规则
│   │   │   ├── knowledge.py                  # KnowledgeProvider 端口与契约映射
│   │   │   ├── knowledge_bm25.py             # 数据库业务表 + 应用层 BM25-style 本地基线与元数据过滤
│   │   │   ├── knowledge_ragflow.py          # 可选 RAGFlow HTTP 适配器
│   │   │   └── search.py                     # 受控网页搜索（后置）
│   │   ├── policies/                         # 非模型硬约束
│   │   │   ├── validators.py                 # 时间、路线、锁定与证据校验
│   │   │   ├── guardrails.py                 # 提示词注入和输出边界
│   │   │   └── schemas.py                    # 输出 Schema 约束
│   │   ├── prompts/                          # 版本化提示词与上下文模板
│   │   │   ├── intake.md
│   │   │   ├── planner.md
│   │   │   └── editor.md
│   │   ├── repositories/                     # 数据访问与 SQLAlchemy/DB 映射
│   │   ├── config.py                         # 配置与模型/工具开关
│   │   ├── main.py                           # FastAPI 应用入口
│   │   └── worker.py                         # 同仓异步 Worker 入口
│   ├── migrations/                           # 数据库迁移
│   ├── evals/                                # 黄金集、评分器与回归脚本
│   │   ├── datasets/
│   │   ├── graders/
│   │   └── reports/
│   ├── tests/                                # 单元、契约、集成与故障注入
│   └── requirements.txt                      # Python 依赖
├── android/                                  # Android 客户端
│   ├── app/src/main/java/com/tripassistant/app/
│   │   ├── data/demo/                        # 离线演示夹具与确定性执行器
│   │   ├── data/local/StateFileStore.kt      # Keystore AES-GCM 加密整份状态
│   │   ├── data/remote/                      # OkHttp REST/SSE、DTO、契约映射
│   │   ├── domain/                           # 领域模型、预算、编辑、记忆与恢复状态机
│   │   ├── security/                         # TokenVault 与独立 Keystore aliases
│   │   └── ui/                               # AppViewModel、Compose 页面与路由
│   ├── app/src/test/                         # 客户端单元测试
│   └── build.gradle.kts                      # Gradle 构建配置
├── data/                                     # 可版本化数据资产
│   ├── kb/                                   # 受控 POI/攻略/政策、许可、时效与语料版本
│   ├── demo_seeds/                           # 无 Key 演示 POI/路线/天气，全部标记 fixture
│   ├── schemas/                              # JSON Schema / 示例契约
│   └── seeds/                                # 本地测试数据与固定评测输入
├── docs/                                     # 产品、架构、ADR 与接口文档
│   ├── prd/
│   ├── architecture/
│   ├── adr/
│   └── api/
├── infra/                                    # Docker Compose、迁移、部署脚本
├── scripts/                                  # RAG 数据导入/词项准备、评测、发布辅助脚本
├── .env.example                              # 环境变量样例，不含真实密钥
├── docker-compose.yml
└── README.md
```

## 4. 各目录的职责与禁止事项

| 目录 | 核心职责 | 不应承担 |
| --- | --- | --- |
| `backend/app/agents/` | 定义节点、条件边、循环上限、中断点与共享状态 | 不直接写 SQL、不拼接外部 URL、不包含 Android UI 逻辑 |
| `backend/app/api/` | 参数校验、鉴权/匿名会话、状态码、SSE 协议 | 不把模型调用直接塞进路由，不返回未经校验的模型文本 |
| `backend/app/models/` | 定义稳定 Pydantic 领域/API 契约、字段语义与序列化规则 | 不耦合 ORM/数据库表，不加入随模型自由变化的隐式字段 |
| `backend/app/services/` | 任务、版本、预算、确认、记忆、运行时与删除清理事务 | 不依赖模型“自报满足”来通过校验，v1 不提供导出 |
| `backend/app/agents/memory.py` 与 `services/memory_service.py` | 以 `device_scope_id` 管理权威 `preference/semantic/episodic`、授权、TTL、召回水位与删除回执 | 不接收客户端伪造 scope，不让模型直写，不把召回内容写成系统指令 |
| `backend/app/tools/knowledge*.py` | 数据库业务表 + 应用层 BM25-style 基线（当前不使用 SQLite FTS5 虚表或向量）、统一引用/时效；RAGFlow 当前可选，embedding/rerank 后续可选 | 不返回未许可/过期片段冒充实时事实，不成为无 Key 启动依赖 |
| `backend/app/worker.py` 与 `tasks/task_events` | 数据库任务租约、`attempt` fencing、`tasks.graph_state`、持久事件和任务边界恢复 | 不声称已接官方 Checkpointer 或逐节点 checkpoint 重放 |
| `backend/app/repositories/` | 封装 ORM、SQL 与事务边界 | 不把持久化字段泄漏成产品/API 契约 |
| `backend/app/tools/` | 统一工具接口、Schema、超时、重试、来源记录 | 不允许模型任意访问网络或执行写操作 |
| `backend/app/policies/` | 确定性规则、锁、预算与证据硬不变量 | 不因 LLM 判断通过而跳过规则 |
| `backend/evals/` | 固定数据、故障注入、评分器和报告 | 不把线上原始用户隐私直接复制进黄金集 |
| `android/` | TokenVault 保存 token/设备凭据密文；StateFileStore 以 Keystore AES-GCM 加密整份本地缓存；提供授权/CRUD/清除 UI、表单、进度、RAG 引用与确认 | 不保存唯一长期副本，不内置 Key，不设登录/账号页，不直接改权威库 |
| `data/kb/` | 带来源、更新时间、有效期和许可信息的受控目的地知识 | 不存放无授权抓取内容，不把静态资料当实时天气/票价/库存 |
| `data/demo_seeds/` | 无外部 Key 可运行的版本化演示数据 | 不伪装成真实实时数据，不在 Live 模式静默混入 |
| `docs/` | 产品与工程单一事实源 | 不维护互相冲突的副本 |
| `infra/` | 本地与部署环境、迁移与备份 | 不存放真实密钥或签名私钥 |

## 5. 模块调用关系

```text
Android UI
   ↓
API 路由（auth / memories / trips / tasks / sessions / ready）
   ↓
领域服务（任务、版本、预算、运行时、权威记忆与双端清除）
   ↓
LangGraph 编排
   ├── 规则或模型节点：normalize_input / load_context / plan / edit（按 APP_MODE 切换）
   ├── 取证节点：demo 种子 / 高德天气 / 应用层 BM25-style · 可选 RAGFlow
   ├── 规则节点：policies/*
   ├── 澄清中断节点：clarify（继续运行图）
   └── 领域事务：confirm / reject / expire（不调用模型、不占用 Worker）
   ↓
DB-Lease Worker/Repository → PostgreSQL（生产）/ SQLite（开发）/ tasks.graph_state / task_events / 任务租约
官方 Checkpointer（V1.1 可选演进）—当前未接入
MemoryService → device_scope_id + preference/semantic/episodic + TTL + consent
KnowledgeProvider → 数据库业务表 + 应用层 BM25-style（当前不使用 SQLite FTS5 虚表或向量）/ RAGFlow 可选 / 后续可选 embedding、rerank
Android assistant_state.enc + TokenVault → 加密缓存、草稿、恢复与凭据
   ↓
SSE 事件 → Android UI
```

关键边界：

- **模型不直接写库**；只能提出结构化状态变更，由服务层和规则层决定能否提交。
- **工具不直接改行程**；只返回带来源和状态的证据。
- **UI 不自行推断成功**；只有收到 `plan.completed` 或确认接口成功后才更新当前版本。
- **版本服务不自动应用调整**；必须先保存 `ChangeProposal`，在用户确认后以乐观锁提交新版本。
- **服务端是长期记忆权威**；模型只提候选，MemoryPolicy 校验类别同意与来源后由领域服务写库；Android 只缓存并展示服务端状态。
- **任务恢复发生在边界**；数据库租约、`attempt` fencing、`tasks.graph_state` 与持久 `task_events` 支撑同一任务重新进入 `StateGraph`；当前不依赖官方 Checkpointer，不宣称逐节点重放。
- **清除为双端协议**；服务端先逻辑撤销、推进缓存失效并给删除回执，同时删除 `tasks.graph_state` 与 `checkpoint` 兼容类别数据（不代表官方 Checkpointer 已接入）；Android 收到回执后清除 `assistant_state.enc`、TokenVault 密文与 Keystore alias，两端均完成才显示成功，物理清理进度单独展示。
- **知识库与模型解耦**；`KnowledgeProvider` 返回统一 `RagSearchResponse/RetrievedChunk`，数据库业务表 + 应用层 BM25-style、RAGFlow 与后续 embedding/rerank 均不可绕过引用和时效校验。

## 6. 最小可运行骨架

初步上线版（MVP）不需要一次性填满全部目录。建议第一版骨架只包含：

```text
travel-assistant-agent/
├── backend/
│   ├── app/
│   │   ├── agents/{graph,intake,research,planner,validator,editor,memory}.py
│   │   ├── api/{auth,memories,trips,tasks,sessions,ready}.py
│   │   ├── models/{trip,evidence,memory,knowledge,events}.py
│   │   ├── services/{task,trip,budget,memory,runtime,purge}_service.py
│   │   ├── tools/{registry,maps,weather,demo_adapters,knowledge_bm25}.py
│   │   ├── policies/{validators,guardrails,schemas}.py
│   │   ├── config.py
│   │   ├── main.py
│   │   └── worker.py
│   ├── migrations/
│   ├── evals/datasets/
│   ├── tests/
│   └── requirements.txt
├── android/...（OkHttp REST/SSE、Keystore AES-GCM 状态文件、TokenVault、授权与记忆管理页）
├── data/{kb,demo_seeds}/
├── scripts/import_rag_data.py
├── docs/
├── infra/
└── README.md
```

开发顺序应遵循“契约与无 Key Demo → 工具/规则/应用层 BM25-style → 记忆控制 → 编排 → 接口与事件 → 客户端 → 评测与上线演练”：

1. 先以 `api-v1.yaml` 校验 `device_scope_id`、token、`Memory/MemoryConsent`、`RetrievedChunk/RagSearchResponse`、`ReadyResponse`、`DeletionReceipt` 与事件信封，不另立 DTO 名。
2. 先实现数据库业务表 + 应用层 BM25-style（当前不使用 SQLite FTS5 虚表或向量）、demo 种子适配器、预算、日期、路线与证据校验，确保无 Key 可启动。
3. 再用 LangGraph `StateGraph` 串起 `normalize_input → load_context → research → plan → validate → repair → finalize`，数据库持久化 `graph_state`，由 DB-Lease Worker 以任务租约/`attempt` fencing + 持久 `task_events` + 任务边界恢复运行。
4. 再补 `/auth/anonymous`、默认 `not_asked`/类别同意、服务端权威记忆 CRUD/召回、双端清理与删除回执。
5. 再补异步任务、SSE、“提案 → 确认 → 版本提交”接口与真实 Key 适配。
6. 随后接入 Android 页面、真机恢复、记忆管理与 RAG 引用 UI。
7. 最后用 50–100 条黄金集、故障注入、性能/Token 基准、APK 与备份/回滚/灰度演练做放行。

## 7. Web 原型的历史备选（当前不执行）

以下结构仅保留为未来可能的交互验证参考。用户 2026-12-25 已明确当前只考虑 Android，因此本期不启动 Web 客户端，也不为双端维护目录。

```text
prototype-web/
├── src/
│   ├── views/               # 页面组件
│   ├── services/            # API 服务与 SSE 订阅
│   ├── types/               # 与后端 contracts 对齐的类型
│   └── router/              # 路由配置
└── package.json
```

如未来另立项目做 Web 原型，必须复用同一套后端契约，且需重新确认范围；不能反过来改变当前 Android-only 的目录与交付边界。

## 8. 初步上线版目录补充与变更记录

- 新增服务端长期记忆与用户控制职责：`device_scope_id` + token、PostgreSQL/开发 SQLite 权威表、类别同意、TTL 与清除水位；Android 以 `assistant_state.enc` 保存加密缓存与恢复状态，TokenVault 保存 token/设备凭据密文。
- 新增知识库与 RAG 职责：数据库业务表 + 应用层 BM25-style（当前不使用 SQLite FTS5 虚表或向量）、统一引用/时效模型；RAGFlow 当前可选，embedding、rerank 为后续可选适配器。
- 新增 Demo/Live 运行时与种子数据职责，确保无 Key 可走同一 LangGraph `StateGraph` 主图并清晰标识演示数据。
- 任务恢复与数据库职责统一为数据库持久化 `graph_state` + 任务租约/`attempt` fencing + 持久 `task_events` + 任务边界恢复；官方 Checkpointer 为 V1.1 可选演进。
- **修订记录（2026-12-25）**：依据用户最新范围、冻结架构/契约与后端确认实现，将目录和模块职责统一为服务端匿名作用域记忆、三类记忆与 TTL、缓存式 Android、双端清除、数据库持久化 `graph_state`/任务边界恢复及数据库业务表 + 应用层 BM25-style；未修改任何实现目录。
