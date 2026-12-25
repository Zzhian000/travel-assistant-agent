from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from .config import Settings
from .database import Database, begin_write_transaction, utcnow
from .events import append_event
from .memory_tombstones import redact_memory_idempotency
from .orm import (
    IdempotencyKey,
    Memory,
    MemoryRelation,
    MemoryVector,
    RateLimitBucket,
    TaskEvent,
    TaskRow,
    ToolCache,
)


def _parse_expiry(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            return None
    return None


def expire_stale_clarifications(session: Session, now: datetime | None = None) -> list[str]:
    """Release active-task slots held by expired clarification interrupts."""

    now = now or utcnow()
    rows = list(
        session.scalars(
            select(TaskRow).where(
                TaskRow.status == "awaiting_input",
                TaskRow.pending_interrupt.is_not(None),
            )
        ).all()
    )
    expired_ids: list[str] = []
    for task in rows:
        expiry = _parse_expiry((task.pending_interrupt or {}).get("expires_at"))
        if expiry is None or expiry > now:
            continue
        task.status = "expired"
        task.active_key = None
        task.pending_interrupt = None
        task.completed_at = now
        task.lease_owner = None
        task.lease_expires_at = None
        task.status_version += 1
        task.updated_at = now
        append_event(
            session,
            task,
            event="task.expired",
            node="clarify",
            payload={"reason": "clarification_timeout", "cleanup": True},
        )
        expired_ids.append(task.task_id)
    return expired_ids


def cleanup_retention(database: Database, settings: Settings) -> dict[str, int]:
    """Apply configured event, SSE, idempotency, memory and cache retention."""

    now = utcnow()
    event_days = max(1, min(settings.task_event_retention_days, settings.sse_retention_days))
    event_cutoff = now - timedelta(days=event_days)
    idempotency_cutoff = now - timedelta(hours=max(1, settings.idempotency_ttl_hours))
    counts = {
        "clarifications_expired": 0,
        "task_events_deleted": 0,
        "idempotency_keys_deleted": 0,
        "memories_expired": 0,
        "working_memories_deleted": 0,
        "tool_cache_deleted": 0,
        "rate_buckets_deleted": 0,
    }
    session = database.session()
    try:
        begin_write_transaction(session, database.engine)
        counts["clarifications_expired"] = len(expire_stale_clarifications(session, now))
        terminal_ids = list(
            session.scalars(
                select(TaskRow.task_id).where(
                    TaskRow.status.in_(("succeeded", "failed", "cancelled", "expired")),
                    TaskRow.completed_at.is_not(None),
                    TaskRow.completed_at < event_cutoff,
                )
            ).all()
        )
        if terminal_ids:
            counts["task_events_deleted"] = (
                session.execute(
                    delete(TaskEvent).where(TaskEvent.task_id.in_(terminal_ids))
                ).rowcount
                or 0
            )
        counts["idempotency_keys_deleted"] = (
            session.execute(
                delete(IdempotencyKey).where(
                    or_(
                        IdempotencyKey.expires_at <= now,
                        (IdempotencyKey.expires_at.is_(None))
                        & (IdempotencyKey.created_at < idempotency_cutoff),
                    )
                )
            ).rowcount
            or 0
        )
        memory_rows = list(
            session.scalars(
                select(Memory).where(
                    Memory.kind.in_(("preference", "semantic", "episodic", "profile"))
                )
            ).all()
        )
        expired_memory_ids: list[str] = []
        for row in memory_rows:
            metadata = row.metadata_json or {}
            valid_until = row.valid_until or _parse_expiry(metadata.get("valid_until"))
            if (row.expires_at is not None and row.expires_at <= now) or (
                valid_until is not None and valid_until <= now
            ):
                expired_memory_ids.append(row.memory_id)
        if expired_memory_ids:
            redact_memory_idempotency(session, memory_ids=expired_memory_ids)
            session.execute(
                delete(MemoryRelation).where(
                    or_(
                        MemoryRelation.source_memory_id.in_(expired_memory_ids),
                        MemoryRelation.target_memory_id.in_(expired_memory_ids),
                    )
                )
            )
            session.execute(
                delete(MemoryVector).where(MemoryVector.memory_id.in_(expired_memory_ids))
            )
            counts["memories_expired"] = (
                session.execute(
                    delete(Memory).where(Memory.memory_id.in_(expired_memory_ids))
                ).rowcount
                or 0
            )
        working_cutoff = now - timedelta(days=max(1, settings.task_event_retention_days))
        working_ids = list(
            session.scalars(
                select(Memory.memory_id).where(
                    Memory.kind == "working",
                    Memory.updated_at < working_cutoff,
                )
            ).all()
        )
        if working_ids:
            session.execute(delete(MemoryVector).where(MemoryVector.memory_id.in_(working_ids)))
            counts["working_memories_deleted"] = (
                session.execute(delete(Memory).where(Memory.memory_id.in_(working_ids))).rowcount
                or 0
            )
        counts["tool_cache_deleted"] = (
            session.execute(delete(ToolCache).where(ToolCache.expires_at <= now)).rowcount or 0
        )
        counts["rate_buckets_deleted"] = (
            session.execute(
                delete(RateLimitBucket).where(RateLimitBucket.updated_at < now - timedelta(days=2))
            ).rowcount
            or 0
        )
        session.commit()
        return counts
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
