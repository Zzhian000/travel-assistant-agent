# 旅游助手 Agent 后端上线前独立 QA 报告

> 日期：2026-12-25（Asia/Shanghai）  
> 执行窗口：约 07:00–07:35  
> 角色：独立架构 QA（只读产品代码，不修复缺陷）  
> 结论：**不建议上线（NO-GO）**。自动化门禁全绿，但独立对抗验证发现 **6 项 P1、3 项 P2**，涉及默认数据库写入、过期凭据删除、编辑状态机锁死、单条记忆删除残留、记忆配额阻断规划、模型用量记账及契约一致性。

## 1. 范围、约束与环境

- 工程根目录：`D:\01_ai产品经理\00_作品集\旅游规划agent\travel-assistant-agent`。
- 审阅材料：`docs/architecture/`、`docs/contracts/`、`backend/README.md`、关键 FastAPI/Worker/Graph/Memory/RAG/Provider 实现、测试与部署配置。
- 指定临时证据目录：`D:\Codex_file\旅游规划agent-架构调研\tmp\independent-qa\`；首次导入副作用见 1.1。
- 仓库内仅新增本报告；未修改 `backend/`、`android/`、`migrations/`、`infra/` 或既有 `docs/`。
- 未停止或连接现有 `uvicorn`，未接触 `emulator-5554`，未调用真实 LLM、高德、Open-Meteo、RAGFlow 或其他外部 API，未读取/索取真实 Key。Provider 失败探针只使用 `.invalid` 域名和进程内假响应。
- 运行环境：
  - Windows 11，OS `10.0.26200`
  - Python `3.12.7`（`D:\ANACONDA\python.exe`）
  - FastAPI `0.168.4`、Pydantic `2.12.5`、SQLAlchemy `2.0.34`、httpx `0.27.0`、Uvicorn `0.58.0`
  - 默认测试模式：`demo`、`deterministic_local`、`local_demo`、`local`，无外部 Key。
- 工程目录不是 Git 仓库（无 `.git`），无法给出 commit SHA。代码快照和契约 SHA-256 见 `snapshot-sha256.log`；契约 `api-v1.yaml` 的 SHA-256 为 `e8841b8e8112d78cdcc3d678e8ffbe1bfad7accb28fda0433416094ba8c81ce4`。
- QA 期间观察到其他并行 worker 更新 Android 验收产物、文档和 live 数据；执行窗口内未观察到核心 `backend/app/*.py` 修改。本报告按 07:17–07:32 的实际后端代码快照判定。

### 1.1 隔离执行重要说明

首次自动化执行前未预置 `DATABASE_URL`，而 `backend/app/main.py` 在模块导入时执行 `app = create_app()`，会初始化默认 `./data/travel.db`。因此首次 `pytest/smoke/benchmark` 的导入链存在触碰既有默认库的副作用；观察到 `backend/data/travel.db` 的 mtime 为 `07:01:38`，但该环境同时存在其他 worker/活动服务，无法据此归因全部写入内容或做前后内容 diff。

这不是仅口述风险：已在干净临时工作目录中独立复现 factory 导入自动创建 `data/travel.db`（385,024 bytes，见 [P1-01](#p1-01-导入-appmaincreate_app-会初始化默认数据库)）。随后所有复跑均显式将 `DATABASE_URL` 指向临时库；安全复跑期间既有 `travel.db` mtime 未变化（`07:23:44` → `07:23:44`）。**没有修改或回滚既有 `travel.db`，因为事前没有可验证快照且不得做破坏性操作。**

## 2. 执行结果总览

| 检查 | 命令/方式 | 退出码 | 结果摘要 | 证据 |
| --- | --- | ---: | --- | --- |
| 后端全量测试（首次） | `python -m pytest -q -p no:cacheprovider` | 0 | `87 passed`，27.03s，75 warnings | `pytest-full.log` |
| 后端全量测试（安全复跑） | 同上，显式临时 `DATABASE_URL` | 0 | `87 passed`，28.47s，75 warnings | `pytest-full-safe.log` |
| Ruff lint | `ruff check app scripts tests` | 0 | `All checks passed!` | `ruff-check.log` |
| Ruff format | `ruff format --check app scripts tests` | 0 | 43 files already formatted | `ruff-format-check.log` |
| OpenAPI 同步 | `python scripts/export_openapi.py --check` | 0 | OpenAPI `3.1.0`，23 paths，`in_sync=true` | `openapi-export-check.log` |
| OpenAPI 静态校验 | 临时 `openapi_static_check.py` | 0 | 27 operations/27 唯一 operationId、92 schemas、26 examples、refs/path params/security/runtime route parity 全通过 | `openapi-static-check.log` |
| 零 Key 冒烟（首次） | `python scripts/smoke.py --output <tmp>` | 0 | 8 个步骤全过；真实外部 Key=0、网络调用声明=0 | `smoke-independent.json/log` |
| 零 Key 冒烟（安全复跑） | 同上，显式临时 `DATABASE_URL` | 0 | 8 个步骤全过；未知价 7 类均保持 unknown | `smoke-independent-safe.json/log` |
| 小样本基准 | `python scripts/benchmark.py --samples 3 --output <tmp>` | 0 | 冷 P50/P95 `201.263/215.756 ms`；热 `181.960/184.939 ms`；模型调用 0；热缓存命中 `100%` | `benchmark-independent-safe.json/.md/log` |
| SQLite 迁移 | 临时库执行 `python -m app.migrate` 与 `--check` | 0 / 0 | ledger `001_initial`，两次均 `ready` | `migration-isolated.log` |
| 独立对抗探针 | `qa_independent_probes.py` | 0 | 探针执行成功并复现下文 P1/P2；退出码 0 仅表示脚本正常汇总结果，不代表断言全通过 | `independent-probes.log` |
| 模块导入副作用 | 临时 cwd 执行 `from app.main import create_app` | 0 | 自动创建 `data/travel.db` | `import-side-effect-artifact.log` |
| `pip check` | `python -m pip check` | 1 | 全局环境存在与本项目无关的 `streamlit 1.37.1` / `protobuf 7.36.2` 冲突；不能据此判断后端依赖一致性 | 本报告记录 |

测试警告为 SQLAlchemy 在 Python 3.12 下默认 SQLite datetime adapter 弃用、`jsonschema.RefResolver` 弃用；未导致失败，但应在 3.13/下一步升级前清理。

## 3. 通过项与独立验证范围

- OpenAPI 3.1/YAML 本身结构合格：无重复 YAML key、引用均可解析、27 个 operation 的 security/path 参数/response/operationId 完整、26 个内嵌 example 通过 Draft 2020-12 Schema、冻结 JSON 与 YAML 等价，运行时公开路由与 27 个契约 operation 一一对应。6 个兼容旧 Android 的路由明确隐藏于 schema，与 README 一致。
- 基础 demo 闭环通过：ready → 匿名授权 → 显式 memory consent → 规划提交 v1 → 生成 ready 编辑提案（current 不变）→ 确认 v2 → RAG 检索 → 会话清除；无真实 Key/外网。
- 自动化测试覆盖并通过：默认 `not_asked`、设备 scope 归属、token 轮换、常规 consent grant/revoke/pause、TTL 边界与 keyset 分页、精确去重、全量清除、RAG checksum/版本/retire/过滤、完整配置后的 RAGFlow 故障 fallback、429/413/错误信封、SSE `seq`/`Last-Event-ID`/`once`、幂等冲突、并发确认/取消竞态、412/409、拒绝/替代/恢复版本、未知价格不按 0 计。
- `smoke` 中 7 类预算均为 unknown，响应保持 `unknown_count=7`、`budget_gap_minor=null`、`within_budget=null`。
- 静态配置/泄漏扫描未发现真实 Key、私钥或 `sk-`/`ghp_`/AIza/`AKIA` 类凭据；`.env.example` 为空占位，`.dockerignore` 排除 `.env*`、数据、日志、Android；Android 源码仅在 README 阻止泄露管理员/供应商 Key，未见管理 Token 或真实 Key 字面量。

## 4. 缺陷分级

### P0

未发现可确认的 P0。

### P1（上线阻断）

#### P1-01 导入 `app.main.create_app` 会初始化默认数据库

- **位置**：`backend/app/main.py:26-29,163`；`backend/app/database.py:117-143`。
- **问题**：`from app.main import create_app` 会先执行模块级 `app = create_app()`，随后 `Database.init()` 执行 WAL、建表、expand columns、seed 与 ledger 写入。`smoke.py`、`benchmark.py` 和测试在构造“临时 Settings”前已经触发该路径。
- **复现**：
  1. 在空临时 cwd 设置 `PYTHONPATH=<backend>`，清空 `DATABASE_URL`。
  2. 执行 `python -c "from app.main import create_app"`。
  3. 未实例化任何应用、未启动服务，即出现 `./data/travel.db`（385,024 bytes）。
- **影响**：所谓隔离 QA/demo 命令可对已存在的默认/开发/试验数据库执行 DDL、UPDATE 和 seed；本轮首次运行即触发该导入链，见 1.1 的诚实披露。
- **证据**：`import-side-effect-artifact.log`、`import-side-effect.log`、`snapshot-sha256.log`。

#### P1-02 过期 Bearer 仍可删除并清除整个设备 scope

- **位置**：`backend/app/api_v1.py:1278-1293,1315-1325`。`_session_from_raw_token` 仅校验 token hash，没有检查 `expires_at`、`revoked_at` 或凭据状态；删除入口也未复用 `authenticate`。
- **复现**：
  1. 匿名登录后把该会话 `expires_at` 改为 1 分钟前。
  2. 用同一 token 调 `GET /api/v1/memories/consent` → `401 SESSION_EXPIRED`。
  3. 同一 token 调 `DELETE /api/v1/sessions/{session_id}` → `200`，返回 `logically_deleted=true`、`status=completed`。
- **影响**：凭据过期后的破坏性删除授权边界失效；泄露的旧 token 在到期后仍能清空该设备 scope 的行程、任务、事件、记忆与幂等记录。
- **证据**：`independent-probes.log` 的 `expired_token_delete`。

#### P1-03 排队中的编辑任务被取消后，提案永久停留在 `generating`

- **位置**：`backend/app/worker.py:1007-1027`（queued/awaiting 分支仅终结任务，不关闭 proposal/释放 `active_key`）；提案过期逻辑只处理 `ready`。
- **复现**：
  1. `INLINE_WORKER=false`（或 worker 尚未 claim）创建编辑提案，状态 `generating`、任务 `queued`。
  2. 立即 `POST /tasks/{task_id}/cancel` → `202`，任务通过 `GET task` 为 `cancelled`。
  3. `GET proposal` 仍为 `generating`；再次创建编辑提案 → `409 ACTIVE_TASK_CONFLICT`，因为唯一 `active_key= trip_id` 未释放。
- **影响**：该 trip 的后续编辑被永久锁死；确认/拒绝不可用，恢复路径也会因 `pending generating` 被拒绝。仅 `ready` 提案会过期，等待无法自愈。
- **证据**：`independent-probes.log` 的 `queued_edit_cancel`。

#### P1-04 单条长期记忆删除后，正文仍留在幂等表且可用原键重放返回

- **位置**：`backend/app/api_v1.py:250-275,997-1046,1114-1157`；`backend/app/contract_memory.py:533-552`。POST/PATCH 的完整 Memory 响应被写入 `idempotency_keys.response_json`；单条 DELETE 只删业务行、关系和向量，不清理相关幂等正文。
- **复现**：
  1. 显式 consent 后以 `Idempotency-Key=K` 创建带唯一敏感 sentinel 的偏好记忆 → `201`。
  2. 用另一键删除该记忆 → `204`；随后 GET → `404`、列表为空。
  3. 查库仍存在 POST 幂等记录，`contains_sensitive_value=true`、`contains_sensitive_summary=true`。
  4. 以原键 `K` 和相同 body 重放 POST → `201`，响应重新返回已删除的完整 memory，包括 value/summary。
- **影响**：违反“删除后无残留内容”和用户对长期记忆的控制预期；虽然数据库业务行未被重新插入，敏感正文仍至少保留到幂等 TTL，且诚实客户端离线重试即可拿回已删除内容。
- **证据**：`independent-probes.log` 的 `delete_memory_retains_idempotency_content`。

#### P1-05 达到记忆行数上限后，暂停且未同意的长期记忆会阻断核心规划

- **位置**：`backend/app/memory_service.py:170-184`；`backend/app/graph.py:231-277`。`create_memory_in_session` 对 `Memory` 全表按 device 计数，包含 `paused`、非长期和 `consent=false`；每个任务的 `sync_working_memory` 都走该函数。Worker 还以默认 `max_rows=5000` 调用，未传入 `Settings.max_memory_rows`。
- **复现**：
  1. 在临时库为认证设备写入 5,000 条 `status=paused, consent=false` 的既有偏好（可由“达到上限后撤回授权并暂停”形成）。
  2. 提交正常完整 planning brief → `202`。
  3. 运行一次 worker → task `failed`，错误 `WORKER_INTERNAL_ERROR`，trip `current_plan_version=null`。
- **影响**：用户拒绝/撤回长期记忆授权后仍应能规划，但历史暂停记录达到配额即造成核心功能不可用；同时 `MAX_MEMORY_ROWS` 配置与 Worker 实际硬编码上限可能漂移。
- **证据**：`independent-probes.log` 的 `memory_cap_blocks_plan`。

#### P1-06 Provider 返回后解析失败时，未知模型用量被释放为 0，可突破总 token 硬上限

- **位置**：`backend/app/providers.py:947-1016`。调用前预留 `allocated_tokens`，但 `tokens` 初始化为 0；若 HTTP 已达 Provider、返回体无法解析/超时，异常路径最终以 `tokens=0` 结算，预留额度被释放。
- **复现（无网络，进程内假响应）**：
  1. `llm_max_total_tokens_per_task=100`、允许 3 次调用。
  2. 第 1 次 post 已发出且返回 HTTP 成功，但 `.json()` 抛错，模拟 usage 缺失/响应体损坏 → 记为 1 次失败、`model_tokens=0`、in-flight 归零。
  3. 第 2 次成功返回 `usage.total_tokens=100` 并被允许；最终记录 `model_tokens=100`，而两次 Provider 请求已发出，第一次未知用量未保守计入。
- **影响**：README/代码注释宣称“usage 缺失时保守计入预留量”，实际仅覆盖 JSON 可解析但无 usage 的分支；故障/超时后可在同一任务再次消耗至上限，硬成本栅栏可被突破。
- **证据**：`independent-probes.log` 的 `unknown_model_usage`。

### P2（发布前应修复）

#### P2-01 自动生成的 episodic memory 不满足冻结 OpenAPI 的 key pattern

- **位置**：`backend/app/memory_service.py:747` 生成 `trip:<trip_id>:v<version>`；`docs/contracts/api-v1.yaml:3471-3474` 要求 `^[a-z][a-z0-9_]{1,63}$`；`backend/app/contract_schemas.py:693` 的响应模型未应用该 pattern，因此运行时未自拦截。
- **复现**：grant consent → 完整规划 → `GET /api/v1/memories?kind=episodic` → `200`，返回 key 如 `trip:trip_<32hex>:v1`；用冻结 OpenAPI 的 `Memory` Schema 校验得到 `does not match '^[a-z][a-z0-9_]{1,63}$'`。
- **影响**：严格按 OpenAPI 生成/校验 DTO 的 Android 或测试客户端会拒绝合法的服务端响应；现有 87 tests 未校验该自动响应路径。
- **证据**：`independent-probes.log` 的 `episodic_contract`。

#### P2-02 RAG ingest 混用 naive/aware datetime 返回 500，retire 又直接丢弃时区

- **位置**：`backend/app/contract_rag.py:462` 直接比较原始 `document.valid_until <= document.retrieved_at`；`:832` 使用 `replace(tzinfo=None)` 而非转 UTC。
- **复现**：管理员提交合规 checksum 文档，`retrieved_at="2026-12-25T00:00:00"`（naive）且 `valid_until="2027-12-25T00:00:00Z"`（aware）→ 响应 `500 INTERNAL_ERROR`，而不是统一信封的 `422 VALIDATION_ERROR`。代码审查同时确认带 `+08:00` 的 retire `effective_at` 会被剥掉偏移量后当作 UTC。
- **影响**：合法 RFC 3339 输入可触发 500；非 Z 时区下下线生效时刻最多出现时区偏移误差。
- **证据**：`independent-probes.log` 的 `rag_naive_datetime`。

#### P2-03 `RAG_PROVIDER=ragflow` 配置不完整时，搜索未显式标记 degraded/fallback

- **位置**：`backend/app/config.py` 的 `rag_active` 在配置不完整时为 false；`backend/app/contract_rag.py:186-192` 据此选择本地模式并初始化 `degraded=false, fallback_from=null`。
- **复现**：live 模式显式选择 `ragflow` 但缺 base URL/Key/dataset：`GET /ready` → `503 PROVIDER_UNAVAILABLE`，明细指出 RAGFlow 缺配置；同一实例 `POST /rag/search` → `200`，`retrieval_mode=local`、`provider=local_bm25`、`degraded=false`、`fallback_from=null`。
- **影响**：就绪探针已判定配置不完整，但业务搜索仍把降级/回退表示成正常本地结果；客户端无法按契约显示“RAGFlow 降级”。完整配置后真实调用失败走显式 fallback 的既有测试是通过的。
- **证据**：`independent-probes.log` 的 `incomplete_ragflow_degradation`。

### 观察（非本次 P0/P1/P2 计数）

- **生产依赖与镜像卫生**：`backend/requirements.txt` 只有宽范围约束、无锁文件/哈希；运行镜像直接安装同一文件，因此生产镜像包含 `pytest`、`pytest-asyncio`、`ruff` 等开发工具。建议拆 runtime/dev requirements 并生成可复现锁文件。
- **默认部署值**：Compose 默认 PostgreSQL 密码 `travel-local-demo-only`、`CORS_ORIGINS=*` 已标注为本地 demo 默认；共享/生产部署必须覆盖，否则不应视为安全基线。
- **依赖 CVE 未判定**：环境未安装 `pip-audit`/`safety`，本次未联网安装工具；仅执行 `pip check`，其失败来自全局环境无关的 Streamlit/Protobuf 冲突，不能作为本项目依赖通过或失败证据。

## 5. 上线建议与条件退出

**当前建议：NO-GO，不作为初步上线候选。** 虽然主流程与 87 项自动化测试通过，但 P1-01～P1-06 分别影响数据库隔离、认证撤销边界、编辑状态机、删除隐私、核心规划可用性和成本硬上限，均不适合带风险上线真实用户流量。

建议满足以下条件后再做上线复审：

1. 修复 P1-01，确保导入 `create_app` 零 I/O；在不设任何 DB 环境变量的空目录中验证不会创建文件，并为 smoke/benchmark 增加导入隔离回归。
2. 修复 P1-02，让会话删除与普通认证使用一致的过期/撤销/清除校验，同时保留已删除请求在授权窗口内的幂等回执语义。
3. 修复 P1-03，queued/awaiting/running 取消都必须原子关闭对应提案、释放 active key，并新增“task 未 claim 即取消”和“cancel/claim 双线程竞态”回归。
4. 修复 P1-04，单条删除必须清除或不可逆脱敏该 memory 的所有幂等响应正文；原 POST/PATCH 键重放不得返回已删除内容。
5. 修复 P1-05，working memory 不计入长期记忆配额，长期 `paused/revoked` 行不得阻断规划；配额取运行配置并补满额后拒授/撤回场景测试。
6. 修复 P1-06，请求发出后的异常、超时、坏 JSON、缺 usage 均按预留量保守结算，并验证两次故障调用不能超总 token cap。
7. 修复 P2-01～P2-03：统一 episodic key 与 OpenAPI/Pydantic 约束；所有 RAG datetime 先归一 UTC并返回 422；配置不完整的 RAGFlow 搜索明确 `degraded=true/fallback_from=ragflow`。
8. 使用显式临时 `DATABASE_URL` 重跑本报告全部门禁及新增回归；在隔离 staging 由 Owner 配置真实 Key 后补做 LLM/高德/Open-Meteo/RAGFlow live smoke、PostgreSQL 并发与备份恢复演练。

## 6. 明确未覆盖

- 未构建/安装/运行 Android，未连接或重启共享 `emulator-5554`；Android UI、Keystore AES-GCM `assistant_state.enc` / `TokenVault`、旧明文迁移与真实 OkHttp SSE 仅由现有测试/文档间接覆盖。
- 未调用任何真实 Provider，因此真实 OpenAI-compatible、高德、Open-Meteo、RAGFlow 的账号配额、网络行为、延迟、计费、地区可用性和返回字段稳定性未验证。
- 未启动 Docker Compose/PostgreSQL/nginx，未做多进程 PostgreSQL 压测、PITR、备份恢复或滚动升级演练；SQLite 行为不能外推到生产 PostgreSQL。
- 未做长时间 SSE、海量并发、全量 golden-set 召回质量、Android 弱网、电源/进程终止恢复、完整渗透测试或依赖 CVE 扫描。
- 未查询/停止任何现有 `uvicorn`；虽然未主动调用它，但不能排除本机并行 worker 对外部服务或共享演示数据库的访问。
- 工程无 Git 元数据，无法给出准确 commit diff；本报告只对 `snapshot-sha256.log` 所列代码/契约快照负责。

## 7. 证据清单

所有临时证据位于 `D:\Codex_file\旅游规划agent-架构调研\tmp\independent-qa\`：

- `pytest-full-safe.log`、`pytest-full.log`
- `ruff-check.log`、`ruff-format-check.log`
- `openapi-export-check.log`、`openapi-static-check.log`、`openapi_static_check.py`
- `smoke-independent-safe.json`、`smoke-independent-safe.log`
- `benchmark-independent-safe.json`、`benchmark-independent-safe.md`、`benchmark-independent-safe.log`
- `migration-isolated.log`
- `qa_independent_probes.py`、`independent-probes.log`
- `import-side-effect-artifact.log`、`import-side-effect.log`
- `repo-db-before-safe-rerun.log`、`repo-db-after-safe-rerun.log`
- `snapshot-sha256.log`、`contract-sha256.log`

