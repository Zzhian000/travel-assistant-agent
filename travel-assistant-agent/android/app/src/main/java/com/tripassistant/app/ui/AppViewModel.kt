package com.tripassistant.app.ui

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.tripassistant.app.BuildConfig
import com.tripassistant.app.data.demo.DemoFixtures
import com.tripassistant.app.data.demo.DemoPlanExecutor
import com.tripassistant.app.data.demo.DemoScriptStep
import com.tripassistant.app.data.local.StateFileStore
import com.tripassistant.app.data.local.StateLoadResult
import com.tripassistant.app.data.network.AndroidNetworkRecoveryMonitor
import com.tripassistant.app.data.network.NetworkRecoveryMonitor
import com.tripassistant.app.data.remote.ApiException
import com.tripassistant.app.data.remote.AuthSessionResult
import com.tripassistant.app.data.remote.MemoryConsentDto
import com.tripassistant.app.data.remote.RemoteMappers
import com.tripassistant.app.data.remote.TravelApiClient
import com.tripassistant.app.data.repository.SessionDeletionAttempt
import com.tripassistant.app.data.repository.SessionDeletionRepository
import com.tripassistant.app.data.repository.SessionDeletionService
import com.tripassistant.app.domain.BriefEngine
import com.tripassistant.app.domain.ConfirmOutcome
import com.tripassistant.app.domain.EditEngine
import com.tripassistant.app.domain.MemoryManager
import com.tripassistant.app.domain.SseEventAccumulator
import com.tripassistant.app.domain.SseParser
import com.tripassistant.app.domain.TaskStateMachine
import com.tripassistant.app.domain.TaskRecoveryPolicy
import com.tripassistant.app.domain.model.AppMode
import com.tripassistant.app.domain.model.AppState
import com.tripassistant.app.domain.model.ChangeProposal
import com.tripassistant.app.domain.model.ConnectionInfo
import com.tripassistant.app.domain.model.ConnectionStatus
import com.tripassistant.app.domain.model.MemoryConsent
import com.tripassistant.app.domain.model.MemoryDraft
import com.tripassistant.app.domain.model.MemoryItem
import com.tripassistant.app.domain.model.MemorySearchState
import com.tripassistant.app.domain.model.PendingClarification
import com.tripassistant.app.domain.model.PlanVersion
import com.tripassistant.app.domain.model.ProposalStatus
import com.tripassistant.app.domain.model.StageStatus
import com.tripassistant.app.domain.model.TaskEvent
import com.tripassistant.app.domain.model.TaskKind
import com.tripassistant.app.domain.model.TaskSnapshot
import com.tripassistant.app.domain.model.TaskStage
import com.tripassistant.app.domain.model.TaskStatus
import com.tripassistant.app.domain.model.TravelBrief
import com.tripassistant.app.domain.model.TripPlan
import com.tripassistant.app.security.CredentialVault
import com.tripassistant.app.security.TokenVault
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import java.time.Instant
import java.util.UUID
import kotlin.system.measureTimeMillis

object AppRoutes {
    const val HOME = "home"
    const val BRIEF = "brief"
    const val PROGRESS = "progress"
    const val OVERVIEW = "overview"
    const val BUDGET = "budget"
    const val EDIT = "edit"
    const val VERSIONS = "versions"
    const val HISTORY = "history"
}

private const val LEGACY_EMULATOR_BASE_URL = "http://10.0.2.2:8000/api/v1"

sealed interface UiEvent {
    data class Navigate(val route: String) : UiEvent
    data class Toast(val message: String) : UiEvent
}

private sealed interface PersistCommand {
    data class Save(
        val state: AppState,
        val completed: CompletableDeferred<Unit>? = null,
    ) : PersistCommand
    data class RotateKeyAndSave(
        val state: AppState,
        val completed: CompletableDeferred<Unit>? = null,
    ) : PersistCommand
    data class Reset(
        val state: AppState,
        val newDemoToken: String,
        val completed: CompletableDeferred<Unit>,
    ) : PersistCommand
}

