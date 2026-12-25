# 旅游规划 agent 生产部署、备份与回滚 Runbook

适用范围：Ubuntu 24.04、Docker Engine + Compose v2、至少 2 vCPU / 2 GiB / 40 GiB 的阿里云 ECS。
部署目录固定为 `/opt/travel-assistant-agent`，公网只开放 SSH、80 和 443；PostgreSQL、API、
Worker、8000/8001 均不对公网暴露。本文不适用于应用商店上架，只覆盖服务器与 GitHub APK 发布。

## 1. 服务器要求

- 已安装 Docker Engine 与 Docker Compose v2；
- 正式自有域名需具备 A/AAAA 记录；当前无域名发布采用静态公网 IP 与 Let’s Encrypt 短期 IP 证书；
- 阿里云安全组和系统防火墙开放 22、80、443；
- 独立部署要求 80/443 空闲；已有 Caddy/Nginx 占用时使用共存覆盖层，不得停止已有站点；
- 使用正式域名在中国大陆服务器上对外提供 Web 服务时，需由域名持有人确认 ICP 备案要求；
- 不在聊天、仓库、构建日志或 APK 中保存任何真实 Key。

2GB 机器采用当前生产 compose 的内存预算：API 640MB、Worker 384MB、PostgreSQL 384MB、
Nginx 64MB，并为操作系统与 Docker 留出余量。若用户量或日志增长，优先升级到 2 vCPU / 4 GiB。

### 1.1 当前阿里云服务器共存拓扑

2026-12-25 部署的服务器已有 `/opt/AI-Portfolio` 使用 Caddy 占用 80/443，因此生产使用：

- 正式地址：`https://39.108.174.91`（无自有域名；Caddy v2.11.9 通过 Let’s Encrypt
  `shortlived` profile 为公网 IP 签发约 7 天有效的证书并自动续期）
- 项目目录：`/opt/travel-assistant-agent`
- 共享网络：`career-evidence-agent-prod_default`
- Caddy 上游：`travel-agent-api:8000`
- 生产组合：`docker-compose.prod.yml:docker-compose.caddy.yml`

该模式不启动本项目自带的 Nginx/Certbot 服务，不占用新的宿主端口；TLS 证书由现有 Caddy
自动签发和续期。当前 Caddy 全局配置 `default_sni 39.108.174.91`，IP 站点显式使用
`issuer acme { profile shortlived }`。API、Worker、PostgreSQL 仍保持隔离，只有 API
额外接入共享反向代理网络。

## 2. 准备生产环境文件

```bash
cd /opt/travel-assistant-agent
cp deploy/production.env.example .env.production
chmod 600 .env.production
```

至少填写：

```dotenv
DOMAIN=39.108.174.91
LETSENCRYPT_EMAIL=<证书通知邮箱>
PROXY_MODE=caddy
TRAVEL_COMPOSE_FILE=docker-compose.prod.yml:docker-compose.caddy.yml
CADDY_NETWORK=career-evidence-agent-prod_default
POSTGRES_USER=travel_agent
POSTGRES_PASSWORD=<高熵且 URL-safe 的数据库密码>
POSTGRES_DB=travel_assistant
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=<模型服务地址>
LLM_API_KEY=<模型 Key>
LLM_MODEL=<模型名>
MAP_PROVIDER=amap
AMAP_API_KEY=<高德 Web 服务 Key>
WEATHER_PROVIDER=open_meteo
RAG_PROVIDER=local
RAG_ADMIN_TOKEN=<重新生成的管理 Token>
```

`RAGFLOW_*` 保持空白。`docker-compose.prod.yml` 强制 `APP_MODE=live`、
`INLINE_WORKER=false`、PostgreSQL、HTTPS 公共地址和受限 CORS。

建议用以下命令在服务器本地生成生产秘密，不要写入聊天记录：

```bash
openssl rand -base64 48 | tr -d '\n' > /etc/travel-agent/postgres-password
openssl rand -hex 32 > /etc/travel-agent/rag-admin-token
openssl rand -base64 48 | tr -d '\n' > /etc/travel-agent/backup.key
chmod 600 /etc/travel-agent/*
```

将前两个值分别填入 `.env.production` 的 `POSTGRES_PASSWORD` 和 `RAG_ADMIN_TOKEN`；
`backup.key` 仅由备份/恢复脚本读取，必须与备份文件分开保存或另行加密托管。

## 3. 启动服务与反向代理

### 3.1 独立服务器模式（80/443 空闲）

首次签发要求 80 端口当前空闲：

```bash
chmod +x deploy/*.sh deploy/lib/common.sh
deploy/bootstrap_tls.sh --env-file .env.production
docker compose --env-file .env.production -f docker-compose.prod.yml up -d --build
```

### 3.2 现有 Caddy 共存模式（当前服务器）

生产环境文件使用 `PROXY_MODE=caddy` 与
`TRAVEL_COMPOSE_FILE=docker-compose.prod.yml:docker-compose.caddy.yml`。先启动数据库、API、Worker：

```bash
cd /opt/travel-assistant-agent
docker compose \
  --env-file .env.production \
  -f docker-compose.prod.yml \
  -f docker-compose.caddy.yml \
  up -d --build
```

确认 `travel-agent-api` 已在共享网络中可解析后，再幂等安装站点块：

```bash
deploy/install_caddy_site.sh \
  --caddyfile /opt/AI-Portfolio/infra/Caddyfile \
  --container career-evidence-agent-prod-caddy-1 \
  --domain 39.108.174.91 \
  --upstream travel-agent-api:8000
```

