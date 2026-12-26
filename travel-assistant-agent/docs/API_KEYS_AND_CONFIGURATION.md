# 旅行规划agent API Key 与运行配置

> 版本：v1.2｜日期：2026-12-26
> 原则：供应商密钥只配置在服务端；Android APK 不内置模型、地图或管理端密钥。

## 1. 运行模式

### Demo 模式

默认 `APP_MODE=demo`，不需要任何外部 Key：

- 使用本地确定性规则和演示数据；
- 不调用真实 LLM、高德或 Open-Meteo；
- 不包含知识库检索功能。

### Live 模式

在项目根目录复制 `.env.example` 为 `.env`：

```dotenv
APP_MODE=live

LLM_PROVIDER=openai_compatible
LLM_BASE_URL=https://<provider>/v1
LLM_API_KEY=<your-llm-api-key>
LLM_MODEL=<your-model-name>

MAP_PROVIDER=amap
AMAP_API_KEY=<your-amap-web-service-key>

WEATHER_PROVIDER=open_meteo
OPEN_METEO_BASE_URL=https://api.open-meteo.com/v1
```

## 2. 服务与变量

| 服务 | 环境变量 | 用途 | 是否必需 |
| --- | --- | --- | --- |
| OpenAI-compatible LLM | `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL` | 在结构化候选内做每日编排与有限修复 | Live 必需 |
| 高德地图 Web 服务 | `AMAP_API_KEY` | POI 搜索与路线计算 | Live 必需 |
| Open-Meteo | `WEATHER_PROVIDER=open_meteo`、`OPEN_METEO_BASE_URL` | 天气查询；无需 Key | Live 必需 |

关键限制：

- `LLM_TIMEOUT_SECONDS=20`
- `LLM_MAX_CALLS_PER_TASK=2`
- `LLM_MAX_OUTPUT_TOKENS=2000`
- `LLM_MAX_TOTAL_TOKENS_PER_TASK=8000`
- `MAX_TOOL_CALLS=12`
- `TOOL_CONCURRENCY=3`
- `TOOL_TIMEOUT_SECONDS=8`
- `TOOL_CACHE_TTL_SECONDS=900`

## 3. 数据库与部署

开发环境默认使用 SQLite，生产环境使用 PostgreSQL。

生产密钥包括：

- `POSTGRES_PASSWORD`
- `LLM_API_KEY`
- `AMAP_API_KEY`

密钥不得进入 Android、Git、日志、截图或文档。完整模板见
[`.env.example`](../.env.example)，生产模板见
[`deploy/production.env.example`](../deploy/production.env.example)。

## 4. Android 配置

- Debug 默认地址：`http://10.0.2.2:8000/api/v1`
- Release：构建时注入 HTTPS 服务地址
- 用户安装正式 APK 后无需配置 API Key

## 5. 健康检查

```bash
curl http://127.0.0.1:8000/api/v1/health
curl http://127.0.0.1:8000/api/v1/ready
```

- Demo：`200`、`mode=demo`、`degraded=true`
- Live 缺少必需配置：`503 PROVIDER_UNAVAILABLE`
- 运行时 Provider 调用失败：按任务显式标记降级

轮换 Key 后重启服务并重新检查 `/ready`，无需重新构建 APK。
