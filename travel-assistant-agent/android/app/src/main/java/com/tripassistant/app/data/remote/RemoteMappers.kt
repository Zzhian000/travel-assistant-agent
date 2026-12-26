package com.tripassistant.app.data.remote

import com.tripassistant.app.domain.BudgetMath
import com.tripassistant.app.domain.model.BudgetCertainty
import com.tripassistant.app.domain.model.ChangeDiff
import com.tripassistant.app.domain.model.ChangeProposal
import com.tripassistant.app.domain.model.DiffKind
import com.tripassistant.app.domain.model.EvidenceItem
import com.tripassistant.app.domain.model.ItineraryDay
import com.tripassistant.app.domain.model.ItineraryItem
import com.tripassistant.app.domain.model.MemoryItem
import com.tripassistant.app.domain.model.PlanVersion
import com.tripassistant.app.domain.model.PendingClarification
import com.tripassistant.app.domain.model.ProposalStatus
import com.tripassistant.app.domain.model.StageStatus
import com.tripassistant.app.domain.model.TaskKind
import com.tripassistant.app.domain.model.TaskSnapshot
import com.tripassistant.app.domain.model.TaskStage
import com.tripassistant.app.domain.model.TaskStatus
import com.tripassistant.app.domain.model.TransitLeg
import com.tripassistant.app.domain.model.TripPlan
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import com.tripassistant.app.ui.ContractLabels
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale

object RemoteMappers {
    private val stageOrder = listOf(
        "normalize_input", "load_context", "research", "plan", "validate", "repair", "finalize",
    )

    fun task(dto: TaskSnapshotDto): TaskSnapshot {
        val status = when (dto.status.lowercase()) {
            "queued" -> TaskStatus.QUEUED
            "running" -> TaskStatus.RUNNING
            "awaiting_input" -> TaskStatus.AWAITING_INPUT
            "succeeded" -> TaskStatus.SUCCEEDED
            "failed" -> TaskStatus.FAILED
            "cancelled" -> TaskStatus.CANCELLED
            "expired" -> TaskStatus.EXPIRED
            else -> TaskStatus.RUNNING
        }
        val labels = linkedMapOf(
            "normalize_input" to ("理解简报" to "提取日期、人数、预算与硬约束"),
            "load_context" to ("读取记忆" to "读取已授权长期记忆与受控知识"),
            "research" to ("并行检索" to "同时核验路线、场馆与证据"),
            "plan" to ("编排路线" to "生成按日时间线、交通腿与住宿区域"),
            "validate" to ("约束校验" to "检查锁定项、时间窗与七类预算"),
            "repair" to ("有限修复" to "只修复未通过约束，不覆盖锁定项"),
            "finalize" to ("提交版本" to "原子保存新的计划快照"),
        )
        val stages = stageOrder.map { id ->
            val state = when {
                id in dto.completed_stages -> StageStatus.DONE
                id == dto.current_stage -> if (status == TaskStatus.FAILED) StageStatus.FAILED else StageStatus.RUNNING
                status == TaskStatus.SUCCEEDED -> StageStatus.DONE
                else -> StageStatus.PENDING
            }
            TaskStage(id, labels.getValue(id).first, labels.getValue(id).second, state)
        }
        val pending = dto.pending_interrupt?.questions?.firstOrNull()
        val question = pending?.let { questionLabel(it.question_id.ifBlank { it.prompt_key }) }
        val clarifications = dto.pending_interrupt?.questions.orEmpty().map { pendingQuestion ->
            PendingClarification(
                id = pendingQuestion.question_id,
                prompt = questionLabel(pendingQuestion.question_id.ifBlank { pendingQuestion.prompt_key }),
                hint = if (pendingQuestion.type == "date") "例如：12月28日出发，玩3天" else "请补充关键信息",
            )
        }
        return TaskSnapshot(
            taskId = dto.task_id,
            tripId = dto.trip_id,
            proposalId = dto.proposal_id,
            kind = if (dto.kind == "edit_proposal") TaskKind.EDIT_PROPOSAL else TaskKind.PLAN,
            status = status,
            cancellationRequested = dto.cancel_requested_at != null || dto.status == "cancelled",
            currentNode = dto.current_stage,
            attempts = dto.attempt,
            stages = stages,
            pendingQuestion = question,
            pendingInterruptId = dto.pending_interrupt?.interrupt_id,
            pendingClarifications = clarifications,
            errorCode = dto.error?.code,
            errorMessage = dto.error?.let { TravelApiClient.localizedMessage(it.code, it.message_key) },
            createdAt = dto.created_at,
            updatedAt = dto.updated_at ?: dto.created_at,
            lastEventSeq = dto.last_event_seq,
        )
    }

