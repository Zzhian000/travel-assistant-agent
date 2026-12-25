package com.tripassistant.app.domain.model

import com.tripassistant.app.BuildConfig
import kotlinx.serialization.Serializable

@Serializable
enum class AppMode { DEMO, LIVE }

@Serializable
enum class ConnectionStatus { LOCAL_DEMO, CONNECTING, ONLINE, OFFLINE, FALLBACK_TO_DEMO }

@Serializable
enum class SessionDeletionState { ACTIVE, PENDING_DELETE }

@Serializable
data class AnonymousIdentity(
    val installationId: String = "",
    val sessionId: String = "",
    val deviceId: String = "",
    val tokenExpiresAt: String = "",
)

@Serializable
data class TravelBrief(
    val naturalLanguage: String = "",
    val origin: String = "",
    val destination: String = "",
    val startDate: String = "",
    val endDate: String = "",
    val days: Int? = null,
    val travelers: Int = 2,
    val budgetTotal: String = "",
    val budgetScope: String = "两人总预算 · 舒适型",
    val currency: String = "CNY",
    val preferences: List<String> = emptyList(),
    val pace: String = "松弛",
    val transport: String = "公共交通 + 步行",
    val accommodation: String = "西湖东侧 · 地铁便利",
    val companions: List<String> = emptyList(),
    val mustVisit: List<String> = emptyList(),
    val avoid: List<String> = emptyList(),
    val arrivalConstraint: String = "",
    val departureConstraint: String = "",
    val lockedItems: List<String> = emptyList(),
    val dailyStartTime: String = "09:00",
    val dailyEndTime: String = "19:00",
    val savePreferences: Boolean = false,
)

data class BriefValidation(
    val errors: Map<String, String> = emptyMap(),
    val clarifications: List<ClarificationQuestion> = emptyList(),
    val normalized: TravelBrief = TravelBrief(),
) {
    val isValid: Boolean get() = errors.isEmpty()
    val needsClarification: Boolean get() = clarifications.isNotEmpty()
}

data class ClarificationQuestion(
    val id: String,
    val prompt: String,
    val hint: String,
)

@Serializable
enum class TaskKind { PLAN, EDIT_PROPOSAL }

@Serializable
enum class TaskStatus {
    QUEUED, RUNNING, AWAITING_INPUT, SUCCEEDED, FAILED, CANCELLED, EXPIRED
}

@Serializable
enum class StageStatus { PENDING, RUNNING, DONE, FAILED }

@Serializable
data class TaskStage(
    val id: String,
    val title: String,
    val detail: String,
    val status: StageStatus = StageStatus.PENDING,
)

@Serializable
data class TaskEvent(
    val seq: Int,
    val event: String,
    val node: String,
    val timestamp: String,
    val message: String,
    val payload: String = "{}",
)

@Serializable
data class TaskSnapshot(
    val taskId: String,
    val tripId: String = "",
    val proposalId: String? = null,
    val kind: TaskKind = TaskKind.PLAN,
    val status: TaskStatus = TaskStatus.QUEUED,
    val currentNode: String? = null,
    val attempts: Int = 1,
    val cancellationRequested: Boolean = false,
    val stages: List<TaskStage> = emptyList(),
    val events: List<TaskEvent> = emptyList(),
    val pendingQuestion: String? = null,
    val pendingInterruptId: String? = null,
    val pendingClarifications: List<PendingClarification> = emptyList(),
    val errorCode: String? = null,
    val errorMessage: String? = null,
    val createdAt: String = "",
    val updatedAt: String = "",
    val lastEventSeq: Int = 0,
)

@Serializable
data class PendingClarification(
    val id: String,
    val prompt: String,
    val hint: String,
    val answer: String = "",
)

@Serializable
data class TransitLeg(
    val mode: String,
    val durationMinutes: Int,
    val distanceKm: Double? = null,
    val note: String,
    val sourceId: String = "seed-map-demo",
)

@Serializable
data class ItineraryItem(
    val id: String,
    val startTime: String,
    val endTime: String,
    val title: String,
    val category: String,
    val description: String,
    val location: String,
    val sourceIds: List<String> = emptyList(),
    val tags: List<String> = emptyList(),
    val locked: Boolean = false,
    val transitAfter: TransitLeg? = null,
)

@Serializable
data class ItineraryDay(
    val day: Int,
    val date: String,
    val title: String,
    val summary: String,
    val items: List<ItineraryItem>,
)

@Serializable
enum class BudgetCertainty { ESTIMATED, CONFIRMED, UNKNOWN }

@Serializable
data class BudgetCategory(
    val id: String,
    val label: String,
    val amount: Double?,
    val certainty: BudgetCertainty,
    val note: String,
)

@Serializable
data class BudgetSummary(
    val currency: String = "CNY",
    val limit: Double? = null,
    val categories: List<BudgetCategory> = emptyList(),
) {
    val totalKnown: Double
        get() = categories.mapNotNull { it.amount }.sum()
    val unknownCount: Int
        get() = categories.count { it.certainty == BudgetCertainty.UNKNOWN || it.amount == null }
    val remainingKnown: Double?
        get() = limit?.minus(totalKnown)
}

@Serializable
data class EvidenceItem(
    val id: String,
    val title: String,
    val source: String,
    val sourceUrl: String? = null,
    val retrievedAt: String,
    val validUntil: String? = null,
    val status: String = "seed_demo",
    val excerpt: String,
    val confidence: Double,
    val isDemoSeed: Boolean = true,
    val tags: List<String> = emptyList(),
)

