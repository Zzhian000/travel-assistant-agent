package com.tripassistant.app.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.ZoneId

class ContractLabelsTest {
    private val shanghai = ZoneId.of("Asia/Shanghai")

    @Test
    fun `device timezone handles naive UTC rfc3339 Z and explicit offset without double shift`() {
        assertEquals("12-25 05:39", formatLocalTime("2026-12-24T21:39:00", zoneId = shanghai))
        assertEquals("12-25 05:39", formatLocalTime("2026-12-24T21:39:00Z", zoneId = shanghai))
        assertEquals("12-25 05:39", formatLocalTime("2026-12-25T05:39:00+08:00", zoneId = shanghai))
        assertEquals("2026-12-25 05:39", formatLocalTime("2026-12-24T21:39:00.123456", includeYear = true, zoneId = shanghai))
        assertEquals("—", formatLocalTime(""))
    }

    @Test
    fun `all contract warnings and statuses render user readable copy without raw keys`() {
        val warningKeys = listOf(
            "warning.weather.unavailable",
            "warning.opening.unverified",
            "warning.route.estimated",
            "warning.budget.unknown_price",
            "warning.source.seed_demo",
            "warning.plan.generic",
        )
        warningKeys.forEach { key ->
            val label = ContractLabels.warning(key)
            assertTrue(label.isNotBlank())
            assertFalse(label.contains("warning."))
            assertFalse(label.contains('_'))
        }
        listOf("sourced", "estimated", "user_provided", "unverified", "unavailable", "known", "unknown").forEach { status ->
            val label = ContractLabels.itemStatus(status)
            assertFalse(label.contains(status))
            assertFalse(label.contains('_'))
        }
        listOf("official", "curated_guide", "live_provider", "user_provided", "user_provided_controlled", "seed_demo", "estimated").forEach { value ->
            assertFalse(ContractLabels.sourceClass(value).contains('_'))
        }
        listOf("user_explicit", "user_edited", "accepted_confirmation", "confirmed_trip", "confirmed_proposal").forEach { value ->
            assertFalse(ContractLabels.memorySource(value).contains('_'))
        }
        assertEquals("已暂停", ContractLabels.memoryStatus("paused"))
        assertEquals("行程已完成", ContractLabels.taskEvent("plan.completed"))
        assertEquals("约束校验", ContractLabels.taskNode("validate"))
        assertEquals("本地 BM25-style", ContractLabels.provider("local_bm25"))
        assertEquals("本地受控种子", ContractLabels.provider("local_seed"))
        assertFalse(ContractLabels.errorKey("error.proposal.generation_failed")!!.contains("error."))
        assertFalse(ContractLabels.errorKey("error.task.hard_constraint_failed")!!.contains("error."))
        assertFalse(ContractLabels.eventMessage("warning.weather.unavailable").contains("warning."))
    }
}
