from __future__ import annotations

import copy
import queue
import re
import threading
import time
from concurrent.futures import FIRST_COMPLETED, wait
from datetime import datetime, timedelta
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import select
from sqlalchemy.orm import Session

from .budget import TaskBudget, calculate_budget
from .config import Settings
from .database import begin_write_transaction, database_write_lock, utcnow
from .events import append_event
from .memory_service import (
    create_memory_in_session,
    retrieve_context_memories,
)
from .multi_agent import (
    MultiAgentError,
    MultiAgentTripPlanner,
    create_multi_agent_planner,
)
from .orm import EvidenceItem, Memory, TaskRow
from .providers import LLMPlanResult, ProviderHub, requested_route_mode
from .schemas import MemoryCreate
from .security import new_id
from .validation import (
    _item_matches_lock,
    _lock_role,
    _locked_name,
    add_missing_must_visit,
    daily_window,
    hhmm_from_minutes,
    missing_questions,
    normalize_brief,
    repair_plan,
    trip_dates,
    validate_budget_gate,
    validate_plan,
)


class TaskCancelled(Exception):
    pass


class LeaseLost(Exception):
    pass


class TaskTimedOut(Exception):
    pass


class TripGraphState(TypedDict, total=False):
    task_id: str
    trip_id: str
    brief: dict[str, Any]
    raw_brief: dict[str, Any]
    answers: dict[str, Any]
    missing_questions: list[dict[str, Any]]
    needs_clarification: bool
    memory_context: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    evidence_ids: list[str]
    candidates: list[dict[str, Any]]
    warnings: list[str]
    provider_info: dict[str, Any]
    plan: dict[str, Any]
    plan_draft: dict[str, Any]
    validation_report: dict[str, Any]
    validation_history: list[dict[str, Any]]
    repair_count: int
    repair_actions: list[str]
    budget_gate: dict[str, Any]
    terminal_status: str
    error_code: str | None
    error_message: str | None
    llm_result: dict[str, Any]
    multi_agent_context: dict[str, Any] | None
    metrics: dict[str, Any]


class EditGraphState(TypedDict, total=False):
    task_id: str
    trip_id: str
    proposal_id: str
    base_version: int
    base_plan: dict[str, Any]
    brief: dict[str, Any]
    instruction: str
    ops: list[dict[str, Any]]
    normalized_ops: list[dict[str, Any]]
    memory_context: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    candidates: list[dict[str, Any]]
    candidate_plan: dict[str, Any]
    diff: list[dict[str, Any]]
    validation_report: dict[str, Any]
    validation_history: list[dict[str, Any]]
    repair_count: int
    repair_actions: list[str]
    budget_gate: dict[str, Any]
    terminal_status: str
    error_code: str | None
    error_message: str | None
    warnings: list[str]
    provider_info: dict[str, Any]
    metrics: dict[str, Any]


PROGRESS = {
    "intake": 0.08,
    "clarify": 0.1,
    "context_build": 0.16,
    "research": 0.36,
    "planner": 0.54,
    "edit_intake": 0.1,
    "edit_apply": 0.5,
    "validate": 0.68,
    "repair": 0.76,
    "budget": 0.88,
    "finalize": 0.96,
}


