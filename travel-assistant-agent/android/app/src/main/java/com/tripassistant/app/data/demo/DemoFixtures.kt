package com.tripassistant.app.data.demo

import com.tripassistant.app.domain.BudgetMath
import com.tripassistant.app.domain.TripLimits
import com.tripassistant.app.domain.model.AnonymousIdentity
import com.tripassistant.app.domain.model.ConnectionInfo
import com.tripassistant.app.domain.model.ConnectionStatus
import com.tripassistant.app.domain.model.EvidenceItem
import com.tripassistant.app.domain.model.ItineraryDay
import com.tripassistant.app.domain.model.ItineraryItem
import com.tripassistant.app.domain.model.MemoryConsent
import com.tripassistant.app.domain.model.MemoryItem
import com.tripassistant.app.domain.model.PlanVersion
import com.tripassistant.app.domain.model.RagHit
import com.tripassistant.app.domain.model.RagStatus
import com.tripassistant.app.domain.model.TaskStage
import com.tripassistant.app.domain.model.TaskStatus
import com.tripassistant.app.domain.model.TransitLeg
import com.tripassistant.app.domain.model.TravelBrief
import com.tripassistant.app.domain.model.TripPlan
import com.tripassistant.app.domain.model.AppState
import java.time.LocalDate
import java.time.temporal.ChronoUnit
import java.util.Locale

object DemoFixtures {
    const val SEEDED_AT = "2026-12-25T09:30:00+08:00"
    private const val RETRIEVED_AT = "2026-12-20T10:00:00+08:00"
    private const val VALID_UNTIL = "2027-03-31T23:59:59+08:00"

    val defaultBrief = TravelBrief(
        naturalLanguage = "2个人去杭州玩3天，12月28日出发，预算6000元，想慢一点，必去西湖，避开过度拥挤的路线。",
        origin = "上海",
        destination = "杭州",
        startDate = "2026-12-28",
        endDate = "2026-12-30",
        days = 3,
        travelers = 2,
        budgetTotal = "6000",
        budgetScope = "两人总预算 · 舒适型",
        currency = "CNY",
        preferences = listOf("慢节奏", "本地美食", "雨天有备选"),
        pace = "松弛",
        transport = "公共交通 + 步行",
        accommodation = "湖滨 / 龙翔桥地铁站周边",
        companions = listOf("伴侣"),
        mustVisit = listOf("西湖"),
        avoid = listOf("过度拥挤路线", "连续折返"),
        arrivalConstraint = "杭州东站 10:10 抵达",
        departureConstraint = "杭州东站 17:40 返程",
        lockedItems = emptyList(),
        dailyStartTime = "09:00",
        dailyEndTime = "19:00",
    )

