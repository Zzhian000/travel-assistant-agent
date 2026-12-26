package com.tripassistant.app.data

import com.tripassistant.app.data.demo.DemoFixtures
import com.tripassistant.app.data.demo.DemoPlanExecutor
import com.tripassistant.app.domain.model.TaskKind
import com.tripassistant.app.domain.model.TaskSnapshot
import com.tripassistant.app.domain.model.TaskStatus
import com.tripassistant.app.domain.model.TripPlan
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class DemoPlanExecutorTest {
    @Test
    fun `two consecutive demo plans with different destinations refresh trip version and navigation`() = runTest {
        var currentTrip: TripPlan? = null
        var versions = DemoFixtures.sampleVersions()
        val navigations = mutableListOf<String>()

        val firstTask = queuedTask("task_demo_first")
        val firstUpdates = mutableListOf<TaskSnapshot>()
        val first = DemoPlanExecutor.execute(
            initialTask = firstTask,
            brief = DemoFixtures.defaultBrief,
            steps = DemoPlanExecutor.fullSteps(),
            failOnce = false,
            now = { "2026-12-25T10:00:00Z" },
            onTaskUpdate = { firstUpdates += it },
            stepDelay = {},
        )
        assertTrue(first.completed)
        assertNotNull(first.plan)
        assertNotNull(first.version)
        assertEquals(TaskStatus.SUCCEEDED, first.task.status)
        assertEquals("plan.completed", first.task.events.last().event)
        assertEquals("杭州", first.plan!!.destination)
        assertEquals(1, first.version!!.version)
        assertTrue(first.shouldNavigateOverview)
        currentTrip = first.plan
        versions = listOf(first.version)
        if (first.shouldNavigateOverview) navigations += "overview"

        val secondBrief = DemoFixtures.defaultBrief.copy(
            naturalLanguage = "2个人去成都玩3天，预算6000元，慢一点",
            origin = "上海",
            destination = "成都",
            arrivalConstraint = "成都东站 10:30 抵达",
            departureConstraint = "成都东站 17:30 返程",
            mustVisit = listOf("宽窄巷子"),
        )
        val secondTask = queuedTask("task_demo_second")
        val secondUpdateCountBeforeFinalize = mutableListOf<TaskSnapshot>()
        val second = DemoPlanExecutor.execute(
            initialTask = secondTask,
            brief = secondBrief,
            steps = DemoPlanExecutor.fullSteps(),
            failOnce = false,
            now = { "2026-12-25T10:05:00Z" },
            onTaskUpdate = { secondUpdateCountBeforeFinalize += it },
            stepDelay = {},
        )
        assertTrue(second.completed)
        assertEquals("成都", second.plan!!.destination)
        assertTrue(second.plan!!.title.startsWith("成都"))
        assertNotEquals(first.plan!!.tripId, second.plan!!.tripId)
        val secondPlanText = buildString {
            append(second.plan!!.accommodationArea)
            append(' ')
            append(second.plan!!.accommodationNote)
            append(' ')
            second.plan!!.days.flatMap { it.items }.forEach { item ->
                append(item.title)
                append(' ')
                append(item.description)
                append(' ')
                append(item.location)
                append(' ')
                item.sourceIds.forEach { append(it).append(' ') }
            }
            second.plan!!.evidence.forEach { evidence ->
                append(evidence.id)
                append(' ')
                append(evidence.title)
                append(' ')
                append(evidence.source)
                append(' ')
                append(evidence.excerpt)
                append(' ')
            }
        }
        assertFalse(secondPlanText.contains("杭州"))
        assertFalse(secondPlanText.contains("西湖"))
        assertFalse(secondPlanText.contains("湖滨"))
        assertFalse(secondPlanText.contains("龙翔桥"))
        assertFalse(secondPlanText.contains("seed-guide-westlake"))
        assertTrue(secondPlanText.contains("宽窄巷子"))
        assertEquals(
            listOf("seed-coverage-gap", "seed-map-demo", "seed-policy-pace"),
            second.plan!!.evidence.map { it.id },
        )
        assertEquals(1, second.plan!!.currentVersion)
        assertEquals(1, second.version!!.version)
        assertEquals(second.plan!!.tripId, second.version!!.snapshot.tripId)
        assertEquals(TaskStatus.SUCCEEDED, secondUpdateCountBeforeFinalize.last().status)
        assertTrue(second.shouldNavigateOverview)

        // This mirrors ViewModel's atomic post-success replacement, not the stale first trip.
        currentTrip = second.plan
        versions = listOf(second.version)
        if (second.shouldNavigateOverview) navigations += "overview"
        assertEquals("成都", currentTrip!!.destination)
        assertEquals("trip_demo_second", currentTrip!!.tripId)
        assertEquals(listOf(1), versions.map { it.version })
        assertEquals("成都", versions.single().snapshot.destination)
        assertEquals(listOf("overview", "overview"), navigations)
    }

    @Test
    fun `success terminal no longer skips finalization while injected failure still stops`() = runTest {
        val success = DemoPlanExecutor.execute(
            initialTask = queuedTask("task_success"),
            brief = DemoFixtures.defaultBrief,
            steps = DemoPlanExecutor.fullSteps(),
            failOnce = false,
            now = { "2026-12-25T10:10:00Z" },
            onTaskUpdate = {},
            stepDelay = {},
        )
        assertTrue(success.completed)
        assertTrue(success.shouldNavigateOverview)
        assertNotNull(success.plan)
        assertNotNull(success.version)

        val failed = DemoPlanExecutor.execute(
            initialTask = queuedTask("task_failure"),
            brief = DemoFixtures.defaultBrief,
            steps = DemoPlanExecutor.fullSteps(),
            failOnce = true,
            now = { "2026-12-25T10:15:00Z" },
            onTaskUpdate = {},
            stepDelay = {},
        )
        assertFalse(failed.completed)
        assertTrue(failed.consumedFailureInjection)
        assertEquals(TaskStatus.FAILED, failed.task.status)
        assertNull(failed.plan)
        assertFalse(failed.shouldNavigateOverview)
    }

    private fun queuedTask(id: String) = TaskSnapshot(
        taskId = id,
        kind = TaskKind.PLAN,
        status = TaskStatus.QUEUED,
        stages = DemoFixtures.planStages(),
        createdAt = "2026-12-25T09:59:00Z",
        updatedAt = "2026-12-25T09:59:00Z",
    )
}
