from __future__ import annotations

import copy
import re
from datetime import date, time, timedelta
from typing import Any

from .budget import budget_matches_arithmetic

TERMINAL_TIME_EVENTS = {
    "plan.completed",
    "plan.failed",
    "task.cancelled",
    "task.expired",
    "proposal.ready",
    "proposal.failed",
}

MIN_TRIP_DATE = date(2000, 1, 1)
MAX_TRIP_DATE = date(2100, 12, 31)
ABSOLUTE_MAX_TRIP_DAYS = 14
GENERIC_LOCK_RE = re.compile(r"^locked_\d+$", re.IGNORECASE)
ARRIVAL_RE = re.compile(r"(抵达|到达|到站|接机|arrival)", re.IGNORECASE)
DEPARTURE_RE = re.compile(r"(返程|离开|出发|送机|departure)", re.IGNORECASE)
DAY_RE = re.compile(r"(?:第\s*(\d+)\s*天|\bday[\s_-]*(\d+)\b)", re.IGNORECASE)
TIME_RE = re.compile(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d)")


def date_window_errors(
    start: date | str | None,
    end: date | str | None,
    *,
    days: int | None = None,
    max_days: int = ABSOLUTE_MAX_TRIP_DAYS,
) -> list[dict[str, Any]]:
    """Validate finite, calendar-safe trip windows before any graph expansion."""

    errors: list[dict[str, Any]] = []
    start_date: date | None = None
    end_date: date | None = None
    try:
        start_date = (
            start if isinstance(start, date) else date.fromisoformat(str(start)) if start else None
        )
    except ValueError:
        errors.append(
            {
                "path": "/brief/start_date",
                "code": "DATE_INVALID",
                "message": "start_date must be a real ISO calendar date.",
            }
        )
    try:
        end_date = end if isinstance(end, date) else date.fromisoformat(str(end)) if end else None
    except ValueError:
        errors.append(
            {
                "path": "/brief/end_date",
                "code": "DATE_INVALID",
                "message": "end_date must be a real ISO calendar date.",
            }
        )
    for field, value in (("start_date", start_date), ("end_date", end_date)):
        if value is not None and not (MIN_TRIP_DATE <= value <= MAX_TRIP_DATE):
            errors.append(
                {
                    "path": f"/brief/{field}",
                    "code": "DATE_OUT_OF_RANGE",
                    "message": f"{field} must be between {MIN_TRIP_DATE.isoformat()} and {MAX_TRIP_DATE.isoformat()}.",
                }
            )
    if days is not None and not (1 <= days <= max_days):
        errors.append(
            {
                "path": "/brief/days",
                "code": "TRIP_DURATION_INVALID",
                "message": f"Trip duration must be between 1 and {max_days} days.",
            }
        )
    if start_date and end_date:
        if end_date < start_date:
            errors.append(
                {
                    "path": "/brief/end_date",
                    "code": "DATE_RANGE_INVALID",
                    "message": "end_date must not be earlier than start_date.",
                }
            )
        else:
            span = (end_date - start_date).days + 1
            if span > max_days:
                errors.append(
                    {
                        "path": "/brief/end_date",
                        "code": "TRIP_DURATION_EXCEEDED",
                        "message": f"Trip duration is {span} days; maximum supported is {max_days} days.",
                    }
                )
    return errors


def parse_hhmm(value: str | None, default: str = "09:00") -> time:
    raw = value or default
    try:
        hour, minute = raw.split(":", 1)
        return time(int(hour), int(minute))
    except (ValueError, AttributeError):
        return time.fromisoformat(default)


def minutes_from_midnight(value: str | time) -> int:
    parsed = parse_hhmm(value) if isinstance(value, str) else value
    return parsed.hour * 60 + parsed.minute


def hhmm_from_minutes(value: int) -> str:
    value = max(0, min(value, 23 * 60 + 59))
    return f"{value // 60:02d}:{value % 60:02d}"


def trip_dates(brief: dict[str, Any], *, max_days: int = ABSOLUTE_MAX_TRIP_DAYS) -> list[str]:
    start = brief.get("start_date")
    end = brief.get("end_date")
    days = brief.get("days")
    if isinstance(start, str):
        start_date = date.fromisoformat(start)
    elif isinstance(start, date):
        start_date = start
    else:
        return []
    if isinstance(end, str):
        end_date = date.fromisoformat(end)
    elif isinstance(end, date):
        end_date = end
    elif days:
        end_date = start_date + timedelta(days=max(1, int(days)) - 1)
    else:
        return []
    if end_date < start_date or (end_date - start_date).days + 1 > max_days:
        return []
    return [
        (start_date + timedelta(days=index)).isoformat()
        for index in range((end_date - start_date).days + 1)
    ]


