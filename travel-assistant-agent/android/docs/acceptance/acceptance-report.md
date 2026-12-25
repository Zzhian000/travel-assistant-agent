# Android v1 验收记录

> 文档状态：保留历史冻结取证快照；后续当前源码已重新验证并生成签名 Demo Release APK
> 更新日期：2026-12-25
>
> 后续状态说明：本报告记录旧冻结版与部分真实后端联调取证；当前 49/49 单测、lint、Debug/Release 构建、签名 APK 与最新模拟器端到端验收见 [可运行Demo验收报告](../../../../02-交付材料/可运行Demo验收报告_2026-12-25.md)。
> 范围：`travel-assistant-agent/android/`
> 设备：`Medium_Phone_API_37.0`（`emulator-5554`，x86_64，Android API 37）
> 后端联调目标：`adb reverse tcp:8000 tcp:8000` → 零 Key FastAPI `127.0.0.1:8000/api/v1`

## 1. 构建基线

| 项 | 结果 |
| --- | --- |
| JDK | OpenJDK `25.0.4.1`（`D:\Andriod Studio\jbr`） |
| Gradle Wrapper | `9.9.4`，官方 HTTPS 分发 + SHA-256 `b2e948...e9f9b` |
| AGP | `9.5.3` |
| Kotlin / Compose Compiler | `2.4.21`（AGP 内置 Kotlin + Compose plugin） |
| Compose BOM | `2026.09.00`（Compose `1.12.1`、Material 3 `1.4.0`） |
| 平台 | `compileSdk 37`、`targetSdk 37`、`minSdk 26` |
| 包名 / 版本 | `com.tripassistant.app` / `1.0.0 (1)` |

最终命令：

```powershell
.\gradlew.bat testDebugUnitTest lintDebug assembleDebug --no-daemon
```

- 单元测试：**41 / 41 通过**（11 个测试套件，0 failure，0 error）
- Lint：**0 error，7 warning**（仅版本提示/Compose 参数顺序/过时资源目录等非阻断项）
- Debug APK：构建成功
- APK 绝对路径：`D:\01_ai产品经理\00_作品集\旅游规划agent\travel-assistant-agent\android\app\build\outputs\apk\debug\app-debug.apk`
- APK 大小：`21,769,021 bytes`
- APK SHA-256：`12CF7888F7DBBDD31B70B288ADA61A9B84F5A9C6EA0AC9314A7E5001C112D058`
- Debug 签名证书 SHA-256：`8e82a706c5b7fffe6d13075b2e67fd30110f7e59e1fc4cdf8c3687792a3bdacb`
- Debug 签名证书 SHA-1：`35159a318c22d4e401708e3daf3e5c1cd6d06b2d`

### 1.1 Android 目录树（省略 `.gradle/`、`.kotlin/`、`app/build/` 与截图文件）

```text
android/
├─ app/
│  ├─ src/
│  │  ├─ debug/
│  │  │  ├─ AndroidManifest.xml
│  │  │  └─ res/xml/network_security_config.xml
│  │  ├─ main/
│  │  │  ├─ AndroidManifest.xml
│  │  │  ├─ java/com/tripassistant/app/
│  │  │  │  ├─ data/
│  │  │  │  │  ├─ demo/DemoFixtures.kt
│  │  │  │  │  ├─ local/StateFileStore.kt
│  │  │  │  │  └─ remote/{BriefContractMapper,RagContractMapper,RemoteDtos,RemoteMappers,TravelApiClient}.kt
│  │  │  │  ├─ domain/
│  │  │  │  │  ├─ model/Models.kt
│  │  │  │  │  └─ {BriefEngine,BudgetMath,EditEngine,MemoryManager,SseProtocol,TaskStateMachine}.kt
│  │  │  │  ├─ security/{KeystoreAliases,TokenVault}.kt
│  │  │  │  ├─ ui/
│  │  │  │  │  ├─ components/Common.kt
│  │  │  │  │  ├─ screens/{Brief,Budget,Edit,Home,Memory,Overview,Progress,Settings,Versions}Screen.kt
│  │  │  │  │  ├─ theme/TravelTheme.kt
│  │  │  │  │  └─ {AppViewModel,Formatters,TravelAssistantApp}.kt
│  │  │  │  ├─ MainActivity.kt
│  │  │  │  └─ TravelAssistantApplication.kt
│  │  │  └─ res/{drawable,mipmap-anydpi-v26,values,xml}/
│  │  └─ test/java/com/tripassistant/app/
│  │     ├─ data/{RemoteContractTest,StateFileStoreTest}.kt
│  │     └─ domain/{BriefEngine,BudgetMath,EditEngine,MemoryManager,SseProtocol,TaskStateMachine}Test.kt
│  ├─ build.gradle.kts
│  └─ proguard-rules.pro
├─ docs/acceptance/
│  ├─ acceptance-report.md
│  └─ artifacts/
├─ gradle/wrapper/{gradle-wrapper.jar,gradle-wrapper.properties}
├─ .gitignore
├─ build.gradle.kts
├─ gradle.properties
├─ gradlew
├─ gradlew.bat
├─ README.md
└─ settings.gradle.kts
```

