# Android 正式 Release 签名与构建

本说明用于构建可通过 GitHub Release 对外分发的正式 APK。正式 Keystore、密码和
`keystore.properties` 永远不进入仓库、APK 或聊天记录。

## 1. 一次性生成正式签名密钥

推荐把密钥保存在仓库外的 `D:\codex_file\keys\`：

```powershell
New-Item -ItemType Directory -Force "D:\codex_file\keys" | Out-Null
& "D:\Andriod Studio\jbr\bin\keytool.exe" `
  -genkeypair `
  -keystore "D:\codex_file\keys\travel-agent-release.jks" `
  -storetype PKCS12 `
  -alias "travel-agent-release" `
  -keyalg RSA `
  -keysize 4096 `
  -validity 10000
```

为 Keystore 和 Key 设置不同的高强度随机密码，并把 Keystore、密码和恢复说明分别备份到
两个安全位置。丢失签名密钥后将无法给已安装用户发布可覆盖升级的 APK。

## 2. 创建仓库外签名属性文件

新建 `D:\codex_file\keys\travel-agent-release.properties`：

```properties
storeFile=D:/codex_file/keys/travel-agent-release.jks
storePassword=<手工填写>
keyAlias=travel-agent-release
keyPassword=<手工填写>
```

不要提交该文件。项目 `.gitignore` 已排除 `.env`、`*.jks`、`*.keystore` 和
`keystore.properties`。

## 3. 注入正式 HTTPS 地址并构建

正式包禁止明文 HTTP。`TRAVEL_API_BASE_URL` 必须是 `https://` 地址，且不能带用户名、
密码、query 或 fragment：

```powershell
$env:JAVA_HOME = "D:\Andriod Studio\jbr"
$env:ANDROID_HOME = "C:\Users\TA1J1J1AN\AppData\Local\Android\Sdk"
$env:ANDROID_SDK_ROOT = $env:ANDROID_HOME
$env:TRAVEL_RELEASE_PROPERTIES = "D:\codex_file\keys\travel-agent-release.properties"
$env:TRAVEL_API_BASE_URL = "https://39.108.174.91/api/v1"

Set-Location "D:\01_ai产品经理\00_作品集\旅游规划agent\travel-assistant-agent\android"
.\scripts\build-release.ps1 `
  -PropertiesFile $env:TRAVEL_RELEASE_PROPERTIES `
  -ApiBaseUrl $env:TRAVEL_API_BASE_URL
```

当前生产使用静态公网 IP 的 Let’s Encrypt 短期证书，不依赖购买域名；若服务器公网 IP
变化，必须同步更新证书配置、服务端 `DOMAIN`/`PUBLIC_BASE_URL` 与 APK 默认地址。

也可以直接用 Gradle：

```powershell
.\gradlew.bat clean verifyReleaseSigningConfig assembleRelease --no-daemon
```

Debug 构建默认仍使用 `http://10.0.2.2:8000/api/v1`，可用
`TRAVEL_DEBUG_BASE_URL` 覆盖。Release 构建缺少四个签名配置时仍能生成 unsigned
产物，但 `verifyReleaseSigningConfig` 会失败，unsigned APK 不得发布。

## 4. 构建后校验

脚本会自动调用 `apksigner` 校验正式签名并输出 APK SHA-256。也可手工复核：

```powershell
& "$env:ANDROID_HOME\build-tools\<版本>\apksigner.bat" verify `
  --verbose `
  --print-certs `
  "app\build\outputs\apk\release\app-release.apk"

Get-FileHash "app\build\outputs\apk\release\app-release.apk" -Algorithm SHA256
```

正式产物只能是：

```text
app\build\outputs\apk\release\app-release.apk
```

`app-release-unsigned.apk` 不是可发布产物。

## 5. GitHub Release 发布边界

发布前确认：

- Release 使用正式签名并通过 `apksigner verify`；
- APK 内没有 LLM、高德、RAG 管理 Token、数据库密码或 Android 签名私钥；
- 曾安装内部 Demo APK 的设备需先卸载；正式签名与 Demo 签名不同，Android 不允许跨签名覆盖安装；
- 只上传 `app-release.apk`、`SHA256SUMS.txt` 和 Release Notes；
- 不提交 `.env`、`keystore.properties`、`.jks`、`.keystore`、`.work/`、本机数据库或日志。

