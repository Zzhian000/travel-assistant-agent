package com.tripassistant.app.ui.screens

import androidx.compose.foundation.background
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
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material.icons.rounded.Source
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.tripassistant.app.domain.BudgetMath
import com.tripassistant.app.domain.model.BudgetCertainty
import com.tripassistant.app.domain.model.BudgetSummary
import com.tripassistant.app.domain.model.EvidenceItem
import com.tripassistant.app.domain.model.TripPlan
import com.tripassistant.app.ui.components.AppCard
import com.tripassistant.app.ui.components.BannerTone
import com.tripassistant.app.ui.components.InfoBanner
import com.tripassistant.app.ui.components.SectionHeading
import com.tripassistant.app.ui.components.SoftPill
import com.tripassistant.app.ui.theme.TravelColors
import com.tripassistant.app.ui.formatLocalTime

@Composable
fun BudgetScreen(
    trip: TripPlan?,
    errorBanner: String?,
    onRetryConnection: () -> Unit,
    onSwitchDemo: () -> Unit,
) {
    if (trip == null) {
        Column(Modifier.padding(18.dp)) {
            AppCard { Text("尚无可核对的预算与证据。") }
        }
        return
    }
    val budget = trip.budget
    val limit = budget.limit
    val known = budget.totalKnown
    val ratio = if (limit != null && limit > 0) (known / limit).toFloat().coerceIn(0f, 1f) else 0f

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 18.dp, end = 18.dp, top = 12.dp, bottom = 32.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        item {
            Text("预算与证据", style = MaterialTheme.typography.displaySmall)
            Spacer(Modifier.height(7.dp))
            Text(
                "七类预算口径固定透明；未知价格显示“待核实”，不会折算成 0 元。所有行程事实都能回看来源与有效期。",
                style = MaterialTheme.typography.bodyLarge,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        if (errorBanner != null) {
            item {
                InfoBanner(
                    errorBanner,
                    BannerTone.ERROR,
                    actionLabel = "重试连接",
                    onAction = onRetryConnection,
                    secondaryActionLabel = "切回演示",
                    onSecondaryAction = onSwitchDemo,
                )
            }
        }
        item { BudgetHero(budget = budget, ratio = ratio) }
        item {
            SectionHeading(eyebrow = "Seven categories", title = "预算七分类")
        }
        items(budget.categories.size) { index ->
            val category = budget.categories[index]
            AppCard(
                contentPadding = 15.dp,
                modifier = Modifier.padding(bottom = 10.dp),
            ) {
                Row(verticalAlignment = Alignment.Top) {
                    Box(
                        modifier = Modifier
                            .size(38.dp)
                            .clip(RoundedCornerShape(12.dp))
                            .background(
                                if (category.certainty == BudgetCertainty.UNKNOWN) TravelColors.WarningSoft
                                else MaterialTheme.colorScheme.primaryContainer,
                            ),
                        contentAlignment = Alignment.Center,
                    ) {
                        Text(
                            "${index + 1}",
                            style = MaterialTheme.typography.labelLarge,
                            color = if (category.certainty == BudgetCertainty.UNKNOWN) TravelColors.Warning else MaterialTheme.colorScheme.primary,
                            fontWeight = FontWeight.Bold,
                        )
                    }
                    Spacer(Modifier.width(12.dp))
                    Column(modifier = Modifier.weight(1f)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(category.label, style = MaterialTheme.typography.titleMedium)
                            Spacer(Modifier.weight(1f))
                            Text(
                                if (category.certainty == BudgetCertainty.UNKNOWN) "待核实" else BudgetMath.formatMoney(category.amount, budget.currency),
                                style = MaterialTheme.typography.titleMedium,
                                color = if (category.certainty == BudgetCertainty.UNKNOWN) TravelColors.Warning else MaterialTheme.colorScheme.onSurface,
                            )
                        }
                        Spacer(Modifier.height(4.dp))
                        Text(category.note, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        Spacer(Modifier.height(8.dp))
                        SoftPill(
                            text = when (category.certainty) {
                                BudgetCertainty.UNKNOWN -> "未知 · 不计入已知合计"
                                BudgetCertainty.ESTIMATED -> "估算 · 出发前复核"
                                BudgetCertainty.CONFIRMED -> "已知口径"
                            },
                            container = when (category.certainty) {
                                BudgetCertainty.UNKNOWN -> TravelColors.WarningSoft
                                BudgetCertainty.ESTIMATED -> MaterialTheme.colorScheme.secondaryContainer
                                BudgetCertainty.CONFIRMED -> MaterialTheme.colorScheme.primaryContainer
                            },
                            contentColor = when (category.certainty) {
                                BudgetCertainty.UNKNOWN -> TravelColors.Warning
                                BudgetCertainty.ESTIMATED -> MaterialTheme.colorScheme.secondary
                                BudgetCertainty.CONFIRMED -> MaterialTheme.colorScheme.primary
                            },
                        )
                    }
                }
            }
        }
        item {
            SectionHeading(eyebrow = "Evidence ledger", title = "来源与更新时间")
        }
        items(trip.evidence.size) { index ->
            EvidenceCard(
                item = trip.evidence[index],
                modifier = Modifier.padding(bottom = 10.dp),
            )
        }
    }
}
@Composable
private fun BudgetHero(budget: BudgetSummary, ratio: Float) {
    val shape = RoundedCornerShape(28.dp)
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(shape)
            .background(
                Brush.linearGradient(
                    listOf(TravelColors.ForestDeep, TravelColors.Forest),
                ),
            )
            .padding(20.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("预算边界", style = MaterialTheme.typography.labelMedium, color = Color.White.copy(alpha = 0.72f))
            Spacer(Modifier.weight(1f))
            SoftPill(
                if (budget.unknownCount > 0) "${budget.unknownCount} 项未知" else "七类已明确",
                container = if (budget.unknownCount > 0) TravelColors.Terracotta else Color.White.copy(alpha = 0.14f),
                contentColor = if (budget.unknownCount > 0) TravelColors.ForestDeep else Color.White,
            )
        }
        Spacer(Modifier.height(18.dp))
        Text(
            BudgetMath.formatMoney(budget.limit, budget.currency),
            style = MaterialTheme.typography.displayMedium,
            color = Color.White,
        )
        Text("用户设定的预算上限", style = MaterialTheme.typography.bodySmall, color = Color.White.copy(alpha = 0.68f))
        Spacer(Modifier.height(18.dp))
        LinearProgressIndicator(
            progress = { ratio },
            modifier = Modifier
                .fillMaxWidth()
                .height(7.dp)
                .clip(CircleShape),
            color = TravelColors.Terracotta,
            trackColor = Color.White.copy(alpha = 0.16f),
        )
        Spacer(Modifier.height(16.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(16.dp)) {
            HeroBudgetMetric(
                label = "已知支出合计",
                value = BudgetMath.formatMoney(budget.totalKnown, budget.currency),
                supporting = "仅汇总已知/估算项",
                modifier = Modifier.weight(1f),
            )
            HeroBudgetMetric(
                label = if (budget.unknownCount > 0) "已知余量" else "预算余量",
                value = budget.remainingKnown?.let { BudgetMath.formatMoney(it, budget.currency) } ?: "待预算",
                supporting = if (budget.unknownCount > 0) "是否超预算仍待核实" else "可用于新增安排",
                modifier = Modifier.weight(1f),
            )
        }
        if (budget.unknownCount > 0) {
            Spacer(Modifier.height(14.dp))
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(14.dp))
                    .background(Color.White.copy(alpha = 0.1f))
                    .padding(horizontal = 12.dp, vertical = 9.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(Icons.Rounded.Info, contentDescription = null, tint = TravelColors.Terracotta, modifier = Modifier.size(17.dp))
                Spacer(Modifier.width(7.dp))
                Text(
                    "${budget.unknownCount} 项价格未知，因此不判定“在预算内”。",
                    style = MaterialTheme.typography.bodySmall,
                    color = Color.White.copy(alpha = 0.88f),
                )
            }
        }
    }
}
@Composable
private fun HeroBudgetMetric(
    label: String,
    value: String,
    supporting: String,
    modifier: Modifier = Modifier,
) {
    Column(modifier = modifier) {
        Text(label, style = MaterialTheme.typography.labelSmall, color = Color.White.copy(alpha = 0.65f))
        Spacer(Modifier.height(3.dp))
        Text(value, style = MaterialTheme.typography.titleLarge, color = Color.White)
        Text(supporting, style = MaterialTheme.typography.labelSmall, color = Color.White.copy(alpha = 0.58f))
    }
}