    val evidence: List<EvidenceItem> = listOf(
        EvidenceItem(
            id = "seed-rag-westlake",
            title = "西湖景区慢行路线与时段建议",
            source = "受控演示语料 · 杭州慢游种子",
            retrievedAt = RETRIEVED_AT,
            validUntil = VALID_UNTIL,
            status = "seed_demo",
            excerpt = "建议将西湖拆分为北线园林与南线博物馆两组，单次步行控制在 2–3 小时，避开午间客流峰值。",
            confidence = 0.91,
            tags = listOf("杭州", "西湖", "慢节奏"),
        ),
        EvidenceItem(
            id = "seed-rag-silk",
            title = "中国丝绸博物馆雨天参观备选",
            source = "受控演示语料 · 室内场馆种子",
            retrievedAt = RETRIEVED_AT,
            validUntil = VALID_UNTIL,
            status = "seed_demo",
            excerpt = "馆内展览适合作为雨天室内替代，建议出发前在官方渠道复核预约与开放安排；本应用不承诺实时开放状态。",
            confidence = 0.87,
            tags = listOf("室内", "雨天", "博物馆"),
        ),
        EvidenceItem(
            id = "seed-rag-transit",
            title = "杭州东站至湖滨区域交通估算",
            source = "受控演示语料 · 交通拓扑种子",
            retrievedAt = RETRIEVED_AT,
            validUntil = VALID_UNTIL,
            status = "seed_demo",
            excerpt = "地铁 1 号线至龙翔桥约 25 分钟，出站步行约 10 分钟；以上为演示估算，不含实时运营调整。",
            confidence = 0.82,
            tags = listOf("交通", "地铁", "估算"),
        ),
        EvidenceItem(
            id = "seed-rag-food",
            title = "湖滨与河坊街餐饮片区提示",
            source = "受控演示语料 · 餐饮分区种子",
            retrievedAt = RETRIEVED_AT,
            validUntil = VALID_UNTIL,
            status = "seed_demo",
            excerpt = "湖滨适合晚餐后步行返程，河坊街适合安排一次小吃体验；高峰排队时长需现场判断。",
            confidence = 0.78,
            tags = listOf("餐饮", "湖滨", "河坊街"),
        ),
        EvidenceItem(
            id = "seed-map-demo",
            title = "演示路线接驳与时长估算",
            source = "本地确定性拓扑 · 非实时导航",
            retrievedAt = "2026-12-25T09:20:00+08:00",
            validUntil = VALID_UNTIL,
            status = "seed_demo",
            excerpt = "路线腿使用街区级确定性估算，用于比较顺序与节奏；未连接实时地图，不代表实时路况。",
            confidence = 0.70,
            tags = listOf("路线", "交通腿", "演示"),
        ),
        EvidenceItem(
            id = "seed-policy-pace",
            title = "慢节奏约束规则",
            source = "用户简报 + 确定性规则",
            retrievedAt = "2026-12-25T09:25:00+08:00",
            validUntil = null,
            status = "user_input",
            excerpt = "每天最多 2 个核心游览点，下午保留弹性，连续步行不超过 2.5 小时。",
            confidence = 1.0,
            isDemoSeed = false,
            tags = listOf("用户约束", "慢节奏"),
        ),
    )

