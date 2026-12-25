# 旅游规划agent

本仓库统一管理“旅游规划agent”的产品文档、Android/FastAPI/LangGraph 源码、验收证据与可安装 APK。

## 当前状态

- **Demo 已完成**：Android 本地演示、后端、长期记忆、提案确认/版本恢复与模拟器验收均已通过。
- **当前验证**：后端 166 项全量测试、Ruff、OpenAPI 校验通过；Android 50 项单测、lint 与正式 Release 构建通过。
- **全国知识库已批准**：1,304 份文档、1,308 个 chunks；34 个省级行政区建档，32 个有本次重点资源条目；正式方案采用本地 BM25-style，不调用或部署 RAGFlow。
- **生产环境已部署并完成运维演练**：阿里云深圳 ECS 运行 PostgreSQL、独立 API/Worker、共享 Caddy HTTPS；正式地址为 `https://39.108.174.91/api/v1`，使用 Let’s Encrypt 短期 IP 证书并由 Caddy 自动续期，无需购买域名；加密备份、隔离恢复、监控与镜像回滚均已实测。
- **真实能力验收**：高德 Web 服务 POI/路线、Open-Meteo 天气和本地 BM25 已通过小流量 Live 验收；LLM 当前仍受外部账户额度或服务器连通性影响，失败时会显式标记 `degraded=true` 并回退到确定性规划器。
- **正式签名 APK 已产出**：[travel-assistant-agent-v1.0.0.apk](03-发布包/travel-assistant-agent-v1.0.0.apk)，RSA-4096，APK Signature Scheme v2/v3 已验证，默认直连上述生产地址。
- **开源仓库**：[Zzhian000/travel-assistant-agent](https://github.com/Zzhian000/travel-assistant-agent)；
  [v1.0.0 Release](https://github.com/Zzhian000/travel-assistant-agent/releases/tag/v1.0.0)
  用于分发 APK，不上架应用商店。

## 目录结构

```text
旅游规划agent/
├─ 00-rules/                  协作规则、目录与状态门槛
├─ 01-产品文档/               8个阶段文档 + 重构交付_v1.0
├─ 02-交付材料/               交接快照、技术架构图、验收报告
├─ 03-发布包/                 签名APK、SHA256、安装与使用说明
├─ travel-assistant-agent/    可构建源码：Android + FastAPI/LangGraph
├─ .work/                     本地缓存与验证证据，已忽略，不进入开源仓库
├─ AGENTS.md                  AI 协作规则入口
└─ .gitignore                 密钥、构建缓存、数据库与本地材料忽略规则
```

## 常用入口

| 要做的事 | 入口 |
| --- | --- |
| 查看规则和工作流 | [AGENTS.md](AGENTS.md)、[00-rules/](00-rules/README.md) |
| 按阶段查看产品文档 | [01-产品文档/README.md](01-产品文档/README.md) |
| 查看技术架构图 | [旅游规划agent_技术架构图.pdf](02-交付材料/旅游规划agent_技术架构图.pdf) |
| 查看最终验收证据 | [可运行Demo验收报告](02-交付材料/可运行Demo验收报告_2026-12-25.md) |
| 安装正式 APK | [03-发布包/README.md](03-发布包/README.md)、[正式版安装与使用说明](03-发布包/正式版安装与使用说明.md) |
| 查看工程说明 | [travel-assistant-agent/README.md](travel-assistant-agent/README.md) |
| 查看 API Key 与运行配置 | [API Key 与运行配置](travel-assistant-agent/docs/API_KEYS_AND_CONFIGURATION.md) |
| 查看部署、备份与回滚 | [生产部署 Runbook](travel-assistant-agent/docs/DEPLOYMENT_RUNBOOK.md) |
| 查看数据许可范围 | [DATA_LICENSES.md](DATA_LICENSES.md) |
| 查看历史停机交接 | [交接文档_2026-12-25.md](02-交付材料/交接文档_2026-12-25.md) |

## 快速体验

正式 APK 面向在线服务；历史 [Demo APK](03-发布包/旅游规划agent-demo-v1.0.0.apk) 仍可用于离线演示。正式包与 Demo 包签名不同，已安装 Demo 的设备须先卸载。

需要运行后端 Demo 时：

```powershell
cd travel-assistant-agent/backend
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

后端默认 `APP_MODE=demo`；真实供应商配置见 [API Key 与运行配置](travel-assistant-agent/docs/API_KEYS_AND_CONFIGURATION.md)，密钥不得进入 APK、文档或 Git。

## 产品边界

- 仅 Android 单端，无登录、无跨设备同步。
- 不下单、不支付、不预订，不承诺票价、天气、开放状态或交通耗时绝对准确。
- 长期记忆默认关闭，必须在明确授权后保存，可查看、编辑、删除、清空。
- Demo 中的路线、价格、开放与 RAG 种子均明确标记为演示/待核实事实。
