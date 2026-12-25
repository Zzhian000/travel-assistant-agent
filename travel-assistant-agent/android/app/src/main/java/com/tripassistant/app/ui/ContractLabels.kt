package com.tripassistant.app.ui

import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.time.format.DateTimeParseException

private val localDateTimeFormatter = DateTimeFormatter.ofPattern("MM-dd HH:mm")
private val localFullDateTimeFormatter = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm")

/**
 * Contract timestamps may be RFC3339 with Z/offset or naive UTC from the live backend.
 * Naive values are interpreted as UTC, then rendered in the device timezone.
 */
fun formatLocalTime(
    value: String,
    includeYear: Boolean = false,
    zoneId: ZoneId = ZoneId.systemDefault(),
): String {
    if (value.isBlank()) return "—"
    val formatter = if (includeYear) localFullDateTimeFormatter else localDateTimeFormatter
    val instant = try {
        OffsetDateTime.parse(value).toInstant()
    } catch (_: DateTimeParseException) {
        try {
            LocalDateTime.parse(value).toInstant(ZoneOffset.UTC)
        } catch (_: DateTimeParseException) {
            return value.take(16).replace('T', ' ')
        }
    }
    return instant.atZone(zoneId).format(formatter)
}

object ContractLabels {
    fun warning(messageKey: String?, code: String? = null): String = when {
        messageKey == "warning.weather.unavailable" || code == "WEATHER_UNAVAILABLE" ->
            "天气数据暂不可用；本版未使用天气事实，请出发前查看官方预报。"
        messageKey == "warning.opening.unverified" || code == "OPENING_HOURS_UNVERIFIED" ->
            "场馆开放或预约状态尚未核实，请在官方渠道确认后再前往。"
        messageKey == "warning.route.estimated" || code == "ROUTE_ESTIMATED" ->
            "路线与交通时长为估算值，未连接实时路况与导航。"
        messageKey == "warning.budget.unknown_price" || code == "UNKNOWN_PRICE" ->
            "仍有费用尚待核实；未知项不会按 0 元计入已知合计。"
        messageKey == "warning.source.seed_demo" || code == "SEED_DEMO_SOURCE" ->
            "当前使用演示种子资料，不代表实时票价、天气或开放状态。"
        messageKey == "warning.plan.generic" || code == "PLAN_WARNING" ->
            "行程包含一项需行前确认的资料或约束，请展开来源核对。"
        else -> "行程包含一项需要出发前核实的提示。"
    }

    fun itemStatus(status: String): String = when (status) {
        "sourced" -> "来源已记录"
        "estimated" -> "估算值"
        "user_provided" -> "用户提供"
        "unverified" -> "待核实"
        "unavailable" -> "暂无数据"
        "known" -> "已知"
        "unknown" -> "待核实"
        else -> "状态待核实"
    }

    fun memoryStatus(status: String): String = when (status) {
        "active" -> "可用"
        "paused", "disabled" -> "已暂停"
        "superseded" -> "已被替代"
        "candidate" -> "候选中"
        else -> "状态待确认"
    }

    fun sourceClass(value: String): String = when (value) {
        "official" -> "官方来源"
        "curated_guide" -> "受控指南"
        "live_provider" -> "实时服务"
        "user_provided" -> "用户提供"
        "user_provided_controlled" -> "受控用户输入"
        "seed_demo" -> "演示种子"
        "estimated" -> "估算来源"
        else -> "来源待核实"
    }

    fun provider(value: String): String = when (value) {
        "local_demo" -> "本地演示"
        "deterministic_local" -> "确定性快路径"
        "local_seed" -> "本地受控种子"
        "local_bm25" -> "本地 BM25-style"
        "local" -> "本地检索"
        "user_input" -> "用户简报"
        "ragflow" -> "RAGFlow"
        "unavailable" -> "暂不可用"
        else -> "受控服务"
    }

    fun memorySource(value: String): String = when (value) {
        "user_explicit" -> "用户明确新增"
        "user_edited" -> "用户编辑"
        "accepted_confirmation" -> "用户确认"
        "confirmed_trip" -> "已确认行程"
        "confirmed_proposal" -> "已确认调整"
        else -> if (value.any { it.code > 127 }) value else "用户管理"
    }

    fun taskEvent(value: String): String = when (value) {
        "task.queued" -> "任务已排队"
        "task.started" -> "任务开始"
        "node.started", "brief.started", "retrieve.started", "build.started", "commit.started" -> "阶段开始"
        "node.finished", "brief.completed", "retrieve.completed", "build.completed", "commit.completed" -> "阶段完成"
        "clarify.required" -> "需要补充信息"
        "validation.failed" -> "约束校验未通过"
        "plan.updated" -> "候选行程已更新"
        "proposal.ready" -> "调整提案已就绪"
        "plan.completed", "task.succeeded" -> "行程已完成"
        "plan.failed", "proposal.failed", "task.failed" -> "任务失败"
        "task.cancelled" -> "任务已取消"
        "task.expired" -> "任务已过期"
        else -> "任务进度更新"
    }

    fun taskNode(value: String): String = when (value) {
        "brief", "normalize_input" -> "理解简报"
        "retrieve", "load_context", "research" -> "并行检索"
        "build", "plan" -> "编排路线"
        "validate" -> "约束校验"
        "repair" -> "有限修复"
        "commit", "finalize" -> "提交版本"
        "clarify" -> "补充信息"
        "resolve_change" -> "理解调整"
        "impact_research" -> "影响分析"
        "propose" -> "生成提案"
        else -> "任务阶段"
    }

    fun errorKey(value: String?): String? {
        if (value.isNullOrBlank()) return null
        return when {
            value == "error.proposal.generation_failed" -> "调整提案生成失败，当前版本未被修改；可重试或修改指令。"
            value.startsWith("error.task.") -> "规划任务未通过校验或执行失败，当前版本未被覆盖；可修改简报后重试。"
            value.startsWith("error.weather.") -> "实时天气能力暂不可用，请重试或使用演示模式。"
            value.startsWith("error.provider.") -> "所需外部服务暂不可用，可稍后重试。"
            value.startsWith("error.") -> "请求未能完成，请重试。"
            else -> value
        }
    }

    fun eventMessage(value: String): String = when {
        value.startsWith("error.") -> errorKey(value) ?: "任务未能完成，请重试。"
        value.startsWith("warning.") -> warning(value)
        else -> value
    }
}
