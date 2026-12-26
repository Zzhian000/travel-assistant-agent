package com.tripassistant.app.domain

import com.tripassistant.app.domain.model.TaskEvent
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import java.util.TreeMap

data class RawSseFrame(
    val id: String?,
    val event: String?,
    val data: String,
    val retryMs: Long?,
)

object SseParser {
    fun parseFrame(frame: String): RawSseFrame? {
        val data = mutableListOf<String>()
        var id: String? = null
        var event: String? = null
        var retry: Long? = null
        frame.lineSequence().forEach { rawLine ->
            val line = rawLine.trimEnd('\r')
            if (line.isBlank() || line.startsWith(":")) return@forEach
            val separator = line.indexOf(':')
            val field = if (separator >= 0) line.substring(0, separator) else line
            val value = if (separator >= 0) line.substring(separator + 1).removePrefix(" ") else ""
            when (field) {
                "id" -> id = value.ifBlank { null }
                "event" -> event = value.ifBlank { null }
                "data" -> data += value
                "retry" -> retry = value.toLongOrNull()
            }
        }
        if (data.isEmpty()) return null
        return RawSseFrame(id = id, event = event, data = data.joinToString("\n"), retryMs = retry)
    }

    fun toTaskEvent(frame: RawSseFrame, fallbackSeq: Int = 0): TaskEvent? {
        val payload = runCatching {
            Json.parseToJsonElement(frame.data) as? JsonObject
        }.getOrNull() ?: return null
        val seq = frame.id?.toIntOrNull()
            ?: payload.int("seq")
            ?: fallbackSeq.takeIf { it > 0 }
            ?: return null
        val type = frame.event ?: payload.str("event") ?: "message"
        val node = payload.str("node").orEmpty()
        val timestamp = payload.str("ts") ?: payload.str("timestamp") ?: ""
        val nestedPayload = payload["payload"] as? JsonObject
        val message = nestedPayload?.str("message")
            ?: payload.str("message")
            ?: payload.str("message_key")
            ?: type.toStageMessage()
        return TaskEvent(
            seq = seq,
            event = type,
            node = node,
            timestamp = timestamp,
            message = message,
            payload = frame.data,
        )
    }

    private fun JsonObject.str(name: String): String? =
        (this[name] as? JsonPrimitive)?.contentOrNull

    private fun JsonObject.int(name: String): Int? =
        (this[name] as? JsonPrimitive)?.intOrNull

    private fun String.toStageMessage(): String = when (this) {
        "task.queued" -> "任务已进入队列"
        "task.started" -> "Agent 开始规划"
        "brief.started" -> "正在理解旅行简报"
        "brief.completed" -> "简报结构已提取"
        "clarify.required" -> "还需要一项关键信息"
        "retrieve.started" -> "正在并行检索记忆与景点天气信息"
        "retrieve.completed" -> "检索完成，已保留来源"
        "build.started" -> "正在安排每日路线与交通"
        "build.completed" -> "候选行程已生成"
        "validate.started" -> "正在校验预算、时间和锁定项"
        "validate.completed" -> "约束校验通过"
        "commit.started" -> "正在保存新的确认版本"
        "plan.completed", "task.succeeded" -> "行程已生成并保存"
        "task.failed", "plan.failed" -> "规划任务失败"
        "task.cancelled" -> "任务已取消"
        else -> this
    }
}

data class SseBatchResult(
    val lastEventId: Int,
    val events: List<TaskEvent>,
    val duplicates: Int,
    val invalid: Int,
)

class SseEventAccumulator(initialLastEventId: Int = 0) {
    var lastEventId: Int = initialLastEventId
        private set
    private val seen = mutableSetOf<Int>()
    private val buffered = TreeMap<Int, TaskEvent>()

    fun resumeHeader(): String? = lastEventId.takeIf { it > 0 }?.toString()

    fun accept(frame: RawSseFrame): TaskEvent? = acceptMany(frame).firstOrNull()

    fun acceptMany(frame: RawSseFrame): List<TaskEvent> {
        val event = SseParser.toTaskEvent(frame, fallbackSeq = lastEventId + 1) ?: return emptyList()
        if (event.seq <= lastEventId || event.seq in seen || event.seq in buffered) return emptyList()
        buffered[event.seq] = event
        val drained = mutableListOf<TaskEvent>()
        while (true) {
            val next = buffered.remove(lastEventId + 1) ?: break
            seen += next.seq
            lastEventId = next.seq
            drained += next
        }
        return drained
    }

    fun acceptAll(frames: List<RawSseFrame>): SseBatchResult {
        val accepted = mutableListOf<TaskEvent>()
        var duplicates = 0
        var invalid = 0
        frames.forEach { frame ->
            val parsed = SseParser.toTaskEvent(frame, fallbackSeq = lastEventId + 1)
            if (parsed == null) {
                invalid++
            } else if (parsed.seq <= lastEventId || parsed.seq in seen || parsed.seq in buffered) {
                duplicates++
            } else {
                accepted += acceptMany(frame)
            }
        }
        return SseBatchResult(lastEventId, accepted, duplicates, invalid)
    }
}
