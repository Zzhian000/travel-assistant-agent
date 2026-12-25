package com.tripassistant.app.domain

import com.tripassistant.app.domain.model.StageStatus
import com.tripassistant.app.domain.model.TaskEvent
import com.tripassistant.app.domain.model.TaskSnapshot
import com.tripassistant.app.domain.model.TaskStage
import com.tripassistant.app.domain.model.TaskStatus
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class TaskStateMachineTest {
    private val initial = TaskSnapshot(
        taskId = "task_test",
        status = TaskStatus.QUEUED,
        stages = listOf(
            TaskStage("brief", "理解简报", "detail"),
            TaskStage("retrieve", "检索", "detail"),
            TaskStage("validate", "校验", "detail"),
        ),
    )

    @Test
    fun `valid transitions preserve terminal immutability`() {
        assertTrue(TaskStateMachine.canTransition(TaskStatus.QUEUED, TaskStatus.RUNNING))
        assertTrue(TaskStateMachine.canTransition(TaskStatus.RUNNING, TaskStatus.AWAITING_INPUT))
        assertTrue(TaskStateMachine.canTransition(TaskStatus.AWAITING_INPUT, TaskStatus.RUNNING))
        assertTrue(TaskStateMachine.canTransition(TaskStatus.RUNNING, TaskStatus.SUCCEEDED))
        TaskStatus.entries.filter { it in TaskStateMachine.terminalStatuses }.forEach { terminal ->
            TaskStatus.entries.forEach { target ->
                assertFalse("$terminal -> $target must be blocked", TaskStateMachine.canTransition(terminal, target))
            }
        }
        assertThrows(IllegalArgumentException::class.java) {
            TaskStateMachine.transition(initial.copy(status = TaskStatus.SUCCEEDED), TaskStatus.RUNNING, "now")
        }
    }

    @Test
    fun `events advance real stages and ignore duplicate seq`() {
        val started = TaskStateMachine.applyEvent(
            initial,
            event(1, "task.queued", "", "queued"),
        )
        assertEquals(TaskStatus.QUEUED, started.status)
        val running = TaskStateMachine.applyEvent(
            started,
            event(2, "node.started", "brief", "start"),
        )
        assertEquals(TaskStatus.RUNNING, running.status)
        assertEquals(StageStatus.RUNNING, running.stages.first().status)
        val duplicate = TaskStateMachine.applyEvent(running, event(2, "node.started", "brief", "dup"))
        assertEquals(2, duplicate.events.size)
        assertEquals(listOf(1, 2), duplicate.events.map { it.seq })
        assertEquals(2, duplicate.lastEventSeq)
        val done = TaskStateMachine.applyEvent(
            running,
            event(3, "node.finished", "brief", "done"),
        )
        assertEquals(StageStatus.DONE, done.stages.first().status)
    }

    @Test
    fun `clarification pauses and resumes same task`() {
        val running = TaskStateMachine.applyEvent(initial, event(1, "node.started", "brief", "start"))
        val paused = TaskStateMachine.applyEvent(
            running,
            event(2, "clarify.required", "brief", "需要日期"),
        )
        assertEquals(TaskStatus.AWAITING_INPUT, paused.status)
        assertEquals("需要日期", paused.pendingQuestion)
        val resumed = TaskStateMachine.transition(paused, TaskStatus.RUNNING, "2026-12-25T10:00:00Z")
        assertEquals(TaskStatus.RUNNING, resumed.status)
        assertEquals("task_test", resumed.taskId)
        assertEquals(2, resumed.lastEventSeq)
    }

    @Test
    fun `failure is terminal and retains safe message`() {
        val running = TaskStateMachine.applyEvent(initial, event(1, "node.started", "validate", "check"))
        val failed = TaskStateMachine.applyEvent(
            running,
            event(2, "plan.failed", "validate", "暂时失败，可重试"),
        )
        assertEquals(TaskStatus.FAILED, failed.status)
        assertEquals(StageStatus.FAILED, failed.stages.first { it.id == "validate" }.status)
        assertEquals("暂时失败，可重试", failed.errorMessage)
        val late = TaskStateMachine.applyEvent(failed, event(3, "plan.completed", "validate", "late"))
        assertEquals(TaskStatus.FAILED, late.status)
        assertEquals(2, late.lastEventSeq)
    }

    private fun event(seq: Int, type: String, node: String, message: String) = TaskEvent(
        seq = seq,
        event = type,
        node = node,
        timestamp = "2026-12-25T10:00:0${seq}Z",
        message = message,
    )
}
