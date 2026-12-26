# 代码与文档许可范围

## 软件代码

`travel-assistant-agent/` 下的原创后端、Android 客户端、脚本和测试采用根目录
[`LICENSE`](LICENSE) 中的 **MIT License**。

以下第三方衍生部分不适用 MIT：`backend/app/multi_agent.py` 中的四 Agent 角色与提示词改编自 `datawhalechina/hello-agents` 第 13 章，遵循 **CC BY-NC-SA 4.0**；协作调度由本项目在上述许可下改造为前三个研究专家并发执行。`backend/app/amap_mcp_server/` 是 `sugarforever/amap-mcp-server` 的 MIT 固定副本。完整署名与范围见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 产品与技术文档

`01-产品文档/` 及仓库内原创 Markdown 说明采用 **CC BY 4.0**。引用到的第三方名称、
事实和材料仍归原权利人。

## 第三方内容

本项目运行依赖的 Python、Android、Gradle 与其他第三方组件遵循各自许可证。
应用从高德、Open-Meteo 获取的地图、路线与天气数据，以及配置 Key 后通过 Unsplash API 获取的图片 URL，不随源码或 APK 再分发，使用时仍需遵守对应服务条款。Unsplash 图片在 APK 中展示摄影师署名与带 UTM 的来源链接。

## 不包含的内容

本仓库不包含真实 LLM、高德、Unsplash、数据库、备份或 TLS 密钥，不包含用户旅行记录、
长期记忆正文、生产数据库或服务器备份。