## 2. 自动化测试

测试目录：`app/src/test/java/com/tripassistant/app/`

| 套件 | 覆盖 |
| --- | --- |
| `TaskStateMachineTest` | 合法转换、终态不可变、事件推进、重复 seq、澄清暂停/恢复、失败保护 |
| `SseProtocolTest` | 多行 data、注释/retry、去重、重放、缺号缓冲补洞、Last-Event-ID 推进、坏帧 |
| `BriefEngineTest` | 自然语言快路径、缺失日期/预算澄清、日期校验、澄清回填 |
| `BudgetMathTest` | 七类预算、未知项不转 0、余量与上限变更 |
| `EditEngineTest` | diff 不覆盖当前版本、单处下午替换、锁定保护、确认版本、412 冲突、rebase、拒绝、恢复 |
| `MemoryManagerTest` | 明示 consent、拒绝仍可用、授权、CRUD、revision 冲突、撤回、删除/清空、搜索 |
| `RemoteContractTest` | `/ready` RAG 映射、Base URL 规范化、未知预算映射、抵达/返程与显式锁字段映射、1–4 天跨端上限、底部路由 |
| `StateFileStoreTest` | AES-GCM 整份状态、随机 IV、重启解密、损坏重置、备份恢复、旧明文删除、密钥轮换、清除不可恢复 |
| `DemoPlanExecutorTest` | 连续两次不同目的地 Demo 规划刷新 currentTrip / 版本 / 导航；成功终态不再提前 return；故障注入仍失败 |
| `TaskRecoveryPolicyTest` | 取消后继续 SSE/轮询对账、AWAITING_INPUT 例外、`proposal.failed` 映射终态失败 |
| `ContractLabelsTest` | 六类 warning、item/memory/task 状态、provider/source/error key 中文映射；naive UTC/Z/offset 时区不二次偏移 |

## 3. 演示模式与模拟器验收

### 3.1 安装、启动与导航

- `adb install`：成功；冷启动 `LaunchState: COLD`，`TotalTime ≈ 2.4s`。
- `MainActivity` 正常前台运行，无应用崩溃。
- 修复后底部导航 `行程 → home` 路由实测通过；曾在旧构建出现 `Navigation destination ... trips` 崩溃，定位为 `AppTab.TRIPS` 与 `Home` 路由不一致，已修复并复测。

### 3.2 功能走查

| 功能 | 结果 | 证据 |
| --- | --- | --- |
| 首次匿名授权弹窗 | 通过；首次必须选择“开启/仅本次会话” | `00_fresh_consent.png`、`01_first_launch.xml` |
| 首页 / 演示种子行程 | 通过；主视觉、离线状态、快捷入口完整 | `02_home.png`、`09_home_denied.png` |
| 行程总览 / 按日切换 | 通过；Day 1 / Day 2 切换、锁定项、交通腿、来源、住宿与警告 | `03_overview.png`、`04_overview_day2.png` |
| 预算七分类 | 通过；未知项显示“待核实”，已知合计 `¥4930`、未知 `1` 项，不误报预算内 | `05_budget.png` |
| 证据与 RAG | 通过；来源/时间/置信度完整，检索返回引用片段并标 `seed_demo` | `06_rag_result.png` |
| 拒绝记忆授权 | 通过；种子保留为暂停，搜索不召回，规划能力不被阻断 | `10_memory_denied.png` |
| 记忆授权 | 通过；切换后 3 条种子可用 | `11_memory_granted.xml` |
| 记忆 CRUD | 通过；新增 `Food_pref... / No_cilantro`，编辑到 r2，删除后列表与搜索消失，清空后重启仍为空 | `20_memory_list.png`、`21_memory_edited.xml`、`22_memory_deleted.xml`、`24_memory_cleared_restart.png` |
| 调整输入与 diff | 通过；生成单处“龙井村茶田漫步 → 中国丝绸博物馆·室内备选”提案；修复前曾错误二次替换晚餐，已收敛为单目标并加单测 | `07_edit_input.png`；最终截图待补 |
| 调整确认 | 通过；确认后生成 v2，旧 v1 保留，可恢复/撤销 | `50_demo_confirmed_v2.png`、`49_final_edit_diff.png` |
| 连续两次 Demo 规划 | 通过；v1 杭州后再次规划 v1 成都 4 日，currentTrip、版本快照与 overview 导航均刷新；4 天通过、5 天客户端拦截由单测覆盖 | `79_demo_run1_hangzhou.png`、`81_demo_chengdu_parsed.png`、`83_demo_run2_chengdu.png` |
| 1–4 天范围 | 通过；跨端常量/校验/错误文案/夹具统一为 1–4 天，推荐 2–4 日，4 天成功规划，5 天提交前报错 | `BriefEngineTest`、`RemoteContractTest`、`83_demo_run2_chengdu.png` |
| 设置 / 模式切换 | 通过；明确显示 `无登录`、`真实后端/记忆/RAG 接口`、Base URL、匿名身份与安全边界 | `45_live_connect.png` |
| 故障演练与重试 | 演示链路单测与失败 UI 路径通过；真实任务曾失败并显示“可安全重试”，不覆盖当前版本 | `39_live_progress.png`、`39_live_progress_events.xml` |

