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
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.RestartAlt
import androidx.compose.material.icons.rounded.Send
import androidx.compose.material.icons.rounded.Warning
import androidx.compose.material3.AssistChip
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.tripassistant.app.domain.model.AppMode
import com.tripassistant.app.domain.model.ChangeDiff
import com.tripassistant.app.domain.model.ChangeProposal
import com.tripassistant.app.domain.model.DiffKind
import com.tripassistant.app.domain.model.ProposalStatus
import com.tripassistant.app.domain.model.TripPlan
import com.tripassistant.app.ui.components.AppCard
import com.tripassistant.app.ui.components.BannerTone
import com.tripassistant.app.ui.components.InfoBanner
import com.tripassistant.app.ui.components.PrimaryAction
import com.tripassistant.app.ui.components.SecondaryAction
import com.tripassistant.app.ui.components.SectionHeading
import com.tripassistant.app.ui.components.SoftPill
import com.tripassistant.app.ui.theme.TravelColors

@Composable
fun EditScreen(
    trip: TripPlan?,
    proposals: List<ChangeProposal>,
    mode: AppMode,
    errorBanner: String?,
    onSubmitInstruction: (String) -> Unit,
    onConfirm: (String) -> Unit,
    onReject: (String) -> Unit,
    onRebase: (String) -> Unit,
    onRestoreVersion: (Int) -> Unit,
    onSimulateConflict: () -> Unit,
    onOpenVersions: () -> Unit,
) {
    if (trip == null) {
        Column(Modifier.padding(18.dp)) {
            AppCard { Text("还没有可以调整的已确认行程。") }
        }
        return
    }
    val tripProposals = proposals.filter { it.tripId == trip.tripId }
    val active = tripProposals
        .filter { it.status in setOf(ProposalStatus.GENERATING, ProposalStatus.READY, ProposalStatus.CONFLICT, ProposalStatus.FAILED) }
        .maxByOrNull { it.createdAt }
    val lastConfirmed = tripProposals.lastOrNull { it.status == ProposalStatus.CONFIRMED }
    var instruction by rememberSaveable(trip.tripId, trip.currentVersion) {
        mutableStateOf(active?.instruction.orEmpty())
    }
    val quickPrompts = listOf(
        "把第二天下午改成室内活动，其他安排尽量不动",
        "预算降到 5200 元",
        "第三天放慢节奏，多一点休息",
    )

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 18.dp, end = 18.dp, top = 12.dp, bottom = 32.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        item {
            Row(verticalAlignment = Alignment.CenterVertically) {
                SoftPill(
                    text = "当前已确认 v${trip.currentVersion}",
                    leadingIcon = Icons.Rounded.Lock,
                    container = MaterialTheme.colorScheme.primaryContainer,
                    contentColor = MaterialTheme.colorScheme.primary,
                )
                Spacer(Modifier.weight(1f))
                TextButton(onClick = onOpenVersions) { Text("版本历史") }
            }
            Spacer(Modifier.height(8.dp))
            Text("调整，不直接覆盖", style = MaterialTheme.typography.displaySmall)
            Spacer(Modifier.height(7.dp))
            Text(
                "先形成 ChangeProposal，逐项查看前后差异与预算影响；只有你确认后，才会原子提交为新版本。",
                style = MaterialTheme.typography.bodyLarge,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        if (errorBanner != null) {
            item { InfoBanner(errorBanner, BannerTone.ERROR) }
        }
        item {
            AppCard {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    SoftPill(
                        text = "不可变基线 v${trip.currentVersion}",
                        container = MaterialTheme.colorScheme.surfaceVariant,
                    )
                    Spacer(Modifier.weight(1f))
                    Text(
                        "当前仍生效",
                        style = MaterialTheme.typography.labelMedium,
                        color = TravelColors.Success,
                    )
                }
                Spacer(Modifier.height(12.dp))
                Text(trip.title, style = MaterialTheme.typography.titleLarge)
                Spacer(Modifier.height(4.dp))
                Text(
                    "${trip.dateRange} · ${trip.budget.categories.size} 类预算 · ${trip.lockedItems.size} 个锁定项",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Spacer(Modifier.height(10.dp))
                Text(
                    trip.days.firstOrNull()?.summary.orEmpty(),
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
        if (lastConfirmed != null && active == null && trip.currentVersion > lastConfirmed.baseVersion) {
            item {
                AppCard(
                    color = TravelColors.SuccessSoft,
                    borderColor = TravelColors.Success.copy(alpha = 0.28f),
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Rounded.Check, contentDescription = null, tint = TravelColors.Success)
                        Spacer(Modifier.width(8.dp))
                        Column(modifier = Modifier.weight(1f)) {
                            Text("上次调整已提交为 v${trip.currentVersion}", style = MaterialTheme.typography.titleSmall, color = TravelColors.Success)
                            Text(lastConfirmed.instruction, style = MaterialTheme.typography.bodySmall, maxLines = 1)
                        }
                        TextButton(onClick = { onRestoreVersion(lastConfirmed.baseVersion) }) {
                            Icon(Icons.Rounded.RestartAlt, contentDescription = null, modifier = Modifier.size(17.dp))
                            Spacer(Modifier.width(4.dp))
                            Text("撤销")
                        }
                    }
                }
            }
        }
        if (active == null) {
            item {
                SectionHeading(eyebrow = "Change proposal", title = "描述你想怎么改")
            }
            item {
                AppCard {
                    OutlinedTextField(
                        value = instruction,
                        onValueChange = { instruction = it },
                        modifier = Modifier.fillMaxWidth(),
                        minLines = 3,
                        maxLines = 6,
                        label = { Text("调整指令") },
                        placeholder = { Text("例如：把第二天下午改成室内活动，其他安排尽量不动") },
                        leadingIcon = { Icon(Icons.Rounded.Edit, contentDescription = null) },
                        shape = RoundedCornerShape(17.dp),
                    )
                    Spacer(Modifier.height(10.dp))
                    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        quickPrompts.forEach { prompt ->
                            SoftPill(
                                text = prompt,
                                leadingIcon = Icons.Rounded.AutoAwesome,
                                onClick = { instruction = prompt },
                            )
                        }
                    }
                    Spacer(Modifier.height(14.dp))
                    PrimaryAction(
                        text = "生成调整提案",
                        onClick = { onSubmitInstruction(instruction) },
                        enabled = instruction.isNotBlank(),
                        leadingIcon = Icons.Rounded.Send,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Spacer(Modifier.height(8.dp))
                    Text(
                        "快路径：预算数值与常见室内/慢节奏替换由确定性规则计算，不调用模型；只产生提案，不提交版本。",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        } else {
            item {
                SectionHeading(eyebrow = "Proposal diff", title = proposalTitle(active))
            }
            item { ProposalStatusCard(active, trip) }
            if (active.status == ProposalStatus.READY || active.status == ProposalStatus.CONFLICT) {
                if (active.diff.isNotEmpty()) {
                    items(active.diff.size) { index ->
                        DiffCard(active.diff[index], Modifier.padding(bottom = 10.dp))
                    }
                }
                if (active.validationNotes.isNotEmpty()) {
                    item {
                        AppCard(
                            color = TravelColors.SuccessSoft.copy(alpha = 0.72f),
                            borderColor = TravelColors.Success.copy(alpha = 0.2f),
                        ) {
                            Text("约束校验", style = MaterialTheme.typography.titleSmall, color = TravelColors.Success)
                            Spacer(Modifier.height(6.dp))
                            active.validationNotes.forEach { note ->
                                Row(verticalAlignment = Alignment.Top) {
                                    Icon(Icons.Rounded.Check, contentDescription = null, tint = TravelColors.Success, modifier = Modifier.size(16.dp))
                                    Spacer(Modifier.width(7.dp))
                                    Text(note, style = MaterialTheme.typography.bodySmall)
                                }
                                Spacer(Modifier.height(4.dp))
                            }
                        }
                    }
                }
                if (active.status == ProposalStatus.CONFLICT) {
                    item {
                        InfoBanner(
                            text = active.errorMessage ?: "当前版本已经变化，旧提案没有覆盖当前版本。",
                            tone = BannerTone.WARNING,
                        )
                    }
                }
                item {
                    if (active.status == ProposalStatus.READY) {
                        PrimaryAction(
                            text = "确认调整并提交 v${trip.currentVersion + 1}",
                            onClick = { onConfirm(active.proposalId) },
                            leadingIcon = Icons.Rounded.Check,
                            modifier = Modifier.fillMaxWidth(),
                        )
                        Spacer(Modifier.height(10.dp))
                        SecondaryAction(
                            text = "拒绝调整，保留 v${trip.currentVersion}",
                            onClick = { onReject(active.proposalId) },
                            leadingIcon = Icons.Rounded.Close,
                            modifier = Modifier.fillMaxWidth(),
                        )
                        if (mode == AppMode.DEMO && active.diff.isNotEmpty()) {
                            Spacer(Modifier.height(8.dp))
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.Center,
                            ) {
                                TextButton(onClick = onSimulateConflict) {
                                    Icon(Icons.Rounded.Warning, contentDescription = null, modifier = Modifier.size(17.dp))
                                    Spacer(Modifier.width(5.dp))
                                    Text("验收演练：模拟另一设备并发更新")
                                }
                            }
                        }
                    } else {
                        PrimaryAction(
                            text = "基于最新 v${trip.currentVersion} 重新生成",
                            onClick = { onRebase(active.proposalId) },
                            leadingIcon = Icons.Rounded.Refresh,
                            modifier = Modifier.fillMaxWidth(),
                        )
                        Spacer(Modifier.height(10.dp))
                        SecondaryAction(
                            text = "放弃这次调整",
                            onClick = { onReject(active.proposalId) },
                            leadingIcon = Icons.Rounded.Close,
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }
                }
            }
        }
    }
}

private fun proposalTitle(proposal: ChangeProposal): String = when (proposal.status) {
    ProposalStatus.GENERATING -> "正在生成差异"
    ProposalStatus.READY -> "待你确认的变更"
    ProposalStatus.CONFLICT -> "检测到版本冲突"
    ProposalStatus.FAILED -> "提案未能生成"
    ProposalStatus.CONFIRMED -> "已确认"
    ProposalStatus.REJECTED -> "已拒绝"
    else -> "调整提案"
}

@Composable
private fun ProposalStatusCard(proposal: ChangeProposal, trip: TripPlan) {
    when (proposal.status) {
        ProposalStatus.GENERATING -> AppCard {
            Row(verticalAlignment = Alignment.CenterVertically) {
                CircularProgressIndicator(modifier = Modifier.size(32.dp), strokeWidth = 3.dp)
                Spacer(Modifier.width(14.dp))
                Column {
                    Text("正在生成 ChangeProposal…", style = MaterialTheme.typography.titleMedium)
                    Text(
                        "当前 v${trip.currentVersion} 不会改变。通过结构快路径计算差异，只做必要检索。",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            Spacer(Modifier.height(12.dp))
            Text("指令：${proposal.instruction}", style = MaterialTheme.typography.bodyMedium)
        }
        ProposalStatus.FAILED -> AppCard(
            color = MaterialTheme.colorScheme.errorContainer,
            borderColor = Color.Transparent,
        ) {
            Text("提案生成失败", style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.onErrorContainer)
            Spacer(Modifier.height(5.dp))
            Text(proposal.errorMessage ?: "与约束冲突，当前版本未被修改。", style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onErrorContainer)
            if (proposal.validationNotes.isNotEmpty()) {
                Spacer(Modifier.height(8.dp))
                Text(proposal.validationNotes.joinToString("；"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onErrorContainer)
            }
        }
        ProposalStatus.CONFLICT -> AppCard(
            color = TravelColors.WarningSoft,
            borderColor = TravelColors.Terracotta.copy(alpha = 0.45f),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.Warning, contentDescription = null, tint = TravelColors.Warning)
                Spacer(Modifier.width(9.dp))
                Column {
                    Text("旧基线未覆盖当前版本", style = MaterialTheme.typography.titleMedium, color = TravelColors.Warning)
                    Text(
                        "提案基于 v${proposal.baseVersion}；当前已是 v${trip.currentVersion}。",
                        style = MaterialTheme.typography.bodySmall,
                        color = TravelColors.Warning,
                    )
                }
            }
            Spacer(Modifier.height(10.dp))
            Text("下方仅用于说明旧候选与原提案的差异，不会应用到当前版本。", style = MaterialTheme.typography.bodySmall)
        }
        else -> AppCard(
            color = MaterialTheme.colorScheme.primaryContainer,
            borderColor = Color.Transparent,
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(
                    modifier = Modifier
                        .size(38.dp)
                        .clip(CircleShape)
                        .background(MaterialTheme.colorScheme.surface.copy(alpha = 0.72f)),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(Icons.Rounded.AutoAwesome, contentDescription = null, tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(20.dp))
                }
                Spacer(Modifier.width(11.dp))
                Column(modifier = Modifier.weight(1f)) {
                    Text("指令", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.primary)
                    Text(proposal.instruction, style = MaterialTheme.typography.titleMedium)
                }
            }
        }
    }
}

@Composable
private fun DiffCard(diff: ChangeDiff, modifier: Modifier = Modifier) {
    AppCard(modifier = modifier, contentPadding = 16.dp) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            SoftPill(
                text = when (diff.kind) {
                    DiffKind.ADDED -> "新增"
                    DiffKind.REMOVED -> "移除"
                    DiffKind.CHANGED -> "替换"
                    DiffKind.LOCKED -> "锁定冲突"
                    DiffKind.BUDGET -> "预算变化"
                },
                container = when (diff.kind) {
                    DiffKind.ADDED, DiffKind.CHANGED -> MaterialTheme.colorScheme.primaryContainer
                    DiffKind.REMOVED, DiffKind.LOCKED -> MaterialTheme.colorScheme.errorContainer
                    DiffKind.BUDGET -> TravelColors.Sand
                },
                contentColor = when (diff.kind) {
                    DiffKind.REMOVED, DiffKind.LOCKED -> MaterialTheme.colorScheme.error
                    DiffKind.BUDGET -> TravelColors.Warning
                    else -> MaterialTheme.colorScheme.primary
                },
            )
            if (diff.day != null) {
                Spacer(Modifier.width(7.dp))
                SoftPill("第 ${diff.day} 天")
            }
            Spacer(Modifier.weight(1f))
            Text(diff.title, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Spacer(Modifier.height(12.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            DiffColumn(
                label = "调整前",
                value = diff.before,
                background = MaterialTheme.colorScheme.errorContainer.copy(alpha = 0.58f),
                modifier = Modifier.weight(1f),
            )
            DiffColumn(
                label = "调整后",
                value = diff.after,
                background = MaterialTheme.colorScheme.primaryContainer.copy(alpha = 0.78f),
                modifier = Modifier.weight(1f),
            )
        }
        Spacer(Modifier.height(10.dp))
        Text(diff.impact, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@Composable
private fun DiffColumn(
    label: String,
    value: String,
    background: Color,
    modifier: Modifier = Modifier,
) {
    Column(
        modifier = modifier
            .clip(RoundedCornerShape(14.dp))
            .background(background)
            .padding(11.dp),
    ) {
        Text(label, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Spacer(Modifier.height(3.dp))
        Text(value, style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.Medium)
    }
}
