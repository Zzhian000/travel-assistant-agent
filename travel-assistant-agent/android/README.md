# 行野 · 旅行助手 Android

> 状态（2026-12-25 更新）：**零 Key Android Demo 与正式 Release 候选均已完成，正式包默认直连 `https://39.108.174.91/api/v1`**。Debug 单测、lint、Release 构建、v2/v3 签名和模拟器默认直连均已验证；正式 APK 由项目负责人仓库外 Keystore 签名后通过 GitHub Release 发布。内部 Demo 签名包仍位于 [03-发布包](../../03-发布包/README.md)。
> 负责范围：仅 `android/`；不改动 `backend/`、`migrations/`、`infra/`、`data/` 或既有产品文档。
> 包名：`com.tripassistant.app`

这是一个无登录、匿名设备级的 Android 旅行规划 Agent。它优先保证 **无 API Key 可完整演示**、**确认前不覆盖行程**、**长期记忆显式授权且可删可控**、**证据可追溯** 与 **真实后端可切换**。

> 本轮已完成当前源码的重新构建、模拟器安装、冷启动、行程/预算/RAG、调整确认 v2、长期记忆重启恢复和新行程规划验收。历史冻结验收记录仍保留在 `docs/acceptance/`；最新结果见 [可运行Demo验收报告](../../02-交付材料/可运行Demo验收报告_2026-12-25.md)。

## 1. 技术与版本

| 项 | 版本 / 取值 |
| --- | --- |
| 语言 | Kotlin（AGP 9.5.3 内置 Kotlin） |
| UI | Jetpack Compose BOM `2026.09.00`（Compose `1.12.1`、Material 3 `1.4.0`） |
| 架构 | MVVM / UDF，单一 `AppViewModel` 状态所有者 + 数据层 Repository/Client |
| 导航 | Navigation Compose `2.10.2` |
| 生命周期 / Activity | Lifecycle `2.11.1` / Activity Compose `1.13.1` |
| 网络 | OkHttp `5.5.1` + Kotlinx Serialization `1.13.0`；SSE 手写帧解析与 `Last-Event-ID` 恢复 |
| 本地存储 | Android Keystore AES-256-GCM 加密整份状态；Token 另用 Keystore AES-GCM 加密 |
| 构建工具 | Gradle `9.9.4`（Wrapper 固定 SHA-256）、AGP `9.5.3`、Compose Compiler `2.4.21` |
| JDK | OpenJDK 25（`D:\Andriod Studio\jbr`） |
| `compileSdk` / `targetSdk` | `37`（对应本机 `android-37.0`） |
| `minSdk` | `26` |
| 应用版本 | `1.0.0` / versionCode `1` |

> 选择 Compose BOM `2026.09.00` 是本机 `android-37.0` 的平台边界：更新的 BOM 要求 `compileSdk 37.1+`，当前环境未安装；不是功能降级。

## 2. 已实现功能

### 首次规划与任务体验

- 目的地、日期、人数、预算/口径、偏好、节奏、同行角色、必去、避开、抵达/返程约束和显式锁定项。
- 本期单城市范围固定为 **1–4 天（推荐 2–4 日）**；超过 4 天在提交前拦截，不发送后端 422。
- 自然语言确定性快路径：日期、人数、天数、预算、目的地、偏好可回填结构化表单；复杂语义才交给后端 Agent。
- 校验与最多 3 个澄清问题；澄清复用同一任务。
- 提交后立即进入进度页；阶段由真实事件驱动，不显示伪造百分比。
- 支持取消、失败重试、SSE、`Last-Event-ID`、缺口补帧、去重、断线后任务快照轮询恢复、冷启动恢复。
- Demo 任务使用与线上一致的 SSE 帧协议与任务状态机；Debug 设置页提供“故障演练”，会在校验阶段真实失败以验证重试。

### 行程、预算与证据/RAG

- 按日时间线、锁定项、住宿区域、每段时间与可选交通腿。
- 七类预算：往返交通、住宿、餐饮、门票与体验、市内交通、购物与机动、应急预留。
- 未知价格保持 `null` / “待核实”，不计为 `0`，也不会错误宣告“在预算内”。
- 来源列表包含 provider、检索时间、有效期、置信度、状态与 citation id。
- 受控 RAG 检索展示片段、来源、相关度与 warning；Demo 知识全部明确标记 `seed_demo`。