    fun sampleTrip(): TripPlan {
        val budget = BudgetMath.summary(
            amounts = mapOf(
                "transport" to 1200.0,
                "stay" to 1650.0,
                "food" to 900.0,
                "tickets" to 480.0,
                "local" to null,
                "shopping" to 300.0,
                "buffer" to 400.0,
            ),
            limit = 6000.0,
            notes = mapOf(
                "local" to "演算依赖市内分段打车次数，出发前核实",
                "transport" to "上海往返杭州高铁估算，非实时票价",
                "stay" to "2 晚中档酒店估算，不含节假日浮动",
            ),
        )
        val days = listOf(
            ItineraryDay(
                day = 1,
                date = "12月28日 · 周一",
                title = "抵达与西湖西岸落日",
                summary = "轻松抵达，先完成入住与湖边慢行，不堆叠景点。",
                items = listOf(
                    ItineraryItem(
                        id = "d1_arrive",
                        startTime = "10:10",
                        endTime = "10:40",
                        title = "杭州东站抵达",
                        category = "锁定项",
                        description = "抵达后预留 30 分钟出站与集合，不安排紧接行程。",
                        location = "杭州东站到达层",
                        sourceIds = listOf("seed-rag-transit"),
                        tags = listOf("抵达", "锁定"),
                        locked = true,
                        transitAfter = TransitLeg(
                            mode = "地铁 4→1 号线",
                            durationMinutes = 35,
                            distanceKm = 10.8,
                            note = "至龙翔桥站，换乘步行约 5 分钟",
                            sourceId = "seed-rag-transit",
                        ),
                    ),
                    ItineraryItem(
                        id = "d1_lunch",
                        startTime = "11:40",
                        endTime = "12:50",
                        title = "湖滨杭帮菜午餐",
                        category = "餐饮",
                        description = "选择可预约的本地菜馆，避免抵达首餐排长队。",
                        location = "湖滨商圈",
                        sourceIds = listOf("seed-rag-food"),
                        tags = listOf("本地美食", "可预约"),
                        transitAfter = TransitLeg(
                            mode = "步行",
                            durationMinutes = 12,
                            distanceKm = 0.8,
                            note = "沿湖滨步道向西，坡度平缓",
                        ),
                    ),
                    ItineraryItem(
                        id = "d1_westlake",
                        startTime = "13:20",
                        endTime = "16:40",
                        title = "西湖西岸慢行",
                        category = "核心游览",
                        description = "曲院风荷—杨公堤小环线，途中安排 2 次休息；雨天切换室内备选。",
                        location = "西湖西岸",
                        sourceIds = listOf("seed-rag-westlake", "seed-map-demo"),
                        tags = listOf("必去", "慢节奏", "弹性"),
                        transitAfter = TransitLeg(
                            mode = "公交",
                            durationMinutes = 18,
                            distanceKm = 3.2,
                            note = "返回湖滨晚餐，班次需出发前复核",
                        ),
                    ),
                    ItineraryItem(
                        id = "d1_dinner",
                        startTime = "17:15",
                        endTime = "18:35",
                        title = "湖滨晚餐与散步",
                        category = "餐饮",
                        description = "晚餐后步行回酒店，为第二天留足体力。",
                        location = "湖滨商圈",
                        sourceIds = listOf("seed-rag-food"),
                        tags = listOf("轻量", "步行可达"),
                    ),
                ),
            ),
            ItineraryDay(
                day = 2,
                date = "12月29日 · 周二",
                title = "灵隐晨光与茶田午后",
                summary = "早出发避开人潮，下午只保留一个茶田体验并预留雨天替代。",
                items = listOf(
                    ItineraryItem(
                        id = "d2_lingyin",
                        startTime = "08:50",
                        endTime = "11:20",
                        title = "灵隐飞来峰 · 预约早场",
                        category = "核心游览",
                        description = "尽量预约最早场次，按单向路线参观；门票与开放状态需出发前复核。",
                        location = "灵隐景区",
                        sourceIds = listOf("seed-rag-westlake"),
                        tags = listOf("早场", "预约优先"),
                        transitAfter = TransitLeg(
                            mode = "打车",
                            durationMinutes = 20,
                            distanceKm = 5.4,
                            note = "至天竺片区午餐，预留等车缓冲",
                        ),
                    ),
                    ItineraryItem(
                        id = "d2_lunch",
                        startTime = "11:45",
                        endTime = "12:55",
                        title = "天竺素斋午餐",
                        category = "餐饮",
                        description = "选择翻台快、可少油少辣的套餐；具体营业时间待核实。",
                        location = "天竺片区",
                        sourceIds = listOf("seed-rag-food"),
                        tags = listOf("午餐", "机动"),
                        transitAfter = TransitLeg(
                            mode = "公交",
                            durationMinutes = 24,
                            distanceKm = 4.6,
                            note = "至龙井村，山路弯道请预留缓冲",
                        ),
                    ),
                    ItineraryItem(
                        id = "d2_tea",
                        startTime = "14:30",
                        endTime = "16:20",
                        title = "龙井村茶田漫步",
                        category = "户外体验",
                        description = "沿平缓村道慢走，不安排长距离爬山；遇雨改去室内博物馆。",
                        location = "龙井村",
                        sourceIds = listOf("seed-rag-westlake", "seed-map-demo"),
                        tags = listOf("户外", "雨天可替换"),
                        transitAfter = TransitLeg(
                            mode = "打车",
                            durationMinutes = 28,
                            distanceKm = 8.1,
                            note = "返回湖滨，晚高峰预留额外 10 分钟",
                        ),
                    ),
                    ItineraryItem(
                        id = "d2_dinner",
                        startTime = "17:05",
                        endTime = "18:25",
                        title = "河坊街晚餐",
                        category = "餐饮",
                        description = "以小吃组合为主，避开正街最拥挤时段。",
                        location = "河坊街",
                        sourceIds = listOf("seed-rag-food"),
                        tags = listOf("本地美食", "避开高峰"),
                    ),
                ),
            ),
            ItineraryDay(
                day = 3,
                date = "12月30日 · 周三",
                title = "西溪留白与从容返程",
                summary = "以半天轻游览收尾，15:30 前回到酒店取行李。",
                items = listOf(
                    ItineraryItem(
                        id = "d3_xixi",
                        startTime = "09:20",
                        endTime = "11:40",
                        title = "西溪湿地小环线",
                        category = "核心游览",
                        description = "只走东区小环线，不横穿全园；游船依赖天气，现场决定。",
                        location = "西溪国家湿地公园东区",
                        sourceIds = listOf("seed-rag-westlake", "seed-map-demo"),
                        tags = listOf("轻量", "留白"),
                        transitAfter = TransitLeg(
                            mode = "地铁 + 步行",
                            durationMinutes = 32,
                            distanceKm = 9.2,
                            note = "返回湖滨取行李并午餐",
                            sourceId = "seed-rag-transit",
                        ),
                    ),
                    ItineraryItem(
                        id = "d3_lunch",
                        startTime = "12:20",
                        endTime = "13:35",
                        title = "酒店周边午餐",
                        category = "餐饮",
                        description = "退房后寄存行李，轻松用餐并核对返程车次。",
                        location = "湖滨 / 龙翔桥",
                        sourceIds = listOf("seed-rag-food"),
                        tags = listOf("收尾", "交通便利"),
                    ),
                    ItineraryItem(
                        id = "d3_oldstreet",
                        startTime = "14:20",
                        endTime = "15:35",
                        title = "南宋御街慢逛",
                        category = "弹性体验",
                        description = "可取消的短时漫步；如疲劳直接回酒店休息。",
                        location = "南宋御街",
                        sourceIds = listOf("seed-map-demo"),
                        tags = listOf("可取消", "慢节奏"),
                        transitAfter = TransitLeg(
                            mode = "地铁 1 号线",
                            durationMinutes = 25,
                            distanceKm = 8.7,
                            note = "定安路至杭州东站，预留进站时间",
                            sourceId = "seed-rag-transit",
                        ),
                    ),
                    ItineraryItem(
                        id = "d3_depart",
                        startTime = "17:40",
                        endTime = "18:10",
                        title = "杭州东站返程",
                        category = "锁定项",
                        description = "大交通班次已锁定；建议提前 55 分钟抵达车站。",
                        location = "杭州东站",
                        sourceIds = listOf("seed-rag-transit"),
                        tags = listOf("返程", "锁定"),
                        locked = true,
                    ),
                ),
            ),
        )
        return TripPlan(
            tripId = "trip_demo_hangzhou_3d",
            title = "杭州三日 · 松弛西湖线",
            status = "confirmed",
            destination = "杭州",
            dateRange = "2026.12.28–12.30 · 3天2晚",
            travelers = 2,
            summary = "为两位偏好慢节奏的旅行者设计：每天只保留一个核心体验，交通衔接留足缓冲，并为雨天保留室内替代。",
            days = days,
            accommodationArea = "湖滨银泰 / 龙翔桥地铁站周边",
            accommodationNote = "优先选择可寄存行李、步行可达湖滨与地铁 1 号线的中档酒店；酒店与价格未实时锁定。",
            lockedItems = listOf("杭州东站 10:10 抵达", "杭州东站 17:40 返程"),
            budget = budget,
            evidence = evidence,
            updatedAt = SEEDED_AT,
            currentVersion = 1,
            demoMode = true,
            warnings = listOf(
                "当前为无 Key 演示模式：路线时长、票价、开放时间均为 seed_demo，不代表实时信息。",
                "市内交通与应急预留仍有一项待核实；未知项不会按 0 元计算。",
            ),
        )
    }

