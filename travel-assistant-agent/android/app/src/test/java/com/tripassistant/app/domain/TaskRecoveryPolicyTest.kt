package com.tripassistant.app.domain

import com.tripassistant.app.domain.model.TaskEvent
import com.tripassistant.app.domain.model.TaskSnapshot
import com.tripassistant.app.domain.model.TaskStatus
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class TaskRecoveryPolicyTest {
    private val localRunning = TaskSnapshot(
        taskId = "task_cancel",
        status = TaskStatus.RUNNING,
        cancellationRequested = true,
        lastEventSeq = 7,
        events = listOf(TaskEvent(7, "node.started", "validate", "2026-12-25T10:00:00Z", "正在校验")),
    )

    @Test
    fun `cancel request keeps observing until polled snapshot reaches terminal`() {
        assertTrue(TaskRecoveryPolicy.shouldContinueObserving(localRunning))
        val stillRunning = localRunning.copy(status = TaskStatus.RUNNING, cancellationRequested = false)
        val mergedRunning = TaskRecoveryPolicy.reconcile(localRunning, stillRunning)
        assertEquals(TaskStatus.RUNNING, mergedRunning.status)
        assertTrue(mergedRunning.cancellationRequested)
        assertTrue(TaskRecoveryPolicy.shouldContinueObserving(mergedRunning))

        val cancelledSnapshot = localRunning.copy(
            status = TaskStatus.CANCELLED,
            cancellationRequested = false,
            lastEventSeq = 9,
            updatedAt = "2026-12-25T10:00:02Z",
        )
        val settled = TaskRecoveryPolicy.reconcile(mergedRunning, cancelledSnapshot)
        assertEquals(TaskStatus.CANCELLED, settled.status)
        assertTrue(settled.cancellationRequested)
        assertFalse(TaskRecoveryPolicy.shouldContinueObserving(settled))
    }

    @Test
    fun `clarification normally pauses polling but cancellation still waits for terminal`() {
        val awaiting = localRunning.copy(status = TaskStatus.AWAITING_INPUT, cancellationRequested = false)
        assertFalse(TaskRecoveryPolicy.shouldContinueObserving(awaiting))
        assertTrue(TaskRecoveryPolicy.shouldContinueObserving(awaiting.copy(cancellationRequested = true)))
    }

    @Test
    fun `proposal failed SSE event maps to terminal failure`() {
        val running = localRunning.copy(cancellationRequested = false, status = TaskStatus.RUNNING)
        val failed = TaskStateMachine.applyEvent(
            running,
            TaskEvent(
                seq = 8,
                event = "proposal.failed",
                node = "propose",
                timestamp = "2026-12-25T10:00:01Z",
                message = "调整提案生成失败",
            ),
        )
        assertEquals(TaskStatus.FAILED, failed.status)
        assertEquals("调整提案生成失败", failed.errorMessage)
        assertFalse(TaskRecoveryPolicy.shouldContinueObserving(failed))
    }
}
