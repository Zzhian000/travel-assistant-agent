package com.tripassistant.app.data.remote

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

@Serializable
data class FieldErrorDto(
    val path: String,
    val code: String,
    val message: String,
    val user_message_key: String? = null,
)

@Serializable
data class ErrorDetailDto(
    val code: String,
    val message: String,
    val user_message_key: String? = null,
    val retryable: Boolean = false,
    val trace_id: String = "",
    val details: JsonObject = JsonObject(emptyMap()),
    val field_errors: List<FieldErrorDto> = emptyList(),
)

@Serializable
data class ErrorEnvelopeDto(val error: ErrorDetailDto)

@Serializable
data class ClientInfoDto(
    val platform: String = "android",
    val app_version: String,
    val build_number: Int,
)

@Serializable
data class AnonymousAuthRequestDto(
    val installation_id: String,
    val client: ClientInfoDto,
)

@Serializable
data class AnonymousSessionDto(
    val session_id: String,
    val device_scope_id: String,
    val status: String,
    val created_at: String,
    val expires_at: String,
)

@Serializable
data class MemoryCategoryConsentDto(
    val episodic: Boolean,
    val semantic: Boolean,
    val preference: Boolean,
)

@Serializable
data class MemoryConsentDto(
    val status: String,
    val policy_version: String = "memory-policy-v1",
    val categories: MemoryCategoryConsentDto = MemoryCategoryConsentDto(false, false, false),
    val consent_version: Int = 0,
    val updated_at: String = "",
)

@Serializable
data class AnonymousAuthResponseDto(
    val access_token: String,
    val token_type: String,
    val expires_at: String,
    val device_credential: String,
    val session: AnonymousSessionDto,
    val memory_consent: MemoryConsentDto,
)

@Serializable
data class DestinationInputDto(
    val city_code: String? = null,
    val name: String? = null,
    val country_code: String? = null,
)

@Serializable
data class BudgetInputDto(
    val amount_minor: Long,
    val currency: String,
    val basis: String = "total",
    val includes: List<String>? = null,
)

@Serializable
data class TravelerProfileDto(
    val role: String,
    val preferences: List<String> = emptyList(),
    val hard_constraints: List<String> = emptyList(),
)

@Serializable
data class PlaceInputDto(
    val entity_id: String? = null,
    val name: String? = null,
    val city_code: String? = null,
)

@Serializable
data class LockedItemInputDto(
    val target_kind: String,
    val target_ref: String,
    val reason: String,
)

@Serializable
data class TripBriefInputDto(
    val destinations: List<DestinationInputDto>? = null,
    val start_date: String? = null,
    val end_date: String? = null,
    val traveler_count: Int? = null,
    val traveler_profile: List<TravelerProfileDto>? = null,
    val budget: BudgetInputDto? = null,
    val preferences: List<String> = emptyList(),
    val pace: String? = null,
    val transport_modes: List<String> = emptyList(),
    val accommodation: String? = null,
    val must_visit: List<PlaceInputDto> = emptyList(),
    val avoid: List<String> = emptyList(),
    val locked_items: List<LockedItemInputDto> = emptyList(),
    val arrival_constraint: String? = null,
    val departure_constraint: String? = null,
    val accessibility: List<String> = emptyList(),
    val dietary: List<String> = emptyList(),
)

@Serializable
data class ClientPlanningContextDto(
    val locale: String = "zh-CN",
    val timezone: String = "Asia/Shanghai",
)

@Serializable
data class TripPlanCreateRequestDto(
    val input_mode: String,
    val raw_text: String? = null,
    val brief: TripBriefInputDto? = null,
    val retry_of_task_id: String? = null,
    val trip_id: String? = null,
    val client_context: ClientPlanningContextDto = ClientPlanningContextDto(),
)

@Serializable
data class TaskAcceptedDto(
    val task_id: String,
    val trip_id: String,
    val proposal_id: String? = null,
    val kind: String,
    val status: String,
    val status_url: String,
    val events_url: String,
    val created_at: String,
)

@Serializable
data class TaskErrorDto(
    val code: String,
    val message_key: String = "",
    val retryable: Boolean = false,
)