@Serializable
data class TripPlan(
    val tripId: String,
    val title: String,
    val status: String,
    val destination: String,
    val dateRange: String,
    val travelers: Int,
    val summary: String,
    val days: List<ItineraryDay>,
    val accommodationArea: String,
    val accommodationNote: String,
    val lockedItems: List<String>,
    val budget: BudgetSummary,
    val evidence: List<EvidenceItem>,
    val updatedAt: String,
    val currentVersion: Int,
    val demoMode: Boolean = true,
    val warnings: List<String> = emptyList(),
)

@Serializable
data class PlanVersion(
    val version: Int,
    val createdAt: String,
    val source: String,
    val sourceProposalId: String? = null,
    val restoredFromVersion: Int? = null,
    val snapshot: TripPlan,
    val summary: String,
)

@Serializable
enum class ProposalStatus {
    GENERATING, READY, FAILED, CONFIRMED, REJECTED, EXPIRED, SUPERSEDED, CONFLICT
}

@Serializable
enum class DiffKind { ADDED, REMOVED, CHANGED, LOCKED, BUDGET }

@Serializable
data class ChangeDiff(
    val kind: DiffKind,
    val day: Int? = null,
    val title: String,
    val before: String,
    val after: String,
    val impact: String,
)

@Serializable
data class ChangeProposal(
    val proposalId: String,
    val taskId: String = "",
    val tripId: String,
    val baseVersion: Int,
    val instruction: String,
    val status: ProposalStatus = ProposalStatus.GENERATING,
    val candidate: TripPlan? = null,
    val diff: List<ChangeDiff> = emptyList(),
    val validationNotes: List<String> = emptyList(),
    val errorCode: String? = null,
    val errorMessage: String? = null,
    val createdAt: String,
    val expiresAt: String = "",
    val latestVersionAtConflict: Int? = null,
)

@Serializable
data class MemoryConsent(
    val asked: Boolean = false,
    val granted: Boolean = false,
    val categories: List<String> = emptyList(),
    val policyVersion: String = "memory-policy-v1",
    val updatedAt: String = "",
)

@Serializable
data class MemoryItem(
    val id: String,
    val kind: String,
    val title: String,
    val content: String,
    val source: String,
    val sourceRef: String = "",
    val createdAt: String,
    val updatedAt: String,
    val confidence: Double,
    val consent: Boolean,
    val status: String = "active",
    val revision: Int = 1,
    val isDemoSeed: Boolean = true,
    val lastUsedAt: String? = null,
)

@Serializable
data class MemoryDraft(
    val kind: String = "preference",
    val title: String = "",
    val content: String = "",
    val confidence: Double = 1.0,
)

@Serializable
data class RagHit(
    val chunkId: String,
    val documentId: String,
    val title: String,
    val snippet: String,
    val source: String,
    val score: Double,
    val provider: String,
    val isDemoSeed: Boolean,
    val tags: List<String> = emptyList(),
)

@Serializable
data class RagStatus(
    val activeProvider: String = "local_seed",
    val configuredProvider: String = "local_seed",
    val configured: Boolean = true,
    val localDocuments: Int = 5,
    val localChunks: Int = 12,
    val warnings: List<String> = emptyList(),
    val degraded: Boolean = false,
)

@Serializable
data class RagSearchState(
    val query: String = "",
    val loading: Boolean = false,
    val searched: Boolean = false,
    val hits: List<RagHit> = emptyList(),
    val warnings: List<String> = emptyList(),
)

@Serializable
data class MemorySearchState(
    val query: String = "",
    val loading: Boolean = false,
    val searched: Boolean = false,
    val results: List<MemoryItem> = emptyList(),
    val warning: String? = null,
)

@Serializable
data class ConnectionInfo(
    val checkedAt: String = "",
    val message: String = "本地演示引擎已就绪，无需任何供应商密钥",
    val latencyMs: Long? = null,
)

@Serializable
data class PendingDelete(
    val sessionId: String,
    val idempotencyKey: String,
    val requestedAt: String,
    val attempts: Int = 0,
    val lastAttemptAt: String? = null,
    val lastErrorCode: String? = null,
    val lastErrorMessage: String? = null,
    val serverConfirmedAt: String? = null,
)

@Serializable
data class AppState(
    val initialized: Boolean = false,
    val mode: AppMode = AppMode.DEMO,
    val baseUrl: String = BuildConfig.DEFAULT_BASE_URL,
    val connection: ConnectionStatus = ConnectionStatus.LOCAL_DEMO,
    val connectionInfo: ConnectionInfo = ConnectionInfo(),
    val identity: AnonymousIdentity = AnonymousIdentity(),
    val liveTripId: String? = null,
    val brief: TravelBrief = TravelBrief(),
    val currentTrip: TripPlan? = null,
    val versions: List<PlanVersion> = emptyList(),
    val proposals: List<ChangeProposal> = emptyList(),
    val activeTask: TaskSnapshot? = null,
    val memories: List<MemoryItem> = emptyList(),
    val memoryConsent: MemoryConsent = MemoryConsent(),
    val ragStatus: RagStatus = RagStatus(),
    val ragSearch: RagSearchState = RagSearchState(),
    val memorySearch: MemorySearchState = MemorySearchState(),
    val showConsentPrompt: Boolean = false,
    val pendingClarifications: List<PendingClarification> = emptyList(),
    val globalMessage: String? = null,
    val errorBanner: String? = null,
    val pendingDelete: PendingDelete? = null,
) {
    val sessionDeletionState: SessionDeletionState
        get() = if (pendingDelete != null) SessionDeletionState.PENDING_DELETE else SessionDeletionState.ACTIVE

    val isDeleteBlocked: Boolean
        get() = sessionDeletionState == SessionDeletionState.PENDING_DELETE
}

enum class AppTab(val route: String, val label: String) {
    TRIPS("home", "行程"),
    MEMORIES("memories", "记忆"),
    SETTINGS("settings", "设置"),
}