def missing_questions(brief: dict[str, Any], max_questions: int = 3) -> list[dict[str, Any]]:
    questions: list[dict[str, Any]] = []
    if not brief.get("destination"):
        questions.append(
            {
                "field": "destination",
                "question": "这次想去哪个城市或目的地？",
                "required": True,
                "type": "string",
            }
        )
    if not brief.get("start_date"):
        questions.append(
            {
                "field": "start_date",
                "question": "请提供出发日期（YYYY-MM-DD）。",
                "required": True,
                "type": "date",
            }
        )
    if not brief.get("end_date") and not brief.get("days"):
        questions.append(
            {
                "field": "end_date",
                "question": "请提供返程日期，或说明旅行天数。",
                "required": True,
                "type": "date_or_days",
            }
        )
    if brief.get("travelers") is None:
        questions.append(
            {
                "field": "travelers",
                "question": "这次一共几位同行者？",
                "required": True,
                "type": "integer",
                "minimum": 1,
            }
        )
    if brief.get("budget_total") is None:
        questions.append(
            {
                "field": "budget_total",
                "question": "总预算大致是多少元？未确定时也可明确说明“未定”。",
                "required": True,
                "type": "number",
            }
        )
    return questions[:max_questions]


def normalize_brief(
    raw: dict[str, Any],
    answers: dict[str, Any] | None = None,
    *,
    max_days: int = ABSOLUTE_MAX_TRIP_DAYS,
) -> dict[str, Any]:
    brief = copy.deepcopy(raw)
    for key, value in (answers or {}).items():
        if key in brief or key in {
            "destination",
            "start_date",
            "end_date",
            "days",
            "travelers",
            "budget_total",
            "origin",
            "preferences",
            "must_visit",
            "avoid",
            "locked_items",
        }:
            brief[key] = value
    # Normalize explicit "undecided" budget without inventing a number.
    if isinstance(brief.get("budget_total"), str):
        value = brief["budget_total"].strip().lower()
        if value in {"未定", "unknown", "tbd", ""}:
            brief["budget_total"] = None
        else:
            brief["budget_total"] = float(value)
    if isinstance(brief.get("travelers"), str):
        brief["travelers"] = int(brief["travelers"])
    if isinstance(brief.get("days"), str):
        brief["days"] = int(brief["days"])
    if brief.get("start_date") and isinstance(brief["start_date"], date):
        brief["start_date"] = brief["start_date"].isoformat()
    if brief.get("end_date") and isinstance(brief["end_date"], date):
        brief["end_date"] = brief["end_date"].isoformat()
    if brief.get("start_date") and not brief.get("end_date") and brief.get("days"):
        try:
            brief["end_date"] = (
                date.fromisoformat(str(brief["start_date"]))
                + timedelta(days=int(brief["days"]) - 1)
            ).isoformat()
        except (OverflowError, ValueError) as exc:
            raise ValueError("Trip date calculation is invalid or out of range.") from exc
    if brief.get("start_date") and brief.get("end_date") and not brief.get("days"):
        brief["days"] = (
            date.fromisoformat(str(brief["end_date"]))
            - date.fromisoformat(str(brief["start_date"]))
        ).days + 1
    window_errors = date_window_errors(
        brief.get("start_date"),
        brief.get("end_date"),
        days=brief.get("days"),
        max_days=max_days,
    )
    if window_errors:
        raise ValueError("; ".join(error["message"] for error in window_errors))
    brief["dates"] = trip_dates(brief, max_days=max_days)
    brief.setdefault("preferences", [])
    brief.setdefault("companions", [])
    brief.setdefault("must_visit", [])
    brief.setdefault("avoid", [])
    brief.setdefault("locked_items", [])
    brief.setdefault("known_costs", {})
    brief.setdefault("currency", "CNY")
    brief.setdefault("daily_start_time", "09:00")
    brief.setdefault("daily_end_time", "19:00")
    if not brief.get("transport_modes") and brief.get("transport"):
        brief["transport_modes"] = [brief["transport"]]
    brief.setdefault("arrival_constraint", None)
    brief.setdefault("departure_constraint", None)
    brief.setdefault("accessibility", [])
    brief.setdefault("dietary", [])
    companion_constraints = [
        str(constraint).strip()
        for companion in brief.get("companions") or []
        for constraint in companion.get("hard_constraints") or []
        if str(constraint).strip()
    ]
    existing_constraints = [
        str(constraint).strip()
        for constraint in brief.get("hard_constraints") or []
        if str(constraint).strip()
    ]
    brief["hard_constraints"] = list(dict.fromkeys([*existing_constraints, *companion_constraints]))
    for lock in brief.get("locked_items") or []:
        if not isinstance(lock, dict) or lock.get("constraint_kind"):
            continue
        target_kind = str(lock.get("target_kind") or "item")
        target_ref = str(lock.get("target_ref") or "").strip().lower()
        reason = str(lock.get("reason") or "")
        arrival_top = str(brief.get("arrival_constraint") or "").strip().lower()
        departure_top = str(brief.get("departure_constraint") or "").strip().lower()
        reason_normalized = re.sub(r"\s+", "", reason).lower()
        if target_kind == "item" and target_ref == "locked_1" and ARRIVAL_RE.search(reason):
            top_normalized = re.sub(r"\s+", "", arrival_top)
            if top_normalized and (
                top_normalized in reason_normalized or reason_normalized in top_normalized
            ):
                lock["constraint_kind"] = "arrival"
                lock["_synthetic_compat"] = True
        elif target_kind == "item" and target_ref == "locked_2" and DEPARTURE_RE.search(reason):
            top_normalized = re.sub(r"\s+", "", departure_top)
            if top_normalized and (
                top_normalized in reason_normalized or reason_normalized in top_normalized
            ):
                lock["constraint_kind"] = "departure"
                lock["_synthetic_compat"] = True
        role = _lock_role(lock)
        text = _lock_source_text(lock)
        if role == "arrival":
            brief["arrival_constraint"] = brief.get("arrival_constraint") or text
            lock["constraint_kind"] = "arrival"
        elif role == "departure":
            brief["departure_constraint"] = brief.get("departure_constraint") or text
            lock["constraint_kind"] = "departure"
        elif role == "day":
            match = DAY_RE.search(f"{lock.get('target_ref') or ''} {text}")
            if match:
                lock["day"] = int(match.group(1) or match.group(2))
            lock["constraint_kind"] = "day"
    derived_avoid = [
        match.group(1).strip()
        for constraint in [*brief["hard_constraints"], *brief.get("dietary", [])]
        for match in [
            re.search(
                r"(?:避开|不要|不去|不吃|忌口?|禁止|cannot|avoid)\s*([^，,。;；]{1,30})",
                str(constraint),
                re.I,
            )
        ]
        if match and match.group(1).strip()
    ]
    brief["avoid"] = list(dict.fromkeys([*(brief.get("avoid") or []), *derived_avoid]))
    derived_must = [
        match.group(1).strip()
        for constraint in brief["hard_constraints"]
        for match in [
            re.search(
                r"(?:必须|一定要|必须去|must)\s*([^，,。;；]{1,30})",
                str(constraint),
                re.I,
            )
        ]
        if match and match.group(1).strip()
    ]
    brief["must_visit"] = list(dict.fromkeys([*(brief.get("must_visit") or []), *derived_must]))
    brief["defaulted_fields"] = [
        field
        for field, value in {
            "daily_start_time": brief.get("daily_start_time") == "09:00",
            "daily_end_time": brief.get("daily_end_time") == "19:00",
            "currency": brief.get("currency") == "CNY",
        }.items()
        if value
    ]
    return brief