### 3.3 加密存储模拟器实测

| 检查 | 结果 | 证据 |
| --- | --- | --- |
| 文件位置 | `run-as com.tripassistant.app ls files` → 仅 `assistant_state.enc`，无 `assistant_state.json`/`.tmp`/`.bak` | — |
| 文件格式 | 前 4 bytes 为 `TAE1`；AES-GCM 密文与认证标签 | — |
| 明文扫描 | 密文中检索 `mem_seed`、`memory-policy`、`杭州`、`memories`、`Food_pref`、`No_cilantro` 均为 false | — |
| 随机 IV | 两次保存同一语义状态得到不同 SHA-256（冷启动写入前后：`3747C268...E712A` → `2262FB3F...920EB9`） | — |
| 冷启动恢复 | force-stop 后重启，无重新授权弹窗，Memory 页仍为“已授权”；3 条演示种子记忆完整 | `17_cold_restart_decrypt.xml`、`18_memory_after_cold_restart.png` |
| 内存删除/清空密钥轮换 | 清空前密文 SHA-256 `22781376...941A4`，清空后 `115E2E0D...29E7`，旧密文无法再由新密钥解密；重启仍为空 | `state-ciphertext-before-memory-clear.bin`、`state-ciphertext-after-memory-clear.bin`、`24_memory_cleared_restart.xml` |
| 损坏/旧明文策略 | 单测覆盖：篡改密文/旧明文缓存 → 删除密文与密钥、状态回到安全初始态并返回明确原因；UI 显示重置提示 | — |
| 清除会话 | 最终真实联调后执行并补记录 | — |

说明：`state-ciphertext-*.bin` 仅包含演示态密文，用于证明文件不含明文；不包含真实用户隐私。

## 4. 真实后端联调

### 4.1 已确认通过的请求

从最终候选构建冷启动、经 `adb reverse tcp:8000 tcp:8001` 连接 FastAPI，再由 `TravelApi` 脱敏请求日志与服务端 `/ready` 响应交叉确认：

| 请求 | 结果 | 证据 |
| --- | --- | --- |
| `GET /health` | `200` | `35_live_ready_api.log` |
| `POST /auth/anonymous` | `200`（续期同一匿名设备作用域） | `35_live_ready_api.log` |
| `GET /memories` | `200` | `35_live_ready_api.log` |
| `GET /ready` | `200`；`mode=demo`、`rag_provider=local_seed` | `35_live_ready_api.log`、`ready` 响应记录 |
| `PUT /memories/consent` | 修复 policy_version 后 `200`，随后 `GET /memories 200` | 运行日志与 `36_live_consent_granted.png` |
| `POST /trips/plan` | `202`；修复 brief 映射后成功 | `39_live_progress.png`（历史失败）、`88_final_live_plan.log`（最终成功） |
| `GET /tasks/{id}/events` | SSE `200`；完整消费并经任务快照对账成功 | `88_final_live_plan.log` |
| `GET /trips/{id}` / `versions` | 均 `200`；落地后端生成的杭州 3 日 v1 到本机并进入总览 | `88_final_live_plan.log`、`88_final_live_trip.png` |
| `PUT /memories/consent` | 拒绝、授权、撤回、重授权均 `200` | `63` / `65` / `66` / `86` 日志与截图 |
| `POST /memories` | `201`；新增 `Live_pref / Window_seat` 并回显 r1 | `90_live_memory_create.log`、`90_live_memory_create.xml` |
| `PATCH /memories/{id}` | `200`；标题更新为 `Live_pref_v2`、revision 升至 r2 | `91_live_memory_edit.log`、`91_live_memory_edit.xml` |
| `GET /memories`（搜索） | `200`；未调用隐藏 `/memories/search`，在小范围授权列表内命中 `Live_pref_v2` | `92_live_memory_search.log`、`92_live_memory_search.xml` |

