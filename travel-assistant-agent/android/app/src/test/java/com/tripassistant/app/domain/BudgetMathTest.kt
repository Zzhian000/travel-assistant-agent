package com.tripassistant.app.domain

import com.tripassistant.app.domain.model.BudgetCertainty
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class BudgetMathTest {
    @Test
    fun `seven categories preserve unknown and never coerce it to zero`() {
        val summary = BudgetMath.summary(
            amounts = mapOf(
                "transport" to 1200.0,
                "stay" to 1600.0,
                "food" to 900.0,
                "tickets" to 500.0,
                "local" to null,
                "shopping" to 300.0,
                "buffer" to 500.0,
            ),
            limit = 6000.0,
        )
        assertEquals(7, summary.categories.size)
        val local = summary.categories.first { it.id == "local" }
        assertEquals(BudgetCertainty.UNKNOWN, local.certainty)
        assertNull(local.amount)
        assertEquals("待核实", BudgetMath.formatMoney(local.amount))
        assertEquals(1, summary.unknownCount)
        assertEquals(5000.0, summary.totalKnown, 0.001)
        assertEquals(1000.0, summary.remainingKnown!!, 0.001)
        assertTrue(summary.categories.filter { it.id != "local" }.all { it.amount != null })
    }

    @Test
    fun `limit change leaves category semantics untouched`() {
        val summary = BudgetMath.summary(mapOf("food" to 450.0), limit = 5000.0)
        val changed = BudgetMath.withLimit(summary, 5200.0)
        assertEquals(5200.0, changed.limit!!, 0.001)
        assertEquals(6, changed.unknownCount)
        assertEquals(450.0, changed.totalKnown, 0.001)
        assertNotNull(changed.remainingKnown)
    }
}
