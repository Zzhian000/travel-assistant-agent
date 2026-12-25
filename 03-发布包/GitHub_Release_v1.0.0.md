# 旅游规划agent v1.0.0

面向预算有限、缺少旅行经验的大学生的 Android 旅行规划 Agent。公开源码、产品文档与签名 APK
均通过 GitHub 发布，不上架应用商店。

## 下载与校验

- APK：`travel-assistant-agent-v1.0.0.apk`
- SHA-256：`55d53c2d7342dccabe2812780de76f232c24f7d32b9524a48186950d6cc64f17`
- 包名：`com.tripassistant.app`
- 最低系统：Android 8.0（API 26）
- 正式服务：`https://39.108.174.91/api/v1`（Let’s Encrypt 短期 IP 证书，Caddy 自动续期）
- 签名：RSA-4096，APK Signature Scheme v2/v3

## 本版能力

- Android Jetpack Compose 客户端：结构化需求、任务进度、SSE、行程/预算/证据、版本化调整、
  长期记忆授权与清除、设置与后端连接诊断。
- FastAPI + LangGraph 后端：Plan-and-Execute 表单规划框架、局部 ReAct 调整、有限修复与
  可恢复任务状态。
- 本地 BM25-style 全国旅游知识库：1,304 份获批文档、1,308 个 chunks；不依赖 RAGFlow。
- 高德 Web 服务 POI/路线与 Open-Meteo 天气适配；无 Key 时仍可运行本地 Demo。
- PostgreSQL、独立 Worker、共享 Caddy、加密备份、隔离恢复、监控与镜像回滚已部署演练。

## 验收摘要

- 后端：166 项测试通过，Ruff 与 OpenAPI 契约校验通过。
- Android：50 项单元测试、lint、Release 构建、v2/v3 签名与模拟器验收通过。
- 生产小流量：PostgreSQL、Worker、高德 POI/路线、Open-Meteo、本地 BM25、匿名认证与
  会话清除均通过。
- 全新安装：正式 APK 默认直连生产 IP，后端诊断显示在线且无 TLS/崩溃日志。

## 已知限制

- 当前配置的 LLM 外部端点从服务器访问超时。任务会成功回退到确定性规划器，并在 API/UI 中
  显示降级；不会把回退结果伪装成模型输出。高德、天气与本地知识库证据仍正常返回。
- 当前无需购买域名；正式地址绑定静态公网 IP，IP 变化或短期证书续期失败会导致连接不可用。
- 不提供登录、跨设备同步、预订、支付、票务库存、多人实时协同或 A2A。
- 匿名设备凭据随卸载、清数据、换机或设备丢失不可恢复；长期记忆默认关闭，需明确授权。

## 数据与许可

源码与项目原创内容采用 MIT 许可；第三方资料、官方公开名录与 UNESCO 数据的许可和署名边界见
仓库根目录 `DATA_LICENSES.md`。不要在 Issue 中提交真实密钥、旅行记录或设备令牌。