def _locked_name(item: str | dict[str, Any]) -> str:
    if isinstance(item, str):
        return item.strip().lower()
    if isinstance(item, dict) and GENERIC_LOCK_RE.fullmatch(str(item.get("target_ref") or "")):
        reason = str(item.get("reason") or "").strip()
        if reason and reason not in {"用户锁定", "locked", "用户要求锁定"}:
            return reason.lower()
    values = [
        item.get("name"),
        item.get("title"),
        item.get("target"),
        item.get("target_ref"),
        item.get("place_id"),
    ]
    normalized = " ".join(str(value).strip().lower() for value in values if value)
    if normalized:
        return normalized
    return str(item.get("reason") or "").strip().lower()


def _lock_source_text(lock: dict[str, Any]) -> str:
    reason = str(lock.get("reason") or "").strip()
    if reason and reason not in {"用户锁定", "locked", "用户要求锁定"}:
        return reason
    return " ".join(
        str(lock.get(key) or "").strip()
        for key in ("name", "title", "target", "target_ref")
        if lock.get(key)
    )


def _lock_role(lock: str | dict[str, Any]) -> str:
    if isinstance(lock, dict) and lock.get("constraint_kind"):
        return str(lock["constraint_kind"])
    if isinstance(lock, dict):
        target_kind = str(lock.get("target_kind") or "item")
        if target_kind == "day":
            return "day"
        if target_kind == "date":
            return "date"
        # Rolling-upgrade synthetic locked_1/locked_2 locks are promoted only
        # by normalize_brief when the matching top-level legacy constraint is
        # present; all other item/place refs remain strict item checks.
    return "item"


def constraint_minutes(text: str | None) -> int | None:
    match = TIME_RE.search(str(text or ""))
    if not match:
        return None
    return int(match.group(1)) * 60 + int(match.group(2))


def planning_constraints(brief: dict[str, Any]) -> dict[str, Any]:
    arrival = brief.get("arrival_constraint")
    departure = brief.get("departure_constraint")
    for lock in brief.get("locked_items") or []:
        if not isinstance(lock, dict):
            continue
        role = _lock_role(lock)
        if role == "arrival" and not arrival:
            arrival = _lock_source_text(lock)
        if role == "departure" and not departure:
            departure = _lock_source_text(lock)
    return {
        "arrival_time": constraint_minutes(arrival),
        "departure_time": constraint_minutes(departure),
        "arrival_constraint": arrival,
        "departure_constraint": departure,
        "accessibility": [str(item) for item in brief.get("accessibility") or []],
        "dietary": [str(item) for item in brief.get("dietary") or []],
        "hard_constraints": [str(item) for item in brief.get("hard_constraints") or []],
    }


