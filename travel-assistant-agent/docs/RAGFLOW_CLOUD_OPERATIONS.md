# RAGFlow 云端全国知识库接入与运维

> 版本：v1.0｜日期：2026-12-25  
> 适用：RAGFlow Cloud HTTP API 1.0 / 1.1，不要求本地部署 RAGFlow。  
> 凭据边界：`RAGFLOW_API_KEY` 只放在服务端 `.env` 或部署密钥管理中，由用户手工填写；不得进入 APK、文档、日志或 Git。

## 1. 云端处理链路

全国重点旅游资源知识库采用以下链路：

```text
受控官方资源清单（JSONL/Markdown）
  → RAGFlow Cloud Dataset
  → 上传文档（Markdown）
  → 触发内置解析/切块
  → RAGFlow 执行向量化与索引构建
  → 轮询解析进度直到 DONE
  → 回写并逐字段读回验证来源/版本/有效期元数据
  → 标记 approved
  → /api/v1/retrieval 检索验证
  → 后端 /api/v1/rag/search 对外提供受控引用
```

- RAGFlow 负责文档解析、切块、向量化、索引和混合检索。
- 本项目负责语料来源、许可证、有效期、审核状态、版本映射、提示注入隔离、结果校验与降级。
- 本地数据库业务表 + BM25-style 继续作为明确降级的备选，不冒充 RAGFlow 检索结果。
- 实时天气、票价、库存、临时闭园不进入静态 RAG；实时工具单独返回时效证据。

## 2. 完成前需要手工填入的云端配置

在 `travel-assistant-agent/.env` 中配置：

```dotenv
APP_MODE=live
RAG_PROVIDER=ragflow
RAGFLOW_BASE_URL=https://<RAGFlow云端地址>
RAGFLOW_API_KEY=<手工填写RAGFlow API Key>
RAGFLOW_DATASET_ID=<创建数据集后填写>
RAGFLOW_TIMEOUT_SECONDS=60
```

如果使用 RAGFlow Console 的 Assistant 模式，可用 `RAGFLOW_ASSISTANT_ID` 替代 `RAGFLOW_DATASET_ID`；批量上传和元数据回写仍建议显式配置数据集 ID。

云端必须已经具备：

1. 可调用的 RAGFlow HTTP API；
2. 已完成模型供应商/API Key 配置的 embedding model；
3. 当前账号可创建或管理 Dataset；
4. 目标版本支持 `/api/v1/datasets/{dataset_id}/chunks` 内置切块接口。

RAGFlow API Key 不等于 embedding model 的供应商 Key；向量模型通常需要在 RAGFlow Cloud 控制台先完成配置。

## 3. 脚本命令

以下命令均从 `travel-assistant-agent/backend` 执行。

### 3.1 构建并人工复核全国知识库

全国重点版当前由 1,304 份结构化文档组成，输出到 `../knowledge/national/`：

```powershell
python scripts/build_national_kb.py build
python scripts/build_national_kb.py validate
```

首次构建得到 `documents.draft.jsonl`，全部文档保持 `review_status=draft`。人工检查
`review-index.csv` 与来源材料后，由项目负责人显式审批：

```powershell
python scripts/build_national_kb.py approve `
  --confirm `
  --reviewer "<项目负责人>"
```

只有该命令生成 `documents.approved.jsonl` 后，才能进入 RAGFlow 入库步骤。入库脚本会拒绝
`draft` 文档、缺少 `reviewer/reviewed_at` 的文档以及校验和不一致的文档。

### 3.2 配置体检

不读取真实密钥内容的配置检查：

```powershell
python scripts/ragflow_cloud_bootstrap.py doctor --dry-run
```

填入凭据后执行云端连通性 probe：

```powershell
python scripts/ragflow_cloud_bootstrap.py doctor
```

### 3.3 创建 Dataset

推荐先在 RAGFlow Cloud 控制台确认可用的 embedding model 名称。API 1.1 示例：

```powershell
python scripts/ragflow_cloud_bootstrap.py create-dataset `
  --name "全国重点旅游资源知识库" `
  --embedding-model "<云端可用的embedding model>" `
  --parser-id general `
  --parse-type 1 `
  --language Chinese `
  --parser-config '{"chunk_token_num":768}'
```

脚本返回的 `dataset_id` 写入 `RAGFLOW_DATASET_ID`。
`--embedding-model` 必须使用控制台实际返回的 `model_name@model_factory` 格式；
不要把 API Key 或供应商 Key 填进该参数。

如果云端仍为旧版 API，改用：

```powershell
python scripts/ragflow_cloud_bootstrap.py create-dataset `
  --name "全国重点旅游资源知识库" `
  --embedding-model "<云端可用的embedding model>" `
  --api-style legacy `
  --chunk-method naive
```

不同 RAGFlow 版本支持的 `parser_id` / `chunk_method` 值不同；以云端版本控制台显示的解析方法为准，不盲目照抄。

