package com.tripassistant.app.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Remove
import androidx.compose.material.icons.rounded.Send
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.tripassistant.app.domain.BriefEngine
import com.tripassistant.app.domain.TripLimits
import com.tripassistant.app.domain.model.TravelBrief
import com.tripassistant.app.ui.components.AppCard
import com.tripassistant.app.ui.components.BannerTone
import com.tripassistant.app.ui.components.InfoBanner
import com.tripassistant.app.ui.components.PrimaryAction
import com.tripassistant.app.ui.components.SectionHeading
import com.tripassistant.app.ui.components.SoftPill

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun BriefScreen(
    brief: TravelBrief,
    errorBanner: String?,
    onBriefChange: (TravelBrief) -> Unit,
    onParseNaturalLanguage: () -> Unit,
    onSubmit: () -> Unit,
) {
    val validation = BriefEngine.validate(brief)
    val examples = listOf(
        "从湛江出发去北京，玩3天，预算3000元，1个人，想慢一点",
        "从上海出发去杭州玩3天，2个人，预算6000元，必去西湖",
        "带父母从广州出发去成都玩4天，预算8000元，少走路",
    )
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 18.dp, end = 18.dp, top = 12.dp, bottom = 32.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        item {
            Text(
                "新建旅行简报",
                style = MaterialTheme.typography.displaySmall,
                color = MaterialTheme.colorScheme.onBackground,
            )
            Spacer(Modifier.height(8.dp))
            Text(
                    "直接说“从哪里出发、去哪里、玩几天、预算多少”。系统会区分出发地和目的地，关键信息缺失时最多追问 3 项。",
                style = MaterialTheme.typography.bodyLarge,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        if (errorBanner != null) {
            item { InfoBanner(errorBanner, BannerTone.ERROR) }
        }
        item {
            AppCard(
                color = MaterialTheme.colorScheme.primaryContainer,
                borderColor = androidx.compose.ui.graphics.Color.Transparent,
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(
                        Icons.Rounded.AutoAwesome,
                        contentDescription = null,
                        tint = MaterialTheme.colorScheme.primary,
                    )
                    Spacer(Modifier.width(9.dp))
                    Column {
                        Text("自然语言简报", style = MaterialTheme.typography.titleMedium)
                        Text(
                            "例如“从湛江出发去北京”，下方会自动识别为出发地湛江、目的地北京。",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onPrimaryContainer.copy(alpha = 0.78f),
                        )
                    }
                }
                Spacer(Modifier.height(14.dp))
                OutlinedTextField(
                    value = brief.naturalLanguage,
                    onValueChange = { value ->
                        onBriefChange(TravelBrief(naturalLanguage = value))
                    },
                    modifier = Modifier.fillMaxWidth(),
                    minLines = 3,
                    maxLines = 6,
                    placeholder = {
                        Text("例如：从湛江出发去北京，玩3天，预算3000元，1个人")
                    },
                    shape = RoundedCornerShape(18.dp),
                    label = { Text("想去哪里、怎么玩？") },
                )
                Spacer(Modifier.height(10.dp))
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    examples.forEachIndexed { index, example ->
                        SoftPill(
                            text = when (index) {
                                0 -> "湛江 → 北京 · 单人3日"
                                1 -> "上海 → 杭州 · 2人3日"
                                else -> "广州 → 成都 · 带父母"
                            },
                            onClick = {
                                onBriefChange(TravelBrief(naturalLanguage = example))
                            },
                        )
                    }
                }
                Spacer(Modifier.height(12.dp))
                PrimaryAction(
                    text = "提取到下方表单",
                    onClick = onParseNaturalLanguage,
                    leadingIcon = Icons.Rounded.AutoAwesome,
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        }
        item {
            SectionHeading(eyebrow = "01 · 去哪 & 何时", title = "目的地与时间")
        }
        item {
            AppCard {
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    BriefField(
                        value = brief.origin,
                        onValueChange = { onBriefChange(brief.copy(origin = it)) },
                        label = "出发地",
                        placeholder = "湛江",
                        modifier = Modifier.weight(1f),
                    )
                    BriefField(
                        value = brief.destination,
                        onValueChange = { onBriefChange(brief.copy(destination = it)) },
                        label = "目的地 *",
                        placeholder = "北京",
                        isError = validation.errors.containsKey("destination"),
                        modifier = Modifier.weight(1f),
                    )
                }
                Spacer(Modifier.height(10.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    BriefField(
                        value = brief.startDate,
                        onValueChange = { onBriefChange(brief.copy(startDate = it)) },
                        label = "出发日期",
                        placeholder = "2026-12-28",
                        isError = validation.errors.containsKey("dates") || validation.errors.containsKey("startDate"),
                        modifier = Modifier.weight(1f),
                    )
                    BriefField(
                        value = brief.endDate,
                        onValueChange = { onBriefChange(brief.copy(endDate = it)) },
                        label = "返程日期",
                        placeholder = "2026-12-30",
                        isError = validation.errors.containsKey("dates") || validation.errors.containsKey("endDate"),
                        modifier = Modifier.weight(1f),
                    )
                }
                val dateError = validation.errors["dates"] ?: validation.errors["endDate"] ?: validation.errors["days"]
                if (dateError != null) {
                    Spacer(Modifier.height(6.dp))
                    Text(dateError, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                }
                Spacer(Modifier.height(6.dp))
                Text(
                    "本期单城市支持 ${TripLimits.MIN_DAYS}–${TripLimits.MAX_DAYS} 天，推荐 ${TripLimits.RECOMMENDED_MIN_DAYS}–${TripLimits.MAX_DAYS} 日；超过 ${TripLimits.MAX_DAYS} 天会在提交前拦截。",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Spacer(Modifier.height(10.dp))
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    SoftPill("12/28 – 12/30 · 3天", onClick = {
                        onBriefChange(brief.copy(startDate = "2026-12-28", endDate = "2026-12-30", days = 3))
                    })
                    SoftPill("元旦 · 3天", onClick = {
                        onBriefChange(brief.copy(startDate = "2027-01-01", endDate = "2027-01-03", days = 3))
                    })
                    SoftPill("时间未定，让 Agent 追问", onClick = {
                        onBriefChange(brief.copy(startDate = "", endDate = "", days = null))
                    })
                }
                if (validation.clarifications.any { it.id == "dates" }) {
                    Spacer(Modifier.height(10.dp))
                    InfoBanner(
                        "日期尚未确定：提交后会先追问出发时间与天数，不会靠猜测占用日历。",
                        BannerTone.INFO,
                    )
                }
            }
        }
        item {
            SectionHeading(eyebrow = "02 · 谁 & 多少钱", title = "同行与预算")
        }
        item {
            AppCard {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text("出行人数", style = MaterialTheme.typography.titleMedium)
                        Text("不含真实账号或身份信息", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    IconButton(
                        onClick = { onBriefChange(brief.copy(travelers = (brief.travelers - 1).coerceAtLeast(1))) },
                    ) {
                        Icon(Icons.Rounded.Remove, contentDescription = "减少一人")
                    }
                    Text(
                        "${brief.travelers}",
                        style = MaterialTheme.typography.titleLarge,
                        fontWeight = FontWeight.Bold,
                        modifier = Modifier.padding(horizontal = 6.dp),
                    )
                    IconButton(
                        onClick = { onBriefChange(brief.copy(travelers = (brief.travelers + 1).coerceAtMost(20))) },
                    ) {
                        Icon(Icons.Rounded.Add, contentDescription = "增加一人")
                    }
                }
                Spacer(Modifier.height(12.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    BriefField(
                        value = brief.budgetTotal,
                        onValueChange = { value ->
                            onBriefChange(brief.copy(budgetTotal = value.filter { it.isDigit() || it == '.' }))
                        },
                        label = "预算总额（${brief.currency}）",
                        placeholder = "6000",
                        keyboardType = KeyboardType.Decimal,
                        isError = validation.errors.containsKey("budget"),
                        modifier = Modifier.weight(1f),
                    )
                    BriefField(
                        value = brief.budgetScope,
                        onValueChange = { onBriefChange(brief.copy(budgetScope = it)) },
                        label = "预算口径",
                        placeholder = "两人总预算 · 舒适型",
                        modifier = Modifier.weight(1f),
                    )
                }
                Spacer(Modifier.height(10.dp))
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    listOf("5000", "6000", "8000").forEach { amount ->
                        SoftPill(
                            "¥$amount",
                            selected = brief.budgetTotal == amount,
                            onClick = { onBriefChange(brief.copy(budgetTotal = amount)) },
                        )
                    }
                    SoftPill("先不定预算", onClick = { onBriefChange(brief.copy(budgetTotal = "")) })
                }
                if (validation.clarifications.any { it.id == "budget" }) {
                    Spacer(Modifier.height(10.dp))
                    InfoBanner("预算留空会触发一次澄清；未知价格绝不按 0 元计算。", BannerTone.WARNING)
                }
            }
        }
        item {
            SectionHeading(eyebrow = "03 · 怎么玩", title = "偏好与节奏")
        }
        item {
            AppCard {
                Text("节奏", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Spacer(Modifier.height(8.dp))
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    listOf("很松弛", "松弛", "适中", "紧凑").forEach { pace ->
                        SoftPill(
                            pace,
                            selected = brief.pace == pace,
                            onClick = { onBriefChange(brief.copy(pace = pace)) },
                        )
                    }
                }
                Spacer(Modifier.height(14.dp))
                Text("兴趣偏好（可多选）", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Spacer(Modifier.height(8.dp))
                val options = listOf("慢节奏", "本地美食", "亲子友好", "摄影友好", "雨天有备选", "少台阶")
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    options.forEach { preference ->
                        val selected = preference in brief.preferences
                        SoftPill(
                            preference,
                            selected = selected,
                            onClick = {
                                val next = if (selected) brief.preferences - preference else brief.preferences + preference
                                onBriefChange(brief.copy(preferences = next))
                            },
                        )
                    }
                }
                Spacer(Modifier.height(14.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    BriefField(
                        value = brief.transport,
                        onValueChange = { onBriefChange(brief.copy(transport = it)) },
                        label = "交通偏好",
                        placeholder = "公共交通 + 步行",
                        modifier = Modifier.weight(1f),
                    )
                    BriefField(
                        value = brief.accommodation,
                        onValueChange = { onBriefChange(brief.copy(accommodation = it)) },
                        label = "住宿区域",
                        placeholder = "湖滨 / 地铁便利",
                        modifier = Modifier.weight(1f),
                    )
                }
            }
        }
        item {
            SectionHeading(eyebrow = "04 · 硬约束", title = "必去、避开与锁定项")
        }
        item {
            AppCard {
                BriefField(
                    value = brief.mustVisit.joinToString("、"),
                    onValueChange = { onBriefChange(brief.copy(mustVisit = splitList(it))) },
                    label = "必去（逗号或顿号分隔）",
                    placeholder = "西湖、灵隐寺",
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(10.dp))
                BriefField(
                    value = brief.avoid.joinToString("、"),
                    onValueChange = { onBriefChange(brief.copy(avoid = splitList(it))) },
                    label = "想避开",
                    placeholder = "过度拥挤路线、连续折返",
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(10.dp))
                BriefField(
                    value = brief.arrivalConstraint,
                    onValueChange = { onBriefChange(brief.copy(arrivalConstraint = it)) },
                    label = "抵达约束",
                    placeholder = "例如：杭州东站 10:10 抵达",
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(10.dp))
                BriefField(
                    value = brief.departureConstraint,
                    onValueChange = { onBriefChange(brief.copy(departureConstraint = it)) },
                    label = "返程约束",
                    placeholder = "例如：杭州东站 17:40 返程",
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(10.dp))
                BriefField(
                    value = brief.lockedItems.joinToString("、"),
                    onValueChange = { onBriefChange(brief.copy(lockedItems = splitList(it))) },
                    label = "明确锁定项（须匹配计划中的真实日期或地点）",
                    placeholder = "2026-12-29、中国丝绸博物馆、第2天",
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(4.dp))
                Text(
                    "抵达/返程时间单独作为交通约束发送；只有这里填写的真实日期、天次或计划地点会进入 locked_items。",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Spacer(Modifier.height(10.dp))
                BriefField(
                    value = brief.companions.joinToString("、"),
                    onValueChange = { onBriefChange(brief.copy(companions = splitList(it))) },
                    label = "同行关系（只写角色，不写真实姓名）",
                    placeholder = "伴侣、父母",
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        }
        if (!validation.isValid) {
            item {
                InfoBanner(
                    text = validation.errors.values.joinToString("；"),
                    tone = BannerTone.ERROR,
                )
            }
        }
        item {
            val pending = validation.clarifications
            if (pending.isNotEmpty()) {
                InfoBanner(
                    text = "提交后可能需要补充 ${pending.size} 项：${pending.joinToString("、") { it.prompt }}",
                    tone = BannerTone.WARNING,
                )
                Spacer(Modifier.height(10.dp))
            }
            PrimaryAction(
                text = if (pending.isEmpty()) "提交规划任务" else "提交并回答 ${pending.size} 个澄清问题",
                onClick = onSubmit,
                enabled = validation.isValid,
                leadingIcon = Icons.Rounded.Send,
                modifier = Modifier.fillMaxWidth(),
            )
            Spacer(Modifier.height(8.dp))
            Text(
                "提交后立即进入任务页；阶段按真实事件推进，不显示伪造百分比。",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(horizontal = 4.dp),
            )
        }
    }
}

@Composable
private fun BriefField(
    value: String,
    onValueChange: (String) -> Unit,
    label: String,
    placeholder: String,
    modifier: Modifier = Modifier,
    keyboardType: KeyboardType = KeyboardType.Text,
    isError: Boolean = false,
) {
    OutlinedTextField(
        value = value,
        onValueChange = onValueChange,
        modifier = modifier,
        label = { Text(label) },
        placeholder = { Text(placeholder) },
        singleLine = true,
        isError = isError,
        keyboardOptions = KeyboardOptions(keyboardType = keyboardType),
        shape = RoundedCornerShape(16.dp),
        textStyle = MaterialTheme.typography.bodyMedium,
    )
}

private fun splitList(raw: String): List<String> =
    raw.split('、', ',', '，', ';', '；').map { it.trim() }.filter { it.isNotBlank() }
