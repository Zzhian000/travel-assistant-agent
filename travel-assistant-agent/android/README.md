# Android 客户端

Android 应用“行野”使用 Jetpack Compose 和 Material 3 实现，固定连接在线后端；不提供本地演示、设置/记忆管理页、底部导航或独立网页端。

## 用户安装

从 [GitHub Release](https://github.com/Zzhian000/travel-assistant-agent/releases/tag/v1.3.0) 下载 APK 后在手机上安装即可，不需要电脑、ADB 或 PowerShell。

- 最低 Android 8.0（API 26）。
- 首次启动直接进入首页；没有行程时只显示“请开始您的旅行”。
- 正式包已内置线上服务地址，无需选择运行模式或填写配置。

## 主要模块

```text
app/src/main/java/com/tripassistant/app/
├─ data/        REST/SSE、加密状态文件
├─ domain/      预算、需求解析、编辑、SSE、任务状态机
├─ security/    Android Keystore 与 Token 存储
├─ ui/          Compose 页面、组件与 AppViewModel
└─ MainActivity.kt
```

### 已实现能力

- 首次规划、澄清、取消、失败重试和 SSE 恢复。
- 首页空态、最近行程、继续安排和本机加密的历史行程安排库。
- 自然语言区分出发地与目的地，并通过真实时间线展示多个景点。
- 长期偏好自动写入并锁定开启，不提供记忆开关与管理页面。
- 每日行程、七类预算、证据与来源展示。
- 在线返回 Unsplash 图片字段时，在行程卡片使用 Coil 展示景点图片、摄影师署名与来源链接；无 Key 或图片加载失败时自动保留文字布局。
- 调整 Diff、提案确认、拒绝、版本恢复和冲突处理。
- Keystore AES-GCM 加密本地状态。
- 固定在线 API 连接、自动重连与明确错误提示。

## 构建与测试

需要 JDK 17+ 与 Android SDK Platform 37.0。

```bash
./gradlew testDebugUnitTest lintDebug assembleDebug
```

Windows：

```powershell
.\gradlew.bat testDebugUnitTest lintDebug assembleDebug
```

Debug 构建默认连接模拟器宿主 `http://10.0.2.2:8000/api/v1`。Release 构建必须提供 HTTPS
`TRAVEL_API_BASE_URL` 和仓库外的签名配置；可使用 `scripts/build-release.ps1`：

```powershell
.\scripts\build-release.ps1 `
  -PropertiesFile <keystore-properties-path> `
  -ApiBaseUrl "https://<your-server>/api/v1"
```

APK 不保存 LLM、高德、Unsplash、数据库或签名密钥。`v1.3.0`（`versionCode 4`）重构首页与历史行程库、修复出发地/目的地解析、移除本地模式与设置/记忆入口，并增强四 Agent 长回答与时间线展示；Release 版本号与 `TravelApiClient` 头字段从 `BuildConfig` 读取。详细边界见
[隐私说明](../docs/PRIVACY.md)。
