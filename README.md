# 旅行规划agent

面向缺少旅行经验、预算有限、经常利用小长假结伴出游的大学生，提供从需求收集、景点检索、路线安排、预算估算到临时改行程的一站式旅行规划体验。

Android 应用名为 **行野**。项目包含 Android 客户端、FastAPI/LangGraph 后端、全国旅游知识库与本地部署配置。

## 下载安装

[下载 Android APK](https://github.com/Zzhian000/travel-assistant-agent/releases/download/v1.0.0/travel-assistant-agent-v1.0.0.apk) · [查看 Release 与校验值](https://github.com/Zzhian000/travel-assistant-agent/releases/tag/v1.0.0)

- 支持 Android 8.0 及以上。
- 下载 APK 后，在手机上允许浏览器或文件管理器“安装未知应用”即可安装。
- **不需要连接电脑，也不需要 PowerShell、ADB 或配置 API Key。**
- 首次启动时选择“仅本次会话”或“开启长期记忆”后即可使用。

### 两种使用方式

1. **本地演示模式（首次启动默认）**
   安装后直接可用，不依赖后端或网络，可体验行程、预算、证据、版本调整和长期记忆。

2. **在线后端模式**
   进入“设置 → 后端模式”并点击切换即可。正式 APK 已内置线上服务地址，不需要填写网址；需要手机能够访问互联网。

## 主要功能

- 输入目的地、日期、人数、预算、偏好、必去和避开的地点。
- 使用 Plan-and-Execute 生成每日行程，并在天气或用户偏好变化时局部调整。
- 展示景点距离、交通、天气、预算和知识库证据。
- 调整行程前展示 Diff，用户确认后才生成新版本，可拒绝、恢复或回退版本。
- 长期记忆默认关闭，经用户明确授权后才保存，可查看、编辑、删除和清空。
- 本地 BM25 全国旅游知识库覆盖重点景区、度假区、街区、博物馆、世界遗产和国家公园。

## 工作流程

```text
用户输入
  ↓
组装预算、日期、人数、偏好与已授权记忆
  ↓
LangGraph Agent
  ├─ 高德 POI / 路线
  ├─ Open-Meteo 天气
  ├─ 本地 BM25 全国知识库
  ├─ 预算计算
  └─ OpenAI-compatible LLM（不可用时显式降级）
  ↓
路线、预算、证据与约束校验
  ↓
输出可调整、可恢复的版本化行程
```

## 产品边界

- 不提供下单、支付、购票或酒店预订。
- 天气、开放时间、票价和交通耗时以实际来源及官方信息为准，不承诺永久准确。
- 在线模型服务暂时不可用时，会显示降级状态并使用确定性规划器；不会把回退结果伪装成模型输出。
- 不要求登录；匿名设备数据不会跨设备同步，卸载或清除数据后无法恢复。

## 开发者入口

源码入口：[travel-assistant-agent/](travel-assistant-agent/README.md)

| 内容 | 位置 |
| --- | --- |
| 产品文档（1–8 阶段） | [01-产品文档/](01-产品文档/README.md) |
| Android 客户端 | [travel-assistant-agent/android/](travel-assistant-agent/android/README.md) |
| FastAPI / LangGraph 后端 | [travel-assistant-agent/backend/](travel-assistant-agent/backend/README.md) |
| 全国旅游知识库 | [travel-assistant-agent/knowledge/national/](travel-assistant-agent/knowledge/national/README.md) |
| API Key 与运行配置 | [API_KEYS_AND_CONFIGURATION.md](travel-assistant-agent/docs/API_KEYS_AND_CONFIGURATION.md) |
| 部署、备份与回滚 | [DEPLOYMENT_RUNBOOK.md](travel-assistant-agent/docs/DEPLOYMENT_RUNBOOK.md) |
| API 合同 | [api-v1.yaml](travel-assistant-agent/docs/contracts/api-v1.yaml) |
| 隐私说明 | [PRIVACY.md](travel-assistant-agent/docs/PRIVACY.md) |

## 开源许可

项目原创源码采用 MIT License，原创产品文档采用 CC BY 4.0。第三方依赖、公开名录、UNESCO 数据与知识库许可边界见
[DATA_LICENSES.md](DATA_LICENSES.md)。安全问题请阅读 [SECURITY.md](SECURITY.md)。