class AppViewModel internal constructor(
    application: Application,
    private val store: StateFileStore,
    private val vault: CredentialVault,
    private val networkMonitor: NetworkRecoveryMonitor,
    private val sessionDeletionServiceOverride: SessionDeletionService?,
) : AndroidViewModel(application) {
    constructor(application: Application) : this(
        application = application,
        store = StateFileStore(application),
        vault = TokenVault(application),
        networkMonitor = AndroidNetworkRecoveryMonitor(application),
        sessionDeletionServiceOverride = null,
    )

    private val persistQueue = Channel<PersistCommand>(Channel.UNLIMITED)
    private val deletionRepository = SessionDeletionRepository(persist = ::persistAwait)
    private val _state = MutableStateFlow(AppState())
    private val _events = MutableSharedFlow<UiEvent>(extraBufferCapacity = 8)
    private val _deleteInFlight = MutableStateFlow(false)

    val state: StateFlow<AppState> = _state.asStateFlow()
    val events: SharedFlow<UiEvent> = _events.asSharedFlow()
    val deleteInFlight: StateFlow<Boolean> = _deleteInFlight.asStateFlow()

    private var api: TravelApiClient? = null
    private var connectionJob: Job? = null
    private var pendingDeleteJob: Job? = null
    private var planJob: Job? = null
    private var editJob: Job? = null
    private var liveObservationJob: Job? = null
    private var demoFailOnce = false
    private var lastBaseUrl = ""

    init {
        viewModelScope.launch {
            for (command in persistQueue) {
                runCatching {
                    when (command) {
                        is PersistCommand.Save -> store.save(command.state)
                        is PersistCommand.RotateKeyAndSave -> store.rotateKeyAndSave(command.state)
                        is PersistCommand.Reset -> {
                            store.clear()
                            vault.clear()
                            vault.save(TOKEN_DEMO, command.newDemoToken)
                            store.save(command.state)
                        }
                    }
                }.onSuccess {
                    when (command) {
                        is PersistCommand.Save -> command.completed?.complete(Unit)
                        is PersistCommand.RotateKeyAndSave -> command.completed?.complete(Unit)
                        is PersistCommand.Reset -> command.completed.complete(Unit)
                    }
                }.onFailure {
                    when (command) {
                        is PersistCommand.Save -> {
                            command.completed?.completeExceptionally(it)
                            if (command.completed == null) showStorageFailure()
                        }
                        is PersistCommand.RotateKeyAndSave -> {
                            command.completed?.completeExceptionally(it)
                            if (command.completed == null) showStorageFailure()
                        }
                        is PersistCommand.Reset -> {
                            command.completed.completeExceptionally(it)
                        }
                    }
                }
            }
        }
        networkMonitor.start {
            viewModelScope.launch {
                if (_state.value.isDeleteBlocked) retryPendingDeleteInternal()
            }
        }
        viewModelScope.launch { initialize() }
    }

    private fun showStorageFailure() {
        _state.update { state ->
            state.copy(errorBanner = "本机加密保存失败，请检查存储空间后重试。")
        }
    }

    private suspend fun initialize() {
        val loadResult = store.load()
        val corruptReason = (loadResult as? StateLoadResult.Corrupt)?.reason
        if (corruptReason != null) runCatching { vault.clear() }
        val loaded = (loadResult as? StateLoadResult.Loaded)?.state
        val base = loaded ?: AppState(baseUrl = BuildConfig.DEFAULT_BASE_URL)
        val installationId = base.identity.installationId.takeIf { isUuid(it) } ?: UUID.randomUUID().toString()
        val legacyDemoState = base.currentTrip?.demoMode == true ||
            base.identity.sessionId.startsWith("sess_demo") ||
            (base.mode == AppMode.DEMO && base.identity.sessionId.isBlank())
        val policyVersion = base.memoryConsent.policyVersion.ifBlank { "memory-policy-v1" }
        val lockedConsent = lockedMemoryConsent(policyVersion, base.memoryConsent.updatedAt)
        val liveHistory = if (legacyDemoState) {
            emptyList()
        } else {
            syncTripHistory(base.tripHistory, base.currentTrip)
        }
        val currentTrip = if (legacyDemoState) {
            null
        } else {
            base.currentTrip?.takeUnless { it.demoMode } ?: liveHistory.firstOrNull()
        }
        val identity = base.identity.copy(
            installationId = installationId,
            sessionId = if (legacyDemoState) "" else base.identity.sessionId,
            deviceId = if (legacyDemoState) "" else base.identity.deviceId,
            tokenExpiresAt = if (legacyDemoState) "" else base.identity.tokenExpiresAt,
        )
        val hydrated = base.copy(
            initialized = true,
            mode = AppMode.LIVE,
            connection = ConnectionStatus.CONNECTING,
            connectionInfo = ConnectionInfo(
                checkedAt = now(),
                message = "正在连接后端并准备旅行规划…",
            ),
            baseUrl = if (
                !BuildConfig.DEBUG &&
                base.baseUrl.trim().trimEnd('/') == LEGACY_EMULATOR_BASE_URL
            ) {
                BuildConfig.DEFAULT_BASE_URL
            } else {
                base.baseUrl.ifBlank { BuildConfig.DEFAULT_BASE_URL }
            },
            identity = identity,
            brief = if (legacyDemoState) TravelBrief() else migrateLegacyBrief(base.brief),
            liveTripId = currentTrip?.tripId,
            currentTrip = currentTrip,
            tripHistory = liveHistory,
            versions = if (legacyDemoState) emptyList() else base.versions,
            proposals = if (legacyDemoState) emptyList() else base.proposals,
            activeTask = if (legacyDemoState) null else base.activeTask,
            memories = if (legacyDemoState) emptyList() else base.memories,
            memoryConsent = lockedConsent,
            showConsentPrompt = false,
            pendingClarifications = if (!legacyDemoState && base.activeTask?.status == TaskStatus.AWAITING_INPUT) {
                base.pendingClarifications.ifEmpty { buildClarifications(base.brief) }
            } else {
                emptyList()
            },
            errorBanner = corruptReason ?: if (legacyDemoState) null else base.errorBanner,
        )
        _state.value = hydrated
        enqueuePersist()
        if (hydrated.isDeleteBlocked) {
            retryPendingDeleteInternal()
            return
        }
        launchConnection(reportErrors = false)
    }

    private suspend fun persistAwait(snapshot: AppState) {
        val completion = CompletableDeferred<Unit>()
        persistQueue.send(PersistCommand.Save(snapshot, completion))
        completion.await()
    }

    private fun launchConnection(reportErrors: Boolean) {
        connectionJob?.cancel()
        connectionJob = viewModelScope.launch {
            connectLiveInternal(reportErrors)
        }
    }

    fun updateBrief(brief: TravelBrief) = mutate { it.copy(brief = brief, errorBanner = null) }

    fun startNewTrip() {
        if (rejectIfDeleteBlocked()) return
        mutate {
            it.copy(
                brief = TravelBrief(),
                liveTripId = null,
                versions = emptyList(),
                proposals = emptyList(),
                activeTask = null,
                pendingClarifications = emptyList(),
                errorBanner = null,
                globalMessage = null,
            )
        }
    }

    fun openHistoryTrip(tripId: String) {
        if (rejectIfDeleteBlocked()) return
        val cached = state.value.tripHistory.firstOrNull { it.tripId == tripId } ?: return
        mutate {
            it.copy(
                currentTrip = cached,
                liveTripId = tripId,
                versions = emptyList(),
                proposals = emptyList(),
                activeTask = null,
                errorBanner = null,
            )
        }
        if (!apiConnected()) return
        viewModelScope.launch {
            val client = api ?: return@launch
            runCatching { loadLiveTrip(client, tripId) }.onSuccess { loaded ->
                mutate {
                    it.copy(
                        currentTrip = loaded.first,
                        versions = loaded.second,
                        liveTripId = tripId,
                        connection = ConnectionStatus.ONLINE,
                        errorBanner = null,
                    )
                }
            }
        }
    }

    fun parseNaturalLanguageBrief() {
        if (rejectIfDeleteBlocked()) return
        val current = state.value.brief
        if (current.naturalLanguage.isBlank()) {
            _state.update { it.copy(errorBanner = "先写下自然语言想法，例如“2个人去杭州玩3天，预算6000元”") }
            return
        }
        val parsed = BriefEngine.parseNaturalLanguage(current.naturalLanguage, current)
        mutate {
            it.copy(
                brief = parsed,
                errorBanner = null,
                globalMessage = if (parsed.origin.isNotBlank()) {
                    "已识别：${parsed.origin}出发 → ${parsed.destination.ifBlank { "目的地待补充" }}"
                } else {
                    "已识别目的地：${parsed.destination.ifBlank { "待补充" }}"
                },
            )
        }
    }

    fun submitPlan() {
        if (rejectIfDeleteBlocked()) return
        val validation = BriefEngine.validate(state.value.brief)
        if (!validation.isValid) {
            val first = validation.errors.values.first()
            _state.update { it.copy(errorBanner = first) }
            return
        }
        val brief = validation.normalized
        mutate { it.copy(brief = brief, errorBanner = null, globalMessage = null) }
        submitLivePlan(brief)
    }

    private fun startDemoPlan(brief: TravelBrief) {
        planJob?.cancel()
        val taskId = "task_demo_${UUID.randomUUID().toString().replace("-", "").take(10)}"
        val task = TaskSnapshot(
            taskId = taskId,
            kind = TaskKind.PLAN,
            status = TaskStatus.QUEUED,
            stages = DemoFixtures.planStages(),
            createdAt = now(),
            updatedAt = now(),
        )
        mutate {
            it.copy(
                activeTask = task,
                pendingClarifications = emptyList(),
                errorBanner = null,
            )
        }
        emit(UiEvent.Navigate(AppRoutes.PROGRESS))
        runDemoScript(
            taskId = taskId,
            brief = brief,
            steps = DemoPlanExecutor.fullSteps(),
        )
    }

    private fun createClarificationTask(questions: List<PendingClarification>) {
        planJob?.cancel()
        val taskId = "task_demo_${UUID.randomUUID().toString().replace("-", "").take(10)}"
        val task = TaskSnapshot(
            taskId = taskId,
            kind = TaskKind.PLAN,
            status = TaskStatus.QUEUED,
            stages = DemoFixtures.planStages(),
            pendingQuestion = questions.joinToString("\n") { "· ${it.prompt}" },
            pendingInterruptId = "demo_clarify",
            pendingClarifications = questions,
            createdAt = now(),
            updatedAt = now(),
        )
        mutate {
            it.copy(
                activeTask = task,
                pendingClarifications = questions,
                errorBanner = null,
            )
        }
        emit(UiEvent.Navigate(AppRoutes.PROGRESS))
        planJob = viewModelScope.launch {
            delay(280)
            applyDemoEvent(taskId, DemoScriptStep(1, "task.queued", "", "任务已进入队列"))
            delay(320)
            applyDemoEvent(taskId, DemoScriptStep(2, "node.started", "brief", "正在理解旅行简报"))
            delay(420)
            applyDemoEvent(taskId, DemoScriptStep(3, "clarify.required", "brief", questions.first().prompt))
        }
    }

    fun updateClarification(id: String, answer: String) {
        mutate { current ->
            current.copy(
                pendingClarifications = current.pendingClarifications.map {
                    if (it.id == id) it.copy(answer = answer) else it
                },
                errorBanner = null,
            )
        }
    }

    fun submitClarification() {
        if (rejectIfDeleteBlocked()) return
        val current = state.value
        val task = current.activeTask ?: return
        val answers = current.pendingClarifications.associate { it.id to it.answer.trim() }
        if (answers.values.all { it.isBlank() }) {
            _state.update { it.copy(errorBanner = "请至少补充一项关键信息") }
            return
        }
        if (current.mode == AppMode.LIVE) {
            submitLiveClarification(task, answers)
            return
        }
        val updatedBrief = BriefEngine.applyClarification(current.brief, answers)
        val validation = BriefEngine.validate(updatedBrief)
        if (!validation.isValid || validation.needsClarification) {
            val remaining = buildClarifications(updatedBrief)
            val message = validation.errors.values.firstOrNull() ?: remaining.first().prompt
            mutate {
                it.copy(
                    brief = updatedBrief,
                    pendingClarifications = remaining,
                    activeTask = task.copy(pendingQuestion = message, pendingClarifications = remaining),
                    errorBanner = message,
                )
            }
            return
        }
        val running = if (task.status == TaskStatus.AWAITING_INPUT) {
            TaskStateMachine.transition(task, TaskStatus.RUNNING, now())
        } else {
            task
        }
        mutate {
            it.copy(
                brief = validation.normalized,
                activeTask = running.copy(
                    pendingQuestion = null,
                    pendingInterruptId = null,
                    pendingClarifications = emptyList(),
                ),
                pendingClarifications = emptyList(),
                errorBanner = null,
            )
        }
        runDemoScript(
            taskId = task.taskId,
            brief = validation.normalized,
            steps = DemoPlanExecutor.clarifiedSteps(),
        )
    }

    private fun runDemoScript(
        taskId: String,
        brief: TravelBrief,
        steps: List<DemoScriptStep>,
    ) {
        planJob?.cancel()
        planJob = viewModelScope.launch {
            try {
                val initialTask = state.value.activeTask?.takeIf { it.taskId == taskId } ?: return@launch
                val outcome = DemoPlanExecutor.execute(
                    initialTask = initialTask,
                    brief = brief,
                    steps = steps,
                    failOnce = demoFailOnce,
                    now = ::now,
                    onTaskUpdate = { updated ->
                        mutate { it.copy(activeTask = updated) }
                    },
                    stepDelay = { step ->
                        delay(if (step.event == "plan.completed") 520 else 360)
                    },
                )
                if (outcome.consumedFailureInjection) demoFailOnce = false
                val plan = outcome.plan ?: return@launch
                val planVersion = outcome.version ?: return@launch
                if (!outcome.completed || outcome.task.taskId != taskId) return@launch
                mutate {
                    it.copy(
                        currentTrip = plan,
                        versions = listOf(planVersion),
                        activeTask = outcome.task.copy(
                            errorCode = null,
                            errorMessage = null,
                        ),
                        errorBanner = null,
                        globalMessage = "新行程 v${plan.currentVersion} 已确认，可离线查看",
                    )
                }
                emit(UiEvent.Toast("行程已生成并保存为 v${plan.currentVersion}"))
                if (outcome.shouldNavigateOverview) emit(UiEvent.Navigate(AppRoutes.OVERVIEW))
            } catch (_: CancellationException) {
                // Cancellation is represented explicitly in state by cancelTask().
            } catch (error: Exception) {
                updateTask(taskId) {
                    it.copy(
                        status = TaskStatus.FAILED,
                        errorCode = "DEMO_RUNTIME_ERROR",
                        errorMessage = "演示引擎意外中断，可重试",
                        updatedAt = now(),
                    )
                }
                _state.update { it.copy(errorBanner = "演示引擎意外中断，可重试") }
            }
        }
    }

    private suspend fun applyDemoEvent(taskId: String, step: DemoScriptStep) {
        val task = state.value.activeTask?.takeIf { it.taskId == taskId } ?: return
        val raw = buildString {
            appendLine("id:${step.seq}")
            appendLine("event:${step.event}")
            append("data:{\"task_id\":\"$taskId\",\"seq\":${step.seq},\"event\":\"${step.event}\",")
            append("\"node\":\"${step.node}\",\"ts\":\"${now()}\",")
            append("\"payload\":{\"message\":\"${step.message.replace("\"", "\\\"")}\"}}")
        }
        val frame = SseParser.parseFrame(raw) ?: return
        val event = SseParser.toTaskEvent(frame, fallbackSeq = task.lastEventSeq + 1) ?: return
        if (event.seq <= task.lastEventSeq) return
        val next = TaskStateMachine.applyEvent(task, event)
        mutate { it.copy(activeTask = next) }
    }

    private fun resumeDemoPlan() {
        val task = state.value.activeTask ?: return
        if (task.status == TaskStatus.AWAITING_INPUT) {
            val questions = buildClarifications(state.value.brief)
            mutate {
                it.copy(
                    activeTask = task.copy(
                        pendingClarifications = questions,
                        pendingQuestion = questions.joinToString("\n") { q -> "· ${q.prompt}" },
                    ),
                    pendingClarifications = questions,
                )
            }
            return
        }
        val clarificationUsed = task.events.any { it.event == "clarify.required" } || task.pendingInterruptId == "demo_clarify"
        runDemoScript(
            taskId = task.taskId,
            brief = state.value.brief,
            steps = if (clarificationUsed) DemoPlanExecutor.clarifiedSteps() else DemoPlanExecutor.fullSteps(),
        )
    }

    fun cancelTask() {
        if (rejectIfDeleteBlocked()) return
        val task = state.value.activeTask ?: return
        if (task.status in TaskStateMachine.terminalStatuses || task.cancellationRequested) return
        planJob?.cancel()
        if (state.value.mode == AppMode.LIVE) {
            viewModelScope.launch {
                val client = api
                if (client == null) {
                    _state.update {
                        it.copy(errorBanner = "后端未连接，取消请求尚未发送；任务不会被本地伪造成已取消。请重试连接。")
                    }
                    return@launch
                }
                try {
                    val response = client.cancelTask(task.taskId)
                    val settledStatus = when (response.status) {
                        "cancelled" -> TaskStatus.CANCELLED
                        "failed" -> TaskStatus.FAILED
                        "expired" -> TaskStatus.EXPIRED
                        else -> task.status
                    }
                    val updated = task.copy(
                        status = settledStatus,
                        cancellationRequested = true,
                        updatedAt = response.cancel_requested_at.ifBlank { now() },
                    )
                    updateTask(task.taskId) {
                        it.copy(
                            status = settledStatus,
                            cancellationRequested = true,
                            updatedAt = response.cancel_requested_at.ifBlank { now() },
                        )
                    }
                    if (updated.status in TaskStateMachine.terminalStatuses) {
                        _events.emit(UiEvent.Toast("任务已取消，终态已由后端确认"))
                    } else {
                        _events.emit(UiEvent.Toast("已请求取消，正在通过 SSE/任务快照等待终态确认"))
                        // Reconnect the observer instead of cancelling it. This keeps consuming
                        // task.cancelled and falls back to GET /tasks/{id} until terminal.
                        observeLiveTask(updated)
                    }
                } catch (error: Exception) {
                    if (liveObservationJob?.isActive != true) {
                        observeLiveTask(state.value.activeTask?.takeIf { it.taskId == task.taskId } ?: task)
                    }
                    _state.update {
                        it.copy(errorBanner = "取消请求失败：${messageFor(error)}；将继续对账任务快照，可稍后重试。")
                    }
                }
            }
            return
        }
        val cancelled = TaskStateMachine.transition(task, TaskStatus.CANCELLED, now()).copy(
            events = task.events + TaskEvent(
                seq = task.lastEventSeq + 1,
                event = "task.cancelled",
                node = task.currentNode.orEmpty(),
                timestamp = now(),
                message = "任务已由用户取消",
            ),
            lastEventSeq = task.lastEventSeq + 1,
            pendingQuestion = null,
            pendingClarifications = emptyList(),
        )
        mutate { it.copy(activeTask = cancelled, pendingClarifications = emptyList()) }
    }

    fun retryTask() {
        if (rejectIfDeleteBlocked()) return
        val task = state.value.activeTask ?: return
        if (state.value.mode == AppMode.LIVE) {
            if (!apiConnected()) {
                _state.update { it.copy(errorBanner = "后端未连接，请重试连接") }
                return
            }
            viewModelScope.launch {
                val client = api ?: return@launch
                try {
                    val accepted = client.createTripPlan(
                        brief = state.value.brief,
                        retryOfTaskId = task.taskId,
                        tripId = task.tripId.takeIf { it.isNotBlank() },
                    )
                    val next = RemoteMappers.initialTask(accepted)
                    mutate { it.copy(activeTask = next, errorBanner = null) }
                    observeLiveTask(next)
                } catch (error: Exception) {
                    _state.update { it.copy(errorBanner = messageFor(error)) }
                }
            }
            return
        }
        startDemoPlan(state.value.brief)
    }

    fun submitEditInstruction(instruction: String) {
        if (rejectIfDeleteBlocked()) return
        val text = instruction.trim()
        if (text.isBlank()) {
            _state.update { it.copy(errorBanner = "请输入要调整的内容") }
            return
        }
        val currentPlan = state.value.currentTrip ?: return
        if (state.value.mode == AppMode.LIVE) {
            submitLiveEdit(text, currentPlan)
            return
        }
        editJob?.cancel()
        val proposalId = "prop_demo_${UUID.randomUUID().toString().replace("-", "").take(10)}"
        val taskId = "task_edit_${UUID.randomUUID().toString().replace("-", "").take(8)}"
        val generating = ChangeProposal(
            proposalId = proposalId,
            taskId = taskId,
            tripId = currentPlan.tripId,
            baseVersion = currentPlan.currentVersion,
            instruction = text,
            status = ProposalStatus.GENERATING,
            createdAt = now(),
        )
        mutate {
            it.copy(
                proposals = it.proposals.filterNot { p -> p.tripId == currentPlan.tripId && p.status in setOf(ProposalStatus.GENERATING, ProposalStatus.READY) } + generating,
                errorBanner = null,
            )
        }
        emit(UiEvent.Navigate(AppRoutes.EDIT))
        editJob = viewModelScope.launch {
            try {
                delay(680)
                val ready = EditEngine.propose(
                    current = currentPlan,
                    instruction = text,
                    now = now(),
                    proposalId = proposalId,
                    taskId = taskId,
                )
                mutate { it.copy(proposals = it.proposals.map { p -> if (p.proposalId == proposalId) ready else p }) }
                if (ready.status == ProposalStatus.READY) emit(UiEvent.Toast("调整提案已生成，尚未修改当前版本"))
            } catch (_: CancellationException) {
                // New proposal supersedes this generation.
            } catch (error: Exception) {
                mutate {
                    it.copy(
                        proposals = it.proposals.map { p ->
                            if (p.proposalId == proposalId) {
                                p.copy(
                                    status = ProposalStatus.FAILED,
                                    errorMessage = "提案生成失败，可重新尝试",
                                )
                            } else p
                        },
                        errorBanner = "提案生成失败，可重新尝试",
                    )
                }
            }
        }
    }

    fun confirmProposal(proposalId: String) {
        if (rejectIfDeleteBlocked()) return
        val current = state.value
        val proposal = current.proposals.firstOrNull { it.proposalId == proposalId } ?: return
        val plan = current.currentTrip ?: return
        if (current.mode == AppMode.LIVE) {
            confirmLiveProposal(proposal, plan)
            return
        }
        when (val result = EditEngine.confirm(proposal, plan, current.versions, now())) {
            is ConfirmOutcome.Success -> {
                mutate {
                    it.copy(
                        currentTrip = result.plan,
                        versions = result.versions,
                        proposals = it.proposals.map { p -> if (p.proposalId == proposalId) result.proposal else p },
                        errorBanner = null,
                        globalMessage = "调整已确认并提交为 v${result.plan.currentVersion}；旧版本仍可恢复",
                    )
                }
                emit(UiEvent.Toast("已确认，当前版本更新为 v${result.plan.currentVersion}"))
                emit(UiEvent.Navigate(AppRoutes.OVERVIEW))
            }
            is ConfirmOutcome.Conflict -> {
                mutate {
                    it.copy(
                        proposals = it.proposals.map { p -> if (p.proposalId == proposalId) result.proposal else p },
                        errorBanner = "${result.message} 当前版本仍为 v${result.latestPlan.currentVersion}，可基于最新版本重新生成提案。",
                    )
                }
            }
            is ConfirmOutcome.Failure -> _state.update { it.copy(errorBanner = result.message) }
        }
    }

    fun rejectProposal(proposalId: String) {
        if (rejectIfDeleteBlocked()) return
        val current = state.value
        val proposal = current.proposals.firstOrNull { it.proposalId == proposalId } ?: return
        if (current.mode == AppMode.LIVE) {
            rejectLiveProposal(proposal)
            return
        }
        val rejected = EditEngine.reject(proposal)
        mutate {
            it.copy(
                proposals = it.proposals.map { p -> if (p.proposalId == proposalId) rejected else p },
                errorBanner = null,
                globalMessage = "已拒绝调整，当前行程保持不变",
            )
        }
        emit(UiEvent.Navigate(AppRoutes.OVERVIEW))
    }

    fun rebaseProposal(proposalId: String) {
        if (rejectIfDeleteBlocked()) return
        val current = state.value
        val proposal = current.proposals.firstOrNull { it.proposalId == proposalId } ?: return
        if (current.mode == AppMode.LIVE) {
            submitEditInstruction(proposal.instruction)
            return
        }
        val plan = current.currentTrip ?: return
        val rebased = EditEngine.rebase(proposal, plan, now())
        mutate {
            it.copy(
                proposals = it.proposals.map { p -> if (p.proposalId == proposalId) p.copy(status = ProposalStatus.SUPERSEDED) else p } + rebased,
                errorBanner = null,
                globalMessage = "已基于最新 v${plan.currentVersion} 重新生成提案",
            )
        }
    }

    fun restoreVersion(version: Int) {
        if (rejectIfDeleteBlocked()) return
        val current = state.value
        if (current.mode == AppMode.LIVE) {
            restoreLiveVersion(version)
            return
        }
        val target = current.versions.firstOrNull { it.version == version } ?: return
        val plan = current.currentTrip ?: return
        when (val result = EditEngine.restore(target, plan, current.versions, now())) {
            is ConfirmOutcome.Success -> {
                mutate {
                    it.copy(
                        currentTrip = result.plan,
                        versions = result.versions,
                        errorBanner = null,
                        globalMessage = "已把 v$version 的内容恢复为新版本 v${result.plan.currentVersion}，历史版本未删除",
                    )
                }
                emit(UiEvent.Toast("已恢复为 v${result.plan.currentVersion}（原 v$version 内容）"))
                emit(UiEvent.Navigate(AppRoutes.OVERVIEW))
            }
            is ConfirmOutcome.Failure -> _state.update { it.copy(errorBanner = result.message) }
            else -> Unit
        }
    }

    fun simulateConcurrentVersion() {
        if (rejectIfDeleteBlocked()) return
        val current = state.value
        if (current.mode != AppMode.DEMO) return
        val plan = current.currentTrip ?: return
        val activeProposal = current.proposals.lastOrNull { it.status == ProposalStatus.READY } ?: return
        val nextVersion = plan.currentVersion + 1
        val concurrent = plan.copy(
            currentVersion = nextVersion,
            updatedAt = now(),
            summary = "${plan.summary} 另一设备刚刚更新了行程。",
        )
        val version = PlanVersion(
            version = nextVersion,
            createdAt = now(),
            source = "concurrent_demo_update",
            snapshot = concurrent,
            summary = "演示并发更新",
        )
        mutate {
            it.copy(
                currentTrip = concurrent,
                versions = it.versions + version,
                globalMessage = "已模拟另一设备更新到 v$nextVersion；原提案仍基于 v${activeProposal.baseVersion}，确认时会检测冲突",
            )
        }
    }

    @Suppress("UNUSED_PARAMETER")
    fun setMemoryConsent(granted: Boolean) {
        if (rejectIfDeleteBlocked()) return
        mutate {
            it.copy(
                memoryConsent = lockedMemoryConsent(
                    it.memoryConsent.policyVersion,
                    now(),
                ),
                showConsentPrompt = false,
                errorBanner = null,
            )
        }
        setLiveMemoryConsent(true)
    }

    fun addMemory(draft: MemoryDraft) {
        if (rejectIfDeleteBlocked()) return
        val current = state.value
        if (!current.memoryConsent.granted) {
            _state.update { it.copy(errorBanner = "请先明确开启长期记忆授权") }
            return
        }
        if (current.mode == AppMode.LIVE) {
            viewModelScope.launch {
                val client = api ?: return@launch
                try {
                    val remote = client.createMemory(draft)
                    val mapped = RemoteMappers.memory(remote, true)
                    mutate { it.copy(memories = it.memories + mapped, errorBanner = null) }
                    _events.emit(UiEvent.Toast("记忆已保存"))
                } catch (error: Exception) {
                    _state.update { it.copy(errorBanner = messageFor(error)) }
                }
            }
            return
        }
        runCatching { MemoryManager.create(current.memories, current.memoryConsent, draft, now()) }
            .onSuccess { result ->
                mutate {
                    it.copy(
                        memories = result.memories,
                        errorBanner = null,
                        globalMessage = "已新增一条长期记忆，来源标记为“用户手动添加”",
                    )
                }
            }
            .onFailure { error -> _state.update { it.copy(errorBanner = error.message ?: "保存失败") } }
    }

    fun editMemory(item: MemoryItem, title: String, content: String) {
        if (rejectIfDeleteBlocked()) return
        val current = state.value
        if (current.mode == AppMode.LIVE) {
            viewModelScope.launch {
                val client = api ?: return@launch
                try {
                    val updated = client.patchMemory(
                        id = item.id,
                        draft = MemoryDraft(item.kind, title, content, item.confidence),
                        revision = item.revision,
                    )
                    val mapped = RemoteMappers.memory(updated, true)
                    mutate { state ->
                        state.copy(
                            memories = state.memories.map { if (it.id == item.id) mapped else it },
                            errorBanner = null,
                        )
                    }
                } catch (error: Exception) {
                    _state.update { it.copy(errorBanner = messageFor(error)) }
                }
            }
            return
        }
        runCatching { MemoryManager.edit(current.memories, item.id, title, content, item.revision, now()) }
            .onSuccess { result ->
                mutate {
                    it.copy(
                        memories = result.memories,
                        errorBanner = null,
                        globalMessage = "记忆已更新为 revision ${result.changed?.revision}",
                    )
                }
            }
            .onFailure { error -> _state.update { it.copy(errorBanner = error.message ?: "更新失败") } }
    }

    fun deleteMemory(id: String) {
        if (rejectIfDeleteBlocked()) return
        val current = state.value
        if (current.mode == AppMode.LIVE) {
            viewModelScope.launch {
                val client = api ?: return@launch
                try {
                    client.deleteMemory(id)
                    mutate(persist = false) {
                        it.copy(
                            memories = it.memories.filterNot { memory -> memory.id == id },
                            memorySearch = it.memorySearch.copy(results = it.memorySearch.results.filterNot { hit -> hit.id == id }),
                            errorBanner = null,
                        )
                    }
                    enqueueRotate()
                } catch (error: Exception) {
                    _state.update { it.copy(errorBanner = messageFor(error)) }
                }
            }
            return
        }
        val result = MemoryManager.delete(current.memories, id)
        mutate(persist = false) {
            it.copy(
                memories = result.memories,
                memorySearch = it.memorySearch.copy(results = it.memorySearch.results.filterNot { hit -> hit.id == id }),
                globalMessage = "该记忆已从本机及检索结果中删除",
                errorBanner = null,
            )
        }
        enqueueRotate()
    }

    fun clearMemories() {
        if (rejectIfDeleteBlocked()) return
        val current = state.value
        if (current.mode == AppMode.LIVE) {
            viewModelScope.launch {
                val client = api ?: return@launch
                try {
                    client.clearMemories()
                    mutate(persist = false) {
                        it.copy(
                            memories = emptyList(),
                            memorySearch = MemorySearchState(),
                            errorBanner = null,
                            globalMessage = "长期记忆已全部清除",
                        )
                    }
                    enqueueRotate()
                } catch (error: Exception) {
                    _state.update { it.copy(errorBanner = messageFor(error)) }
                }
            }
            return
        }
        val result = MemoryManager.clear(current.memories, current.memoryConsent)
        mutate(persist = false) {
            it.copy(
                memories = result.memories,
                memorySearch = MemorySearchState(),
                errorBanner = null,
                globalMessage = "长时记忆已全部清除，无法恢复",
            )
        }
        enqueueRotate()
    }

    fun searchMemories(query: String) {
        if (rejectIfDeleteBlocked()) return
        val current = state.value
        if (query.isBlank()) {
            _state.update { it.copy(memorySearch = MemorySearchState()) }
            return
        }
        if (!current.memoryConsent.granted) {
            _state.update {
                it.copy(
                    memorySearch = MemorySearchState(
                        query = query,
                        searched = true,
                        warning = "长期记忆未授权，本次仅使用当前会话信息",
                    ),
                )
            }
            return
        }
        _state.update { it.copy(memorySearch = MemorySearchState(query = query, loading = true)) }
        if (current.mode == AppMode.LIVE) {
            viewModelScope.launch {
                val client = api
                try {
                    if (client == null || !apiConnected()) error("后端未连接")
                    val response = client.listMemories()
                    val latestConsent = response.consent.toDomain()
                    val remoteMemories = response.memories.map {
                        RemoteMappers.memory(it, latestConsent.granted)
                    }
                    val results = MemoryManager.search(remoteMemories, latestConsent, query)
                    mutate {
                        it.copy(
                            memories = remoteMemories,
                            memoryConsent = latestConsent,
                            memorySearch = MemorySearchState(
                                query = query,
                                searched = true,
                                results = if (latestConsent.granted) results else emptyList(),
                                warning = if (latestConsent.granted) null else "服务端授权已撤回，本次未检索任何记忆内容",
                            ),
                        )
                    }
                } catch (_: Exception) {
                    val local = MemoryManager.search(current.memories, current.memoryConsent, query)
                    _state.update {
                        it.copy(
                            memorySearch = MemorySearchState(
                                query = query,
                                searched = true,
                                results = local,
                                warning = "服务端列表暂不可用，已仅对本机已授权记忆过滤",
                            ),
                        )
                    }
                }
            }
            return
        }
        viewModelScope.launch {
            delay(180)
            val results = MemoryManager.search(current.memories, current.memoryConsent, query)
            mutate {
                it.copy(memorySearch = MemorySearchState(query = query, searched = true, results = results))
            }
        }
    }

    @Suppress("UNUSED_PARAMETER")
    fun switchMode(mode: AppMode) {
        if (rejectIfDeleteBlocked()) return
        mutate {
            it.copy(
                mode = AppMode.LIVE,
                connection = ConnectionStatus.CONNECTING,
                connectionInfo = ConnectionInfo(checkedAt = now(), message = "正在连接后端并创建匿名会话…"),
                errorBanner = null,
            )
        }
        launchConnection(reportErrors = true)
    }

    fun updateBaseUrl(raw: String): Boolean {
        if (rejectIfDeleteBlocked()) return false
        return try {
            val normalized = TravelApiClient.normalizeBaseUrl(raw)
            mutate {
                it.copy(
                    baseUrl = normalized,
                    connectionInfo = it.connectionInfo.copy(
                        message = if (it.mode == AppMode.LIVE) "地址已更新，请测试连接" else "地址将在切换到后端模式时生效",
                    ),
                )
            }
            true
        } catch (error: Exception) {
            _state.update { it.copy(errorBanner = error.message ?: "后端地址格式不正确") }
            false
        }
    }

    fun retryConnection() {
        if (state.value.isDeleteBlocked) {
            retryPendingDelete()
            return
        }
        if (state.value.mode != AppMode.LIVE) {
            switchMode(AppMode.LIVE)
        } else {
            _state.update {
                it.copy(
                    connection = ConnectionStatus.CONNECTING,
                    connectionInfo = ConnectionInfo(checkedAt = now(), message = "正在重新连接后端…"),
                    errorBanner = null,
                )
            }
            launchConnection(reportErrors = true)
        }
    }

    fun armDemoFailure() {
        if (rejectIfDeleteBlocked()) return
        demoFailOnce = true
        _state.update {
            it.copy(globalMessage = "故障演练已就绪：下一次演示规划会在约束校验阶段失败，可验证重试恢复")
        }
    }

    fun clearAndResetIdentity() {
        if (state.value.isDeleteBlocked) {
            retryPendingDelete()
            return
        }
        val current = state.value
        val hasLiveSession = current.identity.sessionId.startsWith("sess_") &&
            !current.identity.sessionId.startsWith("sess_demo_")
        if (hasLiveSession) {
            if (pendingDeleteJob?.isActive == true) return
            pauseOrdinaryWork()
            _deleteInFlight.value = true
            pendingDeleteJob = viewModelScope.launch {
                try {
                    val prepared = deletionRepository.prepare(current).getOrElse {
                        _state.update {
                            it.copy(errorBanner = "无法安全记录待清除状态，尚未发送服务端清除请求；本机数据保持不变。")
                        }
                        return@launch
                    }
                    _state.value = prepared
                    executePreparedDeletion(prepared)
                } finally {
                    _deleteInFlight.value = false
                }
            }
            return
        }
        if (pendingDeleteJob?.isActive == true) return
        pauseOrdinaryWork()
        _deleteInFlight.value = true
        pendingDeleteJob = viewModelScope.launch {
            try {
                val fresh = freshStateAfterDelete(current)
                val newToken = "demo_atk_${UUID.randomUUID()}"
                val reset = runCatching { resetEncryptedStorage(fresh, newToken) }
                if (reset.isFailure) {
                    _state.update {
                        it.copy(errorBanner = "清除或重建加密状态失败，旧本地数据保持不变，请检查存储空间后重试。")
                    }
                    return@launch
                }
                api = null
                lastBaseUrl = ""
                _state.value = fresh
                _events.emit(UiEvent.Toast("旧身份与本地数据已清除，已生成新的匿名身份"))
                _events.emit(UiEvent.Navigate(AppRoutes.HOME))
            } finally {
                _deleteInFlight.value = false
            }
        }
    }

    fun retryPendingDelete() {
        if (!state.value.isDeleteBlocked || pendingDeleteJob?.isActive == true || _deleteInFlight.value) return
        pendingDeleteJob = viewModelScope.launch {
            retryPendingDeleteInternal()
        }
    }

    private suspend fun retryPendingDeleteInternal() {
        if (!state.value.isDeleteBlocked || _deleteInFlight.value) return
        val current = state.value
        pauseOrdinaryWork()
        _deleteInFlight.value = true
        try {
            executePreparedDeletion(current)
        } finally {
            _deleteInFlight.value = false
        }
    }

    private fun pauseOrdinaryWork() {
        connectionJob?.cancel()
        planJob?.cancel()
        editJob?.cancel()
        liveObservationJob?.cancel()
    }

    private suspend fun executePreparedDeletion(current: AppState) {
        pauseOrdinaryWork()
        val service = pendingDeleteService()
        if (service == null) {
            recordMissingDeleteCredential(current)
            return
        }
        var fresh: AppState? = null
        val outcome = deletionRepository.retry(
            state = current,
            service = service,
            onConfirmed = {
                val reset = freshStateAfterDelete(current)
                resetEncryptedStorage(reset, "demo_atk_${UUID.randomUUID()}")
                fresh = reset
            },
        )
        when (outcome) {
            is SessionDeletionAttempt.Confirmed -> {
                val next = fresh ?: return
                api = null
                lastBaseUrl = ""
                _state.value = next
                _events.emit(UiEvent.Toast("服务端与本机数据已清除，已生成新的匿名身份"))
                _events.emit(UiEvent.Navigate(AppRoutes.HOME))
            }
            is SessionDeletionAttempt.Pending -> {
                _state.value = outcome.state
                if (!outcome.persisted) {
                    _state.update {
                        it.copy(
                            errorBanner = "待清除记录未能重新加密落盘，请保持应用开启并检查存储空间。",
                        )
                    }
                }
            }
        }
    }

    private fun pendingDeleteService(): SessionDeletionService? {
        sessionDeletionServiceOverride?.let { return it }
        val current = state.value
        val token = vault.read(TOKEN_ACCESS)?.takeIf { it.isNotBlank() }
        val credential = vault.read(TOKEN_DEVICE_CREDENTIAL)
        val existing = api
        if (existing != null && lastBaseUrl == current.baseUrl) {
            if (!existing.hasCredentials() && token != null) {
                existing.setCredentials(token, credential)
            }
            return existing.takeIf { it.hasCredentials() }
        }
        if (token == null) return null
        return TravelApiClient(
            current.baseUrl,
            BuildConfig.VERSION_NAME,
            BuildConfig.VERSION_CODE,
        ).also {
            it.setCredentials(token, credential)
            api = it
            lastBaseUrl = current.baseUrl
        }
    }

    private suspend fun recordMissingDeleteCredential(current: AppState) {
        val pending = current.pendingDelete ?: return
        val next = current.copy(
            connection = ConnectionStatus.OFFLINE,
            pendingDelete = pending.copy(
                lastErrorCode = "LOCAL_CREDENTIAL_UNAVAILABLE",
                lastErrorMessage = "本机匿名凭据密文不可读取，无法向服务端确认清除；本机数据继续保留且不会发起旧会话请求。",
            ),
        )
        val persisted = runCatching { persistAwait(next) }.isSuccess
        _state.value = if (persisted) {
            next
        } else {
            next.copy(errorBanner = "待清除记录未能重新加密落盘，请保持应用开启并检查存储空间。")
        }
    }

    private fun freshStateAfterDelete(current: AppState): AppState {
        val installationId = UUID.randomUUID().toString()
        return DemoFixtures.initialState().copy(
            identity = com.tripassistant.app.domain.model.AnonymousIdentity(
                installationId = installationId,
                sessionId = "",
                deviceId = "",
                tokenExpiresAt = "",
            ),
            baseUrl = current.baseUrl,
            initialized = true,
            pendingDelete = null,
            mode = AppMode.LIVE,
            connection = ConnectionStatus.CONNECTING,
            memoryConsent = lockedMemoryConsent(current.memoryConsent.policyVersion, now()),
            showConsentPrompt = false,
        )
    }

    private suspend fun resetEncryptedStorage(fresh: AppState, newDemoToken: String) {
        val completion = CompletableDeferred<Unit>()
        persistQueue.send(PersistCommand.Reset(fresh, newDemoToken, completion))
        completion.await()
    }

    fun clearBanner() = _state.update { it.copy(errorBanner = null) }
    fun clearMessage() = _state.update { it.copy(globalMessage = null) }

    private fun updateTask(taskId: String, transform: (TaskSnapshot) -> TaskSnapshot) {
        mutate { current ->
            val task = current.activeTask?.takeIf { it.taskId == taskId } ?: return@mutate current
            current.copy(activeTask = transform(task))
        }
    }

    private fun mutate(persist: Boolean = true, transform: (AppState) -> AppState): AppState {
        if (_state.value.isDeleteBlocked) return _state.value
        val next = _state.updateAndGetCompat { current ->
            val transformed = transform(current)
            transformed.copy(
                mode = AppMode.LIVE,
                showConsentPrompt = false,
                tripHistory = syncTripHistory(transformed.tripHistory, transformed.currentTrip),
            )
        }
        if (persist) enqueuePersist(next)
        return next
    }

    private fun MutableStateFlow<AppState>.updateAndGetCompat(transform: (AppState) -> AppState): AppState {
        while (true) {
            val current = value
            val next = transform(current)
            if (compareAndSet(current, next)) return next
        }
    }

    private fun enqueuePersist(snapshot: AppState = _state.value) {
        persistQueue.trySend(PersistCommand.Save(snapshot))
    }

    private fun enqueueRotate(snapshot: AppState = _state.value) {
        persistQueue.trySend(PersistCommand.RotateKeyAndSave(snapshot))
    }

    private fun emit(event: UiEvent) {
        _events.tryEmit(event)
    }

    private fun updateProgress(task: TaskSnapshot): AppState {
        if (_state.value.isDeleteBlocked) return _state.value
        return _state.updateAndGetCompat {
            it.copy(activeTask = task)
        }.also { enqueuePersist(it) }
    }

    private fun rejectIfDeleteBlocked(): Boolean = _state.value.isDeleteBlocked

    // Live API implementation is below to keep all UDF transitions on one state owner.
    private suspend fun connectLiveInternal(reportErrors: Boolean) {
        if (state.value.isDeleteBlocked) return
        val startedAt = System.currentTimeMillis()
        val rawBase = state.value.baseUrl
        try {
            val client = if (api == null || rawBase != lastBaseUrl) {
                TravelApiClient(rawBase, BuildConfig.VERSION_NAME, BuildConfig.VERSION_CODE)
            } else {
                api ?: TravelApiClient(rawBase, BuildConfig.VERSION_NAME, BuildConfig.VERSION_CODE)
            }
            api = client
            lastBaseUrl = rawBase
            val health = client.health()
            if (state.value.isDeleteBlocked) return
            val installationId = state.value.identity.installationId
            val existingCredential = vault.read(TOKEN_DEVICE_CREDENTIAL)
            val auth = try {
                client.bootstrapAnonymous(installationId, existingCredential)
            } catch (error: ApiException) {
                if (error.httpStatus == 401 && existingCredential != null) {
                    client.bootstrapAnonymous(installationId, null)
                } else {
                    throw error
                }
            }
            if (state.value.isDeleteBlocked) return
            storeAuth(auth)
            val optionalWarnings = mutableListOf<String>()
            var consent = auth.consent.toDomain()
            if (!consent.granted) {
                runCatching {
                    client.updateMemoryConsent(
                        granted = true,
                        policyVersion = consent.policyVersion.ifBlank { "memory-policy-v1" },
                    )
                }.onSuccess { updated ->
                    consent = updated.toDomain()
                }.onFailure {
                    optionalWarnings += "自动开启旅行记忆将在下次连接重试"
                }
            }
            val lockedConsent = lockedMemoryConsent(
                consent.policyVersion,
                consent.updatedAt,
            )
            var memoryItems = state.value.memories
            runCatching { client.listMemories() }
                .onSuccess { result ->
                    memoryItems = result.memories.map { RemoteMappers.memory(it, true) }
                }
                .onFailure { optionalWarnings += "记忆列表暂未同步" }
            val trip = state.value.liveTripId?.takeIf { it.isNotBlank() }?.let { tripId ->
                runCatching { loadLiveTrip(client, tripId) }.getOrNull()
            }
            val elapsed = System.currentTimeMillis() - startedAt
            mutate {
                it.copy(
                    connection = ConnectionStatus.ONLINE,
                    connectionInfo = ConnectionInfo(
                        checkedAt = now(),
                        message = buildString {
                            append("后端在线 · ${health.service.ifBlank { "travel-assistant-api" }} v${health.version.ifBlank { "1.0.0" }}")
                            if (optionalWarnings.isNotEmpty()) append(" · ${optionalWarnings.joinToString("、")}")
                        },
                        latencyMs = elapsed,
                    ),
                    identity = it.identity.copy(
                        sessionId = auth.sessionId,
                        deviceId = auth.deviceScopeId,
                        tokenExpiresAt = auth.expiresAt,
                    ),
                    memoryConsent = lockedConsent,
                    memories = memoryItems,
                    memorySearch = MemorySearchState(),
                    currentTrip = trip?.first ?: it.currentTrip,
                    versions = trip?.second ?: it.versions,
                    showConsentPrompt = false,
                    errorBanner = null,
                    globalMessage = optionalWarnings.takeIf { it.isNotEmpty() }?.joinToString("；"),
                )
            }
            if (reportErrors) emit(UiEvent.Toast("后端连接成功，匿名会话已建立"))
        } catch (error: CancellationException) {
            throw error
        } catch (error: Exception) {
            mutate {
                it.copy(
                    connection = ConnectionStatus.OFFLINE,
                    connectionInfo = ConnectionInfo(
                        checkedAt = now(),
                        message = "连接失败：${messageFor(error)}",
                    ),
                    errorBanner = if (reportErrors || it.mode == AppMode.LIVE) {
                        "无法连接后端：${messageFor(error)}。请检查网络后重试。"
                    } else {
                        it.errorBanner
                    },
                )
            }
        }
    }

    private fun storeAuth(auth: AuthSessionResult) {
        vault.save(TOKEN_ACCESS, auth.accessToken)
        vault.save(TOKEN_DEVICE_CREDENTIAL, auth.deviceCredential)
    }

    private fun apiConnected(): Boolean = api?.hasCredentials() == true && state.value.connection == ConnectionStatus.ONLINE

    private fun submitLivePlan(brief: TravelBrief) {
        viewModelScope.launch {
            if (!apiConnected()) {
                connectLiveInternal(reportErrors = false)
                if (!apiConnected()) {
                    _state.update { it.copy(errorBanner = "后端未连接，规划尚未提交，请重试连接。") }
                    return@launch
                }
            }
            val client = api ?: return@launch
            try {
                val accepted = client.createTripPlan(brief)
                val task = RemoteMappers.initialTask(accepted)
                mutate {
                    it.copy(
                        activeTask = task,
                        liveTripId = accepted.trip_id,
                        pendingClarifications = emptyList(),
                        errorBanner = null,
                    )
                }
                emit(UiEvent.Navigate(AppRoutes.PROGRESS))
                observeLiveTask(task)
            } catch (error: Exception) {
                _state.update { it.copy(errorBanner = "提交失败：${messageFor(error)}") }
            }
        }
    }

    private suspend fun observeLiveTask(initial: TaskSnapshot) {
        liveObservationJob?.cancel()
        liveObservationJob = viewModelScope.launch {
            var task = initial
            val accumulator = SseEventAccumulator(initial.lastEventSeq)
            var attempts = 0
            while (TaskRecoveryPolicy.shouldContinueObserving(task)) {
                val attemptLimit = if (task.cancellationRequested) 20 else 7
                if (attempts >= attemptLimit) break
                attempts++
                val streamError = try {
                    withTimeoutOrNull(7_000) {
                        api?.streamTaskEvents(task.taskId, accumulator.lastEventId.takeIf { it > 0 }) { raw ->
                            val frame = SseParser.parseFrame(raw)
                            val events = frame?.let(accumulator::acceptMany).orEmpty()
                            events.forEach { event ->
                                val latest = state.value.activeTask?.takeIf { it.taskId == task.taskId } ?: task
                                task = TaskStateMachine.applyEvent(latest, event)
                                updateProgress(task)
                            }
                        }
                    }
                    null
                } catch (error: Exception) {
                    if (error is CancellationException) throw error
                    error
                }
                if (task.status == TaskStatus.AWAITING_INPUT) {
                    val pendingSnapshot = runCatching {
                        api?.getTask(task.taskId)?.let(RemoteMappers::task)
                    }.getOrNull()
                    if (pendingSnapshot != null) {
                        task = mergeSnapshot(task, pendingSnapshot)
                        updateProgress(task)
                    }
                }
                if (!TaskRecoveryPolicy.shouldContinueObserving(task)) break
                val polled = runCatching { api?.getTask(task.taskId)?.let(RemoteMappers::task) }.getOrNull()
                if (polled != null) {
                    task = mergeSnapshot(task, polled)
                    updateProgress(task)
                }
                if (!TaskRecoveryPolicy.shouldContinueObserving(task)) break
                if (streamError != null) {
                    mutate {
                        it.copy(
                            connectionInfo = it.connectionInfo.copy(
                                message = "SSE 断开，已切换为任务快照轮询恢复（第 ${attempts.coerceAtMost(7)} 次）",
                            ),
                        )
                    }
                }
                delay((350L * attempts).coerceAtMost(1_800L))
            }
            val finalTask = state.value.activeTask ?: task
            when (finalTask.status) {
                TaskStatus.AWAITING_INPUT -> {
                    val clarifications = finalTask.pendingClarifications
                    mutate {
                        it.copy(
                            pendingClarifications = clarifications,
                            errorBanner = null,
                        )
                    }
                }
                TaskStatus.SUCCEEDED -> {
                    mutate { it.copy(errorBanner = null, globalMessage = "后端任务已完成，正在读取已提交快照…") }
                    if (finalTask.kind == TaskKind.EDIT_PROPOSAL) {
                        loadLiveProposalAfterTask(finalTask)
                    } else {
                        val client = api
                        try {
                            if (client == null) error("未连接后端")
                            val result = loadLiveTrip(client, finalTask.tripId)
                            mutate {
                                it.copy(
                                    currentTrip = result.first,
                                    versions = result.second,
                                    liveTripId = finalTask.tripId,
                                    errorBanner = null,
                                    globalMessage = "已读取后端提交的 v${result.first.currentVersion}，可离线查看",
                                )
                            }
                            emit(UiEvent.Navigate(AppRoutes.OVERVIEW))
                        } catch (error: Exception) {
                            _state.update {
                                it.copy(errorBanner = "任务已完成，但读取旅行快照失败：${messageFor(error)}。请重试连接。")
                            }
                        }
                    }
                }
                TaskStatus.FAILED -> _state.update {
                    it.copy(errorBanner = finalTask.errorMessage ?: "任务失败，可重试。当前已确认版本未被覆盖。")
                }
                TaskStatus.CANCELLED -> _state.update { it.copy(globalMessage = "任务已取消，当前版本未被覆盖") }
                TaskStatus.EXPIRED -> _state.update { it.copy(errorBanner = "任务已过期，可重新提交。当前版本未被覆盖。") }
                else -> if (attempts >= (if (finalTask.cancellationRequested) 20 else 7)) {
                    _state.update {
                        it.copy(
                            errorBanner = if (finalTask.cancellationRequested) {
                                "取消请求已发送，但尚未取得后端终态；可重试连接继续对账。"
                            } else {
                                "SSE 与轮询恢复均未取得终态，可手动重试或查看任务。"
                            },
                        )
                    }
                }
            }
        }
    }

    private fun mergeSnapshot(local: TaskSnapshot, polled: TaskSnapshot): TaskSnapshot =
        TaskRecoveryPolicy.reconcile(local, polled)

    private var pendingClarificationTask: TaskSnapshot? = null

    private fun submitLiveClarification(task: TaskSnapshot, answers: Map<String, String>) {
        viewModelScope.launch {
            val client = api ?: return@launch
            val interruptId = task.pendingInterruptId ?: run {
                _state.update { it.copy(errorBanner = "缺少后端澄清会话标识，请重试任务") }
                return@launch
            }
            try {
                val dto = client.clarify(task.taskId, interruptId, answers)
                val updated = RemoteMappers.task(dto)
                mutate {
                    it.copy(
                        activeTask = updated,
                        pendingClarifications = emptyList(),
                        errorBanner = null,
                    )
                }
                observeLiveTask(updated)
            } catch (error: Exception) {
                _state.update { it.copy(errorBanner = "提交澄清失败：${messageFor(error)}") }
            }
        }
    }

    private fun submitLiveEdit(instruction: String, currentPlan: com.tripassistant.app.domain.model.TripPlan) {
        viewModelScope.launch {
            val client = api
            if (!apiConnected() || client == null) {
                _state.update { it.copy(errorBanner = "后端未连接，无法生成调整提案；当前版本保持不变") }
                return@launch
            }
            try {
                val accepted = client.createEditProposal(currentPlan.tripId, currentPlan.currentVersion, instruction)
                val proposalId = accepted.proposal_id ?: error("后端未返回 proposal_id")
                val generating = ChangeProposal(
                    proposalId = proposalId,
                    taskId = accepted.task_id,
                    tripId = currentPlan.tripId,
                    baseVersion = currentPlan.currentVersion,
                    instruction = instruction,
                    status = ProposalStatus.GENERATING,
                    createdAt = accepted.created_at,
                )
                val task = RemoteMappers.initialTask(accepted)
                mutate {
                    it.copy(
                        activeTask = task,
                        proposals = it.proposals.filterNot { p -> p.tripId == currentPlan.tripId && p.status in setOf(ProposalStatus.READY, ProposalStatus.GENERATING) } + generating,
                        errorBanner = null,
                    )
                }
                emit(UiEvent.Navigate(AppRoutes.EDIT))
                observeLiveTask(task)
            } catch (error: Exception) {
                _state.update { it.copy(errorBanner = "创建提案失败：${messageFor(error)}") }
            }
        }
    }

    private suspend fun loadLiveProposalAfterTask(task: TaskSnapshot) {
        val proposalId = task.proposalId ?: run {
            _state.update { it.copy(errorBanner = "任务已完成但缺少提案 ID") }
            return
        }
        try {
            val client = api ?: error("未连接后端")
            val dto = client.getEditProposal(task.tripId, proposalId)
            val current = state.value.currentTrip ?: error("缺少当前行程")
            val mapped = RemoteMappers.proposal(dto, null, current)
            mutate {
                it.copy(
                    proposals = it.proposals.map { p -> if (p.proposalId == proposalId) mapped else p } +
                        if (it.proposals.none { p -> p.proposalId == proposalId }) listOf(mapped) else emptyList(),
                    errorBanner = if (mapped.status == ProposalStatus.FAILED) mapped.errorMessage else null,
                )
            }
        } catch (error: Exception) {
            _state.update { it.copy(errorBanner = "读取调整提案失败：${messageFor(error)}") }
        }
    }

    private fun confirmLiveProposal(proposal: ChangeProposal, plan: com.tripassistant.app.domain.model.TripPlan) {
        viewModelScope.launch {
            val client = api ?: return@launch
            try {
                val result = client.confirmProposal(plan.tripId, proposal.proposalId, plan.currentVersion)
                val translated = RemoteMappers.tripPlan(result.trip, plan) ?: plan
                val versions = runCatching { loadLiveVersions(client, plan.tripId, translated) }.getOrDefault(state.value.versions)
                mutate {
                    it.copy(
                        currentTrip = translated,
                        versions = versions,
                        proposals = it.proposals.map { p ->
                            if (p.proposalId == proposal.proposalId) p.copy(status = ProposalStatus.CONFIRMED) else p
                        },
                        errorBanner = null,
                        globalMessage = "后端已原子提交 v${result.committed_version}；旧版本仍可恢复",
                    )
                }
                emit(UiEvent.Navigate(AppRoutes.OVERVIEW))
            } catch (error: ApiException) {
                if (error.httpStatus == 412 || error.code == "PLAN_VERSION_CONFLICT") {
                    val latest = runCatching { loadLiveTrip(client, plan.tripId) }.getOrNull()
                    mutate {
                        it.copy(
                            currentTrip = latest?.first ?: it.currentTrip,
                            versions = latest?.second ?: it.versions,
                            proposals = it.proposals.map { p ->
                                if (p.proposalId == proposal.proposalId) {
                                    p.copy(
                                        status = ProposalStatus.CONFLICT,
                                        errorCode = error.code,
                                        errorMessage = error.message,
                                        latestVersionAtConflict = latest?.first?.currentVersion,
                                    )
                                } else p
                            },
                            errorBanner = "版本冲突：${error.message}。当前版本没有被覆盖，可基于最新版本重新生成。",
                        )
                    }
                } else {
                    _state.update { it.copy(errorBanner = "确认失败：${error.message}") }
                }
            } catch (error: Exception) {
                _state.update { it.copy(errorBanner = "确认失败：${messageFor(error)}") }
            }
        }
    }

    private fun rejectLiveProposal(proposal: ChangeProposal) {
        viewModelScope.launch {
            val client = api ?: return@launch
            try {
                val dto = client.rejectProposal(proposal.tripId, proposal.proposalId, "用户在 Android 端拒绝")
                mutate {
                    it.copy(
                        proposals = it.proposals.map { p ->
                            if (p.proposalId == proposal.proposalId) {
                                val mappedStatus = if (dto.status == "rejected") ProposalStatus.REJECTED else p.status
                                p.copy(status = mappedStatus)
                            } else p
                        },
                        errorBanner = null,
                        globalMessage = "已拒绝调整，当前版本保持不变",
                    )
                }
                emit(UiEvent.Navigate(AppRoutes.OVERVIEW))
            } catch (error: Exception) {
                _state.update { it.copy(errorBanner = "拒绝失败：${messageFor(error)}") }
            }
        }
    }

    private fun restoreLiveVersion(version: Int) {
        val current = state.value
        val plan = current.currentTrip ?: return
        viewModelScope.launch {
            val client = api ?: return@launch
            try {
                val result = client.restoreVersion(
                    tripId = plan.tripId,
                    version = version,
                    expectedCurrentVersion = plan.currentVersion,
                    reason = "Android 端用户恢复历史版本",
                )
                val restored = RemoteMappers.tripPlan(result.trip, plan) ?: plan
                val versions = runCatching { loadLiveVersions(client, plan.tripId, restored) }.getOrDefault(current.versions)
                mutate {
                    it.copy(
                        currentTrip = restored,
                        versions = versions,
                        errorBanner = null,
                        globalMessage = "已把 v$version 恢复为新版本 v${result.committed_version}，历史版本未删除",
                    )
                }
                emit(UiEvent.Navigate(AppRoutes.OVERVIEW))
            } catch (error: Exception) {
                _state.update { it.copy(errorBanner = "恢复失败：${messageFor(error)}") }
            }
        }
    }

    private suspend fun loadLiveTrip(
        client: TravelApiClient,
        tripId: String,
    ): Pair<com.tripassistant.app.domain.model.TripPlan, List<PlanVersion>> {
        val snapshot = client.getTrip(tripId)
        val fallback = state.value.currentTrip?.takeIf { !it.demoMode }
        val plan = RemoteMappers.tripPlan(snapshot, fallback) ?: error("行程尚未生成")
        val versions = loadLiveVersions(client, tripId, plan)
        return plan to versions
    }

    private suspend fun loadLiveVersions(
        client: TravelApiClient,
        tripId: String,
        current: com.tripassistant.app.domain.model.TripPlan,
    ): List<PlanVersion> {
        val summaries = client.getVersions(tripId).items
        val mapped = summaries.map { summary ->
            if (summary.version == current.currentVersion) {
                RemoteMappers.versionSummary(summary, current)
            } else {
                val old = runCatching { RemoteMappers.tripPlan(client.getTrip(tripId, summary.version), current) }.getOrNull()
                if (old != null) {
                    RemoteMappers.versionSummary(summary, old.copy(currentVersion = summary.version))
                } else null
            }
        }.filterNotNull().sortedBy { it.version }
        return mapped.ifEmpty { state.value.versions }
    }

    @Suppress("UNUSED_PARAMETER")
    private fun setLiveMemoryConsent(granted: Boolean) {
        if (!apiConnected()) {
            mutate {
                it.copy(
                    memoryConsent = lockedMemoryConsent(
                        it.memoryConsent.policyVersion,
                        now(),
                    ),
                    showConsentPrompt = false,
                    memorySearch = MemorySearchState(),
                    errorBanner = null,
                )
            }
            return
        }
        viewModelScope.launch {
            val client = api ?: return@launch
            try {
                val consentDto = client.updateMemoryConsent(
                    granted = true,
                    policyVersion = state.value.memoryConsent.policyVersion,
                )
                val list = client.listMemories()
                mutate {
                    it.copy(
                        memoryConsent = lockedMemoryConsent(
                            consentDto.policy_version,
                            consentDto.updated_at,
                        ),
                        memories = list.memories.map { memory -> RemoteMappers.memory(memory, true) },
                        showConsentPrompt = false,
                        memorySearch = MemorySearchState(),
                        errorBanner = null,
                        globalMessage = "行野已自动记住本次旅行偏好",
                    )
                }
            } catch (error: Exception) {
                _state.update {
                    it.copy(
                        showConsentPrompt = false,
                        errorBanner = "旅行记忆将在重新连接后自动开启。",
                    )
                }
            }
        }
    }

    private fun buildClarifications(brief: TravelBrief): List<PendingClarification> =
        BriefEngine.validate(brief).clarifications.map {
            PendingClarification(id = it.id, prompt = it.prompt, hint = it.hint)
        }

    private fun migrateLegacyBrief(brief: TravelBrief): TravelBrief {
        val legacyArrival = brief.lockedItems.firstOrNull { "抵达" in it || "到达" in it }.orEmpty()
        val legacyDeparture = brief.lockedItems.firstOrNull { "返程" in it || "离开" in it }.orEmpty()
        if (brief.arrivalConstraint.isBlank() && brief.departureConstraint.isBlank() && (legacyArrival.isNotBlank() || legacyDeparture.isNotBlank())) {
            return brief.copy(
                arrivalConstraint = brief.arrivalConstraint.ifBlank { legacyArrival },
                departureConstraint = brief.departureConstraint.ifBlank { legacyDeparture },
                lockedItems = brief.lockedItems.filterNot { it == legacyArrival || it == legacyDeparture },
            )
        }
        return brief
    }

    private fun messageFor(error: Throwable): String = when (error) {
        is ApiException -> error.message
        is IllegalArgumentException -> error.message ?: "参数格式不正确"
        else -> "网络不可用或超时，请重试"
    }

    private fun now(): String = Instant.now().toString()

    private fun isUuid(value: String): Boolean =
        runCatching { UUID.fromString(value); true }.getOrDefault(false)

    override fun onCleared() {
        networkMonitor.stop()
        connectionJob?.cancel()
        pendingDeleteJob?.cancel()
        planJob?.cancel()
        editJob?.cancel()
        liveObservationJob?.cancel()
        persistQueue.close()
    }

    private companion object {
        const val TOKEN_DEMO = "demo_access_token"
        const val TOKEN_ACCESS = "anonymous_access_token"
        const val TOKEN_DEVICE_CREDENTIAL = "device_credential"
    }
}

