from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class FieldError(ContractModel):
    path: str
    code: str
    message: str
    user_message_key: str | None = None


class ErrorDetail(ContractModel):
    code: str
    message: str
    user_message_key: str
    retryable: bool
    trace_id: str
    details: dict[str, Any] = Field(default_factory=dict)
    field_errors: list[FieldError] = Field(default_factory=list)


class ErrorEnvelope(ContractModel):
    error: ErrorDetail


class ClientInfo(ContractModel):
    platform: Literal["android"]
    app_version: str = Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?$")
    build_number: int = Field(ge=1)


class AnonymousAuthRequest(ContractModel):
    installation_id: str
    client: ClientInfo

    @field_validator("installation_id")
    @classmethod
    def valid_uuid(cls, value: str) -> str:
        from uuid import UUID

        try:
            UUID(value)
        except ValueError as exc:
            raise ValueError("installation_id must be a UUID") from exc
        return value


class MemoryCategoryConsent(ContractModel):
    episodic: bool
    semantic: bool
    preference: bool


class MemoryConsent(ContractModel):
    status: Literal["not_asked", "granted", "denied", "revoked"]
    policy_version: str
    categories: MemoryCategoryConsent
    consent_version: int = Field(ge=0)
    updated_at: datetime


class AnonymousSession(ContractModel):
    session_id: str = Field(pattern=r"^sess_[A-Za-z0-9_-]+$")
    device_scope_id: str = Field(pattern=r"^dsc_[A-Za-z0-9_-]+$")
    status: Literal["active", "deleting"]
    created_at: datetime
    expires_at: datetime


class AnonymousAuthResponse(ContractModel):
    access_token: str = Field(min_length=32)
    token_type: Literal["Bearer"] = "Bearer"
    expires_at: datetime
    device_credential: str = Field(min_length=32)
    session: AnonymousSession
    memory_consent: MemoryConsent


TaskKind = Literal["initial_plan", "edit_proposal"]
TaskStatus = Literal[
    "queued", "running", "awaiting_input", "succeeded", "failed", "cancelled", "expired"
]
ProposalStatus = Literal[
    "generating", "ready", "confirmed", "rejected", "expired", "superseded", "failed", "cancelled"
]
CurrentStage = Literal[
    "normalize_input",
    "load_context",
    "research",
    "plan",
    "validate",
    "repair",
    "finalize",
    "clarify",
    "resolve_change",
    "impact_research",
    "propose",
]


class TaskAccepted(ContractModel):
    task_id: str
    trip_id: str
    proposal_id: str | None
    kind: TaskKind
    status: TaskStatus
    status_url: str
    events_url: str
    created_at: datetime


class ClarificationQuestion(ContractModel):
    question_id: str = Field(pattern=r"^q_[A-Za-z0-9_]+$")
    type: Literal["string", "integer", "number", "single_choice", "multi_choice", "date"]
    prompt_key: str
    explanation_key: str | None = None
    required: bool
    options: list[dict[str, str]] = Field(default_factory=list)
    min: float | None = None
    max: float | None = None


class PendingInterrupt(ContractModel):
    interrupt_id: str = Field(pattern=r"^intr_[A-Za-z0-9_-]+$")
    created_at: datetime
    expires_at: datetime
    allow_skip: bool
    questions: list[ClarificationQuestion] = Field(min_length=1, max_length=3)


class ResourceRef(ContractModel):
    type: Literal["trip_version", "edit_proposal", "evidence", "failed_candidate"]
    id: str
    url: str
    status: Literal["available", "pending", "unavailable"]


class TaskError(ContractModel):
    code: str
    message_key: str
    retryable: bool
    unmet_constraints: list[str]
    partial_refs: list[ResourceRef]


class TaskSnapshot(ContractModel):
    task_id: str
    trip_id: str
    proposal_id: str | None
    kind: TaskKind
    status: TaskStatus
    status_version: int = Field(ge=1)
    current_stage: CurrentStage | None
    completed_stages: list[str]
    pending_interrupt: PendingInterrupt | None
    resource_refs: list[ResourceRef]
    error: TaskError | None
    last_event_seq: int = Field(ge=0)
    attempt: int = Field(ge=1)
    degraded: bool
    mode: Literal["demo", "live"]
    retry_of_task_id: str | None = None
    cancel_requested_at: datetime | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class ClarificationAnswer(ContractModel):
    question_id: str
    choice_ids: list[str] = Field(default_factory=list)
    text: str | None = Field(default=None, max_length=2000)
    skipped: bool