    fun initialTask(dto: TaskAcceptedDto): TaskSnapshot {
        val stages = listOf(
            "normalize_input" to ("理解简报" to "提取日期、人数、预算与硬约束"),
            "load_context" to ("读取记忆" to "读取已授权长期记忆与受控知识"),
            "research" to ("并行检索" to "同时核验路线、场馆与证据"),
            "plan" to ("编排路线" to "生成按日时间线、交通腿与住宿区域"),
            "validate" to ("约束校验" to "检查锁定项、时间窗与七类预算"),
            "finalize" to ("提交版本" to "原子保存新的计划快照"),
        ).map { (id, labels) -> TaskStage(id, labels.first, labels.second) }
        return TaskSnapshot(
            taskId = dto.task_id,
            tripId = dto.trip_id,
            proposalId = dto.proposal_id,
            kind = if (dto.kind == "edit_proposal") TaskKind.EDIT_PROPOSAL else TaskKind.PLAN,
            status = when (dto.status) {
                "running" -> TaskStatus.RUNNING
                "awaiting_input" -> TaskStatus.AWAITING_INPUT
                "succeeded" -> TaskStatus.SUCCEEDED
                "failed" -> TaskStatus.FAILED
                "cancelled" -> TaskStatus.CANCELLED
                "expired" -> TaskStatus.EXPIRED
                else -> TaskStatus.QUEUED
            },
            stages = stages,
            createdAt = dto.created_at,
            updatedAt = dto.created_at,
        )
    }

    fun tripPlan(
        trip: TripSnapshotDto,
        fallback: TripPlan? = null,
    ): TripPlan? {
        val plan = trip.plan ?: return fallback
        val brief = trip.brief
        val destination = brief.arrayStrings("destinations").firstOrNull()
            ?: brief.obj("destinations")?.str("name")
            ?: fallback?.destination
            ?: "目的地"
        val startDate = brief.str("start_date").orEmpty()
        val endDate = brief.str("end_date").orEmpty()
        val travelers = brief.int("traveler_count") ?: fallback?.travelers ?: 1
        val evidence = trip.evidence.mapNotNull { it.toDomain(plan.evidence_refs) }
            .ifEmpty { fallback?.evidence.orEmpty() }
        val dateRange = formatDateRange(startDate, endDate, plan.days.size)
        val accommodation = brief.str("accommodation")?.takeIf { it.isNotBlank() }
            ?: fallback?.accommodationArea
            ?: "住宿区域待确认"
        val locked = brief.arrayStrings("locked_items").ifEmpty { fallback?.lockedItems.orEmpty() }
        val budget = plan.budget_summary.toDomain()
        val days = plan.days.map { day -> day.toDomain() }
        return TripPlan(
            tripId = trip.trip_id,
            title = plan.title,
            status = if (trip.current_plan_version == plan.plan_version) "confirmed" else "history",
            destination = destination,
            dateRange = dateRange,
            travelers = travelers,
            summary = plan.summary?.takeIf { it.isNotBlank() }
                ?: fallback?.summary
                ?: "由后端按 v1 契约与受约束规则生成，所有未知事实均保留待核实状态。",
            days = days,
            accommodationArea = accommodation,
            accommodationNote = fallback?.accommodationNote ?: "酒店与价格未由客户端锁定；请在预订渠道复核。",
            lockedItems = locked,
            budget = budget,
            evidence = evidence,
            updatedAt = plan.created_at.ifBlank { trip.updated_at },
            currentVersion = plan.plan_version,
            demoMode = trip.mode == "demo" || evidence.any { it.isDemoSeed },
            warnings = plan.warnings.map { warningLabel(it.message_key, it.code) } + if (trip.degraded) {
                listOf("后端当前处于降级模式，部分事实可能不完整。")
            } else {
                emptyList()
            },
        )
    }

