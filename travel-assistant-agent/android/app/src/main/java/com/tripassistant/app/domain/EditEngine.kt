package com.tripassistant.app.domain

import com.tripassistant.app.domain.model.ChangeDiff
import com.tripassistant.app.domain.model.ChangeProposal
import com.tripassistant.app.domain.model.DiffKind
import com.tripassistant.app.domain.model.ItineraryItem
import com.tripassistant.app.domain.model.PlanVersion
import com.tripassistant.app.domain.model.ProposalStatus
import com.tripassistant.app.domain.model.TripPlan
import java.util.UUID

sealed interface ConfirmOutcome {
    data class Success(
        val plan: TripPlan,
        val versions: List<PlanVersion>,
        val proposal: ChangeProposal,
    ) : ConfirmOutcome

    data class Conflict(
        val latestPlan: TripPlan,
        val proposal: ChangeProposal,
        val message: String,
    ) : ConfirmOutcome

    data class Failure(val message: String) : ConfirmOutcome
}

object EditEngine {
    fun propose(
        current: TripPlan,
        instruction: String,
        now: String,
        proposalId: String = "prop_${UUID.randomUUID().toString().take(8)}",
        taskId: String = "task_${UUID.randomUUID().toString().take(8)}",
    ): ChangeProposal {
        val trimmed = instruction.trim()
        if (trimmed.isBlank()) {
            return ChangeProposal(
                proposalId = proposalId,
                taskId = taskId,
                tripId = current.tripId,
                baseVersion = current.currentVersion,
                instruction = instruction,
                status = ProposalStatus.FAILED,
                errorCode = "INSTRUCTION_REQUIRED",
                errorMessage = "请输入要调整的内容",
                createdAt = now,
            )
        }
        val protectedTitle = current.lockedItems.firstOrNull { locked ->
            current.days.flatMap { it.items }.any { it.locked && (it.title in trimmed || locked in trimmed) }
        }
        if (protectedTitle != null && Regex("删|取消|换掉|改掉").containsMatchIn(trimmed)) {
            return ChangeProposal(
                proposalId = proposalId,
                taskId = taskId,
                tripId = current.tripId,
                baseVersion = current.currentVersion,
                instruction = trimmed,
                status = ProposalStatus.FAILED,
                diff = listOf(
                    ChangeDiff(
                        kind = DiffKind.LOCKED,
                        title = protectedTitle,
                        before = "已锁定",
                        after = "保持不变",
                        impact = "锁定项不可被编辑提案移除",
                    ),
                ),
                validationNotes = listOf("命中锁定项「$protectedTitle」，请先解除锁定后再调整。"),
                errorCode = "LOCKED_ITEM_CONFLICT",
                errorMessage = "调整与锁定项冲突",
                createdAt = now,
            )
        }
        val budgetMatch = Regex("""预算.{0,6}?(\d{3,6})""").find(trimmed)
        if (budgetMatch != null) {
            val newLimit = budgetMatch.groupValues[1].toDouble()
            val oldLimit = current.budget.limit
            val candidate = current.copy(
                budget = BudgetMath.withLimit(current.budget, newLimit),
                summary = "${current.summary} 已按新预算上限重新校验。",
                warnings = (current.warnings + "预算上限为演示估算，未连接实时票价。").distinct(),
            )
            return readyProposal(
                current,
                candidate,
                trimmed,
                listOf(
                    ChangeDiff(
                        kind = DiffKind.BUDGET,
                        title = "总预算上限",
                        before = BudgetMath.formatMoney(oldLimit, current.budget.currency),
                        after = BudgetMath.formatMoney(newLimit, current.budget.currency),
                        impact = "已知支出不变，仅调整预算边界与余量判断",
                    ),
                ),
                listOf("预算调整不触发模型调用；由确定性预算规则完成。"),
                now,
                proposalId,
                taskId,
            )
        }
        val targetDay = when {
            Regex("第三天|第3天|d3", RegexOption.IGNORE_CASE).containsMatchIn(trimmed) -> 3
            Regex("第一天|第1天|d1", RegexOption.IGNORE_CASE).containsMatchIn(trimmed) -> 1
            else -> 2
        }
        val slowPace = Regex("放慢|轻松|别太赶|慢一点").containsMatchIn(trimmed)
        val indoor = Regex("室内|雨天|下雨|博物馆").containsMatchIn(trimmed)
        val diff = mutableListOf<ChangeDiff>()
        val days = current.days.map { day ->
            if (day.day != targetDay) return@map day
            val eligible = day.items.filter { item ->
                item.startTime >= "13:00" && item.startTime < "17:00" && item.category != "餐饮" && !item.locked
            }
            val targetItemId = if (indoor) {
                (eligible.firstOrNull { it.category == "户外体验" } ?: eligible.firstOrNull())?.id
            } else {
                eligible.firstOrNull()?.id
            }
            val items = day.items.map { item ->
                val afternoon = item.startTime >= "13:00" && !item.locked
                when {
                    slowPace && item.id == targetItemId -> {
                        val replacement = item.copy(
                            id = "${item.id}_slow",
                            startTime = "14:30",
                            endTime = "15:40",
                            title = "酒店休整 · 自由漫步",
                            category = "松弛留白",
                            description = "取消原下午密集安排，保留弹性休息与临时决定空间。",
                            location = "住宿区域附近",
                            sourceIds = listOf("seed-pace-rule"),
                            tags = listOf("慢节奏", "可取消"),
                            transitAfter = null,
                        )
                        diff += ChangeDiff(
                            DiffKind.CHANGED,
                            targetDay,
                            item.title,
                            "${item.startTime} ${item.title}",
                            "${replacement.startTime} ${replacement.title}",
                            "减少一次折返，下午留出 70 分钟弹性",
                        )
                        replacement
                    }
                    indoor && item.id == targetItemId && afternoon -> {
                        val replacement = item.copy(
                            id = "${item.id}_indoor",
                            startTime = "14:30",
                            endTime = "16:20",
                            title = "中国丝绸博物馆 · 室内备选",
                            category = "室内文化",
                            description = "雨天友好的室内展馆方案；开放与预约状态出发前需复核。",
                            location = "玉皇山路 · 西湖景区南线",
                            sourceIds = listOf("seed-museum-silk", "seed-map-demo"),
                            tags = listOf("室内", "雨天友好", "演示种子"),
                            transitAfter = item.transitAfter?.copy(
                                note = "建议打车约 16 分钟；雨天预留 10 分钟缓冲",
                                sourceId = "seed-map-demo",
                            ),
                        )
                        diff += ChangeDiff(
                            DiffKind.CHANGED,
                            targetDay,
                            item.title,
                            "${item.startTime} ${item.title}",
                            "${replacement.startTime} ${replacement.title}",
                            "下午转为室内，其余时间和锁定项保持不变",
                        )
                        replacement
                    }
                    else -> item
                }
            }
            day.copy(
                summary = if (indoor && targetDay == day.day) "雨天友好：下午替换为室内文化体验" else if (slowPace) "放慢节奏：减少折返并留出休息时间" else day.summary,
                items = items,
            )
        }
        if (diff.isEmpty()) {
            val candidate = current.copy(
                summary = "${current.summary} 已记录“$trimmed”为本次偏好备注。",
                warnings = (current.warnings + "该指令未匹配结构性调整规则，仅更新了行程说明。").distinct(),
            )
            diff += ChangeDiff(
                DiffKind.CHANGED,
                title = "行程说明",
                before = current.summary,
                after = candidate.summary,
                impact = "未改时间线与预算，避免误改",
            )
            return readyProposal(
                current, candidate, trimmed, diff,
                listOf("未匹配明确时间或预算操作，仅更新说明；你可拒绝并换一种说法。"),
                now, proposalId, taskId,
            )
        }
        val candidate = current.copy(
            days = days,
            summary = if (indoor) "第二天下午改为室内，减少天气影响并保留其余安排。" else if (slowPace) "第三天放慢节奏，增加留白与休息。" else current.summary,
            updatedAt = now,
            warnings = (current.warnings + "调整由演示规则生成，未调用外部模型。").distinct(),
        )
        return readyProposal(
            current, candidate, trimmed, diff,
            listOf("锁定项 0 处被修改", "七类预算口径保持完整", "候选版本尚未提交"),
            now, proposalId, taskId,
        )
    }

