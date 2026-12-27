from __future__ import annotations

import logging
import os
import signal
import socket
import threading
import time
from datetime import timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.exc import OperationalError

from .config import Settings, get_settings
from .database import Database, begin_write_transaction, utcnow
from .errors import ScopeWriteFenceError
from .events import append_event
from .graph import LeaseLost, TaskCancelled, TaskTimedOut, run_edit_graph, run_trip_graph
from .memory_service import write_episodic_memory, write_preference_memory
from .orm import (
    ChangeProposal,
    PlanVersion,
    TaskRow,
    Trip,
    WorkerHeartbeat,
)
from .providers import suppress_sensitive_http_client_logging
from .retention import cleanup_retention, expire_stale_clarifications
from .security import new_id

logger = logging.getLogger(__name__)

ACTIVE_STATUSES = ("queued", "running", "awaiting_input")
TERMINAL_STATUSES = ("succeeded", "failed", "cancelled", "expired")


def close_cancelled_proposal(session: Any, task: TaskRow, *, now: Any) -> ChangeProposal | None:
    """Atomically release an edit proposal when its generation task is cancelled."""

    if task.kind != "edit" or not task.proposal_id:
        return None
    proposal = session.get(ChangeProposal, task.proposal_id)
    if proposal is not None and proposal.status in {"generating", "ready"}:
        proposal.status = "cancelled"
        proposal.error_code = "cancelled"
        proposal.active_key = None
        proposal.updated_at = now
    return proposal


def _task_result_payload(task: TaskRow) -> dict[str, Any]:
    return {
        "trip_id": task.trip_id,
        "proposal_id": task.proposal_id,
        "status": task.status,
        "result": task.result_json,
        "metrics": task.metrics_json,
        "error_code": task.error_code,
        "error_message": task.error_message,
    }