    fun proposal(
        dto: EditProposalDto,
        trip: TripSnapshotDto?,
        currentPlan: TripPlan,
    ): ChangeProposal {
        val candidate = trip?.let { RemoteMappers.tripPlan(it, currentPlan) }
            ?: dto.candidate?.let { candidate -> candidate.toTripPlan(trip?.trip_id ?: dto.trip_id, dto.base_version + 1, currentPlan) }
        val diff = buildList {
            dto.diff?.day_diffs?.forEach { day ->
                day.changes.forEach { change ->
                    val dayIndex = day.date?.let { parseDayIndex(it, currentPlan) }
                    val before = change.before
                    val after = change.after
                    add(
                        ChangeDiff(
                            kind = when (change.change_kind) {
                                "added" -> DiffKind.ADDED
                                "removed" -> DiffKind.REMOVED
                                else -> DiffKind.CHANGED
                            },
                            day = dayIndex,
                            title = after?.title ?: before?.title ?: "行程项",
                            before = before?.let { "${it.start_time} ${it.title}" } ?: "未安排",
                            after = after?.let { "${it.start_time} ${it.title}" } ?: "移除",
                            impact = buildString {
                                change.time_delta_minutes?.let { append("时间变化 ${it} 分钟；") }
                                change.cost_delta_minor?.let { append("费用变化 ¥${it / 100.0}") }
                            }.ifBlank { "保留锁定项与其余日期" },
                        ),
                    )
                }
            }
            val budgetDelta = dto.diff?.budget_delta
            if (budgetDelta != null && (budgetDelta.known_minor_delta != 0 || budgetDelta.unknown_count_delta != 0)) {
                add(
                    ChangeDiff(
                        kind = DiffKind.BUDGET,
                        title = "预算变化",
                        before = "已知金额与未知项",
                        after = "已知 ${if (budgetDelta.known_minor_delta >= 0) "+" else ""}¥${budgetDelta.known_minor_delta / 100.0}",
                        impact = "未知项数量变化 ${budgetDelta.unknown_count_delta}",
                    ),
                )
            }
        }
        return ChangeProposal(
            proposalId = dto.proposal_id,
            taskId = dto.task_id,
            tripId = dto.trip_id,
            baseVersion = dto.base_version,
            instruction = dto.instruction ?: dto.summary.orEmpty(),
            status = when (dto.status.lowercase()) {
                "generating" -> ProposalStatus.GENERATING
                "ready" -> ProposalStatus.READY
                "failed" -> ProposalStatus.FAILED
                "confirmed" -> ProposalStatus.CONFIRMED
                "rejected" -> ProposalStatus.REJECTED
                "expired" -> ProposalStatus.EXPIRED
                "superseded" -> ProposalStatus.SUPERSEDED
                else -> ProposalStatus.GENERATING
            },
            candidate = candidate,
            diff = diff,
            validationNotes = buildList {
                dto.diff?.day_diffs?.forEach { day ->
                    if (day.change_kind == "unchanged") {
                        val dayLabel = day.date ?: day.day_id
                            ?.substringAfter("day_", "")
                            ?.takeIf { it.isNotBlank() }
                            ?.let { "第 ${it} 天" }
                            ?: "其余日期"
                        add("$dayLabel 保持不变")
                    }
                }
                add("确认前当前版本不会被覆盖")
            },
            errorCode = dto.error?.code,
            errorMessage = dto.error?.let { TravelApiClient.localizedMessage(it.code, it.message_key) },
            createdAt = dto.created_at,
            expiresAt = dto.expires_at.orEmpty(),
        )
    }

    fun memory(dto: RemoteMemoryDto, consent: Boolean): MemoryItem {
        val content = dto.value.str("text")
            ?: dto.value.str("summary")
            ?: dto.summary
        val inferredTitle = when {
            dto.source.type == "confirmed_trip" -> "已确认行程摘要"
            dto.kind == "semantic" -> "语义约束"
            dto.kind == "episodic" -> "情景摘要"
            dto.kind == "preference" -> "长期偏好"
            else -> dto.key.ifBlank { "长期记忆" }
        }
        val title = if (dto.summary.isBlank() || (content.isNotBlank() && dto.summary == content)) {
            inferredTitle
        } else {
            dto.summary
        }
        return MemoryItem(
            id = dto.memory_id,
            kind = dto.kind,
            title = title,
            content = content,
            source = ContractLabels.memorySource(dto.source.type),
            sourceRef = dto.source.ref_id.orEmpty(),
            createdAt = dto.created_at,
            updatedAt = dto.updated_at.ifBlank { dto.created_at },
            confidence = dto.confidence,
            consent = consent,
            status = dto.status,
            revision = dto.revision,
            isDemoSeed = dto.source.ref_id?.startsWith("seed:") == true,
            lastUsedAt = dto.last_recalled_at,
        )
    }

