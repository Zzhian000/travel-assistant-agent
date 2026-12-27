package com.tripassistant.app.domain

import com.tripassistant.app.domain.model.BriefValidation
import com.tripassistant.app.domain.model.ClarificationQuestion
import com.tripassistant.app.domain.model.TravelBrief
import java.time.LocalDate
import java.time.format.DateTimeParseException
import java.time.temporal.ChronoUnit

object TripLimits {
    const val MIN_DAYS = 1
    const val MAX_DAYS = 4
    const val RECOMMENDED_MIN_DAYS = 2
}

object BriefEngine {
    private val knownDestinations = listOf(
        "杭州", "上海", "北京", "成都", "西安", "三亚", "厦门", "大理", "丽江", "南京",
        "苏州", "重庆", "广州", "深圳", "青岛", "湛江", "桂林", "长沙", "武汉", "昆明",
        "哈尔滨", "拉萨", "乌鲁木齐", "海口", "珠海", "泉州", "福州", "合肥", "南昌", "沈阳",
        "大连", "长春", "太原", "洛阳", "贵阳", "张家界", "黄山", "北海", "香港", "澳门",
        "东京", "京都", "大阪", "新加坡", "首尔",
    )
    private val originPatterns = listOf(
        Regex("""(?:从|由)\s*([\p{IsHan}A-Za-z·]{2,12}?)\s*(?:出发|启程|动身)"""),
        Regex("""出发地(?:是|为|[:：])?\s*([\p{IsHan}A-Za-z·]{2,12})"""),
        Regex("""(?:从|由)\s*([\p{IsHan}A-Za-z·]{2,12}?)\s*(?:到|去|前往)"""),
        Regex("""^\s*([\p{IsHan}A-Za-z·]{2,12}?)\s*出发"""),
    )
    private val destinationPatterns = listOf(
        Regex(
            """(?:从|由)\s*[\p{IsHan}A-Za-z·]{2,12}?\s*(?:到|去|前往)\s*""" +
                """([\p{IsHan}A-Za-z·]{2,12}?)(?=\s*(?:玩|旅游|旅行|待|逛|自由行|[，,。；;]|$|\d))""",
        ),
        Regex(
            """(?:去|前往|到)\s*([\p{IsHan}A-Za-z·]{2,12}?)""" +
                """(?=\s*(?:玩|旅游|旅行|待|逛|自由行|[，,。；;]|$|\d))""",
        ),
        Regex("""目的地(?:是|为|[:：])?\s*([\p{IsHan}A-Za-z·]{2,12})"""),
    )

