package com.tripassistant.app.ui.screens

import androidx.compose.foundation.layout.Arrangement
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
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.History
import androidx.compose.material.icons.rounded.RestartAlt
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import com.tripassistant.app.domain.BudgetMath
import com.tripassistant.app.domain.model.PlanVersion
import com.tripassistant.app.domain.model.TripPlan
import com.tripassistant.app.ui.components.AppCard
import com.tripassistant.app.ui.components.PrimaryAction
import com.tripassistant.app.ui.components.SecondaryAction
import com.tripassistant.app.ui.components.SoftPill
import com.tripassistant.app.ui.theme.TravelColors
import com.tripassistant.app.ui.formatLocalTime

@Composable
fun VersionsScreen(
    trip: TripPlan?,
    versions: List<PlanVersion>,
    onRestore: (Int) -> Unit,
    onOpenEdit: () -> Unit,
) {
    if (trip == null) {
        Column(Modifier.padding(18.dp)) {
            AppCard { Text("尚无可查看的版本。") }
        }
        return
    }
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 18.dp, end = 18.dp, top = 12.dp, bottom = 32.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        item {
            Text("版本历史", style = MaterialTheme.typography.displaySmall)
            Spacer(Modifier.height(7.dp))
            Text(
                "已确认版本只增不改。恢复历史内容也会创建新的线性版本，原版本与审计链始终保留。",
                style = MaterialTheme.typography.bodyLarge,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        item {
            AppCard(
                color = MaterialTheme.colorScheme.primaryContainer,
                borderColor = Color.Transparent,
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Rounded.History, contentDescription = null, tint = MaterialTheme.colorScheme.primary)
                    Spacer(Modifier.width(9.dp))
                    Column {
                        Text("${versions.size} 个不可变快照", style = MaterialTheme.typography.titleMedium)
                        Text(
                            "当前生效 v${trip.currentVersion} · 所有恢复都生成 v${trip.currentVersion + 1}+",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onPrimaryContainer.copy(alpha = 0.78f),
                        )
                    }
                }
            }
        }
        items(versions.sortedByDescending { it.version }.size) { index ->
            val version = versions.sortedByDescending { it.version }[index]
            VersionCard(
                version = version,
                isCurrent = version.version == trip.currentVersion,
                onRestore = { onRestore(version.version) },
            )
        }
        if (versions.isEmpty()) {
            item {
                AppCard {
                    Text("当前没有本地历史快照", style = MaterialTheme.typography.titleMedium)
                    Spacer(Modifier.height(5.dp))
                    Text("连接后端后可刷新版本列表；已确认的当前行程仍可离线阅读。")
                }
            }
        }
        item {
            PrimaryAction(
                text = "发起新的调整提案",
                onClick = onOpenEdit,
                leadingIcon = Icons.Rounded.History,
                modifier = Modifier.fillMaxWidth(),
            )
        }
    }
}

@Composable
private fun VersionCard(
    version: PlanVersion,
    isCurrent: Boolean,
    onRestore: () -> Unit,
) {
    val snapshot = version.snapshot
    AppCard(
        borderColor = if (isCurrent) MaterialTheme.colorScheme.primary.copy(alpha = 0.55f) else MaterialTheme.colorScheme.outlineVariant,
        color = if (isCurrent) MaterialTheme.colorScheme.surface else MaterialTheme.colorScheme.surface.copy(alpha = 0.82f),
    ) {
        Row(verticalAlignment = Alignment.Top) {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    SoftPill(
                        text = "v${version.version}",
                        container = if (isCurrent) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.surfaceVariant,
                        contentColor = if (isCurrent) MaterialTheme.colorScheme.onPrimary else MaterialTheme.colorScheme.onSurface,
                    )
                    if (isCurrent) {
                        Spacer(Modifier.width(6.dp))
                        Icon(Icons.Rounded.CheckCircle, contentDescription = "当前版本", tint = TravelColors.Success, modifier = Modifier.size(18.dp))
                    }
                }
            }
            Spacer(Modifier.width(10.dp))
            Column(modifier = Modifier.weight(1f)) {
                Text(snapshot.title, style = MaterialTheme.typography.titleMedium)
                Spacer(Modifier.height(3.dp))
                Text(version.summary, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Spacer(Modifier.height(8.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    SoftPill(sourceLabel(version.source), container = MaterialTheme.colorScheme.surfaceVariant)
                    if (version.restoredFromVersion != null) {
                        SoftPill("恢复自 v${version.restoredFromVersion}", container = TravelColors.Sand, contentColor = TravelColors.Warning)
                    }
                }
                Spacer(Modifier.height(9.dp))
                Text(
                    "${formatLocalTime(version.createdAt)} · 已知支出 ${BudgetMath.formatMoney(snapshot.budget.totalKnown, snapshot.budget.currency)} · 未知 ${snapshot.budget.unknownCount} 项",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Spacer(Modifier.height(10.dp))
                snapshot.days.joinToString("  ·  ") { "D${it.day} ${it.title}" }.let {
                    Text(
                        it,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 3,
                    )
                }
            }
        }
        if (!isCurrent) {
            Spacer(Modifier.height(13.dp))
            SecondaryAction(
                text = "用 v${version.version} 的内容创建新版本",
                onClick = onRestore,
                leadingIcon = Icons.Rounded.RestartAlt,
                modifier = Modifier.fillMaxWidth(),
            )
        }
    }
}

private fun sourceLabel(source: String): String = when (source) {
    "initial_task" -> "首次规划"
    "confirmed_proposal" -> "确认提案"
    "restored_version" -> "恢复生成"
    "concurrent_demo_update" -> "并发演示更新"
    else -> source.replace('_', ' ')
}
