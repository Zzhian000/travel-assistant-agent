from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="allow", str_strip_whitespace=True)


class ErrorResponse(ApiModel):
    code: str
    message: str
    detail: str
    latest_version: int | None = None
    latest_plan: dict[str, Any] | None = None
    current_status: str | None = None


class AnonymousAuthRequest(ApiModel):
    device_id: str | None = Field(default=None, min_length=8, max_length=64)


class AnonymousAuthResponse(ApiModel):
    session_id: str
    device_id: str
    access_token: str
    token_type: str = "bearer"
    expires_at: datetime
    memory_enabled: bool
    providers: dict[str, Any]
    warnings: list[str] = Field(default_factory=list)


class CompanionInput(ApiModel):
    name: str = Field(min_length=1, max_length=80)
    preferences: list[str] = Field(default_factory=list)
    must_visit: list[str] = Field(default_factory=list)
    avoid: list[str] = Field(default_factory=list)
    hard_constraints: list[str] = Field(default_factory=list)


class TripBriefInput(ApiModel):
    natural_language: str | None = Field(default=None, max_length=4000)
    origin: str | None = Field(default=None, max_length=120)
    destination: str | None = Field(default=None, max_length=120)
    start_date: date | None = None
    end_date: date | None = None
    days: int | None = Field(default=None, ge=1, le=14)
    travelers: int | None = Field(default=None, ge=1, le=20)
    budget_total: float | None = Field(default=None, ge=0)
    currency: str = Field(default="CNY", min_length=3, max_length=3)
    preferences: list[str] = Field(default_factory=list)
    pace: str | None = Field(default=None, max_length=32)
    transport: str | None = Field(default=None, max_length=64)
    accommodation: str | None = Field(default=None, max_length=240)
    companions: list[CompanionInput] = Field(default_factory=list)
    must_visit: list[str] = Field(default_factory=list)
    avoid: list[str] = Field(default_factory=list)
    locked_items: list[str | dict[str, Any]] = Field(default_factory=list)
    daily_start_time: str | None = Field(default="09:00", pattern=r"^\d{2}:\d{2}$")
    daily_end_time: str | None = Field(default="19:00", pattern=r"^\d{2}:\d{2}$")
    known_costs: dict[str, float | None] = Field(default_factory=dict)
    save_preferences: bool = False

    @model_validator(mode="after")
    def validate_dates(self) -> TripBriefInput:
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("end_date must not be earlier than start_date")
        if self.start_date and self.end_date:
            span = (self.end_date - self.start_date).days + 1
            if self.days is not None and self.days != span:
                raise ValueError("days must match start_date/end_date span")
            if span > 14:
                raise ValueError("trip length must not exceed 14 days")
        return self


class TripPlanRequest(TripBriefInput):
    trip_id: str | None = Field(default=None, max_length=64)


class TaskAcceptedResponse(ApiModel):
    task_id: str
    trip_id: str
    status: str
    status_url: str
    events_url: str
    proposal_id: str | None = None
    proposal_url: str | None = None
    idempotent_replay: bool = False


class TaskSnapshot(ApiModel):
    task_id: str
    trip_id: str
    proposal_id: str | None = None
    kind: str
    status: Literal[
        "queued", "running", "awaiting_input", "succeeded", "failed", "cancelled", "expired"
    ]
    current_node: str | None = None
    progress: float = 0.0
    pending_interrupt: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    attempt: int
    trace_id: str
    result: dict[str, Any] | None = None
    metrics: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None
    status_url: str
    events_url: str
    resource_url: str | None = None


class ClarifyRequest(ApiModel):
    answer_id: str = Field(min_length=4, max_length=128)
    answers: dict[str, Any] = Field(min_length=1)


class TaskCancelResponse(ApiModel):
    task_id: str
    status: str
    cancellation_requested: bool
    status_url: str
    events_url: str


class TaskEventEnvelope(ApiModel):
    task_id: str
    seq: int
    event: str
    node: str | None
    ts: datetime
    payload: dict[str, Any]
    trace_id: str
    attempt: int


