package com.tripassistant.app.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AccountBalanceWallet
import androidx.compose.material.icons.rounded.Bookmark
import androidx.compose.material.icons.rounded.DirectionsTransit
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.History
import androidx.compose.material.icons.rounded.Hotel
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.Place
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Source
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import coil3.compose.AsyncImage
import com.tripassistant.app.domain.model.ItineraryDay
import com.tripassistant.app.domain.model.ItineraryItem
import com.tripassistant.app.domain.model.TripPlan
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
fun OverviewScreen(
    trip: TripPlan?,
    onPlanNew: () -> Unit,
    onOpenBudget: () -> Unit,
    onOpenEdit: () -> Unit,
    onOpenVersions: () -> Unit,
) {
    if (trip == null) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(18.dp),
        ) {
            AppCard {
                Text("还没有可查看的已确认行程", style = MaterialTheme.typography.headlineSmall)
                Spacer(Modifier.height(8.dp))
                Text("先提交一份旅行简报；草稿会单独保存，不会伪装成已确认版本。")
                Spacer(Modifier.height(16.dp))
                PrimaryAction("新建旅行", onPlanNew, Modifier.fillMaxWidth())
            }
        }
        return
    }
    var selectedDay by remember(trip.tripId, trip.currentVersion) { mutableIntStateOf(1) }
    val day = trip.days.firstOrNull { it.day == selectedDay } ?: trip.days.firstOrNull()
    val evidenceById = remember(trip.evidence) { trip.evidence.associateBy { it.id } }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 18.dp, end = 18.dp, top = 12.dp, bottom = 32.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        item {
            Row(verticalAlignment = Alignment.CenterVertically) {
                SoftPill(
                    text = if (trip.demoMode) "参考数据 · 已确认 v${trip.currentVersion}" else "已确认 v${trip.currentVersion}",
                    container = MaterialTheme.colorScheme.primaryContainer,
                    contentColor = MaterialTheme.colorScheme.onPrimaryContainer,
                )
                Spacer(Modifier.weight(1f))
                Text(
                    "更新 ${formatLocalTime(trip.updatedAt)}",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            Spacer(Modifier.height(14.dp))
            Text(trip.title, style = MaterialTheme.typography.displaySmall)
            Spacer(Modifier.height(8.dp))
            Text(trip.summary, style = MaterialTheme.typography.bodyLarge, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Spacer(Modifier.height(14.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                SoftPill(trip.dateRange, leadingIcon = Icons.Rounded.Schedule)
                SoftPill("${trip.travelers} 人", leadingIcon = Icons.Rounded.Place)
            }
        }
        if (trip.warnings.isNotEmpty()) {
            item {
                InfoBanner(
                    text = trip.warnings.first(),
                    tone = BannerTone.WARNING,
                )
            }
        }
        item {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                trip.days.forEach { eachDay ->
                    val selected = eachDay.day == selectedDay
                    SurfaceDayChip(
                        day = eachDay,
                        selected = selected,
                        onClick = { selectedDay = eachDay.day },
                    )
                }
            }
        }
        if (day != null) {
            item { DayHeader(day) }
            item { DayTimeline(day = day, trip = trip, evidenceById = evidenceById) }
        }
        item {
            SectionHeading(eyebrow = "Stay", title = "住宿区域")
        }
        item {
            AppCard {
                Row(verticalAlignment = Alignment.Top) {
                    Surface(
                        shape = RoundedCornerShape(14.dp),
                        color = MaterialTheme.colorScheme.secondaryContainer,
                        modifier = Modifier.size(42.dp),
                    ) {
                        Box(contentAlignment = Alignment.Center) {
                            Icon(Icons.Rounded.Hotel, contentDescription = null, tint = MaterialTheme.colorScheme.secondary)
                        }
                    }
                    Spacer(Modifier.width(12.dp))
                    Column(modifier = Modifier.weight(1f)) {
                        Text(trip.accommodationArea, style = MaterialTheme.typography.titleMedium)
                        Spacer(Modifier.height(4.dp))
                        Text(trip.accommodationNote, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        Spacer(Modifier.height(8.dp))
                        SoftPill("酒店与价格待自行核实", container = MaterialTheme.colorScheme.surfaceVariant)
                    }
                }
            }
        }
        if (trip.lockedItems.isNotEmpty()) {
            item {
                SectionHeading(eyebrow = "Protected", title = "锁定项")
            }
            item {
                AppCard(color = TravelColors.Sand.copy(alpha = 0.55f), borderColor = TravelColors.Terracotta.copy(alpha = 0.35f)) {
                    trip.lockedItems.forEachIndexed { index, locked ->
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Icon(Icons.Rounded.Lock, contentDescription = null, tint = TravelColors.TerracottaDeep, modifier = Modifier.size(18.dp))
                            Spacer(Modifier.width(10.dp))
                            Text(locked, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
                        }
                        if (index < trip.lockedItems.lastIndex) Spacer(Modifier.height(10.dp))
                    }
                    Spacer(Modifier.height(10.dp))
                    Text(
                        "任何调整提案都不得静默修改这些项目；确认前不会覆盖当前版本。",
                        style = MaterialTheme.typography.bodySmall,
                        color = com.tripassistant.app.ui.theme.TravelColors.Muted,
                    )
                }
            }
        }
        item {
            SectionHeading(eyebrow = "Next", title = "继续探索")
        }
        item {
            PrimaryAction(
                text = "用自然语言调整行程",
                onClick = onOpenEdit,
                leadingIcon = Icons.Rounded.Edit,
                modifier = Modifier.fillMaxWidth(),
            )
            Spacer(Modifier.height(10.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                SecondaryAction(
                    text = "预算与证据",
                    onClick = onOpenBudget,
                    leadingIcon = Icons.Rounded.AccountBalanceWallet,
                    modifier = Modifier.weight(1f),
                )
                SecondaryAction(
                    text = "版本历史",
                    onClick = onOpenVersions,
                    leadingIcon = Icons.Rounded.History,
                    modifier = Modifier.weight(1f),
                )
            }
        }
    }
}

@Composable
private fun SurfaceDayChip(day: ItineraryDay, selected: Boolean, onClick: () -> Unit) {
    val container = if (selected) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.surface
    val content = if (selected) MaterialTheme.colorScheme.onPrimary else MaterialTheme.colorScheme.onSurface
    Column(
        modifier = Modifier
            .clip(RoundedCornerShape(18.dp))
            .background(container)
            .clickable(role = Role.Tab, onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 10.dp),
    ) {
        Text("DAY ${day.day}", style = MaterialTheme.typography.labelSmall, color = content.copy(alpha = if (selected) 0.7f else 0.55f))
        Text(
            day.date.substringBefore(" ·"),
            style = MaterialTheme.typography.labelLarge,
            color = content,
            maxLines = 1,
        )
    }
}

@Composable
private fun DayHeader(day: ItineraryDay) {
    Row(verticalAlignment = Alignment.Bottom) {
        Column(modifier = Modifier.weight(1f)) {
            Text("DAY ${day.day} · ${day.date}", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.secondary)
            Spacer(Modifier.height(4.dp))
            Text(day.title, style = MaterialTheme.typography.headlineMedium)
        }
    }
    Spacer(Modifier.height(6.dp))
    if (day.summary.isNotBlank()) {
        AppCard(
            color = MaterialTheme.colorScheme.primaryContainer.copy(alpha = 0.55f),
            borderColor = Color.Transparent,
            contentPadding = 15.dp,
        ) {
            Text(
                text = "当天安排",
                style = MaterialTheme.typography.labelLarge,
                color = MaterialTheme.colorScheme.primary,
            )
            Spacer(Modifier.height(6.dp))
            Text(
                text = day.summary,
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurface,
            )
        }
    }
}

@Composable
private fun DayTimeline(
    day: ItineraryDay,
    trip: TripPlan,
    evidenceById: Map<String, com.tripassistant.app.domain.model.EvidenceItem>,
) {
    Column(verticalArrangement = Arrangement.spacedBy(0.dp)) {
        day.items.forEachIndexed { index, item ->
            TimelineItem(
                item = item,
                isLast = index == day.items.lastIndex,
                evidenceById = evidenceById,
            )
            item.transitAfter?.let { transit ->
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(start = 78.dp, end = 2.dp, top = 6.dp, bottom = 14.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Box(
                        modifier = Modifier
                            .size(30.dp)
                            .clip(CircleShape)
                            .background(MaterialTheme.colorScheme.primaryContainer),
                        contentAlignment = Alignment.Center,
                    ) {
                        Icon(
                            Icons.Rounded.DirectionsTransit,
                            contentDescription = null,
                            tint = MaterialTheme.colorScheme.primary,
                            modifier = Modifier.size(16.dp),
                        )
                    }
                    Spacer(Modifier.width(9.dp))
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            "${transit.mode} · ${transit.durationMinutes} 分钟${transit.distanceKm?.let { " · %.1f km".format(it) }.orEmpty()}",
                            style = MaterialTheme.typography.labelMedium,
                            color = MaterialTheme.colorScheme.onSurface,
                        )
                        Text(
                            transit.note,
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    SoftPill("时长估算", container = MaterialTheme.colorScheme.surfaceVariant)
                }
            }
        }
    }
}

@Composable
private fun TimelineItem(
    item: ItineraryItem,
    isLast: Boolean,
    evidenceById: Map<String, com.tripassistant.app.domain.model.EvidenceItem>,
) {
    val uriHandler = LocalUriHandler.current
    Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.Top) {
        Column(
            modifier = Modifier.width(66.dp),
            horizontalAlignment = Alignment.End,
        ) {
            Text(
                text = timeBand(item.startTime),
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.secondary,
            )
            Text(item.startTime, style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.Bold)
            Text(item.endTime, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Column(
            modifier = Modifier
                .width(28.dp)
                .padding(top = 4.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Box(
                modifier = Modifier
                    .size(12.dp)
                    .clip(CircleShape)
                    .background(if (item.locked) TravelColors.Terracotta else MaterialTheme.colorScheme.primary),
            )
            if (!isLast && item.transitAfter == null) {
                Box(
                    Modifier
                        .width(2.dp)
                        .height(96.dp)
                        .background(MaterialTheme.colorScheme.outlineVariant),
                )
            }
        }
        Spacer(Modifier.width(2.dp))
        AppCard(
            modifier = Modifier.weight(1f),
            contentPadding = 16.dp,
            color = if (item.locked) TravelColors.Sand.copy(alpha = 0.48f) else MaterialTheme.colorScheme.surface,
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                SoftPill(
                    text = item.category,
                    container = when {
                        item.locked -> TravelColors.Terracotta.copy(alpha = 0.25f)
                        item.category == "餐饮" -> MaterialTheme.colorScheme.secondaryContainer
                        else -> MaterialTheme.colorScheme.primaryContainer
                    },
                    contentColor = if (item.locked) TravelColors.Warning else MaterialTheme.colorScheme.onPrimaryContainer,
                )
                Spacer(Modifier.weight(1f))
                if (item.locked) {
                    Icon(Icons.Rounded.Lock, contentDescription = "锁定项", tint = TravelColors.TerracottaDeep, modifier = Modifier.size(17.dp))
                }
            }
            val imageModel = item.imageUrl ?: item.imageThumbUrl
            if (!imageModel.isNullOrBlank()) {
                Spacer(Modifier.height(12.dp))
                AsyncImage(
                    model = imageModel,
                    contentDescription = "${item.title} 景点图片",
                    contentScale = ContentScale.Crop,
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(172.dp)
                        .clip(RoundedCornerShape(14.dp))
                        .background(MaterialTheme.colorScheme.surfaceVariant),
                )
                Spacer(Modifier.height(6.dp))
                val credit = item.imageCredit
                    ?.takeIf { it.isNotBlank() }
                    ?.let { value -> if (value.contains("Unsplash", ignoreCase = true)) value else "图片：$value · Unsplash" }
                    ?: "图片：Unsplash"
                Text(
                    text = credit,
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.clickable(
                        enabled = !item.imageSourceUrl.isNullOrBlank(),
                    ) {
                        item.imageSourceUrl?.takeIf { it.isNotBlank() }?.let(uriHandler::openUri)
                    },
                )
            }
            Spacer(Modifier.height(10.dp))
            Text(item.title, style = MaterialTheme.typography.titleMedium)
            Spacer(Modifier.height(5.dp))
            Text(item.description, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Spacer(Modifier.height(10.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.Place, contentDescription = null, tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.size(15.dp))
                Spacer(Modifier.width(4.dp))
                Text(item.location, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            if (item.sourceIds.isNotEmpty()) {
                Spacer(Modifier.height(10.dp))
                Row(
                    modifier = Modifier.horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    item.sourceIds.forEach { id ->
                        val label = evidenceById[id]?.title?.take(12) ?: id.take(14)
                        SoftPill(
                            text = label,
                            leadingIcon = Icons.Rounded.Source,
                            onClick = {},
                            container = MaterialTheme.colorScheme.surfaceVariant,
                            contentColor = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }
        }
    }
    if (!isLast && item.transitAfter == null) {
        Spacer(Modifier.height(12.dp))
    }
}

private fun timeBand(value: String): String {
    val hour = value.substringBefore(":").toIntOrNull() ?: return "时间待定"
    return when (hour) {
        in 0..10 -> "上午"
        in 11..13 -> "午间"
        in 14..17 -> "下午"
        else -> "晚上"
    }
}