class ClarificationSubmitRequest(ContractModel):
    interrupt_id: str
    answer_id: str
    answers: list[ClarificationAnswer] = Field(min_length=1, max_length=3)

    @field_validator("answer_id")
    @classmethod
    def valid_answer_uuid(cls, value: str) -> str:
        from uuid import UUID

        UUID(value)
        return value


class CancelTaskAccepted(ContractModel):
    task_id: str
    status: TaskStatus
    cancel_requested_at: datetime
    status_url: str
    events_url: str


class SseEventEnvelope(ContractModel):
    task_id: str
    seq: int = Field(ge=1)
    event: Literal[
        "task.queued",
        "task.started",
        "node.started",
        "node.finished",
        "clarify.required",
        "validation.failed",
        "plan.updated",
        "proposal.ready",
        "plan.completed",
        "plan.failed",
        "proposal.failed",
        "task.cancelled",
        "task.expired",
    ]
    node: str
    ts: datetime
    payload: dict[str, Any]
    trace_id: str
    attempt: int = Field(ge=1)


class DestinationInput(ContractModel):
    city_code: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, max_length=120)
    country_code: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")

    @model_validator(mode="after")
    def at_least_one(self) -> DestinationInput:
        if not self.city_code and not self.name:
            raise ValueError("city_code or name is required")
        return self


class TravelerProfile(ContractModel):
    role: str = Field(min_length=1, max_length=40)
    preferences: list[str] = Field(default_factory=list)
    hard_constraints: list[str] = Field(default_factory=list)