class VersionSummary(ApiModel):
    version: int
    created_at: datetime
    source: str
    source_proposal_id: str | None = None
    restored_from_version: int | None = None
    warning_count: int = 0
    total_known_max: float = 0
    currency: str = "CNY"


class TripResponse(ApiModel):
    trip_id: str
    title: str
    status: str
    device_id: str
    current_plan_version: int | None
    requested_version: int | None
    created_at: datetime
    updated_at: datetime
    current_version: dict[str, Any] | None
    versions: list[VersionSummary] = Field(default_factory=list)


class VersionsResponse(ApiModel):
    trip_id: str
    current_plan_version: int | None
    items: list[VersionSummary]


class EditOpInput(ApiModel):
    type: str = Field(min_length=2, max_length=32)
    target: str | None = None
    replacement: str | None = None
    day: int | None = Field(default=None, ge=1, le=14)
    new_day: int | None = Field(default=None, ge=1, le=14)
    item: dict[str, Any] | str | None = None
    amount: float | None = Field(default=None, ge=0)
    category: str | None = None


class EditProposalCreateRequest(ApiModel):
    base_version: int = Field(ge=1)
    instruction: str | None = Field(default=None, max_length=4000)
    ops: list[EditOpInput] = Field(default_factory=list)

    @model_validator(mode="after")
    def require_change(self) -> EditProposalCreateRequest:
        if not (self.instruction and self.instruction.strip()) and not self.ops:
            raise ValueError("instruction or ops is required")
        return self


class ProposalResponse(ApiModel):
    proposal_id: str
    trip_id: str
    task_id: str
    base_version: int
    instruction: str | None
    ops: list[dict[str, Any]]
    status: Literal[
        "generating", "ready", "failed", "confirmed", "rejected", "expired", "superseded"
    ]
    candidate: dict[str, Any] | None = None
    diff: list[dict[str, Any]] = Field(default_factory=list)
    validation: dict[str, Any] = Field(default_factory=dict)
    error_code: str | None = None
    created_at: datetime
    updated_at: datetime
    expires_at: datetime
    status_url: str
    task_url: str
    events_url: str


class ConfirmProposalRequest(ApiModel):
    base_version: int | None = Field(default=None, ge=1)


class ProposalConfirmResponse(ApiModel):
    proposal: ProposalResponse
    trip_id: str
    plan_version: int
    current_version: dict[str, Any]


class VersionRestoreRequest(ApiModel):
    expected_current_version: int | None = Field(default=None, ge=1)
    note: str | None = Field(default=None, max_length=500)


class VersionRestoreResponse(ApiModel):
    trip_id: str
    previous_version: int | None
    restored_from_version: int
    version: int
    current_version: dict[str, Any]
    idempotent_replay: bool = False
    note: str | None = None


class EvidenceResponse(ApiModel):
    evidence_id: str
    kind: str
    provider: str
    status: str
    title: str
    content: str
    source_url: str | None = None
    source_record_id: str | None = None
    retrieved_at: datetime
    valid_until: datetime | None = None
    applicable_dates: list[str] = Field(default_factory=list)
    normalized: dict[str, Any] = Field(default_factory=dict)
    confidence: float | None = None


MemoryKind = Literal["working", "episodic", "semantic", "preference", "profile"]


class MemoryCreate(ApiModel):
    memory_id: str | None = Field(default=None, max_length=64)
    kind: MemoryKind
    key: str = Field(min_length=1, max_length=128)
    content: str = Field(min_length=1, max_length=8000)
    structured: dict[str, Any] | None = None
    source: str = Field(min_length=1, max_length=128)
    source_ref: str | None = Field(default=None, max_length=256)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    consent: bool = True
    status: Literal["active", "candidate", "disabled", "paused", "superseded"] = "active"
    trip_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    expires_at: datetime | None = None