@Serializable
data class PendingInterruptDto(
    val interrupt_id: String,
    val created_at: String = "",
    val expires_at: String = "",
    val allow_skip: Boolean = true,
    val questions: List<RemoteClarificationQuestionDto> = emptyList(),
)

@Serializable
data class RemoteClarificationQuestionDto(
    val question_id: String,
    val type: String,
    val prompt_key: String,
    val explanation_key: String? = null,
    val required: Boolean = true,
)

@Serializable
data class TaskSnapshotDto(
    val task_id: String,
    val trip_id: String,
    val proposal_id: String? = null,
    val kind: String,
    val status: String,
    val status_version: Int = 1,
    val current_stage: String? = null,
    val completed_stages: List<String> = emptyList(),
    val pending_interrupt: PendingInterruptDto? = null,
    val error: TaskErrorDto? = null,
    val last_event_seq: Int = 0,
    val attempt: Int = 1,
    val degraded: Boolean = false,
    val mode: String = "demo",
    val cancel_requested_at: String? = null,
    val created_at: String = "",
    val updated_at: String? = null,
)

@Serializable
data class ClarificationAnswerDto(
    val question_id: String,
    val choice_ids: List<String> = emptyList(),
    val text: String? = null,
    val skipped: Boolean = false,
)

@Serializable
data class ClarificationSubmitRequestDto(
    val interrupt_id: String,
    val answer_id: String,
    val answers: List<ClarificationAnswerDto>,
)

@Serializable
data class CancelTaskResponseDto(
    val task_id: String,
    val status: String,
    val cancel_requested_at: String = "",
    val status_url: String,
    val events_url: String,
)

@Serializable
data class PlanPlaceDto(
    val name: String,
    val city_code: String = "",
    val address: String? = null,
)

@Serializable
data class CostRangeDto(
    val amount_min_minor: Long? = null,
    val amount_max_minor: Long? = null,
    val currency: String = "CNY",
    val price_status: String = "unknown",
)

@Serializable
data class PlanItemDto(
    val item_id: String,
    val type: String,
    val title: String,
    val start_time: String,
    val end_time: String,
    val duration_minutes: Int = 0,
    val place: PlanPlaceDto? = null,
    val locked: Boolean = false,
    val evidence_ids: List<String> = emptyList(),
    val status: String = "estimated",
    val cost: CostRangeDto? = null,
    val note: String? = null,
)

@Serializable
data class PlanDayDto(
    val day_id: String,
    val date: String,
    val day_index: Int,
    val title: String,
    val summary: String = "",
    val items: List<PlanItemDto> = emptyList(),
    val day_warning_keys: List<String> = emptyList(),
)

@Serializable
data class BudgetLineDto(
    val category: String,
    val amount_min_minor: Long? = null,
    val amount_max_minor: Long? = null,
    val currency: String = "CNY",
    val price_status: String = "unknown",
    val evidence_ids: List<String> = emptyList(),
    val unknown_reason: String? = null,
)

@Serializable
data class BudgetSummaryDto(
    val currency: String = "CNY",
    val budget_amount_minor: Long = 0,
    val budget_basis: String = "total",
    val total_known_minor: Long = 0,
    val unknown_count: Int = 0,
    val budget_gap_minor: Long? = null,
    val within_budget: Boolean? = null,
    val lines: List<BudgetLineDto> = emptyList(),
)

@Serializable
data class PlanWarningDto(
    val warning_id: String,
    val code: String,
    val severity: String,
    val message_key: String,
    val day_id: String? = null,
    val item_id: String? = null,
    val evidence_ids: List<String> = emptyList(),
)

@Serializable
data class EvidenceItemDto(
    val evidence_id: String,
    val source_type: String,
    val source_class: String,
    val provider: String,
    val title: String,
    val source_uri: String? = null,
    val retrieved_at: String,
    val valid_until: String? = null,
    val applicable_dates: List<String> = emptyList(),
    val status: String,
    val confidence: Double = 0.0,
    val coverage_fields: List<String> = emptyList(),
    val mode: String = "demo",
    val degraded: Boolean = false,
    val citation_label: String = "",
    val document_id: String? = null,
    val document_version: Int? = null,
    val chunk_id: String? = null,
)

