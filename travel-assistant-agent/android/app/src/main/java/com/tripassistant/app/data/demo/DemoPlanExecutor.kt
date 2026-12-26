package com.tripassistant.app.data.demo

import com.tripassistant.app.domain.SseEventAccumulator
import com.tripassistant.app.domain.SseParser
import com.tripassistant.app.domain.TaskStateMachine
import com.tripassistant.app.domain.model.PlanVersion
import com.tripassistant.app.domain.model.TaskSnapshot
import com.tripassistant.app.domain.model.TaskStatus
import com.tripassistant.app.domain.model.TravelBrief
import com.tripassistant.app.domain.model.TripPlan
import kotlinx.coroutines.delay

data class DemoScriptStep(
    val seq: Int,
    val event: String,
    val node: String,
    val message: String,
)

data class DemoRunOutcome(
    val task: TaskSnapshot,
    val plan: TripPlan? = null,
    val version: PlanVersion? = null,
    val completed: Boolean = false,
    val consumedFailureInjection: Boolean = false,
    val shouldNavigateOverview: Boolean = false,
)

/**
 * Deterministic demo stream used by the UI, kept pure enough to test consecutive runs.
 * A successful terminal event must still flow into plan/version/navigation finalization.
 */
object DemoPlanExecutor {
    suspend fun execute(
        initialTask: TaskSnapshot,
        brief: TravelBrief,
        steps: List<DemoScriptStep>,
        failOnce: Boolean,
        now: () -> String,
        onTaskUpdate: suspend (TaskSnapshot) -> Unit,
        stepDelay: suspend (DemoScriptStep) -> Unit = { delay(360) },
    ): DemoRunOutcome {
        var task = initialTask
        val accumulator = SseEventAccumulator(initialTask.lastEventSeq)
        var failureConsumed = false

        for (step in steps.filter { it.seq > initialTask.lastEventSeq }) {
            stepDelay(step)
            val frame = buildFrame(initialTask.taskId, step, now())
            val events = accumulator.acceptMany(frame)
            events.forEach { event ->
                task = TaskStateMachine.applyEvent(task, event)
                onTaskUpdate(task)
            }
            if (task.status in setOf(TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.EXPIRED)) {
                return DemoRunOutcome(task = task)
            }
            if (!failureConsumed && failOnce && step.node == "validate" && step.event == "node.finished") {
                failureConsumed = true
                val failureStep = DemoScriptStep(
                    seq = step.seq + 1,
                    event = "plan.failed",
                    node = "validate",
                    message = "演示故障注入：校验阶段连接中断。当前版本未被覆盖，可直接重试。",
                )
                delay(300)
                val failureFrame = buildFrame(initialTask.taskId, failureStep, now())
                accumulator.acceptMany(failureFrame).forEach { event ->
                    task = TaskStateMachine.applyEvent(task, event)
                    onTaskUpdate(task)
                }
                return DemoRunOutcome(task = task, consumedFailureInjection = true)
            }
        }

        // Deliberately finalize only after the loop: plan.completed is a success terminal,
        // not an instruction to abandon plan/version persistence and navigation.
        if (task.status != TaskStatus.SUCCEEDED) return DemoRunOutcome(task = task)
        val plan = DemoFixtures.planFromBrief(brief, initialTask.taskId)
        val version = PlanVersion(
            version = plan.currentVersion,
            createdAt = plan.updatedAt,
            source = "initial_task",
            snapshot = plan,
            summary = "首次规划 · ${plan.title}",
        )
        return DemoRunOutcome(
            task = task,
            plan = plan,
            version = version,
            completed = true,
            shouldNavigateOverview = true,
        )
    }

    fun fullSteps(): List<DemoScriptStep> = listOf(
        DemoScriptStep(1, "task.queued", "", "任务已进入队列"),
        DemoScriptStep(2, "node.started", "brief", "正在理解旅行简报"),
        DemoScriptStep(3, "node.finished", "brief", "简报结构已提取，未使用模型补猜字段"),
        DemoScriptStep(4, "node.started", "retrieve", "并行检索已授权记忆与演示路线信息"),
        DemoScriptStep(5, "node.finished", "retrieve", "检索完成：保留来源、有效期与覆盖范围"),
        DemoScriptStep(6, "node.started", "build", "正在编排每日时间线、交通腿与住宿区域"),
        DemoScriptStep(7, "node.finished", "build", "候选行程已生成，锁定项保持不变"),
        DemoScriptStep(8, "node.started", "validate", "正在校验时间窗、七类预算与约束"),
        DemoScriptStep(9, "node.finished", "validate", "确定性校验通过，未知预算保持未知"),
        DemoScriptStep(10, "node.started", "commit", "正在原子保存计划版本"),
        DemoScriptStep(11, "plan.completed", "commit", "行程已生成并保存"),
    )

    fun clarifiedSteps(): List<DemoScriptStep> = listOf(
        DemoScriptStep(4, "node.finished", "brief", "已补齐关键信息，继续同一任务"),
        DemoScriptStep(5, "node.started", "retrieve", "并行检索已授权记忆与演示路线信息"),
        DemoScriptStep(6, "node.finished", "retrieve", "检索完成：保留来源、有效期与覆盖范围"),
        DemoScriptStep(7, "node.started", "build", "正在编排每日时间线、交通腿与住宿区域"),
        DemoScriptStep(8, "node.finished", "build", "候选行程已生成，锁定项保持不变"),
        DemoScriptStep(9, "node.started", "validate", "正在校验时间窗、七类预算与约束"),
        DemoScriptStep(10, "node.finished", "validate", "确定性校验通过，未知预算保持未知"),
        DemoScriptStep(11, "node.started", "commit", "正在原子保存计划版本"),
        DemoScriptStep(12, "plan.completed", "commit", "行程已生成并保存"),
    )

    private fun buildFrame(taskId: String, step: DemoScriptStep, timestamp: String) = SseParser.parseFrame(
        buildString {
            appendLine("id:${step.seq}")
            appendLine("event:${step.event}")
            append("data:{\"task_id\":\"$taskId\",\"seq\":${step.seq},\"event\":\"${step.event}\",")
            append("\"node\":\"${step.node}\",\"ts\":\"$timestamp\",")
            append("\"payload\":{\"message\":\"${step.message.replace("\"", "\\\"")}\"}}")
        },
    )!!
}