    private fun readyProposal(
        current: TripPlan,
        candidate: TripPlan,
        instruction: String,
        diff: List<ChangeDiff>,
        notes: List<String>,
        now: String,
        proposalId: String,
        taskId: String,
    ) = ChangeProposal(
        proposalId = proposalId,
        taskId = taskId,
        tripId = current.tripId,
        baseVersion = current.currentVersion,
        instruction = instruction,
        status = ProposalStatus.READY,
        candidate = candidate,
        diff = diff,
        validationNotes = notes,
        createdAt = now,
        expiresAt = "",
    )

    fun confirm(
        proposal: ChangeProposal,
        current: TripPlan,
        versions: List<PlanVersion>,
        now: String,
    ): ConfirmOutcome {
        if (proposal.status != ProposalStatus.READY) {
            return ConfirmOutcome.Failure("该提案当前状态为 ${proposal.status}，不能再次确认")
        }
        if (proposal.baseVersion != current.currentVersion) {
            return ConfirmOutcome.Conflict(
                latestPlan = current,
                proposal = proposal.copy(
                    status = ProposalStatus.CONFLICT,
                    errorCode = "PLAN_VERSION_CONFLICT",
                    errorMessage = "当前版本已更新到 v${current.currentVersion}，该提案基于 v${proposal.baseVersion}",
                    latestVersionAtConflict = current.currentVersion,
                ),
                message = "行程已被更新，提案没有覆盖当前版本。",
            )
        }
        val candidate = proposal.candidate ?: return ConfirmOutcome.Failure("提案缺少候选行程")
        val supportsLocked = current.lockedItems.all { lock ->
            candidate.days.flatMap { it.items }.any { it.locked && (it.title == lock || lock.contains(it.title)) } ||
                candidate.lockedItems.contains(lock)
        }
        if (!supportsLocked) return ConfirmOutcome.Failure("候选行程未保留全部锁定项")
        val nextVersion = current.currentVersion + 1
        val committed = candidate.copy(
            currentVersion = nextVersion,
            status = "confirmed",
            updatedAt = now,
            demoMode = current.demoMode,
        )
        val version = PlanVersion(
            version = nextVersion,
            createdAt = now,
            source = "confirmed_proposal",
            sourceProposalId = proposal.proposalId,
            snapshot = committed,
            summary = proposal.instruction,
        )
        return ConfirmOutcome.Success(
            plan = committed,
            versions = (versions + version).sortedBy { it.version },
            proposal = proposal.copy(status = ProposalStatus.CONFIRMED),
        )
    }