def daily_window(brief: dict[str, Any], *, day_index: int, total_days: int) -> tuple[int, int]:
    start = minutes_from_midnight(parse_hhmm(brief.get("daily_start_time"), "09:00"))
    end = minutes_from_midnight(parse_hhmm(brief.get("daily_end_time"), "19:00"))
    constraints = planning_constraints(brief)
    if day_index == 1 and constraints["arrival_time"] is not None:
        start = max(start, int(constraints["arrival_time"]))
    if day_index == total_days and constraints["departure_time"] is not None:
        end = min(end, int(constraints["departure_time"]))
    return start, end


def _item_matches_lock(item: dict[str, Any], lock: str | dict[str, Any]) -> bool:
    role = _lock_role(lock)
    if role in {"arrival", "departure", "date", "day"}:
        return False
    target = _locked_name(lock)
    if not target:
        return False
    haystack = " ".join(
        str(item.get(key) or "").strip().lower()
        for key in ("name", "title", "place_id", "evidence_id", "item_id")
    )
    if isinstance(lock, dict) and lock.get("day"):
        if item.get("day") != lock.get("day"):
            return False
    return (
        target == haystack.strip()
        or target in haystack
        or any(part and part in haystack for part in target.split())
    )


def _evidence_matches(evidence: dict[str, Any], item: dict[str, Any]) -> bool:
    normalized = evidence.get("normalized") or evidence.get("normalized_json") or {}
    if item.get("evidence_id") != evidence.get("evidence_id"):
        return False
    name = item.get("name")
    ev_name = normalized.get("name") or evidence.get("title")
    if name and ev_name and str(name).strip().lower() != str(ev_name).strip().lower():
        return False
    place_id = item.get("place_id")
    ev_place_id = normalized.get("place_id")
    if place_id is not None and ev_place_id is not None and place_id != ev_place_id:
        return False
    return True


