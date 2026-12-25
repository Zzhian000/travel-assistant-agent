package com.tripassistant.app.ui.screens

import androidx.compose.animation.AnimatedVisibility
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
import androidx.compose.material.icons.rounded.Cancel
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Error
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Send
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.tripassistant.app.domain.model.AppMode
import com.tripassistant.app.domain.model.StageStatus
import com.tripassistant.app.domain.model.TaskSnapshot
import com.tripassistant.app.domain.model.TaskStatus
import com.tripassistant.app.ui.components.AppCard
import com.tripassistant.app.ui.components.BannerTone
import com.tripassistant.app.ui.components.InfoBanner
import com.tripassistant.app.ui.components.PrimaryAction
import com.tripassistant.app.ui.components.SecondaryAction
import com.tripassistant.app.ui.components.SectionHeading
import com.tripassistant.app.ui.components.SoftPill
import com.tripassistant.app.ui.theme.TravelColors
import com.tripassistant.app.ui.ContractLabels

@Composable
fun ProgressScreen(
    task: TaskSnapshot?,
    pendingAnswers: List<com.tripassistant.app.domain.model.PendingClarification>,
    mode: AppMode,
    errorBanner: String?,
    connectionMessage: String,
    onAnswerChange: (String, String) -> Unit,
    onSubmitClarification: () -> Unit,
    onCancel: () -> Unit,
    onRetry: () -> Unit,
    onOpenOverview: () -> Unit,
    onEditBrief: () -> Unit,
) {
    if (task == null) {
        LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(18.dp),
        ) {
            item {
                AppCard {
                    Text("没有正在进行的任务", style = MaterialTheme.typography.headlineSmall)
                    Spacer(Modifier.height(8.dp))
                    Text(
                        "返回旅行简报即可重新提交。已确认版本仍在本机保存。",
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    Spacer(Modifier.height(16.dp))
                    PrimaryAction("返回简报", onEditBrief, Modifier.fillMaxWidth())
                }
            }
        }
        return
    }
    val terminal = task.status in setOf(
        TaskStatus.SUCCEEDED,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
        TaskStatus.EXPIRED,
    )
    val title = when {
        task.cancellationRequested && !terminal -> "正在确认取消"
        else -> when (task.status) {
        TaskStatus.QUEUED -> "任务已排队"
        TaskStatus.RUNNING -> "Agent 正在规划"
        TaskStatus.AWAITING_INPUT -> "还需要一点信息"
        TaskStatus.SUCCEEDED -> "新行程已保存"
        TaskStatus.FAILED -> "任务中断，可安全重试"
        TaskStatus.CANCELLED -> "任务已取消"
        TaskStatus.EXPIRED -> "任务已过期"
        }
    }
    val subtitle = when {
        task.cancellationRequested && !terminal ->
            "取消请求已发送，但任务尚未返回终态。客户端会继续消费 SSE，并在断流时轮询任务快照，直到后端确认 cancelled/终态。"
        else -> when (task.status) {
        TaskStatus.AWAITING_INPUT -> "先补齐关键信息，再沿同一任务继续；不会猜测、也不会覆盖旧版本。"
        TaskStatus.FAILED -> "失败前没有提交任何半成品。当前已确认版本保持不变。"
        TaskStatus.SUCCEEDED -> "新的计划快照已原子提交，下一步可以查看时间线、预算与来源。"
        TaskStatus.CANCELLED -> "任务已停止，当前行程版本没有被修改。"
        else -> "这里只展示真实收到的任务事件和当前阶段；没有按时间伪造的百分比。"
        }
    }
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 18.dp, end = 18.dp, top = 12.dp, bottom = 32.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        item {
            Row(verticalAlignment = Alignment.CenterVertically) {
                SoftPill(
                    text = when {
                        mode == AppMode.DEMO -> "本地演示流"
                        connectionMessage.contains("轮询") -> "SSE 已切轮询"
                        else -> "SSE + Last-Event-ID"
                    },
                    leadingIcon = Icons.Rounded.Schedule,
                    container = MaterialTheme.colorScheme.primaryContainer,
                    contentColor = MaterialTheme.colorScheme.onPrimaryContainer,
                )
                Spacer(Modifier.weight(1f))
                Text(
                    "事件 #${task.lastEventSeq}",
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            Spacer(Modifier.height(16.dp))
            Text(title, style = MaterialTheme.typography.displaySmall)
            Spacer(Modifier.height(8.dp))
            Text(subtitle, style = MaterialTheme.typography.bodyLarge, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        if (errorBanner != null) {
            item { InfoBanner(errorBanner, BannerTone.ERROR) }
        }
        if (task.status == TaskStatus.RUNNING || task.status == TaskStatus.QUEUED) {
            item {
                LinearProgressIndicator(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(5.dp)
                        .clip(CircleShape),
                    color = MaterialTheme.colorScheme.secondary,
                    trackColor = MaterialTheme.colorScheme.secondaryContainer,
                )
            }
        }
        if (task.status == TaskStatus.AWAITING_INPUT) {
            item {
                AppCard(
                    color = TravelColors.WarningSoft,
                    borderColor = TravelColors.Terracotta.copy(alpha = 0.5f),
                ) {
                    Text("需要你确认", style = MaterialTheme.typography.titleLarge)
                    Spacer(Modifier.height(5.dp))
                    Text(
                        "最多 3 个问题；也可以返回修改完整简报。",
                        style = MaterialTheme.typography.bodySmall,
                        color = TravelColors.Warning,
                    )
                    Spacer(Modifier.height(14.dp))
                    pendingAnswers.forEach { question ->
                        OutlinedTextField(
                            value = question.answer,
                            onValueChange = { onAnswerChange(question.id, it) },
                            label = { Text(question.prompt) },
                            placeholder = { Text(question.hint) },
                            minLines = 2,
                            maxLines = 4,
                            modifier = Modifier.fillMaxWidth(),
                            shape = RoundedCornerShape(16.dp),
                        )
                        Spacer(Modifier.height(10.dp))
                    }
                    PrimaryAction(
                        text = "提交澄清并继续同一任务",
                        onClick = onSubmitClarification,
                        leadingIcon = Icons.Rounded.Send,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
            }
        }
        item {
            SectionHeading(eyebrow = "Task stages", title = "真实阶段进度")
        }
        item {
            AppCard {
                task.stages.forEachIndexed { index, stage ->
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.Top,
                    ) {
                        Column(horizontalAlignment = Alignment.CenterHorizontally) {
                            StageMarker(stage.status)
                            if (index < task.stages.lastIndex) {
                                Box(
                                    modifier = Modifier
                                        .width(2.dp)
                                        .height(42.dp)
                                        .background(
                                            if (stage.status == StageStatus.DONE) MaterialTheme.colorScheme.primary
                                            else MaterialTheme.colorScheme.outlineVariant,
                                        ),
                                )
                            }
                        }
                        Spacer(Modifier.width(12.dp))
                        Column(
                            modifier = Modifier
                                .weight(1f)
                                .padding(bottom = if (index < task.stages.lastIndex) 22.dp else 0.dp),
                        ) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(
                                    stage.title,
                                    style = MaterialTheme.typography.titleMedium,
                                    color = when (stage.status) {
                                        StageStatus.PENDING -> MaterialTheme.colorScheme.onSurfaceVariant
                                        StageStatus.FAILED -> MaterialTheme.colorScheme.error
                                        else -> MaterialTheme.colorScheme.onSurface
                                    },
                                )
                                if (stage.status == StageStatus.RUNNING) {
                                    Spacer(Modifier.width(8.dp))
                                    SoftPill(
                                        "进行中",
                                        container = MaterialTheme.colorScheme.primaryContainer,
                                        contentColor = MaterialTheme.colorScheme.primary,
                                    )
                                }
                            }
                            Spacer(Modifier.height(2.dp))
                            Text(
                                stage.detail,
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    }
                }
            }
        }
        if (task.events.isNotEmpty()) {
            item {
                SectionHeading(eyebrow = "Event stream", title = "最近事件")
            }
            item {
                AppCard {
                    task.events.takeLast(6).reversed().forEachIndexed { index, event ->
                        Row(verticalAlignment = Alignment.Top) {
                            Text(
                                "#${event.seq}",
                                style = MaterialTheme.typography.labelMedium,
                                color = MaterialTheme.colorScheme.secondary,
                                modifier = Modifier.width(38.dp),
                            )
                            Column(modifier = Modifier.weight(1f)) {
                                Text(ContractLabels.eventMessage(event.message), style = MaterialTheme.typography.bodyMedium)
                                if (event.node.isNotBlank()) {
                                    Text(
                                        listOf(
                                            ContractLabels.taskEvent(event.event),
                                            event.node.takeIf { it.isNotBlank() }?.let(ContractLabels::taskNode),
                                        ).filterNotNull().joinToString(" · "),
                                        style = MaterialTheme.typography.labelSmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    )
                                }
                            }
                        }
                        if (index < task.events.takeLast(6).lastIndex) {
                            Spacer(Modifier.height(10.dp))
                            Box(
                                Modifier
                                    .fillMaxWidth()
                                    .height(1.dp)
                                    .background(MaterialTheme.colorScheme.outlineVariant),
                            )
                            Spacer(Modifier.height(10.dp))
                        }
                    }
                }
            }
        }
        item {
            when (task.status) {
                TaskStatus.SUCCEEDED -> {
                    PrimaryAction(
                        text = "查看已保存行程",
                        onClick = onOpenOverview,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
                TaskStatus.FAILED, TaskStatus.EXPIRED -> {
                    PrimaryAction(
                        text = "重试任务（复用当前简报）",
                        onClick = onRetry,
                        leadingIcon = Icons.Rounded.Refresh,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Spacer(Modifier.height(10.dp))
                    SecondaryAction("返回修改简报", onEditBrief, Modifier.fillMaxWidth())
                }
                TaskStatus.CANCELLED -> {
                    PrimaryAction(
                        text = "重新提交规划",
                        onClick = onRetry,
                        leadingIcon = Icons.Rounded.Refresh,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Spacer(Modifier.height(10.dp))
                    SecondaryAction("返回修改简报", onEditBrief, Modifier.fillMaxWidth())
                }
                TaskStatus.AWAITING_INPUT, TaskStatus.RUNNING, TaskStatus.QUEUED -> {
                    if (!terminal) {
                        if (task.cancellationRequested) {
                            InfoBanner(
                                "已请求取消，等待后端终态确认；不会用本地状态伪造 task.cancelled。",
                                BannerTone.INFO,
                            )
                        } else {
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.Center,
                            ) {
                                TextButton(onClick = onCancel) {
                                    Icon(Icons.Rounded.Cancel, contentDescription = null, modifier = Modifier.size(18.dp))
                                    Spacer(Modifier.width(6.dp))
                                    Text("取消任务")
                                }
                            }
                        }
                    }
                }
            }
            Spacer(Modifier.height(8.dp))
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.Center,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(
                    Icons.Rounded.Lock,
                    contentDescription = null,
                    tint = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.size(14.dp),
                )
                Spacer(Modifier.width(5.dp))
                Text(
                    "任务运行期间不会修改当前已确认版本",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}

@Composable
private fun StageMarker(status: StageStatus) {
    val size = 28.dp
    when (status) {
        StageStatus.DONE -> Box(
            modifier = Modifier
                .size(size)
                .clip(CircleShape)
                .background(MaterialTheme.colorScheme.primary),
            contentAlignment = Alignment.Center,
        ) {
            Icon(Icons.Rounded.CheckCircle, contentDescription = "已完成", tint = Color.White, modifier = Modifier.size(18.dp))
        }
        StageStatus.RUNNING -> Box(
            modifier = Modifier
                .size(size)
                .clip(CircleShape)
                .background(MaterialTheme.colorScheme.secondaryContainer),
            contentAlignment = Alignment.Center,
        ) {
            CircularProgressIndicator(
                modifier = Modifier.size(18.dp),
                strokeWidth = 2.4.dp,
                color = MaterialTheme.colorScheme.secondary,
            )
        }
        StageStatus.FAILED -> Box(
            modifier = Modifier
                .size(size)
                .clip(CircleShape)
                .background(MaterialTheme.colorScheme.errorContainer),
            contentAlignment = Alignment.Center,
        ) {
            Icon(Icons.Rounded.Error, contentDescription = "失败", tint = MaterialTheme.colorScheme.error, modifier = Modifier.size(18.dp))
        }
        StageStatus.PENDING -> Box(
            modifier = Modifier
                .size(size)
                .clip(CircleShape)
                .background(MaterialTheme.colorScheme.surfaceVariant),
            contentAlignment = Alignment.Center,
        ) {
            Box(
                modifier = Modifier
                    .size(8.dp)
                    .clip(CircleShape)
                    .background(MaterialTheme.colorScheme.outline),
            )
        }
    }
}