    fun restore(
        target: PlanVersion,
        current: TripPlan,
        versions: List<PlanVersion>,
        now: String,
    ): ConfirmOutcome {
        if (target.version == current.currentVersion) {
            return ConfirmOutcome.Failure("目标版本已经是当前版本，无需恢复")
        }
        val nextVersion = current.currentVersion + 1
        val restored = target.snapshot.copy(
            currentVersion = nextVersion,
            updatedAt = now,
            status = "confirmed",
        )
        val version = PlanVersion(
            version = nextVersion,
            createdAt = now,
            source = "restored_version",
            restoredFromVersion = target.version,
            snapshot = restored,
            summary = "恢复自 v${target.version}",
        )
        return ConfirmOutcome.Success(
            plan = restored,
            versions = (versions + version).sortedBy { it.version },
            proposal = ChangeProposal(
                proposalId = "restore_$nextVersion",
                tripId = current.tripId,
                baseVersion = current.currentVersion,
                instruction = "恢复自 v${target.version}",
                status = ProposalStatus.CONFIRMED,
                createdAt = now,
            ),
        )
    }

    fun reject(proposal: ChangeProposal): ChangeProposal =
        if (proposal.status == ProposalStatus.READY || proposal.status == ProposalStatus.GENERATING) {
            proposal.copy(status = ProposalStatus.REJECTED)
        } else {
            proposal
        }

    fun rebase(
        conflicted: ChangeProposal,
        current: TripPlan,
        now: String,
    ): ChangeProposal = propose(
        current = current,
        instruction = conflicted.instruction,
        now = now,
        proposalId = "prop_rebased_${UUID.randomUUID().toString().take(6)}",
    )

    fun diffCandidate(candidate: TripPlan): ItineraryItem? = candidate.days.firstOrNull()?.items?.firstOrNull()
}
