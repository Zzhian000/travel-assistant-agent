package com.tripassistant.app.domain

import com.tripassistant.app.data.demo.DemoFixtures
import com.tripassistant.app.domain.model.PlanVersion
import com.tripassistant.app.domain.model.ProposalStatus
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

class EditEngineTest {
    private val base = DemoFixtures.sampleTrip()
    private val versions = DemoFixtures.sampleVersions()
    private val now = "2026-12-25T11:00:00+08:00"

    @Test
    fun `proposal is diff only and does not mutate current plan`() {
        val before = base.days[1].items[2].title
        val proposal = EditEngine.propose(
            current = base,
            instruction = "把第二天下午改成室内活动，其他安排尽量不动",
            now = now,
            proposalId = "prop_test",
            taskId = "task_test",
        )
        assertEquals(ProposalStatus.READY, proposal.status)
        assertEquals("prop_test", proposal.proposalId)
        assertEquals(before, base.days[1].items[2].title)
        val after = proposal.candidate!!.days[1].items[2].title
        assertTrue(after.contains("室内"))
        assertEquals(1, proposal.diff.size)
        assertEquals("龙井村茶田漫步", proposal.diff.single().title)
        assertEquals(1, proposal.baseVersion)
        assertEquals(1, base.currentVersion)
    }

    @Test
    fun `confirm atomically creates next version and keeps locked items`() {
        val proposal = EditEngine.propose(
            base,
            "预算降到 5200 元",
            now,
            proposalId = "prop_budget",
            taskId = "task_budget",
        )
        val outcome = EditEngine.confirm(proposal, base, versions, now)
        assertTrue(outcome is ConfirmOutcome.Success)
        val success = outcome as ConfirmOutcome.Success
        assertEquals(2, success.plan.currentVersion)
        assertEquals(5200.0, success.plan.budget.limit!!, 0.001)
        assertEquals(listOf(1, 2), success.versions.map { it.version })
        assertEquals(base.lockedItems, success.plan.lockedItems)
        assertEquals(ProposalStatus.CONFIRMED, success.proposal.status)
        assertEquals(1, base.currentVersion)
    }

    @Test
    fun `stale base version is a recoverable conflict with zero overwrite`() {
        val proposal = EditEngine.propose(base, "把第二天下午改成室内活动", now)
        val concurrent = base.copy(currentVersion = 2, summary = "另一设备更新")
        val outcome = EditEngine.confirm(proposal, concurrent, versions, now)
        assertTrue(outcome is ConfirmOutcome.Conflict)
        val conflict = outcome as ConfirmOutcome.Conflict
        assertEquals(2, conflict.latestPlan.currentVersion)
        assertEquals("另一设备更新", conflict.latestPlan.summary)
        assertEquals(ProposalStatus.CONFLICT, conflict.proposal.status)
        val rebased = EditEngine.rebase(conflict.proposal, concurrent, now)
        assertEquals(2, rebased.baseVersion)
        assertEquals(ProposalStatus.READY, rebased.status)
    }

    @Test
    fun `locked item cannot be silently removed`() {
        val proposal = EditEngine.propose(
            base,
            "删除杭州东站抵达，直接去酒店",
            now,
        )
        assertEquals(ProposalStatus.FAILED, proposal.status)
        assertEquals("LOCKED_ITEM_CONFLICT", proposal.errorCode)
        assertNotNull(proposal.validationNotes.firstOrNull())
    }

    @Test
    fun `reject and restore never mutate history`() {
        val proposal = EditEngine.propose(base, "第三天放慢节奏", now)
        val rejected = EditEngine.reject(proposal)
        assertEquals(ProposalStatus.REJECTED, rejected.status)
        assertEquals(base, base.copy())

        val futureVersion = PlanVersion(
            version = 2,
            createdAt = now,
            source = "confirmed_proposal",
            snapshot = proposal.candidate!!.copy(currentVersion = 2),
            summary = "day 3 changed",
        )
        val outcome = EditEngine.restore(
            target = versions.first(),
            current = futureVersion.snapshot,
            versions = versions + futureVersion,
            now = now,
        )
        assertTrue(outcome is ConfirmOutcome.Success)
        val restored = outcome as ConfirmOutcome.Success
        assertEquals(3, restored.plan.currentVersion)
        assertEquals(3, restored.versions.last().version)
        assertEquals(1, restored.versions.last().restoredFromVersion)
        assertEquals(3, restored.versions.size)
    }
}