    fun versionSummary(summary: VersionSummaryDto, snapshot: TripPlan): PlanVersion =
        PlanVersion(
            version = summary.version,
            createdAt = summary.created_at,
            source = summary.source_kind,
            sourceProposalId = summary.source_proposal_id,
            restoredFromVersion = summary.restored_from,
            snapshot = snapshot,
            summary = summary.summary ?: summary.title,
        )

    fun proposalDiffItem(dto: ItineraryPlanDto, base: TripPlan): TripPlan =
        dto.toTripPlan(base.tripId, base.currentVersion, base)

    private fun ItineraryPlanDto.toTripPlan(tripId: String, version: Int, fallback: TripPlan): TripPlan =
        fallback.copy(
            tripId = tripId,
            title = title,
            days = days.map { it.toDomain() },
            budget = budget_summary.toDomain(),
            updatedAt = created_at.ifBlank { fallback.updatedAt },
            currentVersion = version,
            warnings = warnings.map { warningLabel(it.message_key, it.code) },
        )

    private fun PlanDayDto.toDomain(): ItineraryDay {
        val pendingTransit = mutableListOf<TransitLeg>()
        val domainItems = mutableListOf<ItineraryItem>()
        items.forEach { item ->
            if (item.type == "transport") {
                val leg = TransitLeg(
                    mode = item.title,
                    durationMinutes = item.duration_minutes.takeIf { it > 0 } ?: minutesBetween(item.start_time, item.end_time),
                    note = item.note ?: item.place?.name.orEmpty(),
                    sourceId = item.evidence_ids.firstOrNull().orEmpty(),
                )
                if (domainItems.isNotEmpty()) {
                    domainItems[domainItems.lastIndex] = domainItems.last().copy(transitAfter = leg)
                } else {
                    pendingTransit += leg
                }
            } else {
                val transit = pendingTransit.removeFirstOrNull()
                domainItems += ItineraryItem(
                    id = item.item_id,
                    startTime = item.start_time,
                    endTime = item.end_time,
                    title = item.title,
                    category = when (item.type) {
                        "meal" -> "餐饮"
                        "place" -> "核心游览"
                        "accommodation" -> "住宿"
                        "buffer" -> "弹性留白"
                        "note" -> "说明"
                        else -> item.type
                    },
                    description = item.note ?: "状态：${ContractLabels.itemStatus(item.status)}",
                    location = item.place?.let { place ->
                        listOfNotNull(place.name, place.address).joinToString(" · ")
                    } ?: "地点待确认",
                    sourceIds = item.evidence_ids,
                    tags = buildList {
                        add(ContractLabels.itemStatus(item.status))
                        if (item.locked) add("锁定")
                    },
                    locked = item.locked,
                    transitAfter = transit,
                    imageUrl = item.place?.image_url?.takeIf { it.isNotBlank() },
                    imageThumbUrl = item.place?.image_thumb_url?.takeIf { it.isNotBlank() },
                    imageCredit = item.place?.image_credit?.takeIf { it.isNotBlank() },
                    imageSourceUrl = item.place?.image_source_url?.takeIf { it.isNotBlank() },
                )
            }
        }
        return ItineraryDay(
            day = day_index,
            date = formatDayDate(date),
            title = title,
            summary = summary,
            items = domainItems,
        )
    }

