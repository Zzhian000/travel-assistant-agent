package com.tripassistant.app.ui.screens

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBars
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.DeleteSweep
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.tripassistant.app.domain.model.AppState
import com.tripassistant.app.ui.components.AppCard
import com.tripassistant.app.ui.components.PrimaryAction
import com.tripassistant.app.ui.components.SoftPill
import com.tripassistant.app.ui.formatLocalTime
import com.tripassistant.app.ui.theme.TravelColors

@Composable
fun PendingDeleteScreen(
    state: AppState,
    deleting: Boolean,
    onRetry: () -> Unit,
) {
    val pending = state.pendingDelete ?: return
    BackHandler(enabled = true) { /* Cleanup remains blocked until acknowledged. */ }
    Scaffold(
        modifier = Modifier.fillMaxSize(),
        containerColor = MaterialTheme.colorScheme.background,
        contentWindowInsets = WindowInsets(0, 0, 0, 0),
        topBar = {
            Surface(color = MaterialTheme.colorScheme.background) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .windowInsetsPadding(WindowInsets.statusBars)
                        .height(64.dp)
                        .padding(horizontal = 18.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Box(
                        modifier = Modifier
                            .size(36.dp)
                            .background(MaterialTheme.colorScheme.primary, RoundedCornerShape(12.dp)),
                        contentAlignment = Alignment.Center,
                    ) {
                        Text(
                            "行",
                            color = MaterialTheme.colorScheme.onPrimary,
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.Bold,
                        )
                    }
                    Spacer(Modifier.width(10.dp))
                    Column(modifier = Modifier.weight(1f)) {
                        Text("数据清除", style = MaterialTheme.typography.titleMedium)
                        Text(
                            "行野 · 安全清理队列",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    SoftPill(
                        text = "PENDING_DELETE",
                        container = TravelColors.WarningSoft,
                        contentColor = TravelColors.Warning,
                    )
                }
            }
        },
    ) { innerPadding ->
        LazyColumn(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding),
            contentPadding = PaddingValues(start = 18.dp, end = 18.dp, top = 12.dp, bottom = 36.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            item {
                AppCard(
                    color = TravelColors.WarningSoft.copy(alpha = 0.82f),
                    borderColor = TravelColors.Warning.copy(alpha = 0.28f),
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Box(
                            modifier = Modifier
                                .size(46.dp)
                                .background(
                                    MaterialTheme.colorScheme.surface.copy(alpha = 0.82f),
                                    RoundedCornerShape(16.dp),
                                ),
                            contentAlignment = Alignment.Center,
                        ) {
                            Icon(
                                Icons.Rounded.DeleteSweep,
                                contentDescription = null,
                                tint = TravelColors.Warning,
                            )
                        }
                        Spacer(Modifier.width(12.dp))
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                if (deleting) "正在确认数据清除" else "清除尚未完成",
                                style = MaterialTheme.typography.headlineSmall,
                            )
                            Spacer(Modifier.height(4.dp))
                            Text(
                                if (pending.serverConfirmedAt != null) {
                                    "服务端已确认逻辑清除，正在完成本机销毁与新身份初始化。"
                                } else {
                                    "在服务端给出可核验回执前，旧会话请求持续阻断，本机密文与恢复记录不会提前删除。"
                                },
                                style = MaterialTheme.typography.bodyMedium,
                                color = TravelColors.Warning,
                            )
                        }
                    }
                    if (deleting) {
                        Spacer(Modifier.height(14.dp))
                        LinearProgressIndicator(modifier = Modifier.fillMaxWidth())
                        Spacer(Modifier.height(8.dp))
                        Text(
                            "正在使用首次请求保存的原幂等键重试，不会创建重复清除任务。",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }

            item {
                AppCard {
                    Text("待完成记录", style = MaterialTheme.typography.titleLarge)
                    Spacer(Modifier.height(12.dp))
                    DetailRow("匿名会话", maskSession(pending.sessionId))
                    DetailRow("首次请求", formatPendingTime(pending.requestedAt))
                    DetailRow("已尝试", "${pending.attempts} 次")
                    DetailRow(
                        "最近尝试",
                        pending.lastAttemptAt?.let(::formatPendingTime) ?: "尚未发送清除请求",
                    )
                    pending.lastErrorMessage?.let { message ->
                        Spacer(Modifier.height(10.dp))
                        Text(
                            message,
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.error,
                        )
                    }
                }
            }

            item {
                AppCard(
                    color = MaterialTheme.colorScheme.primaryContainer.copy(alpha = 0.64f),
                    borderColor = Color.Transparent,
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(
                            Icons.Rounded.CloudOff,
                            contentDescription = null,
                            tint = MaterialTheme.colorScheme.primary,
                            modifier = Modifier.size(20.dp),
                        )
                        Spacer(Modifier.width(8.dp))
                        Text("切网与恢复提示", style = MaterialTheme.typography.titleMedium)
                    }
                    Spacer(Modifier.height(10.dp))
                    GuidanceLine("请检查 Wi-Fi 或移动网络；网络恢复、回到应用或冷启动时，会优先自动重试同一幂等键。")
                    GuidanceLine("确认前，规划、记忆、RAG、调整、模式切换与地址修改均被阻断，不继续使用旧匿名会话。")
                    GuidanceLine("确认后，将清除本机密文、临时/备份文件、Token 与 Keystore 密钥，再原子重建全新匿名身份。")
                }
            }

            item {
                PrimaryAction(
                    text = if (deleting) "正在确认清除…" else "使用同一幂等键重试清除",
                    onClick = onRetry,
                    enabled = !deleting,
                    leadingIcon = Icons.Rounded.Refresh,
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(8.dp))
                Text(
                    "重试不会补充或轮换幂等键。若持续失败，请检查网络或后端服务后再次重试。",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}

@Composable
private fun DetailRow(label: String, value: String) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(vertical = 5.dp),
        verticalAlignment = Alignment.Top,
    ) {
        Text(
            label,
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.width(86.dp),
        )
        Text(
            value,
            style = MaterialTheme.typography.bodyMedium,
            modifier = Modifier.weight(1f),
        )
    }
}

@Composable
private fun GuidanceLine(text: String) {
    Row(
        modifier = Modifier.padding(vertical = 5.dp),
        verticalAlignment = Alignment.Top,
    ) {
        Icon(
            Icons.Rounded.Lock,
            contentDescription = null,
            tint = MaterialTheme.colorScheme.primary,
            modifier = Modifier
                .padding(top = 2.dp)
                .size(15.dp),
        )
        Spacer(Modifier.width(8.dp))
        Text(
            text,
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onPrimaryContainer,
            modifier = Modifier.weight(1f),
        )
    }
}

private fun formatPendingTime(value: String): String =
    value.takeIf { it.isNotBlank() }?.let { formatLocalTime(it, includeYear = true) } ?: "未知"

private fun maskSession(value: String): String {
    if (value.length <= 12) return "••••"
    return "${value.take(8)}••••${value.takeLast(4)}"
}