### 调整与版本

- 自然语言或快捷调整生成 `ChangeProposal`，逐项展示 before/after diff、预算影响与锁定校验。
- 确认前当前版本不变；确认后原子生成 `vN+1`。
- 支持拒绝、版本冲突（409/412）、基于最新版本重新生成、历史版本恢复和撤销。
- 历史版本只增不改；恢复会创建新版本并记录 `restoredFrom`。

### 长期记忆

- 首次启动明确询问一次；拒绝授权仍可完整使用当前会话；Memory 页可随时开关。
- 支持新增、查看、编辑（revision 冲突保护）、删除、清空和搜索。
- 每条记忆展示来源、时间、置信度、类型、状态与种子/用户创建标记。
- 提供 3 条明确标记为演示种子的记忆；清空后不可恢复。
- 记忆搜索只在已授权时读取 `GET /memories` 并在本机过滤；撤回后不请求、不召回任何记忆正文。
- 清空/删除记忆不仅改 UI：会销毁当前密文、轮换 Keystore 状态密钥并写入新密文。

### 多模式与匿名身份

- 顶部模式胶囊随时进入“数据与设置”。
- `本地演示`：零 Key，无网络也可完整演练。
- `后端模式`：可配置 Base URL，调用真实 `/api/v1`；失败保留本机数据并给出重试/切回演示入口。
- 首次启动生成 UUID Installation ID 与匿名会话；无姓名、手机号、真实账号。
- 重置身份在真实模式下先调用 `DELETE /sessions/{id}`；服务端失败时不半清本机。

## 3. 本机持久化与加密

实现位于：

- `app/src/main/java/com/tripassistant/app/data/local/StateFileStore.kt`
- `app/src/main/java/com/tripassistant/app/security/TokenVault.kt`
- `app/src/main/java/com/tripassistant/app/security/KeystoreAliases.kt`

### 整份状态加密

- 文件名：`files/assistant_state.enc`（旧版 `assistant_state.json` 会被视为不可信旧缓存并安全重置）。
- 算法：Android Keystore 不可导出 AES-256 密钥 + `AES/GCM/NoPadding`，128-bit 认证标签。
- IV：由 Android Keystore 在 `ENCRYPT_MODE` 强制随机生成；每次写入密文均不同。
- 载荷：整份 `AppState`（行程、版本、提案、草稿、记忆、设置、匿名会话元数据）；不含 access token/device credential。
- Token：`travel_anonymous_token_key` 的 AES-GCM 密文保存在私有 `SharedPreferences`；日志与备份均不包含。
- 文件头：`TAE1` + 格式版本 + 12-byte IV + ciphertext/tag；磁盘内容不包含 JSON 键或记忆明文。

### 原子写与回滚

1. 加密后先在内存中解密校验。
2. 写入 `assistant_state.enc.tmp`，`fsync` 后再次解密校验。
3. 旧目标原子移到 `.bak`，临时文件原子替换目标；成功后清理备份。
4. 任意一步失败会恢复 `.bak` 并删除临时文件；崩溃后若目标缺失/损坏优先从 `.bak` 恢复。

### 密钥销毁与损坏策略

- Keystore aliases：
  - `travel_local_state_key_v1`
  - `travel_anonymous_token_key`
- 单条记忆删除、清空全部记忆：删除目标/临时/备份密文，删除状态密钥，随后生成新密钥并重写剩余状态。
- 清除会话并重置身份：先完成服务端删除（真实模式），再删除密文、备份、Token 和两个 Keystore alias，生成新身份。
- 密文认证失败、密钥失效、旧版明文缓存或无法恢复的备份：清空损坏状态与密钥，生成新状态，并在 UI 明确提示“已安全重置，旧本地数据不可恢复”。
- 单个密文删除前会尽量用零覆写；对闪存介质的安全保证以 Keystore 密钥销毁为主，不承诺物理扇区擦除。

## 4. 网络与后端契约

### Debug 明文边界