    fun parseNaturalLanguage(
        text: String,
        base: TravelBrief = TravelBrief(),
        today: LocalDate = LocalDate.now(),
    ): TravelBrief {
        if (text.isBlank()) return base
        val explicitOrigin = originPatterns.firstNotNullOfOrNull { pattern ->
            pattern.find(text)?.groupValues?.getOrNull(1)?.trim()?.takeIf { it.isNotBlank() }
        }
        val explicitDestination = destinationPatterns.firstNotNullOfOrNull { pattern ->
            pattern.find(text)?.groupValues?.getOrNull(1)?.trim()?.takeIf { it.isNotBlank() }
        }
        val destinationMention = knownDestinations
            .mapNotNull { city ->
                text.indexOf(city)
                    .takeIf { it >= 0 && city != explicitOrigin }
                    ?.let { index -> index to city }
            }
            .minByOrNull { it.first }
            ?.second
        val destination = explicitDestination ?: destinationMention ?: base.destination
        val destinationChanged = destination.isNotBlank() && destination != base.destination
        val origin = explicitOrigin ?: if (destinationChanged) "" else base.origin
        val travelers = Regex("""(\d{1,2})\s*(?:个人|人|位)""").find(text)?.groupValues?.getOrNull(1)?.toIntOrNull()
            ?: base.travelers
        val explicitDays = Regex("""(?:玩|待|共)\s*(\d{1,2})\s*天""").find(text)?.groupValues?.getOrNull(1)?.toIntOrNull()
            ?: Regex("""(\d{1,2})\s*天""").find(text)?.groupValues?.getOrNull(1)?.toIntOrNull()
        val days = explicitDays ?: base.days
        val budget = Regex("""预算\s*(?:约|为|是)?\s*(\d{3,6})""").find(text)?.groupValues?.getOrNull(1)
            ?: Regex("""(\d{3,6})\s*(?:元|块)?\s*预算""").find(text)?.groupValues?.getOrNull(1)
            ?: Regex("""(\d{3,6})\s*元""").find(text)?.groupValues?.getOrNull(1)
            ?: base.budgetTotal
        val monthDay = Regex("""(\d{1,2})\s*月\s*(\d{1,2})\s*(?:日|号)""").find(text)
        var start = base.startDate
        var end = base.endDate
        if (monthDay == null && explicitDays != null && start.isNotBlank()) {
            end = runCatching {
                LocalDate.parse(start).plusDays((explicitDays - 1).coerceAtLeast(0).toLong()).toString()
            }.getOrDefault(end)
        }
        if (monthDay != null) {
            val month = monthDay.groupValues[1].toInt()
            val day = monthDay.groupValues[2].toInt()
            val parsed = runCatching { LocalDate.of(today.year, month, day) }.getOrNull()
            if (parsed != null && parsed.isBefore(today.minusDays(30))) {
                start = LocalDate.of(today.year + 1, month, day).toString()
            } else if (parsed != null) {
                start = parsed.toString()
            }
            if (end.isBlank() && days != null) {
                runCatching { LocalDate.parse(start).plusDays((days - 1).coerceAtLeast(0).toLong()).toString() }
                    .getOrNull()?.let { end = it }
            }
        }
        val preferences = buildList {
            if (!destinationChanged) addAll(base.preferences)
            if (Regex("慢|松弛|轻松|不赶").containsMatchIn(text)) add("慢节奏")
            if (Regex("亲子|带娃|孩子").containsMatchIn(text)) add("亲子友好")
            if (Regex("美食|吃").containsMatchIn(text)) add("本地美食")
            if (Regex("拍照|出片").containsMatchIn(text)) add("摄影友好")
            if (Regex("室内|下雨|雨天").containsMatchIn(text)) add("雨天备选")
        }.distinct()
        val mustVisit = Regex("""(?:必去|想去|一定要去)\s*([^，,。；;]+)""")
            .find(text)?.groupValues?.getOrNull(1)
            ?.split("、", "和")
            ?.map { it.trim() }
            ?.filter { it.isNotBlank() }
            .orEmpty().ifEmpty { if (destinationChanged) emptyList() else base.mustVisit }
        val avoid = Regex("""(?:避开|不要去|不去)\s*([^，,。；;]+)""")
            .find(text)?.groupValues?.getOrNull(1)
            ?.split("、", "和")
            ?.map { it.trim() }
            ?.filter { it.isNotBlank() }
            .orEmpty().ifEmpty { if (destinationChanged) emptyList() else base.avoid }
        val pace = when {
            Regex("很慢|躺平|放松").containsMatchIn(text) -> "很松弛"
            Regex("慢|松弛|轻松|不赶").containsMatchIn(text) -> "松弛"
            Regex("紧凑|多逛|暴走").containsMatchIn(text) -> "紧凑"
            else -> if (destinationChanged) "适中" else base.pace
        }
        val companions = when {
            Regex("一个人|独自|单人").containsMatchIn(text) -> emptyList()
            Regex("带父母|陪父母|和父母").containsMatchIn(text) -> listOf("父母")
            Regex("亲子|带娃|带孩子").containsMatchIn(text) -> listOf("亲子")
            Regex("伴侣|对象|夫妻").containsMatchIn(text) -> listOf("伴侣")
            else -> if (destinationChanged) emptyList() else base.companions
        }
        val parsedTravelers = if (Regex("一个人|独自|单人").containsMatchIn(text)) 1 else travelers
        return base.copy(
            naturalLanguage = text,
            origin = origin,
            destination = destination,
            startDate = start,
            endDate = end,
            days = days,
            travelers = parsedTravelers,
            budgetTotal = budget,
            preferences = preferences,
            pace = pace,
            accommodation = if (destinationChanged) "" else base.accommodation,
            companions = companions,
            arrivalConstraint = if (destinationChanged) "" else base.arrivalConstraint,
            departureConstraint = if (destinationChanged) "" else base.departureConstraint,
            mustVisit = mustVisit,
            avoid = avoid,
        )
    }

