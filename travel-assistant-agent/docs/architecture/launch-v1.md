# 旅行规划agent 上线架构

> 版本：v1.3.0｜日期：2026-12-27

> **v1.3.0 范围**：Android 固定在线后端并移除设置/记忆/底部导航；首页按空态单入口与历史三卡重构；自然语言区分出发地/目的地；PlannerAgent 输出完整行前建议与时间线详情；首次成功规划和已确认调整自动写入 `travel_preferences` 并供下一次规划召回。
> 适用端：Android（Jetpack Compose）
> 服务端：FastAPI + LangGraph + HelloAgents 4 Agent + AMap MCP + PostgreSQL

## 1. 总体架构

```text
Android
  ├─ REST API
  └─ SSE 任务事件
        │
        ▼
FastAPI API
  ├─ 匿名认证与设备作用域
  ├─ 任务、版本、提案与记忆接口
  └─ 持久事件与 SSE
        │
        ├──────────────► PostgreSQL
        │
        ▼
独立 TaskWorker
  ├─ 首次规划工作流
  ├─ 局部编辑工作流
  ├─ AttractionSearchAgent ─┐
  ├─ WeatherQueryAgent ─────┼─ 共享 amap_mcp_server（MCP stdio）
  ├─ HotelAgent ────────────┘
  ├─ PlannerAgent：受约束行程编排
  ├─ 高德 POI / 路线、Open-Meteo 备用天气
  ├─ Unsplash 景点图片（可选）
  ├─ 确定性预算与校验
  └─ OpenAI-compatible LLM（失败时确定性回退）
```

当前核心由四个旅行规划 Agent 协作完成首次规划：`AttractionSearchAgent` 搜索景点、`WeatherQueryAgent` 查询天气、`HotelAgent` 推荐酒店、`PlannerAgent` 整合前三者结果与用户约束。前三个 Agent 共享同一个本地固定版 `amap_mcp_server`；PlannerAgent 不持有工具。局部编辑仍由现有受约束工作流承担，不另算第五个 Agent。

系统保留两条固定状态机工作流：

1. 首次规划：intake → clarify → context_build → research → planner → validate → repair → budget → finalize。
2. 局部编辑：edit_intake → context_build → edit_apply → validate → repair → budget → finalize。

## 2. 工具与证据

Live 模式包含以下能力：

- HelloAgents 四 Agent：景点搜索专家、天气查询专家、酒店推荐专家、行程规划专家；
- 高德 MCP：`amap_maps_text_search`、`amap_maps_weather`、`amap_maps_search_detail` 等 16 个展开工具，服务端固定依赖 `hello-agents==0.2.9`、`fastmcp==2.14.7`、`mcp==1.30.0`；
- 高德 Web 服务与 Open-Meteo：路线计算与 Agent/MCP 不可用时的备用天气；
- OpenAI-compatible LLM：驱动工具 Agent 和 PlannerAgent，输入输出仍受 Schema、证据和调用预算约束；
- Unsplash Search Photos API：仅在服务端配置 `UNSPLASH_ACCESS_KEY` 后为已选景点返回图片 URL、缩略图、摄影师与来源链接。

预算、时间窗、锁定项、必去/避开、路线衔接、来源存在性与版本提交均由确定性代码判断。

证据类型包括地图 POI、路线、天气、预算计算和用户输入。每项证据保留来源、状态、查询时间和适用时间。项目不包含知识库或检索增强生成系统。

## 3. LLM 调用

- 景点、天气、酒店三个专家并发检索并共享高德 MCP；完成后 PlannerAgent 整合结构化结果与用户简报；
- PlannerAgent 输出的景点名称必须映射到已获得的候选证据，坐标、价格、酒店与天气事实只能来自 MCP/Provider，不能由模型凭空补齐；
- 找不到有效映射、日期不完整、必去项缺失或 JSON 无效时，回退现有受约束模型选择器；仍失败则使用确定性选择器；
- 模型不能补充候选之外的景点、价格、开放时间或路线；
- 超时、异常、坏 JSON、日期缺失、必去项缺失或约束校验失败时，回退到确定性选择器；
- 任务记录 `planner_provider`、`planner_status`、Token、延迟、错误类型与降级状态。

默认预算：

- 单次输出上限 2,000 tokens；
- 单任务总预算 24,000 tokens；
- 单任务模型调用上限默认 8 次（四个 Agent 的规划与总结调用）；
- 单任务工具调用上限默认 24 次；
- 单次请求超时 20 秒。

## 4. 局部编辑

- 用户调整先生成候选快照与 Diff；
- 当前已确认版本保持不变；
- 确认后才应用变化并创建新版本；
- 支持拒绝、撤销、恢复、412 版本冲突与 409 状态冲突；
- 锁定项必须由用户显式解锁后才能修改；
- 编辑校验不调用 LLM 做自由重排。

## 5. 长期记忆

- 匿名 `device_scope_id` 隔离设备数据；
- 默认 `not_asked`，授权后才读写；
- 类型为 preference、semantic、episodic 与任务期 working；
- 默认 TTL 为 90 / 365 / 180 天；
- 支持查看、编辑、暂停、删除、清空和双端清除；
- v1 不提供记忆导出。

## 6. 数据与恢复

- 生产权威存储：PostgreSQL；
- 开发默认：SQLite；
- Worker 使用数据库租约、attempt fencing、持久任务事件和任务边界恢复；
- 已确认行程以不可变 `plan_versions` 保存；
- SSE 使用持久事件和 `Last-Event-ID` 重放；
- API 与独立 Worker 使用同一代码镜像。

## 7. 就绪与降级

`GET /api/v1/ready` 的检查项：

- database
- migrations
- worker
- memory
- llm
- maps
- weather
- multi_agent（非阻断，展示四 Agent 是否启用）
- photos（非阻断，展示 Unsplash 是否配置）

Live 缺少必需配置时返回 `503`。运行时 LLM 或其他 Provider 失败时，任务显式标记降级，不伪造成功结果。

## 8. 安全边界

- Provider 密钥仅存在于服务端环境变量；Unsplash Access Key 不下发 APK；
- APK 不包含模型、地图、Unsplash、数据库或签名密钥；
- 日志不记录请求 URL 中的 Key、原始敏感正文或认证令牌；
- 不执行下单、支付、购票或预订；
- 不提供 AI 图片生成、行程长图导出、PDF 导出或图片分享；Unsplash 仅用于景点实拍图检索与署名展示；
- 产品只提供 Android APK，不维护 Vue/Web 端；
- 所有静态配置与动态结果均显式区分，不把演示数据冒充实时数据。
