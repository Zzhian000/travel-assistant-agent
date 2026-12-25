# Hello-Agents 审阅报告：面向“旅游助手 Agent”的产品文档重构与开发框架设计

> 历史说明：本文记录 2026-12-24 的开源资料审阅，仅作为设计输入，不代表当前产品范围或实现状态。

## 0. 结论摘要

- `datawhalechina/hello-agents` 本质上是“从原理到案例的系统性教程 + 配套教学代码”，不是可直接上线的旅游产品。它最适合提供“产品协议、规则兜底、评测与 Trace”的思路；其旅行助手后端含明显教学占位与未完成解析逻辑，不能作为生产底座直接复制。
- 对旅游助手最有价值的不是“四个 Agent”，而是 [Extra12 旅行助手后训练实战](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra12-旅行助手后训练实战.md#L98-L116) 提出的顺序：**先把人数、预算口径、日期、房间数、候选项与输出协议固定下来，再让模型在结构化候选里做选择**。该文第 12 章的总结进一步指出：能结构化、能规则化的交给工程，剩余需要模型判断的部分才交给 Prompt、SFT、DPO 或 Rerank（`L498-L517`）。
- 推荐 MVP 采用“**显式工作流 + 单一次受约束的规划 LLM + 确定性校验/预算引擎 + 可追溯候选数据**”。在 MVP 中不拆四个对话式 Agent，不开放真实预订/支付，不先上长期记忆、向量库、知识图谱、Reflection 循环或模型微调。
- 旅游助手的核心数据流应是：`结构化需求 → 工具取数 → 标准化候选与证据 → PlannerContext → 模型选择/编排 → 规则校验与预算重算 → 用户计划/告警 → Trace 与冻结评测`。模型只负责“在候选里选择、排序和解释”，不得成为坐标、价格、营业时间、可订库存等事实的权威来源。
- 工程架构上，借鉴第六章 LangGraph“显式状态、节点、边”和第十四章 SSE 进度，而不是照搬第十三章四个 `SimpleAgent` 串行传文本。若 MVP 状态较少，可用普通函数状态机；需要断点恢复、并行节点和未来人工确认时，再用 LangGraph。
- 许可证是硬边界：根 [LICENSE.txt](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/LICENSE.txt#L1-L10) 与 [README.md](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/README.md#L231-L233) 采用 **CC BY-NC-SA 4.0**。商业旅游产品不应直接复制正文或代码；可借鉴设计与接口后独立实现。子目录许可证并不一致，例如 `weather-mcp-server/LICENSE` 为 MIT，而共创项目 `LifePlanAgent` README 声明 MIT，与根目录及 `Co-creation-projects/README.md#L103-L105` 的 CC BY-NC-SA 声明冲突，使用前必须法务确认。

---

## 1. 审阅元数据、范围与限制

| 项 | 记录 |
| --- | --- |
| 上游仓库 | `https://github.com/datawhalechina/hello-agents` |
| 审阅 commit | `8e7cfaac1449512e12d85d8bf10271bfa39a8b9e` |
| commit tree | `01f3692a6bc2a4f82fb5e20d321b94910d60791b` |
| commit 时间 | `2026-12-16T08:31:49Z`（`Merge pull request #962`，补齐 `.env` 加载并修正第十章 ReAct 工具注册） |
| 审阅日期 | `2026-12-24` |
| 本地工作树 | 本地审阅工作树（路径已脱敏） |
| 获取方式 | 因本机连接 `github.com:443` 超时，按 coordinator 指示，用 GitHub API 确认 SHA 后，从 `codeload.github.com` 下载该精确 commit 的归档并解压。本地保留精确工作树，不重建完整 Git 历史。 |
| 归档校验 | `hello-agents-8e7cfaac.zip`，174,918,181 bytes，SHA-256：`dB96E5559383393CA2CA82F92BB24B17F310CC9B14AEEF0C01E6679C3E10770F` |
| 审阅方式 | 只读静态审阅：通读根 README、全书目录与章节结构，重点审阅核心章节、旅行案例实现、后训练复盘、评估/上下文/协议/工程文章及代表性共创案例；未安装依赖、未运行外部工具或调用业务 API。 |

本地工作树规模概览：`docs/` 约 253 个文件、16 章中英双份文档；`code/` 约 369 个配套文件；`Extra-Chapter/` 14 篇专题；`Co-creation-projects/` 约 2,070 个文件。报告中的行号均指向 commit `8e7cfaac1449512e12d85d8bf10271bfa39a8b9e` 的工作树。

---

## 2. 项目定位与整体结构

### 2.1 项目定位

根 [README.md](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/README.md#L28) 明确把项目定位为 Datawhale 社区的“系统性智能体学习教程”，目标是深入“AI Native Agent”，强调从原理、经典范式、自研框架到多智能体应用逐层实践。README 还明确提供 `code/` 全量配套代码（`L127`），并在内容导航中显式列出记忆、上下文、协议、Agentic-RL、评估、旅行助手、深度研究和赛博小镇（`L51-L73`）。

因此应把它当成**设计参考资料与教学原型库**，而不是一个已定义 SLA、权限模型、数据治理和发布流程的产品仓库。第六章也直接区分了教学脚本与生产系统的差距：框架应解决状态管理、工具调用、日志与回调可观测性，但本书仍以演示代码为主（[第六章](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter6/第六章%20框架开发实践.md#L7-L25)）。

### 2.2 全书结构

| 部分 | 章节 | 主题 | 与旅游助手的相关性 |
| --- | --- | --- | --- |
| 一、基础 | 1–3 | Agent 定义、环境与循环、发展史、LLM 基础与幻觉 | 明确 Workflow 与 Agent 的边界、旅行环境的随机性，是所有架构决策的前提 |
| 二、单体构建 | 4–7 | ReAct、Plan-and-Solve、Reflection；低代码平台；AutoGen/AgentScope/CAMEL/LangGraph；自研 SimpleAgent 与工具系统 | 提供范式和工具接口，但多数为教学实现；LangGraph 的显式图最适合受控产品流程 |
| 三、高级能力 | 8–12 | 记忆/RAG、上下文工程、MCP/A2A/ANP、Agentic-RL、评估 | 提供高阶能力地图；MVP 只取其中少量机制，避免过度工程化 |
| 四、综合案例 | 13–15 | 智能旅行助手、深度研究、赛博小镇 | 第十三章直接相关；第十四章的 TODO、SSE、检索来源与结果归档最值得裁剪复用；第十五章适合参考隔离记忆、状态锁与日志 |
| 五、项目实战 | 16 | 毕业设计与开源协作 | README 模板可参考，但测试清单仅为人工检查项，不足以作为产品开发质量门槛 |
| 社区专题 | Extra 1–14 | 面试、上下文、Dify、Skills、GUI/Web Agent、工程踩坑、自进化、旅行后训练、RL 环境 | `Extra09` 与 `Extra12` 对产品化最关键；`Extra12` 提供最具体的旅游业务协议和评估方法 |

### 2.3 代码与案例的真实边界

- 第十三章有完整 Vue 3 + FastAPI 外形、Pydantic 模型与文件结构，适合作 UI 与领域对象参考；但后端核心实现仍停留在教学状态：多个高德调用以 `TODO` 返回空值，失败时会返回伪造的“城市景点 1”和固定北京坐标。
- 第十四章工程完整度高于旅行案例，包含 TODO 规划、任务笔记、来源摘要、并发任务、SSE 事件、流式总结和最终报告持久化；但实现直接以线程并发共享 Agent 状态，没有限流、持久作业表或细粒度并发控制，应借鉴交互和状态设计，不应原样用于高并发服务。
- 第十五章展示了多 NPC 隔离记忆、JSON 持久化、并发忙状态与日志，但它服务游戏场景，复杂度与旅游 MVP 不匹配。
- `HelloAgents` 框架本体位于另一个仓库 `jjyaoao/helloagents`，本仓库主要展示调用方式和部分源码片段。依赖外部包、教程代码和版本范围会形成复现风险。

---

## 3. 能力地图与证据化判断

### 3.1 Agent 基础范式与自主性边界

**仓库内容**

- 第一章把“Workflow 的静态步骤编排”与“Agent 的目标导向自主决策”并列，并用“天气→推荐室内/室外景点”的旅行例子说明 Agent 价值（[第一章](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter1/第一章%20初识智能体.md#L545-L564)）。同章也指出旅行环境是部分可观察、随机变化的（`L160-L164`），意味着实时行情、天气、余票和价格必须由工具提供。
- 第四章完整实现三种范式：ReAct 的 `Thought → Action → Observation` 循环（`L138-L160`、`L388-L512`），Plan-and-Solve 的“先规划、后执行”（`L588-L625`），以及 Reflection 的“执行→反思→优化”（`L864-L924`）。
- ReAct 的局限被明确列出：串行 LLM 调用带来成本和延迟、提示格式脆弱、容易局部最优或原地打转（`L559-L574`）。Reflection 被定义为以成本换质量，每轮至少多两次模型调用且延迟增加（`L1203-L1227`）。
- 配套 [`code/chapter4/ReAct.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter4/ReAct.py#L26-L90)、[`Plan_and_solve.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter4/Plan_and_solve.py#L32-L113) 和 [`Reflection.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter4/Reflection.py#L7-L138) 都以最大步数/迭代数作为安全阀，但输出解析主要依赖正则和提示格式。

**旅游助手判断**

- MVP 应采用 **显式工作流承载确定性步骤，LLM 只在规划、排序和解释等真正需要语义判断的节点发挥自主性**。
- 行程生成适合 Plan-and-Solve 的“分解后再约束生成”，不适合开放式 ReAct 漫游；若需要查缺补漏，最多设置一次有边界的“校验→修复”，不做 Reflection 多轮循环。
- Default 应为只读规划。除非引入真实预订，否则 Agent 不需要自主执行写操作或支付。

### 3.2 工具调用、MCP 与 A2A/ANP

**仓库内容**

- 第七章的 [`MySimpleAgent`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter7/my_simple_agent.py#L81-L194) 展示了工具注册、文本标记 `[TOOL_CALL:...]` 解析、参数转换、最大迭代与历史记录。它是理解 Agent Loop 的好材料，但字符串 DSL 解析对参数中的逗号、括号、类型、注入文本都较脆弱。
- 第十章把 MCP、A2A、ANP 分别定义为“Agent 与工具”“Agent 与 Agent”“开放智能体网络”，并总结为小规模协作可选 A2A、大规模网络可选 ANP（[第十章](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter10/第十章%20智能体通信协议.md#L86-L110)、`L2360-L2385`）。
- `MCPTool(auto_expand=True)` 会把一个 MCP 服务展开成多个工具；第十三章实际高德服务因此向每个 Agent 暴露约 16 个工具（[第十三章](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter13/第十三章%20智能旅行助手.md#L691-L725)）。这与第九章“避免臃肿工具集、采用最小可行工具集 MVTS”的建议直接冲突（[第九章](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter9/第九章%20上下文工程.md#L67-L71)）。
- `Extra09` 的工程经验建议：高频动作原子化、中频写操作加读后写/乐观锁、万能 Shell 只作低频兜底；工具返回统一 `status/data/text/error`，连续失败触发熔断（[Extra09](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra09-Agent应用开发实践踩坑与经验分享.md#L470-L594)）。
- 低代码平台一章还总结了多平台优缺点及私有化、安全、RBAC 等差异（[第五章](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter5/第五章%20基于低代码平台的智能体搭建.md#L334)、`L708`、`L1174`），但这些是平台介绍，不构成对本项目旅游后端的实现验证。

**旅游助手判断**

- MVP 优先使用 **原生 Function Calling / JSON Schema 或服务端确定性调用**，不要把 `[TOOL_CALL:...]` 字符串协议作为产品接口。
- 工具应按领域拆成少量强约束能力：`search_poi`、`get_poi_detail`、`get_weather_forecast`、`get_route`、`search_stay`、`search_food`，每个工具只暴露必要字段。
- 地图/天气 API 直接封装成后端 Provider Adapter 比在运行时依赖 `uvx amap-mcp-server` 更可控；若确需 MCP，必须固定包版本、隔离进程、限制工具白名单、设置超时/熔断，并对返回文本做结构化解析。
- A2A/ANP 不符合旅游 MVP 的规模与需求，至少不应进入首版架构。

### 3.3 记忆、RAG 与知识库

**仓库内容**

- 第八章给出完整的记忆/RAG 能力全景（[第八章](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter8/第八章%20记忆与检索.md#L75-L120)）：
  - 四类记忆：工作、情景、语义、感知（`L310-L318`）；
  - 存储组合：SQLite + Qdrant + Neo4j，工作记忆采用内存 + TTL（`L705-L979`）；
  - 支持重要性、时间、容量三类遗忘以及短期到长期整合（`L556-L630`）；
  - 通过 `user_id` 与 `rag_namespace` 做用户/知识库隔离（[文档](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter8/第八章%20记忆与检索.md#L1689-L1728)）。
- RAG 采用 MarkItDown、Markdown 智能分块、向量索引、MQE（多查询扩展）和 HyDE，并允许按性能要求关闭高级检索（`L1183-L1200`、`L1521-L1650`）。配套代码见 [`11_Q&A_Assistant.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter8/11_Q&A_Assistant.py#L26-L139)。
- 该系统的默认全量栈较重。对旅游 MVP，更关键的是“保存用户明确约束、计划版本和必要交互痕迹”，而不是一开始搭建四类记忆与图数据库。

**旅游助手判断**

- MVP 只需：一次会话内的工作上下文、持久化的用户显式偏好/禁忌、已生成计划版本与编辑记录。偏好必须可查看、修改、删除，不要从对话中静默推断长期画像。
- 可按用户隔离保存 `party`、预算口径、节奏、兴趣、必去/避开、饮食与无障碍约束；有效期、来源和确认时间要明确。
- RAG 放在后置阶段，用于经审核的目的地攻略、门票/开放时间政策、季节性提示和内部运营 SOP；每段知识必须有 `source_url`、`updated_at`、适用范围。实时 POI、天气、路线仍应由结构化 API 提供，不应做成“静态向量知识”。
- 不建议在 MVP 引入 Qdrant + Neo4j + 四类记忆；只有当内容量、关联查询和个性化需求被数据证明后，再逐项引入。

### 3.4 规划、多智能体与上下文工程

**仓库内容**

- 第十三章所谓多智能体，是四个 `SimpleAgent` 按“景点→天气→酒店→规划”串行执行，后一个把前一个的**原始文本输出**拼进 Prompt（[第十三章](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter13/第十三章%20智能旅行助手.md#L442-L638)；实现见 [`trip_planner_agent.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/backend/app/agents/trip_planner_agent.py#L155-L279)）。它不是基于 A2A 的自治协商系统，只是角色化 Prompt 流水线。
- 第六章对框架的取舍很清楚：AutoGen/CAMEL 偏对话式涌现协作，难预测和调试；LangGraph 以状态、节点、边换取可控性、循环与人工审核节点，但样板代码更多（[第六章](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter6/第六章%20框架开发实践.md#L356-L370)、`L1272-L1286`）。
- 第十四章采用 TODO 规划、任务级检索/总结、最终汇总、NoteTool 持久化和 SSE 增量事件（[第十四章实现](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter14/helloagents-deepresearch/backend/src/agent.py#L126-L284)；[SSE 接口](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter14/helloagents-deepresearch/backend/src/main.py#L149-L170)），比第十三章更接近可控的长任务编排。
- 第九章提出 GSSC（Gather-Select-Structure-Compress）上下文流水线，按相关性和新近性在 token 预算内贪心选择信息，并用分区截断作为兜底（[第九章](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter9/第九章%20上下文工程.md#L217-L580)）。系统指令始终保留（`L309-L380`）。
- `Extra09` 进一步给出 L1 静态规则、L2 项目规则、L3 动态会话三层结构，强调“关键安全约束不能进入会被压缩的历史层”；工具长输出应截断展示并保留可回查文件（`L778-L840`、`L950-L1004`）。

**旅游助手判断**

- 旅游场景中的“景点、天气、酒店”是职责分工，不一定需要三个自治 Agent。把它们做成**并行/并行的取数节点与结构化 Tool Adapter**，再由一个规划器整合，成本更低、可测试性更高。
- 上下文应编译成显式 `PlannerContext`，至少含：硬约束、同行人、预算口径、日期/天数、候选 ID/来源/抓取时间、价格范围、天气、交通方式、输出 schema。原始工具文本不应直接作为后续模型的唯一事实输入。
- 用户硬约束（预算上限、必去/避开、无障碍/饮食禁忌）必须放在不可压缩的约束区，不因历史过长或摘要而丢失。
- 多智能体、A2A、ANP 可等出现“独立研究/供应商比价/预订执行”等真正异构任务、且单流程成为瓶颈后再评估；首版不做“为了多智能体而多智能体”。

### 3.5 评估与可观测性

**仓库内容**

- 第十二章给出 BFCL 工具调用评估、GAIA 通用任务评估、LLM Judge、Win Rate 和人工验证 UI（[第十二章](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter12/第十二章%20智能体性能评估.md#L53-L109)、`L164-L343`、`L989-L1196`）。代码配套包括 `code/chapter12/` 的 BFCL/GAIA 与 LLM Judge 示例。
- 对旅游场景最可落地的是 `Extra12`：
  - 冻结 `standard` 与 `hard` 评测集，训练/迭代不重新采样用户请求（`L120-L141`）；
  - 硬规则覆盖 JSON/Schema、日期天数、酒店/餐厅 grounding、餐次重复、硬预算、预算关系（`L181-L192`）；
  - 指标拆成 `hardpass`、`planner soft`、预算重算、预算偏好、预算关系、餐饮尺度等（`L292-L298`、`L335-L355`）；
  - 最终多候选 Rerank 示例在 500 条样本中达到 `hardpass 99.4% / planner soft 80.6% / 重算预算 soft 68.2%`（`L369-L385`）。这是该项目的特定数据与规则口径，不能当作旅游行业通用基线。
- `Extra09` 明确可观测性的核心是“调用链、返回链、决策链”能串起来；Trace 记录模型输入输出、工具参数/结果、token 用量，失败路径不能清洗，并建议同时输出 JSONL 与 HTML（`L1062-L1066`、`L1203-L1252`）。

**旅游助手判断**

- 评估应从 MVP 第一天建立，分三层：
  1. 确定性硬门槛：日期、天数、Schema、预算算术、房间/晚数、候选 ID grounding、必去/避开约束；
  2. 软体验：预算利用率、景点/餐饮重复、路线顺路程度、偏好匹配、节奏合理度；
  3. 系统指标：端到端时延、外部工具错误率、重试率、单计划 token/成本、用户编辑率与导出率。
- 每个计划保存 `trace_id`、约束哈希、候选快照 ID、模型/Prompt/规则版本，便于复现与 A/B 比较。Trace 中需脱敏同行人、联系方式和旅行偏好。
- 不要用 LLM Judge 替代可规则化检查；LLM Judge/人工抽检只负责“解释质量、偏好匹配、行程是否合理”等难以精确判定的部分。

### 3.6 工程化与部署

**仓库内容**

- 第十三章的四层分离、FastAPI + Pydantic + Vue 3、请求/响应模型、CORS、配置与健康路由可作为轻量 Web 原型骨架（[第十三章](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter13/第十三章%20智能旅行助手.md#L31-L48)、`L157-L440`；[`main.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/backend/app/api/main.py#L12-L87)）。
- 第十四章展示 SSE 增量输出、日志文件和 NoteTool 落盘；它的来源格式化会保留标题、URL 和截断正文（[`utils.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter14/helloagents-deepresearch/backend/src/utils.py#L29-L84)）。
- 第十一章给出 LoRA 合并、8-bit、vLLM/Ollama 与 FastAPI 的服务化说明（[第十一章](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter11/第十一章%20Agentic-RL.md#L2438-L2551)），但示例本身不生产级：例如返回硬编码 `confidence = 0.8`（`L2546-L2549`），不能据此建立置信度或安全判断。
- 第十章天气 MCP 有 Dockerfile、Smithery 配置和发布清单；但 Docker `HEALTHCHECK` 只是 `python -c "import sys; sys.exit(0)"`（[`Dockerfile`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter10/weather-mcp-server/Dockerfile#L27-L32)），并不能验证服务或上游依赖，且未见鉴权、限流与依赖锁定。
- 旅行样例没有自动化测试、容器编排、CI、鉴权、限流、请求追踪或持久化计划库；其 `requirements.txt` 只给宽范围版本约束，且存在大量未使用依赖。

**旅游助手判断**

- 借鉴“前后端分离 + Pydantic 契约 + 流式任务进度 + Markdown/结构化报告持久化”，但要补齐：
  - 依赖锁定与最小权限镜像；
  - 真正的存活/就绪探针；
  - API 鉴权、限流、输入大小与并发限制；
  - 外部服务 `httpx` 超时、有限重试、熔断、缓存 TTL；
  - 结构化日志/OpenTelemetry Trace、错误码与告警；
  - 自动化单测、契约测试、固定评测集和回归门禁；
  - 计划版本与事件审计的数据库持久化。

### 3.7 安全、人类确认与高风险动作

**仓库内容**

- 供应链/外部内容风险在 `Extra01` 中被点明：恶意用户或被处理的网页内容可能通过 Prompt Injection 劫持 Agent（[Extra01](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra01-参考答案.md#L1394-L1399)）。其安全原则包括最小权限、工具白名单、资源限制、HITL、真正沙箱和红队测试（`L1481-L1504`）。
- `Extra09` 强调高风险操作不能靠 LLM 临时判断是否确认，应在代码层面硬检查 `user_confirmed`，并把“不要猜测、不要越界、改动必须确认”放在不可压缩规则层（`L950-L1004`）。
- GUI/Web Agent 文章指出，预订、填表、支付等动作一旦出错会带来真实损失，必须设置人工检查点；当前 GUI Agent 成功率也不足以直接无人值守（[Extra06](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra06-GUIAgent科普与实战.md#L105-L111)、[Extra11](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra11-WebAgent科普与实战.md#L144-L155)）。
- 第九章 TerminalTool 声称用命令白名单、目录边界、超时和输出上限形成沙箱（[第九章](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter9/第九章%20上下文工程.md#L1643-L1727)）；但示例实现仍使用 `subprocess.run(..., shell=True)`（`L1740-L1752`），路径前缀/正则并不能替代容器或系统级隔离，因此只能作为教学示例。
- 第十三章旅行后端未实现用户鉴权、工具写权限分级、人工确认或 Prompt Injection 防护；前端“编辑行程”也只是一次本地修改，没有高风险动作确认模型。

**旅游助手判断**

- MVP 严格只读；不接支付、不代下单、不发消息、不写入用户外部账户。
- 后续若做“代预订”，必须引入：用户明确确认的执行计划、预览金额与对象、短期确认令牌、幂等键、二次认证、取消/撤回窗口、逐动作审计、供应商权限隔离；任何新增费用或变更都需重新确认。
- 外部网页/POI 描述/RAG 文本属于不可信数据，不得覆盖系统规则或工具权限；工具输出只能作为数据进入上下文，不能携带可执行指令。

---

## 4. 旅游场景映射表

| 旅游产品模块 | 仓库最佳参考 | 判断 | 产品化改造重点 |
| --- | --- | --- | --- |
| 需求采集 | Ch13 `TripRequest` 表单与 Pydantic（`schemas.py:9-42`、`Home.vue:39-158`） | 裁剪后借鉴 | 必须新增同行人、预算金额/币种/口径/硬软约束、房间数、节奏、必去/避开、无障碍与饮食；跨字段校验日期与天数 |
| 景点发现 | Ch13 高德 MCP 与 `Attraction` 模型 | 裁剪后借鉴 | 直接适配高德/其他 POI API；保存 `poi_id`、provider、fetched_at、source_ref；禁止伪造候选 |
| 天气与季节 | `maps_weather` + `WeatherInfo` | 裁剪后借鉴 | 只展示可用预报窗口；支持真实分区/时段天气；标明抓取时间与预报时间，不用模型“记住天气” |
| 路线与交通 | `maps_direction_*`、`RouteInfo` | 裁剪后借鉴 | 用路线矩阵/候选站点计算距离和时长；区分估算与实时交通；预算仅把工具返回值作为输入 |
| 酒店与餐饮 | Ch13 酒店/餐饮 Agent、`Hotel`/`Meal` | 裁剪后借鉴 | 候选必须来自商户搜索；显式房晚数、房间数、餐次与餐标；时段营业信息缺失时应提示而非编造 |
| 行程规划 | Ch4 Plan-and-Solve、Ch6 LangGraph、Ch14 TODO 工作流 | 可直接借鉴设计 | 用显式状态图；一次受约束规划为主；节点输出结构化对象；控制步骤和模型调用上限 |
| 预算 | Ch13 LLM 预算、Extra12 重算与 Bad Cases | 只借后训练方案，不借 Ch13 做法 | 预算由确定性引擎计算，LLM 不负责最终加总；覆盖“3 天 2 晚、3 人 2 间房、门票×人数”等边界 |
| 行程编辑/重规划 | Ch13 `Result.vue` 编辑、Extra12 偏好规则 | 裁剪后借鉴 | 编辑结果持久化并生成新版本；重算冲突、距离、开放时间与预算；保留父子版本和 diff |
| 个人记忆 | Ch8 工作/语义记忆与用户隔离 | 后置裁剪 | MVP 只存“用户显式确认”的偏好；支持撤销/遗忘、保留期和数据导出 |
| 攻略知识库 | Ch8 RAG/MQE/HyDE | 后置 | 只索引审核后的时效型内容；出处、有效期、适用范围比更强检索算法更重要 |
| 生成进度 | Ch13 模拟进度条；Ch14 真实 SSE 事件 | 只借 Ch14 | 输出真实阶段事件、耗时与失败原因；取消/重试可追踪；不得用假进度伪装完成 |
| 评估与可观测性 | Ch12 BFCL/GAIA/人工评估；Extra12 frozen eval；Extra09 Trace | 可直接借鉴设计 | 建立旅游专属 50/20 起步评测集；硬规则优先；保存候选快照、模型与规则版本 |
| 预订/支付 | Extra06/Extra11 HITL；Extra01 最小权限 | 不建议进入 MVP | 必须从产品协议、权限、确认令牌、幂等与审计重新设计，不能把规划 Agent 权限直接扩展到交易 |
| 多智能体协作 | Ch6 多框架、Ch10 A2A/ANP、Ch13 四角色 | 不建议作为 MVP 起点 | 首版按业务职责拆节点；只有出现独立长任务/供应商协作需求后再引入 |

---

## 5. 可复用代码与设计清单

> 许可证说明：下表“可直接借鉴”主要指设计、契约和测试思路，不表示可直接复制商业源码。根仓库为 CC BY-NC-SA 4.0；除能确认独立许可的文件外，商业产品应独立实现并保留来源记录。

### 5.1 可直接借鉴

| 资产/设计 | 路径与证据 | 价值 | 使用方式 |
| --- | --- | --- | --- |
| 显式规划工作流 | [Ch6 LangGraph 权衡](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter6/第六章%20框架开发实践.md#L1272-L1286)；[Ch14 工作流](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter14/helloagents-deepresearch/backend/src/agent.py#L126-L284) | 状态、步骤与错误处理可控，可审计、可中断 | 用 5–7 个显式节点重画旅游流程，不照搬复杂并发线程 |
| 产品协议优先 | [Extra12](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra12-旅行助手后训练实战.md#L98-L116) | 防止模型猜事实，降低训练与评测歧义 | 新增 `TripConstraints`、`CandidateSet`、`PlannerContext`、`TripPlan`、`Evidence` 契约 |
| 确定性预算与关系校验 | [Extra12 Bad Cases](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra12-旅行助手后训练实战.md#L417-L494) | 直接覆盖旅游最典型错账 | 实现独立预算重算器与属性测试/边界用例 |
| 冻结评测与分项指标 | [Extra12](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra12-旅行助手后训练实战.md#L120-L192)、[`L269-L385`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra12-旅行助手后训练实战.md#L269-L385) | 可量化 Prompt/模型/工具改动是否真的有效 | 建 `standard/hard` JSONL 固定集，分别报告 hardpass、soft、预算与 grounding |
| 结构化 Trace | [Extra09](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra09-Agent应用开发实践踩坑与经验分享.md#L1031-L1252) | 能把调用、结果、决策和失败路径串起来 | 采用统一事件 schema、request/trace/span ID、JSONL 与脱敏审计 |
| SSE 进度与来源归档 | [Ch14 `main.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter14/helloagents-deepresearch/backend/src/main.py#L149-L170)、[`utils.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter14/helloagents-deepresearch/backend/src/utils.py#L29-L84) | 长任务体验与来源可追溯 | 进度来自真实节点事件；来源边去重边保留引用 |
| 分层领域模型与 API 分层 | [Ch13 `schemas.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/backend/app/models/schemas.py#L9-L206)、[`main.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/backend/app/api/main.py#L12-L34) | 适合快速定义类型、请求与响应 | 重构模型后保留 Pydantic 契约与路由/Service 分层 |
| 最小权限与代码级 HITL | [Extra01](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra01-参考答案.md#L1481-L1504)、[Extra09](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra09-Agent应用开发实践踩坑与经验分享.md#L950-L1004) | 把安全边界从 Prompt 提到产品控制层 | 写操作鉴权、确认令牌、预算上限和幂等由代码强制 |

### 5.2 需裁剪后借鉴

| 资产/设计 | 路径与证据 | 裁剪建议 |
| --- | --- | --- |
| ReAct / Reflection | [Ch4](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter4/第四章%20智能体经典范式构建.md#L559-L574)、`L1203-L1227`；[`ReAct.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter4/ReAct.py#L26-L90) | 用显式步骤替代开放式循环；只保留“生成→规则校验→最多一次修复”；用原生 Function Calling，不走文本正则 |
| MemoryTool/RAGTool | [Ch8](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter8/第八章%20记忆与检索.md#L75-L120)、`L705-L979`、`L1183-L1650`；[`11_Q&A_Assistant.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter8/11_Q&A_Assistant.py#L26-L139) | MVP 仅保存显式偏好、计划版本和运行状态；RAG 作为后置的知识运营模块 |
| ContextBuilder/GSSC | [Ch9](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter9/第九章%20上下文工程.md#L217-L580) | 借鉴“候选包、预算、选择、结构化、压缩”骨架；增加来源优先级、硬约束不可压缩、证据时效与类型化字段 |
| NoteTool / 任务状态 | [Ch14 `agent.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter14/helloagents-deepresearch/backend/src/agent.py#L447-L540)；[Ch14 `notes.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter14/helloagents-deepresearch/backend/src/services/notes.py#L10-L56) | MVP 用数据库保存 plan/version/event；长任务后再借 Markdown 笔记与审计归档 |
| MCP | [Ch10](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter10/第十章%20智能体通信协议.md#L850-L887)；[`amap_service.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/backend/app/services/amap_service.py#L12-L47) | 仅保留协议与适配器思想；MVP 直接调用受控 Provider；MCP 运行需锁版本、进程隔离和工具白名单 |
| 多智能体角色 | [Ch13](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter13/第十三章%20智能旅行助手.md#L442-L638) | 转为普通并行/串行节点与结构化中间对象；只在实际职责和权限不同才拆成 Agent |
| 前端编辑/导出体验 | [`Home.vue`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/frontend/src/views/Home.vue#L251-L320)、[`Result.vue`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/frontend/src/views/Result.vue#L354-L415) | 保留表单、地图、可编辑行程与导出思路；修改必须后端重算、校验、版本化；进度改用真实事件 |
| Docker/部署骨架 | [`weather-mcp-server/Dockerfile`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter10/weather-mcp-server/Dockerfile#L1-L33)；Ch11 `L2438-L2551` | 仅借容器化思路；重写健康检查、构建锁定、非 root、最小镜像、监控、鉴权与部署配置 |

### 5.3 不建议照搬

| 内容 | 证据 | 原因 |
| --- | --- | --- |
| 第十三章四个 `SimpleAgent` 串行传原文 | [`trip_planner_agent.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/backend/app/agents/trip_planner_agent.py#L155-L326) | 串行增加时延和模型成本；中间对象没有 typed contract、引用与校验；并非真正自治协作 |
| 第十三章 `AmapService` 解析与调用 | [`amap_service.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/backend/app/services/amap_service.py#L57-L254) | POI、天气、路线、地理编码多处返回空值/空列表；不能作为实现基础 |
| 第十三章失败兜底计划 | [`trip_planner_agent.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/backend/app/agents/trip_planner_agent.py#L371-L415) | 编造“城市景点 1/2”、占位餐食和固定北京坐标，却仍可能以成功响应返回，直接违背事实 grounding |
| 第十三章模拟进度条 | [`Home.vue`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/frontend/src/views/Home.vue#L261-L277) | 每 500ms 自行从 10% 加到 90%，与真实后端状态无关，容易掩盖卡死或提前显示阶段 |
| 第十三章仅会话内编辑 | [`Result.vue`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/frontend/src/views/Result.vue#L362-L415) | 保存只写 `sessionStorage`，未重算预算/路线/约束，也未形成服务器版本 |
| 正则/文本工具调用 DSL | [`my_simple_agent.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter7/my_simple_agent.py#L130-L194)、[`trip_planner_agent.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/backend/app/agents/trip_planner_agent.py#L20-L53) | 参数转义、类型、嵌套对象、多工具并行和错误恢复都脆弱，应使用原生 function calling/JSON Schema |
| `auto_expand=True` 暴露全量工具 | [Ch13](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter13/第十三章%20智能旅行助手.md#L715-L725) | 扩大选择空间、上下文与误调用风险，违背 MVTS |
| 第十三章后端健康检查 | [`trip.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/backend/app/api/routes/trip.py#L64-L85) | 调用了不存在的 `agent.agent` 属性，静态检查即可发现；缺少上游与真实依赖检查 |
| `TerminalTool` 的 `shell=True`“沙箱” | [Ch9](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter9/第九章%20上下文工程.md#L1643-L1752) | 仅命令名和路径检查不足以抵御 Shell 元字符/参数注入；真实执行须容器、最小权限和非 root |
| 第十一章 Fake confidence 与部署示例 | [Ch11](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter11/第十一章%20Agentic-RL.md#L2507-L2551) | `confidence=0.8` 为硬编码，API 无鉴权与并发控制；只能学习权重合并/服务化概念 |
| 第二层的长期 LLM 多轮循环 | Ch4 Reflection、Ch13 多 Agent、Ch10 A2A | 在本场景没有证据表明收益足以抵消成本、时延与不可预测性；先以单流程 + 规则验证取得基线 |
| RL/SFT/DPO、自进化与 GUI 自动预订 | Ch11、Extra10、Extra12、Extra06/11 | 需要成熟协议、审计数据、冻结评测、沙箱与权限治理；在 MVP 前引入会放大错误与风险 |

---

## 6. 风险与边界

1. **许可证与权利边界**：根作品为 CC BY-NC-SA 4.0，不能默认用于商业闭源产品；子项目存在 MIT 与根许可证不一致的声明。任何直接复用前应逐文件核验版权与授权，并记录来源。
2. **“看起来能用”掩盖假实现**：第十三章导航、地图、编辑、预算展示完整，但服务层、回退和健康检查存在明显未完成或错误路径。产品评审应以可运行测试与真实数据流验收，不以页面完整度和文档描述验收。
3. **事实与幻觉**：模型容易给出不存在/不可订对象、错误坐标、旧价格与伪精确路线。Extra12 的餐饮 grounding、预算错账、酒店晚数/房间数案例证明，Prompt 只能降低而不能消灭这些问题（`L413-L494`）。
4. **业务口径不稳定**：预算“整趟/人均”、酒店“几晚/几间”、门票“是否乘人数”、餐费“每人每餐”等必须先形成产品协议，否则不同 Prompt、数据与评估版本会互相污染。这与 Extra12 “不要一上来训练”的判断一致（`L65-L95`）。
5. **时延与成本**：第十三章串行 4 个 Agent 加上多轮工具调用会累积等待；Reflection 每轮至少多两次模型调用。MVP 应并行独立取数、限制工具次数和输出 token、对低风险模板化部分减少 LLM 调用。
6. **外部数据与供应链**：`uvx amap-mcp-server` 未固定版本，天气服务依赖第三方 `wttr.in`，Docker 探针是空操作；生产环境需供应商 SLA、版本锁定、超时/重试/熔断、缓存 TTL、密钥托管与出口白名单。
7. **安全与隐私**：同行人结构、儿童/老人、住宿与饮食信息可能敏感；工具输出和网页内容是 Prompt Injection 载体。需最小权限、数据脱敏、留存期、日志访问控制、只读取数、代码级 HITL。
8. **评估过拟合**：Extra12 明确评测集签名与训练数据零重叠（`L324-L331`）；产品迭代也必须分离固定回归集、探索集与真实线上抽样，否则快速迭代容易“背题”。
9. **过度工程与框架锁定**：Ch8/Ch10/Ch11 的能力很全，但旅游 MVP 的主要错误发生在基础 schema、候选 grounding 与预算关系，而非缺少 Neo4j、A2A 或 RL。先修最靠近业务失败面的约束。

---

## 7. 旅游助手 MVP 建议

### 7.1 先定义成功标准

建议把以下指标写入 PRD 验收门槛，并在内部固定评测集上度量；前四项是硬门槛，后四项为体验/系统目标：

- 所有可见计划必须通过 JSON Schema、日期/天数一致、每天结构化、必去/避开与必须餐次校验。
- 景点/酒店/餐饮候选必须 100% 可追溯到 Provider ID 或明确标记为人工/编辑建议；坐标、价格、营业时间不得由模型凭空补全。
- 预算重算器对分项与总额的算术正确率为 100%；确定性边界用例（多人、多房、跨夜、最后一晚、票价/餐标、硬预算）全部通过单测。
- 任一工具失败不得静默生成伪事实；必须返回可解释的降级状态、缺失项和可重试入口。
- 固定集建议从 50 条 `standard` + 20 条 `hard` 起步，hard 覆盖多人/亲子/老人、严格预算、负向偏好、饮食限制、跨城、恶劣天气与必须项冲突。
- 线上 p95 时延、失败率和单计划成本先采集两周再定 SLO；MVP 初始工程上限可设为 3 个外部工具域并行、1 次规划生成、最多 1 次受限修复。
- 每个请求、工具调用、校验和版本编辑都有 `trace_id`；成功/失败路径可回放。
- MVP 计划全链路为只读操作，不允许下单、支付、发送或外部写入。

### 7.2 MVP / 后置范围

| 优先级 | 能力 |
| --- | --- |
| **MVP 必须有** | 结构化出行需求与校验；景点/天气/路线/酒店/餐饮候选获取；来源与抓取时间；单规划器生成严格 JSON；确定性行程/预算/约束校验；可编辑且有版本的行程页；基础导出；真实 SSE 阶段进度；错误降级；Trace 与固定评测集 |
| **MVP 可后置** | 多轮自然语言修改；长期偏好记忆；审核后的攻略 RAG；多来源比价；酒店实时价格/库存；地图优化算法；计划分享与协作；多语言 |
| **验证后再做** | 异步长任务队列、多候选 Rerank、受控一次修复、个性化推荐学习、多智能体研究节点、预订跳转/代预订 |
| **暂不做** | 支付与自动下单、无人值守 GUI Agent、四类记忆 + Neo4j + Qdrant、A2A/ANP、多轮 Reflection、SFT/DPO/GRPO、在线自进化 |

### 7.3 最小技术栈

| 层 | 推荐 | 说明 |
| --- | --- | --- |
| 语言/API | Python 3.12、FastAPI、Pydantic v2 | 与参考实现一致；Pydantic 作为 API、工具和模型输出同一契约 |
| 工作流 | LangGraph（4–6 个显式节点）或等价纯 Python 状态机 | 选择 LangGraph 的条件是需要 checkpoint、并行分支、人工审核节点；业务节点仍需独立可测 |
| 模型接入 | 一个 OpenAI-compatible Provider + 结构化输出/原生 Tool Calling | 抽象 `LLMClient`，锁定模型版本，记录 token/时延；不采用 `[TOOL_CALL]` 字符串协议 |
| 供应商 | 服务端 `httpx` Adapter 接高德 POI/路线/天气 API 及其他合规供应商 | MCP 仅在确需统一工具生态时作为可选适配层；不运行时自动拉取未锁版本包 |
| 数据 | MVP：SQLite 本地 + 单机持久化；部署：PostgreSQL | 表：plans、plan_versions、trip_constraints、candidate_snapshots、tool_events、eval_runs。无需先上 Redis/Qdrant/Neo4j |
| 前端 | Vue 3 + TypeScript + Vite + AMap JS API | 可借 Ch13 的表单/结果交互模式；进度消费 SSE，不再模拟百分比 |
| 可观测性 | 结构化 JSON 日志 + OpenTelemetry Trace；可选 Langfuse/Phoenix | 记录 span、工具参数/结果摘要、校验结果、模型/规则版本；敏感字段脱敏 |
| 测试/评估 | pytest、合约测试、固定 JSONL 评测集、人工抽检 UI | 规则测试与 LLM 评估分离；CI 作为硬门禁 |
| 部署 | 多阶段 Docker、非 root、Alembic、环境密钥管理 | 真实 `/health/live` 与 `/health/ready`；外部依赖超时/熔断；版本可回滚 |

### 7.4 推荐架构与关键数据流

```mermaid
flowchart LR
    U[用户表单/对话] --> C[约束解析与校验]
    C --> W[工作流编排]
    W --> P1[POI/酒店/餐饮 Adapter]
    W --> P2[天气/路线 Adapter]
    P1 --> N[候选标准化 + 证据/缓存]
    P2 --> N
    N --> CB[PlannerContext 编译器]
    CB --> L[受约束规划 LLM]
    L --> V[确定性校验器]
    CB --> R[预算/日期/关系重算器]
    R --> V
    V -->|通过| O[计划版本 + 来源/告警]
    V -->|可修复且未超限| L
    V -->|不可修复| D[明确降级/补充信息]
    O --> UI[行程页 / 编辑 / 导出]
    W --> E[SSE 进度]
    W --> T[Trace / 指标 / 评测样本]
```

**主数据契约建议**

- `TripConstraints`：`party`（成人/儿童/老人/总人数/出行类型）、日期与 `travel_days`、出发地、交通、住宿、节奏、兴趣、必去/避开、无障碍、饮食、`budget_constraint`（金额、币种、整趟/人均、硬/软、范围/档位）、自由文本补充；后端统一派生 `lodging_nights` 与 `room_count`。
- `Candidate`：`candidate_id`、类型、provider、`provider_item_id`、名称/地址/坐标/时段/价格提示、`fetched_at`、`valid_until`、`source_url`、`raw_ref`、质量与可用性标记。缺失值保持 `unknown`，不默认补 0 或模型猜测。
- `PlannerContext`：硬约束与软偏好的不可压缩区、候选集合、派生预算策略、证据/时效、输出 schema、禁止事项与降级规则。
- `TripPlan vN`：约束哈希、基础事实快照 ID、每日选择、活动时段、候选引用、预算分项（模型声明值与重算值分开）、告警、版本父子关系、模型/Prompt/规则版本。

**关键流程**

1. **happy path**：表单通过 schema 与跨字段校验；POI/天气/路线候选并行获取并标准化；`PlannerContext` 编译；模型只从候选选择并排程；规则重算预算与关系；通过后保存计划版本并返回来源。
2. **工具降级**：某一供应商超时或缺失时，状态标记 `partial`，保留其他结果与 `missing_fields`，向用户说明影响；不生成假名称、假坐标或伪精确路线。
3. **校验失败**：先运行确定性修复（日期、房间/晚数、排序、预算汇总）；需要模型参与的语义修正最多一次，且仍走同一 schema/grounding/预算规则；失败则返回可操作错误。
4. **编辑重规划**：只接收用户显式修改与受影响资源，生成 `vN+1`；必须更新路线、预算、冲突与来源；保留 diff 和原版本。
5. **未来预订**：规划结果先冻结为“待确认订单草案”；用户查看对象、金额、时间、取消条款后提交代码级确认令牌；执行器使用幂等键和最小权限完成单步动作。

### 7.5 产品文档重构建议

现有 Ch13 文档与代码已经出现漂移，例如文档请求模型含 `budget`（`L606-L636`），实际 [`TripRequest`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/backend/app/models/schemas.py#L9-L23) 无预算字段；文档强调每项费用，代码则把预算计算完全交给 LLM（`L1244-L1276`）。重构后的 PRD/技术设计应把以下内容作为单一事实源：

1. 产品目标、非目标与只读边界；
2. 用户任务与核心失败场景（多人、硬预算、日期跨夜、偏好冲突、数据缺失）；
3. 上述领域对象与字段口径；
4. 工具契约、数据来源、缓存与时效策略；
5. 工作流状态、错误码、降级与重试规则；
6. 模型职责边界与禁止事项；
7. 预算/约束校验规则、固定评测集与发布门槛；
8. Trace、隐私、权限与未来 HITL 方案；
9. 需求 → 节点 → 模型/Tool → 测试用例的追踪矩阵。

推荐代码结构：

```text
backend/app/
  api/                 # 薄路由、鉴权、错误映射、SSE
  domain/              # TripConstraints、Candidate、TripPlan 等契约
  workflow/            # 显式状态图、节点、checkpoint、重试
  tools/               # POI/weather/route 等 Provider Adapter 与缓存
  planner/             # PlannerContext、结构化输出、模型客户端
  rules/               # 预算、日期、grounding、约束校验
  repositories/        # plan/version/trace/candidate snapshot
  observability/       # trace、metrics、脱敏
  evals/               # 固定集、评分器、回归报告
```

**Definition of Done**：每个节点有 typed input/output、超时与错误码；每个事实字段有来源；预算与约束有单测；新增 Prompt 必须跑冻结回归集；线上失败可凭 `trace_id` 回放；任何新增写动作必须经过权限与确认评审。

### 7.6 推荐落地顺序

1. **M0：协议与考卷**——冻结 `TripConstraints/PlannerContext/TripPlan` schema、50+20 条固定集、预算/grounding 规则和 Trace 事件格式。
2. **M1：事实链路**——完成一个城市、POI/天气/路线三类真实工具、缓存 TTL、证据模型、降级状态；完成确定性预算引擎。
3. **M2：受控规划与 UI**——一次结构化规划、规则校验、最多一次修复；完成真实 SSE、计划页、编辑版本、导出与告警。
4. **M3：质量闭环**——跑 hard/soft 分项评测、真实用户盲评、失败画像、线上指标；只对已证明的失败类型增加工具或模型策略。
5. **M4+：按需求扩展**——最新价格/库存与预订 HITL、审核后的 RAG、显式记忆、多来源比价、多候选 Rerank；最后才评估 LoRA/DPO、多智能体与协议网络。

---

## 8. 完整来源索引

以下为本报告实际取证文件与关键位置；路径均相对于本地提交 `8e7cfaac1449512e12d85d8bf10271bfa39a8b9e` 的 `hello-agents/` 根。

| 类别 | 来源路径 | 关键证据 |
| --- | --- | --- |
| 项目定位 | [`README.md:28`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/README.md#L28) | 系统性智能体教程、AI Native Agent 定位 |
| 项目导航 | [`README.md:45-73`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/README.md#L45-L73) | 自研框架、案例、16 章内容导航 |
| 学习结构 | [`README.md:116-127`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/README.md#L116-L127) | 五部分结构、配套代码 |
| 许可证 | [`README.md:231-233`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/README.md#L231-L233)；[`LICENSE.txt:1-10`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/LICENSE.txt#L1-L10) | CC BY-NC-SA 4.0 |
| Workflow/Agent | [`docs/chapter1/第一章 初识智能体.md:545-564`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter1/第一章%20初识智能体.md#L545-L564) | 两者边界与旅游示例 |
| 环境不确定性 | [`docs/chapter1/第一章 初识智能体.md:160-164`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter1/第一章%20初识智能体.md#L160-L164) | 旅行环境的动态随机性 |
| ReAct/Reflection 局限 | [`docs/chapter4/第四章 智能体经典范式构建.md:559-574`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter4/第四章%20智能体经典范式构建.md#L559-L574)、[`L1203-L1227`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter4/第四章%20智能体经典范式构建.md#L1203-L1227) | 时延、成本、格式脆弱、循环风险 |
| 经典范式代码 | [`code/chapter4/ReAct.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter4/ReAct.py#L26-L90)；[`Plan_and_solve.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter4/Plan_and_solve.py#L32-L113)；[`Reflection.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter4/Reflection.py#L7-L138) | 教学级循环、解析与历史 |
| 平台与安全能力 | [`docs/chapter5/第五章 基于低代码平台的智能体搭建.md:334`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter5/第五章%20基于低代码平台的智能体搭建.md#L334)、[`L708`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter5/第五章%20基于低代码平台的智能体搭建.md#L708)、[`L1174`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter5/第五章%20基于低代码平台的智能体搭建.md#L1174) | 私有化、RBAC、审计 |
| 框架价值 | [`docs/chapter6/第六章 框架开发实践.md:7-25`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter6/第六章%20框架开发实践.md#L7-L25) | 状态、工具、日志与可观测性 |
| LangGraph 取舍 | [`docs/chapter6/第六章 框架开发实践.md:1272-1286`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter6/第六章%20框架开发实践.md#L1272-L1286) | 显式图可控/HITL 与样板/调试成本 |
| 自研工具协议 | [`code/chapter7/my_simple_agent.py:81-194`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter7/my_simple_agent.py#L81-L194) | 文本工具调用、解析与错误捕获 |
| 记忆/RAG 架构 | [`docs/chapter8/第八章 记忆与检索.md:75-120`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter8/第八章%20记忆与检索.md#L75-L120)、[`L310-L318`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter8/第八章%20记忆与检索.md#L310-L318)、[`L705-L979`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter8/第八章%20记忆与检索.md#L705-L979) | 类型、存储、评分、遗忘与整合 |
| RAG 与隔离 | [`docs/chapter8/第八章 记忆与检索.md:1183-L1650`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter8/第八章%20记忆与检索.md#L1183-L1650)、[`L1689-L1728`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter8/第八章%20记忆与检索.md#L1689-L1728) | 五层七步、MQE/HyDE、用户/命名空间隔离 |
| 记忆/RAG 代码 | [`code/chapter8/01_MemoryTool_Basic_Operations.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter8/01_MemoryTool_Basic_Operations.py#L19-L150)；[`05_RAGTool_Advanced_Search.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter8/05_RAGTool_Advanced_Search.py#L17-L322)；[`11_Q&A_Assistant.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter8/11_Q&A_Assistant.py#L26-L139) | API、高级检索、用户隔离案例 |
| 上下文原则 | [`docs/chapter9/第九章 上下文工程.md:58-91`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter9/第九章%20上下文工程.md#L58-L91) | 最小必要上下文、MVTS、JIT |
| GSSC | [`docs/chapter9/第九章 上下文工程.md:217-580`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter9/第九章%20上下文工程.md#L217-L580) | Gather/Select/Structure/Compress |
| TerminalTool 安全边界 | [`docs/chapter9/第九章 上下文工程.md:1643-1752`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter9/第九章%20上下文工程.md#L1643-L1752) | 白名单、路径、超时、输出限制与 `shell=True` 局限 |
| MCP/A2A/ANP | [`docs/chapter10/第十章 智能体通信协议.md:86-110`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter10/第十章%20智能体通信协议.md#L86-L110)、[`L2360-L2385`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter10/第十章%20智能体通信协议.md#L2360-L2385) | 工具/Agent/网络三种协议定位 |
| MCP 展开 | [`docs/chapter10/第十章 智能体通信协议.md:850-887`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter10/第十章%20智能体通信协议.md#L850-L887) | 自动展开与类型转换 |
| 天气 MCP 工程样例 | [`code/chapter10/weather-mcp-server/server.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter10/weather-mcp-server/server.py#L22-L88)；[`Dockerfile`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter10/weather-mcp-server/Dockerfile#L1-L33)；[`README.md`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter10/weather-mcp-server/README.md#L1-L117) | 工具实现、10s 超时、空壳健康检查 |
| RL 与部署 | [`docs/chapter11/第十一章 Agentic-RL.md:1406-L1479`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter11/第十一章%20Agentic-RL.md#L1406-L1479)、[`L2438-L2551`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter11/第十一章%20Agentic-RL.md#L2438-L2551) | 训练监控、模型合并/量化、非生产级 API |
| 评估体系 | [`docs/chapter12/第十二章 智能体性能评估.md:53-109`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter12/第十二章%20智能体性能评估.md#L53-L109)、[`L271-L341`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter12/第十二章%20智能体性能评估.md#L271-L341) | 不确定性/成本、BFCL 指标 |
| LLM Judge/人工验证 | [`code/chapter12/08_data_generation_llm_judge.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter12/08_data_generation_llm_judge.py#L43-L109)；[`human_verification_ui.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter12/data_generation/human_verification_ui.py#L17-L165) | 多维 Judge、人工评分入库 |
| 旅行架构与角色 | [`docs/chapter13/第十三章 智能旅行助手.md:19-48`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter13/第十三章%20智能旅行助手.md#L19-L48)、[`L442-L638`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter13/第十三章%20智能旅行助手.md#L442-L638) | 四层架构、四角色与串行流程 |
| 旅行 MCP | [`docs/chapter13/第十三章 智能旅行助手.md:642-823`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter13/第十三章%20智能旅行助手.md#L642-L823) | 高德工具、自动展开、共享实例 |
| 旅行数据模型 | [`code/chapter13/helloagents-trip-planner/backend/app/models/schemas.py:9-206`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/backend/app/models/schemas.py#L9-L206) | 请求/响应/POI/路线/预算字段 |
| 旅行多 Agent 实现 | [`code/chapter13/helloagents-trip-planner/backend/app/agents/trip_planner_agent.py:155-430`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/backend/app/agents/trip_planner_agent.py#L155-L430) | 串行调用、解析、回退与单例 |
| 旅行服务实现 | [`code/chapter13/helloagents-trip-planner/backend/app/services/amap_service.py:12-254`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/backend/app/services/amap_service.py#L12-L254) | MCP 调用与多处 `TODO` 空返回 |
| 旅行 API | [`code/chapter13/helloagents-trip-planner/backend/app/api/routes/trip.py:14-85`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/backend/app/api/routes/trip.py#L14-L85)；[`api/main.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/backend/app/api/main.py#L12-L87) | 路由、CORS、健康路由与错误路径 |
| 旅行前端 | [`frontend/src/views/Home.vue:251-320`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/frontend/src/views/Home.vue#L251-L320)；[`Result.vue:354-451`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner/frontend/src/views/Result.vue#L354-L451) | 模拟进度、本地编辑、地图刷新 |
| 旅行文档与代码漂移 | [`docs/chapter13/第十三章 智能旅行助手.md:606-636`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter13/第十三章%20智能旅行助手.md#L606-L636)、[`L1244-L1276`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter13/第十三章%20智能旅行助手.md#L1244-L1276) | 文档中的 budget 与 LLM 预算计算尚未对应生产规则 |
| 深度研究编排 | [`code/chapter14/helloagents-deepresearch/backend/src/agent.py:126-284`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter14/helloagents-deepresearch/backend/src/agent.py#L126-L284)、[`L447-L540`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter14/helloagents-deepresearch/backend/src/agent.py#L447-L540) | TODO、并发、SSE、NoteTool 报告持久化 |
| SSE 与来源 | [`code/chapter14/helloagents-deepresearch/backend/src/main.py:149-170`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter14/helloagents-deepresearch/backend/src/main.py#L149-L170)、[`utils.py`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter14/helloagents-deepresearch/backend/src/utils.py#L29-L84) | `text/event-stream`、来源去重/截断 |
| 缓存说明 | [`docs/chapter14/第十四章 自动化深度研究智能体.md:1622-1668`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter14/第十四章%20自动化深度研究智能体.md#L1622-L1668) | 文件缓存示例，缺少 TTL/时效治理 |
| 赛博小镇状态/日志 | [`docs/chapter15/第十五章 构建赛博小镇.md:319-480`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter15/第十五章%20构建赛博小镇.md#L319-L480)、[`L847-L988`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter15/第十五章%20构建赛博小镇.md#L847-L988) | 并发成本、批量生成、状态与日志 |
| 项目文档模板 | [`docs/chapter16/第十六章 毕业设计.md:221-320`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter16/第十六章%20毕业设计.md#L221-L320)、[`L454-L469`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/docs/chapter16/第十六章%20毕业设计.md#L454-L469) | README 模板与薄弱的人工测试清单 |
| 共创项目治理 | [`Co-creation-projects/README.md:9-60`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Co-creation-projects/README.md#L9-L60)、[`L103-L105`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Co-creation-projects/README.md#L103-L105) | 提交规范与 CC 许可证声明 |
| 生活规划案例 | [`Co-creation-projects/learner0102-LifePlanAgent/README.md:1-86`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Co-creation-projects/learner0102-LifePlanAgent/README.md#L1-L86) | 解析-规划-校验、时间规则、会话/画像持久化；仅为社区案例 |
| 安全基线 | [`Extra-Chapter/Extra01-参考答案.md:1394-1399`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra01-参考答案.md#L1394-L1399)、[`L1481-L1504`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra01-参考答案.md#L1481-L1504) | Prompt Injection、最小权限、HITL、沙箱、红队 |
| 工程踩坑 | [`Extra-Chapter/Extra09-Agent应用开发实践踩坑与经验分享.md:470-594`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra09-Agent应用开发实践踩坑与经验分享.md#L470-L594)、[`L744-L1015`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra09-Agent应用开发实践踩坑与经验分享.md#L744-L1015)、[`L1031-L1307`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra09-Agent应用开发实践踩坑与经验分享.md#L1031-L1307) | 工具设计、上下文分层、代码级确认、Trace 与方法论 |
| 旅行后训练主线 | [`Extra-Chapter/Extra12-旅行助手后训练实战.md:98-192`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra12-旅行助手后训练实战.md#L98-L192) | 产品协议、冻结评测、Prompt 边界、数据审计 |
| 旅行评估与错误 | [`Extra-Chapter/Extra12-旅行助手后训练实战.md:269-385`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra12-旅行助手后训练实战.md#L269-L385)、[`L413-L517`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra12-旅行助手后训练实战.md#L413-L517) | Replay/Rerank、DPO、PlannerSoft、预算/餐饮/酒店 Bad Cases |
| GUI/Web HITL | [`Extra-Chapter/Extra06-GUIAgent科普与实战.md:105-111`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra06-GUIAgent科普与实战.md#L105-L111)；[`Extra11-WebAgent科普与实战.md:144-155`](https://github.com/datawhalechina/hello-agents/blob/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/Extra-Chapter/Extra11-WebAgent科普与实战.md#L144-L155) | 预订/支付风险与人工检查点 |

---

## 9. 最终建议

Hello-Agents 对“旅游助手 Agent”的最大价值，是把项目从“让模型写一份漂亮行程”拉回到“先固定业务协议与验证规则，再谈 Prompt、训练和多智能体”。产品文档重构应以 `TripConstraints → Evidence/Candidate → PlannerContext → TripPlan → Validation → Version/Trace` 为主线；开发框架则应将该链路实现为显式状态图，以规则和证据为硬边界、以模型选择为软能力。第十三章可借 UI 与领域模型外形，Extra12/Extra09/第十四章负责补齐其最缺的协议、验证、Trace 与真实进度。

最重要的落地取舍是：**MVP 先做可靠、可解释、只读的规划闭环；预订、长期记忆、RAG、多智能体和模型后训练都建立在该闭环的失败数据与冻结评测之上。**