@Serializable
data class ItineraryPlanDto(
    val plan_version: Int,
    val trip_id: String,
    val brief_version: Int = 1,
    val title: String,
    val days: List<PlanDayDto> = emptyList(),
    val budget_summary: BudgetSummaryDto,
    val evidence_refs: List<String> = emptyList(),
    val warnings: List<PlanWarningDto> = emptyList(),
    val source_kind: String = "initial_task",
    val source_task_id: String? = null,
    val source_proposal_id: String? = null,
    val restored_from: Int? = null,
    val created_at: String = "",
)

@Serializable
data class TripSnapshotDto(
    val trip_id: String,
    val status: String,
    val current_plan_version: Int? = null,
    val etag: String = "",
    val brief: JsonObject = JsonObject(emptyMap()),
    val plan: ItineraryPlanDto? = null,
    val evidence: List<EvidenceItemDto> = emptyList(),
    val active_proposal: JsonObject? = null,
    val mode: String = "demo",
    val degraded: Boolean = false,
    val updated_at: String = "",
)

@Serializable
data class VersionSummaryDto(
    val version: Int,
    val is_current: Boolean = false,
    val title: String = "",
    val summary: String? = null,
    val source_kind: String = "initial_task",
    val source_task_id: String? = null,
    val source_proposal_id: String? = null,
    val restored_from: Int? = null,
    val created_at: String = "",
)

@Serializable
data class VersionListDto(
    val items: List<VersionSummaryDto> = emptyList(),
    val next_cursor: String? = null,
)

@Serializable
data class EditProposalCreateRequestDto(
    val base_version: Int,
    val instruction: String? = null,
    val ops: List<JsonObject> = emptyList(),
    val preserve_locked: Boolean = true,
)

@Serializable
data class EditProposalDto(
    val proposal_id: String,
    val trip_id: String,
    val task_id: String,
    val status: String,
    val base_version: Int,
    val etag: String = "",
    val instruction: String? = null,
    val summary: String? = null,
    val candidate: ItineraryPlanDto? = null,
    val diff: ProposalDiffDto? = null,
    val error: TaskErrorDto? = null,
    val expires_at: String? = null,
    val created_at: String = "",
    val updated_at: String = "",
    val confirmed_version: Int? = null,
)

@Serializable
data class ItemDiffDto(
    val change_kind: String,
    val item_id: String? = null,
    val before: PlanItemDto? = null,
    val after: PlanItemDto? = null,
    val time_delta_minutes: Int? = null,
    val cost_delta_minor: Int? = null,
)

@Serializable
data class DayDiffDto(
    val day_id: String? = null,
    val date: String? = null,
    val change_kind: String,
    val changes: List<ItemDiffDto> = emptyList(),
)

@Serializable
data class BudgetDeltaDto(
    val currency: String = "CNY",
    val known_minor_delta: Int = 0,
    val unknown_count_delta: Int = 0,
    val within_budget_before: Boolean? = null,
    val within_budget_after: Boolean? = null,
)

@Serializable
data class ProposalDiffDto(
    val base_version: Int,
    val candidate_version: Int,
    val summary: String = "",
    val day_diffs: List<DayDiffDto> = emptyList(),
    val budget_delta: BudgetDeltaDto = BudgetDeltaDto(),
    val remaining_warning_count: Int = 0,
)

@Serializable
data class ConfirmProposalRequestDto(
    val expected_current_plan_version: Int,
    val reason: String? = null,
)

@Serializable
data class RejectProposalRequestDto(val reason: String? = null)

@Serializable
data class ProposalCommitResultDto(
    val proposal: EditProposalDto,
    val trip: TripSnapshotDto,
    val committed_version: Int,
    val replayed: Boolean = false,
)

@Serializable
data class RestoreVersionRequestDto(
    val expected_current_plan_version: Int,
    val reason: String,
)

@Serializable
data class RestoreVersionResultDto(
    val trip: TripSnapshotDto,
    val committed_version: Int,
    val restored_from: Int,
    val replayed: Boolean = false,
)

