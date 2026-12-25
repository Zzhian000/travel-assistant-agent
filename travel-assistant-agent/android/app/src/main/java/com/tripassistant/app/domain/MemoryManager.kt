package com.tripassistant.app.domain

import com.tripassistant.app.domain.model.MemoryConsent
import com.tripassistant.app.domain.model.MemoryDraft
import com.tripassistant.app.domain.model.MemoryItem
import java.util.UUID

data class MemoryMutation(
    val memories: List<MemoryItem>,
    val consent: MemoryConsent,
    val changed: MemoryItem? = null,
)

object MemoryManager {
    fun setConsent(
        memories: List<MemoryItem>,
        previous: MemoryConsent,
        granted: Boolean,
        now: String,
    ): MemoryMutation {
        val consent = previous.copy(
            asked = true,
            granted = granted,
            categories = if (granted) listOf("preference", "constraint", "episodic") else emptyList(),
            updatedAt = now,
        )
        val updated = memories.map { memory ->
            memory.copy(
                consent = granted,
                status = if (granted) "active" else "disabled",
                updatedAt = if (previous.asked && previous.granted != granted) now else memory.updatedAt,
            )
        }
        return MemoryMutation(updated, consent)
    }

    fun create(
        memories: List<MemoryItem>,
        consent: MemoryConsent,
        draft: MemoryDraft,
        now: String,
    ): MemoryMutation {
        require(consent.granted) { "请先明确开启长期记忆授权" }
        require(draft.title.isNotBlank()) { "请填写记忆标题" }
        require(draft.content.isNotBlank()) { "请填写记忆内容" }
        val item = MemoryItem(
            id = "mem_${UUID.randomUUID().toString().replace("-", "").take(12)}",
            kind = draft.kind,
            title = draft.title.trim(),
            content = draft.content.trim(),
            source = "用户手动添加",
            sourceRef = "android://memory/new",
            createdAt = now,
            updatedAt = now,
            confidence = draft.confidence.coerceIn(0.0, 1.0),
            consent = true,
            status = "active",
            revision = 1,
            isDemoSeed = false,
        )
        return MemoryMutation(memories + item, consent, item)
    }

    fun edit(
        memories: List<MemoryItem>,
        id: String,
        title: String,
        content: String,
        expectedRevision: Int,
        now: String,
    ): MemoryMutation {
        require(title.isNotBlank()) { "记忆标题不能为空" }
        require(content.isNotBlank()) { "记忆内容不能为空" }
        val current = memories.firstOrNull { it.id == id } ?: error("记忆不存在或已删除")
        require(current.revision == expectedRevision) { "记忆已被其他修改更新，请重新打开后再编辑" }
        val updated = current.copy(
            title = title.trim(),
            content = content.trim(),
            source = if (current.isDemoSeed) current.source else "用户编辑",
            updatedAt = now,
            revision = current.revision + 1,
        )
        return MemoryMutation(memories.map { if (it.id == id) updated else it }, MemoryConsent(), updated)
    }

    fun delete(memories: List<MemoryItem>, id: String): MemoryMutation =
        MemoryMutation(memories.filterNot { it.id == id }, MemoryConsent())

    fun clear(memories: List<MemoryItem>, consent: MemoryConsent): MemoryMutation =
        MemoryMutation(emptyList(), consent)

    fun search(
        memories: List<MemoryItem>,
        consent: MemoryConsent,
        query: String,
        topK: Int = 3,
    ): List<MemoryItem> {
        if (!consent.granted) return emptyList()
        val terms = query.lowercase().split(Regex("\\s+|，|。|的|和")).filter { it.length >= 2 }
        return memories
            .filter { it.consent && it.status == "active" }
            .map { memory ->
                val text = "${memory.title} ${memory.content} ${memory.kind}".lowercase()
                memory to terms.sumOf { term -> if (term in text) 1.0 else 0.0 }
            }
            .filter { it.second > 0 || query.isBlank() }
            .sortedByDescending { it.second }
            .take(topK)
            .map { it.first }
    }
}
