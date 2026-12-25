# 发布包

本目录保存 Android 发布包、校验值和安装说明。GitHub Release 只发布正式签名的 v1.0.0 APK；
Demo APK 仅保留作离线演示与回归对照。

| 文件 | 说明 |
| --- | --- |
| [travel-assistant-agent-v1.0.0.apk](travel-assistant-agent-v1.0.0.apk) | 正式签名 Release APK；默认连接 `https://39.108.174.91/api/v1`，RSA-4096，APK Signature Scheme v2/v3 已验证 |
| [正式版安装与使用说明.md](正式版安装与使用说明.md) | 正式 APK 安装、联网、隐私和已知边界 |
| [旅游规划agent-demo-v1.0.0.apk](旅游规划agent-demo-v1.0.0.apk) | 历史内部 Demo 签名 APK，零 Key 离线演示；不要用于覆盖正式版 |
| [SHA256SUMS.txt](SHA256SUMS.txt) | 两个 APK 的 SHA-256 校验值 |
| [安装与使用说明.md](安装与使用说明.md) | 历史 Demo APK 的安装与演示路径 |

正式包与 Demo 包签名不同，已安装 Demo 的设备需先卸载，再安装正式包。正式签名密钥、密码和
恢复材料只保存在仓库外，不随 GitHub Release 分发。

当前已知限制：生产 LLM 外部端点可能超时，此时任务会显式标记降级并回退确定性规划；高德
Web POI/路线、Open-Meteo 天气与本地 BM25 知识检索仍分别保留真实或受控来源标记。