def validate_plan(
    plan: dict[str, Any],
    brief: dict[str, Any],
    evidence: list[dict[str, Any]],
) -> dict[str, Any]:
    hard: list[dict[str, Any]] = []
    warnings: list[str] = []
    evidence_by_id = {ev["evidence_id"]: ev for ev in evidence}
    dates = trip_dates(brief)
    plan_days = plan.get("days") or []
    if len(plan_days) != len(dates) or [day.get("date") for day in plan_days] != dates:
        hard.append(
            {
                "code": "date_sequence_invalid",
                "message": "行程日期必须连续且与简报天数一致。",
                "repairable": False,
                "path": "days",
            }
        )

    start_window = minutes_from_midnight(parse_hhmm(brief.get("daily_start_time"), "09:00"))
    end_window = minutes_from_midnight(parse_hhmm(brief.get("daily_end_time"), "19:00"))
    constraints = planning_constraints(brief)
    arrival_time = constraints["arrival_time"]
    departure_time = constraints["departure_time"]
    if (
        arrival_time is not None
        and departure_time is not None
        and len(dates) == 1
        and departure_time <= arrival_time
    ):
        hard.append(
            {
                "code": "arrival_departure_conflict",
                "message": "同日返程时间必须晚于抵达时间。",
                "repairable": False,
                "path": "brief",
            }
        )
    all_items: list[dict[str, Any]] = []
    for day_index, day in enumerate(plan_days, start=1):
        previous_end = start_window
        names: set[str] = set()
        for item_index, item in enumerate(day.get("items") or []):
            item = {**item, "day": day_index}
            all_items.append(item)
            path = f"days[{day_index - 1}].items[{item_index}]"
            name = str(item.get("name") or "").strip()
            if not name:
                hard.append(
                    {
                        "code": "poi_name_missing",
                        "message": "行程项缺少名称。",
                        "repairable": False,
                        "path": path,
                    }
                )
            normalized_name = name.lower()
            if normalized_name in names:
                hard.append(
                    {
                        "code": "duplicate_poi_same_day",
                        "message": f"同一天重复安排“{name}”。",
                        "repairable": True,
                        "path": path,
                    }
                )
            names.add(normalized_name)
            ev_id = item.get("evidence_id")
            ev = evidence_by_id.get(str(ev_id or ""))
            if ev is None:
                hard.append(
                    {
                        "code": "evidence_reference_missing",
                        "message": f"“{name}”缺少可回查证据引用。",
                        "repairable": True,
                        "path": path,
                        "name": name,
                    }
                )
            else:
                if ev.get("kind") not in {"poi", "user_poi"} or not _evidence_matches(ev, item):
                    hard.append(
                        {
                            "code": "evidence_reference_invalid",
                            "message": f"“{name}”的证据引用与名称或地点标识不一致。",
                            "repairable": False,
                            "path": path,
                        }
                    )
                if ev.get("status") in {"demo", "unverified"}:
                    warnings.append(f"“{name}”为演示/未核验 POI：{ev.get('provider')}。")
                if ev.get("status") == "unavailable":
                    hard.append(
                        {
                            "code": "evidence_unavailable",
                            "message": f"“{name}”的证据不可用。",
                            "repairable": False,
                            "path": path,
                        }
                    )
                normalized = ev.get("normalized") or {}
                hours = normalized.get("opening_hours")
                if isinstance(hours, str) and "-" in hours:
                    try:
                        open_raw, close_raw = hours.split("-", 1)
                        open_min = minutes_from_midnight(open_raw.strip())
                        close_min = minutes_from_midnight(close_raw.strip())
                        if (
                            minutes_from_midnight(item["start_time"]) < open_min
                            or minutes_from_midnight(item["end_time"]) > close_min
                        ):
                            hard.append(
                                {
                                    "code": "opening_hours_violation",
                                    "message": f"“{name}”安排超出已知开放区间 {hours}。",
                                    "repairable": True,
                                    "path": path,
                                }
                            )
                    except (KeyError, ValueError):
                        warnings.append(f"“{name}”开放区间格式无法确定性解析，保留待核验。")
                elif hours is None:
                    warnings.append(f"“{name}”开放时间未知，出发前需核验。")
            try:
                item_start = minutes_from_midnight(item["start_time"])
                item_end = minutes_from_midnight(item["end_time"])
            except (KeyError, ValueError, TypeError):
                hard.append(
                    {
                        "code": "item_time_invalid",
                        "message": f"“{name}”时间格式无效。",
                        "repairable": True,
                        "path": path,
                    }
                )
                continue
            if item_end <= item_start:
                hard.append(
                    {
                        "code": "item_time_non_positive",
                        "message": f"“{name}”结束时间必须晚于开始时间。",
                        "repairable": True,
                        "path": path,
                    }
                )
            else:
                declared_duration = item.get("duration_minutes")
                try:
                    declared_duration_int = int(declared_duration)
                except (TypeError, ValueError):
                    declared_duration_int = -1
                if declared_duration_int != item_end - item_start:
                    hard.append(
                        {
                            "code": "duration_time_mismatch",
                            "message": (
                                f"“{name}”声明时长 {declared_duration} 分钟与实际 "
                                f"{item_end - item_start} 分钟不一致。"
                            ),
                            "repairable": True,
                            "path": path,
                        }
                    )
            if item_start < start_window or item_end > end_window:
                hard.append(
                    {
                        "code": "outside_daily_window",
                        "message": f"“{name}”超出每日可活动时间窗。",
                        "repairable": True,
                        "path": path,
                    }
                )
            if item_start < previous_end:
                hard.append(
                    {
                        "code": "timeline_overlap",
                        "message": f"“{name}”与前一项或交通缓冲重叠。",
                        "repairable": True,
                        "path": path,
                    }
                )
            previous_end = max(previous_end, item_end)

        if day_index == 1 and arrival_time is not None:
            first_items = day.get("items") or []
            if first_items and minutes_from_midnight(first_items[0]["start_time"]) < arrival_time:
                hard.append(
                    {
                        "code": "arrival_constraint_violated",
                        "message": f"首日行程早于抵达约束 {hhmm_from_minutes(arrival_time)}。",
                        "repairable": True,
                        "path": "days[0].items[0]",
                    }
                )
        if day_index == len(plan_days) and departure_time is not None:
            last_items = day.get("items") or []
            if last_items and minutes_from_midnight(last_items[-1]["end_time"]) > departure_time:
                hard.append(
                    {
                        "code": "departure_constraint_violated",
                        "message": f"末日行程晚于返程约束 {hhmm_from_minutes(departure_time)}。",
                        "repairable": True,
                        "path": f"days[{day_index - 1}].items[{len(last_items) - 1}]",
                    }
                )

        legs = day.get("transport_legs") or []
        expected_legs = max(len(day.get("items") or []) - 1, 0)
        if len(legs) != expected_legs:
            hard.append(
                {
                    "code": "route_leg_count_mismatch",
                    "message": f"第 {day_index} 天的相邻路线腿不完整。",
                    "repairable": True,
                    "path": f"days[{day_index - 1}].transport_legs",
                }
            )
        for leg_index, leg in enumerate(legs):
            if leg.get("duration_minutes") is None:
                hard.append(
                    {
                        "code": "route_duration_unknown",
                        "message": "交通腿耗时未知；不得假定步行可达或耗时 0。",
                        "repairable": False,
                        "path": f"days[{day_index - 1}].transport_legs[{leg_index}]",
                    }
                )
            elif leg.get("status") == "estimated":
                warnings.append(
                    f"第 {day_index} 天交通腿 {leg.get('from')} → {leg.get('to')} 使用显式演示估算。"
                )

    all_names = [str(item.get("name") or "").lower() for item in all_items]
    if not all_items:
        hard.append(
            {
                "code": "no_itinerary_items",
                "message": "行程未生成任何可执行项目；不得提交空白计划。",
                "repairable": False,
                "path": "days",
            }
        )
    must_visit = [str(name).strip() for name in brief.get("must_visit") or [] if str(name).strip()]
    for name in must_visit:
        if not any(
            name.lower() in existing or existing in name.lower()
            for existing in all_names
            if existing
        ):
            hard.append(
                {
                    "code": "must_visit_missing",
                    "message": f"必去项“{name}”未进入行程。",
                    "repairable": True,
                    "path": "days",
                    "name": name,
                }
            )
    avoid = [
        *[str(name) for name in brief.get("avoid") or []],
        *[
            str(name)
            for companion in brief.get("companions") or []
            for name in companion.get("avoid") or []
        ],
    ]
    for blocked in avoid:
        blocked_lower = blocked.strip().lower()
        if not blocked_lower:
            continue
        if any(
            blocked_lower in existing or existing in blocked_lower
            for existing in all_names
            if existing
        ):
            hard.append(
                {
                    "code": "avoid_violated",
                    "message": f"行程包含避开项“{blocked}”。",
                    "repairable": True,
                    "path": "days",
                    "name": blocked,
                }
            )
    for lock in brief.get("locked_items") or []:
        role = _lock_role(lock)
        if role in {"arrival", "departure"}:
            continue
        if role == "date":
            lock_date = str(lock.get("target_ref") or "") if isinstance(lock, dict) else str(lock)
            present = lock_date in dates
        elif role == "day":
            raw_day = lock.get("day") if isinstance(lock, dict) else None
            if raw_day is None and isinstance(lock, dict):
                day_match = DAY_RE.search(
                    f"{lock.get('target_ref') or ''} {lock.get('reason') or ''}"
                )
                raw_day = int(day_match.group(1) or day_match.group(2)) if day_match else None
            try:
                day_number = int(raw_day) if raw_day is not None else 0
            except (TypeError, ValueError):
                day_number = 0
            present = 1 <= day_number <= len(plan_days) and bool(
                plan_days[day_number - 1].get("items")
            )
        else:
            present = any(_item_matches_lock(item, lock) for item in all_items)
        if not present:
            hard.append(
                {
                    "code": "locked_item_missing",
                    "message": f"锁定项“{_locked_name(lock)}”未保留在行程中。",
                    "repairable": False,
                    "path": "days",
                    "lock": lock,
                }
            )
    required_terms: list[str] = []
    forbidden_terms: list[str] = []
    for constraint in constraints["hard_constraints"]:
        positive = re.search(r"(?:必须|一定要|必须去|must)\s*([^，,。;；]{1,30})", constraint, re.I)
        negative = re.search(
            r"(?:避开|不要|不去|禁止|不能|avoid)\s*([^，,。;；]{1,30})", constraint, re.I
        )
        if positive:
            required_terms.append(positive.group(1).strip())
        if negative:
            forbidden_terms.append(negative.group(1).strip())
    for term in required_terms:
        if term and not any(term.lower() in name or name in term.lower() for name in all_names):
            hard.append(
                {
                    "code": "hard_constraint_missing",
                    "message": f"硬约束要求“{term}”进入行程。",
                    "repairable": True,
                    "path": "days",
                    "name": term,
                }
            )
    for term in forbidden_terms:
        if term and any(term.lower() in name or name in term.lower() for name in all_names):
            hard.append(
                {
                    "code": "hard_constraint_violated",
                    "message": f"行程违反硬约束：{term}。",
                    "repairable": True,
                    "path": "days",
                    "name": term,
                }
            )
    capacity_match = next(
        (
            re.search(r"(?:每天|每日)\s*(?:最多|不超过)\s*(\d+)\s*(?:个|项)", constraint)
            for constraint in constraints["hard_constraints"]
            if re.search(r"(?:每天|每日)\s*(?:最多|不超过)\s*(\d+)\s*(?:个|项)", constraint)
        ),
        None,
    )
    if capacity_match:
        limit = int(capacity_match.group(1))
        for day_index, day in enumerate(plan_days, start=1):
            if len(day.get("items") or []) > limit:
                hard.append(
                    {
                        "code": "daily_capacity_constraint_violated",
                        "message": f"第 {day_index} 天项目数超过硬约束上限 {limit}。",
                        "repairable": True,
                        "path": f"days[{day_index - 1}].items",
                    }
                )
    if constraints["accessibility"]:
        for item in all_items:
            features = item.get("accessibility_features")
            if features is not None:
                available = {str(value).lower() for value in features}
                needed = {str(value).lower() for value in constraints["accessibility"]}
                if available and not available.intersection(needed):
                    hard.append(
                        {
                            "code": "accessibility_constraint_violated",
                            "message": f"“{item.get('name')}”未满足无障碍要求。",
                            "repairable": True,
                            "path": "days",
                        }
                    )
        warnings.append("DEMO_ACCESSIBILITY_FIELDS_UNVERIFIED：无障碍属性未经实时核验。")
    if constraints["dietary"]:
        for item in all_items:
            if str(item.get("category") or "").lower() not in {"meal", "restaurant", "food"}:
                continue
            dietary_tags = item.get("dietary_tags")
            if not dietary_tags:
                hard.append(
                    {
                        "code": "dietary_constraint_unverified",
                        "message": f"餐饮项“{item.get('name')}”缺少饮食约束标签。",
                        "repairable": True,
                        "path": "days",
                    }
                )
            else:
                available = {str(value).lower() for value in dietary_tags}
                if not available.intersection(
                    {str(value).lower() for value in constraints["dietary"]}
                ):
                    hard.append(
                        {
                            "code": "dietary_constraint_violated",
                            "message": f"餐饮项“{item.get('name')}”不符合饮食约束。",
                            "repairable": True,
                            "path": "days",
                        }
                    )
    report = {
        "passed": not hard,
        "hard_failure_count": len(hard),
        "hard_failures": hard,
        "warnings": list(dict.fromkeys(warnings)),
        "checks": {
            "date_sequence": not any(f["code"] == "date_sequence_invalid" for f in hard),
            "time_continuity": not any(
                f["code"]
                in {
                    "timeline_overlap",
                    "outside_daily_window",
                    "item_time_invalid",
                    "item_time_non_positive",
                    "duration_time_mismatch",
                }
                for f in hard
            ),
            "non_empty_itinerary": not any(f["code"] == "no_itinerary_items" for f in hard),
            "evidence_references": not any(
                f["code"]
                in {
                    "evidence_reference_missing",
                    "evidence_reference_invalid",
                    "evidence_unavailable",
                }
                for f in hard
            ),
            "must_visit": not any(f["code"] == "must_visit_missing" for f in hard),
            "avoid": not any(f["code"] == "avoid_violated" for f in hard),
            "locked_items": not any(f["code"] == "locked_item_missing" for f in hard),
            "temporal_constraints": not any(
                f["code"]
                in {
                    "arrival_constraint_violated",
                    "departure_constraint_violated",
                    "arrival_departure_conflict",
                }
                for f in hard
            ),
            "route_completeness": not any(
                f["code"] in {"route_leg_count_mismatch", "route_duration_unknown"} for f in hard
            ),
        },
    }
    return report


