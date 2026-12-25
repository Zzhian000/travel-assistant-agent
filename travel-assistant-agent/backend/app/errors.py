from __future__ import annotations

import re
import uuid
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse


def _new_trace_id() -> str:
    return f"trace_{uuid.uuid4().hex}"


CODE_ALIASES = {
    "UNAUTHORIZED": "AUTH_REQUIRED",
    "INVALID_TOKEN": "AUTH_INVALID",
    "NOT_FOUND": "RESOURCE_NOT_FOUND",
    "IDEMPOTENCY_CONFLICT": "IDEMPOTENCY_KEY_REUSED",
    "ACTIVE_TASK_EXISTS": "ACTIVE_TASK_CONFLICT",
    "PENDING_PROPOSAL_EXISTS": "PROPOSAL_STATE_CONFLICT",
    "TASK_ALREADY_TERMINAL": "TASK_NOT_CANCELLABLE",
    "VERSION_MISMATCH": "PLAN_VERSION_CONFLICT",
}


def normalize_code(code: str) -> str:
    raw = re.sub(r"[^A-Za-z0-9_]", "_", code).upper()
    return CODE_ALIASES.get(raw, raw)


def user_message_key_for(code: str) -> str:
    mapping = {
        "AUTH_REQUIRED": "error.auth.required",
        "AUTH_INVALID": "error.auth.invalid",
        "SESSION_EXPIRED": "error.auth.session_expired",
        "SESSION_CLEARED": "error.auth.session_cleared",
        "FORBIDDEN": "error.forbidden",
        "ADMIN_AUTH_REQUIRED": "error.admin_auth_required",
        "MEMORY_CONSENT_REQUIRED": "error.memory.consent_required",
        "RESOURCE_NOT_FOUND": "error.resource.not_found",
        "IDEMPOTENCY_KEY_REUSED": "error.idempotency.reused",
        "ACTIVE_TASK_CONFLICT": "error.task.active_conflict",
        "TASK_NOT_AWAITING_INPUT": "error.task.not_awaiting_input",
        "CLARIFY_EXPIRED": "error.clarify.expired",
        "TASK_NOT_CANCELLABLE": "error.task.not_cancellable",
        "PROPOSAL_NOT_READY": "error.proposal.not_ready",
        "PROPOSAL_STATE_CONFLICT": "error.proposal.state_conflict",
        "PROPOSAL_EXPIRED": "error.proposal.expired",
        "PROPOSAL_SUPERSEDED": "error.proposal.superseded",
        "PLAN_VERSION_CONFLICT": "error.plan.version_conflict",
        "MEMORY_VERSION_CONFLICT": "error.memory.version_conflict",
        "ETAG_REQUIRED": "error.precondition.etag_required",
        "VALIDATION_ERROR": "error.validation",
        "VERSION_FIELDS_MISMATCH": "error.validation.version_fields",
        "RATE_LIMITED": "error.rate_limited",
        "PROVIDER_UNAVAILABLE": "error.provider.unavailable",
        "DEPENDENCY_NOT_READY": "error.dependency.not_ready",
        "RAG_UNAVAILABLE": "error.rag.unavailable",
        "MEMORY_UNAVAILABLE": "error.memory.unavailable",
        "RESTORE_NOOP": "error.restore.noop",
    }
    return mapping.get(code, f"error.{code.lower()}")


class ApiError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        extra: dict[str, Any] | None = None,
        retryable: bool | None = None,
        user_message_key: str | None = None,
        field_errors: list[dict[str, Any]] | None = None,
        trace_id: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = normalize_code(code)
        self.message = message
        self.extra = extra or {}
        self.retryable = (
            retryable if retryable is not None else status_code in {408, 425, 429, 502, 503, 504}
        )
        self.user_message_key = user_message_key or user_message_key_for(self.code)
        self.field_errors = field_errors or []
        self.trace_id = trace_id or _new_trace_id()
        self.headers = headers or {}


class ScopeWriteFenceError(ApiError):
    """Raised when a scoped write targets a scope that has been deleted."""

    def __init__(self, scope_id: str) -> None:
        super().__init__(
            409,
            "SESSION_CLEARED",
            "The device scope was cleared; the in-flight write was discarded.",
            extra={"reason": "scope_deleted"},
        )
        self.scope_id = scope_id


def error_envelope(
    *,
    code: str,
    message: str,
    user_message_key: str | None = None,
    retryable: bool = False,
    trace_id: str | None = None,
    details: dict[str, Any] | None = None,
    field_errors: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    normalized = normalize_code(code)
    return {
        "error": {
            "code": normalized,
            "message": message,
            "user_message_key": user_message_key or user_message_key_for(normalized),
            "retryable": retryable,
            "trace_id": trace_id or _new_trace_id(),
            "details": details or {},
            "field_errors": field_errors or [],
        }
    }


async def api_error_handler(_request: Request, exc: ApiError) -> JSONResponse:
    body = {
        "error": {
            "code": exc.code,
            "message": exc.message,
            "user_message_key": exc.user_message_key,
            "retryable": exc.retryable,
            "trace_id": exc.trace_id,
            "details": exc.extra,
            "field_errors": exc.field_errors,
        }
    }
    headers = dict(exc.headers)
    if exc.status_code == 401:
        headers.setdefault("WWW-Authenticate", 'Bearer realm="travel-assistant"')
    return JSONResponse(status_code=exc.status_code, content=body, headers=headers)