class GraphRuntime:
    def __init__(
        self,
        settings: Settings,
        session: Session,
        task: TaskRow,
        worker_id: str,
    ) -> None:
        self.settings = settings
        self.session = session
        self.task = task
        self.worker_id = worker_id
        self.claimed_attempt = task.attempt
        self.started_at = utcnow()
        self.node_latencies: list[dict[str, Any]] = []
        self.write_lock = database_write_lock(session.get_bind())
        self.budget = TaskBudget(
            settings,
            initial=dict(task.metrics_json or {}),
            persist_callback=self._persist_budget_snapshot,
        )
        self.provider_hub = ProviderHub(
            settings,
            session,
            device_id=task.device_id,
            session_id=task.session_id,
            trip_id=task.trip_id,
            task_id=task.task_id,
            budget=self.budget,
        )
        self.multi_agent: MultiAgentTripPlanner | None = (
            create_multi_agent_planner(settings)
            if settings.provider_summary()["multi_agent"]["active"]
            else None
        )

    def _validate_lease(self, fresh: TaskRow | None, now: datetime) -> None:
        if (
            fresh is None
            or fresh.lease_owner != self.worker_id
            or fresh.attempt != self.claimed_attempt
        ):
            raise LeaseLost("Task lease is owned by another worker or attempt.")
        if fresh.status in {"succeeded", "failed", "cancelled", "expired"}:
            raise LeaseLost("Task became terminal while worker was running.")
        if fresh.lease_expires_at is None or fresh.lease_expires_at <= now:
            raise LeaseLost("Task lease expired before the next safe boundary.")
        attempt_started = fresh.attempt_started_at or fresh.started_at or fresh.created_at
        if (now - attempt_started).total_seconds() > self.settings.worker_task_timeout_seconds:
            raise TaskTimedOut("Task exceeded worker_task_timeout_seconds.")
        if fresh.cancellation_requested:
            raise TaskCancelled()

    def check_cancelled(self) -> None:
        fresh = self.session.scalar(
            select(TaskRow)
            .where(TaskRow.task_id == self.task.task_id)
            .execution_options(populate_existing=True)
        )
        now = utcnow()
        self._validate_lease(fresh, now)
        assert fresh is not None
        # Keep long-running graph nodes inside a renewable lease.
        fresh.lease_expires_at = now + timedelta(seconds=self.settings.worker_lease_seconds)
        fresh.updated_at = now
        self.session.commit()
        self.task = fresh

    def _persist_budget_snapshot(self, snapshot: dict[str, Any]) -> None:
        """Persist reservations through a short independent fenced Session."""

        with self.write_lock:
            independent = Session(bind=self.session.get_bind(), expire_on_commit=False)
            try:
                begin_write_transaction(independent, self.session.get_bind())
                fresh = independent.scalar(
                    select(TaskRow).where(TaskRow.task_id == self.task.task_id).with_for_update()
                )
                now = utcnow()
                self._validate_lease(fresh, now)
                assert fresh is not None
                fresh.metrics_json = {**(fresh.metrics_json or {}), **snapshot}
                fresh.lease_expires_at = now + timedelta(seconds=self.settings.worker_lease_seconds)
                fresh.updated_at = now
                independent.commit()
            except Exception:
                independent.rollback()
                raise
            finally:
                independent.close()

    def _emit(self, event: str, node: str, payload: dict[str, Any] | None = None) -> None:
        fresh = self.session.scalar(
            select(TaskRow)
            .where(TaskRow.task_id == self.task.task_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if (
            fresh is None
            or fresh.lease_owner != self.worker_id
            or fresh.attempt != self.claimed_attempt
            or fresh.status != "running"
        ):
            raise LeaseLost("Refusing to emit an event after losing the task lease.")
        now = utcnow()
        if fresh.lease_expires_at is None or fresh.lease_expires_at <= now:
            raise LeaseLost("Refusing to emit an event with an expired lease.")
        append_event(self.session, fresh, event=event, node=node, payload=payload or {})
        fresh.metrics_json = self.finish_metrics()
        self.session.commit()
        self.task = fresh

    def start_node(self, node: str, title: str) -> datetime:
        self.check_cancelled()
        from .contract_mapping import contract_stage

        stage = contract_stage(node) or node
        fresh = self.session.get(TaskRow, self.task.task_id)
        fresh.current_node = stage
        fresh.progress = PROGRESS.get(node, fresh.progress)
        fresh.updated_at = utcnow()
        self.session.commit()
        self._emit("node.started", stage, {"title": title, "progress": fresh.progress})
        return utcnow()

    def finish_node(
        self, node: str, started: datetime, summary: dict[str, Any] | None = None
    ) -> None:
        from .contract_mapping import contract_stage

        stage = contract_stage(node) or node
        latency_ms = round((utcnow() - started).total_seconds() * 1000, 2)
        self.node_latencies.append({"node": stage, "latency_ms": latency_ms})
        self._emit(
            "node.finished",
            stage,
            {"summary": summary or {}, "latency_ms": latency_ms},
        )

    def sync_working_memory(self, state: dict[str, Any], node: str) -> None:
        self.check_cancelled()
        key = f"task:{self.task.task_id}:state"
        now = utcnow()
        existing = self.session.scalar(
            select(Memory).where(
                Memory.device_id == self.task.device_id,
                Memory.kind == "working",
                Memory.key == key,
            )
        )
        summary = {
            "task_id": self.task.task_id,
            "trip_id": self.task.trip_id,
            "node": node,
            "repair_count": state.get("repair_count", 0),
            "evidence_count": len(state.get("evidence") or []),
            "has_plan": bool(state.get("plan") or state.get("candidate_plan")),
            "terminal_status": state.get("terminal_status"),
        }
        content = f"工作记忆：任务 {self.task.task_id} 当前处于 {node} 节点。"
        if existing:
            existing.content = content
            existing.structured_json = summary
            existing.source = "agent_working_state"
            existing.source_ref = f"task:{self.task.task_id}:{node}"
            existing.updated_at = now
            existing.last_used_at = now
            from .memory_service import _upsert_vector

            _upsert_vector(self.session, existing, now)
        else:
            create_memory_in_session(
                self.session,
                device_id=self.task.device_id,
                session_id=self.task.session_id,
                payload=MemoryCreate(
                    kind="working",
                    key=key,
                    content=content,
                    structured=summary,
                    source="agent_working_state",
                    source_ref=f"task:{self.task.task_id}:{node}",
                    confidence=1.0,
                    consent=True,
                    status="active",
                    trip_id=self.task.trip_id,
                ),
                memory_enabled=True,
                max_rows=self.settings.max_memory_rows,
            )
        self.session.flush()

    def finish_metrics(self) -> dict[str, Any]:
        elapsed = round((utcnow() - self.started_at).total_seconds() * 1000, 2)
        budget_metrics = self.budget.snapshot()
        return {
            **budget_metrics,
            "total_latency_ms": elapsed,
            "node_latencies": self.node_latencies,
            "attempt": self.task.attempt,
            "cache_hit_rate": round(
                budget_metrics["tool_cache_hits"]
                / max(
                    budget_metrics["tool_cache_hits"] + budget_metrics["tool_cache_misses"],
                    1,
                ),
                4,
            ),
            "budget": {
                "max_tool_calls": self.settings.max_tool_calls,
                "max_model_calls": self.settings.llm_max_calls_per_task,
                "max_total_tokens": self.settings.llm_max_total_tokens_per_task,
                "tool_timeout_seconds": self.settings.tool_timeout_seconds,
                "model_timeout_seconds": self.settings.llm_timeout_seconds,
                "task_timeout_seconds": self.settings.worker_task_timeout_seconds,
            },
        }

    def close(self) -> None:
        if self.multi_agent is None:
            return
        try:
            self.multi_agent.close()
        except Exception:  # noqa: BLE001 - cleanup must not mask task outcome
            return


def _evidence_rows(session: Session, evidence_ids: list[str]) -> list[dict[str, Any]]:
    if not evidence_ids:
        return []
    rows = list(
        session.scalars(
            select(EvidenceItem)
            .where(EvidenceItem.evidence_id.in_(evidence_ids))
            .order_by(EvidenceItem.created_at, EvidenceItem.evidence_id)
        ).all()
    )
    return [ProviderHub.evidence_to_dict(row) for row in rows]


def _select_candidates_for_day(
    state: TripGraphState, runtime: GraphRuntime
) -> tuple[list[list[dict[str, Any]]], dict[str, Any]]:
    brief = state["brief"]
    candidates = list(state.get("candidates") or [])
    dates = list(brief.get("dates") or trip_dates(brief))
    by_id = {candidate["evidence_id"]: candidate for candidate in candidates}
    hub = runtime.provider_hub
    llm: LLMPlanResult | None = None
    agent_day_details: list[dict[str, Any]] = []
    overall_suggestions = ""
    multi_agent_context = state.get("multi_agent_context")
    if multi_agent_context and runtime.multi_agent is not None:
        reservation = _reserve_multi_agent_budget(runtime, model_calls=1, tool_calls=0)
        started = time.perf_counter()
        success = False
        try:
            if reservation is None:
                raise MultiAgentError("PlannerAgent 模型预算不足。")
            planner_runner = getattr(
                runtime.multi_agent,
                "run_planner_sync",
                runtime.multi_agent.run_planner,
            )
            planner_result = planner_runner(brief, multi_agent_context)
            choices = planner_result.selection_choices(candidates, dates)
            agent_day_details = list(planner_result.daily_attractions)
            overall_suggestions = planner_result.overall_suggestions
            llm = LLMPlanResult(
                provider="hello_agents_multi_agent",
                status="sourced",
                choices=choices,
                calls=1,
                tokens=sum(reservation[0]),
                latency_ms=(time.perf_counter() - started) * 1000,
            )
            success = True
        except Exception as exc:  # noqa: BLE001 - fall back to the bounded direct planner
            hub._record_error("hello_agents_planner", exc)
            hub.metrics["warnings"].append(
                "PlannerAgent 执行失败，已回退到现有受约束模型规划器；未暴露原始错误。"
            )
        finally:
            if reservation is not None:
                _finish_multi_agent_budget(
                    runtime,
                    reservation,
                    success=success,
                    latency_ms=(time.perf_counter() - started) * 1000,
                )
    if llm is None:
        llm = hub.maybe_plan_with_llm(brief=brief, candidates=candidates, dates=dates)
    llm_info = {
        "provider": llm.provider,
        "status": llm.status,
        "calls": llm.calls,
        "tokens": llm.tokens,
        "latency_ms": round(llm.latency_ms, 2),
        "error": llm.warning,
    }
    if agent_day_details:
        llm_info["agent_day_details"] = agent_day_details
    if overall_suggestions:
        llm_info["overall_suggestions"] = overall_suggestions
    if llm.warning:
        hub.metrics["warnings"].append(llm.warning)
    must_names = {str(name).strip().lower() for name in brief.get("must_visit") or []}
    ordered_candidates = sorted(
        candidates,
        key=lambda item: (
            0 if any(str(item.get("name") or "").lower() == name for name in must_names) else 1,
            item.get("name", ""),
        ),
    )
    llm_valid = (
        llm.provider in {"openai_compatible", "hello_agents_multi_agent"}
        and llm.status == "sourced"
        and len(llm.choices) == len(dates)
        and [choice.get("date") for choice in llm.choices] == dates
    )
    if llm_valid:
        selected_days: list[list[dict[str, Any]]] = []
        selected_ids: set[str] = set()
        for choice in llm.choices:
            day_items = [
                by_id[ev_id]
                for ev_id in choice.get("evidence_ids") or []
                if ev_id in by_id and ev_id not in selected_ids
            ]
            selected_days.append(day_items)
            selected_ids.update(item["evidence_id"] for item in day_items)
        present_names = {
            str(item.get("name") or "").lower() for day in selected_days for item in day
        }
        if not all(
            any(name in present or present in name for present in present_names)
            for name in must_names
        ):
            llm_valid = False
        else:
            # Ensure each date has at least one candidate.
            if any(not day for day in selected_days):
                llm_valid = False
            else:
                for day in selected_days:
                    for candidate in ordered_candidates:
                        if len(day) >= 3:
                            break
                        if candidate["evidence_id"] not in selected_ids:
                            day.append(candidate)
                            selected_ids.add(candidate["evidence_id"])
    if not llm_valid:
        selected_days = [[] for _ in dates]
        ordered = ordered_candidates
        pace = str(brief.get("pace") or "balanced").lower()
        capacity = 4 if pace in {"fast", "intensive", "紧凑"} else 3
        cursor = 0
        for day_index, day in enumerate(selected_days):
            remaining = max(len(ordered) - cursor, 0)
            remaining_days = max(len(selected_days) - day_index, 1)
            take = min(capacity, max(1, (remaining + remaining_days - 1) // remaining_days))
            for offset in range(take):
                candidate = ordered[(cursor + offset) % len(ordered)] if ordered else None
                if candidate:
                    if candidate not in day:
                        day.append(candidate)
            cursor += take
            # Put required names that might have fallen past capacity onto the current day.
            for candidate in ordered:
                name = str(candidate.get("name") or "").lower()
                if any(name == required for required in must_names):
                    already = any(
                        item["evidence_id"] == candidate["evidence_id"]
                        for previous in selected_days[: day_index + 1]
                        for item in previous
                    )
                    if not already and len(day) < capacity + 2:
                        day.append(candidate)
        if llm_info["provider"] in {"openai_compatible", "hello_agents_multi_agent"}:
            llm_info["status"] = "fallback_validation_failed"
            hub.metrics["warnings"].append(
                "规划 Agent/模型候选选择未通过确定性约束校验，改用本地确定性选择器。"
            )
    return selected_days, llm_info


def _schedule_day(
    day_items: list[dict[str, Any]],
    *,
    day_index: int,
    date_value: str,
    brief: dict[str, Any],
    hub: ProviderHub,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    total_days = max(len(trip_dates(brief)), day_index)
    start_window, end_window = daily_window(brief, day_index=day_index, total_days=total_days)
    cursor = start_window
    plan_items: list[dict[str, Any]] = []
    legs: list[dict[str, Any]] = []
    route_mode = requested_route_mode(brief)
    route_city = str(brief.get("destination") or "")
    for index, candidate in enumerate(day_items):
        candidate_for_lock = {
            "name": candidate.get("name"),
            "place_id": candidate.get("place_id"),
            "evidence_id": candidate.get("evidence_id"),
            "item_id": f"item_{candidate.get('evidence_id')}",
        }
        item = {
            "item_id": f"item_{candidate['evidence_id']}",
            "name": candidate["name"],
            "category": candidate.get("category", "sight"),
            "day": day_index,
            "duration_minutes": int(candidate.get("duration_minutes") or 90),
            "evidence_id": candidate["evidence_id"],
            "place_id": candidate.get("place_id"),
            "address": candidate.get("address") or candidate.get("area") or "",
            "coordinates": candidate.get("coordinates"),
            "price": candidate.get("price"),
            "price_status": candidate.get("price_status", "unknown"),
            "locked": bool(candidate.get("locked"))
            or any(
                _lock_role(lock) not in {"arrival", "departure", "date", "day"}
                and _item_matches_lock(candidate_for_lock, lock)
                for lock in brief.get("locked_items") or []
            ),
            "provider": candidate.get("provider"),
            "evidence_status": candidate.get("status"),
            "basis": candidate.get("description") or candidate.get("address") or "",
            "image_url": candidate.get("image_url"),
            "image_thumb_url": candidate.get("image_thumb_url"),
            "image_credit": candidate.get("image_credit"),
            "image_source_url": candidate.get("image_source_url"),
            "accessibility_features": candidate.get("accessibility_features"),
            "dietary_tags": candidate.get("dietary_tags"),
        }
        if index > 0:
            leg = hub.estimate_route(
                plan_items[-1],
                candidate,
                date_value,
                mode=route_mode,
                city=route_city,
            )
            legs.append(
                {
                    "from": plan_items[-1]["name"],
                    "to": candidate["name"],
                    "from_evidence_id": plan_items[-1]["evidence_id"],
                    "to_evidence_id": candidate["evidence_id"],
                    **leg,
                }
            )
            cursor += int(leg.get("duration_minutes") or 40)
        item["start_time"] = hhmm_from_minutes(cursor)
        cursor += item["duration_minutes"]
        # Never silently truncate to the daily/arrival window. The validator
        # will flag outside_daily_window and repair_plan must explicitly shrink
        # and log the new duration before a plan can pass.
        item["end_time"] = hhmm_from_minutes(min(cursor, 23 * 60 + 59))
        plan_items.append(item)
    return (
        {"date": date_value, "day": day_index, "items": plan_items, "transport_legs": legs},
        legs,
    )


def _make_plan(
    state: TripGraphState,
    runtime: GraphRuntime,
    selected_days: list[list[dict[str, Any]]],
    llm_info: dict[str, Any],
) -> dict[str, Any]:
    brief = state["brief"]
    dates = list(brief.get("dates") or trip_dates(brief))
    agent_days = {
        str(detail.get("date")): detail
        for detail in llm_info.get("agent_day_details") or []
        if isinstance(detail, dict) and detail.get("date")
    }
    weather_by_date = {
        str(item.get("date")): item
        for item in (state.get("multi_agent_context") or {}).get("weather_forecasts") or []
        if isinstance(item, dict) and item.get("date")
    }
    days: list[dict[str, Any]] = []
    for index, (date_value, items) in enumerate(zip(dates, selected_days, strict=True), start=1):
        day, _ = _schedule_day(
            items,
            day_index=index,
            date_value=date_value,
            brief=brief,
            hub=runtime.provider_hub,
        )
        detail = agent_days.get(date_value) or {}
        _enrich_day_items_with_planner_detail(day["items"], detail)
        description = str(detail.get("description") or "").strip()
        hotel = detail.get("hotel") if isinstance(detail.get("hotel"), dict) else {}
        transportation = str(detail.get("transportation") or "").strip()
        accommodation = str(detail.get("accommodation") or "").strip()
        summary_lines: list[str] = []
        if description:
            summary_lines.append(description)
        if transportation:
            summary_lines.append(f"交通安排：{transportation}")
        summary_lines.extend(
            line
            for meal in detail.get("meals") or []
            if isinstance(meal, dict)
            for line in (_format_planner_meal(meal),)
            if line
        )
        hotel_line = _format_planner_hotel(hotel, accommodation)
        if hotel_line:
            summary_lines.append(hotel_line)
        weather = weather_by_date.get(date_value)
        if weather:
            weather_parts = [
                str(weather.get("day_weather") or "").strip(),
                (
                    f"{weather.get('night_temp')}~{weather.get('day_temp')}℃"
                    if weather.get("night_temp") is not None and weather.get("day_temp") is not None
                    else ""
                ),
                " ".join(
                    part
                    for part in (
                        str(weather.get("wind_direction") or "").strip(),
                        str(weather.get("wind_power") or "").strip(),
                    )
                    if part
                ),
            ]
            weather_text = "，".join(part for part in weather_parts if part)
            if weather_text:
                summary_lines.append(f"天气：{weather_text}")
        if not summary_lines:
            summary_lines.extend(
                _fallback_day_summary_lines(
                    brief=brief,
                    items=day["items"],
                    weather=weather,
                )
            )
        route_names = [
            str(item.get("name") or "").strip()
            for item in day["items"]
            if str(item.get("name") or "").strip()
        ]
        title_subject = " → ".join(route_names[:3]) if route_names else description[:32]
        day["title"] = f"第 {index} 天" + (f" · {title_subject}" if title_subject else "")
        day["summary"] = "\n".join(summary_lines)[:2000]
        days.append(day)
    overall_suggestions = str(llm_info.get("overall_suggestions") or "").strip()
    if not overall_suggestions:
        overall_suggestions = _fallback_overall_suggestions(
            brief=brief,
            days=days,
            weather_by_date=weather_by_date,
        )
    return {
        "plan_id": new_id("plan"),
        "trip_id": state["trip_id"],
        "status": "draft",
        "title": (
            f"{str(brief.get('origin') or '').strip()}出发 · "
            if str(brief.get("origin") or "").strip()
            else ""
        )
        + f"{brief.get('destination')} {len(dates)} 日行程",
        "destination": brief.get("destination"),
        "start_date": brief.get("start_date"),
        "end_date": brief.get("end_date"),
        "travelers": brief.get("travelers"),
        "currency": brief.get("currency", "CNY"),
        "brief": brief,
        "days": days,
        "budget": None,
        "warnings": [],
        "evidence_ids": [item["evidence_id"] for day in days for item in day["items"]],
        "memory_context_ids": [
            hit["memory"]["memory_id"] for hit in state.get("memory_context") or []
        ],
        "generation": {
            "planner_provider": llm_info.get("provider", "deterministic_local"),
            "planner_status": llm_info.get("status", "demo"),
            "overall_suggestions": overall_suggestions[:6000],
            "is_realtime": False,
        },
        "generated_at": utcnow().isoformat(),
    }


def _time_band(value: str) -> str:
    try:
        hour = int(str(value).split(":", 1)[0])
    except (TypeError, ValueError):
        return "时间待定"
    if hour <= 10:
        return "上午"
    if hour <= 13:
        return "午间"
    if hour <= 17:
        return "下午"
    return "晚上"


def _fallback_day_summary_lines(
    *,
    brief: dict[str, Any],
    items: list[dict[str, Any]],
    weather: dict[str, Any] | None,
) -> list[str]:
    destination = str(brief.get("destination") or "目的地").strip()
    scheduled = [
        f"{_time_band(str(item.get('start_time') or ''))} "
        f"{item.get('start_time', '')}–{item.get('end_time', '')} "
        f"游览{item.get('name', '景点')}"
        for item in sorted(items, key=lambda value: str(value.get("start_time") or ""))
    ]
    lines: list[str] = []
    if scheduled:
        lines.append("今日时间安排：" + "；".join(scheduled) + "。")
    lines.append(
        "餐饮建议：早餐在住宿附近解决；午餐优先选择当天景点周边、无需大幅折返的本地餐馆；"
        "晚餐可回到住宿片区，按预算和排队情况灵活选择。价格为估算，以到店为准。"
    )
    transport = "、".join(str(item) for item in brief.get("transport_modes") or []) or str(
        brief.get("transport") or "公共交通 + 步行"
    )
    lines.append(f"交通建议：市内以{transport}为主，跨景点移动预留 20–45 分钟机动时间。")
    accommodation = str(brief.get("accommodation") or "").strip()
    lines.append(
        f"住宿建议（晚上入住）：{accommodation or destination + '市中心、靠近地铁且方便次日出发的区域'}。"
    )
    if weather:
        lines.append(
            "天气："
            + "，".join(
                part
                for part in (
                    str(weather.get("day_weather") or "").strip(),
                    (
                        f"{weather.get('night_temp')}~{weather.get('day_temp')}℃"
                        if weather.get("night_temp") is not None
                        and weather.get("day_temp") is not None
                        else ""
                    ),
                )
                if part
            )
        )
    return lines


def _fallback_overall_suggestions(
    *,
    brief: dict[str, Any],
    days: list[dict[str, Any]],
    weather_by_date: dict[str, dict[str, Any]],
) -> str:
    origin = str(brief.get("origin") or "出发地").strip()
    destination = str(brief.get("destination") or "目的地").strip()
    travelers = int(brief.get("travelers") or brief.get("traveler_count") or 1)
    budget = brief.get("budget_total")
    budget_text = f"约 ¥{budget}" if budget not in (None, "") else "尚未确定，建议出发前补齐"
    route_text = "；".join(
        f"第 {day.get('day', index)} 天 "
        + " → ".join(str(item.get("name") or "景点") for item in day.get("items") or [])
        for index, day in enumerate(days, start=1)
    )
    transport_modes = list(brief.get("transport_modes") or [])
    transport_text = "、".join(str(item) for item in transport_modes) or str(
        brief.get("transport") or "公共交通 + 步行"
    )
    weather_values = list(weather_by_date.values())
    if weather_values:
        temperatures = [
            int(value)
            for item in weather_values
            for value in (item.get("night_temp"), item.get("day_temp"))
            if value not in (None, "")
        ]
        weather_text = (
            f"出行期间约有 {weather_values[0].get('day_weather') or '多云'}，"
            + (f"气温约 {min(temperatures)}–{max(temperatures)}℃，" if temperatures else "")
            + "按早晚温差准备外套、舒适步行鞋和雨具。"
        )
    else:
        weather_text = "出发前 3 天查看实时天气，按早晚温差准备外套和舒适步行鞋。"

    return "\n\n".join(
        [
            (
                "【行程策略】\n"
                f"这是从{origin}前往{destination}的 {len(days)} 天 {travelers} 人行程。"
                f"{route_text}。路线按片区串联，减少折返；每天保留用餐和休息弹性，遇到闭馆或天气变化时优先替换同片区项目。"
            ),
            (
                "【往返与市内交通】\n"
                f"跨城可选高铁、火车或飞机，优先级应结合出发时间、行李和实时票价决定；"
                "票价与班次必须在 12306、航司或购票平台实时核实。"
                f"市内主要使用{transport_text}，为换乘和步行预留缓冲。"
            ),
            (
                "【预算说明】\n"
                f"总预算为{budget_text}，建议按往返交通、住宿、餐饮、门票活动、市内交通、购物机动和应急预留七类拆分。"
                "本页金额为规划估算，不代表实时票价；未确认的项目请在出发前复核。"
            ),
            (
                "【预约与避坑】\n"
                "热门博物馆、宫殿、景区和演出通常需要实名预约，务必通过官方小程序或官网确认开放日和入场时段；"
                "景区周边餐饮先看明码标价，不把多个跨区景点硬塞进同一天。"
            ),
            ("【天气与穿衣】\n" + weather_text),
        ]
    )


def _enrich_day_items_with_planner_detail(
    items: list[dict[str, Any]],
    detail: dict[str, Any],
) -> None:
    raw_attractions = [
        item
        for item in detail.get("attractions") or []
        if isinstance(item, dict) and str(item.get("name") or "").strip()
    ]
    for item in items:
        name = str(item.get("name") or "").strip().casefold()
        matched = next(
            (
                candidate
                for candidate in raw_attractions
                if name
                and (
                    str(candidate.get("name") or "").strip().casefold() == name
                    or str(candidate.get("name") or "").strip().casefold() in name
                    or name in str(candidate.get("name") or "").strip().casefold()
                )
            ),
            None,
        )
        if matched is None:
            continue
        notes: list[str] = []
        description = str(
            matched.get("description") or matched.get("tips") or matched.get("reason") or ""
        ).strip()
        if description:
            notes.append(description)
        visit_duration = matched.get("visit_duration") or matched.get("duration_minutes")
        if visit_duration not in (None, ""):
            notes.append(f"建议游览约 {visit_duration} 分钟")
        ticket_price = matched.get("ticket_price")
        if ticket_price not in (None, ""):
            notes.append(f"参考门票约 ¥{ticket_price}（以官方实时信息为准）")
        best_time = str(matched.get("best_time") or "").strip()
        if best_time:
            notes.append(f"建议时段：{best_time}")
        if notes:
            item["basis"] = "\n".join(notes)
        if item.get("price") is None:
            numeric_ticket = _numeric_value(ticket_price)
            if numeric_ticket is not None:
                item["price"] = numeric_ticket
                item["price_status"] = "estimated"
        planner_category = str(matched.get("category") or "").strip()
        if planner_category:
            item["planner_category"] = planner_category


def _numeric_value(value: Any) -> float | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    matched = re.search(r"\d+(?:\.\d+)?", str(value))
    return float(matched.group(0)) if matched else None


def _format_planner_meal(meal: dict[str, Any]) -> str:
    name = str(meal.get("name") or "").strip()
    description = str(meal.get("description") or "").strip()
    if not name and not description:
        return ""
    raw_type = str(meal.get("type") or "").strip().lower()
    type_label = {
        "breakfast": "早餐",
        "lunch": "午餐",
        "dinner": "晚餐",
        "snack": "加餐",
    }.get(raw_type, "餐饮")
    time_label = {
        "breakfast": "约 08:00",
        "lunch": "约 12:00",
        "dinner": "约 18:00",
        "snack": "约 15:00",
    }.get(raw_type, "")
    label = f"{type_label}建议" + (f"（{time_label}）" if time_label else "")
    cost = meal.get("estimated_cost")
    cost_text = f"（约 ¥{cost}）" if cost not in (None, "") else ""
    body = name or "灵活选择当地餐馆"
    if description:
        body += f" — {description}"
    return f"{label}：{body}{cost_text}"


def _format_planner_hotel(hotel: dict[str, Any], accommodation: str) -> str:
    name = str(hotel.get("name") or "").strip()
    if not name and not accommodation:
        return ""
    head_parts = [part for part in (name, accommodation) if part]
    head = " / ".join(dict.fromkeys(head_parts)) if head_parts else "住宿建议"
    details: list[str] = []
    for field, label in (
        ("area", "区域"),
        ("type", "类型"),
        ("price_range", "价格区间"),
        ("estimated_cost", "预估"),
        ("rating", "评分"),
        ("distance", "位置"),
        ("description", "理由"),
        ("why", "理由"),
    ):
        value = hotel.get(field)
        if value in (None, ""):
            continue
        text = str(value).strip()
        if label == "预估" and isinstance(value, (int, float)):
            text = f"¥{text}"
        if label == "理由" and any(existing.startswith("理由：") for existing in details):
            continue
        details.append(f"{label}：{text}")
    return f"住宿建议（晚上入住）：{head}" + (f"（{'；'.join(details)}）" if details else "")


def _memory_scope_context(brief: dict[str, Any]) -> dict[str, Any]:
    city = str(brief.get("destination") or "").strip()
    contract = brief.get("_contract_brief") or {}
    contract_brief = contract.get("brief") if isinstance(contract, dict) else {}
    destinations = (contract_brief or {}).get("destinations") or []
    city_code = ""
    if destinations and isinstance(destinations[0], dict):
        city_code = str(destinations[0].get("city_code") or "")
    context: dict[str, Any] = {}
    if city:
        context["city"] = city
    if city_code:
        context["city_code"] = city_code
    if brief.get("start_date"):
        context["date"] = str(brief.get("start_date"))
    return context


def _apply_memory_context(
    brief: dict[str, Any], memories: list[dict[str, Any]]
) -> tuple[dict[str, Any], list[str]]:
    """Merge consented recalled facts without overwriting explicit trip input."""

    enriched = copy.deepcopy(brief)
    applied: list[str] = []
    list_fields = (
        "preferences",
        "avoid",
        "must_visit",
        "accessibility",
        "dietary",
        "hard_constraints",
        "transport_modes",
    )
    scalar_fields = ("pace", "transport", "accommodation", "budget_total")
    for hit in memories:
        memory = hit.get("memory") if isinstance(hit.get("memory"), dict) else hit
        memory_id = str(memory.get("memory_id") or "")
        value = memory.get("structured") or memory.get("value") or {}
        if not isinstance(value, dict) or not value:
            continue
        used = False
        for field in list_fields:
            incoming = value.get(field)
            if incoming is None:
                continue
            values = incoming if isinstance(incoming, list) else [incoming]
            cleaned = [str(item).strip() for item in values if str(item).strip()]
            if not cleaned:
                continue
            if field == "transport_modes":
                target = enriched.setdefault("transport_modes", [])
            else:
                target = enriched.setdefault(field, [])
            if not isinstance(target, list):
                target = []
                enriched[field] = target
            existing = {str(item).strip().lower() for item in target}
            additions = [item for item in cleaned if item.lower() not in existing]
            if additions:
                target.extend(additions)
                used = True
        for field in scalar_fields:
            incoming = value.get(field)
            if incoming is None or incoming == "":
                continue
            # Explicit form input has precedence; defaults are only filled when empty.
            if field == "budget_total":
                if enriched.get(field) is None:
                    enriched[field] = float(incoming)
                    used = True
            elif field == "pace":
                current_pace = str(enriched.get(field) or "").strip().lower()
                if not current_pace or current_pace in {"balanced", "moderate"}:
                    normalized_pace = {
                        "relaxed": "relaxed",
                        "slow": "relaxed",
                        "舒缓": "relaxed",
                        "松弛": "relaxed",
                        "balanced": "balanced",
                        "moderate": "balanced",
                        "适中": "balanced",
                        "intensive": "fast",
                        "fast": "fast",
                        "紧凑": "fast",
                    }.get(str(incoming).strip().lower(), str(incoming).strip())
                    if normalized_pace and normalized_pace != current_pace:
                        enriched[field] = normalized_pace
                        used = True
            elif not enriched.get(field):
                enriched[field] = str(incoming)
                used = True
        if not enriched.get("pace"):
            level = value.get("level") or value.get("pace")
            pace_map = {
                "relaxed": "relaxed",
                "slow": "relaxed",
                "moderate": "balanced",
                "balanced": "balanced",
                "intensive": "fast",
                "fast": "fast",
            }
            if str(level or "").lower() in pace_map:
                enriched["pace"] = pace_map[str(level).lower()]
                used = True
        max_stops = value.get("max_daily_stops")
        if isinstance(max_stops, int) and max_stops > 0:
            constraint = f"每天最多{max_stops}个景点"
            constraints = enriched.setdefault("hard_constraints", [])
            if constraint not in constraints:
                constraints.append(constraint)
                used = True
        if used and memory_id:
            applied.append(memory_id)
    enriched["memory_applied_ids"] = list(dict.fromkeys(applied))
    return enriched, list(dict.fromkeys(applied))


def _reserve_multi_agent_budget(
    runtime: GraphRuntime,
    *,
    model_calls: int,
    tool_calls: int,
) -> tuple[list[int], int] | None:
    model_allocations: list[int] = []
    tool_reservations = 0
    for _ in range(model_calls):
        allocation = runtime.budget.reserve_model(
            runtime.settings.llm_max_output_tokens,
            min_output_tokens=min(64, runtime.settings.llm_max_output_tokens),
        )
        if allocation is None:
            for reserved_tokens in model_allocations:
                runtime.budget.finish(
                    "model",
                    success=False,
                    tokens=reserved_tokens,
                    reserved_tokens=reserved_tokens,
                )
            for _index in range(tool_reservations):
                runtime.budget.finish("tool", success=False)
            return None
        model_allocations.append(allocation)
    for _ in range(tool_calls):
        if not runtime.budget.reserve("tool"):
            for reserved_tokens in model_allocations:
                runtime.budget.finish(
                    "model",
                    success=False,
                    tokens=reserved_tokens,
                    reserved_tokens=reserved_tokens,
                )
            for _index in range(tool_reservations):
                runtime.budget.finish("tool", success=False)
            return None
        tool_reservations += 1
    return model_allocations, tool_reservations


def _finish_multi_agent_budget(
    runtime: GraphRuntime,
    reservation: tuple[list[int], int],
    *,
    success: bool,
    latency_ms: float,
) -> None:
    model_allocations, tool_calls = reservation
    model_latency = latency_ms / max(len(model_allocations), 1)
    tool_latency = latency_ms / max(tool_calls, 1)
    for reserved_tokens in model_allocations:
        runtime.budget.finish(
            "model",
            success=success,
            tokens=reserved_tokens,
            latency_ms=model_latency,
            reserved_tokens=reserved_tokens,
        )
    for _index in range(tool_calls):
        runtime.budget.finish("tool", success=success, latency_ms=tool_latency)


def _multi_agent_evidence(
    runtime: GraphRuntime,
    brief: dict[str, Any],
    context: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    hub = runtime.provider_hub
    destination = str(brief.get("destination") or "")
    dates = list(brief.get("dates") or trip_dates(brief))
    avoid = {str(item).strip().casefold() for item in brief.get("avoid") or []}
    candidates: list[dict[str, Any]] = []
    evidence: list[dict[str, Any]] = []
    for item in context.attractions:
        name = str(item.get("name") or "").strip()
        if not name or any(
            blocked and (blocked in name.casefold() or name.casefold() in blocked)
            for blocked in avoid
        ):
            continue
        normalized = {
            **item,
            "destination": destination,
            "provider": "amap_mcp",
        }
        ev = hub.add_evidence(
            kind="poi",
            provider="amap_mcp",
            status="sourced",
            title=name,
            content=str(
                item.get("address") or f"{name}；由 AttractionSearchAgent 通过高德 MCP 检索。"
            ),
            normalized=normalized,
            source_record_id=item.get("place_id"),
            applicable_dates=dates,
            confidence=0.9,
        )
        candidates.append(
            {
                **item,
                "evidence_id": ev["evidence_id"],
                "category": item.get("category") or "景点",
                "duration_minutes": int(item.get("duration_minutes") or 90),
                "status": "sourced",
                "provider": "amap_mcp",
            }
        )
        evidence.append(ev)
    if not candidates:
        raise MultiAgentError("四 Agent 检索没有产生可核验景点。")

    forecasts = list(context.weather_forecasts or [])
    forecast_dates = [str(item.get("date")) for item in forecasts if item.get("date")]
    weather_ev = hub.add_evidence(
        kind="weather",
        provider="amap_mcp",
        status="sourced",
        title=f"{destination}逐日天气（高德 MCP）",
        content=(
            f"WeatherQueryAgent 通过高德 MCP 查询；可用预报日期 "
            f"{forecast_dates[0] if forecast_dates else '未知'} 至 "
            f"{forecast_dates[-1] if forecast_dates else '未知'}。"
        ),
        normalized={
            "destination": destination,
            "forecast": [
                {
                    "date": item.get("date"),
                    "weather_code": item.get("day_weather"),
                    "temperature_max_c": item.get("day_temp"),
                    "temperature_min_c": item.get("night_temp"),
                    "day_weather": item.get("day_weather"),
                    "night_weather": item.get("night_weather"),
                    "wind_direction": item.get("wind_direction"),
                    "wind_power": item.get("wind_power"),
                }
                for item in forecasts
            ],
        },
        source_url=None,
        applicable_dates=[date for date in dates if date in set(forecast_dates)] or forecast_dates,
        confidence=0.8,
    )
    evidence.append(weather_ev)
    missing_forecast_dates = [date for date in dates if date not in set(forecast_dates)]
    if missing_forecast_dates:
        hub.budget.record_warning(
            "高德天气预报未覆盖全部出行日期："
            + "、".join(missing_forecast_dates)
            + "；缺口保持未核实。"
        )

    for hotel in list(context.hotels or [])[:8]:
        name = str(hotel.get("name") or "").strip()
        if not name:
            continue
        ev = hub.add_evidence(
            kind="poi",
            provider="amap_mcp",
            status="sourced",
            title=f"酒店：{name}",
            content=str(hotel.get("address") or f"{name}；由 HotelAgent 通过高德 MCP 检索。"),
            normalized={**hotel, "destination": destination, "role": "hotel"},
            source_record_id=hotel.get("place_id"),
            applicable_dates=dates,
            confidence=0.8,
        )
        evidence.append(ev)
    return candidates, evidence


def _run_multi_agent_research(
    runtime: GraphRuntime,
    brief: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]] | None:
    planner = runtime.multi_agent
    if planner is None:
        return None
    started = time.perf_counter()
    reservation: tuple[list[int], int] | None = None
    success = False
    try:
        planner._ensure_agents()
        # Three specialist Agents can each perform a tool-selection call plus a
        # result-summary call; detail enrichment is bounded to four attractions
        # and four hotels, for at most eleven MCP calls in normal operation.
        reservation = _reserve_multi_agent_budget(runtime, model_calls=6, tool_calls=12)
        if reservation is None:
            raise MultiAgentError("四 Agent 模型或工具预算不足。")
        research_runner = getattr(planner, "run_research_sync", planner.run_research)
        context = research_runner(brief)
        candidates, evidence = _multi_agent_evidence(runtime, brief, context)
        success = True
        return candidates, evidence, context.to_dict()
    except Exception as exc:  # noqa: BLE001 - multi-agent is an optional live enhancement
        runtime.provider_hub._record_error("hello_agents_multi_agent", exc)
        runtime.provider_hub.metrics["warnings"].append(
            "四 Agent/MCP 执行失败，已无缝回退到现有高德/天气 provider；未暴露供应商错误或密钥。"
        )
        return None
    finally:
        if reservation is not None:
            _finish_multi_agent_budget(
                runtime,
                reservation,
                success=success,
                latency_ms=(time.perf_counter() - started) * 1000,
            )


def run_trip_graph(
    settings: Settings,
    session: Session,
    task: TaskRow,
    worker_id: str,
    prior_state: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    runtime = GraphRuntime(settings, session, task, worker_id)
    raw_brief = dict(task.request_payload.get("brief") or task.request_payload or {})
    initial: TripGraphState = {
        **(
            {"answers": prior_state.get("answers")}
            if prior_state and prior_state.get("answers")
            else {}
        ),
        "raw_brief": raw_brief,
        "task_id": task.task_id,
        "trip_id": task.trip_id,
        "repair_count": int(prior_state.get("repair_count", 0)) if prior_state else 0,
        "repair_actions": list(prior_state.get("repair_actions") or []) if prior_state else [],
        "validation_history": list(prior_state.get("validation_history") or [])
        if prior_state
        else [],
        "warnings": list(prior_state.get("warnings") or []) if prior_state else [],
    }

    def intake(state: TripGraphState) -> TripGraphState:
        started = runtime.start_node("intake", "解析旅行简报与必填约束")
        brief = normalize_brief(state["raw_brief"], state.get("answers"))
        questions = missing_questions(brief)
        runtime.sync_working_memory(state, "intake")
        runtime.finish_node(
            "intake",
            started,
            {"missing_count": len(questions), "destination": brief.get("destination")},
        )
        return {
            "brief": brief,
            "missing_questions": questions,
            "needs_clarification": bool(questions),
        }

    def clarify(state: TripGraphState) -> TripGraphState:
        started = runtime.start_node("clarify", "等待必要澄清信息")
        runtime.sync_working_memory(state, "clarify")
        runtime.finish_node("clarify", started, {"question_count": len(state["missing_questions"])})
        return {}

    def context_build(state: TripGraphState) -> TripGraphState:
        started = runtime.start_node("context_build", "检索设备长期记忆并编译上下文")
        brief = state["brief"]
        query = " ".join(
            [
                str(brief.get("destination") or ""),
                *[str(item) for item in brief.get("preferences") or []],
                str(brief.get("pace") or ""),
                str(brief.get("transport") or ""),
                str(brief.get("accommodation") or ""),
            ]
        ).strip()
        memories = (
            retrieve_context_memories(
                session,
                device_id=task.device_id,
                query=query,
                default_enabled=settings.memory_default_enabled,
                scope_context=_memory_scope_context(brief),
            )
            if query
            else []
        )
        enriched_brief, _applied = _apply_memory_context(brief, memories)
        state = {**state, "brief": enriched_brief, "memory_context": memories}
        runtime.sync_working_memory(state, "context_build")
        runtime.finish_node("context_build", started, {"memory_count": len(memories)})
        return {"brief": enriched_brief, "memory_context": memories}

    def research(state: TripGraphState) -> TripGraphState:
        started = runtime.start_node("research", "检索候选地点与天气证据")
        brief = state["brief"]
        multi_agent_result = _run_multi_agent_research(runtime, brief)
        if multi_agent_result is not None:
            candidates, evidence, multi_agent_context = multi_agent_result
            runtime.check_cancelled()
            warnings = list(
                dict.fromkeys(
                    [*state.get("warnings", []), *runtime.provider_hub.metrics["warnings"]]
                )
            )
            providers = settings.provider_summary()
            runtime.sync_working_memory({**state, "evidence": evidence}, "research")
            runtime.finish_node(
                "research",
                started,
                {
                    "agent_count": 3,
                    "agent_roles": [
                        "AttractionSearchAgent",
                        "WeatherQueryAgent",
                        "HotelAgent",
                    ],
                    "candidate_count": len(candidates),
                    "evidence_count": len(evidence),
                    "map_provider": providers["maps"]["active_provider"],
                    "mcp_server": "amap_mcp_server",
                },
            )
            return {
                "candidates": candidates,
                "evidence": evidence,
                "evidence_ids": [item["evidence_id"] for item in evidence],
                "warnings": warnings,
                "provider_info": providers,
                "multi_agent_context": multi_agent_context,
            }
        # These three research dependencies are independent. Each branch owns its
        # SQLAlchemy Session so SQLite/PostgreSQL connections are never shared
        # across threads; deterministic merge order keeps output reproducible.
        # Worker threads never touch the main planning Session: writes are
        # short-lived, fenced and serialized; budget commits happen on the main
        # thread through an acknowledgement queue.
        from concurrent.futures import ThreadPoolExecutor

        bind = session.get_bind()
        budget_events: queue.Queue[tuple[dict[str, Any], threading.Event, dict[str, Any]]] = (
            queue.Queue()
        )

        def persist_from_worker_thread(snapshot: dict[str, Any]) -> None:
            acknowledged = threading.Event()
            outcome: dict[str, Any] = {"error": None}
            budget_events.put((dict(snapshot), acknowledged, outcome))
            if not acknowledged.wait(timeout=max(5.0, float(settings.tool_timeout_seconds))):
                raise RuntimeError("budget_persistence_timeout")
            if outcome["error"] is not None:
                raise outcome["error"]

        def run_branch(method_name: str, branch_brief: dict[str, Any]) -> list[dict[str, Any]]:
            with Session(bind=bind, expire_on_commit=False) as branch_session:
                branch_hub = ProviderHub(
                    settings,
                    branch_session,
                    device_id=task.device_id,
                    session_id=task.session_id,
                    trip_id=task.trip_id,
                    task_id=task.task_id,
                    budget=runtime.budget,
                    write_lock=runtime.write_lock,
                    commit_writes=True,
                )
                output = getattr(branch_hub, method_name)(branch_brief)
                branch_session.commit()
                return output

        previous_budget_callback = runtime.budget.replace_persist_callback(
            persist_from_worker_thread
        )
        persist_error: Exception | None = None

        def drain_budget_events() -> None:
            nonlocal persist_error
            while True:
                try:
                    snapshot, acknowledged, outcome = budget_events.get_nowait()
                except queue.Empty:
                    return
                try:
                    if persist_error is not None:
                        raise persist_error
                    runtime._persist_budget_snapshot(snapshot)
                except Exception as exc:  # noqa: BLE001
                    persist_error = persist_error or exc
                    outcome["error"] = exc
                finally:
                    acknowledged.set()

        futures: list[Any] = []
        try:
            with ThreadPoolExecutor(
                max_workers=max(1, min(3, settings.tool_concurrency)),
                thread_name_prefix="research",
            ) as pool:
                futures = [
                    pool.submit(run_branch, "discover_pois", copy.deepcopy(brief)),
                    pool.submit(run_branch, "weather", copy.deepcopy(brief)),
                ]
                pending = set(futures)
                while pending:
                    drain_budget_events()
                    _done, pending = wait(
                        pending,
                        timeout=0.02,
                        return_when=FIRST_COMPLETED,
                    )
                drain_budget_events()
        finally:
            runtime.budget.replace_persist_callback(previous_budget_callback)
            session.rollback()
        if persist_error is not None:
            raise persist_error
        discover_future, weather_future = futures
        candidates = discover_future.result()
        weather_evidence = weather_future.result()
        runtime.check_cancelled()
        runtime.provider_hub.metrics["warnings"] = list(
            dict.fromkeys(runtime.provider_hub.metrics["warnings"])
        )
        evidence = list(candidates) + weather_evidence
        warnings = list(
            dict.fromkeys([*state.get("warnings", []), *runtime.provider_hub.metrics["warnings"]])
        )
        providers = settings.provider_summary()
        runtime.sync_working_memory({**state, "evidence": evidence}, "research")
        runtime.finish_node(
            "research",
            started,
            {
                "candidate_count": len(candidates),
                "evidence_count": len(evidence),
                "map_provider": providers["maps"]["active_provider"],
            },
        )
        return {
            "candidates": candidates,
            "evidence": evidence,
            "evidence_ids": [item["evidence_id"] for item in evidence],
            "warnings": warnings,
            "provider_info": providers,
            "multi_agent_context": None,
        }

    def planner(state: TripGraphState) -> TripGraphState:
        started = runtime.start_node("planner", "PlannerAgent 整合景点、天气与酒店建议")
        selected_days, llm_info = _select_candidates_for_day(state, runtime)
        selected_days = runtime.provider_hub.enrich_places_with_photos(
            selected_days,
            str(state["brief"].get("destination") or ""),
        )
        plan = _make_plan(state, runtime, selected_days, llm_info)
        warnings = list(
            dict.fromkeys([*state.get("warnings", []), *runtime.provider_hub.metrics["warnings"]])
        )
        plan["warnings"] = warnings
        runtime.sync_working_memory({**state, "plan": plan}, "planner")
        runtime.finish_node(
            "planner",
            started,
            {
                "day_count": len(plan["days"]),
                "item_count": sum(len(day["items"]) for day in plan["days"]),
                "provider": llm_info["provider"],
                "status": llm_info["status"],
                "agent_roles": (
                    ["PlannerAgent"] if llm_info["provider"] == "hello_agents_multi_agent" else []
                ),
            },
        )
        return {"plan": plan, "plan_draft": plan, "llm_result": llm_info, "warnings": warnings}

    def validate(state: TripGraphState) -> TripGraphState:
        started = runtime.start_node("validate", "执行确定性时间、证据、锁定与路线校验")
        evidence = _evidence_rows(session, state.get("evidence_ids") or [])
        if not evidence:
            evidence = list(state.get("evidence") or [])
        report = validate_plan(state["plan"], state["brief"], evidence)
        history = [
            *state.get("validation_history", []),
            {"repair_round": state.get("repair_count", 0), **report},
        ]
        payload = {
            "passed": report["passed"],
            "hard_failure_count": report["hard_failure_count"],
            "repair_round": state.get("repair_count", 0),
            "codes": [failure["code"] for failure in report["hard_failures"]],
        }
        runtime.finish_node("validate", started, payload)
        if not report["passed"]:
            runtime._emit("validation.failed", "validate", payload)
        return {"validation_report": report, "validation_history": history}

    def repair(state: TripGraphState) -> TripGraphState:
        round_no = int(state.get("repair_count", 0)) + 1
        started = runtime.start_node("repair", f"执行第 {round_no} 轮定点修复")
        plan = copy.deepcopy(state["plan"])
        brief = state["brief"]
        actions = list(state.get("repair_actions") or [])
        if any(
            failure["code"] == "must_visit_missing"
            for failure in state["validation_report"].get("hard_failures", [])
        ):
            plan, added = add_missing_must_visit(plan, brief, state.get("candidates") or [])
            actions.extend(added)
            if added:
                for day in plan.get("days") or []:
                    day["transport_legs"] = []
        repaired, more = repair_plan(
            plan,
            brief,
            state["validation_report"],
            state.get("candidates") or [],
        )
        actions.extend(more)
        candidate_map = {
            candidate["evidence_id"]: candidate for candidate in state.get("candidates") or []
        }
        for day_index, day in enumerate(repaired.get("days") or [], start=1):
            rebuilt_items = []
            for item in day.get("items") or []:
                candidate = candidate_map.get(str(item.get("evidence_id") or ""))
                if candidate:
                    rebuilt_items.append(
                        {
                            **candidate,
                            "name": item["name"],
                            "duration_minutes": int(
                                item.get(
                                    "duration_minutes",
                                    candidate.get("duration_minutes", 90),
                                )
                            ),
                            "locked": bool(item.get("locked", candidate.get("locked", False))),
                        }
                    )
                else:
                    # A user-provided replacement keeps its own evidence-backed item.
                    rebuilt_items.append(
                        {
                            "name": item["name"],
                            "evidence_id": item.get("evidence_id"),
                            "category": item.get("category", "sight"),
                            "duration_minutes": item.get("duration_minutes", 90),
                            "price": item.get("price"),
                            "price_status": item.get("price_status", "unknown"),
                            "provider": item.get("provider"),
                            "status": item.get("evidence_status"),
                            "locked": item.get("locked", False),
                        }
                    )
            scheduled, _ = _schedule_day(
                rebuilt_items,
                day_index=day_index,
                date_value=day["date"],
                brief=brief,
                hub=runtime.provider_hub,
            )
            day["items"] = scheduled["items"]
            day["transport_legs"] = scheduled["transport_legs"]
        repaired["warnings"] = list(
            dict.fromkeys(
                [*repaired.get("warnings", []), *runtime.provider_hub.metrics["warnings"]]
            )
        )
        repair_count = round_no
        runtime.sync_working_memory(
            {**state, "plan": repaired, "repair_count": repair_count}, "repair"
        )
        runtime.finish_node(
            "repair",
            started,
            {"repair_round": repair_count, "action_count": len(set(actions))},
        )
        return {
            "plan": repaired,
            "plan_draft": repaired,
            "repair_count": repair_count,
            "repair_actions": list(dict.fromkeys(actions)),
            "warnings": repaired["warnings"],
        }

    def budget(state: TripGraphState) -> TripGraphState:
        started = runtime.start_node("budget", "确定性计算七类预算与未知金额")
        plan = copy.deepcopy(state["plan"])
        plan["budget"] = calculate_budget(state["brief"], day_items=plan.get("days") or [])
        gate = validate_budget_gate(plan)
        plan["warnings"] = list(
            dict.fromkeys(
                [
                    *plan.get("warnings", []),
                    *plan["budget"].get("warnings", []),
                    *gate.get("warnings", []),
                ]
            )
        )
        runtime.sync_working_memory({**state, "plan": plan}, "budget")
        runtime.finish_node(
            "budget",
            started,
            {
                "status": plan["budget"]["status"],
                "unknown_count": plan["budget"]["unknown_count"],
                "total_known_max": plan["budget"]["total_known_max"],
                "gate_passed": gate["passed"],
            },
        )
        return {"plan": plan, "budget_gate": gate}

    def finalize(state: TripGraphState) -> TripGraphState:
        started = runtime.start_node("finalize", "整理计划快照与来源")
        plan = copy.deepcopy(state["plan"])
        validation = copy.deepcopy(state["validation_report"])
        budget_gate = state.get("budget_gate") or {"passed": False}
        if not budget_gate.get("passed"):
            validation["passed"] = False
            validation.setdefault("hard_failures", []).extend(budget_gate.get("hard_failures", []))
        evidence = _evidence_rows(
            session,
            list(dict.fromkeys([*state.get("evidence_ids", []), *plan.get("evidence_ids", [])])),
        )
        # Include weather evidence even though it is not a POI field reference.
        all_ids = list(
            dict.fromkeys(
                [
                    *plan.get("evidence_ids", []),
                    *(ev["evidence_id"] for ev in state.get("evidence") or []),
                ]
            )
        )
        evidence = _evidence_rows(session, all_ids)
        plan["evidence"] = evidence
        plan["validation"] = validation
        plan["warnings"] = list(
            dict.fromkeys([*plan.get("warnings", []), *validation.get("warnings", [])])
        )
        plan["provider_info"] = state.get("provider_info") or settings.provider_summary()
        plan["repair_count"] = int(state.get("repair_count", 0))
        plan["repair_actions"] = list(state.get("repair_actions") or [])
        plan["memory_context_ids"] = [
            hit.get("memory", {}).get("memory_id") for hit in state.get("memory_context") or []
        ]
        terminal = "succeeded" if validation.get("passed") else "failed"
        runtime.sync_working_memory(
            {**state, "plan": plan, "terminal_status": terminal}, "finalize"
        )
        runtime.finish_node("finalize", started, {"terminal_status": terminal})
        result: TripGraphState = {
            "plan": plan,
            "validation_report": validation,
            "terminal_status": terminal,
        }
        if terminal == "failed":
            result["error_code"] = "hard_constraint_failed"
            result["error_message"] = "确定性校验在最多两轮修复后仍未通过；未提交任何计划版本。"
        return result

    def after_intake(state: TripGraphState) -> str:
        return "clarify" if state.get("needs_clarification") else "context_build"

    def after_validate(state: TripGraphState) -> str:
        report = state.get("validation_report") or {}
        if report.get("passed"):
            return "budget"
        if int(state.get("repair_count", 0)) < 2:
            return "repair"
        return END

    graph = StateGraph(TripGraphState)
    graph.add_node("intake", intake)
    graph.add_node("clarify", clarify)
    graph.add_node("context_build", context_build)
    graph.add_node("research", research)
    graph.add_node("planner", planner)
    graph.add_node("validate", validate)
    graph.add_node("repair", repair)
    graph.add_node("budget", budget)
    graph.add_node("finalize", finalize)
    graph.add_edge(START, "intake")
    graph.add_conditional_edges(
        "intake", after_intake, {"clarify": "clarify", "context_build": "context_build"}
    )
    graph.add_edge("clarify", END)
    graph.add_edge("context_build", "research")
    graph.add_edge("research", "planner")
    graph.add_edge("planner", "validate")
    graph.add_conditional_edges(
        "validate",
        after_validate,
        {"budget": "budget", "repair": "repair", END: END},
    )
    graph.add_edge("repair", "validate")
    graph.add_edge("budget", "finalize")
    graph.add_edge("finalize", END)
    compiled = graph.compile()
    try:
        result = dict(compiled.invoke(initial))
    except Exception as exc:
        exc.metrics = runtime.finish_metrics()
        runtime.close()
        raise
    result["metrics"] = runtime.finish_metrics()
    if result.get("provider_info"):
        result["provider_info"] = {
            **result["provider_info"],
            "warnings": runtime.provider_hub.metrics["warnings"],
        }
    if result.get("plan") and result.get("provider_info"):
        result["plan"]["provider_info"] = result["provider_info"]
    runtime.close()
    return result, runtime.finish_metrics()


def _parse_instruction(instruction: str) -> list[dict[str, Any]]:
    text = instruction.strip()
    ops: list[dict[str, Any]] = []
    patterns = [
        (
            r"(?:把|将|replace)\s*[“\"']?(.+?)[”\"']?\s*(?:换成|替换为|with)\s*[“\"']?(.+?)[”\"']?[。.!！]?$",
            "replace",
        ),
        (r"(?:删除|去掉|移除|remove)\s*[“\"']?(.+?)[”\"']?[。.!！]?$", "remove"),
        (r"(?:增加|添加|add)\s*[“\"']?(.+?)[”\"']?[。.!！]?$", "add"),
    ]
    for pattern, op_type in patterns:
        match = re.search(pattern, text, flags=re.I)
        if match:
            if op_type == "replace":
                ops.append(
                    {
                        "type": "replace",
                        "target": match.group(1).strip(),
                        "replacement": match.group(2).strip(),
                    }
                )
            else:
                ops.append(
                    {
                        "type": op_type,
                        "target": match.group(1).strip(),
                        "item": match.group(1).strip(),
                    }
                )
    budget_match = re.search(r"(?:预算|budget).*?(\d+(?:\.\d+)?)", text, flags=re.I)
    if budget_match:
        ops.append({"type": "update_budget", "amount": float(budget_match.group(1))})
    return ops


def _find_item(
    plan: dict[str, Any], target: str
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]] | None:
    needle = target.strip().lower()
    for day in plan.get("days") or []:
        for item in day.get("items") or []:
            name = str(item.get("name") or "").lower()
            item_id = str(item.get("item_id") or "").lower()
            evidence_id = str(item.get("evidence_id") or "").lower()
            if (
                needle == name
                or needle in name
                or (name and name in needle)
                or needle == item_id
                or needle == evidence_id
            ):
                return day, item, day
    return None


def _locked_edit_target(brief: dict[str, Any], item: dict[str, Any]) -> bool:
    if item.get("locked"):
        return True
    for lock in brief.get("locked_items") or []:
        if _lock_role(lock) in {"arrival", "departure", "date"}:
            continue
        if _item_matches_lock(item, lock):
            return True
    return False


def _diff_plans(
    base: dict[str, Any], candidate: dict[str, Any], explicit: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    base_items = {
        item.get("item_id") or item.get("name"): (day, item)
        for day in base.get("days") or []
        for item in day.get("items") or []
    }
    cand_items = {
        item.get("item_id") or item.get("name"): (day, item)
        for day in candidate.get("days") or []
        for item in day.get("items") or []
    }
    resolved_replacements: dict[str, str] = {}
    for op in explicit:
        if op.get("type") != "replace":
            continue
        target_raw = str(op.get("target") or "").lower()
        replacement = str(op.get("replacement") or "")
        for _, base_item in base_items.values():
            base_name = str(base_item.get("name") or "").lower()
            if target_raw and (
                target_raw == base_name
                or target_raw == str(base_item.get("item_id") or "").lower()
                or target_raw == str(base_item.get("evidence_id") or "").lower()
            ):
                resolved_replacements[base_name] = replacement
    diff: list[dict[str, Any]] = []
    for key, (day, item) in base_items.items():
        name = str(item.get("name") or "")
        if key in cand_items:
            new_day, new_item = cand_items[key]
            if new_day["date"] != day["date"] or new_item.get("start_time") != item.get(
                "start_time"
            ):
                diff.append(
                    {
                        "type": "move",
                        "target": name,
                        "from_day": day.get("day"),
                        "to_day": new_day.get("day"),
                        "before": {"date": day["date"], "start_time": item.get("start_time")},
                        "after": {
                            "date": new_day["date"],
                            "start_time": new_item.get("start_time"),
                        },
                    }
                )
            else:
                diff.append({"type": "keep", "target": name, "day": day.get("day")})
        else:
            replacement = resolved_replacements.get(name.lower())
            if replacement:
                diff.append({"type": "replace", "target": name, "replacement": replacement})
            else:
                diff.append({"type": "remove", "target": name})
    for key, (day, item) in cand_items.items():
        if key not in base_items:
            if any(
                op.get("type") == "replace"
                and str(item.get("name") or "").lower() == str(op.get("replacement") or "").lower()
                for op in explicit
            ):
                continue
            diff.append(
                {
                    "type": "add",
                    "target": item.get("name"),
                    "day": day.get("day"),
                    "after": item,
                }
            )
    if base.get("budget") != candidate.get("budget"):
        diff.append(
            {
                "type": "budget_change",
                "before": base.get("budget"),
                "after": candidate.get("budget"),
            }
        )
    return diff


def run_edit_graph(
    settings: Settings,
    session: Session,
    task: TaskRow,
    worker_id: str,
    base_plan: dict[str, Any],
    base_version: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    runtime = GraphRuntime(settings, session, task, worker_id)
    initial: EditGraphState = {
        "task_id": task.task_id,
        "trip_id": task.trip_id,
        "proposal_id": task.proposal_id,
        "base_version": base_version,
        "base_plan": copy.deepcopy(base_plan),
        "brief": copy.deepcopy(base_plan.get("brief") or {}),
        "instruction": str(task.request_payload.get("instruction") or ""),
        "ops": list(task.request_payload.get("ops") or []),
        "repair_count": 0,
        "validation_history": [],
        "warnings": [],
    }

    def edit_intake(state: EditGraphState) -> EditGraphState:
        started = runtime.start_node("edit_intake", "解析局部调整目标、锁定项与基准版本")
        explicit = list(state.get("ops") or [])
        normalized: list[dict[str, Any]] = []
        for op in explicit:
            normalized.append(
                {
                    "type": str(op.get("type") or op.get("op") or "").lower().replace("-", "_"),
                    **{k: v for k, v in op.items() if k not in {"type", "op"}},
                }
            )
        if not normalized and state.get("instruction"):
            normalized = _parse_instruction(state["instruction"])
        if not normalized:
            normalized = [
                {"type": "unresolved_instruction", "instruction": state.get("instruction")}
            ]
        runtime.finish_node(
            "edit_intake",
            started,
            {"operation_count": len(normalized), "types": [op["type"] for op in normalized]},
        )
        return {"normalized_ops": normalized}

    def edit_context(state: EditGraphState) -> EditGraphState:
        started = runtime.start_node("context_build", "加载当前已确认快照与相关记忆")
        brief = state["brief"]
        memories = retrieve_context_memories(
            session,
            device_id=task.device_id,
            query=f"{brief.get('destination', '')} {state.get('instruction', '')}".strip(),
            default_enabled=settings.memory_default_enabled,
            scope_context=_memory_scope_context(brief),
        )
        enriched_brief, _applied = _apply_memory_context(brief, memories)
        runtime.finish_node("context_build", started, {"memory_count": len(memories)})
        return {"brief": enriched_brief, "memory_context": memories}

    def edit_apply(state: EditGraphState) -> EditGraphState:
        started = runtime.start_node("edit_apply", "生成候选快照与差异，不修改当前版本")
        candidate = copy.deepcopy(state["base_plan"])
        brief = state["brief"]
        brief = copy.deepcopy(brief)
        candidate["brief"] = brief
        candidate.pop("version", None)
        candidate["status"] = "draft"
        candidate["plan_id"] = new_id("plan")
        candidate["base_version"] = state["base_version"]
        explicit = list(state.get("normalized_ops") or [])
        actions: list[str] = []
        errors: list[dict[str, Any]] = []
        new_evidence: list[dict[str, Any]] = []
        for op_index, op in enumerate(explicit):
            op_type = str(op.get("type") or "").lower()
            target = str(op.get("target") or op.get("item") or "").strip()
            if op_type == "keep":
                actions.append(f"保留：{target}")
                continue
            if op_type == "update_budget":
                amount = op.get("amount")
                if amount is None:
                    errors.append(
                        {"code": "budget_amount_missing", "message": "预算调整缺少金额。"}
                    )
                    continue
                category = op.get("category")
                if category:
                    costs = dict(brief.get("known_costs") or {})
                    costs[str(category)] = float(amount)
                    brief["known_costs"] = costs
                    candidate["brief"] = brief
                else:
                    brief["budget_total"] = float(amount)
                    candidate["brief"] = brief
                actions.append(f"调整预算：{category or 'budget_total'} = {amount}")
                continue
            if op_type in {"lock", "unlock"}:
                found = _find_item(candidate, target)
                if found is None:
                    matching_locks = [
                        lock
                        for lock in brief.get("locked_items") or []
                        if target.lower()
                        and (
                            target.lower() in _locked_name(lock)
                            or _locked_name(lock) in target.lower()
                        )
                    ]
                    if op_type == "unlock" and matching_locks:
                        brief["locked_items"] = [
                            lock
                            for lock in brief.get("locked_items") or []
                            if lock not in matching_locks
                        ]
                        for lock in matching_locks:
                            role = _lock_role(lock)
                            if role == "arrival":
                                brief["arrival_constraint"] = None
                            elif role == "departure":
                                brief["departure_constraint"] = None
                        candidate["brief"] = brief
                        actions.append(f"已解锁约束：{target}")
                        continue
                    errors.append(
                        {"code": "edit_target_not_found", "message": f"未找到目标项“{target}”。"}
                    )
                    continue
                _, item, _ = found
                item["locked"] = op_type == "lock"
                if op_type == "unlock":
                    matching_locks = [
                        lock
                        for lock in brief.get("locked_items") or []
                        if _item_matches_lock(item, lock) or target.lower() == _locked_name(lock)
                    ]
                    brief["locked_items"] = [
                        lock
                        for lock in brief.get("locked_items") or []
                        if lock not in matching_locks
                    ]
                    for lock in matching_locks:
                        role = _lock_role(lock)
                        if role == "arrival":
                            brief["arrival_constraint"] = None
                        elif role == "departure":
                            brief["departure_constraint"] = None
                else:
                    brief["locked_items"] = [
                        *(brief.get("locked_items") or []),
                        {
                            "target_kind": "item",
                            "target_ref": item.get("item_id") or item.get("name"),
                            "name": item.get("name"),
                            "reason": f"用户锁定 {item.get('name')}",
                        },
                    ]
                candidate["brief"] = brief
                actions.append(f"{'锁定' if op_type == 'lock' else '解锁'}：{item.get('name')}")
                continue
            if op_type == "set_preference":
                value = op.get("value")
                if isinstance(value, dict):
                    preference = value.get("preference") or value.get("value")
                    if isinstance(preference, list):
                        brief["preferences"] = list(
                            dict.fromkeys([*(brief.get("preferences") or []), *preference])
                        )
                    elif preference:
                        brief["preferences"] = list(
                            dict.fromkeys([*(brief.get("preferences") or []), str(preference)])
                        )
                    actions.append("更新旅行偏好")
                candidate["brief"] = brief
                continue
            if op_type == "set_transport":
                value = op.get("value")
                if isinstance(value, dict):
                    mode = value.get("mode") or value.get("transport") or value.get("value")
                else:
                    mode = value
                if mode:
                    brief["transport"] = str(mode)
                    actions.append(f"更新交通偏好：{mode}")
                candidate["brief"] = brief
                continue
            if op_type not in {"remove", "replace", "add", "move"}:
                errors.append(
                    {
                        "code": "edit_instruction_unresolved",
                        "message": "无法确定性解析该编辑指令；请使用结构化 ops（remove/replace/add/move/update_budget）。",
                    }
                )
                continue
            if op_type == "add":
                raw_item = op.get("item") or op.get("replacement") or target
                if isinstance(raw_item, dict):
                    name = str(raw_item.get("name") or "").strip()
                    duration = int(raw_item.get("duration_minutes") or 90)
                    category = str(raw_item.get("category") or "sight")
                    day_no = int(op.get("day") or raw_item.get("day") or 1)
                else:
                    name = str(raw_item or "").strip()
                    duration, category, day_no = 90, "sight", int(op.get("day") or 1)
                if not name or day_no < 1 or day_no > len(candidate.get("days") or []):
                    errors.append(
                        {"code": "add_target_invalid", "message": "新增项名称或日期无效。"}
                    )
                    continue
                ev = runtime.provider_hub.add_evidence(
                    kind="poi",
                    provider="user_input",
                    status="user_provided",
                    title=name,
                    content="用户通过编辑提案明确要求新增；未核验实时开放、票价与位置。",
                    normalized={
                        "name": name,
                        "place_id": None,
                        "category": category,
                        "duration_minutes": duration,
                        "opening_hours": None,
                        "price": None,
                        "price_status": "unknown",
                        "coordinates": None,
                        "must_visit": True,
                    },
                    source_url="user://edit-proposal/add",
                    source_record_id=f"proposal:{task.proposal_id}:{op_index}",
                    confidence=1.0,
                )
                new_evidence.append(ev)
                candidate["days"][day_no - 1].setdefault("items", []).append(
                    {
                        "item_id": f"item_{ev['evidence_id']}",
                        "name": name,
                        "category": category,
                        "day": day_no,
                        "duration_minutes": duration,
                        "start_time": "18:00",
                        "end_time": hhmm_from_minutes(18 * 60 + min(duration, 60)),
                        "evidence_id": ev["evidence_id"],
                        "place_id": None,
                        "price": None,
                        "price_status": "unknown",
                        "locked": False,
                        "provider": "user_input",
                        "evidence_status": "user_provided",
                    }
                )
                actions.append(f"新增：{name}")
                continue
            found = _find_item(candidate, target)
            if found is None:
                errors.append(
                    {"code": "edit_target_not_found", "message": f"未找到目标项“{target}”。"}
                )
                continue
            day, item, _ = found
            if _locked_edit_target(brief, item):
                errors.append(
                    {
                        "code": "locked_item_immutable",
                        "message": f"“{item.get('name')}”为锁定项，必须由用户先显式解锁。",
                    }
                )
                continue
            if op_type == "remove":
                day["items"] = [value for value in day.get("items") or [] if value is not item]
                actions.append(f"删除：{item.get('name')}")
            elif op_type == "replace":
                replacement = str(op.get("replacement") or "").strip()
                if not replacement:
                    errors.append(
                        {"code": "replacement_missing", "message": "替换操作缺少 replacement。"}
                    )
                    continue
                ev = runtime.provider_hub.add_evidence(
                    kind="poi",
                    provider="user_input",
                    status="user_provided",
                    title=replacement,
                    content="用户通过编辑提案明确要求替换为该项目；未核验实时开放、票价与位置。",
                    normalized={
                        "name": replacement,
                        "place_id": None,
                        "category": item.get("category", "sight"),
                        "duration_minutes": int(item.get("duration_minutes") or 90),
                        "opening_hours": None,
                        "price": None,
                        "price_status": "unknown",
                        "coordinates": None,
                        "must_visit": False,
                    },
                    source_url="user://edit-proposal/replace",
                    source_record_id=f"proposal:{task.proposal_id}:{op_index}",
                    confidence=1.0,
                )
                new_evidence.append(ev)
                old_name = item.get("name")
                item.clear()
                item.update(
                    {
                        "item_id": f"item_{ev['evidence_id']}",
                        "name": replacement,
                        "category": "sight",
                        "day": day.get("day"),
                        "duration_minutes": 90,
                        "start_time": "10:00",
                        "end_time": "11:30",
                        "evidence_id": ev["evidence_id"],
                        "place_id": None,
                        "price": None,
                        "price_status": "unknown",
                        "locked": False,
                        "provider": "user_input",
                        "evidence_status": "user_provided",
                    }
                )
                actions.append(f"替换：{old_name} → {replacement}")
            elif op_type == "move":
                new_day_no = int(op.get("new_day") or op.get("day") or 0)
                if new_day_no < 1 or new_day_no > len(candidate.get("days") or []):
                    errors.append({"code": "move_day_invalid", "message": "移动目标日期无效。"})
                    continue
                day["items"] = [value for value in day.get("items") or [] if value is not item]
                item["day"] = new_day_no
                candidate["days"][new_day_no - 1].setdefault("items", []).append(item)
                actions.append(f"移动：{item.get('name')} → 第 {new_day_no} 天")
        if errors:
            runtime.finish_node(
                "edit_apply",
                started,
                {"error_count": len(errors), "errors": [e["code"] for e in errors]},
            )
            return {
                "candidate_plan": candidate,
                "warnings": [error["message"] for error in errors],
                "error_code": errors[0]["code"] if len(errors) == 1 else "edit_validation_failed",
                "error_message": "; ".join(error["message"] for error in errors),
                "terminal_status": "failed",
            }
        # Rebuild schedule and route only for actual adjacent edges.
        candidate_map = {}
        for day in candidate.get("days") or []:
            for item in day.get("items") or []:
                candidate_map[item.get("evidence_id")] = item
        for day_index, day in enumerate(candidate.get("days") or [], start=1):
            raw_items = []
            for item in day.get("items") or []:
                item["day"] = day_index
                raw_items.append(
                    {
                        "name": item["name"],
                        "evidence_id": item["evidence_id"],
                        "category": item.get("category", "sight"),
                        "duration_minutes": int(item.get("duration_minutes") or 90),
                        "price": item.get("price"),
                        "price_status": item.get("price_status", "unknown"),
                        "provider": item.get("provider"),
                        "status": item.get("evidence_status"),
                        "locked": item.get("locked", False),
                    }
                )
            scheduled, _ = _schedule_day(
                raw_items,
                day_index=day_index,
                date_value=day["date"],
                brief=brief,
                hub=runtime.provider_hub,
            )
            day["items"] = scheduled["items"]
            day["transport_legs"] = scheduled["transport_legs"]
        base_evidence = list(state["base_plan"].get("evidence") or [])
        candidate["evidence"] = [*base_evidence, *new_evidence]
        candidate["evidence_ids"] = [
            item["evidence_id"]
            for day in candidate.get("days") or []
            for item in day.get("items") or []
        ]
        candidate["memory_context_ids"] = [
            hit.get("memory", {}).get("memory_id") for hit in state.get("memory_context") or []
        ]
        candidate["generation"] = {
            **(candidate.get("generation") or {}),
            "editor_provider": "deterministic_local",
            "base_version": state["base_version"],
        }
        diff = _diff_plans(state["base_plan"], candidate, explicit)
        runtime.finish_node(
            "edit_apply",
            started,
            {"action_count": len(actions), "diff_count": len(diff), "actions": actions},
        )
        return {
            "candidate_plan": candidate,
            "diff": diff,
            "warnings": actions,
            "terminal_status": "running",
        }

    def validate(state: EditGraphState) -> EditGraphState:
        started = runtime.start_node("validate", "校验编辑后的锁定项、时间、来源与路线")
        brief = state["candidate_plan"].get("brief") or state["brief"]
        evidence = list(state["candidate_plan"].get("evidence") or [])
        known_ids = {ev["evidence_id"] for ev in evidence}
        missing_ids = [
            ev_id
            for ev_id in state["candidate_plan"].get("evidence_ids") or []
            if ev_id not in known_ids
        ]
        if missing_ids:
            evidence.extend(_evidence_rows(session, missing_ids))
        report = validate_plan(state["candidate_plan"], brief, evidence)
        history = [
            *state.get("validation_history", []),
            {"repair_round": state.get("repair_count", 0), **report},
        ]
        payload = {
            "passed": report["passed"],
            "hard_failure_count": report["hard_failure_count"],
            "codes": [failure["code"] for failure in report["hard_failures"]],
        }
        runtime.finish_node("validate", started, payload)
        if not report["passed"]:
            runtime._emit("validation.failed", "validate", payload)
        return {"validation_report": report, "validation_history": history}

    def repair(state: EditGraphState) -> EditGraphState:
        round_no = int(state.get("repair_count", 0)) + 1
        started = runtime.start_node("repair", f"执行编辑修复第 {round_no} 轮")
        candidate = copy.deepcopy(state["candidate_plan"])
        candidate["evidence"] = candidate.get("evidence") or []
        brief = candidate.get("brief") or state["brief"]
        repaired, actions = repair_plan(candidate, brief, state["validation_report"], [])
        repaired["evidence_ids"] = [
            item.get("evidence_id")
            for day in repaired.get("days") or []
            for item in day.get("items") or []
        ]
        repaired["warnings"] = list(dict.fromkeys([*repaired.get("warnings", []), *actions]))
        runtime.finish_node(
            "repair", started, {"repair_round": round_no, "action_count": len(actions)}
        )
        return {
            "candidate_plan": repaired,
            "repair_count": round_no,
            "repair_actions": actions,
        }

    def budget(state: EditGraphState) -> EditGraphState:
        started = runtime.start_node("budget", "重算编辑后七类预算")
        candidate = copy.deepcopy(state["candidate_plan"])
        brief = candidate.get("brief") or state["brief"]
        candidate["budget"] = calculate_budget(brief, day_items=candidate.get("days") or [])
        gate = validate_budget_gate(candidate)
        runtime.finish_node(
            "budget",
            started,
            {
                "status": candidate["budget"]["status"],
                "unknown_count": candidate["budget"]["unknown_count"],
            },
        )
        return {"candidate_plan": candidate, "budget_gate": gate}

    def finalize(state: EditGraphState) -> EditGraphState:
        started = runtime.start_node("finalize", "固化待确认 ChangeProposal")
        candidate = copy.deepcopy(state["candidate_plan"])
        report = copy.deepcopy(state["validation_report"])
        gate = state.get("budget_gate") or {"passed": False}
        passed = report.get("passed") and gate.get("passed")
        if not gate.get("passed"):
            report["passed"] = False
            report.setdefault("hard_failures", []).extend(gate.get("hard_failures", []))
        candidate["validation"] = report
        candidate["diff"] = state.get("diff") or []
        candidate["warnings"] = list(
            dict.fromkeys([*candidate.get("warnings", []), *report.get("warnings", [])])
        )
        diff = _diff_plans(state["base_plan"], candidate, state.get("normalized_ops") or [])
        candidate["diff"] = diff
        terminal = "ready" if passed else "failed"
        runtime.finish_node(
            "finalize", started, {"proposal_status": terminal, "diff_count": len(diff)}
        )
        return {
            "candidate_plan": candidate,
            "diff": diff,
            "validation_report": report,
            "terminal_status": terminal,
            "error_code": None if passed else "hard_constraint_failed",
            "error_message": None if passed else "编辑候选未通过确定性校验，未生成可确认提案。",
        }

    def after_edit_apply(state: EditGraphState) -> str:
        return END if state.get("terminal_status") == "failed" else "validate"

    def after_validate(state: EditGraphState) -> str:
        report = state.get("validation_report") or {}
        if report.get("passed"):
            return "budget"
        if int(state.get("repair_count", 0)) < 2:
            return "repair"
        return END

    graph = StateGraph(EditGraphState)
    graph.add_node("edit_intake", edit_intake)
    graph.add_node("context_build", edit_context)
    graph.add_node("edit_apply", edit_apply)
    graph.add_node("validate", validate)
    graph.add_node("repair", repair)
    graph.add_node("budget", budget)
    graph.add_node("finalize", finalize)
    graph.add_edge(START, "edit_intake")
    graph.add_edge("edit_intake", "context_build")
    graph.add_edge("context_build", "edit_apply")
    graph.add_conditional_edges("edit_apply", after_edit_apply, {"validate": "validate", END: END})
    graph.add_conditional_edges(
        "validate",
        after_validate,
        {"budget": "budget", "repair": "repair", END: END},
    )
    graph.add_edge("repair", "validate")
    graph.add_edge("budget", "finalize")
    graph.add_edge("finalize", END)
    try:
        result = dict(graph.compile().invoke(initial))
    except Exception as exc:
        exc.metrics = runtime.finish_metrics()
        runtime.close()
        raise
    metrics = runtime.finish_metrics()
    result["metrics"] = metrics
    result.setdefault("provider_info", settings.provider_summary())
    runtime.close()
    return result, metrics
