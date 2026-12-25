package com.tripassistant.app.domain

import com.tripassistant.app.domain.model.StageStatus
import com.tripassistant.app.domain.model.TaskSnapshot
import com.tripassistant.app.domain.model.TaskStatus

object TaskRecoveryPolicy {
    /**
     * Waiting for clarification is normally a pause. A pending cancellation must continue
     * SSE/poll recovery until the backend commits a terminal snapshot.
     */
    fun shouldContinueObserving(task: TaskSnapshot): Boolean {
        if (task.status in TaskStateMachine.terminalStatuses) return false
        if (task.status == TaskStatus.AWAITING_INPUT && !task.cancellationRequested) return false
        return true
    }

    fun reconcile(local: TaskSnapshot, polled: TaskSnapshot): TaskSnapshot {
        if (polled.lastEventSeq < local.lastEventSeq && polled.status !in TaskStateMachine.terminalStatuses) {
            return local
        }
        return polled.copy(
            stages = local.stages.map { localStage ->
                val polledStage = polled.stages.firstOrNull { it.id == localStage.id }
                if (polledStage != null && polledStage.status != StageStatus.PENDING) polledStage else localStage
            },
            events = local.events,
            createdAt = local.createdAt.ifBlank { polled.createdAt },
            cancellationRequested = local.cancellationRequested || polled.cancellationRequested,
            attempts = maxOf(local.attempts, polled.attempts),
        )
    }
}