def repair_plan(
    plan: dict[str, Any],
    brief: dict[str, Any],
    report: dict[str, Any],
    candidates: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[str]]:
    """Apply bounded deterministic repairs for repairable local-rule failures."""

    repaired = copy.deepcopy(plan)
    actions: list[str] = []
    hard_codes = {failure["code"] for failure in report.get("hard_failures", [])}
    must_visit = {str(name).strip().lower() for name in brief.get("must_visit") or []}
    avoid = {
        *[str(name).strip().lower() for name in brief.get("avoid") or []],
        *[
            str(name).strip().lower()
            for companion in brief.get("companions") or []
            for name in companion.get("avoid") or []
        ],
    }
    if hard_codes & {"avoid_violated", "duplicate_poi_same_day"}:
        for day in repaired.get("days") or []:
            kept = []
            names: set[str] = set()
            for item in day.get("items") or []:
                name = str(item.get("name") or "").lower()
                is_avoided = any(a and (a in name or name in a) for a in avoid)
                if is_avoided or name in names:
                    actions.append(f"移除冲突或重复项：{item.get('name')}")
                    continue
                names.add(name)
                kept.append(item)
            day["items"] = kept
    # Rebuild route legs for all currently adjacent pairs from explicit evidence.
    for day in repaired.get("days") or []:
        items = day.get("items") or []
        old_legs = day.get("transport_legs") or []
        legs = []
        for index in range(max(len(items) - 1, 0)):
            existing = old_legs[index] if index < len(old_legs) else None
            if existing and existing.get("duration_minutes") is not None:
                legs.append(existing)
            else:
                legs.append(
                    {
                        "from": items[index].get("name"),
                        "to": items[index + 1].get("name"),
                        "duration_minutes": 40,
                        "distance_meters": None,
                        "mode": "demo_buffer",
                        "provider": "local_demo",
                        "status": "estimated",
                        "basis": "确定性修复阶段的演示缓冲；非真实路线。",
                    }
                )
                actions.append(
                    f"为 {items[index].get('name')} → {items[index + 1].get('name')} 补充显式估算缓冲"
                )
        day["transport_legs"] = legs
    # Deterministically re-space items after any remove/time repair.
    if (
        hard_codes
        & {
            "timeline_overlap",
            "outside_daily_window",
            "item_time_invalid",
            "item_time_non_positive",
            "opening_hours_violation",
            "arrival_constraint_violated",
            "departure_constraint_violated",
            "accessibility_constraint_violated",
            "dietary_constraint_unverified",
            "dietary_constraint_violated",
            "hard_constraint_violated",
            "daily_capacity_constraint_violated",
        }
        or actions
    ):
        total_days = max(len(repaired.get("days") or []), 1)
        for day_index, day in enumerate(repaired.get("days") or [], start=1):
            start_window, end_window = daily_window(
                brief, day_index=day_index, total_days=total_days
            )
            cursor = start_window
            items = day.get("items") or []
            capacity_match = next(
                (
                    re.search(r"(?:每天|每日)\s*(?:最多|不超过)\s*(\d+)\s*(?:个|项)", constraint)
                    for constraint in brief.get("hard_constraints") or []
                    if re.search(r"(?:每天|每日)\s*(?:最多|不超过)\s*(\d+)\s*(?:个|项)", constraint)
                ),
                None,
            )
            capacity = int(capacity_match.group(1)) if capacity_match else None
            kept_count = 0
            kept_items: list[dict[str, Any]] = []
            kept_legs: list[dict[str, Any]] = []
            original_legs = day.get("transport_legs") or []
            for item in items:
                duration = int(item.get("duration_minutes") or 90)
                duration = max(30, min(duration, 480))
                if not item.get("locked") and (
                    (
                        "accessibility_constraint_violated" in hard_codes
                        and item.get("accessibility_features") is not None
                        and not {
                            str(value).lower() for value in item.get("accessibility_features") or []
                        }.intersection(
                            {str(value).lower() for value in brief.get("accessibility") or []}
                        )
                    )
                    or (
                        {
                            "dietary_constraint_unverified",
                            "dietary_constraint_violated",
                        }
                        & hard_codes
                        and str(item.get("category") or "").lower()
                        in {"meal", "restaurant", "food"}
                    )
                    or (
                        "hard_constraint_violated" in hard_codes
                        and any(
                            term
                            and (
                                term in str(item.get("name") or "").lower()
                                or str(item.get("name") or "").lower() in term
                            )
                            for term in avoid
                        )
                    )
                ):
                    actions.append(f"移除违反约束项目：{item.get('name')}")
                    continue
                if capacity is not None and kept_count >= capacity:
                    if not item.get("locked"):
                        actions.append(f"超过每日容量，移除非锁定项：{item.get('name')}")
                        continue
                if kept_items:
                    leg_index = max(kept_count - 1, 0)
                    leg = (
                        original_legs[min(leg_index, len(original_legs) - 1)]
                        if original_legs
                        else None
                    )
                    cursor += int((leg or {}).get("duration_minutes") or 40)
                    kept_legs.append(
                        {
                            "from": kept_items[-1].get("name"),
                            "to": item.get("name"),
                            **(
                                {
                                    key: value
                                    for key, value in (leg or {}).items()
                                    if key not in {"from", "to"}
                                }
                                or {
                                    "duration_minutes": 40,
                                    "distance_meters": None,
                                    "mode": "demo_buffer",
                                    "provider": "local_demo",
                                    "status": "estimated",
                                    "basis": "确定性修复阶段的演示缓冲；非真实路线。",
                                }
                            ),
                        }
                    )
                if cursor + duration > end_window:
                    # Keep must-visit and locked items; remove lowest-priority extras first.
                    is_required = str(item.get("name") or "").lower() in must_visit or bool(
                        item.get("locked")
                    )
                    if not is_required:
                        actions.append(f"超出时间窗，移除非必去项：{item.get('name')}")
                        continue
                    original_duration = duration
                    duration = max(15, end_window - cursor)
                    if duration < original_duration:
                        actions.append(
                            f"窗口不足，显式缩短时长：{item.get('name')} "
                            f"{original_duration}→{duration} 分钟"
                        )
                item["start_time"] = hhmm_from_minutes(cursor)
                item["end_time"] = hhmm_from_minutes(cursor + duration)
                item["duration_minutes"] = duration
                cursor += duration
                kept_count += 1
                kept_items.append(item)
                if cursor >= end_window:
                    break
            day["items"] = kept_items
            day["transport_legs"] = kept_legs
    return repaired, list(dict.fromkeys(actions))


