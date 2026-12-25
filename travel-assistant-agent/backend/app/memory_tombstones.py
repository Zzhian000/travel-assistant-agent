from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .errors import error_envelope
from .orm import IdempotencyKey

MEMORY_WRITE_IDEM_ROUTES = (
    "POST /api/v1/memories",
    "PATCH /api/v1/memories/{memory_id}",
    "PUT /api/v1/memories/{memory_id}",
    "PUT /api/v1/memories",
)


def memory_tombstone_response() -> dict[str, Any]:
    return {
        "status_code": 409,
        "body": error_envelope(
            code="MEMORY_TOMBSTONED",
            message="The original memory write is no longer replayable after deletion, replacement, expiry, or consent revocation.",
            user_message_key="error.memory.tombstoned",
            retryable=False,
        ),
        "tombstone": True,
    }


def redact_memory_idempotency(
    session: Session,
    *,
    memory_ids: Iterable[str] | None = None,
    scope: str | None = None,
    scopes: Iterable[str] | None = None,
    all_records: bool = False,
) -> int:
    """Irreversibly replace memory write responses with content-free tombstones."""

    ids = sorted({str(item) for item in (memory_ids or []) if item})
    if not all_records and not ids:
        return 0
    stmt = select(IdempotencyKey).where(
        IdempotencyKey.resource_type == "memory",
        IdempotencyKey.route.in_(MEMORY_WRITE_IDEM_ROUTES),
    )
    scope_values = sorted({str(item) for item in (scopes or []) if item})
    if scope:
        scope_values = sorted({*scope_values, scope})
    if all_records and scope_values:
        stmt = stmt.where(IdempotencyKey.session_id.in_(scope_values))
    if ids:
        stmt = stmt.where(IdempotencyKey.resource_id.in_(ids))
    changed = 0
    for row in session.scalars(stmt).all():
        if (row.response_json or {}).get("tombstone") is True:
            continue
        row.response_json = memory_tombstone_response()
        changed += 1
    if changed:
        session.flush()
    return changed