class TaskWorker:
    def __init__(
        self,
        settings: Settings,
        database: Database,
        *,
        worker_id: str | None = None,
    ) -> None:
        self.settings = settings
        self.database = database
        self.worker_id = (
            worker_id or f"{socket.gethostname()}:{os.getpid()}:{threading.get_ident()}"
        )
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop_lock = threading.Lock()
        self._last_cleanup = 0.0
        self._started_at = utcnow()
        self._last_heartbeat = 0.0

    def record_heartbeat(self, *, force: bool = False) -> None:
        now_monotonic = time.monotonic()
        if not force and now_monotonic - self._last_heartbeat < 5.0:
            return
        session = self.database.session()
        try:
            now = utcnow()
            row = session.get(WorkerHeartbeat, self.worker_id)
            mode = "inline" if self.settings.inline_worker else "standalone"
            if row is None:
                session.add(
                    WorkerHeartbeat(
                        worker_id=self.worker_id,
                        mode=mode,
                        pid=os.getpid(),
                        started_at=self._started_at,
                        last_seen_at=now,
                    )
                )
            else:
                row.mode = mode
                row.pid = os.getpid()
                row.last_seen_at = now
            session.commit()
            self._last_heartbeat = now_monotonic
        except Exception as exc:  # noqa: BLE001
            session.rollback()
            logger.error("Worker heartbeat failed error_type=%s", type(exc).__name__)
        finally:
            session.close()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        try:
            self.run_cleanup()
        except Exception as exc:  # noqa: BLE001
            logger.error("Initial retention cleanup failed error_type=%s", type(exc).__name__)
        self.record_heartbeat(force=True)
        self._thread = threading.Thread(
            target=self._run_loop,
            name=f"travel-worker-{self.worker_id[-12:]}",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=max(self.settings.worker_poll_interval * 4, 2))
        self._thread = None

    def wake(self) -> None:
        self._wake.set()

    def _run_loop(self) -> None:
        while not self._stop.is_set():
            try:
                if (
                    time.monotonic() - self._last_cleanup
                    >= self.settings.worker_cleanup_interval_seconds
                ):
                    self.run_cleanup()
                worked = self.run_once()
            except Exception as exc:  # noqa: BLE001
                logger.error("Worker loop iteration failed error_type=%s", type(exc).__name__)
                worked = False
            if worked:
                continue
            self._wake.wait(timeout=self.settings.worker_poll_interval)
            self._wake.clear()

    def _lease_expiry(self):
        return utcnow() + timedelta(seconds=self.settings.worker_lease_seconds)

    def run_cleanup(self) -> dict[str, int]:
        counts = cleanup_retention(self.database, self.settings)
        self._last_cleanup = time.monotonic()
        return counts

    def _owns_running_attempt(
        self, task: TaskRow | None, *, attempt: int | None, now: Any
    ) -> tuple[bool, str | None]:
        if task is None:
            return False, "missing"
        if task.status != "running":
            return False, "terminal_or_reclaimed"
        if task.lease_owner != self.worker_id:
            return False, "lease_owner_changed"
        if attempt is not None and task.attempt != attempt:
            return False, "attempt_changed"
        if task.lease_expires_at is None or task.lease_expires_at <= now:
            return False, "lease_expired"
        started = task.attempt_started_at or task.started_at or task.created_at
        if (now - started).total_seconds() > self.settings.worker_task_timeout_seconds:
            return True, "task_timed_out"
        return True, None

    def _fence_running(self, task: TaskRow | None, *, attempt: int | None) -> None:
        now = utcnow()
        owned, reason = self._owns_running_attempt(task, attempt=attempt, now=now)
        if not owned:
            raise LeaseLost(reason or "lease_lost")
        if reason == "task_timed_out":
            raise TaskTimedOut("Task exceeded worker_task_timeout_seconds.")

    def claim_task(self) -> str | None:
        session = self.database.session()
        try:
            begin_write_transaction(session, self.database.engine)
            now = utcnow()
            expired_clarifications = expire_stale_clarifications(session, now)
            stmt = (
                select(TaskRow)
                .where(
                    or_(
                        (TaskRow.status == "queued") & (TaskRow.available_at <= now),
                        (TaskRow.status == "running")
                        & (TaskRow.lease_expires_at.is_not(None))
                        & (TaskRow.lease_expires_at <= now),
                    )
                )
                .order_by(TaskRow.available_at.asc(), TaskRow.created_at.asc())
            )
            if self.database.engine.dialect.name != "sqlite":
                stmt = stmt.with_for_update(skip_locked=True)
            task = session.scalar(stmt)
            if task is None:
                if expired_clarifications:
                    session.commit()
                else:
                    session.rollback()
                return None
            previous_status = task.status
            if task.cancellation_requested:
                task.status = "cancelled"
                task.active_key = None
                task.status_version += 1
                task.cancel_requested_at = task.cancel_requested_at or now
                task.error_code = "cancelled"
                task.lease_owner = None
                task.lease_expires_at = None
                task.attempt_started_at = None
                task.completed_at = now
                task.updated_at = now
                close_cancelled_proposal(session, task, now=now)
                append_event(
                    session,
                    task,
                    event="task.cancelled",
                    node=task.current_node,
                    payload={"reason": "cancelled_before_execution", "error_code": "cancelled"},
                )
                session.commit()
                return None
            if task.attempt >= task.max_attempts:
                task.status = "failed"
                task.active_key = None
                task.status_version += 1
                task.error_code = "lease_attempts_exhausted"
                task.error_message = "任务租约多次过期，已达到最大重试次数。"
                task.completed_at = now
                task.lease_owner = None
                task.lease_expires_at = None
                task.attempt_started_at = None
                task.updated_at = now
                append_event(
                    session,
                    task,
                    event="plan.failed" if task.kind == "plan" else "proposal.failed",
                    node="worker_recovery",
                    payload={"error_code": task.error_code, "reason": "lease_expired"},
                )
                if task.proposal_id:
                    proposal = session.get(ChangeProposal, task.proposal_id)
                    if proposal and proposal.status == "generating":
                        proposal.status = "failed"
                        proposal.error_code = task.error_code
                        proposal.active_key = None
                        proposal.updated_at = now
                session.commit()
                return None
            task.status = "running"
            task.lease_owner = self.worker_id
            task.lease_expires_at = self._lease_expiry()
            task.attempt += 1
            task.attempt_started_at = now
            task.current_node = "resolve_change" if task.kind == "edit" else "normalize_input"
            task.progress = max(task.progress, 0.02)
            task.started_at = task.started_at or now
            task.status_version += 1
            task.updated_at = now
            task.error_code = None
            task.error_message = None
            append_event(
                session,
                task,
                event="task.started",
                node=task.current_node,
                payload={
                    "attempt": task.attempt,
                    "recovered": previous_status == "running",
                },
            )
            session.commit()
            return task.task_id
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def run_once(self) -> bool:
        self.record_heartbeat()
        with self._loop_lock:
            task_id = self.claim_task()
            if not task_id:
                return False
            self.execute(task_id)
            return True

    def _load_context(
        self, task_id: str
    ) -> tuple[TaskRow, Trip | None, PlanVersion | None, dict[str, Any]]:
        session = self.database.session()
        try:
            task = session.get(TaskRow, task_id)
            if task is None:
                raise RuntimeError("claimed_task_missing")
            trip = session.get(Trip, task.trip_id)
            base_version: PlanVersion | None = None
            if task.kind == "edit":
                proposal = session.get(ChangeProposal, task.proposal_id)
                if proposal is None:
                    raise RuntimeError("proposal_missing")
                base_version = session.scalar(
                    select(PlanVersion).where(
                        PlanVersion.trip_id == task.trip_id,
                        PlanVersion.version == proposal.base_version,
                    )
                )
            session.expunge_all()
            return task, trip, base_version, dict(task.request_payload or {})
        finally:
            session.close()

    def execute(self, task_id: str) -> None:
        session = self.database.session()
        try:
            task = session.get(TaskRow, task_id)
            if task is None or task.status != "running" or task.lease_owner != self.worker_id:
                return
            attempt = int(task.attempt)
            if task.kind == "plan":
                prior = dict(task.graph_state or {})
                result, metrics = run_trip_graph(
                    self.settings,
                    session,
                    task,
                    self.worker_id,
                    prior,
                )
                if result.get("needs_clarification"):
                    self._set_awaiting_input(task_id, result, attempt=attempt)
                elif result.get("terminal_status") == "succeeded":
                    self._commit_plan_success(task_id, result, attempt=attempt)
                else:
                    self._fail_task(
                        task_id,
                        attempt=attempt,
                        error_code=result.get("error_code") or "hard_constraint_failed",
                        error_message=result.get("error_message")
                        or "确定性校验未通过，未提交计划。",
                        result=result,
                        metrics=metrics,
                    )
            elif task.kind == "edit":
                proposal = session.get(ChangeProposal, task.proposal_id)
                if proposal is None:
                    raise RuntimeError("proposal_missing")
                if proposal.status != "generating":
                    raise RuntimeError("proposal_not_generating")
                base_plan_row = session.scalar(
                    select(PlanVersion).where(
                        PlanVersion.trip_id == task.trip_id,
                        PlanVersion.version == proposal.base_version,
                    )
                )
                if base_plan_row is None:
                    self._fail_edit_task(
                        task_id,
                        "base_version_missing",
                        "基准版本不存在。",
                        attempt=attempt,
                    )
                    return
                base_plan = dict(base_plan_row.snapshot_json)
                result, metrics = run_edit_graph(
                    self.settings,
                    session,
                    task,
                    self.worker_id,
                    base_plan,
                    proposal.base_version,
                )
                if result.get("terminal_status") == "ready":
                    self._commit_proposal_ready(task_id, result, metrics, attempt=attempt)
                else:
                    self._fail_edit_task(
                        task_id,
                        result.get("error_code") or "hard_constraint_failed",
                        result.get("error_message") or "编辑候选未通过校验。",
                        attempt=attempt,
                        result=result,
                        metrics=metrics,
                    )
            else:
                self._fail_task(
                    task_id,
                    attempt=attempt,
                    error_code="unsupported_task_kind",
                    error_message=f"Unsupported task kind: {task.kind}",
                )
        except LeaseLost:
            session.rollback()
            logger.info(
                "Worker %s abandoned task %s after losing its lease", self.worker_id, task_id
            )
        except ScopeWriteFenceError:
            session.rollback()
            logger.info(
                "Worker %s discarded task %s after its device scope was cleared",
                self.worker_id,
                task_id,
            )
        except TaskTimedOut as exc:
            session.rollback()
            self._schedule_retry_or_fail(task_id, exc, attempt=attempt)
        except TaskCancelled:
            session.rollback()
            try:
                self._finalize_cancelled(task_id, attempt=attempt)
            except (LeaseLost, TaskTimedOut):
                logger.info(
                    "Worker %s lost lease while finalizing cancelled task %s",
                    self.worker_id,
                    task_id,
                )
        except Exception as exc:  # noqa: BLE001
            session.rollback()
            logger.error(
                "Task %s attempt failed error_type=%s",
                task_id,
                type(exc).__name__,
            )
            self._schedule_retry_or_fail(task_id, exc, attempt=attempt)
        finally:
            session.close()

    def _set_awaiting_input(
        self, task_id: str, result: dict[str, Any], *, attempt: int | None = None
    ) -> None:
        session = self.database.session()
        try:
            begin_write_transaction(session, self.database.engine)
            task = session.scalar(
                select(TaskRow).where(TaskRow.task_id == task_id).with_for_update()
            )
            self._fence_running(task, attempt=attempt)
            if task.cancellation_requested:
                now = utcnow()
                task.status = "cancelled"
                task.active_key = None
                task.status_version += 1
                task.error_code = "cancelled"
                task.completed_at = now
                task.lease_owner = None
                task.lease_expires_at = None
                task.attempt_started_at = None
                close_cancelled_proposal(session, task, now=now)
                append_event(
                    session,
                    task,
                    event="task.cancelled",
                    node="clarify",
                    payload={
                        "reason": "cancelled_during_clarification",
                        "error_code": "cancelled",
                    },
                )
                session.commit()
                return
            questions = list(result.get("missing_questions") or [])
            now = utcnow()
            contract_questions = []
            for question in questions[:3]:
                qtype = question.get("type", "string")
                if qtype == "date_or_days":
                    qtype = "date"
                contract_questions.append(
                    {
                        "question_id": f"q_{question['field']}",
                        "type": qtype
                        if qtype in {"string", "integer", "number", "date"}
                        else "string",
                        "prompt_key": f"clarify.{question['field']}",
                        "required": bool(question.get("required", True)),
                    }
                )
            task.status = "awaiting_input"
            task.current_node = "clarify"
            task.status_version += 1
            task.progress = 0.1
            task.pending_interrupt = {
                "interrupt_id": new_id("intr"),
                "created_at": now.isoformat(),
                "expires_at": (now + timedelta(days=1)).isoformat(),
                "allow_skip": False,
                "questions": contract_questions,
            }
            task.graph_state = {
                "brief": result.get("brief"),
                "raw_brief": result.get("raw_brief")
                or dict(task.request_payload.get("brief") or {}),
                "missing_questions": questions,
                "repair_count": 0,
                "repair_actions": [],
                "validation_history": [],
                "warnings": list(result.get("warnings") or []),
            }
            task.metrics_json = result.get("metrics") or {}
            task.lease_owner = None
            task.lease_expires_at = None
            task.attempt_started_at = None
            task.updated_at = now
            append_event(
                session,
                task,
                event="clarify.required",
                node="clarify",
                payload={
                    "interrupt_id": task.pending_interrupt["interrupt_id"],
                    "question_count": len(contract_questions),
                },
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def _commit_plan_success(
        self, task_id: str, result: dict[str, Any], *, attempt: int | None = None
    ) -> None:
        session = self.database.session()
        try:
            begin_write_transaction(session, self.database.engine)
            task = session.scalar(
                select(TaskRow).where(TaskRow.task_id == task_id).with_for_update()
            )
            self._fence_running(task, attempt=attempt)
            trip = session.get(Trip, task.trip_id)
            if trip is None:
                raise RuntimeError("trip_missing")
            now = utcnow()
            if task.cancellation_requested:
                task.status = "cancelled"
                task.active_key = None
                task.status_version += 1
                task.error_code = "cancelled"
                task.error_message = "任务在提交前收到取消请求。"
                task.completed_at = now
                task.lease_owner = None
                task.lease_expires_at = None
                task.attempt_started_at = None
                task.updated_at = now
                append_event(
                    session,
                    task,
                    event="task.cancelled",
                    node="finalize",
                    payload={"reason": "cancel_won_before_commit", "error_code": "cancelled"},
                )
                session.commit()
                return
            existing = session.scalar(
                select(PlanVersion).where(PlanVersion.created_by_task_id == task_id)
            )
            if existing is not None:
                session.rollback()
                return
            max_version = session.scalar(
                select(func.coalesce(func.max(PlanVersion.version), 0)).where(
                    PlanVersion.trip_id == task.trip_id
                )
            )
            version = int(max_version or 0) + 1
            plan = dict(result["plan"])
            plan["version"] = version
            plan["status"] = "confirmed"
            plan["committed_at"] = now.isoformat()
            plan["source"] = "initial_plan"
            evidence = list(plan.get("evidence") or [])
            validation = dict(plan.get("validation") or {})
            plan_row = PlanVersion(
                trip_id=task.trip_id,
                version=version,
                brief_version=1,
                snapshot_json=plan,
                evidence_json=evidence,
                validation_json=validation,
                created_by_task_id=task_id,
                source_proposal_id=None,
                created_at=now,
            )
            session.add(plan_row)
            trip.current_plan_version = version
            trip.title = str(plan.get("title") or trip.title)
            trip.status = "planned"
            trip.updated_at = now
            summary = _plan_summary(plan)
            write_episodic_memory(
                session,
                device_id=task.device_id,
                session_id=task.session_id,
                trip_id=task.trip_id,
                version=version,
                summary=summary,
                source_ref=f"task:{task_id}:plan_version:{version}",
                default_enabled=self.settings.memory_default_enabled,
                retention_days=min(
                    self.settings.memory_episodic_ttl_days,
                    self.settings.memory_retention_days,
                ),
                max_rows=self.settings.max_memory_rows,
            )
            write_preference_memory(
                session,
                device_id=task.device_id,
                session_id=task.session_id,
                task_id=task_id,
                brief=dict(plan.get("brief") or {}),
                default_enabled=self.settings.memory_default_enabled,
                retention_days=self.settings.memory_retention_days,
                max_rows=self.settings.max_memory_rows,
            )
            task.status = "succeeded"
            task.active_key = None
            task.status_version += 1
            task.current_node = "finalize"
            task.progress = 1.0
            task.result_json = {
                "trip_id": task.trip_id,
                "plan_version": version,
                "plan_url": f"/api/v1/trips/{task.trip_id}?version={version}",
                "warning_count": len(plan.get("warnings") or []),
                "provider": plan.get("provider_info"),
            }
            task.metrics_json = result.get("metrics") or {}
            task.graph_state = {
                "brief": plan.get("brief"),
                "repair_count": result.get("repair_count", 0),
                "terminal_status": "succeeded",
            }
            task.completed_at = now
            task.lease_owner = None
            task.lease_expires_at = None
            task.attempt_started_at = None
            task.updated_at = now
            append_event(
                session,
                task,
                event="plan.completed",
                node="finalize",
                payload={
                    "trip_id": task.trip_id,
                    "plan_version": version,
                    "plan_url": f"/api/v1/trips/{task.trip_id}?version={version}",
                    "warning_count": len(plan.get("warnings") or []),
                },
            )
            # Version, pointer, episodic memory, task terminal state and terminal event
            # become visible in one database commit.
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def _commit_proposal_ready(
        self,
        task_id: str,
        result: dict[str, Any],
        metrics: dict[str, Any],
        *,
        attempt: int | None = None,
    ) -> None:
        session = self.database.session()
        try:
            begin_write_transaction(session, self.database.engine)
            task = session.scalar(
                select(TaskRow).where(TaskRow.task_id == task_id).with_for_update()
            )
            self._fence_running(task, attempt=attempt)
            proposal = session.get(ChangeProposal, task.proposal_id)
            if proposal is None:
                raise RuntimeError("proposal_missing")
            now = utcnow()
            if task.cancellation_requested:
                task.status = "cancelled"
                task.active_key = None
                task.status_version += 1
                task.completed_at = now
                task.lease_owner = None
                task.lease_expires_at = None
                task.attempt_started_at = None
                close_cancelled_proposal(session, task, now=now)
                append_event(
                    session,
                    task,
                    event="task.cancelled",
                    node="finalize",
                    payload={
                        "reason": "cancel_requested",
                        "error_code": "cancelled",
                        "proposal_id": proposal.proposal_id,
                    },
                )
                session.commit()
                return
            candidate = dict(result["candidate_plan"])
            candidate["status"] = "proposed"
            proposal.candidate_json = candidate
            proposal.diff_json = list(result.get("diff") or [])
            proposal.validation_json = dict(result.get("validation_report") or {})
            proposal.status = "ready"
            proposal.active_key = proposal.trip_id
            proposal.updated_at = now
            task.status = "succeeded"
            task.active_key = None
            task.status_version += 1
            task.current_node = "finalize"
            task.progress = 1.0
            task.result_json = {
                "trip_id": task.trip_id,
                "proposal_id": proposal.proposal_id,
                "proposal_status": "ready",
                "proposal_url": f"/api/v1/trips/{task.trip_id}/edit-proposals/{proposal.proposal_id}",
            }
            task.metrics_json = metrics
            task.graph_state = {
                "proposal_id": proposal.proposal_id,
                "base_version": proposal.base_version,
                "terminal_status": "succeeded",
            }
            task.completed_at = now
            task.lease_owner = None
            task.lease_expires_at = None
            task.attempt_started_at = None
            task.updated_at = now
            append_event(
                session,
                task,
                event="proposal.ready",
                node="finalize",
                payload={
                    "proposal_id": proposal.proposal_id,
                    "base_version": proposal.base_version,
                    "proposal_url": f"/api/v1/trips/{task.trip_id}/edit-proposals/{proposal.proposal_id}",
                    "diff_count": len(proposal.diff_json),
                },
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def _fail_task(
        self,
        task_id: str,
        *,
        attempt: int | None = None,
        error_code: str,
        error_message: str,
        result: dict[str, Any] | None = None,
        metrics: dict[str, Any] | None = None,
    ) -> None:
        session = self.database.session()
        try:
            begin_write_transaction(session, self.database.engine)
            task = session.scalar(
                select(TaskRow).where(TaskRow.task_id == task_id).with_for_update()
            )
            self._fence_running(task, attempt=attempt)
            now = utcnow()
            if task.cancellation_requested:
                task.status = "cancelled"
                task.active_key = None
                task.status_version += 1
                task.error_code = "cancelled"
                task.error_message = "任务收到取消请求。"
                event = "task.cancelled"
                close_cancelled_proposal(session, task, now=now)
            else:
                task.status = "failed"
                task.active_key = None
                task.status_version += 1
                task.error_code = error_code
                task.error_message = error_message
                event = "plan.failed" if task.kind == "plan" else "proposal.failed"
            task.completed_at = now
            task.lease_owner = None
            task.lease_expires_at = None
            task.attempt_started_at = None
            task.updated_at = now
            if metrics is not None:
                task.metrics_json = metrics
            if result:
                task.result_json = {
                    "trip_id": task.trip_id,
                    "proposal_id": task.proposal_id,
                    "validation": (result.get("validation_report") or {}),
                    "error": error_code,
                }
                task.graph_state = {
                    key: value
                    for key, value in result.items()
                    if key
                    in {"brief", "repair_count", "repair_actions", "validation_history", "warnings"}
                }
            append_event(
                session,
                task,
                event=event,
                node=task.current_node or "finalize",
                payload={
                    "error_code": task.error_code,
                    "message": task.error_message,
                    "proposal_id": task.proposal_id,
                },
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def _fail_edit_task(
        self,
        task_id: str,
        error_code: str,
        error_message: str,
        *,
        attempt: int | None = None,
        result: dict[str, Any] | None = None,
        metrics: dict[str, Any] | None = None,
    ) -> None:
        session = self.database.session()
        try:
            begin_write_transaction(session, self.database.engine)
            task = session.scalar(
                select(TaskRow).where(TaskRow.task_id == task_id).with_for_update()
            )
            self._fence_running(task, attempt=attempt)
            proposal = session.get(ChangeProposal, task.proposal_id)
            now = utcnow()
            cancelled = bool(task.cancellation_requested)
            task.status = "cancelled" if cancelled else "failed"
            task.active_key = None
            task.status_version += 1
            task.error_code = "cancelled" if cancelled else error_code
            task.error_message = "任务在执行边界收到取消请求。" if cancelled else error_message
            task.completed_at = now
            task.lease_owner = None
            task.lease_expires_at = None
            task.attempt_started_at = None
            if metrics is not None:
                task.metrics_json = metrics
            if result:
                task.result_json = {
                    "trip_id": task.trip_id,
                    "proposal_id": task.proposal_id,
                    "validation": result.get("validation_report") or {},
                    "error": error_code,
                }
            if proposal:
                if cancelled:
                    close_cancelled_proposal(session, task, now=now)
                else:
                    proposal.status = "failed"
                    proposal.error_code = error_code
                    proposal.active_key = None
                    proposal.validation_json = dict((result or {}).get("validation_report") or {})
                    proposal.updated_at = now
            append_event(
                session,
                task,
                event="task.cancelled" if cancelled else "proposal.failed",
                node=task.current_node or "finalize",
                payload={
                    "proposal_id": task.proposal_id,
                    "error_code": task.error_code,
                    "message": task.error_message,
                    **({"reason": "cancel_requested"} if cancelled else {}),
                },
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def _finalize_cancelled(self, task_id: str, *, attempt: int | None = None) -> None:
        session = self.database.session()
        try:
            begin_write_transaction(session, self.database.engine)
            task = session.scalar(
                select(TaskRow).where(TaskRow.task_id == task_id).with_for_update()
            )
            self._fence_running(task, attempt=attempt)
            now = utcnow()
            task.status = "cancelled"
            task.active_key = None
            task.status_version += 1
            task.cancel_requested_at = task.cancel_requested_at or now
            task.error_code = "cancelled"
            task.error_message = "任务在执行边界收到取消请求。"
            task.completed_at = now
            task.lease_owner = None
            task.lease_expires_at = None
            task.attempt_started_at = None
            task.updated_at = now
            event = "task.cancelled"
            payload = {
                "reason": "cancel_requested",
                "error_code": "cancelled",
                "proposal_id": task.proposal_id,
            }
            close_cancelled_proposal(session, task, now=now)
            append_event(session, task, event=event, node=task.current_node, payload=payload)
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def _schedule_retry_or_fail(
        self, task_id: str, exc: Exception, *, attempt: int | None = None
    ) -> None:
        session = self.database.session()
        try:
            begin_write_transaction(session, self.database.engine)
            task = session.scalar(
                select(TaskRow).where(TaskRow.task_id == task_id).with_for_update()
            )
            now = utcnow()
            owned, reason = self._owns_running_attempt(task, attempt=attempt, now=now)
            if not owned:
                session.rollback()
                return
            if reason == "task_timed_out":
                # A valid lease may still finalize/retry its own timeout; stale
                # workers never reach this branch because ownership was checked.
                pass
            if isinstance(exc, TaskTimedOut):
                error_code = "worker_task_timeout"
                safe_message = "Task exceeded its execution time budget."
            elif isinstance(exc, OperationalError):
                error_code = "worker_dependency_unavailable"
                safe_message = "A required worker dependency was temporarily unavailable."
            else:
                error_code = "worker_internal_error"
                safe_message = "Task execution failed due to an internal worker error."
            metrics = getattr(exc, "metrics", None)
            if metrics:
                task.metrics_json = metrics
            if task.cancellation_requested or task.attempt >= task.max_attempts:
                task.status = "cancelled" if task.cancellation_requested else "failed"
                task.active_key = None
                task.status_version += 1
                task.error_code = "cancelled" if task.cancellation_requested else error_code
                task.error_message = (
                    "任务收到取消请求。" if task.cancellation_requested else safe_message
                )
                task.completed_at = now
                task.lease_owner = None
                task.lease_expires_at = None
                task.attempt_started_at = None
                task.updated_at = now
                event = (
                    "task.cancelled"
                    if task.cancellation_requested
                    else ("plan.failed" if task.kind == "plan" else "proposal.failed")
                )
                if task.cancellation_requested:
                    close_cancelled_proposal(session, task, now=now)
                elif task.kind == "edit" and task.proposal_id:
                    proposal = session.get(ChangeProposal, task.proposal_id)
                    if proposal is not None and proposal.status == "generating":
                        proposal.status = "failed"
                        proposal.error_code = task.error_code
                        proposal.active_key = None
                        proposal.updated_at = now
                append_event(
                    session,
                    task,
                    event=event,
                    node=task.current_node or "worker",
                    payload={
                        "error_code": task.error_code,
                        "retryable": False,
                        **({"reason": "cancel_requested"} if task.cancellation_requested else {}),
                    },
                )
            else:
                task.status = "queued"
                task.status_version += 1
                task.lease_owner = None
                task.lease_expires_at = None
                task.attempt_started_at = None
                task.available_at = now + timedelta(seconds=min(2**task.attempt, 10))
                task.error_code = error_code
                task.error_message = safe_message
                task.updated_at = now
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()


def _plan_summary(plan: dict[str, Any]) -> str:
    parts = [
        f"{plan.get('destination')} {len(plan.get('days') or [])} 日已确认行程（v{plan.get('version')}）"
    ]
    for day in plan.get("days") or []:
        names = "、".join(str(item.get("name")) for item in day.get("items") or [])
        parts.append(f"{day.get('date')}: {names}")
    return "；".join(parts)


def request_task_cancellation(
    database: Database,
    *,
    task_id: str,
    device_id: str,
    finalize: Any | None = None,
    replay: Any | None = None,
) -> dict[str, Any] | tuple[int, dict[str, Any]]:
    session = database.session()
    try:
        begin_write_transaction(session, database.engine)
        if replay is not None:
            existing = replay(session)
            if existing is not None:
                session.rollback()
                return existing
        stmt = select(TaskRow).where(TaskRow.task_id == task_id)
        if database.engine.dialect.name != "sqlite":
            stmt = stmt.with_for_update()
        task = session.scalar(stmt)
        if task is None or task.device_id != device_id:
            session.rollback()
            from .errors import ApiError

            raise ApiError(404, "not_found", "Task was not found.")
        if task.status in TERMINAL_STATUSES:
            current = task.status
            session.rollback()
            from .errors import ApiError

            raise ApiError(
                409,
                "task_already_terminal",
                "Task is already terminal and cannot be cancelled.",
                extra={"current_status": current},
            )
        now = utcnow()
        task.cancellation_requested = True
        task.cancel_requested_at = task.cancel_requested_at or now
        task.status_version += 1
        task.updated_at = now
        if task.status in {"queued", "awaiting_input"}:
            task.status = "cancelled"
            task.active_key = None
            task.status_version += 1
            task.error_code = "cancelled"
            task.completed_at = now
            task.lease_owner = None
            task.lease_expires_at = None
            task.attempt_started_at = None
            close_cancelled_proposal(session, task, now=now)
            append_event(
                session,
                task,
                event="task.cancelled",
                node=task.current_node or "cancelled",
                payload={"reason": "cancelled_by_user", "error_code": "cancelled"},
            )
        result = {
            "task_id": task.task_id,
            "status": task.status,
            "cancellation_requested": True,
            "cancel_requested_at": task.cancel_requested_at,
            "status_url": f"/api/v1/tasks/{task.task_id}",
            "events_url": f"/api/v1/tasks/{task.task_id}/events",
        }
        if finalize is not None:
            finalize(session, result)
        session.commit()
        return result
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def run_forever() -> None:
    suppress_sensitive_http_client_logging()
    logging.basicConfig(
        level=getattr(logging, get_settings().log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    settings = get_settings()
    database = Database(settings)
    database.init()
    worker = TaskWorker(settings, database)
    stop = threading.Event()

    def handle_signal(_signum: int, _frame: Any) -> None:
        stop.set()
        worker.stop()

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)
    logger.info("Starting standalone worker %s", worker.worker_id)
    while not stop.is_set():
        if not worker.run_once():
            time.sleep(settings.worker_poll_interval)
    database.dispose()


if __name__ == "__main__":
    run_forever()
