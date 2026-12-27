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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ArrowForward
import androidx.compose.material.icons.rounded.Explore
import androidx.compose.material.icons.rounded.History
import androidx.compose.material.icons.rounded.Place
import androidx.compose.material.icons.rounded.Schedule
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
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.tripassistant.app.domain.model.AppState
import com.tripassistant.app.domain.model.TripPlan
import com.tripassistant.app.ui.components.SoftPill
import com.tripassistant.app.ui.theme.TravelColors

@Composable
fun HomeScreen(
    state: AppState,
    onStartNewTrip: () -> Unit,
    onOpenTrip: (String) -> Unit,
    onOpenHistory: () -> Unit,
) {
    val recentTrip = state.tripHistory.firstOrNull() ?: state.currentTrip
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 20.dp, end = 20.dp, top = 22.dp, bottom = 42.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        item { HomeBrandHeader() }
        if (recentTrip == null) {
            item {
                StartTripCard(
                    title = "请开始您的旅行",
                    subtitle = "告诉我目的地、天数、人数和预算，我来把交通、景点、餐饮与住宿排成一份顺路的行程。",
                    onClick = onStartNewTrip,
                    prominent = true,
                )
            }
        } else {
            item {
                RecentTripCard(
                    trip = recentTrip,
                    onClick = { onOpenTrip(recentTrip.tripId) },
                )
            }
            item {
                StartTripCard(
                    title = "继续安排行程",
                    subtitle = "开启下一段旅程，路线、预算和时间安排交给行野。",
                    onClick = onStartNewTrip,
                    prominent = false,
                )
            }
            item {
                HistoryLibraryCard(
                    count = state.tripHistory.size.coerceAtLeast(1),
                    onClick = onOpenHistory,
                )
            }
        }
    }
}