internal fun lockedMemoryConsent(
    policyVersion: String,
    updatedAt: String,
): MemoryConsent = MemoryConsent(
    asked = true,
    granted = true,
    categories = listOf("preference", "episodic", "semantic"),
    policyVersion = policyVersion.ifBlank { "memory-policy-v1" },
    updatedAt = updatedAt,
)

internal fun syncTripHistory(
    history: List<TripPlan>,
    current: TripPlan?,
    limit: Int = 20,
): List<TripPlan> {
    val cleanHistory = history.filterNot { it.demoMode }.distinctBy { it.tripId }
    if (current == null || current.demoMode) return cleanHistory.take(limit)
    val existingIndex = cleanHistory.indexOfFirst { it.tripId == current.tripId }
    val merged = if (existingIndex >= 0) {
        cleanHistory.toMutableList().also { it[existingIndex] = current }
    } else {
        listOf(current) + cleanHistory
    }
    return merged.take(limit)
}

private fun MemoryConsentDto.toDomain(): MemoryConsent {
    val enabled = buildList {
        if (categories.preference) add("preference")
        if (categories.semantic) add("semantic")
        if (categories.episodic) add("episodic")
    }
    return MemoryConsent(
        asked = status != "not_asked",
        granted = status == "granted",
        categories = enabled,
        policyVersion = policy_version,
        updatedAt = updated_at,
    )
}