    fun sampleVersions(): List<PlanVersion> = listOf(
        PlanVersion(
            version = 1,
            createdAt = SEEDED_AT,
            source = "initial_task",
            snapshot = sampleTrip(),
            summary = "首次规划 · 慢节奏西湖三日线",
        ),
    )

    fun seededMemories(): List<MemoryItem> = listOf(
        MemoryItem(
            id = "mem_seed_pace",
            kind = "preference",
            title = "偏好松弛、少折返的节奏",
            content = "每天最多安排两个核心体验，下午留出休息或临时决定的空间。",
            source = "演示种子 · 偏好卡",
            sourceRef = "seed://memory/preference/pace",
            createdAt = SEEDED_AT,
            updatedAt = SEEDED_AT,
            confidence = 0.88,
            consent = false,
            status = "disabled",
            isDemoSeed = true,
        ),
        MemoryItem(
            id = "mem_seed_stepfree",
            kind = "constraint",
            title = "优先少台阶路线",
            content = "路线和场馆优先选择平缓、少台阶的可达路径；如无法确认会在行前提示。",
            source = "演示种子 · 模拟简报",
            sourceRef = "seed://memory/constraint/step-free",
            createdAt = SEEDED_AT,
            updatedAt = SEEDED_AT,
            confidence = 0.76,
            consent = false,
            status = "disabled",
            isDemoSeed = true,
        ),
        MemoryItem(
            id = "mem_seed_crowd",
            kind = "preference",
            title = "热门场馆优先早场",
            content = "需要预约的热门场馆尽量安排最早场或工作日早段，减少排队与拥挤。",
            source = "演示种子 · 用户偏好",
            sourceRef = "seed://memory/preference/early-slot",
            createdAt = SEEDED_AT,
            updatedAt = SEEDED_AT,
            confidence = 0.84,
            consent = false,
            status = "disabled",
            isDemoSeed = true,
        ),
    )

