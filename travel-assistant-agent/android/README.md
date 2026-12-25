# Android 客户端

Android 应用“行野”使用 Jetpack Compose 和 Material 3 实现，支持本地演示与在线后端两种运行模式。

## 用户安装

从 [GitHub Release](https://github.com/Zzhian000/travel-assistant-agent/releases/tag/v1.0.0) 下载 APK 后在手机上安装即可，不需要电脑、ADB 或 PowerShell。

- 最低 Android 8.0（API 26）。
- 首次启动默认进入本地演示模式。
- 在线使用：打开“设置 → 后端模式”，正式包已内置线上服务地址。

## 主要模块

```text
app/src/main/java/com/tripassistant/app/
├─ data/        REST/SSE、本地演示执行器、加密状态文件
├─ domain/      预算、需求解析、编辑、SSE、任务状态机
├─ security/    Android Keystore 与 Token 存储
├─ ui/          Compose 页面、组件与 AppViewModel
└─ MainActivity.kt
```

### 已实现能力

- 首次规划、澄清、取消、失败重试和 SSE 恢复。
- 每日行程、七类预算、证据与来源展示。
- 调整 Diff、提案确认、拒绝、版本恢复和冲突处理。
- 长期记忆授权、新增、查看、编辑、删除与清空。
- Keystore AES-GCM 加密本地状态。
- 本地演示模式和在线 API 模式的明确切换与连接诊断。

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

APK 不保存 LLM、高德、数据库、RAG 管理或签名密钥。详细边界见
[隐私说明](../docs/PRIVACY.md)。
