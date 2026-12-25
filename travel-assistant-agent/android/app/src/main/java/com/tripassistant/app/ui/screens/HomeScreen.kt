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
import androidx.compose.material.icons.rounded.AccountBalanceWallet
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Bookmark
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.History
import androidx.compose.material.icons.rounded.Memory
import androidx.compose.material.icons.rounded.Place
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Shield
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.tripassistant.app.domain.model.AppMode
import com.tripassistant.app.domain.model.AppState
import com.tripassistant.app.domain.model.TripPlan
import com.tripassistant.app.ui.components.AppCard
import com.tripassistant.app.ui.components.InfoBanner
import com.tripassistant.app.ui.components.MetricCell
import com.tripassistant.app.ui.components.SectionHeading
import com.tripassistant.app.ui.components.SoftPill
import com.tripassistant.app.ui.components.BannerTone
import com.tripassistant.app.ui.theme.TravelColors
import com.tripassistant.app.ui.formatLocalTime
import com.tripassistant.app.ui.ContractLabels

@Composable
fun HomeScreen(
    state: AppState,
    onPlanNew: () -> Unit,
    onOpenOverview: () -> Unit,
    onOpenBudget: () -> Unit,
    onOpenEdit: () -> Unit,
    onOpenVersions: () -> Unit,
    onOpenMemories: () -> Unit,
    onOpenRag: () -> Unit,
) {
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 18.dp, end = 18.dp, top = 12.dp, bottom = 32.dp),
        verticalArrangement = Arrangement.spacedBy(18.dp),
    ) {
        item {
            Text(
                text = "本次旅行",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.secondary,
                fontWeight = FontWeight.Bold,
            )
            Spacer(Modifier.height(6.dp))
            Text(
                text = if (state.currentTrip == null) "下一程，从这里开始" else "把时间留给风景",
                style = MaterialTheme.typography.displaySmall,
                color = MaterialTheme.colorScheme.onBackground,
            )
            Spacer(Modifier.height(8.dp))
            Text(
                text = if (state.mode == AppMode.DEMO) {
                    "无需密钥，完整体验匿名记忆、受控 RAG、版本调整与离线阅读。"
                } else {
                    "已连接到你的后端；断网时仍可阅读最后确认版本。"
                },
                style = MaterialTheme.typography.bodyLarge,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        val trip = state.currentTrip
        if (trip == null) {
            item {
                AppCard {
                    Icon(
                        Icons.Rounded.Place,
                        contentDescription = null,
                        tint = MaterialTheme.colorScheme.primary,
                        modifier = Modifier.size(34.dp),
                    )
                    Spacer(Modifier.height(12.dp))
                    Text("还没有已确认行程", style = MaterialTheme.typography.titleLarge)
                    Spacer(Modifier.height(6.dp))
                    Text(
                        "填写旅行简报或用自然语言描述想法，Agent 会先确认关键信息，再生成可解释的按日时间线。",
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    Spacer(Modifier.height(16.dp))
                    com.tripassistant.app.ui.components.PrimaryAction(
                        text = "开始规划",
                        onClick = onPlanNew,
                        leadingIcon = Icons.Rounded.Add,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
            }
        } else {
            item { TripHeroCard(trip = trip, state = state, onClick = onOpenOverview) }
            item {
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    QuickTool(
                        title = "调整行程",
                        subtitle = "先看 diff 再确认",
                        icon = Icons.Rounded.Edit,
                        modifier = Modifier.weight(1f),
                        onClick = onOpenEdit,
                    )
                    QuickTool(
                        title = "预算与证据",
                        subtitle = "7 类口径 · RAG",
                        icon = Icons.Rounded.AccountBalanceWallet,
                        modifier = Modifier.weight(1f),
                        onClick = onOpenBudget,
                    )
                }
            }
            item {
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    QuickTool(
                        title = "版本历史",
                        subtitle = "${state.versions.size} 个不可变快照",
                        icon = Icons.Rounded.History,
                        modifier = Modifier.weight(1f),
                        onClick = onOpenVersions,
                    )
                    QuickTool(
                        title = "新建旅行",
                        subtitle = "表单或自然语言",
                        icon = Icons.Rounded.Add,
                        modifier = Modifier.weight(1f),
                        onClick = onPlanNew,
                    )
                }
            }
            item {
                SectionHeading(
                    eyebrow = "Agent system",
                    title = "记忆与知识，都由你掌控",
                    action = "管理",
                    onAction = onOpenMemories,
                )
            }
            item {
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    SystemCard(
                        icon = Icons.Rounded.Memory,
                        label = "长期记忆",
                        value = when {
                            !state.memoryConsent.asked -> "等待首次授权"
                            !state.memoryConsent.granted -> "仅当前会话"
                            else -> "${state.memories.count { it.status == "active" }} 条可用"
                        },
                        detail = if (state.memoryConsent.granted) "可按条编辑、删除、清空" else "拒绝授权也能完整规划",
                        modifier = Modifier.weight(1f),
                        onClick = onOpenMemories,
                    )
                    SystemCard(
                        icon = Icons.Rounded.Bookmark,
                        label = "受控 RAG",
                        value = if (state.ragStatus.localChunks >= 0) "${state.ragStatus.localChunks} 个片段" else "受控索引",
                        detail = if (state.mode == AppMode.DEMO) "本地种子 · 可追溯来源" else ContractLabels.provider(state.ragStatus.activeProvider),
                        modifier = Modifier.weight(1f),
                        onClick = onOpenRag,
                    )
                }
            }
            item {
                AppCard(
                    color = MaterialTheme.colorScheme.primaryContainer,
                    borderColor = Color.Transparent,
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Surface(
                            shape = CircleShape,
                            color = MaterialTheme.colorScheme.surface.copy(alpha = 0.8f),
                            modifier = Modifier.size(42.dp),
                        ) {
                            Box(contentAlignment = Alignment.Center) {
                                Icon(Icons.Rounded.Shield, contentDescription = null, tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(21.dp))
                            }
                        }
                        Spacer(Modifier.width(12.dp))
                        Column {
                            Text("本机已保存，可离线阅读", style = MaterialTheme.typography.titleSmall)
                            Text(
                                "最后更新 ${formatLocalTime(trip.updatedAt)} · 草稿不会覆盖 v${trip.currentVersion}",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onPrimaryContainer.copy(alpha = 0.76f),
                            )
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun TripHeroCard(
    trip: TripPlan,
    state: AppState,
    onClick: () -> Unit,
) {
    val shape = RoundedCornerShape(30.dp)
    Box(
        modifier = Modifier
            .fillMaxWidth()
            .clip(shape)
            .background(
                Brush.linearGradient(
                    colors = listOf(TravelColors.ForestDeep, TravelColors.Forest, Color(0xFF2A5B52)),
                ),
            )
            .clickable(role = Role.Button, onClick = onClick),
    ) {
        Box(
            modifier = Modifier
                .align(Alignment.TopEnd)
                .padding(top = 16.dp, end = 18.dp)
                .size(112.dp)
                .clip(CircleShape)
                .background(TravelColors.Terracotta.copy(alpha = 0.15f)),
        )
        Column(modifier = Modifier.padding(22.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                SoftPill(
                    text = if (trip.demoMode) "演示种子 · 已确认 v${trip.currentVersion}" else "已确认 v${trip.currentVersion}",
                    container = Color.White.copy(alpha = 0.13f),
                    contentColor = Color.White,
                )
                Spacer(Modifier.weight(1f))
                Icon(Icons.Rounded.ChevronRight, contentDescription = "打开行程", tint = Color.White)
            }
            Spacer(Modifier.height(28.dp))
            Text(
                text = trip.destination,
                style = MaterialTheme.typography.labelLarge,
                color = TravelColors.Terracotta,
            )
            Spacer(Modifier.height(4.dp))
            Text(
                text = trip.title,
                style = MaterialTheme.typography.headlineLarge,
                color = Color.White,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
            Spacer(Modifier.height(12.dp))
            Text(
                text = trip.summary,
                style = MaterialTheme.typography.bodyMedium,
                color = Color.White.copy(alpha = 0.82f),
                maxLines = 3,
                overflow = TextOverflow.Ellipsis,
            )
            Spacer(Modifier.height(22.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                HeroMeta(Icons.Rounded.Schedule, trip.dateRange, Modifier.weight(1f))
                HeroMeta(Icons.Rounded.Place, "${trip.travelers} 人同行", Modifier.weight(1f))
            }
            Spacer(Modifier.height(18.dp))
            Surface(
                shape = RoundedCornerShape(18.dp),
                color = Color.White.copy(alpha = 0.1f),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Row(
                    modifier = Modifier.padding(horizontal = 14.dp, vertical = 12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text("下一项", style = MaterialTheme.typography.labelSmall, color = TravelColors.Terracotta)
                        Text(
                            trip.days.firstOrNull()?.items?.firstOrNull()?.let {
                                "${it.startTime} · ${it.title}"
                            } ?: "查看每日安排",
                            style = MaterialTheme.typography.titleSmall,
                            color = Color.White,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                    SoftPill(
                        text = "打开行程",
                        container = TravelColors.Terracotta,
                        contentColor = TravelColors.ForestDeep,
                    )
                }
            }
        }
    }
}

@Composable
private fun HeroMeta(icon: ImageVector, text: String, modifier: Modifier = Modifier) {
    Row(modifier = modifier, verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, contentDescription = null, tint = Color.White.copy(alpha = 0.78f), modifier = Modifier.size(16.dp))
        Spacer(Modifier.width(6.dp))
        Text(
            text,
            color = Color.White.copy(alpha = 0.9f),
            style = MaterialTheme.typography.labelMedium,
            maxLines = 2,
        )
    }
}

@Composable
private fun QuickTool(
    title: String,
    subtitle: String,
    icon: ImageVector,
    modifier: Modifier = Modifier,
    onClick: () -> Unit,
) {
    Surface(
        modifier = modifier.clickable(role = Role.Button, onClick = onClick),
        shape = RoundedCornerShape(22.dp),
        color = MaterialTheme.colorScheme.surface,
        border = androidx.compose.foundation.BorderStroke(0.8.dp, MaterialTheme.colorScheme.outlineVariant),
    ) {
        Column(modifier = Modifier.padding(16.dp)) {
            Surface(
                shape = RoundedCornerShape(13.dp),
                color = MaterialTheme.colorScheme.secondaryContainer,
                modifier = Modifier.size(38.dp),
            ) {
                Box(contentAlignment = Alignment.Center) {
                    Icon(icon, contentDescription = null, tint = MaterialTheme.colorScheme.secondary, modifier = Modifier.size(20.dp))
                }
            }
            Spacer(Modifier.height(12.dp))
            Text(title, style = MaterialTheme.typography.titleMedium)
            Spacer(Modifier.height(2.dp))
            Text(subtitle, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable
private fun SystemCard(
    icon: ImageVector,
    label: String,
    value: String,
    detail: String,
    modifier: Modifier = Modifier,
    onClick: () -> Unit,
) {
    Surface(
        modifier = modifier.clickable(role = Role.Button, onClick = onClick),
        shape = RoundedCornerShape(22.dp),
        color = MaterialTheme.colorScheme.surface,
        border = androidx.compose.foundation.BorderStroke(0.8.dp, MaterialTheme.colorScheme.outlineVariant),
    ) {
        Column(modifier = Modifier.padding(16.dp)) {
            Icon(icon, contentDescription = null, tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(22.dp))
            Spacer(Modifier.height(14.dp))
            Text(label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Spacer(Modifier.height(3.dp))
            Text(value, style = MaterialTheme.typography.titleMedium)
            Spacer(Modifier.height(4.dp))
            Text(detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2)
        }
    }
}