    val ragCorpus = listOf(
        RagHit("chunk_westlake_1", "doc_westlake", "西湖慢行路线", "将西湖北线与南线拆开，单次步行控制在 2–3 小时，并在午后安排室内休息。", "受控演示语料 · 杭州慢游种子", 0.94, "local_seed", true, listOf("杭州", "西湖", "慢节奏")),
        RagHit("chunk_silk_1", "doc_silk", "中国丝绸博物馆雨天备选", "可作为西湖南线的室内替代；开放和预约状态需出发前在官方渠道复核。", "受控演示语料 · 室内场馆种子", 0.89, "local_seed", true, listOf("室内", "雨天", "博物馆")),
        RagHit("chunk_transit_1", "doc_transit", "杭州东站接驳估算", "杭州东站乘地铁 1 号线至龙翔桥约 25 分钟，出站步行约 10 分钟。", "受控演示语料 · 交通拓扑种子", 0.85, "local_seed", true, listOf("交通", "地铁")),
        RagHit("chunk_food_1", "doc_food", "湖滨晚餐片区", "湖滨适合晚餐后步行返程；正餐建议提前预约，小吃街避开 18:30–20:00 高峰。", "受控演示语料 · 餐饮分区种子", 0.80, "local_seed", true, listOf("餐饮", "湖滨")),
        RagHit("chunk_budget_1", "doc_budget", "七类预算口径", "预算拆分为交通、住宿、餐饮、门票、市内交通、购物与应急预留；未知项不计作 0。", "本地确定性规则", 0.98, "local_seed", true, listOf("预算", "口径")),
    )

    fun planStages(): List<TaskStage> = listOf(
        TaskStage("brief", "理解简报", "提取日期、人数、预算与硬约束"),
        TaskStage("retrieve", "并行检索", "同时召回授权记忆与受控知识库"),
        TaskStage("build", "编排路线", "生成按日时间线、交通腿与住宿区域"),
        TaskStage("validate", "约束校验", "检查锁定项、时间窗与七类预算"),
        TaskStage("commit", "提交版本", "原子保存新的计划快照"),
    )