    fun validate(input: TravelBrief, today: LocalDate = LocalDate.now()): BriefValidation {
        val parsed = if (input.destination.isBlank() && input.naturalLanguage.isNotBlank()) {
            parseNaturalLanguage(input.naturalLanguage, input, today)
        } else {
            input
        }
        var normalized = parsed.copy(
            destination = parsed.destination.trim(),
            origin = parsed.origin.trim().ifBlank { "出发地待定" },
            budgetScope = parsed.budgetScope.trim().ifBlank { "总预算 · 舒适型" },
            pace = parsed.pace.trim().ifBlank { "松弛" },
            transport = parsed.transport.trim().ifBlank { "公共交通 + 步行" },
            accommodation = parsed.accommodation.trim().ifBlank { "交通便利的市中心区域" },
            dailyStartTime = parsed.dailyStartTime.ifBlank { "09:00" },
            dailyEndTime = parsed.dailyEndTime.ifBlank { "19:00" },
        )
        val errors = mutableMapOf<String, String>()
        val clarifications = mutableListOf<ClarificationQuestion>()

        if (normalized.destination.isBlank()) {
            if (normalized.naturalLanguage.isBlank()) {
                errors["destination"] = "请填写目的地，或在自然语言简报中说明"
            } else {
                clarifications += ClarificationQuestion(
                    "destination",
                    "这趟旅行想去哪里？",
                    "例如：杭州、成都或京都",
                )
            }
        }
        if (normalized.travelers !in 1..20) {
            errors["travelers"] = "出行人数需为 1–20 人"
        }
        val hasStart = normalized.startDate.isNotBlank()
        val hasEnd = normalized.endDate.isNotBlank()
        if (!hasStart || !hasEnd) {
            clarifications += ClarificationQuestion(
                "dates",
                "大概什么时候出发、玩几天？",
                "例如：12月28日出发，玩3天",
            )
        } else {
            val start = parseDate(normalized.startDate)
            val end = parseDate(normalized.endDate)
            if (start == null || end == null) {
                errors["dates"] = "日期格式应为 YYYY-MM-DD"
            } else {
                if (end.isBefore(start)) errors["endDate"] = "返程日期不能早于出发日期"
                val span = ChronoUnit.DAYS.between(start, end).toInt() + 1
                if (span > TripLimits.MAX_DAYS) {
                    errors["dates"] = "本期单城市行程支持 1–${TripLimits.MAX_DAYS} 天，推荐 2–${TripLimits.MAX_DAYS} 日"
                }
                if (normalized.days != null && normalized.days != span) {
                    normalized = normalized.copy(days = span)
                } else if (normalized.days == null) {
                    normalized = normalized.copy(days = span)
                }
            }
        }
        normalized.budgetTotal.trim().toDoubleOrNull().let { budget ->
            if (normalized.budgetTotal.isNotBlank() && (budget == null || budget < 0)) {
                errors["budget"] = "预算应为非负数字"
            } else if (normalized.budgetTotal.isBlank()) {
                clarifications += ClarificationQuestion(
                    "budget",
                    "预算总额大概是多少？",
                    "不知道也可以回复“先不定，按舒适型估算”",
                )
            }
        }
        if (normalized.dailyStartTime >= normalized.dailyEndTime) {
            errors["time"] = "每日结束时间需晚于开始时间"
        }
        return BriefValidation(
            errors = errors,
            clarifications = clarifications.take(3),
            normalized = normalized,
        )
    }

    fun applyClarification(
        brief: TravelBrief,
        answers: Map<String, String>,
        today: LocalDate = LocalDate.now(),
    ): TravelBrief {
        val answerText = answers.values.filter { it.isNotBlank() }.joinToString("，")
        val parsed = parseNaturalLanguage(answerText, brief, today)
        val budgetText = answers["budget"].orEmpty()
        val budget = when {
            Regex("不定|不知道|估算|你定").containsMatchIn(budgetText) -> brief.budgetTotal.ifBlank { "5000" }
            Regex("\\d+").containsMatchIn(budgetText) -> Regex("\\d+").find(budgetText)?.value.orEmpty()
            else -> parsed.budgetTotal
        }
        val destination = answers["destination"].orEmpty().let { value ->
            knownDestinations.firstOrNull { it in value } ?: value.trim().ifBlank { parsed.destination }
        }
        return parsed.copy(
            destination = destination,
            budgetTotal = budget,
            days = parsed.days ?: parsed.startDate.takeIf { it.isNotBlank() }?.let { start ->
                val startDate = parseDate(start)
                val endDate = parseDate(parsed.endDate)
                if (startDate != null && endDate != null) {
                    ChronoUnit.DAYS.between(startDate, endDate).toInt() + 1
                } else null
            },
        )
    }

    private fun parseDate(value: String): LocalDate? = try {
        LocalDate.parse(value)
    } catch (_: DateTimeParseException) {
        null
    }
}