安装脚本会先备份现有 Caddyfile、调用 `caddy validate`，失败时自动恢复；成功后才重载 Caddy。
`deploy/renew_tls.sh` 在 `PROXY_MODE=caddy` 下是明确的 no-op，因为现有 Caddy 负责续期。
`install_caddy_site.sh` 识别 IPv4 后会生成显式 `https://` 站点和 `shortlived` profile；
现有 Caddyfile 必须先在全局选项块配置 `default_sni 39.108.174.91` 以处理无 SNI 客户端。
公网 IP 必须保持静态，`TLS_WARNING_DAYS=3` 用于提前发现续期失败。

Nginx 挂载 `/etc/letsencrypt` 只读，并只把 80/443 映射到宿主机。API 容器启动时会执行
数据库迁移，Worker 在 PostgreSQL 与 API 健康后启动。

检查：

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml -f docker-compose.caddy.yml ps
curl -fsS "https://${DOMAIN}/api/v1/health"
curl -fsS "https://${DOMAIN}/api/v1/ready"
```

上线验收时 `/ready` 必须是 `status=ready`、`degraded=false`、
`capabilities.rag_ready=true`、`local_documents>=1304`。该检查只证明供应商配置与基础
服务就绪；真实地图、天气与 LLM 还需运行 `backend/scripts/remote_live_smoke.py`
验收。LLM 不可达时任务会成功回退但必须显示 `degraded=true`，不能当作模型规划成功。

## 4. 本地 BM25 数据导入与验收

生产只使用已审批的 `knowledge/national/documents.approved.jsonl`。导入应通过受控 CLI 或
管理员 API 完成，不得把 Admin Token 放进 Android 或前端。导入后至少验证：

- `local_documents=1304`，chunk 数约 1,308，且没有 `seed_demo`；
- 北京、南京、成都、杭州、滑雪、工业旅游查询均有正确来源；
- 省份/城市/类别过滤、checksum、有效期和过期 fail-closed 生效；
- LLM、高德、Open-Meteo 各进行小流量 Live 请求并记录脱敏延迟与错误码；
- Android 真机完成匿名注册、首次规划、SSE、编辑确认 v2、记忆与清除。

## 5. 自动监控与告警

复制 `deploy/alerts.example.env` 所示结构，把通用 HTTPS Webhook 地址单独保存到
`/etc/travel-agent/alert-webhook-url`，权限设为 600。没有 Webhook 时失败会写入 systemd journal
并以非零码退出。

安装定时器：

```bash
deploy/install_systemd.sh
systemctl --no-pager --full list-timers 'travel-agent-*'
journalctl -u travel-agent-monitor -n 100 --no-pager
```

监控每 5 分钟检查公开 `/health`/`/ready`、本地 RAG 文档数、TLS 剩余天数、磁盘占用、
最近加密备份年龄，以及 API/Worker/PostgreSQL/Nginx 运行状态。TLS 每日检查两次，数据库
备份每天 02:30 执行并保留 14 天。

## 6. 备份与恢复演练

每次备份使用 `pg_dump --format=custom`，经 OpenSSL AES-256 加密后落盘，并生成 SHA-256。
未提供加密密钥时脚本会拒绝执行。

```bash
deploy/backup_postgres.sh \
  --env-file .env.production \
  --key-file /etc/travel-agent/backup.key \
  --output-dir /var/backups/travel-assistant-agent
```

恢复演练永远先恢复到新的隔离数据库，不覆盖生产库：

```bash
deploy/restore_postgres.sh \
  --env-file .env.production \
  --backup /var/backups/travel-assistant-agent/travel-assistant-<timestamp>.dump.enc \
  --key-file /etc/travel-agent/backup.key \
  --target-db travel_assistant_restore_<timestamp>
```

确认迁移版本、`trips/tasks/proposals/plan_versions/memories/rag_documents` 行数和校验和正确后，
可由运维人员决定切换 `POSTGRES_DB` 或保持演练库用于验证。未经验证不得删除原库。

## 7. 回滚

### 代码回滚

1. 发布前为已验证镜像打不可变标签，例如：

```bash
docker tag travel-assistant-agent-production-api:latest \
  travel-assistant-agent-production-api:release-20261225
docker tag travel-assistant-agent-production-worker:latest \
  travel-assistant-agent-production-worker:release-20261225
```

2. 回滚时使用仓库中的回滚覆盖层切回上一已验证标签，不删除数据库 volume：

```bash
ROLLBACK_TAG=release-20261225 \
docker compose \
  --env-file .env.production \
  -f docker-compose.prod.yml \
  -f docker-compose.caddy.yml \
  -f docker-compose.rollback.yml \
  up -d --no-build api worker
```

3. 将代码与镜像恢复到上一已验证 Git tag/提交；
4. 数据库迁移采用 expand/migrate/contract，不直接执行破坏性倒序迁移；
5. 检查 `/health`、`/ready`、SSE、规划与本地 RAG；
6. 若新版本写入不兼容数据，停止写入并从最近已验证备份恢复到新数据库。

### 数据恢复

先执行恢复演练并验证，再停止 API/Worker，使用已验证的恢复数据库切换生产配置，最后重启。
任何情况下不得执行 `docker compose down -v`，该命令会删除 PostgreSQL volume。

### TLS/反向代理回滚

保留上一版证书与 Nginx 模板副本。若续期或配置错误，恢复上一版只读证书目录与模板，
执行 `docker compose ... restart nginx`，并再次验证 80→443 跳转、HSTS、SSE 和 413 响应。

## 8. 发布与清理

- GitHub 仅发布源码、文档、校验和、签名 APK 与 Release Notes；
- 绝不提交 `.env.production`、`.env`、`deploy/letsencrypt/`、`deploy/backups/`、
  `keystore.properties`、`.jks`、`.keystore`；
- 发布前执行密钥扫描、依赖/许可证核对和全量测试；
- 服务器临时 SSH 公钥和部署凭据在验收后撤销或轮换。
