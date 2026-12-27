package com.tripassistant.app.ui

import com.tripassistant.app.data.demo.DemoFixtures
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class TripHistoryStateTest {
    @Test
    fun `history updates existing trip in place and prepends a new trip`() {
        val base = DemoFixtures.sampleTrip().copy(tripId = "trip_old", demoMode = false)
        val newer = base.copy(tripId = "trip_new", title = "newer")
        val updatedOld = base.copy(title = "updated old")

        val updated = syncTripHistory(listOf(base, newer), updatedOld)
        assertEquals(listOf("trip_old", "trip_new"), updated.map { it.tripId })
        assertEquals("updated old", updated.first().title)

        val withNew = syncTripHistory(updated, base.copy(tripId = "trip_third", title = "third"))
        assertEquals(
            listOf("trip_third", "trip_old", "trip_new"),
            withNew.map { it.tripId },
        )
    }

    @Test
    fun `demo trips are never persisted into the user library`() {
        val demo = DemoFixtures.sampleTrip()
        val history = syncTripHistory(listOf(demo), demo)
        assertTrue(history.isEmpty())

        val locked = lockedMemoryConsent("memory-policy-v1", "2026-12-26T00:00:00Z")
        assertTrue(locked.asked)
        assertTrue(locked.granted)
        assertEquals(listOf("preference", "episodic", "semantic"), locked.categories)
        assertFalse(history.any { it.demoMode })
    }
}
