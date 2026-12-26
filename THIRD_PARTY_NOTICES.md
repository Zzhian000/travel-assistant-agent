# Third-Party Notices

本仓库同时包含原创代码和明确标注的第三方衍生组件。组件之间的许可彼此独立，不因放在同一仓库而改变。

## HelloAgents 第 13 章智能旅行助手

- 原项目：`datawhalechina/hello-agents`
- 源路径：`code/chapter13/helloagents-trip-planner`
- 固定提交：`8e7cfaac1449512e12d85d8bf10271bfa39a8b9e`
- 来源：https://github.com/datawhalechina/hello-agents/tree/8e7cfaac1449512e12d85d8bf10271bfa39a8b9e/code/chapter13/helloagents-trip-planner
- 许可：Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International
- 许可全文：[hello-agents-CC-BY-NC-SA-4.0.txt](travel-assistant-agent/docs/licenses/hello-agents-CC-BY-NC-SA-4.0.txt)

`travel-assistant-agent/backend/app/multi_agent.py` 中的四 Agent 角色拆分与提示词改编自该项目；协作调度结合本项目的固定状态机与工具预算约束实现，前三个研究专家并发运行。上述衍生内容按 CC BY-NC-SA 4.0 的署名、非商业和相同方式共享要求提供。当前 Android 与后端中的匿名认证、任务队列、SSE、版本化编辑、长期记忆、预算校验和部署工程属于原项目，不来自上述上游目录。

## HelloAgents Python 框架

- 包：`hello-agents==0.2.9`
- 来源：https://github.com/datawhalechina/hello-agents
- 用途：`SimpleAgent`、`HelloAgentsLLM`、`MCPTool` 与 MCP 客户端
- 许可边界：遵循其发行包及上游仓库所列许可；引入依赖不等于修改本仓库原创部分的许可。

## amap-mcp-server

- 包：`amap-mcp-server==0.1.11`
- 作者：`sugarforever`
- 来源：https://github.com/sugarforever/amap-mcp-server
- 许可：MIT
- 本地固定副本：`travel-assistant-agent/backend/app/amap_mcp_server/`
- 许可全文：[LICENSE](travel-assistant-agent/backend/app/amap_mcp_server/LICENSE)

该 MIT 副本只负责以 MCP stdio 方式提供高德地图工具，避免生产环境运行时通过 `uvx` 拉取未固定版本。

## Unsplash

景点照片通过 Unsplash Search Photos API 获取。照片仅在用户自行配置 `UNSPLASH_ACCESS_KEY` 后启用；Android 卡片展示摄影师署名，并提供带 UTM 参数的来源链接。照片版权与使用规则归 Unsplash 及其贡献者所有。