### 4.2 已定位并修复的联调问题

1. **默认锁定项语义错误**：旧客户端把 `杭州东站 10:10 抵达`、`17:40 返程` 同时写成 `arrival_constraint`/`departure_constraint` 和 `locked_items[target_kind=item,target_ref=locked_1/2]`，导致旧任务 `task_fd2ce...` 在 event #24 以 `locked_item_missing` 失败。
   - 已修复：抵达/返程仅进 constraint 字段；默认 `lockedItems` 清空并自动迁移旧草稿；显式 lock 仅映射为可匹配的 `day_2`、ISO date 或真实 place；不再生成 `locked_N`。
   - 已加 `RemoteContractTest` 防回归。
2. **Memory consent policy_version**：客户端不硬编码；更新请求使用匿名认证/consent 响应返回的版本。实际日志 `PUT /memories/consent -> 200`。
3. **RAG 状态来源**：移除 `/rag/status` 依赖，改读冻结 `/ready`；优先 `checks.rag_local`，同时兼容后端当前 `checks.rag` 别名，`capabilities.rag_provider` 决定 provider；不伪造缺失的文档/片段计数。
4. **导航崩溃**：底部“行程”曾指向不存在的 `trips` route，造成 `IllegalArgumentException`；已改 `home` 并复测。
5. **定位文案冲突**：全局检索源码后把“真实账号/记忆/RAG 接口”改为“真实后端/记忆/RAG 接口”；其余“账号/登录”仅出现在“无登录/无需账号/不关联真实账号”的否定边界中。
6. **明文通信回归**：mock 设备曾出现“连接中”但无请求；确认并非 NSC 拒绝，而是旧 `127.0.0.1` 后端已停止。切换到协调方 `8001` + `adb reverse` 后 `/health`、`/auth/anonymous` 等均命中；debug 资源已用 `aapt2 dump xmltree` 验证仅允许 `10.0.2.2/localhost/127.0.0.1`，release/main 仍禁止明文。
7. **Demo 成功提前 return（H-01）**：`plan.completed` 后原逻辑因通用 terminal 判断提前退出，导致不写 currentTrip/version。已抽取 `DemoPlanExecutor`，仅在 failed/cancelled/expired 提前退出；成功终态在循环后统一提交计划、版本和 overview 导航。单测与模拟器连续两次不同目的地规划均通过。
8. **1–14 天与后端 4 天上限冲突（M-04）**：客户端校验、提示、通用演示生成、测试和文档统一为 1–4 天（推荐 2–4 日）；5 天客户端拦截。
9. **隐藏 `/memories/search` 依赖**：已删除客户端该路径与 DTO；搜索改为在 consent 授权后 `GET /memories` 并本地过滤。撤回后不发请求、不返回记忆内容，复用已加载本机授权缓存时也再次检查本地 consent。
10. **取消流与 proposal.failed（P2-2）**：收到 202 后不再取消观察器；继续 SSE，并在断流/无流时 `GET /tasks/{id}` 轮询到终态（取消最多 20 次恢复窗口）。`proposal.failed` 映射 FAILED。UI 在取消未落终态时显示“正在确认取消”，不伪造 cancelled。
11. **结果页文案与时区**：建立 warning/status/source/provider/task/error 中英文映射；契约中无时区时间按 UTC 解析再转设备时区，RFC3339 Z/+08:00 不二次偏移，已加映射与时区单测。
12. **RAG 检索标签清理**：删除 `local_fts5` 默认值与“FTS5”死文案；统一为 `local_bm25` / BM25-style，并增加 provider 映射断言。

### 4.3 本轮真实链路结论与后端 GO 后待复测

本轮最终后端（PID 5256、`live_final.db`）上已成功完成：

`GET /health 200 → POST /auth/anonymous 201 → GET /memories 200 → GET /ready 200 → PUT consent 200 → POST /trips/plan 202 → GET events(SSE) 200 → GET trip 200 → GET versions 200 → POST /memories 201 → PATCH /memories/{id} 200 → GET /memories(搜索) 200`。