    fun planFromBrief(brief: TravelBrief, taskId: String): TripPlan {
        val destination = brief.destination.ifBlank { "目的地" }
        val start = runCatching { LocalDate.parse(brief.startDate) }.getOrElse { LocalDate.of(2026, 12, 28) }
        val end = runCatching { LocalDate.parse(brief.endDate) }.getOrElse { start.plusDays(2) }
        val dayCount = (ChronoUnit.DAYS.between(start, end).toInt() + 1)
            .coerceIn(TripLimits.MIN_DAYS, TripLimits.MAX_DAYS)
        val dateLabels = (0 until dayCount).map { offset ->
            val date = start.plusDays(offset.toLong())
            val weekday = when (date.dayOfWeek.value) {
                1 -> "周一"
                2 -> "周二"
                3 -> "周三"
                4 -> "周四"
                5 -> "周五"
                6 -> "周六"
                else -> "周日"
            }
            "${date.monthValue}月${date.dayOfMonth}日 · $weekday"
        }
        val limit = brief.budgetTotal.toDoubleOrNull() ?: 5000.0
        val base = sampleTrip()
        val tripId = "trip_${taskId.removePrefix("task_")}"
        if (destination == "杭州" && dayCount == 3) {
            return base.copy(
                tripId = tripId,
                title = "杭州三日 · 松弛西湖线",
                dateRange = "${start.toString().replace("-", ".")} – ${end.monthValue.toString().padStart(2, '0')}.${end.dayOfMonth.toString().padStart(2, '0')} · 3 天 2 晚",
                travelers = brief.travelers,
                days = base.days.mapIndexed { index, day -> day.copy(date = dateLabels[index]) },
                lockedItems = brief.lockedItems.ifEmpty { base.lockedItems },
                summary = "为 ${brief.travelers} 位偏好${brief.pace}节奏的旅行者设计：每天只保留一个核心体验，并为雨天与交通留出弹性。",
                budget = BudgetMath.withLimit(base.budget, limit),
                updatedAt = "2026-12-25T10:05:00+08:00",
                currentVersion = 1,
                demoMode = true,
            )
        }
        val genericAccommodation = brief.accommodation.trim().let { requested ->
            val looksLikeHangzhouSeed = destination != "杭州" &&
                (requested.contains("湖滨") || requested.contains("龙翔桥") || requested.contains("西湖"))
            requested.takeUnless { it.isBlank() || looksLikeHangzhouSeed }
                ?: "$destination 市中心 · 待确认"
        }
        val mustVisitLabel = brief.mustVisit.firstOrNull()?.trim().orEmpty()
        val genericDays = dateLabels.mapIndexed { index, date ->
            val day = index + 1
            val last = day == dayCount
            ItineraryDay(
                day = day,
                date = date,
                title = when {
                    day == 1 -> "抵达${destination} · 轻松熟悉街区"
                    last -> "${destination}留白收尾 · 从容返程"
                    else -> "${destination}核心体验 · 慢节奏探索"
                },
                summary = "结构化演示模板：该目的地未纳入实时语料与地图 provider，地点与时长均需在出发前复核。",
                items = listOf(
                    ItineraryItem(
                        id = "d${day}_arrive",
                        startTime = "10:00",
                        endTime = "11:00",
                        title = if (day == 1) "抵达${destination}并存放行李" else "酒店早餐与弹性出发",
                        category = "弹性留白",
                        description = "不设硬性集合点；行前请在官方渠道确认交通与住宿信息。",
                        location = genericAccommodation,
                        tags = listOf("演示模板", "待核实"),
                    ),
                    ItineraryItem(
                        id = "d${day}_core",
                        startTime = "11:20",
                        endTime = "12:30",
                        title = "${destination}本地午餐",
                        category = "餐饮",
                        description = "按预算与饮食偏好选择，并预留排队缓冲。",
                        location = "$destination 中心片区",
                        sourceIds = listOf("seed-policy-pace"),
                        tags = listOf("本地美食"),
                        transitAfter = TransitLeg(
                            mode = "公共交通 + 步行",
                            durationMinutes = 20,
                            note = "街区级估算，非实时导航",
                            sourceId = "seed-map-demo",
                        ),
                    ),
                    ItineraryItem(
                        id = "d${day}_afternoon",
                        startTime = "14:00",
                        endTime = "16:20",
                        title = when {
                            last -> "可取消的周边漫步"
                            mustVisitLabel.isNotBlank() -> "$mustVisitLabel（演示位置）"
                            else -> "${destination}核心片区慢游"
                        },
                        category = if (last) "弹性体验" else "核心游览",
                        description = "该目的地未覆盖实时知识；如临时闭馆或天气不佳，请在官方渠道复核后切换备选。",
                        location = mustVisitLabel.ifBlank { "$destination 核心片区" },
                        sourceIds = listOf("seed-map-demo"),
                        tags = listOf(brief.pace, "雨天可替换", "演示模板"),
                    ),
                    ItineraryItem(
                        id = "d${day}_dinner",
                        startTime = "17:20",
                        endTime = "18:30",
                        title = "晚餐与返程准备",
                        category = "餐饮",
                        description = "结束时间不晚于 ${brief.dailyEndTime}，保留休息时间。",
                        location = "$destination 市中心",
                        sourceIds = listOf("seed-policy-pace"),
                        tags = listOf("留白"),
                    ),
                ),
            )
        }
        val routeEvidence = evidence.first { it.id == "seed-map-demo" }
        val paceEvidence = evidence.first { it.id == "seed-policy-pace" }
        val unknownEvidence = routeEvidence.copy(
            id = "seed-coverage-gap",
            title = "$destination 知识覆盖提示",
            source = "受控演示语料 · 覆盖说明",
            excerpt = "演示 RAG 仅包含少量受控种子与通用预算/节奏规则；当前目的地未覆盖实时事实。",
            confidence = 0.55,
            tags = listOf(destination, "覆盖说明", "待核实"),
        )
        return base.copy(
            tripId = tripId,
            title = "${destination}${dayCount}日 · 松弛探索线",
            destination = destination,
            dateRange = "${start.toString().replace("-", ".")} – ${end.toString().replace("-", ".")} · $dayCount 天",
            travelers = brief.travelers,
            summary = "为 ${brief.travelers} 位旅行者生成的确定性演示模板；未覆盖该目的地的实时开放、票价或天气。",
            days = genericDays,
            accommodationArea = genericAccommodation,
            accommodationNote = "当前目的地未覆盖实时住宿与地图数据；请按预算、交通与安全需求自行核实位置和价格。",
            lockedItems = brief.lockedItems,
            budget = BudgetMath.summary(
                amounts = mapOf(
                    "transport" to (limit * 0.22),
                    "stay" to (limit * 0.30),
                    "food" to (limit * 0.16),
                    "tickets" to (limit * 0.08),
                    "local" to null,
                    "shopping" to (limit * 0.06),
                    "buffer" to (limit * 0.08),
                ),
                limit = limit,
                notes = mapOf("local" to "未覆盖该目的地市内交通模型，保持未知"),
            ),
            evidence = listOf(unknownEvidence, routeEvidence, paceEvidence),
            updatedAt = "2026-12-25T10:05:00+08:00",
            currentVersion = 1,
            demoMode = true,
            warnings = listOf(
                "当前目的地未覆盖实时 provider：路线、开放、天气与票价均为演示/未知状态。",
                "未知预算项不会按 0 元计算。",
            ),
        )
    }

