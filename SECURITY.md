# 安全与凭据

- 不要在 Issue、Pull Request、日志、截图或提交中发布 API Key、数据库密码、Android
  Keystore、TLS 私钥或服务器访问凭据。
- Android APK 只包含生产 HTTPS 服务地址，不包含模型、地图、RAG 管理或数据库密钥。
- 发现疑似凭据泄露时，应立即在对应供应商轮换，并删除包含秘密的版本或附件。
- 本地 `.env`、`.env.production`、`*.jks`、`*.keystore`、数据库、备份、原始构建缓存和
  服务器密钥均在 `.gitignore` 中排除。
- 生产健康状态由 GitHub Actions 定时只读探测；详细备份、恢复和回滚流程见
  [`docs/DEPLOYMENT_RUNBOOK.md`](travel-assistant-agent/docs/DEPLOYMENT_RUNBOOK.md)。