class MemoryUpdate(ApiModel):
    key: str | None = Field(default=None, min_length=1, max_length=128)
    content: str | None = Field(default=None, min_length=1, max_length=8000)
    structured: dict[str, Any] | None = None
    source: str | None = Field(default=None, min_length=1, max_length=128)
    source_ref: str | None = Field(default=None, max_length=256)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    consent: bool | None = None
    status: Literal["active", "candidate", "disabled", "paused", "superseded"] | None = None
    metadata: dict[str, Any] | None = None
    expires_at: datetime | None = None


class MemoryBulkPut(ApiModel):
    items: list[MemoryCreate] = Field(default_factory=list)
    replace_existing: bool = False


class MemoryResponse(ApiModel):
    memory_id: str
    device_id: str
    session_id: str | None
    trip_id: str | None
    kind: MemoryKind
    key: str
    content: str
    structured: dict[str, Any] | None
    source: str
    source_ref: str | None
    confidence: float
    consent: bool
    status: str
    created_at: datetime
    updated_at: datetime
    last_used_at: datetime | None
    expires_at: datetime | None
    metadata: dict[str, Any]


class MemoryListResponse(ApiModel):
    items: list[MemoryResponse]
    total: int
    memory_enabled: bool


class MemorySearchRequest(ApiModel):
    query: str = Field(min_length=1, max_length=1000)
    top_k: int = Field(default=5, ge=1, le=50)
    kinds: list[MemoryKind] = Field(default_factory=list)
    min_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    include_candidates: bool = False
    scope_context: dict[str, Any] = Field(default_factory=dict)


class MemorySearchHit(ApiModel):
    memory: MemoryResponse
    score: float
    matched_terms: list[str] = Field(default_factory=list)


class MemorySearchResponse(ApiModel):
    query: str
    provider: str
    items: list[MemorySearchHit]
    total_searched: int


class MemorySettingsResponse(ApiModel):
    device_id: str
    memory_enabled: bool
    updated_at: datetime


class MemorySettingsUpdate(ApiModel):
    memory_enabled: bool


class MemoryClearResponse(ApiModel):
    cleared: int
    vectors_deleted: int
    relations_deleted: int
    scope: dict[str, Any]


class RagIngestRequest(ApiModel):
    document_id: str | None = Field(default=None, max_length=64)
    title: str = Field(min_length=1, max_length=240)
    content: str = Field(min_length=1, max_length=500_000)
    source: str = Field(min_length=1, max_length=512)
    tags: list[str] = Field(default_factory=list, max_length=32)
    version: str = Field(default="1", min_length=1, max_length=64)
    is_demo_seed: bool = False


class RagIngestResponse(ApiModel):
    document_id: str
    chunk_ids: list[str]
    chunk_count: int
    deduplicated: bool
    provider: str
    external_provider: str | None = None
    warnings: list[str] = Field(default_factory=list)


class RagSearchRequest(ApiModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=50)
    filter: dict[str, Any] = Field(default_factory=dict)


class RagChunkHit(ApiModel):
    document_id: str
    chunk_id: str
    title: str
    snippet: str
    source: str
    tags: list[str]
    version: str
    score: float
    provider: str
    status: str
    is_demo_seed: bool


class RagSearchResponse(ApiModel):
    query: str
    provider: str
    items: list[RagChunkHit]
    degraded: bool = False
    warnings: list[str] = Field(default_factory=list)


class RagStatusResponse(ApiModel):
    configured_provider: str
    active_provider: str
    configured: bool
    local_documents: int
    local_chunks: int
    filters: list[str]
    warnings: list[str] = Field(default_factory=list)


class SessionClearResponse(ApiModel):
    session_id: str
    cleared: bool
    cleared_at: datetime
    counts: dict[str, int]
    long_term_memories_cleared: int


class HealthResponse(ApiModel):
    status: str
    service: str
    version: str
    environment: str


class ReadyResponse(ApiModel):
    status: str
    checks: dict[str, Any]
    providers: dict[str, Any]