### 3.4 批量入库

先校验已审批 manifest，不访问云端、不需要 API Key：

```powershell
python scripts/ragflow_cloud_bootstrap.py ingest `
  --input ..\knowledge\national\documents.approved.jsonl `
  --dry-run
```

实际入库：

```powershell
python scripts/ragflow_cloud_bootstrap.py ingest `
  --input ..\knowledge\national\documents.approved.jsonl `
  --dataset-id "<RAGFLOW_DATASET_ID>" `
  --batch-size 20 `
  --state-file .\data\ragflow-ingest-state.json
```

执行过程：

1. 每批最多上传 20 个 Markdown 文档；
2. 写入 `staging` 元数据并读回验证；
3. 调用 `/chunks` 触发解析、切块、向量化与建索引；
4. 逐个轮询文档状态，要求最终 `run=DONE` 或 `progress=1/100`；
5. 对每篇文档写回 `approved` 元数据并逐字段读回；
6. 每批完成后原子更新 state 文件；仅当 dataset、manifest version 与 checksum 都一致时，
   中断后重跑才会跳过已成功文档。

默认单批等待超时 900 秒。网络较慢时可增大 `--timeout`；不要把超时误当作解析成功。

### 3.5 检索验证

```powershell
python scripts/ragflow_cloud_bootstrap.py verify-search `
  --query "南京有哪些国家一级博物馆" `
  --dataset-id "<RAGFLOW_DATASET_ID>" `
  --top-k 5
```

命令同时执行 readiness probe 和真实检索，只输出文档标题、来源、分数与时效，不输出 API Key 或 RAGFlow 原始响应。
只有 probe 健康且至少返回 1 条通过治理校验的结果时，命令才返回成功。

若运行的 RAGFlow 1.1 版本在检索 chunk 中不返回 `document_metadata`，后端会按返回的
`document_id` 回读文档的 `meta_fields`，再校验来源、版本、审批状态和有效期；缺少可验证
元数据的结果不会补造后放行。

## 4. Manifest 最低字段

每条 JSONL 文档至少包含：

- `document_id`、`title`、`content_text`、`source_uri`；
- `source_ids`、`freshness=static_reference`；
- `source_class`、`authority`、`license`、`publisher`；
- `manifest_version`、`document_version`、`checksum`；
- `retrieved_at`、`valid_from`、`valid_until`；
- `region_codes`、`city_codes`、`categories`、`entity_ids`。
- `review_status=approved`、`reviewer`、`reviewed_at` 为上传前的内容审批门禁。

云端 `review_status/status` 不直接信任输入文件：入库脚本先写 `staging`，解析成功且元数据读回一致后才写云端 `approved`。本地上传清单仍必须是人工审批后的 `approved` 文档。

## 5. 失败处理

| 情况 | 系统行为 |
| --- | --- |
| API Key/Base URL 缺失 | 已审批清单的 `--dry-run` 可继续；真实调用明确失败，不发起请求 |
| 文档解析失败 `run=FAIL` | 立即停止该批次并补偿为 retired/delete，抛出 `ragflow_parse_failed:<doc>` |
| 解析超时 | 批次失败并补偿，不写 approved |
| 上传数量与文档数不一致 | 不解析，直接失败 |
| 元数据写回/读回不一致 | 不批准，整批补偿 |
| 中途进程退出 | 已完成的 state 保留；dataset/manifest version/checksum 均一致时跳过，否则重新处理 |
| HTTP 429/5xx 或网络中断 | 命令以非零码和脱敏错误退出，不输出 traceback/响应体；稍后重跑同一命令从 state 续跑 |
| RAGFlow 不可用 | 上层检索按配置显式降级到本地或返回 `503 RAG_UNAVAILABLE`，不伪造结果 |

## 6. 安全要求

- `RAGFLOW_API_KEY` 仅手工写入 `.env` 或云端密钥管理；不要发给 Android。
- 不记录 Authorization Header、完整 API Key、原始 RAGFlow 响应或用户长期记忆正文。
- 只上传经过审核的全国官方/开放许可语料，不上传模型生成内容、未审核用户输入或实时票务响应。
- 文档更新使用新版本并先审批后替换；下线文档必须回写 `retired` 并验证读回，失败时删除远端副本。
- 上线前实际执行一次 `doctor`、完整入库、`verify-search`、版本更新与下线演练，并保存脱敏结果。

## 7. API 参考

- RAGFlow 1.1 HTTP API：<https://ragflow.io/docs/http_api_reference>
- 关键端点：`POST /api/v1/datasets`、`POST /api/v1/datasets/{dataset_id}/documents`、`POST /api/v1/datasets/{dataset_id}/chunks`、`GET /api/v1/datasets/{dataset_id}/documents`、`POST /api/v1/datasets/{dataset_id}/metadata/update`、`POST /api/v1/retrieval`。