- Main：`cleartextTrafficPermitted=false`，仅 HTTPS。
- Debug resource overlay：仅显式允许 `10.0.2.2`、`localhost`、`127.0.0.1` 的 HTTP；其他域名仍禁止明文。
- `Release` 不包含 debug overlay，因此不会意外放开本地 HTTP。
- Debug 默认地址由 `TRAVEL_DEBUG_BASE_URL` 注入；Release 默认地址由
  `TRAVEL_API_BASE_URL` 注入且强制为 HTTPS。旧 Demo 状态里的
  `http://10.0.2.2:8000/api/v1` 在正式包升级时自动迁移到 Release 默认地址。
- 模拟器推荐：

模拟器默认使用 `http://10.0.2.2:8000/api/v1`（后端监听宿主机 `127.0.0.1:8000`）。如改用 `adb reverse`，设备端端口必须映射到实际监听的宿主机端口，例如后端监听 `8000` 时使用 `adb reverse tcp:8001 tcp:8000`，并在设置页填写 `http://127.0.0.1:8001/api/v1`。

### API v1 映射

Android 以 `docs/contracts/api-v1.yaml` 为字段基准，统一处理 `ErrorEnvelope`、`Idempotency-Key`、`If-Match`/ETag、409/412。

| 能力 | 调用 |
| --- | --- |
| 健康 / 就绪 | `GET /health`、`GET /ready`（RAG 状态由 `/ready` 的 `checks.rag_local` 与 `capabilities` 推导） |
| 匿名会话 | `POST /auth/anonymous`；续期携带 `X-Device-Credential` |
| 首次规划 | `POST /trips/plan` → `GET /tasks/{id}` / `/events` |
| 澄清/取消 | `POST /tasks/{id}/clarify`、`/cancel` |
| 行程/版本 | `GET /trips/{id}`、`GET /trips/{id}/versions`、`POST /trips/{id}/versions/{version}/restore` |
| 编辑提案 | `POST /trips/{id}/edit-proposals`、`GET .../{proposal}`、`confirm`、`reject` |
| 长期记忆 | consent GET/PUT、memories GET/POST/PATCH/DELETE/clear；搜索基于授权列表本地过滤 |
| 设备清除 | `DELETE /sessions/{session_id}` |
| 受控 RAG | `POST /rag/search`；不依赖非冻结的 `/rag/status` 别名 |

关键请求约束：

- 抵达/返程文本只进入 `arrival_constraint` / `departure_constraint`。
- `locked_items` 仅发送用户明确锁定的真实天次（`day_2`）、ISO 日期或计划地点名，不生成 `locked_N` 假 item ID。
- Memory consent 的 `policy_version` 使用匿名认证/consent 响应返回值，不在客户端写死。
- SSE 使用 `id/event/data`，持久 `seq` 为唯一事件源；缺号先缓冲，断线用 `Last-Event-ID` 重连，再以任务快照对账。
- 客户端请求日志只记录 method、脱敏路由模板、HTTP 状态与耗时，不记录正文、query、Token 或设备凭据。

## 5. 构建与验证

```powershell
$env:JAVA_HOME = 'D:\Andriod Studio\jbr'
$env:ANDROID_HOME = 'C:\Users\TA1J1J1AN\AppData\Local\Android\Sdk'
$env:ANDROID_SDK_ROOT = $env:ANDROID_HOME

cd D:\01_ai产品经理\00_作品集\旅游规划agent\travel-assistant-agent\android
.\gradlew.bat testDebugUnitTest lintDebug assembleDebug --no-daemon
```

产物：

- APK：`app/build/outputs/apk/debug/app-debug.apk`
- 单测报告：`app/build/reports/tests/testDebugUnitTest/index.html`
- Lint：`app/build/reports/lint-results-debug.html`
- 验收记录与截图：`docs/acceptance/acceptance-report.md`

正式签名 APK、生产 HTTPS 地址注入、`apksigner` 校验和 GitHub Release 发布步骤见
[正式 Release 签名与构建](docs/RELEASE_SIGNING.md)。

## 6. 本地演示与真实模式

### 本地演示（默认）

- 无需任何环境变量、API Key 或后端进程。
- 首次提供完整杭州三日演示行程、5 条受控 RAG 片段、3 条演示种子记忆。
- 所有事实明确标记 `seed_demo`；未知预算、开放时间、票价和天气不会被包装成实时事实。

### 真实后端