@Composable
private fun HomeBrandHeader() {
    Column {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(
                modifier = Modifier
                    .size(42.dp)
                    .clip(RoundedCornerShape(14.dp))
                    .background(TravelColors.Forest),
                contentAlignment = Alignment.Center,
            ) {
                Icon(
                    imageVector = Icons.Rounded.Explore,
                    contentDescription = null,
                    tint = Color.White,
                    modifier = Modifier.size(23.dp),
                )
            }
            Spacer(Modifier.width(12.dp))
            Column {
                Text(
                    text = "行野",
                    style = MaterialTheme.typography.headlineLarge,
                    color = TravelColors.ForestDeep,
                    fontWeight = FontWeight.Bold,
                )
                Text(
                    text = "TRAVEL PLANNER",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
        Spacer(Modifier.height(18.dp))
        Text(
            text = "把时间留给风景",
            style = MaterialTheme.typography.titleLarge,
            color = MaterialTheme.colorScheme.onBackground,
        )
        Spacer(Modifier.height(5.dp))
        Text(
            text = "少做攻略，多去感受。",
            style = MaterialTheme.typography.bodyLarge,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
private fun StartTripCard(
    title: String,
    subtitle: String,
    onClick: () -> Unit,
    prominent: Boolean,
) {
    val container = if (prominent) TravelColors.Forest else TravelColors.Paper
    val titleColor = if (prominent) Color.White else TravelColors.ForestDeep
    val bodyColor = if (prominent) Color.White.copy(alpha = 0.78f) else MaterialTheme.colorScheme.onSurfaceVariant
    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(28.dp))
            .clickable(role = Role.Button, onClick = onClick),
        shape = RoundedCornerShape(28.dp),
        color = container,
        border = if (prominent) null else androidx.compose.foundation.BorderStroke(
            1.dp,
            MaterialTheme.colorScheme.outlineVariant,
        ),
    ) {
        Column(
            modifier = Modifier
                .background(
                    if (prominent) {
                        Brush.linearGradient(
                            listOf(TravelColors.ForestDeep, TravelColors.Forest, Color(0xFF27574F)),
                        )
                    } else {
                        Brush.linearGradient(listOf(container, container))
                    },
                )
                .padding(horizontal = 22.dp, vertical = if (prominent) 28.dp else 22.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = title,
                    style = if (prominent) MaterialTheme.typography.headlineMedium else MaterialTheme.typography.titleLarge,
                    color = titleColor,
                    modifier = Modifier.weight(1f),
                )
                Icon(
                    imageVector = Icons.Rounded.ArrowForward,
                    contentDescription = "进入$title",
                    tint = if (prominent) TravelColors.Terracotta else TravelColors.Forest,
                )
            }
            Spacer(Modifier.height(12.dp))
            Text(
                text = subtitle,
                style = MaterialTheme.typography.bodyLarge,
                color = bodyColor,
            )
        }
    }
}

@Composable
private fun RecentTripCard(
    trip: TripPlan,
    onClick: () -> Unit,
) {
    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(28.dp))
            .clickable(role = Role.Button, onClick = onClick),
        shape = RoundedCornerShape(28.dp),
        color = MaterialTheme.colorScheme.surface,
        border = androidx.compose.foundation.BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
    ) {
        Column(modifier = Modifier.padding(22.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = "最近行程安排",
                    style = MaterialTheme.typography.labelLarge,
                    color = MaterialTheme.colorScheme.secondary,
                )
                Spacer(Modifier.weight(1f))
                SoftPill(
                    text = trip.destination.ifBlank { "行程" },
                    leadingIcon = Icons.Rounded.Place,
                    container = MaterialTheme.colorScheme.primaryContainer,
                    contentColor = MaterialTheme.colorScheme.onPrimaryContainer,
                )
            }
            Spacer(Modifier.height(12.dp))
            Text(
                text = trip.title,
                style = MaterialTheme.typography.headlineSmall,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
            Spacer(Modifier.height(8.dp))
            Text(
                text = trip.summary,
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 3,
                overflow = TextOverflow.Ellipsis,
            )
            Spacer(Modifier.height(16.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                SoftPill(
                    text = trip.dateRange,
                    leadingIcon = Icons.Rounded.Schedule,
                    container = MaterialTheme.colorScheme.surfaceVariant,
                )
                SoftPill(
                    text = "${trip.travelers} 人",
                    container = MaterialTheme.colorScheme.surfaceVariant,
                )
            }
            Spacer(Modifier.height(12.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = "打开完整行程",
                    style = MaterialTheme.typography.labelLarge,
                    color = MaterialTheme.colorScheme.primary,
                )
                Spacer(Modifier.weight(1f))
                Icon(
                    imageVector = Icons.Rounded.ArrowForward,
                    contentDescription = null,
                    tint = MaterialTheme.colorScheme.primary,
                    modifier = Modifier.size(20.dp),
                )
            }
        }
    }
}

@Composable
private fun HistoryLibraryCard(
    count: Int,
    onClick: () -> Unit,
) {
    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(24.dp))
            .clickable(role = Role.Button, onClick = onClick),
        shape = RoundedCornerShape(24.dp),
        color = TravelColors.Sand.copy(alpha = 0.62f),
        border = androidx.compose.foundation.BorderStroke(1.dp, TravelColors.Terracotta.copy(alpha = 0.35f)),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 20.dp, vertical = 20.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Box(
                modifier = Modifier
                    .size(46.dp)
                    .clip(RoundedCornerShape(15.dp))
                    .background(TravelColors.Terracotta.copy(alpha = 0.22f)),
                contentAlignment = Alignment.Center,
            ) {
                Icon(
                    imageVector = Icons.Rounded.History,
                    contentDescription = null,
                    tint = TravelColors.TerracottaDeep,
                )
            }
            Spacer(Modifier.width(14.dp))
            Column(modifier = Modifier.weight(1f)) {
                Text("行程安排库", style = MaterialTheme.typography.titleLarge)
                Spacer(Modifier.height(3.dp))
                Text(
                    text = "$count 份历史行程 · 查看目的地、日期与预算",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            Icon(
                imageVector = Icons.Rounded.ArrowForward,
                contentDescription = "打开行程安排库",
                tint = TravelColors.TerracottaDeep,
            )
        }
    }
}