客户端脱敏日志与服务端访问日志一致；服务端日志已归档为 `docs/acceptance/artifacts/live-e2e-server-requests.log`，无隐藏 `/memories/search` 命中。

版本说明：本轮联调安装的是紧邻冻结版的前一构建（SHA-256 `E7CB3302...2AA425`）；冻结 APK（`12CF7888...12D058`）仅追加两项非链路收口：RAG 默认 provider 由 `local_fts5` 改为 `local_bm25`/BM25-style，以及后端自动行程记忆的标题去重。核心网络/状态机/加密代码相同；后端 GO 后由最终 QA 在冻结 APK 上复跑相同用例。

协调方第三轮复核判定后端仍有 P1/P2，已通知 Android 冻结工程/APK/测试/报告，不标“初步上线候选”，暂缓最终 Release 签名与安装。以下真实场景在后端 GO 后需一次性复跑：

- Memory DELETE / 清空与清空后的服务端列表；
- live `POST /rag/search` 引用结果与降级/过期策略；
- live 调整提案 diff → 确认 → 拒绝 → 版本恢复；
- `DELETE /sessions/{id}` 回执 + 密文/临时/备份/Keystore alias 清除；
- 任务 202 取消后 SSE/轮询直到 `task.cancelled`，以及 `proposal.failed` 事件真实链路；
- 后端并行 research / RAG / 自然语言时效 / token 预算修复后的最终全链路。

取证完成后已移除 `adb reverse` 并关闭 `emulator-5554`；`adb devices` 为空，无设备占用。

### 4.4 内部测试 Release 签名（历史状态：曾暂缓；后续已完成）

本报告当时暂缓 Release 签名；后续在 2026-12-25 已完成当前源码的 `assembleRelease`、内部 Demo 密钥签名、APK v2/v3 与 zipalign 校验，并安装在 API 37 模拟器完成零 Key Demo 端到端走查。正式应用商店发布前仍必须替换为用户正式密钥。

## 5. 当前限制与发布注意

- 当前为 Debug APK 验收；正式发布仍需生产签名、Release 构建/真机矩阵、商店隐私与数据安全表单。
- 真实后端演示态只使用受控静态种子；无实时天气/开放/票价声明。
- 后端未配置真实 LLM/地图/天气时，Android 会展示后端 `degraded` 状态；不会把种子伪装为实时事实。
- 未覆盖生产 TLS、真机局域网防火墙、Google Play/国内应用商店审核与长期压测。
- `lintDebug` 仍有 7 个非阻断 warning：Compose BOM 版本提示（受本机 SDK 37.0 限制）、少量 Compose modifier 参数顺序、KTX 建议、mipmap 旧限定符。

## 6. 证据索引

所有截图、UI XML、脱敏请求日志、密文样本位于：

`docs/acceptance/artifacts/`

关键最终文件：

- `00_fresh_consent.png`：首次明确授权
- `03_overview.png` / `04_overview_day2.png`：按日行程与交通腿
- `05_budget.png` / `06_rag_result.png`：七类预算、证据与 RAG
- `18_memory_after_cold_restart.png`：加密状态冷启动恢复
- `24_memory_cleared_restart.png`：清空记忆并密钥轮换后重启
- `35_live_ready_api.log`：`/health → /auth/anonymous → /memories → /ready`
- `39_live_progress.png` / `39_live_progress_events.xml`：真实 SSE 与失败重试路径
- `45_live_connect.png`：无账号文案、Base URL、匿名身份与 debug 明文边界
- `60_final_fresh_launch.png`：最终 APK 首次授权
- `62_live_auth_ready.log`：匿名 201、memories/ready 200
- `63_live_consent_deny.log` / `65_live_consent_grant.log` / `66_live_consent_revoke_regrant.log`：consent 拒绝/授权/撤回/重授权
- `70_live_plan_success_api.log` / `70_live_plan_result.png`：真实规划 SSE → trip 成功
- `74_live_memory_create.log`：真实记忆创建 201
- `83_demo_run2_chengdu.png`：连续两次 Demo 后刷新为成都 4 日 v1
- `85_final_auth_ready.log` / `86_final_consent_grant.log`：最终后端认证与 consent
- `88_final_live_plan.log` / `88_final_live_trip.png`：最终规划/SSE/trip 成功
- `90_live_memory_create.log` / `91_live_memory_edit.log` / `92_live_memory_search.log`：live Memory 创建、编辑、授权列表过滤搜索
- `97_final_live_memory.png`：最终 live Memory 列表（含后端自动写入的已确认行程摘要）
- `live-e2e-server-requests.log`：后端完整访问日志快照