1. 后端按冻结契约部署并监听。
2. Android 设置页切换到“后端模式”。
3. Release Base URL 默认为 `https://39.108.174.91/api/v1`；Debug 默认填 `http://10.0.2.2:8000/api/v1`，只有采用 `adb reverse` 时才使用 `http://127.0.0.1:<设备端口>/api/v1`。
4. 客户端依次执行 `/health` → `/auth/anonymous` → `/memories` → `/ready`；规划后按任务 `events_url` 消费 SSE。

Android **不保存**模型、地图、天气、搜索、RAGFlow 或管理端密钥。

## 7. 用户需在后端 `.env` / secret 配置的 Key

以下变量由后端侧配置，Android 仅接收配置能力后的 API 结果：

| 能力 | 后端变量 |
| --- | --- |
| 运行模式 / 数据库 | `APP_MODE`、`DATABASE_URL`、`PUBLIC_BASE_URL`、`DATA_DIR`、`CORS_ORIGINS` |
| LLM | `LLM_PROVIDER`、`LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`、`LLM_TIMEOUT_SECONDS`、`LLM_MAX_CALLS_PER_TASK` |
| 地图 / 路线 | `MAP_PROVIDER=amap`、`AMAP_API_KEY` |
| 天气 | `WEATHER_PROVIDER=open_meteo`、`OPEN_METEO_BASE_URL`（无需 Key；`WEATHER_API_KEY` 已移除） |
| RAG | `RAG_PROVIDER=local` 或可选 `ragflow`；RAGFlow 使用 `RAGFLOW_BASE_URL`、`RAGFLOW_API_KEY`、`RAGFLOW_DATASET_ID` 或 `RAGFLOW_ASSISTANT_ID` |
| RAG 管理端 | `RAG_ADMIN_TOKEN`（服务端自生成 secret，仅用于受控入库/下线，不进 APK） |
| 任务 / 模型预算 | `LLM_MAX_CALLS_PER_TASK`、`LLM_MAX_OUTPUT_TOKENS`、`LLM_MAX_TOTAL_TOKENS_PER_TASK`、`TOOL_CONCURRENCY`、`TOOL_TIMEOUT_SECONDS`、`LLM_TIMEOUT_SECONDS` |

`APP_MODE=demo` 时上述外部 Key 均可缺省；要对外宣称实时能力时，至少配置真实 LLM、地图/路线与必要实时工具，并通过后端 `/ready`。

## 8. 已知限制

- 无登录、无跨设备同步、无支付/下单/预订；匿名身份随清除/卸载/换机不可恢复。
- Demo 知识库仅覆盖杭州与通用规则；其他目的地使用明确标记的通用演示模板，不宣传实时事实。
- 首版为单城市 **1–4 天** 行程；更长或跨境多城市路线不在当前发布范围。
- RAG 静态资料不提供实时票价、天气、开放状态；这些信息必须由后端实时工具核实，否则标为待核实。
- Memory 搜索不调用隐藏兼容端点：仅 `GET /memories` 后按已授权状态本地过滤；撤回授权后立即停止请求与召回。RAG 不可用时明确提示并回退到演示种子，不静默伪装在线成功。
- 当前无自有域名，生产使用静态公网 IP 的 Let’s Encrypt 短期证书；IP 变化或证书续期失败会导致客户端不可用，必须保留 TLS 监控。
- 当前 LLM 外部端点从服务器访问超时，任务会显示降级并使用确定性规划；高德、Open-Meteo 与本地 BM25 仍会返回真实/受控证据。本项目不上架应用商店。

## 9. 测试覆盖

单元测试位于 `app/src/test/java/com/tripassistant/app/`：

- 任务状态机与终态不可变
- SSE 解析、去重、缺口缓冲、Last-Event-ID 恢复
- 自然语言简报与澄清
- 七类预算与未知项
- 提案 diff、锁定保护、确认、拒绝、冲突恢复、版本恢复
- 记忆授权、CRUD、revision 冲突、清空
- 整份状态 AES-GCM 加密、随机 IV、损坏重置、备份恢复、旧明文清理、密钥轮换与旧密文不可解
- Brief 契约映射、`/ready` 双读兼容、Base URL 规范化与远程 DTO 映射

模拟器验收、截图索引、真实后端请求记录与限制见 [验收记录](docs/acceptance/acceptance-report.md)。
