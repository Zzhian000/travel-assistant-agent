# 旅行规划agent

面向缺少旅行经验、预算有限、经常利用小长假结伴出游的大学生，提供从需求收集、地点与路线安排、预算估算到临时改行程的一站式旅行规划体验。

Android 应用名为 **行野**。项目包含 Android 客户端、FastAPI/LangGraph 后端与本地部署配置；在线规划采用 4 个 HelloAgents 旅行专家，前三个通过共享的高德 MCP Server 检索景点、天气和酒店信息。

## 下载安装

当前公开稳定版本为 [v1.3.0](https://github.com/Zzhian000/travel-assistant-agent/releases/tag/v1.3.0)，重构首页、行程库、自然语言解析和四 Agent 长回答输出；正式下载链接与校验值以该 Release 为准。

- 支持 Android 8.0 及以上。
- 后续版本沿用同一包名与签名证书，可直接覆盖升级。
- 下载 APK 后，在手机上允许浏览器或文件管理器“安装未知应用”即可安装。
- **不需要连接电脑，也不需要 PowerShell、ADB 或配置 API Key。**
- 首次启动直接进入“首页”，不需要选择运行模式或记忆授权。

### 首页与使用方式

1. 首次打开且没有行程时，首页只显示“请开始您的旅行”。
2. 完成一次规划后，首页显示“最近行程安排”“继续安排行程”“行程安排库”。
3. 应用固定使用在线后端，已内置正式服务地址；不提供本地演示、设置页、记忆管理页或底部导航。

## 主要功能

- 输入目的地、日期、人数、预算、偏好、必去和避开的地点。
- 4 个 Agent 分别搜索景点、查询天气、推荐酒店并编排每日行程；Agent/MCP不可用时自动回退现有受约束规划链路。
- 自然语言能区分“从湛江出发去北京”中的出发地与目的地，不再把偏好词当作高德景点关键词。
- 输出包含行前策略、往返交通、每天多个真实景点、餐食、住宿、天气、预算和预约提醒，并按时间线排版。
- 从 Unsplash 获取景点照片并展示摄影师署名；未配置 `UNSPLASH_ACCESS_KEY` 时保持纯文字行程，不阻断规划。
- 在天气或用户偏好变化时局部调整，确认前不修改已确认版本。
- 展示景点距离、交通、天气、预算和来源证据。
- 调整行程前展示 Diff，用户确认后才生成新版本，可拒绝、恢复或回退版本。
- 长期记忆默认自动开启，系统从对话与旅行简报中提炼稳定偏好，并在下一趟规划中自动沿用。

## 工作流程

```text
用户输入
  ↓
组装预算、日期、人数、偏好与已授权记忆
  ↓
LangGraph 固定状态机
  ├─ AttractionSearchAgent ─┐
  ├─ WeatherQueryAgent ─────┼─ 共享高德 MCP Server
  ├─ HotelAgent ────────────┘
  ├─ PlannerAgent（整合景点、天气、酒店与用户约束）
  ├─ 高德路线、Open-Meteo 备用天气、确定性预算
  ├─ Unsplash 景点图片（可选）
  └─ 确定性校验与有限修复（Agent/MCP失败时自动回退）
  ↓
路线、预算、证据与约束校验
  ↓
输出可调整、可恢复的版本化行程
```

## 产品边界

- 不提供下单、支付、购票或酒店预订。
- 不提供 AI 图片生成，也不提供行程长图、海报、PDF 或相册导出；Unsplash 仅提供景点实拍图检索。
- 不提供网页端；产品和安装交付始终是 Android APK。
- 天气、开放时间、票价和交通耗时以实际来源及官方信息为准，不承诺永久准确。
- 在线模型服务暂时不可用时，会显示降级状态并使用增强的结构化方案；不会把回退结果伪装成完整 AI 长回答。
- 不要求登录；匿名设备数据不会跨设备同步，卸载或清除数据后无法恢复。

## 开发者入口

源码入口：[travel-assistant-agent/](travel-assistant-agent/README.md)

| 内容 | 位置 |
| --- | --- |
| 产品文档（1–8 阶段） | [01-产品文档/](01-产品文档/README.md) |
| Android 客户端 | [travel-assistant-agent/android/](travel-assistant-agent/android/README.md) |
| FastAPI / LangGraph 后端 | [travel-assistant-agent/backend/](travel-assistant-agent/backend/README.md) |
| API Key 与运行配置 | [API_KEYS_AND_CONFIGURATION.md](travel-assistant-agent/docs/API_KEYS_AND_CONFIGURATION.md) |
| 部署、备份与回滚 | [DEPLOYMENT_RUNBOOK.md](travel-assistant-agent/docs/DEPLOYMENT_RUNBOOK.md) |
| API 合同 | [api-v1.yaml](travel-assistant-agent/docs/contracts/api-v1.yaml) |
| 隐私说明 | [PRIVACY.md](travel-assistant-agent/docs/PRIVACY.md) |

## 开源许可

项目原创源码采用 MIT License，原创产品文档采用 CC BY 4.0。4 Agent 角色与提示词改编自 HelloAgents 第 13 章，对应部分遵循 `CC BY-NC-SA 4.0`；高德 MCP Server 固定副本为 MIT。详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 与 [DATA_LICENSES.md](DATA_LICENSES.md)。安全问题请阅读 [SECURITY.md](SECURITY.md)。
