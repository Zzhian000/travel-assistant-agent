package com.tripassistant.app.domain

import com.tripassistant.app.domain.model.TravelBrief
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate

class BriefEngineTest {
    private val today = LocalDate.of(2026, 12, 25)

    @Test
    fun `natural language fast path extracts complete brief`() {
        val parsed = BriefEngine.parseNaturalLanguage(
            "2个人去杭州玩3天，12月28日出发，预算6000元，想慢一点，必去西湖，避开拥挤路线",
            TravelBrief(),
            today,
        )
        assertEquals("杭州", parsed.destination)
        assertEquals("2026-12-28", parsed.startDate)
        assertEquals("2026-12-30", parsed.endDate)
        assertEquals(3, parsed.days)
        assertEquals(2, parsed.travelers)
        assertEquals("6000", parsed.budgetTotal)
        assertEquals("松弛", parsed.pace)
        assertTrue("西湖" in parsed.mustVisit)
        val validation = BriefEngine.validate(parsed, today)
        assertTrue(validation.isValid)
        assertFalse(validation.needsClarification)
    }

    @Test
    fun `missing date and budget become at most three clarifications`() {
        val brief = TravelBrief(
            destination = "杭州",
            travelers = 2,
            budgetTotal = "",
            startDate = "",
            endDate = "",
        )
        val validation = BriefEngine.validate(brief, today)
        assertTrue(validation.isValid)
        assertTrue(validation.needsClarification)
        assertEquals(listOf("dates", "budget"), validation.clarifications.map { it.id })
        assertTrue(validation.clarifications.size <= 3)
    }

    @Test
    fun `invalid date and day count are handled deterministically`() {
        val reversed = BriefEngine.validate(
            TravelBrief(destination = "杭州", startDate = "2026-12-30", endDate = "2026-12-28", budgetTotal = "5000"),
            today,
        )
        assertTrue(reversed.errors.containsKey("endDate"))

        val fourDays = BriefEngine.validate(
            TravelBrief(destination = "杭州", startDate = "2027-01-01", endDate = "2027-01-04", budgetTotal = "5000"),
            today,
        )
        assertTrue(fourDays.isValid)
        assertEquals(4, fourDays.normalized.days)

        val fiveDays = BriefEngine.validate(
            TravelBrief(destination = "杭州", startDate = "2027-01-01", endDate = "2027-01-05", budgetTotal = "5000"),
            today,
        )
        assertTrue(fiveDays.errors.containsKey("dates"))
        assertTrue(fiveDays.errors.getValue("dates").contains("1–4"))
        assertTrue(fiveDays.errors.getValue("dates").contains("2–4"))
    }

    @Test
    fun `clarification answer fills missing date and budget`() {
        val base = TravelBrief(destination = "杭州", travelers = 2)
        val resolved = BriefEngine.applyClarification(
            base,
            mapOf("dates" to "12月28日出发，玩3天", "budget" to "预算6000元"),
            today,
        )
        val validation = BriefEngine.validate(resolved, today)
        assertTrue(validation.isValid)
        assertFalse(validation.needsClarification)
        assertEquals("2026-12-28", resolved.startDate)
        assertEquals("2026-12-30", resolved.endDate)
        assertEquals("6000", resolved.budgetTotal)
    }

    @Test
    fun `quick example changes destination without leaking previous city constraints`() {
        val fromDemo = com.tripassistant.app.data.demo.DemoFixtures.defaultBrief
        val parsed = BriefEngine.parseNaturalLanguage(
            "带父母去成都玩4天，预算8000元，少走路，避开太辣的餐厅",
            fromDemo,
            today,
        )
        assertEquals("成都", parsed.destination)
        assertEquals("2026-12-28", parsed.startDate)
        assertEquals("2026-12-31", parsed.endDate)
        assertEquals(4, parsed.days)
        assertEquals(listOf("父母"), parsed.companions)
        assertTrue(parsed.origin.isBlank())
        assertTrue(parsed.arrivalConstraint.isBlank())
        assertTrue(parsed.departureConstraint.isBlank())
        assertTrue(parsed.accommodation.isBlank())
        assertTrue(parsed.mustVisit.isEmpty())
        val validation = BriefEngine.validate(parsed, today)
        assertTrue(validation.isValid)
        assertFalse(validation.needsClarification)
    }

    @Test
    fun `origin and destination are distinguished when origin appears first`() {
        val parsed = BriefEngine.parseNaturalLanguage(
            "从北京出发，2个人去湛江玩3天，预算5000元，想慢一点",
            com.tripassistant.app.data.demo.DemoFixtures.defaultBrief,
            today,
        )
        assertEquals("北京", parsed.origin)
        assertEquals("湛江", parsed.destination)
        assertEquals(2, parsed.travelers)
        assertEquals(3, parsed.days)
        assertEquals("5000", parsed.budgetTotal)
        assertTrue(parsed.arrivalConstraint.isBlank())
        assertTrue(parsed.departureConstraint.isBlank())
        assertTrue(parsed.accommodation.isBlank())
    }

    @Test
    fun `compact trip sentence handles origin budget and single traveler`() {
        val parsed = BriefEngine.parseNaturalLanguage(
            "从湛江出发去北京，玩3天，3000预算，1个人",
            TravelBrief(),
            today,
        )
        assertEquals("湛江", parsed.origin)
        assertEquals("北京", parsed.destination)
        assertEquals(3, parsed.days)
        assertEquals("3000", parsed.budgetTotal)
        assertEquals(1, parsed.travelers)
    }

    @Test
    fun `already extracted brief is not overwritten by validation`() {
        val parsed = BriefEngine.parseNaturalLanguage(
            "从湛江出发去北京，玩3天，预算3000元，1个人",
            TravelBrief(),
            today,
        ).copy(destination = "天津")
        val validation = BriefEngine.validate(parsed, today)
        assertEquals("天津", validation.normalized.destination)
        assertEquals("湛江", validation.normalized.origin)
    }
}