@Composable
private fun EvidenceCard(item: EvidenceItem, modifier: Modifier = Modifier) {
    AppCard(modifier = modifier, contentPadding = 16.dp) {
        Row(verticalAlignment = Alignment.Top) {
            Box(
                modifier = Modifier
                    .size(36.dp)
                    .clip(RoundedCornerShape(11.dp))
                    .background(MaterialTheme.colorScheme.surfaceVariant),
                contentAlignment = Alignment.Center,
            ) {
                Icon(Icons.Rounded.Source, contentDescription = null, tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(18.dp))
            }
            Spacer(Modifier.width(10.dp))
            Column(modifier = Modifier.weight(1f)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(item.title, style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f))
                    SoftPill(
                        text = if (item.isDemoSeed) "演示种子" else "用户/规则",
                        container = if (item.isDemoSeed) TravelColors.Sand else MaterialTheme.colorScheme.primaryContainer,
                        contentColor = if (item.isDemoSeed) TravelColors.Warning else MaterialTheme.colorScheme.primary,
                    )
                }
                Spacer(Modifier.height(7.dp))
                Text(item.excerpt, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Spacer(Modifier.height(10.dp))
                Text(
                    "${item.source} · 置信 ${(item.confidence * 100).toInt()}%",
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurface,
                )
                Spacer(Modifier.height(2.dp))
                Text(
                    "检索 ${formatLocalTime(item.retrievedAt)} · 有效期 ${item.validUntil?.take(10) ?: "长期/待定"}",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Spacer(Modifier.height(8.dp))
                Text(
                    "引用 ${item.id}",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.secondary,
                )
            }
        }
    }
}
