package com.tripassistant.app.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Cloud
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.DeleteSweep
import androidx.compose.material.icons.rounded.Home
import androidx.compose.material.icons.rounded.Memory
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Security
import androidx.compose.material.icons.rounded.Shield
import androidx.compose.material.icons.rounded.Storage
import androidx.compose.material.icons.rounded.Warning
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.tripassistant.app.BuildConfig
import com.tripassistant.app.domain.model.AppMode
import com.tripassistant.app.domain.model.AppState
import com.tripassistant.app.domain.model.ConnectionStatus
import com.tripassistant.app.domain.model.ProposalStatus
import com.tripassistant.app.ui.components.AppCard
import com.tripassistant.app.ui.components.BannerTone
import com.tripassistant.app.ui.components.InfoBanner
import com.tripassistant.app.ui.components.PrimaryAction
import com.tripassistant.app.ui.components.SecondaryAction
import com.tripassistant.app.ui.components.SectionHeading
import com.tripassistant.app.ui.components.SoftPill
import com.tripassistant.app.ui.theme.TravelColors
import com.tripassistant.app.ui.formatLocalTime

@Composable
fun SettingsScreen(
    state: AppState,
    onSwitchMode: (AppMode) -> Unit,
    onSaveBaseUrl: (String) -> Boolean,
    onRetryConnection: () -> Unit,
    onOpenMemories: () -> Unit,
    onResetIdentity: () -> Unit,
    onArmFailure: () -> Unit,
    onSimulateConflict: () -> Unit,
) {
    var url by remember(state.baseUrl) { mutableStateOf(state.baseUrl) }
    var resetDialog by remember { mutableStateOf(false) }
    val online = state.connection == ConnectionStatus.ONLINE
    val connecting = state.connection == ConnectionStatus.CONNECTING
    val readyProposal = state.proposals.any { it.status == ProposalStatus.READY }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 18.dp, end = 18.dp, top = 12.dp, bottom = 32.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        item {
            Text("数据与设置", style = MaterialTheme.typography.displaySmall)
            Spacer(Modifier.height(7.dp))
            Text(
                "在无密钥的本地演示与真实后端之间切换；当前连接、匿名身份和本机数据边界保持可见。",
                style = MaterialTheme.typography.bodyLarge,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        if (state.errorBanner != null) {
            item {
                InfoBanner(
                    text = state.errorBanner,
                    tone = BannerTone.ERROR,
                    actionLabel = if (state.mode == AppMode.LIVE) "重试连接" else null,
                    onAction = if (state.mode == AppMode.LIVE) onRetryConnection else null,
                    secondaryActionLabel = if (state.mode == AppMode.LIVE) "切回演示模式" else null,
                    onSecondaryAction = if (state.mode == AppMode.LIVE) ({ onSwitchMode(AppMode.DEMO) }) else null,
                )
            }
        }
        item { ConnectionCard(state, online, connecting) }
        item {
            SectionHeading(eyebrow = "Runtime mode", title = "运行模式")
        }
        item {
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                ModeCard(
                    title = "本地演示",
                    subtitle = "零 Key · 完整可演练",
                    icon = Icons.Rounded.Home,
                    selected = state.mode == AppMode.DEMO,
                    modifier = Modifier.weight(1f),
                    onClick = { onSwitchMode(AppMode.DEMO) },
                )
                ModeCard(
                    title = "后端模式",
                    subtitle = "真实后端/记忆/RAG 接口",
                    icon = Icons.Rounded.Cloud,
                    selected = state.mode == AppMode.LIVE,
                    modifier = Modifier.weight(1f),
                    onClick = { onSwitchMode(AppMode.LIVE) },
                )
            }
        }
        item {
            AppCard {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("后端 API 地址", style = MaterialTheme.typography.titleMedium)
                    Spacer(Modifier.weight(1f))
                    SoftPill(if (state.mode == AppMode.DEMO) "将在后端模式生效" else "v1")
                }
                Spacer(Modifier.height(10.dp))
                OutlinedTextField(
                    value = url,
                    onValueChange = { url = it },
                    modifier = Modifier.fillMaxWidth(),
                    label = { Text("Base URL（自动规范到 /api/v1）") },
                    placeholder = { Text(BuildConfig.DEFAULT_BASE_URL) },
                    supportingText = {
                        Text(
                            if (BuildConfig.DEBUG) {
                                "Debug 模拟器默认访问 10.0.2.2；真机请填写可访问的 HTTPS 后端地址。"
                            } else {
                                "正式包默认使用构建时注入的 HTTPS 服务地址，可在此覆盖。"
                            },
                        )
                    },
                    singleLine = true,
                    shape = RoundedCornerShape(16.dp),
                )
                Spacer(Modifier.height(8.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    PrimaryAction(
                        text = if (state.mode == AppMode.LIVE) "保存并重试" else "保存并测试连接",
                        onClick = {
                            if (onSaveBaseUrl(url)) onRetryConnection()
                        },
                        leadingIcon = Icons.Rounded.Refresh,
                        modifier = Modifier.weight(1f),
                    )
                    SecondaryAction(
                        text = "重试",
                        onClick = onRetryConnection,
                        modifier = Modifier.width(92.dp),
                    )
                }
                Spacer(Modifier.height(9.dp))
                Text(
                    "Debug APK 仅对 10.0.2.2 / localhost / 127.0.0.1 显式放行 HTTP；Release 禁止明文。客户端不保存任何模型、地图或搜索供应商 Key。",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
        item {
            SectionHeading(eyebrow = "Anonymous identity", title = "匿名设备身份")
        }
        item {
            AppCard {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Box(
                        modifier = Modifier
                            .size(42.dp)
                            .background(MaterialTheme.colorScheme.primaryContainer, RoundedCornerShape(14.dp)),
                        contentAlignment = Alignment.Center,
                    ) {
                        Icon(Icons.Rounded.Shield, contentDescription = null, tint = MaterialTheme.colorScheme.primary)
                    }
                    Spacer(Modifier.width(11.dp))
                    Column(modifier = Modifier.weight(1f)) {
                        Text("无登录 · 仅匿名设备作用域", style = MaterialTheme.typography.titleMedium)
                        Text("不采集姓名、手机号或真实账号", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
                Spacer(Modifier.height(14.dp))
                IdentityRow("Installation ID", maskId(state.identity.installationId))
                IdentityRow("Session ID", maskId(state.identity.sessionId))
                IdentityRow("匿名 Token", "已保存 · Android Keystore AES-GCM 加密", Icons.Rounded.Security)
                IdentityRow(
                    "有效期",
                    state.identity.tokenExpiresAt.takeIf { it.isNotBlank() }?.let {
                        formatLocalTime(it, includeYear = true)
                    } ?: "待后端轮换",
                )
                Spacer(Modifier.height(12.dp))
                SecondaryAction(
                    text = "清除会话并重置匿名身份",
                    onClick = { resetDialog = true },
                    leadingIcon = Icons.Rounded.DeleteSweep,
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(6.dp))
                Text(
                    if (state.mode == AppMode.LIVE) {
                        "将先加密记录待清除意图，再调用 DELETE /sessions/{id}；未收到有效回执前进入 PENDING_DELETE 阻断态，并用同一幂等键重试。"
                    } else {
                        "本地演示模式会清除本机行程、记忆、草稿、Token，并生成全新安装身份。"
                    },
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
        item {
            SectionHeading(eyebrow = "Local data", title = "离线与本机数据")
        }
        item {
            AppCard {
                val activeMemories = state.memories.count { it.status == "active" }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Rounded.Storage, contentDescription = null, tint = MaterialTheme.colorScheme.primary)
                    Spacer(Modifier.width(10.dp))
                    Column(modifier = Modifier.weight(1f)) {
                        Text("本机快照", style = MaterialTheme.typography.titleMedium)
                        Text(
                            "${state.versions.size} 个已确认版本 · ${state.currentTrip?.days?.sumOf { it.items.size } ?: 0} 个行程项 · ${state.memories.size} 条记忆",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    SoftPill("可离线读")
                }
                Spacer(Modifier.height(12.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(9.dp)) {
                    SoftPill("草稿隔离", leadingIcon = Icons.Rounded.Check)
                    SoftPill("无云备份", leadingIcon = Icons.Rounded.Check)
                    SoftPill("$activeMemories 条可用记忆", leadingIcon = Icons.Rounded.Memory, onClick = onOpenMemories)
                }
                Spacer(Modifier.height(8.dp))
                Text(
                    "未确认提案只保存在候选区；已确认快照与草稿分离写入，冷启动后仍可读取最后确认行程。",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
        item {
            SectionHeading(eyebrow = "Privacy boundary", title = "安全与隐私边界")
        }
        item {
            AppCard(
                color = MaterialTheme.colorScheme.primaryContainer.copy(alpha = 0.68f),
                borderColor = Color.Transparent,
            ) {
                BoundaryRow("客户端零供应商 Key", "模型、地图、天气、搜索与 RAG 管理密钥只在后端 secret 注入。")
                BoundaryRow("日志不输出隐私正文", "匿名 Token、完整简报、记忆正文与原始证据不会写入日志。")
                BoundaryRow("长期记忆显式授权", "拒绝授权仍可规划；删除/清空会覆盖本机持久化与检索结果。")
                BoundaryRow("无登录能力边界", "匿名凭证绑定本机；换机、重装或清除后不可找回，这是无账号模式的安全取舍。")
            }
        }
        if (BuildConfig.DEBUG) {
            item {
                SectionHeading(eyebrow = "Debug only", title = "验收与故障演练")
            }
            item {
                AppCard(
                    color = TravelColors.Sand.copy(alpha = 0.52f),
                    borderColor = TravelColors.Terracotta.copy(alpha = 0.4f),
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Rounded.Warning, contentDescription = null, tint = TravelColors.Warning, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(6.dp))
                        Text("仅 Debug APK 显示，用于验证失败与冲突恢复", style = MaterialTheme.typography.labelMedium, color = TravelColors.Warning)
                    }
                    Spacer(Modifier.height(10.dp))
                    Text(
                        "这些按钮不伪造成功结果：故障演练会让下一次本地演示任务真实进入 failed 状态；冲突演练会先制造一个并发版本。",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    Spacer(Modifier.height(12.dp))
                    SecondaryAction(
                        text = "下次规划在约束校验阶段失败",
                        onClick = onArmFailure,
                        leadingIcon = Icons.Rounded.Warning,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Spacer(Modifier.height(9.dp))
                    SecondaryAction(
                        text = if (readyProposal) "模拟另一设备并发更新（制造 412/冲突）" else "先生成待确认提案，再模拟并发更新",
                        onClick = onSimulateConflict,
                        enabled = readyProposal && state.mode == AppMode.DEMO,
                        leadingIcon = Icons.Rounded.Refresh,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
            }
        }
        item {
            SectionHeading(eyebrow = "About", title = "产品与契约")
        }
        item {
            AppCard {
                Text("行野 · 旅行助手", style = MaterialTheme.typography.titleLarge)
                Spacer(Modifier.height(5.dp))
                Text(
                    "Android ${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE}) · API v1 冻结契约\nKotlin · Jetpack Compose · Material 3 · MVVM/UDF · Navigation Compose",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Spacer(Modifier.height(10.dp))
                Text(
                    "首版只面向 Android 单端，不包含登录、支付、下单、实时票务承诺或跨设备同步。",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }

    if (resetDialog) {
        AlertDialog(
            onDismissRequest = { resetDialog = false },
            title = { Text("清除全部数据并重置身份？") },
            text = {
                Text(
                    if (state.mode == AppMode.LIVE) {
                        "将请求后端删除当前匿名作用域的会话、行程、任务、提案、版本、证据、记忆与缓存。网络或服务暂时失败时，本机会保留加密待清除记录、阻断普通请求，并在冷启动或网络恢复后复用同一幂等键重试；只有服务端确认后才销毁本机密文、临时/备份文件、Token 与 Keystore 密钥并生成新身份。"
                    } else {
                        "将清除本机匿名 Token、行程版本、草稿、提案与长期记忆，并生成新的安装 ID。旧数据无法恢复。"
                    },
                )
            },
            confirmButton = {
                TextButton(onClick = {
                    resetDialog = false
                    onResetIdentity()
                }) { Text("确认清除", color = MaterialTheme.colorScheme.error) }
            },
            dismissButton = { TextButton(onClick = { resetDialog = false }) { Text("取消") } },
        )
    }
}

@Composable
private fun ConnectionCard(state: AppState, online: Boolean, connecting: Boolean) {
    val tint = when {
        state.mode == AppMode.DEMO -> TravelColors.Warning
        online -> TravelColors.Success
        connecting -> TravelColors.Warning
        else -> TravelColors.Error
    }
    val background = when {
        state.mode == AppMode.DEMO -> TravelColors.WarningSoft
        online -> TravelColors.SuccessSoft
        connecting -> TravelColors.WarningSoft
        else -> MaterialTheme.colorScheme.errorContainer
    }
    AppCard(color = background, borderColor = tint.copy(alpha = 0.24f)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(
                when {
                    state.mode == AppMode.DEMO -> Icons.Rounded.Home
                    online -> Icons.Rounded.Cloud
                    else -> Icons.Rounded.CloudOff
                },
                contentDescription = null,
                tint = tint,
                modifier = Modifier.size(24.dp),
            )
            Spacer(Modifier.width(10.dp))
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    when {
                        state.mode == AppMode.DEMO -> "本地演示模式"
                        online -> "后端连接正常"
                        connecting -> "正在连接后端"
                        else -> "后端当前离线"
                    },
                    style = MaterialTheme.typography.titleMedium,
                    color = tint,
                )
                Text(
                    state.connectionInfo.message,
                    style = MaterialTheme.typography.bodySmall,
                    color = tint.copy(alpha = 0.85f),
                )
            }
            state.connectionInfo.latencyMs?.let { latency ->
                SoftPill("${latency} ms", container = MaterialTheme.colorScheme.surface.copy(alpha = 0.72f), contentColor = tint)
            }
        }
        if (state.connectionInfo.checkedAt.isNotBlank()) {
            Spacer(Modifier.height(8.dp))
            Text(
                "检查时间 ${formatLocalTime(state.connectionInfo.checkedAt)}",
                style = MaterialTheme.typography.labelSmall,
                color = tint.copy(alpha = 0.78f),
            )
        }
    }
}

@Composable
private fun ModeCard(
    title: String,
    subtitle: String,
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    selected: Boolean,
    modifier: Modifier = Modifier,
    onClick: () -> Unit,
) {
    AppCard(
        modifier = modifier.clickable(role = Role.Button, onClick = onClick),
        color = if (selected) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.surface,
        borderColor = if (selected) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.outlineVariant,
        contentPadding = 15.dp,
    ) {
        androidx.compose.foundation.layout.Box(
            modifier = Modifier
                .size(40.dp)
                .background(
                    if (selected) Color.White.copy(alpha = 0.14f) else MaterialTheme.colorScheme.primaryContainer,
                    RoundedCornerShape(13.dp),
                ),
            contentAlignment = Alignment.Center,
        ) {
            Icon(
                icon,
                contentDescription = null,
                tint = if (selected) Color.White else MaterialTheme.colorScheme.primary,
                modifier = Modifier.size(21.dp),
            )
        }
        Spacer(Modifier.height(12.dp))
        Text(title, style = MaterialTheme.typography.titleMedium, color = if (selected) Color.White else MaterialTheme.colorScheme.onSurface)
        Spacer(Modifier.height(3.dp))
        Text(
            subtitle,
            style = MaterialTheme.typography.bodySmall,
            color = if (selected) Color.White.copy(alpha = 0.75f) else MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Spacer(Modifier.height(10.dp))
        SoftPill(
            text = if (selected) "当前模式" else "点击切换",
            onClick = null,
            container = if (selected) TravelColors.Terracotta else MaterialTheme.colorScheme.surfaceVariant,
            contentColor = if (selected) TravelColors.ForestDeep else MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
private fun IdentityRow(
    label: String,
    value: String,
    icon: androidx.compose.ui.graphics.vector.ImageVector? = null,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(vertical = 5.dp),
        verticalAlignment = Alignment.Top,
    ) {
        Text(
            label,
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.width(102.dp),
        )
        Row(modifier = Modifier.weight(1f), verticalAlignment = Alignment.CenterVertically) {
            if (icon != null) {
                Icon(icon, contentDescription = null, tint = TravelColors.Success, modifier = Modifier.size(15.dp))
                Spacer(Modifier.width(5.dp))
            }
            Text(value, style = MaterialTheme.typography.bodySmall, fontWeight = FontWeight.Medium)
        }
    }
}

@Composable
private fun BoundaryRow(title: String, body: String) {
    Row(
        modifier = Modifier.padding(vertical = 7.dp),
        verticalAlignment = Alignment.Top,
    ) {
        Box(
            modifier = Modifier
                .padding(top = 4.dp)
                .size(7.dp)
                .background(MaterialTheme.colorScheme.primary, CircleShape),
        )
        Spacer(Modifier.width(10.dp))
        Column {
            Text(title, style = MaterialTheme.typography.titleSmall)
            Text(body, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onPrimaryContainer.copy(alpha = 0.78f))
        }
    }
}

private fun maskId(value: String): String {
    if (value.isBlank()) return "初始化中"
    if (value.length <= 12) return value
    return "${value.take(8)}••••${value.takeLast(4)}"
}