@Serializable
data class MemorySourceDto(
    val type: String,
    val ref_id: String? = null,
    val policy_version: String = "memory-policy-v1",
    val created_at: String = "",
)

@Serializable
data class RemoteMemoryDto(
    val memory_id: String,
    val kind: String,
    val namespace: String = "travel.preference",
    val key: String = "",
    val value: JsonObject = JsonObject(emptyMap()),
    val summary: String = "",
    val source: MemorySourceDto = MemorySourceDto("user_explicit"),
    val confidence: Double = 0.8,
    val importance: Double = 0.8,
    val status: String = "active",
    val revision: Int = 1,
    val etag: String = "",
    val created_at: String = "",
    val updated_at: String = "",
    val last_recalled_at: String? = null,
)

@Serializable
data class MemoryListDto(
    val consent: MemoryConsentDto,
    val items: List<RemoteMemoryDto> = emptyList(),
    val next_cursor: String? = null,
)

@Serializable
data class MemoryConsentUpdateRequestDto(
    val policy_version: String = "memory-policy-v1",
    val categories: MemoryCategoryConsentDto,
)

@Serializable
data class MemoryCreateRequestDto(
    val kind: String,
    val namespace: String,
    val key: String,
    val value: JsonObject,
    val summary: String,
    val importance: Double,
    val scope_context: JsonObject = JsonObject(emptyMap()),
)

@Serializable
data class MemoryPatchRequestDto(
    val value: JsonObject,
    val summary: String,
    val importance: Double,
    val status: String = "active",
)

@Serializable
data class RagSearchRequestDto(
    val query: String,
    val top_k: Int = 5,
    val allow_fallback: Boolean = true,
    val rerank: Boolean = false,
    val locale: String = "zh-CN",
)

@Serializable
data class RetrievedChunkDto(
    val chunk_id: String,
    val document_id: String,
    val document_version: Int = 1,
    val title: String,
    val text: String = "",
    val snippet: String = "",
    val score: Double = 0.0,
    val source_class: String = "seed_demo",
    val authority: String = "seed",
    val source_uri: String? = null,
    val license: String = "project-seed-v1",
    val retrieved_at: String = "",
    val valid_until: String? = null,
    val freshness: String = "static_reference",
)

@Serializable
data class RagSearchResponseDto(
    val retrieval_id: String = "",
    val retrieval_mode: String = "local_seed",
    val provider: String = "local_bm25",
    val degraded: Boolean = false,
    val fallback_from: String? = null,
    val index_version: String = "",
    val results: List<RetrievedChunkDto> = emptyList(),
    val coverage_note: String = "",
    val time_sensitive_fact_status: String = "unavailable",
    val latency_ms: Int = 0,
)

@Serializable
data class RagStatusDto(
    val provider: String = "",
    val retrieval_mode: String = "local_seed",
    val degraded: Boolean = false,
    val ready: Boolean = true,
    val local_documents: Int = 0,
    val local_chunks: Int = 0,
    val index_version: String = "",
    val warnings: List<String> = emptyList(),
)

@Serializable
data class ReadyCheckDto(
    val status: String,
    val code: String? = null,
    val latency_ms: Int? = null,
    val required: Boolean? = null,
    val detail: String? = null,
)

@Serializable
data class ReadyResponseDto(
    val status: String = "ready",
    val mode: String = "demo",
    val degraded: Boolean = false,
    val version: String = "1.0.0",
    val checked_at: String = "",
    val checks: Map<String, ReadyCheckDto> = emptyMap(),
    val capabilities: JsonObject = JsonObject(emptyMap()),
    val retry_after_seconds: Int? = null,
)

@Serializable
data class DeletionReceiptDto(
    val deletion_id: String = "",
    val resource_type: String = "",
    val resource_id: String = "",
    val status: String = "completed",
    val logically_deleted: Boolean = true,
    val accepted_at: String = "",
    val purge_deadline: String = "",
    val cleared_categories: List<String> = emptyList(),
)

@Serializable
data class HealthResponseDto(
    val status: String,
    val service: String = "",
    val version: String = "",
    val checked_at: String = "",
)