    fun editStages(): List<TaskStage> = listOf(
        TaskStage("interpret", "理解调整", "只解析被提及的差异"),
        TaskStage("rebase", "校验基线", "核对当前版本与锁定项"),
        TaskStage("diff", "生成差异", "形成 ChangeProposal，不覆盖当前版本"),
        TaskStage("ready", "等待确认", "由你决定确认、拒绝或放弃"),
    )

    fun initialState(): AppState = AppState(
        initialized = true,
        brief = defaultBrief,
        currentTrip = sampleTrip(),
        versions = sampleVersions(),
        memories = seededMemories(),
        memoryConsent = MemoryConsent(asked = false),
        ragStatus = RagStatus(
            activeProvider = "local_seed",
            configuredProvider = "local_seed",
            configured = true,
            localDocuments = 5,
            localChunks = 5,
            warnings = listOf("演示知识库仅含受控种子片段，不提供实时开放时间、票价或天气。"),
        ),
        connection = ConnectionStatus.LOCAL_DEMO,
        connectionInfo = ConnectionInfo(
            checkedAt = SEEDED_AT,
            message = "本地演示引擎已就绪，无需任何供应商密钥",
            latencyMs = 0,
        ),
        identity = AnonymousIdentity(
            installationId = "demo-installation-local",
            sessionId = "sess_demo_local",
            deviceId = "device_demo_local",
            tokenExpiresAt = "本地演示会话 · 不会上传设备数据",
        ),
        showConsentPrompt = true,
    )

    fun searchRag(query: String): List<RagHit> {
        val normalized = query.lowercase().trim()
        if (normalized.isBlank()) return ragCorpus.take(3)
        val terms = normalized.split(Regex("\\s+|，|。|的|和|怎么|什么")).filter { it.length >= 1 }
        return ragCorpus.map { hit ->
            val haystack = "${hit.title} ${hit.snippet} ${hit.tags.joinToString(" ")}".lowercase()
            val matched = terms.count { it in haystack }
            hit.copy(score = hit.score * 0.55 + matched * 0.12)
        }.sortedByDescending { it.score }
    }
}
