package com.tripassistant.app.data

import com.tripassistant.app.BuildConfig
import com.tripassistant.app.data.demo.DemoFixtures
import com.tripassistant.app.data.remote.BudgetLineDto
import com.tripassistant.app.data.remote.BudgetSummaryDto
import com.tripassistant.app.data.remote.BriefContractMapper
import com.tripassistant.app.data.remote.ItineraryPlanDto
import com.tripassistant.app.data.remote.RemoteMappers
import com.tripassistant.app.data.remote.RemoteMemoryDto
import com.tripassistant.app.data.remote.MemorySourceDto
import com.tripassistant.app.data.remote.ReadyCheckDto
import com.tripassistant.app.data.remote.ReadyResponseDto
import com.tripassistant.app.data.remote.RagContractMapper
import com.tripassistant.app.data.remote.TravelApiClient
import com.tripassistant.app.data.remote.TripSnapshotDto
import com.tripassistant.app.domain.model.AppTab
import com.tripassistant.app.domain.model.AppState
import com.tripassistant.app.domain.BriefEngine
import com.tripassistant.app.domain.TripLimits
import com.tripassistant.app.domain.model.TravelBrief
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

class RemoteContractTest {
    @Test
    fun `new state uses build injected api base url`() {
        assertEquals(BuildConfig.DEFAULT_BASE_URL, AppState().baseUrl)
        assertEquals(
            BuildConfig.DEFAULT_BASE_URL,
            TravelApiClient.normalizeBaseUrl(BuildConfig.DEFAULT_BASE_URL),
        )
    }

    @Test
    fun `confirmed trip memory gets concise title instead of duplicating long summary`() {
        val summary = "杭州 3 日已确认行程（v1）；2026-12-28: 西湖"
        val mapped = RemoteMappers.memory(
            RemoteMemoryDto(
                memory_id = "mem_trip",
                kind = "episodic",
                key = "confirmed_trip",
                value = buildJsonObject { put("text", summary) },
                summary = summary,
                source = MemorySourceDto("confirmed_trip"),
                created_at = "2026-12-24T23:11:36",
                updated_at = "2026-12-24T23:11:36",
            ),
            consent = true,
        )
        assertEquals("已确认行程摘要", mapped.title)
        assertEquals(summary, mapped.content)
        assertEquals("已确认行程", mapped.source)
    }

    @Test
    fun `cross client contract blocks over four days before request`() {
        assertEquals(4, TripLimits.MAX_DAYS)
        val base = TravelBrief(destination = "杭州", travelers = 2, budgetTotal = "5000")
        val four = BriefEngine.validate(
            base.copy(startDate = "2027-01-01", endDate = "2027-01-04"),
        )
        assertTrue(four.isValid)
        val five = BriefEngine.validate(
            base.copy(startDate = "2027-01-01", endDate = "2027-01-05"),
        )
        assertTrue(five.errors.containsKey("dates"))
    }

    @Test
    fun `ready contract maps RAG status without legacy rag status endpoint`() {
        val ready = ReadyResponseDto(
            degraded = true,
            checks = mapOf(
                "rag_local" to ReadyCheckDto(status = "ok"),
            ),
            capabilities = buildJsonObject {
                put("rag_provider", "local_seed")
                put("local_documents", 5)
                put("local_chunks", 12)
            },
        )
        val mapped = RagContractMapper.fromReady(ready)
        assertTrue(mapped.configured)
        assertEquals("local_seed", mapped.activeProvider)
        assertEquals(5, mapped.localDocuments)
        assertEquals(12, mapped.localChunks)
        assertTrue(mapped.degraded)

        val legacyCheckName = ready.copy(
            checks = mapOf("rag" to ReadyCheckDto(status = "seed_demo")),
            capabilities = buildJsonObject { put("rag_provider", "local_seed") },
        )
        val legacyMapped = RagContractMapper.fromReady(legacyCheckName)
        assertTrue(legacyMapped.configured)
        assertEquals(-1, legacyMapped.localDocuments)
        assertEquals("home", AppTab.TRIPS.route)
    }

