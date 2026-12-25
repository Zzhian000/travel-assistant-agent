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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.DeleteSweep
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.Memory
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Shield
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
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
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.tripassistant.app.domain.model.MemoryConsent
import com.tripassistant.app.domain.model.MemoryDraft
import com.tripassistant.app.domain.model.MemoryItem
import com.tripassistant.app.domain.model.MemorySearchState
import com.tripassistant.app.ui.components.AppCard
import com.tripassistant.app.ui.components.BannerTone
import com.tripassistant.app.ui.components.InfoBanner
import com.tripassistant.app.ui.components.PrimaryAction
import com.tripassistant.app.ui.components.SectionHeading
import com.tripassistant.app.ui.components.SoftPill
import com.tripassistant.app.ui.theme.TravelColors
import com.tripassistant.app.ui.formatLocalTime
import com.tripassistant.app.ui.ContractLabels

@Composable
fun MemoryScreen(
    memories: List<MemoryItem>,
    consent: MemoryConsent,
    searchState: MemorySearchState,
    errorBanner: String?,
    onSetConsent: (Boolean) -> Unit,
    onSearch: (String) -> Unit,
    onAdd: (MemoryDraft) -> Unit,
    onEdit: (MemoryItem, String, String) -> Unit,
    onDelete: (String) -> Unit,
    onClear: () -> Unit,
) {
    var query by remember(searchState.query) { mutableStateOf(searchState.query) }
    var addDialog by remember { mutableStateOf(false) }
    var editItem by remember { mutableStateOf<MemoryItem?>(null) }
    var viewItem by remember { mutableStateOf<MemoryItem?>(null) }
    var deleteItem by remember { mutableStateOf<MemoryItem?>(null) }
    var clearDialog by remember { mutableStateOf(false) }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 18.dp, end = 18.dp, top = 12.dp, bottom = 32.dp),
        verticalArrangement = Arrangement.spacedBy(15.dp),
    ) {
        item {
            Text("Agent 记忆", style = MaterialTheme.typography.displaySmall)
            Spacer(Modifier.height(7.dp))
            Text(
                "记忆属于这台设备的匿名作用域，不关联真实账号。你的偏好与约束可跨会话使用，但每一条都看得见、改得动、删得掉。",
                style = MaterialTheme.typography.bodyLarge,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        if (errorBanner != null) {
            item { InfoBanner(errorBanner, BannerTone.ERROR) }
        }
        item { ConsentCard(consent, onSetConsent) }
        if (consent.asked && !consent.granted) {
            item {
                InfoBanner(
                    "未授权长期记忆：当前仍可正常规划、调整与查看行程，但不会写入或召回跨会话记忆。",
                    BannerTone.INFO,
                )
            }
        }
        item {
            OutlinedTextField(
                value = query,
                onValueChange = { query = it },
                modifier = Modifier.fillMaxWidth(),
                label = { Text("搜索已授权记忆") },
                placeholder = { Text("例如：节奏、台阶、场馆早场") },
                leadingIcon = { Icon(Icons.Rounded.Search, contentDescription = null) },
                trailingIcon = {
                    TextButton(onClick = { onSearch(query) }, enabled = query.isNotBlank()) { Text("搜索") }
                },
                singleLine = true,
                shape = RoundedCornerShape(17.dp),
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                keyboardActions = KeyboardActions(onSearch = { onSearch(query) }),
            )
        }
        if (searchState.searched) {
            item {
                AppCard(
                    color = MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.7f),
                    borderColor = Color.Transparent,
                    contentPadding = 15.dp,
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            if (searchState.warning != null) "本次未调用长期记忆" else "关键词命中",
                            style = MaterialTheme.typography.titleSmall,
                        )
                        Spacer(Modifier.weight(1f))
                        SoftPill("${searchState.results.size} 条")
                    }
                    if (searchState.warning != null) {
                        Spacer(Modifier.height(5.dp))
                        Text(searchState.warning, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    } else if (searchState.results.isNotEmpty()) {
                        Spacer(Modifier.height(8.dp))
                        searchState.results.forEach { hit ->
                            Text("· ${hit.title}", style = MaterialTheme.typography.bodyMedium)
                        }
                    } else {
                        Spacer(Modifier.height(5.dp))
                        Text("没有匹配的记忆；规划不会使用无关内容。", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
            }
        }
        item {
            SectionHeading(
                eyebrow = "Memory library",
                title = if (consent.granted) "已保存记忆" else "记忆库（未授权）",
                action = if (consent.granted) "新增" else null,
                onAction = if (consent.granted) ({ addDialog = true }) else null,
            )
        }
        if (memories.isEmpty()) {
            item {
                AppCard {
                    Icon(Icons.Rounded.Memory, contentDescription = null, tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(28.dp))
                    Spacer(Modifier.height(10.dp))
                    Text("记忆库是空的", style = MaterialTheme.typography.titleLarge)
                    Spacer(Modifier.height(5.dp))
                    Text(
                        "你可以在规划时明确保存偏好，或在这里手动新增。当前会话始终可用。",
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    if (consent.granted) {
                        Spacer(Modifier.height(14.dp))
                        PrimaryAction("新增一条记忆", { addDialog = true }, Modifier.fillMaxWidth(), leadingIcon = Icons.Rounded.Add)
                    }
                }
            }
        } else {
            items(memories.size) { index ->
                val item = memories[index]
                MemoryCard(
                    item = item,
                    modifier = Modifier.padding(bottom = 11.dp),
                    onView = { viewItem = item },
                    onEdit = { editItem = item },
                    onDelete = { deleteItem = item },
                )
            }
            item {
                Spacer(Modifier.height(2.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    if (consent.granted) {
                        PrimaryAction(
                            text = "新增记忆",
                            onClick = { addDialog = true },
                            leadingIcon = Icons.Rounded.Add,
                            modifier = Modifier.weight(1f),
                        )
                    }
                    TextButton(
                        onClick = { clearDialog = true },
                        modifier = Modifier.padding(top = 4.dp),
                    ) {
                        Icon(Icons.Rounded.DeleteSweep, contentDescription = null, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(5.dp))
                        Text("清空全部", color = MaterialTheme.colorScheme.error)
                    }
                }
            }
        }
        item {
            InfoBanner(
                "本页演示种子明确标记来源与置信度，不采集真实姓名、手机号、健康状况等敏感信息。删除会同时从列表、搜索与本地持久化中移除。",
                BannerTone.INFO,
            )
        }
    }

    if (addDialog) {
        MemoryEditorDialog(
            title = "新增长期记忆",
            initial = MemoryDraft(),
            onDismiss = { addDialog = false },
            onSave = { draft ->
                onAdd(draft)
                addDialog = false
            },
        )
    }
    editItem?.let { item ->
        MemoryEditorDialog(
            title = "编辑这条记忆",
            initial = MemoryDraft(item.kind, item.title, item.content, item.confidence),
            onDismiss = { editItem = null },
            onSave = { draft ->
                onEdit(item, draft.title, draft.content)
                editItem = null
            },
        )
    }
    viewItem?.let { item ->
        MemoryDetailDialog(item = item, onDismiss = { viewItem = null })
    }
    deleteItem?.let { item ->
        AlertDialog(
            onDismissRequest = { deleteItem = null },
            title = { Text("删除这条记忆？") },
            text = { Text("「${item.title}」会从当前设备、后续召回与本地搜索中移除，删除后不可恢复。") },
            confirmButton = {
                TextButton(onClick = {
                    onDelete(item.id)
                    deleteItem = null
                }) { Text("确认删除", color = MaterialTheme.colorScheme.error) }
            },
            dismissButton = { TextButton(onClick = { deleteItem = null }) { Text("取消") } },
        )
    }
    if (clearDialog) {
        AlertDialog(
            onDismissRequest = { clearDialog = false },
            title = { Text("清空全部长期记忆？") },
            text = { Text("将删除 ${memories.size} 条已保存记忆，并清空本地搜索；当前行程与已确认版本不受影响。此操作不可恢复。") },
            confirmButton = {
                TextButton(onClick = {
                    onClear()
                    clearDialog = false
                }) { Text("确认清空", color = MaterialTheme.colorScheme.error) }
            },
            dismissButton = { TextButton(onClick = { clearDialog = false }) { Text("取消") } },
        )
    }
}

@Composable
private fun ConsentCard(consent: MemoryConsent, onSetConsent: (Boolean) -> Unit) {
    AppCard(
        color = if (consent.granted) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surface,
        borderColor = if (consent.granted) MaterialTheme.colorScheme.primary.copy(alpha = 0.25f) else MaterialTheme.colorScheme.outlineVariant,
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            SoftPill(
                text = when {
                    !consent.asked -> "尚未询问"
                    consent.granted -> "已授权"
                    else -> "未授权"
                },
                leadingIcon = Icons.Rounded.Shield,
                container = if (consent.granted) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.surfaceVariant,
                contentColor = if (consent.granted) MaterialTheme.colorScheme.onPrimary else MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Spacer(Modifier.weight(1f))
            Switch(
                checked = consent.granted,
                onCheckedChange = onSetConsent,
            )
        }
        Spacer(Modifier.height(12.dp))
        Text(
            if (consent.granted) "长期记忆已开启" else "长期记忆未开启",
            style = MaterialTheme.typography.titleLarge,
        )
        Spacer(Modifier.height(5.dp))
        Text(
            if (consent.granted) {
                "允许保存明确偏好、语义约束与情景摘要，用于后续规划。你可随时撤回，撤回后立刻停止召回与写入。"
            } else {
                "默认不保存跨会话内容。拒绝或关闭授权不影响本次规划；主流程继续使用当前会话信息。"
            },
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        if (!consent.asked) {
            Spacer(Modifier.height(13.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                PrimaryAction("开启长期记忆", { onSetConsent(true) }, Modifier.weight(1f))
                TextButton(onClick = { onSetConsent(false) }, modifier = Modifier.height(54.dp)) {
                    Text("仅本次会话")
                }
            }
        }
        Spacer(Modifier.height(10.dp))
        Text(
            "策略 ${consent.policyVersion}${if (consent.updatedAt.isNotBlank()) " · 更新 ${formatLocalTime(consent.updatedAt)}" else ""}",
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
private fun MemoryCard(
    item: MemoryItem,
    modifier: Modifier = Modifier,
    onView: () -> Unit,
    onEdit: () -> Unit,
    onDelete: () -> Unit,
) {
    AppCard(
        modifier = modifier,
        contentPadding = 16.dp,
        color = if (item.status == "active") MaterialTheme.colorScheme.surface else MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.58f),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            SoftPill(
                text = kindLabel(item.kind),
                container = MaterialTheme.colorScheme.primaryContainer,
                contentColor = MaterialTheme.colorScheme.primary,
            )
            Spacer(Modifier.width(6.dp))
            if (item.isDemoSeed) {
                SoftPill("演示种子", container = TravelColors.Sand, contentColor = TravelColors.Warning)
            }
            Spacer(Modifier.weight(1f))
            Text(
                if (item.status == "active") "可用" else "已暂停",
                style = MaterialTheme.typography.labelSmall,
                color = if (item.status == "active") TravelColors.Success else MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Spacer(Modifier.height(10.dp))
        Text(item.title, style = MaterialTheme.typography.titleMedium)
        Spacer(Modifier.height(4.dp))
        Text(
            item.content,
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            maxLines = 2,
            overflow = TextOverflow.Ellipsis,
        )
        Spacer(Modifier.height(12.dp))
        LinearProgressIndicator(
            progress = { item.confidence.toFloat().coerceIn(0f, 1f) },
            modifier = Modifier
                .fillMaxWidth()
                .height(4.dp),
            color = MaterialTheme.colorScheme.secondary,
            trackColor = MaterialTheme.colorScheme.secondaryContainer,
        )
        Spacer(Modifier.height(7.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    "来源 ${item.source} · 置信 ${(item.confidence * 100).toInt()}%",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Text(
                    "更新 ${formatLocalTime(item.updatedAt)} · r${item.revision}",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            IconButton(onClick = onView, modifier = Modifier.size(38.dp)) {
                Icon(Icons.Rounded.Visibility, contentDescription = "查看记忆详情")
            }
            IconButton(onClick = onEdit, modifier = Modifier.size(38.dp)) {
                Icon(Icons.Rounded.Edit, contentDescription = "编辑记忆")
            }
            IconButton(onClick = onDelete, modifier = Modifier.size(38.dp)) {
                Icon(Icons.Rounded.Delete, contentDescription = "删除记忆", tint = MaterialTheme.colorScheme.error)
            }
        }
    }
}

@Composable
private fun MemoryEditorDialog(
    title: String,
    initial: MemoryDraft,
    onDismiss: () -> Unit,
    onSave: (MemoryDraft) -> Unit,
) {
    var kind by remember(initial) { mutableStateOf(initial.kind) }
    var titleValue by remember(initial) { mutableStateOf(initial.title) }
    var content by remember(initial) { mutableStateOf(initial.content) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Column {
                    Text("类型", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Spacer(Modifier.height(6.dp))
                    Row(horizontalArrangement = Arrangement.spacedBy(7.dp)) {
                        listOf("preference", "semantic", "episodic").forEach { candidate ->
                            SoftPill(
                                kindLabel(candidate),
                                selected = kind == candidate,
                                onClick = { kind = candidate },
                            )
                        }
                    }
                }
                OutlinedTextField(
                    value = titleValue,
                    onValueChange = { titleValue = it },
                    label = { Text("标题") },
                    placeholder = { Text("例如：偏好靠窗座位") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(15.dp),
                )
                OutlinedTextField(
                    value = content,
                    onValueChange = { content = it },
                    label = { Text("记忆内容") },
                    placeholder = { Text("只保存对未来规划有帮助的明确偏好或约束") },
                    minLines = 3,
                    maxLines = 5,
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(15.dp),
                )
                Text(
                    "来源将标记为“用户手动添加/用户编辑”；不要写入手机号、证件号或健康隐私。",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        },
        confirmButton = {
            TextButton(
                onClick = {
                    onSave(MemoryDraft(kind, titleValue.trim(), content.trim(), initial.confidence))
                },
                enabled = titleValue.isNotBlank() && content.isNotBlank(),
            ) { Text("保存") }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("取消") } },
    )
}

@Composable
private fun MemoryDetailDialog(item: MemoryItem, onDismiss: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(item.title) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(9.dp)) {
                Text(item.content, style = MaterialTheme.typography.bodyLarge)
                SoftPill(kindLabel(item.kind), container = MaterialTheme.colorScheme.primaryContainer)
                Text("记忆 ID：${item.id}", style = MaterialTheme.typography.labelSmall)
                Text("来源：${item.source}${if (item.sourceRef.isNotBlank()) " · ${item.sourceRef}" else ""}", style = MaterialTheme.typography.bodySmall)
                Text("置信度：${(item.confidence * 100).toInt()}% · 版本 r${item.revision} · 状态 ${ContractLabels.memoryStatus(item.status)}", style = MaterialTheme.typography.bodySmall)
                Text("创建：${formatLocalTime(item.createdAt, includeYear = true)}\n更新：${formatLocalTime(item.updatedAt, includeYear = true)}", style = MaterialTheme.typography.bodySmall)
                if (item.isDemoSeed) {
                    InfoBanner("这是用于演示记忆管理体验的种子数据，不代表真实用户。", BannerTone.WARNING)
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text("关闭") } },
    )
}

private fun kindLabel(kind: String): String = when (kind) {
    "preference" -> "偏好"
    "semantic" -> "语义约束"
    "episodic" -> "情景摘要"
    "constraint" -> "约束"
    else -> kind
}