    private fun BudgetSummaryDto.toDomain(): com.tripassistant.app.domain.model.BudgetSummary {
        val names = mapOf(
            "intercity_transport" to ("transport" to "往返交通"),
            "local_transport" to ("local" to "市内交通"),
            "accommodation" to ("stay" to "住宿"),
            "meals" to ("food" to "餐饮"),
            "tickets_activities" to ("tickets" to "门票与体验"),
            "other" to ("shopping" to "购物与机动"),
            "contingency" to ("buffer" to "应急预留"),
        )
        val mapped = lines.associateBy { it.category }
        val categories = names.entries.map { (apiKey, pair) ->
            val line = mapped[apiKey]
            val amount = line?.takeIf { it.price_status != "unknown" }?.amount_min_minor?.div(100.0)
            com.tripassistant.app.domain.model.BudgetCategory(
                id = pair.first,
                label = pair.second,
                amount = amount,
                certainty = when {
                    amount == null -> BudgetCertainty.UNKNOWN
                    line?.price_status == "estimated" -> BudgetCertainty.ESTIMATED
                    else -> BudgetCertainty.CONFIRMED
                },
                note = line?.unknown_reason ?: if (amount == null) "后端标记为未知，不计入已知合计" else "来自已确认版本",
            )
        }
        return com.tripassistant.app.domain.model.BudgetSummary(
            currency = currency,
            limit = budget_amount_minor / 100.0,
            categories = categories,
        )
    }

    private fun EvidenceItemDto.toDomain(planRefs: List<String>): EvidenceItem? {
        if (planRefs.isNotEmpty() && evidence_id !in planRefs) return null
        return EvidenceItem(
            id = evidence_id,
            title = title,
            source = listOf(
                ContractLabels.sourceClass(source_class),
                ContractLabels.provider(provider),
            ).joinToString(" · "),
            sourceUrl = source_uri,
            retrievedAt = retrieved_at,
            validUntil = valid_until,
            status = status,
            excerpt = citation_label.ifBlank { title },
            confidence = confidence,
            isDemoSeed = source_class == "seed_demo" || mode == "demo",
            tags = coverage_fields,
        )
    }

    private fun JsonObject.str(key: String): String? = (this[key] as? JsonPrimitive)?.contentOrNull
    private fun JsonObject.int(key: String): Int? = (this[key] as? JsonPrimitive)?.contentOrNull?.toIntOrNull()
    private fun JsonObject.obj(key: String): JsonObject? = this[key] as? JsonObject

    private fun JsonObject.arrayStrings(key: String): List<String> = when (val value = this[key]) {
        is JsonArray -> value.mapNotNull {
            when (it) {
                is JsonPrimitive -> it.contentOrNull
                is JsonObject -> it.str("name") ?: it.str("reason") ?: it.str("target_ref")
                else -> null
            }
        }
        else -> emptyList()
    }

    private fun formatDateRange(start: String, end: String, days: Int): String {
        if (start.isBlank()) return "$days 天行程"
        val startDate = runCatching { LocalDate.parse(start) }.getOrNull()
        val endDate = runCatching { LocalDate.parse(end) }.getOrNull()
        if (startDate == null || endDate == null) return "$start – $end"
        val formatter = DateTimeFormatter.ofPattern("yyyy.MM.dd", Locale.CHINA)
        val endText = if (startDate.year == endDate.year) {
            endDate.format(DateTimeFormatter.ofPattern("MM.dd", Locale.CHINA))
        } else {
            endDate.format(formatter)
        }
        return "${startDate.format(formatter)} – $endText · $days 天"
    }

    private fun formatDayDate(date: String): String {
        val parsed = runCatching { LocalDate.parse(date) }.getOrNull() ?: return date
        return parsed.format(DateTimeFormatter.ofPattern("M月d日 · E", Locale.CHINA))
    }

    private fun parseDayIndex(date: String, plan: TripPlan): Int? =
        plan.days.firstOrNull { it.date.contains(date.takeLast(5)) || date == it.date }?.day

    private fun minutesBetween(start: String, end: String): Int {
        val a = start.split(":").mapNotNull { it.toIntOrNull() }
        val b = end.split(":").mapNotNull { it.toIntOrNull() }
        if (a.size != 2 || b.size != 2) return 0
        return ((b[0] * 60 + b[1]) - (a[0] * 60 + a[1])).coerceAtLeast(0)
    }

    private fun questionLabel(key: String): String = when (key) {
        "q_destination", "destination" -> "这趟旅行想去哪里？"
        "q_dates", "dates", "q_travel_dates" -> "大概什么时候出发、玩几天？"
        "q_budget", "budget" -> "预算总额大概是多少？"
        "q_traveler_count" -> "一共有几位同行者？"
        else -> "还需要补充一项旅行信息"
    }

    private fun warningLabel(key: String, code: String): String = ContractLabels.warning(key, code)
}
