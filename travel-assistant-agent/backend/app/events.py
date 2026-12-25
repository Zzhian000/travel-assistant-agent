from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .database import iso_utc, utcnow
from .orm import TaskEvent, TaskRow

TERMINAL_TASK_EVENTS = {
    "plan.completed",
    "plan.failed",
    "task.cancelled",
    "task.expired",
    "proposal.ready",
    "proposal.failed",
}

TERMINAL_TASK_STATUSES = {"succeeded", "failed", "cancelled", "expired"}


def append_event(
    session: Session,
    task: TaskRow,
    *,
    event: str,
    node: str | None,
    payload: dict[str, Any] | None = None,
    attempt: int | None = None,
    ts: datetime | None = None,
) -> TaskEvent:
    # Callers own the surrounding transaction. In SQLite that transaction must use
    # BEGIN IMMEDIATE; PostgreSQL callers lock the task row before appending.
    max_seq = session.scalar(
        select(func.coalesce(func.max(TaskEvent.seq), 0)).where(TaskEvent.task_id == task.task_id)
    )
    row = TaskEvent(
        task_id=task.task_id,
        seq=int(max_seq or 0) + 1,
        event=event,
        node=node,
        ts=ts or utcnow(),
        payload_json=payload or {},
        trace_id=task.trace_id,
        attempt=attempt if attempt is not None else max(task.attempt, 1),
    )
    session.add(row)
    session.flush()
    return row


def event_to_dict(row: TaskEvent) -> dict[str, Any]:
    return {
        "task_id": row.task_id,
        "seq": row.seq,
        "event": row.event,
        "node": row.node,
        "ts": iso_utc(row.ts),
        "payload": row.payload_json,
        "trace_id": row.trace_id,
        "attempt": row.attempt,
    }


def list_events(
    session: Session, task_id: str, after_seq: int = 0, limit: int | None = None
) -> list[TaskEvent]:
    stmt = (
        select(TaskEvent)
        .where(TaskEvent.task_id == task_id, TaskEvent.seq > after_seq)
        .order_by(TaskEvent.seq.asc())
    )
    if limit:
        stmt = stmt.limit(limit)
    return list(session.scalars(stmt).all())
