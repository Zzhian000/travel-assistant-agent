package com.tripassistant.app.domain

import com.tripassistant.app.data.demo.DemoFixtures
import com.tripassistant.app.domain.model.MemoryConsent
import com.tripassistant.app.domain.model.MemoryDraft
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class MemoryManagerTest {
    private val now = "2026-12-25T12:00:00+08:00"

    @Test
    fun `explicit consent gates recall and preserves declined current session`() {
        val seeds = DemoFixtures.seededMemories()
        val denied = MemoryManager.setConsent(seeds, MemoryConsent(), false, now)
        assertFalse(denied.consent.granted)
        assertTrue(denied.consent.asked)
        assertTrue(denied.memories.all { !it.consent && it.status == "disabled" })
        assertTrue(MemoryManager.search(denied.memories, denied.consent, "节奏").isEmpty())
        assertThrows(IllegalArgumentException::class.java) {
            MemoryManager.create(denied.memories, denied.consent, MemoryDraft(title = "x", content = "y"), now)
        }

        val granted = MemoryManager.setConsent(denied.memories, denied.consent, true, now)
        assertTrue(granted.consent.granted)
        assertEquals(listOf("preference", "constraint", "episodic"), granted.consent.categories)
        assertTrue(MemoryManager.search(granted.memories, granted.consent, "节奏").isNotEmpty())
    }

    @Test
    fun `memory CRUD increments revision and search only returns active authorized memory`() {
        val granted = MemoryManager.setConsent(
            DemoFixtures.seededMemories(),
            MemoryConsent(),
            true,
            now,
        )
        val created = MemoryManager.create(
            granted.memories,
            granted.consent,
            MemoryDraft("preference", "餐饮偏好", "不吃香菜", 0.93),
            now,
        )
        val item = created.changed!!
        assertEquals(1, item.revision)
        assertFalse(item.isDemoSeed)
        assertTrue(MemoryManager.search(created.memories, granted.consent, "香菜").any { it.id == item.id })

        val edited = MemoryManager.edit(created.memories, item.id, "餐饮偏好", "不吃香菜和葱", 1, now)
        assertEquals(2, edited.changed!!.revision)
        assertEquals("不吃香菜和葱", edited.changed!!.content)
        assertThrows(IllegalArgumentException::class.java) {
            MemoryManager.edit(edited.memories, item.id, "title", "content", 1, now)
        }

        val deleted = MemoryManager.delete(edited.memories, item.id)
        assertTrue(deleted.memories.none { it.id == item.id })
        assertTrue(MemoryManager.search(deleted.memories, granted.consent, "香菜").isEmpty())
        assertTrue(MemoryManager.clear(deleted.memories, granted.consent).memories.isEmpty())
    }

    @Test
    fun `revoking consent pauses existing memories but keeps them manageable`() {
        val granted = MemoryManager.setConsent(DemoFixtures.seededMemories(), MemoryConsent(), true, now)
        val revoked = MemoryManager.setConsent(granted.memories, granted.consent, false, now)
        assertFalse(revoked.consent.granted)
        assertEquals(granted.memories.size, revoked.memories.size)
        assertTrue(revoked.memories.all { it.status == "disabled" })
        assertTrue(MemoryManager.search(revoked.memories, revoked.consent, "西湖").isEmpty())
    }
}