    @Test
    fun `arrival and departure are constraints while explicit locks use matchable refs`() {
        val defaultDto = BriefContractMapper.toDto(DemoFixtures.defaultBrief)
        assertEquals("杭州东站 10:10 抵达", defaultDto.arrival_constraint)
        assertEquals("杭州东站 17:40 返程", defaultDto.departure_constraint)
        assertTrue(defaultDto.locked_items.isEmpty())

        val explicit = DemoFixtures.defaultBrief.copy(
            lockedItems = listOf("第2天", "2026-12-29", "中国丝绸博物馆（下午）", "西湖 @ 14:00"),
        )
        val dto = BriefContractMapper.toDto(explicit)
        assertEquals(4, dto.locked_items.size)
        assertEquals("day_2", dto.locked_items[0].target_ref)
        assertEquals("day", dto.locked_items[0].target_kind)
        assertEquals("2026-12-29", dto.locked_items[1].target_ref)
        assertEquals("date", dto.locked_items[1].target_kind)
        assertEquals("中国丝绸博物馆", dto.locked_items[2].target_ref)
        assertEquals("place", dto.locked_items[2].target_kind)
        assertEquals("西湖", dto.locked_items[3].target_ref)
        assertTrue(dto.locked_items.none { it.target_ref.startsWith("locked_") })
    }

    @Test
    fun `base url normalizes to api v1 and rejects non-http`() {
        assertEquals("http://10.0.2.2:8000/api/v1", TravelApiClient.normalizeBaseUrl("http://10.0.2.2:8000"))
        assertEquals("http://localhost:8000/api/v1", TravelApiClient.normalizeBaseUrl("http://localhost:8000/api/v1/"))
        assertEquals("https://api.example.com/api/v1", TravelApiClient.normalizeBaseUrl("https://api.example.com"))
        assertTrue(runCatching { TravelApiClient.normalizeBaseUrl("ftp://example.com") }.isFailure)
        assertTrue(runCatching { TravelApiClient.normalizeBaseUrl("not a url") }.isFailure)
    }

    @Test
    fun `request log route redacts session and idempotency material`() {
        val safe = TravelApiClient.sanitizeRequestPath(
            "/sessions/sess_01JFP1Y8Z7Q8N5T6V4M3K2A1B0?token=secret#fragment",
        )
        assertEquals("/sessions/{id}", safe)
        assertTrue(!safe.contains("sess_"))
        assertTrue(!safe.contains("secret"))
        assertTrue(!safe.contains("token"))
    }

    @Test
    fun `unknown budget lines map to unknown instead of zero`() {
        val source = DemoFixtures.sampleTrip()
        val dto = ItineraryPlanDto(
            plan_version = 1,
            trip_id = source.tripId,
            title = source.title,
            budget_summary = BudgetSummaryDto(
                currency = "CNY",
                budget_amount_minor = 600000,
                total_known_minor = 500000,
                unknown_count = 1,
                lines = listOf(
                    BudgetLineDto("intercity_transport", 120000, 120000, price_status = "estimated"),
                    BudgetLineDto("accommodation", 160000, 160000, price_status = "estimated"),
                    BudgetLineDto("meals", 90000, 90000, price_status = "known"),
                    BudgetLineDto("tickets_activities", 50000, 50000, price_status = "known"),
                    BudgetLineDto("local_transport", null, null, price_status = "unknown", unknown_reason = "需要实时路况"),
                    BudgetLineDto("other", 30000, 30000, price_status = "known"),
                    BudgetLineDto("contingency", 50000, 50000, price_status = "known"),
                ),
            ),
        )
        val trip = TripSnapshotDto(
            trip_id = source.tripId,
            status = "active",
            current_plan_version = 1,
            brief = buildJsonObject {
                put("start_date", "2026-12-28")
                put("end_date", "2026-12-30")
                put("traveler_count", 2)
                put("accommodation", "湖滨")
            },
            plan = dto,
            updated_at = "2026-12-25T10:00:00Z",
        )
        val mapped = RemoteMappers.tripPlan(trip, source)
        assertNotNull(mapped)
        assertEquals(7, mapped!!.budget.categories.size)
        val local = mapped.budget.categories.first { it.id == "local" }
        assertEquals(null, local.amount)
        assertEquals(1, mapped.budget.unknownCount)
        assertEquals(6000.0, mapped.budget.limit!!, 0.001)
        assertEquals(source.evidence, mapped.evidence)
    }
}