def add_missing_must_visit(
    plan: dict[str, Any],
    brief: dict[str, Any],
    candidates: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[str]]:
    repaired = copy.deepcopy(plan)
    actions: list[str] = []
    existing = {
        str(item.get("name") or "").lower()
        for day in repaired.get("days") or []
        for item in day.get("items") or []
    }
    for raw_name in brief.get("must_visit") or []:
        name = str(raw_name).strip()
        if not name or any(name.lower() in old or old in name.lower() for old in existing if old):
            continue
        candidate = next(
            (
                item
                for item in candidates
                if name.lower() in str(item.get("name") or "").lower()
                or str(item.get("name") or "").lower() in name.lower()
            ),
            None,
        )
        if not candidate or not repaired.get("days"):
            continue
        day = min(repaired["days"], key=lambda value: len(value.get("items") or []))
        day_items = day.setdefault("items", [])
        day_items.append(
            {
                "item_id": f"item_{candidate.get('evidence_id', 'candidate')}",
                "name": candidate["name"],
                "category": candidate.get("category", "sight"),
                "start_time": "18:00",
                "end_time": "19:00",
                "duration_minutes": min(int(candidate.get("duration_minutes") or 90), 60),
                "evidence_id": candidate.get("evidence_id"),
                "price": candidate.get("price"),
                "price_status": candidate.get("price_status", "unknown"),
                "locked": False,
                "provider": candidate.get("provider"),
                "status": candidate.get("status"),
            }
        )
        existing.add(name.lower())
        actions.append(f"补充必去项：{name}")
    return repaired, actions


def validate_budget_gate(plan: dict[str, Any]) -> dict[str, Any]:
    budget = plan.get("budget") or {}
    passed = (
        isinstance(budget, dict)
        and len(budget.get("categories") or []) == 7
        and budget_matches_arithmetic(budget)
    )
    failures: list[dict[str, Any]] = []
    if not passed:
        failures.append(
            {
                "code": "budget_arithmetic_invalid",
                "message": "预算七分类或确定性算术校验失败。",
                "repairable": False,
                "path": "budget",
            }
        )
    return {
        "passed": passed,
        "hard_failure_count": len(failures),
        "hard_failures": failures,
        "warnings": list(budget.get("warnings") or []),
        "checks": {
            "seven_categories": len(budget.get("categories") or []) == 7,
            "arithmetic": passed,
        },
    }
