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
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Bookmark
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Source
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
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
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import com.tripassistant.app.domain.BudgetMath
import com.tripassistant.app.domain.model.BudgetCertainty
import com.tripassistant.app.domain.model.BudgetSummary
import com.tripassistant.app.domain.model.EvidenceItem
import com.tripassistant.app.domain.model.RagHit
import com.tripassistant.app.domain.model.RagSearchState
import com.tripassistant.app.domain.model.RagStatus
import com.tripassistant.app.domain.model.TripPlan
import com.tripassistant.app.ui.components.AppCard
import com.tripassistant.app.ui.components.BannerTone
import com.tripassistant.app.ui.components.InfoBanner
import com.tripassistant.app.ui.components.SectionHeading
import com.tripassistant.app.ui.components.SoftPill
import com.tripassistant.app.ui.theme.TravelColors
import com.tripassistant.app.ui.formatLocalTime
import com.tripassistant.app.ui.ContractLabels

@Composable
fun BudgetScreen(
    trip: TripPlan?,
    ragStatus: RagStatus,
    ragSearch: RagSearchState,
    errorBanner: String?,
    onSearchRag: (String) -> Unit,
    onRetryConnection: () -> Unit,
    onSwitchDemo: () -> Unit,
) {
    if (trip == null) {
        Column(Modifier.padding(18.dp)) {
            AppCard { Text("尚无可核对的预算与证据。") }
        }
        return
    }
    var query by remember(ragSearch.query) { mutableStateOf(ragSearch.query) }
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
        item {
            SectionHeading(eyebrow = "Controlled RAG", title = "知识库检索")
        }
        item {
            AppCard(
                color = MaterialTheme.colorScheme.primaryContainer.copy(alpha = 0.72f),
                borderColor = Color.Transparent,
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Box(
                        modifier = Modifier
                            .size(40.dp)
                            .clip(CircleShape)
                            .background(MaterialTheme.colorScheme.surface),
                        contentAlignment = Alignment.Center,
                    ) {
                        Icon(Icons.Rounded.Bookmark, contentDescription = null, tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(20.dp))
                    }
                    Spacer(Modifier.width(11.dp))
                    Column(modifier = Modifier.weight(1f)) {
                        Text(ContractLabels.provider(ragStatus.activeProvider), style = MaterialTheme.typography.titleMedium)
                        Text(
                            if (ragStatus.localDocuments >= 0 && ragStatus.localChunks >= 0) {
                                "${ragStatus.localDocuments} 个文档 · ${ragStatus.localChunks} 个片段 · ${if (ragStatus.degraded) "降级检索" else "检索可用"}"
                            } else {
                                "受控索引${if (ragStatus.configured) "已就绪" else "未就绪"} · 片段数以检索结果为准 · ${if (ragStatus.degraded) "降级模式" else "检索可用"}"
                            },
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onPrimaryContainer.copy(alpha = 0.75f),
                        )
                    }
                    SoftPill(if (ragStatus.configured) "就绪" else "未配置")
                }
                if (ragStatus.warnings.isNotEmpty()) {
                    Spacer(Modifier.height(10.dp))
                    Text(
                        ragStatus.warnings.first(),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onPrimaryContainer.copy(alpha = 0.78f),
                    )
                }
            }
        }
        item {
            AppCard {
                OutlinedTextField(
                    value = query,
                    onValueChange = { query = it },
                    modifier = Modifier.fillMaxWidth(),
                    label = { Text("搜索受控知识库") },
                    placeholder = { Text("例如：西湖雨天室内备选、杭州东站怎么去湖滨") },
                    leadingIcon = { Icon(Icons.Rounded.Search, contentDescription = null) },
                    singleLine = true,
                    shape = RoundedCornerShape(17.dp),
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                    keyboardActions = KeyboardActions(onSearch = { if (query.isNotBlank()) onSearchRag(query) }),
                )
                Spacer(Modifier.height(10.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    SoftPill("雨天室内备选", onClick = {
                        query = "雨天室内备选"
                        onSearchRag(query)
                    })
                    SoftPill("交通接驳", onClick = {
                        query = "杭州东站 交通接驳"
                        onSearchRag(query)
                    })
                    SoftPill("预算口径", onClick = {
                        query = "七类预算口径"
                        onSearchRag(query)
                    })
                }
                Spacer(Modifier.height(10.dp))
                com.tripassistant.app.ui.components.PrimaryAction(
                    text = if (ragSearch.loading) "正在检索…" else "检索并显示引用",
                    onClick = { onSearchRag(query) },
                    enabled = query.isNotBlank() && !ragSearch.loading,
                    leadingIcon = Icons.Rounded.Search,
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        }
        if (ragSearch.loading) {
            item {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.Center,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    CircularProgressIndicator(modifier = Modifier.size(22.dp), strokeWidth = 2.5.dp)
                    Spacer(Modifier.width(10.dp))
                    Text("正在检索并核对来源…", style = MaterialTheme.typography.bodyMedium)
                }
            }
        }
        if (ragSearch.searched && !ragSearch.loading) {
            if (ragSearch.hits.isEmpty()) {
                item {
                    AppCard {
                        Text("未检索到受控片段", style = MaterialTheme.typography.titleMedium)
                        Spacer(Modifier.height(4.dp))
                        Text(
                            "知识库不会为未覆盖内容编造答案；请换一个关键词，或在真实模式中配置后端 RAG。",
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }
            items(ragSearch.hits.size) { index ->
                RagHitCard(ragSearch.hits[index], Modifier.padding(bottom = 10.dp))
            }
            if (ragSearch.warnings.isNotEmpty()) {
                item {
                    InfoBanner(ragSearch.warnings.joinToString("；"), BannerTone.WARNING)
                }
            }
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

@Composable
private fun RagHitCard(hit: RagHit, modifier: Modifier = Modifier) {
    AppCard(modifier = modifier, contentPadding = 16.dp) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            SoftPill(
                text = if (hit.isDemoSeed) "seed_demo" else hit.provider,
                container = if (hit.isDemoSeed) TravelColors.Sand else MaterialTheme.colorScheme.primaryContainer,
                contentColor = if (hit.isDemoSeed) TravelColors.Warning else MaterialTheme.colorScheme.primary,
            )
            Spacer(Modifier.weight(1f))
            Text(
                "相关度 ${(hit.score.coerceIn(0.0, 1.0) * 100).toInt()}%",
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Spacer(Modifier.height(10.dp))
        Text(hit.title, style = MaterialTheme.typography.titleMedium)
        Spacer(Modifier.height(5.dp))
        Text(hit.snippet, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Spacer(Modifier.height(10.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Rounded.Source, contentDescription = null, modifier = Modifier.size(15.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
            Spacer(Modifier.width(5.dp))
            Text(hit.source, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Text("引用 ${hit.chunkId} · ${hit.documentId}", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.secondary)
    }
}
