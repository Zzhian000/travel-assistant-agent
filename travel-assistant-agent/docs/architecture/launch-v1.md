# 旅行规划agent 上线架构

> 版本：v1.2｜日期：2026-12-26
> 适用端：Android（Jetpack Compose）
> 服务端：FastAPI + LangGraph + PostgreSQL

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
  ├─ 高德 POI / 路线
  ├─ Open-Meteo 天气
  ├─ 确定性预算与校验
  └─ OpenAI-compatible LLM
```

系统只有一个旅行规划 Agent，内部是两条固定状态机工作流：

1. 首次规划：intake → clarify → context_build → research → planner → validate → repair → budget → finalize。
2. 局部编辑：edit_intake → context_build → edit_apply → validate → repair → budget → finalize。

## 2. 工具与证据

Live 模式包含三类外部能力：

- 高德 Web 服务：POI、坐标与路线；
- Open-Meteo：天气；
- OpenAI-compatible LLM：在结构化候选内做有限的每日编排。

预算、时间窗、锁定项、必去/避开、路线衔接、来源存在性与版本提交均由确定性代码判断。

证据类型包括地图 POI、路线、天气、预算计算和用户输入。每项证据保留来源、状态、查询时间和适用时间。项目不包含知识库或检索增强生成系统。

## 3. LLM 调用

- LLM 只在首次规划中执行候选选择；
- 输入为旅行简报、日期和结构化 POI 候选；
- 输出必须为 JSON，只能引用候选 `evidence_id`；
- 模型不能补充候选之外的景点、价格、开放时间或路线；
- 超时、异常、坏 JSON、日期缺失、必去项缺失或约束校验失败时，回退到确定性选择器；
- 任务记录 `planner_provider`、`planner_status`、Token、延迟、错误类型与降级状态。

默认预算：

- 单次输出 2,000 tokens；
- 单任务总预算 8,000 tokens；
- 单任务模型调用上限 2 次；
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

Live 缺少必需配置时返回 `503`。运行时 LLM 或其他 Provider 失败时，任务显式标记降级，不伪造成功结果。

## 8. 安全边界

- Provider 密钥仅存在于服务端环境变量；
- APK 不包含模型、地图、数据库或签名密钥；
- 日志不记录请求 URL 中的 Key、原始敏感正文或认证令牌；
- 不执行下单、支付、购票或预订；
- 不提供图片生成、行程长图导出、PDF 导出或图片分享；
- 所有静态配置与动态结果均显式区分，不把演示数据冒充实时数据。
