package com.tripassistant.app.domain

import com.tripassistant.app.domain.model.StageStatus
import com.tripassistant.app.domain.model.TaskEvent
import com.tripassistant.app.domain.model.TaskSnapshot
import com.tripassistant.app.domain.model.TaskStage
import com.tripassistant.app.domain.model.TaskStatus

object TaskStateMachine {
    val terminalStatuses = setOf(
        TaskStatus.SUCCEEDED,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
        TaskStatus.EXPIRED,
    )

    fun canTransition(from: TaskStatus, to: TaskStatus): Boolean {
        if (from in terminalStatuses) return false
        if (from == to) return true
        return when (from) {
            TaskStatus.QUEUED -> to in setOf(
                TaskStatus.RUNNING,
                TaskStatus.AWAITING_INPUT,
                TaskStatus.FAILED,
                TaskStatus.CANCELLED,
                TaskStatus.EXPIRED,
            )
            TaskStatus.RUNNING -> to in setOf(
                TaskStatus.AWAITING_INPUT,
                TaskStatus.SUCCEEDED,
                TaskStatus.FAILED,
                TaskStatus.CANCELLED,
                TaskStatus.EXPIRED,
            )
            TaskStatus.AWAITING_INPUT -> to in setOf(
                TaskStatus.QUEUED,
                TaskStatus.RUNNING,
                TaskStatus.FAILED,
                TaskStatus.CANCELLED,
                TaskStatus.EXPIRED,
            )
            else -> false
        }
    }

    fun transition(task: TaskSnapshot, target: TaskStatus, now: String): TaskSnapshot {
        require(canTransition(task.status, target)) {
            "Illegal task transition ${task.status} -> $target"
        }
        return task.copy(status = target, updatedAt = now)
    }

    fun applyEvent(task: TaskSnapshot, event: TaskEvent): TaskSnapshot {
        if (task.status in terminalStatuses) return task
        if (event.seq <= task.lastEventSeq) return task
        val normalizedNode = event.node.ifBlank { task.currentNode.orEmpty() }
        val stages = task.stages.map { stage ->
            when {
                stage.id == normalizedNode && stage.status != StageStatus.DONE && !event.event.endsWith(".finished") &&
                    event.event != "plan.completed" -> stage.copy(status = StageStatus.RUNNING)
                stage.status == StageStatus.RUNNING && event.event.endsWith(".started") && stage.id != normalizedNode ->
                    stage.copy(status = StageStatus.PENDING)
                else -> stage
            }
        }.map { stage ->
            if ((event.event.endsWith(".completed") || event.event.endsWith(".finished") || event.event == "plan.completed") &&
                stage.id == normalizedNode
            ) {
                stage.copy(status = StageStatus.DONE)
            } else {
                stage
            }
        }
        val target = when {
            event.event == "clarify.required" -> TaskStatus.AWAITING_INPUT
            event.event in setOf("task.failed", "plan.failed", "proposal.failed") -> TaskStatus.FAILED
            event.event == "task.cancelled" -> TaskStatus.CANCELLED
            event.event == "task.expired" -> TaskStatus.EXPIRED
            event.event in setOf("task.succeeded", "plan.completed", "proposal.ready") -> TaskStatus.SUCCEEDED
            task.status == TaskStatus.QUEUED && event.event != "task.queued" -> TaskStatus.RUNNING
            else -> task.status
        }
        val nextStatus = if (canTransition(task.status, target)) target else task.status
        val failedStage = stages.map {
            if (nextStatus == TaskStatus.FAILED && it.id == normalizedNode) it.copy(status = StageStatus.FAILED) else it
        }
        return task.copy(
            status = nextStatus,
            currentNode = normalizedNode.ifBlank { null },
            stages = failedStage,
            events = task.events + event,
            lastEventSeq = event.seq,
            updatedAt = event.timestamp,
            errorMessage = if (nextStatus == TaskStatus.FAILED) event.message else task.errorMessage,
            pendingQuestion = if (nextStatus == TaskStatus.AWAITING_INPUT) event.message else null,
        )
    }
}