class BudgetInput(ContractModel):
    amount_minor: int = Field(ge=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    basis: Literal["total", "per_person"]
    includes: list[
        Literal[
            "intercity_transport",
            "local_transport",
            "accommodation",
            "meals",
            "tickets_activities",
            "other",
            "contingency",
        ]
    ] = Field(default_factory=list)


TransportMode = Literal[
    "walking",
    "public_transit",
    "metro",
    "bus",
    "taxi",
    "driving",
    "cycling",
    "rail",
    "flight",
    "other",
]


class PlaceInput(ContractModel):
    entity_id: str | None = Field(default=None, max_length=128)
    name: str | None = Field(default=None, max_length=160)
    city_code: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def at_least_one(self) -> PlaceInput:
        if not (self.entity_id or self.name or self.city_code):
            raise ValueError("one place identifier is required")
        return self


class LockedItemInput(ContractModel):
    target_kind: Literal["day", "item", "date", "place"]
    target_ref: str = Field(min_length=1, max_length=128)
    reason: str = Field(max_length=300)


class TripBriefInput(ContractModel):
    destinations: list[DestinationInput] | None = Field(default=None, min_length=1, max_length=3)
    start_date: date | None = None
    end_date: date | None = None
    traveler_count: int | None = Field(default=None, ge=1, le=20)
    traveler_profile: list[TravelerProfile] = Field(default_factory=list, max_length=20)
    budget: BudgetInput | None = None
    preferences: list[str] = Field(default_factory=list, max_length=30)
    pace: Literal["relaxed", "moderate", "intensive"] | None = None
    transport_modes: list[TransportMode] = Field(default_factory=list)
    accommodation: str | None = Field(default=None, max_length=200)
    must_visit: list[PlaceInput] = Field(default_factory=list, max_length=20)
    avoid: list[str] = Field(default_factory=list, max_length=30)
    locked_items: list[LockedItemInput] = Field(default_factory=list, max_length=20)
    arrival_constraint: str | None = Field(default=None, max_length=500)
    departure_constraint: str | None = Field(default=None, max_length=500)
    accessibility: list[str] = Field(default_factory=list)
    dietary: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_brief(self) -> TripBriefInput:
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("end_date must not be earlier than start_date")
        return self


class ClientPlanningContext(ContractModel):
    locale: str = "zh-CN"
    timezone: str = "Asia/Shanghai"


class TripPlanCreateRequest(ContractModel):
    input_mode: Literal["form", "natural_language", "hybrid"]
    raw_text: str | None = Field(default=None, min_length=1, max_length=8000)
    brief: TripBriefInput | None = None
    retry_of_task_id: str | None = None
    trip_id: str | None = None
    client_context: ClientPlanningContext = Field(default_factory=ClientPlanningContext)

    @model_validator(mode="after")
    def require_input(self) -> TripPlanCreateRequest:
        if self.brief is None and not self.raw_text:
            raise ValueError("brief or raw_text is required")
        return self


class Destination(ContractModel):
    city_code: str
    name: str
    country_code: str | None = None
    timezone: str


class TripBrief(ContractModel):
    destinations: list[Destination] = Field(min_length=1, max_length=3)
    start_date: date
    end_date: date
    traveler_count: int = Field(ge=1, le=20)
    traveler_profile: list[TravelerProfile] = Field(default_factory=list)
    budget: BudgetInput
    preferences: list[str] = Field(default_factory=list)
    pace: Literal["relaxed", "moderate", "intensive"] | None = None
    transport_modes: list[TransportMode] = Field(default_factory=list)
    accommodation: str | None = None
    must_visit: list[PlaceInput] = Field(default_factory=list)
    avoid: list[str] = Field(default_factory=list)
    locked_items: list[LockedItemInput] = Field(default_factory=list)
    accessibility: list[str] = Field(default_factory=list)
    dietary: list[str] = Field(default_factory=list)
    normalized_at: datetime


class GeoPoint(ContractModel):
    latitude: float
    longitude: float


class PlanPlace(ContractModel):
    entity_id: str | None = None
    name: str
    city_code: str
    address: str | None = None
    location: GeoPoint | None = None


class CostRange(ContractModel):
    amount_min_minor: int | None = Field(default=None, ge=0)
    amount_max_minor: int | None = Field(default=None, ge=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    price_status: Literal["known", "estimated", "unknown", "user_provided"]


class PlanItem(ContractModel):
    item_id: str
    type: Literal["place", "meal", "accommodation", "transport", "buffer", "note"]
    title: str
    start_time: str
    end_time: str
    duration_minutes: int = Field(ge=0, le=1440)
    place: PlanPlace | None = None
    locked: bool
    evidence_ids: list[str]
    status: Literal["sourced", "estimated", "user_provided", "unverified", "unavailable"]
    cost: CostRange | None = None
    note: str | None = None


class PlanDay(ContractModel):
    day_id: str
    date: date
    day_index: int = Field(ge=1)
    title: str
    summary: str | None = None
    items: list[PlanItem]
    day_warning_keys: list[str] = Field(default_factory=list)


class BudgetLine(ContractModel):
    category: Literal[
        "intercity_transport",
        "local_transport",
        "accommodation",
        "meals",
        "tickets_activities",
        "other",
        "contingency",
    ]
    amount_min_minor: int | None = Field(default=None, ge=0)
    amount_max_minor: int | None = Field(default=None, ge=0)
    currency: str
    price_status: Literal["known", "estimated", "unknown", "user_provided"]
    evidence_ids: list[str]
    unknown_reason: str | None


class BudgetSummary(ContractModel):
    currency: str
    budget_amount_minor: int = Field(ge=0)
    budget_basis: Literal["total", "per_person"]
    total_known_minor: int = Field(ge=0)
    unknown_count: int = Field(ge=0)
    budget_gap_minor: int | None
    within_budget: bool | None
    lines: list[BudgetLine] = Field(min_length=7, max_length=7)


class PlanWarning(ContractModel):
    warning_id: str
    code: str
    severity: Literal["info", "caution", "blocking"]
    message_key: str
    day_id: str | None
    item_id: str | None
    evidence_ids: list[str]


class ValidationSummary(ContractModel):
    hard_constraints_passed: bool
    repair_count: int = Field(ge=0, le=2)
    warning_count: int = Field(default=0, ge=0)
    rule_set_version: str = "travel-rules-v1"
    validated_at: datetime


class EvidenceItem(ContractModel):
    evidence_id: str
    source_type: Literal[
        "rag",
        "route_tool",
        "weather_tool",
        "place_tool",
        "search_tool",
        "user_input",
        "deterministic_rule",
    ]
    source_class: Literal[
        "official", "curated_guide", "live_provider", "user_provided", "seed_demo", "estimated"
    ]
    provider: str
    title: str
    source_uri: str | None
    retrieved_at: datetime
    valid_until: datetime | None
    applicable_dates: list[date]
    status: Literal["sourced", "estimated", "user_provided", "unverified", "unavailable"]
    confidence: float = Field(ge=0, le=1)
    coverage_fields: list[str]
    mode: Literal["demo", "live"]
    degraded: bool = False
    citation_label: str
    document_id: str | None
    document_version: int | None
    chunk_id: str | None
    content_sha256: str | None = None


class ItineraryPlan(ContractModel):
    plan_version: int = Field(ge=1)
    trip_id: str
    brief_version: int = Field(ge=1)
    title: str
    days: list[PlanDay]
    budget_summary: BudgetSummary
    evidence_refs: list[str]
    warnings: list[PlanWarning]
    validation_summary: ValidationSummary
    source_kind: Literal["initial_task", "confirmed_proposal", "restored_version"]
    source_task_id: str | None
    source_proposal_id: str | None
    restored_from: int | None = None
    created_at: datetime


class EditProposalSummary(ContractModel):
    proposal_id: str
    status: ProposalStatus
    base_version: int = Field(ge=1)
    summary: str | None
    expires_at: datetime | None
    updated_at: datetime
    resource_url: str


class TripSnapshot(ContractModel):
    trip_id: str
    status: Literal["active", "deleting"]
    current_plan_version: int | None = Field(ge=0)
    etag: str
    brief: TripBrief
    plan: ItineraryPlan | None
    evidence: list[EvidenceItem]
    active_proposal: EditProposalSummary | None
    mode: Literal["demo", "live"]
    degraded: bool
    updated_at: datetime


class VersionSummary(ContractModel):
    version: int = Field(ge=1)
    is_current: bool
    title: str
    summary: str | None = None
    source_kind: Literal["initial_task", "confirmed_proposal", "restored_version"]
    source_task_id: str | None
    source_proposal_id: str | None
    restored_from: int | None
    created_at: datetime
    snapshot_url: str


class VersionList(ContractModel):
    items: list[VersionSummary]
    next_cursor: str | None


class ChangeOp(ContractModel):
    op_id: str
    type: Literal[
        "add_item",
        "remove_item",
        "replace_item",
        "move_item",
        "lock_item",
        "unlock_item",
        "set_preference",
        "set_transport",
    ]
    day_id: str | None = None
    item_id: str | None = None
    target_item_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    reason: str | None = Field(default=None, max_length=300)


class EditProposalCreateRequest(ContractModel):
    base_version: int = Field(ge=1)
    instruction: str | None = Field(default=None, min_length=1, max_length=4000)
    ops: list[ChangeOp] = Field(default_factory=list, max_length=30)
    preserve_locked: bool = True

    @model_validator(mode="after")
    def require_change(self) -> EditProposalCreateRequest:
        if not self.instruction and not self.ops:
            raise ValueError("instruction or ops is required")
        return self


class ItemDiff(ContractModel):
    change_kind: Literal["unchanged", "added", "removed", "replaced", "moved"]
    item_id: str | None
    before: PlanItem | None
    after: PlanItem | None
    time_delta_minutes: int | None
    cost_delta_minor: int | None


class DayDiff(ContractModel):
    day_id: str | None
    date: date | None
    change_kind: Literal["unchanged", "added", "removed", "changed"]
    changes: list[ItemDiff]


class BudgetDelta(ContractModel):
    currency: str
    known_minor_delta: int
    unknown_count_delta: int
    within_budget_before: bool | None
    within_budget_after: bool | None


class ProposalDiff(ContractModel):
    base_version: int
    candidate_version: int
    summary: str
    day_diffs: list[DayDiff]
    budget_delta: BudgetDelta
    locked_check: dict[str, Any]
    remaining_warning_count: int = Field(ge=0)


class EditProposal(ContractModel):
    proposal_id: str
    trip_id: str
    task_id: str
    status: ProposalStatus
    base_version: int = Field(ge=1)
    etag: str
    instruction: str | None
    ops: list[ChangeOp]
    summary: str | None
    candidate: ItineraryPlan | None
    diff: ProposalDiff | None
    validation: ValidationSummary | None
    error: TaskError | None
    supersedes_proposal_id: str | None = None
    superseded_by_proposal_id: str | None = None
    expires_at: datetime | None
    created_at: datetime
    updated_at: datetime
    confirmed_at: datetime | None
    rejected_at: datetime | None
    confirmed_version: int | None


class ConfirmProposalRequest(ContractModel):
    expected_current_plan_version: int = Field(ge=1)
    reason: str | None = Field(default=None, max_length=300)


class RejectProposalRequest(ContractModel):
    reason: str | None = Field(default=None, max_length=300)


class ProposalCommitResult(ContractModel):
    proposal: EditProposal
    trip: TripSnapshot
    committed_version: int = Field(ge=1)
    replayed: bool


class RestoreVersionRequest(ContractModel):
    expected_current_plan_version: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=300)


class RestoreVersionResult(ContractModel):
    trip: TripSnapshot
    committed_version: int = Field(ge=1)
    restored_from: int = Field(ge=1)
    replayed: bool


class MemoryConsentUpdateRequest(ContractModel):
    policy_version: str
    categories: MemoryCategoryConsent


class MemorySource(ContractModel):
    type: Literal[
        "user_explicit",
        "user_edited",
        "accepted_confirmation",
        "confirmed_trip",
        "confirmed_proposal",
    ]
    ref_id: str | None
    policy_version: str
    created_at: datetime


class Memory(ContractModel):
    memory_id: str
    kind: Literal["preference", "semantic", "episodic"]
    namespace: str
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")
    value: dict[str, Any]
    summary: str
    source: MemorySource
    confidence: float
    importance: float
    status: Literal["active", "paused", "superseded"]
    valid_from: datetime | None
    valid_until: datetime | None
    expires_at: datetime
    scope_context: dict[str, Any]
    evidence_refs: list[str]
    content_hash: str
    revision: int = Field(ge=1)
    etag: str
    created_at: datetime
    updated_at: datetime
    last_recalled_at: datetime | None
    recall_count: int = Field(ge=0)


class MemoryCreateRequest(ContractModel):
    kind: Literal["preference", "semantic", "episodic"]
    namespace: str = Field(pattern=r"^travel\.[a-z_]+$")
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")
    value: dict[str, Any] = Field(min_length=1)
    summary: str = Field(min_length=1, max_length=500)
    importance: float = Field(ge=0, le=1)
    valid_from: datetime | None = None
    valid_until: datetime | None = None
    expires_at: datetime | None = None
    scope_context: dict[str, Any]
    evidence_refs: list[str] = Field(default_factory=list, max_length=20)


class MemoryPatchRequest(ContractModel):
    value: dict[str, Any] | None = Field(default=None, min_length=1)
    summary: str | None = Field(default=None, min_length=1, max_length=500)
    importance: float | None = Field(default=None, ge=0, le=1)
    status: Literal["active", "paused"] | None = None
    valid_from: datetime | None = None
    valid_until: datetime | None = None
    expires_at: datetime | None = None
    scope_context: dict[str, Any] | None = None

    @model_validator(mode="after")
    def non_empty(self) -> MemoryPatchRequest:
        if not self.model_fields_set:
            raise ValueError("at least one field is required")
        return self


class MemoryList(ContractModel):
    consent: MemoryConsent
    items: list[Memory]
    next_cursor: str | None


class DeletionReceipt(ContractModel):
    deletion_id: str
    resource_type: Literal["memory_collection", "session_scope"]
    resource_id: str
    status: Literal["completed", "pending_cleanup"]
    logically_deleted: Literal[True]
    accepted_at: datetime
    purge_deadline: datetime
    cleared_categories: list[str] = Field(min_length=1)


class RagSearchFilters(ContractModel):
    city_codes: list[str] = Field(default_factory=list)
    region_codes: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    entity_ids: list[str] = Field(default_factory=list)
    language: str | None = None
    as_of_date: date | None = None
    source_classes: list[
        Literal["official", "curated_guide", "seed_demo", "user_provided_controlled"]
    ] = Field(default_factory=list)


class RagSearchRequest(ContractModel):
    query: str = Field(min_length=1, max_length=2000)
    filters: RagSearchFilters = Field(default_factory=RagSearchFilters)
    top_k: int = Field(default=5, ge=1, le=10)
    candidate_k: int = Field(default=20, ge=5, le=40)
    allow_fallback: bool = True
    rerank: bool = False
    locale: str = "zh-CN"


class RetrievedChunk(ContractModel):
    chunk_id: str
    document_id: str
    document_version: int = Field(ge=1)
    title: str
    text: str
    snippet: str
    score: float
    source_class: Literal["official", "curated_guide", "seed_demo", "user_provided_controlled"]
    authority: Literal["official", "curated", "community", "seed"]
    source_uri: str | None
    license: str
    retrieved_at: datetime
    valid_until: datetime | None
    freshness: Literal["live", "static_reference", "expiring", "expired", "unknown"]


class RagSearchResponse(ContractModel):
    retrieval_id: str
    retrieval_mode: Literal["local", "local_seed", "ragflow"]
    provider: str
    degraded: bool
    fallback_from: Literal["ragflow"] | None
    index_version: str
    results: list[RetrievedChunk] = Field(max_length=10)
    coverage_note: str
    time_sensitive_fact_status: Literal["not_time_sensitive", "unavailable", "served_by_live_tool"]
    latency_ms: int = Field(ge=0)


class RagIngestDocument(ContractModel):
    document_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{1,127}$")
    title: str = Field(min_length=1, max_length=300)
    language: str = Field(pattern=r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$")
    source_class: Literal["official", "curated_guide", "seed_demo", "user_provided_controlled"]
    source_uri: str
    license: str = Field(min_length=1, max_length=160)
    publisher: str = Field(min_length=1, max_length=200)
    authority: Literal["official", "curated", "community", "seed"]
    retrieved_at: datetime
    valid_from: datetime | None = None
    valid_until: datetime
    city_codes: list[str] = Field(default_factory=list)
    region_codes: list[str] = Field(default_factory=list)
    categories: list[str] = Field(min_length=1)
    entity_ids: list[str] = Field(default_factory=list)
    review_status: Literal["approved"]
    reviewer: str | None = None
    checksum: str = Field(pattern=r"^sha256:[a-f0-9]{64}$")
    content_text: str = Field(min_length=1, max_length=500000)


class RagIngestRequest(ContractModel):
    manifest_version: str = Field(min_length=1, max_length=80)
    documents: list[RagIngestDocument] = Field(min_length=1, max_length=20)


class RagDocumentVersionRef(ContractModel):
    document_id: str
    document_version: int = Field(ge=1)
    checksum: str


class RagIngestionAccepted(ContractModel):
    ingestion_id: str
    status: Literal["queued", "indexing"]
    status_url: str
    document_versions: list[RagDocumentVersionRef]
    accepted_at: datetime
    degraded: bool


class RagIngestionStatus(ContractModel):
    ingestion_id: str
    status: Literal["queued", "indexing", "validating", "shadow_index", "completed", "failed"]
    document_versions: list[dict[str, Any]]
    index_version: str | None
    accepted_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error: ErrorDetail | None


class RagRetireRequest(ContractModel):
    reason: str = Field(min_length=1, max_length=500)
    effective_at: datetime


class RagRetireReceipt(ContractModel):
    document_id: str
    document_version: int
    status: Literal["retiring", "retired"]
    effective_at: datetime
    index_version: str
    message: str


class HealthResponse(ContractModel):
    status: Literal["ok"]
    service: str
    version: str
    checked_at: datetime


class ReadyCheck(ContractModel):
    status: Literal["ok", "degraded", "mock", "seed_demo", "error", "skipped"]
    code: str | None = None
    latency_ms: int | None = Field(default=None, ge=0)
    required: bool | None = None
    detail: str | None = None


class ReadyResponse(ContractModel):
    status: Literal["ready"]
    mode: Literal["demo", "live"]
    degraded: bool
    version: str
    checked_at: datetime
    checks: dict[str, ReadyCheck]
    capabilities: dict[str, Any]
    retry_after_seconds: int | None = Field(default=None, ge=1)
