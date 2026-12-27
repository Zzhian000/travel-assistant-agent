from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import Settings
from .contract_schemas import (
    BudgetDelta,
    BudgetInput,
    BudgetLine,
    BudgetSummary,
    ChangeOp,
    CostRange,
    DayDiff,
    Destination,
    EditProposal,
    EditProposalSummary,
    EvidenceItem,
    ItemDiff,
    ItineraryPlan,
    LockedItemInput,
    PendingInterrupt,
    PlaceInput,
    PlanDay,
    PlanItem,
    PlanPlace,
    PlanWarning,
    ProposalDiff,
    ResourceRef,
    TaskError,
    TaskSnapshot,
    TravelerProfile,
    TripBrief,
    TripPlanCreateRequest,
    TripSnapshot,
    ValidationSummary,
    VersionSummary,
)
from .database import utcnow
from .orm import (
    ChangeProposal,
    PlanVersion,
    TaskEvent,
    TaskRow,
    Trip,
    TripBriefVersion,
)
from .textutil import sha256_text

CITY_CODES = {
    "杭州": "CN-330100",
    "上海": "CN-310100",
    "北京": "CN-110100",
}
CITY_TIMEZONES = {
    "CN-330100": "Asia/Shanghai",
    "CN-310100": "Asia/Shanghai",
    "CN-110100": "Asia/Shanghai",
}

STAGE_MAP = {
    "intake": "normalize_input",
    "context_build": "load_context",
    "research": "research",
    "planner": "plan",
    "plan": "plan",
    "validate": "validate",
    "repair": "repair",
    "budget": "finalize",
    "finalize": "finalize",
    "clarify": "clarify",
    "edit_intake": "resolve_change",
    "edit_apply": "propose",
    "resolve_change": "resolve_change",
    "impact_research": "impact_research",
    "propose": "propose",
    "claimed": "normalize_input",
    "queued": "normalize_input",
}


def contract_stage(value: str | None) -> str | None:
    if not value:
        return None
    return STAGE_MAP.get(value, value if value in STAGE_MAP.values() else None)


def _parse_raw_text(raw: str) -> dict[str, Any]:
    parsed: dict[str, Any] = {}
    origin_match = (
        re.search(r"(?:从|由)\s*([\u4e00-\u9fffA-Za-z·]{2,12}?)\s*(?:出发|启程|动身)", raw)
        or re.search(r"出发地(?:是|为|[:：])?\s*([\u4e00-\u9fffA-Za-z·]{2,12})", raw)
        or re.search(r"(?:从|由)\s*([\u4e00-\u9fffA-Za-z·]{2,12}?)\s*(?:到|去|前往)", raw)
    )
    if origin_match:
        parsed["origin"] = origin_match.group(1).strip()
    destination_match = (
        re.search(
            r"(?:从|由)\s*[\u4e00-\u9fffA-Za-z·]{2,12}?\s*(?:到|去|前往)\s*"
            r"([\u4e00-\u9fffA-Za-z·]{2,12}?)(?=\s*(?:玩|旅游|旅行|待|逛|自由行|[，,。；;]|$|\d))",
            raw,
        )
        or re.search(
            r"(?:去|前往|到)\s*([\u4e00-\u9fffA-Za-z·]{2,12}?)"
            r"(?=\s*(?:玩|旅游|旅行|待|逛|自由行|[，,。；;]|$|\d))",
            raw,
        )
        or re.search(r"目的地(?:是|为|[:：])?\s*([\u4e00-\u9fffA-Za-z·]{2,12})", raw)
    )
    if destination_match:
        parsed["destination"] = destination_match.group(1).strip()
    dates = re.findall(r"\b(20\d{2}-\d{2}-\d{2})\b", raw)
    if dates:
        parsed["start_date"] = dates[0]
        if len(dates) > 1:
            parsed["end_date"] = dates[1]
    travelers = re.search(r"(\d+)\s*(?:人|位)", raw)
    if travelers:
        parsed["travelers"] = int(travelers.group(1))
    budget = re.search(r"(?:预算|人均)\D*(\d+(?:\.\d+)?)\s*(?:元|块)?", raw)
    if budget:
        parsed["budget_total"] = float(budget.group(1))
    return parsed


def legacy_brief_from_request(payload: TripPlanCreateRequest) -> dict[str, Any]:
    brief_input = payload.brief
    raw = dict(_parse_raw_text(payload.raw_text or ""))
    if brief_input is None:
        return {**raw, "natural_language": payload.raw_text}
    count = brief_input.traveler_count
    destination = brief_input.destinations[0] if brief_input.destinations else None
    destination_name = (
        destination.name or destination.city_code
        if destination is not None
        else raw.get("destination")
    )
    budget_total = None
    if brief_input.budget:
        budget_total = brief_input.budget.amount_minor / 100
        if brief_input.budget.basis == "per_person" and count:
            budget_total *= count
    pace_map = {
        "relaxed": "relaxed",
        "moderate": "balanced",
        "intensive": "fast",
    }
    must_names = [
        place.name or place.entity_id or place.city_code
        for place in brief_input.must_visit
        if place.name or place.entity_id or place.city_code
    ]
    locked = [
        {
            "name": lock.target_ref,
            "target_ref": lock.target_ref,
            "target_kind": lock.target_kind,
            "reason": lock.reason,
        }
        for lock in brief_input.locked_items
        if lock.target_kind in {"item", "place", "date", "day"}
    ]
    internal = {
        "natural_language": payload.raw_text,
        "origin": brief_input.origin or raw.get("origin"),
        "destination": destination_name,
        "start_date": brief_input.start_date.isoformat() if brief_input.start_date else None,
        "end_date": brief_input.end_date.isoformat() if brief_input.end_date else None,
        "travelers": count,
        "budget_total": budget_total,
        "currency": brief_input.budget.currency if brief_input.budget else "CNY",
        "preferences": list(brief_input.preferences),
        "pace": pace_map.get(brief_input.pace) if brief_input.pace else None,
        "transport": brief_input.transport_modes[0] if brief_input.transport_modes else None,
        "transport_modes": list(brief_input.transport_modes),
        "accommodation": brief_input.accommodation,
        "companions": [
            {
                "name": profile.role,
                "preferences": list(profile.preferences),
                "hard_constraints": list(profile.hard_constraints),
            }
            for profile in brief_input.traveler_profile
        ],
        "must_visit": [name for name in must_names if name],
        "avoid": list(brief_input.avoid),
        "locked_items": locked,
        "arrival_constraint": brief_input.arrival_constraint,
        "departure_constraint": brief_input.departure_constraint,
        "accessibility": list(brief_input.accessibility),
        "dietary": list(brief_input.dietary),
        "daily_start_time": "09:00",
        "daily_end_time": "19:00",
        "known_costs": {},
        "_contract_brief": payload.model_dump(mode="json"),
        "_contract_context": payload.client_context.model_dump(mode="json"),
    }
    for key, value in raw.items():
        if internal.get("destination") is None and key == "destination":
            internal[key] = value
        if internal.get("origin") is None and key == "origin":
            internal[key] = value
        if internal.get("start_date") is None and key == "start_date":
            internal[key] = value
        if internal.get("end_date") is None and key == "end_date":
            internal[key] = value
        if internal.get("travelers") is None and key == "travelers":
            internal[key] = value
        if internal.get("budget_total") is None and key == "budget_total":
            internal[key] = value
    return internal


def _city_from_name(destination: str | None) -> tuple[str, str, str]:
    name = (destination or "待确认目的地").strip()
    for city, code in CITY_CODES.items():
        if city in name or city in name:
            return code, name, CITY_TIMEZONES.get(code, "Asia/Shanghai")
    if re.fullmatch(r"CN-[A-Z0-9-]+", name):
        return name, name, "Asia/Shanghai"
    return f"CN-{sha256_text(name)[:8].upper()}", name, "Asia/Shanghai"


def contract_brief_from_internal(
    brief: dict[str, Any], normalized_at: datetime | None = None
) -> TripBrief:
    source = brief.get("_contract_brief") or {}
    source_trip = source.get("brief") if isinstance(source, dict) else None
    # The original contract brief is stored under brief._contract_brief.brief for hybrid/form input.
    raw_brief = (
        source_trip
        if isinstance(source_trip, dict)
        else (source if isinstance(source, dict) else {})
    )
    destinations_raw = raw_brief.get("destinations") if raw_brief else None
    destinations: list[Destination] = []
    if destinations_raw:
        for item in destinations_raw:
            name = (
                item.get("name")
                or item.get("city_code")
                or str(brief.get("destination") or "待确认目的地")
            )
            code = item.get("city_code") or _city_from_name(name)[0]
            destinations.append(
                Destination(
                    city_code=code,
                    name=name,
                    country_code=item.get("country_code"),
                    timezone=CITY_TIMEZONES.get(code, "Asia/Shanghai"),
                )
            )
    if not destinations:
        code, name, timezone = _city_from_name(str(brief.get("destination") or "待确认目的地"))
        destinations = [
            Destination(city_code=code, name=name, country_code="CN", timezone=timezone)
        ]
    start_raw = raw_brief.get("start_date") or brief.get("start_date")
    end_raw = raw_brief.get("end_date") or brief.get("end_date")
    start_date = date.fromisoformat(str(start_raw)) if start_raw else date.today()
    end_date = date.fromisoformat(str(end_raw)) if end_raw else start_date
    count = raw_brief.get("traveler_count") or brief.get("travelers") or 1
    budget_raw = raw_brief.get("budget") or {}
    if budget_raw:
        budget = BudgetInput(**budget_raw)
    else:
        budget = BudgetInput(
            amount_minor=int(round(float(brief.get("budget_total") or 0) * 100)),
            currency=str(brief.get("currency") or "CNY").upper(),
            basis="total",
            includes=[],
        )
    profiles = [TravelerProfile(**item) for item in raw_brief.get("traveler_profile") or []]
    if not profiles:
        for companion in brief.get("companions") or []:
            profiles.append(
                TravelerProfile(
                    role=str(companion.get("name") or "同行者"),
                    preferences=list(companion.get("preferences") or []),
                    hard_constraints=list(companion.get("hard_constraints") or []),
                )
            )
    shared_constraints = [
        str(item).strip() for item in brief.get("hard_constraints") or [] if str(item).strip()
    ]
    if shared_constraints:
        if profiles:
            existing = {item.lower() for item in profiles[0].hard_constraints}
            profiles[0].hard_constraints = [
                *profiles[0].hard_constraints,
                *[item for item in shared_constraints if item.lower() not in existing],
            ]
        else:
            profiles.append(
                TravelerProfile(
                    role="shared_constraints",
                    preferences=[],
                    hard_constraints=shared_constraints,
                )
            )
    must_visit = [
        PlaceInput(**item) if isinstance(item, dict) else PlaceInput(name=str(item))
        for item in raw_brief.get("must_visit")
        or [{"name": name} for name in brief.get("must_visit") or []]
    ]
    locked_source = (
        brief.get("locked_items")
        if "_contract_brief" in brief and brief.get("locked_items") is not None
        else (
            raw_brief.get("locked_items")
            or [
                {"target_ref": str(item), "target_kind": "item", "reason": "用户锁定"}
                for item in brief.get("locked_items") or []
            ]
        )
    )
    locked = []
    for item in locked_source:
        if isinstance(item, dict):
            locked.append(
                LockedItemInput(
                    target_kind=item.get("target_kind") or "item",
                    target_ref=str(
                        item.get("target_ref") or item.get("name") or item.get("target") or "locked"
                    ),
                    reason=str(item.get("reason") or "用户锁定"),
                )
            )
        else:
            locked.append(
                LockedItemInput(target_kind="item", target_ref=str(item), reason="用户锁定")
            )
    pace = raw_brief.get("pace")
    if pace is None and brief.get("pace"):
        pace = {
            "balanced": "moderate",
            "moderate": "moderate",
            "relaxed": "relaxed",
            "fast": "intensive",
            "intensive": "intensive",
        }.get(str(brief.get("pace")), None)
    return TripBrief(
        origin=brief.get("origin") or raw_brief.get("origin"),
        destinations=destinations,
        start_date=start_date,
        end_date=end_date,
        traveler_count=int(count),
        traveler_profile=profiles,
        budget=budget,
        preferences=list(brief.get("preferences") or raw_brief.get("preferences") or []),
        pace=pace,
        transport_modes=list(
            raw_brief.get("transport_modes")
            or (
                [brief.get("transport")]
                if brief.get("transport")
                in {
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
                }
                else []
            )
        ),
        accommodation=brief.get("accommodation") or raw_brief.get("accommodation"),
        must_visit=[
            PlaceInput(name=str(item))
            for item in (brief.get("must_visit") or [])
            if str(item).strip()
        ]
        or must_visit,
        avoid=list(brief.get("avoid") or raw_brief.get("avoid") or []),
        locked_items=locked,
        accessibility=list(brief.get("accessibility") or raw_brief.get("accessibility") or []),
        dietary=list(brief.get("dietary") or raw_brief.get("dietary") or []),
        normalized_at=normalized_at or utcnow(),
    )


def _minor(value: float | None) -> int | None:
    if value is None:
        return None
    return int(round(float(value) * 100))


def _status_contract(value: str | None) -> str:
    return {
        "demo": "unverified",
        "sourced": "sourced",
        "estimated": "estimated",
        "user_provided": "user_provided",
        "unverified": "unverified",
        "unavailable": "unavailable",
    }.get(str(value or ""), "unverified")


def _warning_code(message: str) -> tuple[str, str]:
    if "天气" in message:
        return "WEATHER_UNAVAILABLE", "warning.weather.unavailable"
    if "开放" in message:
        return "OPENING_HOURS_UNVERIFIED", "warning.opening.unverified"
    if "估算" in message or "路线" in message:
        return "ROUTE_ESTIMATED", "warning.route.estimated"
    if "未知" in message or "预算" in message:
        return "UNKNOWN_PRICE", "warning.budget.unknown_price"
    if "演示" in message or "demo" in message.lower() or "非实时" in message:
        return "SEED_DEMO_SOURCE", "warning.source.seed_demo"
    return "PLAN_WARNING", "warning.plan.generic"


def evidence_to_contract(evidence: dict[str, Any], mode: str) -> EvidenceItem:
    normalized = evidence.get("normalized") or {}
    kind = str(evidence.get("kind") or "poi")
    provider = str(evidence.get("provider") or "unknown")
    if kind == "poi":
        source_type = "user_input" if provider == "user_input" else "place_tool"
    elif kind == "weather":
        source_type = "weather_tool"
    elif kind == "route":
        source_type = "route_tool"
    else:
        source_type = "deterministic_rule"
    if provider == "user_input":
        source_class = "user_provided"
    elif provider == "local_demo" and evidence.get("status") in {
        "demo",
        "unverified",
    }:
        source_class = "seed_demo"
    elif evidence.get("status") == "estimated":
        source_class = "estimated"
    else:
        source_class = "live_provider"
    content = str(evidence.get("content") or "")
    raw_hash = evidence.get("content_sha256")
    if raw_hash and not str(raw_hash).startswith("sha256:"):
        raw_hash = f"sha256:{raw_hash}"
    raw_hash = raw_hash or f"sha256:{sha256_text(content)}"
    coverage = [
        key
        for key, value in normalized.items()
        if value is not None and key not in {"demo", "is_demo_seed"}
    ]
    if not coverage:
        coverage = ["content"]
    applied: list[date] = []
    for raw_date in evidence.get("applicable_dates") or []:
        try:
            applied.append(date.fromisoformat(str(raw_date)))
        except ValueError:
            continue
    retrieved = evidence.get("retrieved_at")
    if isinstance(retrieved, str):
        retrieved = datetime.fromisoformat(retrieved.replace("Z", "+00:00")).replace(tzinfo=None)
    valid_until = evidence.get("valid_until")
    if isinstance(valid_until, str):
        valid_until = datetime.fromisoformat(valid_until.replace("Z", "+00:00")).replace(
            tzinfo=None
        )
    uri = evidence.get("source_url") or evidence.get("source_uri")
    if not uri and evidence.get("source_record_id"):
        record = str(evidence["source_record_id"])
        uri = (
            record
            if record.startswith(("http://", "https://"))
            else f"source://{provider}/{record}"
        )
    status = _status_contract(evidence.get("status"))
    return EvidenceItem(
        evidence_id=str(evidence["evidence_id"]),
        source_type=source_type,
        source_class=source_class,
        provider=provider,
        title=str(evidence.get("title") or "未命名证据"),
        source_uri=uri,
        retrieved_at=retrieved or utcnow(),
        valid_until=valid_until,
        applicable_dates=applied,
        status=status,
        confidence=float(
            evidence.get("confidence")
            if evidence.get("confidence") is not None
            else (0.0 if status == "unavailable" else 0.5)
        ),
        coverage_fields=coverage[:30],
        mode="demo" if mode == "demo" else "live",
        degraded=(mode == "demo" or status in {"unavailable", "unverified"}),
        citation_label=f"{provider} · {evidence.get('title')}",
        content_sha256=raw_hash,
    )


def _budget_summary(internal: dict[str, Any]) -> BudgetSummary:
    currency = str(internal.get("currency") or "CNY").upper()
    raw_lines = list(internal.get("categories") or [])
    lines: list[BudgetLine] = []
    statuses = {"known", "estimated", "unknown", "user_provided"}
    for line in raw_lines:
        status = str(line.get("price_status") or "unknown")
        if status not in statuses:
            status = "unknown"
        unknown = status == "unknown"
        lines.append(
            BudgetLine(
                category=line["category"],
                amount_min_minor=None if unknown else _minor(line.get("amount_min")),
                amount_max_minor=None if unknown else _minor(line.get("amount_max")),
                currency=str(line.get("currency") or currency).upper(),
                price_status=status,
                evidence_ids=[],
                unknown_reason=str(line.get("basis")) if unknown else None,
            )
        )
    budget_total = _minor(internal.get("budget_total")) or 0
    unknown_count = int(internal.get("unknown_count") or 0)
    return BudgetSummary(
        currency=currency,
        budget_amount_minor=budget_total,
        budget_basis="total",
        total_known_minor=_minor(internal.get("total_known_max")) or 0,
        unknown_count=unknown_count,
        budget_gap_minor=None if unknown_count > 0 else _minor(internal.get("budget_gap_max")),
        within_budget=None if unknown_count > 0 else internal.get("within_budget"),
        lines=lines,
    )


def itinerary_plan_contract(
    snapshot: dict[str, Any],
    *,
    version: int,
    created_at: datetime,
    mode: str,
    source_task_id: str | None = None,
    source_proposal_id: str | None = None,
    restored_from: int | None = None,
    brief_version: int = 1,
) -> ItineraryPlan:
    brief = contract_brief_from_internal(snapshot.get("brief") or {}, created_at)
    city_code = brief.destinations[0].city_code
    days: list[PlanDay] = []
    for index, day in enumerate(snapshot.get("days") or [], start=1):
        items: list[PlanItem] = []
        for raw_item in day.get("items") or []:
            ev_id = raw_item.get("evidence_id")
            price = raw_item.get("price")
            status = _status_contract(raw_item.get("evidence_status") or raw_item.get("status"))
            item_type = "place"
            items.append(
                PlanItem(
                    item_id=str(raw_item.get("item_id") or f"item_{ev_id or index}"),
                    type=item_type,
                    title=str(raw_item.get("name") or raw_item.get("title") or "未命名行程项"),
                    start_time=str(raw_item.get("start_time") or "09:00"),
                    end_time=str(raw_item.get("end_time") or "10:00"),
                    duration_minutes=int(raw_item.get("duration_minutes") or 60),
                    place=PlanPlace(
                        entity_id=raw_item.get("place_id"),
                        name=str(raw_item.get("name") or raw_item.get("title") or "未命名地点"),
                        city_code=city_code,
                        address=raw_item.get("address") or None,
                        location=None,
                        image_url=raw_item.get("image_url"),
                        image_thumb_url=raw_item.get("image_thumb_url"),
                        image_credit=raw_item.get("image_credit"),
                        image_source_url=raw_item.get("image_source_url"),
                    ),
                    locked=bool(raw_item.get("locked")),
                    evidence_ids=[str(ev_id)] if ev_id else [],
                    status=status,
                    cost=CostRange(
                        amount_min_minor=_minor(price),
                        amount_max_minor=_minor(price),
                        currency=str(snapshot.get("currency") or "CNY").upper(),
                        price_status=str(raw_item.get("price_status") or "unknown")
                        if raw_item.get("price_status")
                        in {"known", "estimated", "unknown", "user_provided"}
                        else "unknown",
                    ),
                    note=raw_item.get("basis"),
                )
            )
        days.append(
            PlanDay(
                day_id=f"day_{index}",
                date=date.fromisoformat(str(day["date"])),
                day_index=index,
                title=str(day.get("title") or f"第 {index} 天"),
                summary=str(day.get("summary") or f"第 {index} 天行程安排"),
                items=items,
                day_warning_keys=[],
            )
        )
    warnings: list[PlanWarning] = []
    for index, message in enumerate(snapshot.get("warnings") or [], start=1):
        code, key = _warning_code(str(message))
        warnings.append(
            PlanWarning(
                warning_id=f"warn_{index}_{code.lower()}",
                code=code,
                severity="caution",
                message_key=key,
                day_id=None,
                item_id=None,
                evidence_ids=[],
            )
        )
    validation_raw = snapshot.get("validation") or {}
    validation = ValidationSummary(
        hard_constraints_passed=bool(validation_raw.get("passed", True)),
        repair_count=min(max(int(snapshot.get("repair_count") or 0), 0), 2),
        warning_count=len(warnings),
        rule_set_version="travel-rules-v1",
        validated_at=created_at,
    )
    if restored_from is not None:
        source_kind = "restored_version"
    elif source_proposal_id:
        source_kind = "confirmed_proposal"
    else:
        source_kind = "initial_task"
    refs = list(
        dict.fromkeys(
            [
                *[
                    str(item.get("evidence_id"))
                    for day in snapshot.get("days") or []
                    for item in day.get("items") or []
                    if item.get("evidence_id")
                ],
                *[
                    str(item.get("evidence_id"))
                    for item in snapshot.get("evidence") or []
                    if isinstance(item, dict) and item.get("evidence_id")
                ],
                *[str(item) for item in snapshot.get("evidence_ids") or [] if item],
            ]
        )
    )
    return ItineraryPlan(
        plan_version=version,
        trip_id=str(snapshot.get("trip_id") or ""),
        brief_version=brief_version,
        title=str(snapshot.get("title") or "旅行计划"),
        summary=(
            str((snapshot.get("generation") or {}).get("overall_suggestions") or "").strip() or None
        ),
        days=days,
        budget_summary=_budget_summary(snapshot.get("budget") or {}),
        evidence_refs=refs,
        warnings=warnings,
        validation_summary=validation,
        source_kind=source_kind,
        source_task_id=source_task_id,
        source_proposal_id=source_proposal_id,
        restored_from=restored_from,
        created_at=created_at,
    )


def plan_contract_from_row(row: PlanVersion, mode: str) -> ItineraryPlan:
    return itinerary_plan_contract(
        row.snapshot_json,
        version=row.version,
        created_at=row.created_at,
        mode=mode,
        source_task_id=row.created_by_task_id,
        source_proposal_id=row.source_proposal_id,
        restored_from=row.restored_from_version,
        brief_version=row.brief_version,
    )


def version_summary_from_row(row: PlanVersion, trip: Trip) -> VersionSummary:
    snapshot = row.snapshot_json or {}
    if row.restored_from_version is not None:
        source_kind = "restored_version"
    elif row.source_proposal_id:
        source_kind = "confirmed_proposal"
    else:
        source_kind = "initial_task"
    return VersionSummary(
        version=row.version,
        is_current=row.version == trip.current_plan_version,
        title=str(snapshot.get("title") or trip.title),
        summary=f"{len(snapshot.get('days') or [])} 日行程",
        source_kind=source_kind,
        source_task_id=row.created_by_task_id,
        source_proposal_id=row.source_proposal_id,
        restored_from=row.restored_from_version,
        created_at=row.created_at,
        snapshot_url=f"/api/v1/trips/{trip.trip_id}?version={row.version}",
    )


def proposal_summary_contract(row: ChangeProposal) -> EditProposalSummary:
    return EditProposalSummary(
        proposal_id=row.proposal_id,
        status=row.status,
        base_version=row.base_version,
        summary=row.instruction or "局部调整提案",
        expires_at=row.expires_at,
        updated_at=row.updated_at,
        resource_url=f"/api/v1/trips/{row.trip_id}/edit-proposals/{row.proposal_id}",
    )


def trip_snapshot_contract(
    session: Session,
    trip: Trip,
    *,
    settings: Settings,
    requested_version: int | None = None,
) -> TripSnapshot:
    versions = list(
        session.scalars(
            select(PlanVersion)
            .where(PlanVersion.trip_id == trip.trip_id)
            .order_by(PlanVersion.version.desc())
        ).all()
    )
    target_version = requested_version or trip.current_plan_version
    target = next((row for row in versions if row.version == target_version), None)
    if target is not None:
        brief_data = target.snapshot_json.get("brief") or {}
        normalized_at = target.created_at
        plan = plan_contract_from_row(target, settings.app_mode)
        evidence = [
            evidence_to_contract(ev, settings.app_mode) for ev in target.evidence_json or []
        ]
    else:
        brief_row = session.scalar(
            select(TripBriefVersion)
            .where(TripBriefVersion.trip_id == trip.trip_id)
            .order_by(TripBriefVersion.version.desc())
        )
        brief_data = brief_row.brief_json if brief_row else {}
        normalized_at = brief_row.created_at if brief_row else trip.created_at
        plan = None
        evidence = []
    brief = contract_brief_from_internal(brief_data, normalized_at)
    now = utcnow()
    proposals = list(
        session.scalars(
            select(ChangeProposal).where(
                ChangeProposal.trip_id == trip.trip_id,
                ChangeProposal.status.in_(("generating", "ready")),
                ChangeProposal.active_key.is_not(None),
            )
        ).all()
    )
    active = None
    for proposal in proposals:
        if proposal.status == "ready" and proposal.expires_at <= now:
            continue
        active = proposal_summary_contract(proposal)
        break
    mode = settings.app_mode
    degraded = mode == "demo" or bool(
        (target.snapshot_json.get("provider_info") or {}).get("warnings") if target else False
    )
    version_number = target.version if target else 0
    return TripSnapshot(
        trip_id=trip.trip_id,
        status="deleting" if trip.status == "deleting" else "active",
        current_plan_version=trip.current_plan_version,
        etag=f'"plan-{version_number}"',
        brief=brief,
        plan=plan,
        evidence=[item for item in evidence if item.evidence_id],
        active_proposal=active,
        mode=mode,
        degraded=degraded,
        updated_at=trip.updated_at,
    )


def _validation_contract(
    raw: dict[str, Any], created_at: datetime, repair_count: int = 0
) -> ValidationSummary:
    return ValidationSummary(
        hard_constraints_passed=bool(raw.get("passed", False)),
        repair_count=min(max(repair_count, 0), 2),
        warning_count=len(raw.get("warnings") or []),
        rule_set_version="travel-rules-v1",
        validated_at=created_at,
    )


def _contract_plan_item(raw: dict[str, Any], city_code: str) -> PlanItem:
    price = raw.get("price")
    status = _status_contract(raw.get("evidence_status") or raw.get("status"))
    return PlanItem(
        item_id=str(raw.get("item_id") or f"item_{raw.get('evidence_id', 'unknown')}"),
        type="place",
        title=str(raw.get("name") or raw.get("title") or "未命名行程项"),
        start_time=str(raw.get("start_time") or "09:00"),
        end_time=str(raw.get("end_time") or "10:00"),
        duration_minutes=int(raw.get("duration_minutes") or 60),
        place=PlanPlace(
            entity_id=raw.get("place_id"),
            name=str(raw.get("name") or raw.get("title") or "未命名地点"),
            city_code=city_code,
        ),
        locked=bool(raw.get("locked")),
        evidence_ids=[str(raw["evidence_id"])] if raw.get("evidence_id") else [],
        status=status,
        cost=CostRange(
            amount_min_minor=_minor(price),
            amount_max_minor=_minor(price),
            currency="CNY",
            price_status=raw.get("price_status")
            if raw.get("price_status") in {"known", "estimated", "unknown", "user_provided"}
            else "unknown",
        ),
        note=None,
    )


def _proposal_diff(
    base: dict[str, Any],
    candidate: dict[str, Any],
    *,
    base_version: int,
    candidate_version: int,
) -> ProposalDiff:
    brief = contract_brief_from_internal(base.get("brief") or {})
    city_code = brief.destinations[0].city_code
    base_days = base.get("days") or []
    cand_days = candidate.get("days") or []
    explicit_replacements = {
        str(change.get("target") or "").lower(): str(change.get("replacement") or "")
        for change in candidate.get("diff") or []
        if change.get("type") == "replace"
    }
    day_diffs: list[DayDiff] = []
    max_days = max(len(base_days), len(cand_days))
    for index in range(max_days):
        bday = base_days[index] if index < len(base_days) else None
        cday = cand_days[index] if index < len(cand_days) else None
        b_items = {item.get("name"): item for item in (bday or {}).get("items") or []}
        c_items = {item.get("name"): item for item in (cday or {}).get("items") or []}
        c_items_lower = {str(name).lower(): (name, item) for name, item in c_items.items()}
        replaced_new_names: set[str] = set()
        changes: list[ItemDiff] = []
        for name, raw in b_items.items():
            before = _contract_plan_item(raw, city_code)
            if name in c_items:
                after = _contract_plan_item(c_items[name], city_code)
                moved = (bday or {}).get("date") != (cday or {}).get(
                    "date"
                ) or before.start_time != after.start_time
                changes.append(
                    ItemDiff(
                        change_kind="moved" if moved else "unchanged",
                        item_id=before.item_id,
                        before=before,
                        after=after,
                        time_delta_minutes=None,
                        cost_delta_minor=None,
                    )
                )
            else:
                replacement_name = explicit_replacements.get(str(name or "").lower())
                replacement = c_items_lower.get(str(replacement_name or "").lower())
                if replacement is not None:
                    new_name, raw_after = replacement
                    after = _contract_plan_item(raw_after, city_code)
                    replaced_new_names.add(str(new_name))
                    changes.append(
                        ItemDiff(
                            change_kind="replaced",
                            item_id=before.item_id,
                            before=before,
                            after=after,
                            time_delta_minutes=None,
                            cost_delta_minor=None,
                        )
                    )
                else:
                    changes.append(
                        ItemDiff(
                            change_kind="removed",
                            item_id=before.item_id,
                            before=before,
                            after=None,
                            time_delta_minutes=None,
                            cost_delta_minor=None,
                        )
                    )
        for name, raw in c_items.items():
            if name not in b_items and str(name) not in replaced_new_names:
                after = _contract_plan_item(raw, city_code)
                changes.append(
                    ItemDiff(
                        change_kind="added",
                        item_id=after.item_id,
                        before=None,
                        after=after,
                        time_delta_minutes=None,
                        cost_delta_minor=None,
                    )
                )
        if bday and cday:
            if any(change.change_kind != "unchanged" for change in changes):
                kind = "changed"
            elif [item.get("name") for item in b_items.values()] != [
                item.get("name") for item in c_items.values()
            ]:
                kind = "changed"
            else:
                kind = "unchanged"
        elif cday:
            kind = "added"
        else:
            kind = "removed"
        day_diffs.append(
            DayDiff(
                day_id=f"day_{index + 1}",
                date=date.fromisoformat(str((cday or bday or {}).get("date")))
                if (cday or bday or {}).get("date")
                else None,
                change_kind=kind,
                changes=changes,
            )
        )
    b_budget = base.get("budget") or {}
    c_budget = candidate.get("budget") or {}
    budget_delta = BudgetDelta(
        currency=str(c_budget.get("currency") or b_budget.get("currency") or "CNY"),
        known_minor_delta=(_minor(c_budget.get("total_known_max")) or 0)
        - (_minor(b_budget.get("total_known_max")) or 0),
        unknown_count_delta=int(c_budget.get("unknown_count") or 0)
        - int(b_budget.get("unknown_count") or 0),
        within_budget_before=b_budget.get("within_budget"),
        within_budget_after=c_budget.get("within_budget"),
    )
    base_locked = {
        str(item.get("item_id")): item
        for day in base_days
        for item in day.get("items") or []
        if item.get("locked")
    }
    cand_locked = {
        str(item.get("item_id")): item
        for day in cand_days
        for item in day.get("items") or []
        if item.get("locked")
    }
    violated = sorted(set(base_locked) - set(cand_locked))
    return ProposalDiff(
        base_version=base_version,
        candidate_version=candidate_version,
        summary="仅应用请求中的局部调整，其余条目尽量保留。",
        day_diffs=day_diffs,
        budget_delta=budget_delta,
        locked_check={
            "passed": not violated,
            "locked_item_ids": sorted(cand_locked),
            "violated_item_ids": violated,
        },
        remaining_warning_count=len(candidate.get("warnings") or []),
    )


def proposal_contract(
    session: Session,
    proposal: ChangeProposal,
    *,
    settings: Settings,
) -> EditProposal:
    mode = settings.app_mode
    base = session.scalar(
        select(PlanVersion).where(
            PlanVersion.trip_id == proposal.trip_id,
            PlanVersion.version == proposal.base_version,
        )
    )
    base_snapshot = base.snapshot_json if base else {}
    candidate_snapshot = proposal.candidate_json
    candidate_contract = None
    diff_contract = None
    if candidate_snapshot:
        candidate_contract = itinerary_plan_contract(
            candidate_snapshot,
            version=proposal.base_version,
            created_at=proposal.created_at,
            mode=mode,
            source_task_id=proposal.task_id,
            source_proposal_id=proposal.proposal_id,
        )
        diff_contract = _proposal_diff(
            base_snapshot,
            candidate_snapshot,
            base_version=proposal.base_version,
            candidate_version=proposal.base_version + 1,
        )
    validation_raw = proposal.validation_json or (
        (candidate_snapshot or {}).get("validation") if candidate_snapshot else {}
    )
    validation = (
        _validation_contract(validation_raw or {}, proposal.updated_at)
        if candidate_snapshot
        else None
    )
    error = None
    if proposal.status in {"failed", "cancelled"}:
        unmet = [
            str(item.get("code")).upper()
            for item in (proposal.validation_json or {}).get("hard_failures", [])
            if item.get("code")
        ]
        error = TaskError(
            code=proposal.error_code or "PROPOSAL_GENERATION_FAILED",
            message_key="error.proposal.generation_failed",
            retryable=False,
            unmet_constraints=unmet,
            partial_refs=[],
        )
    store_ops = list(proposal.ops_json or [])
    ops: list[ChangeOp] = []
    for index, op in enumerate(store_ops):
        try:
            ops.append(ChangeOp(**op))
        except Exception:  # noqa: BLE001
            ops.append(
                ChangeOp(
                    op_id=f"op_legacy_{index}",
                    type="set_preference",
                    payload={"legacy": op},
                )
            )
    status_revision = {
        "generating": 1,
        "ready": 2,
        "confirmed": 3,
        "rejected": 3,
        "expired": 3,
        "superseded": 3,
        "failed": 3,
        "cancelled": 3,
    }.get(proposal.status, 1)
    confirmed_row = session.scalar(
        select(PlanVersion).where(PlanVersion.source_proposal_id == proposal.proposal_id)
    )
    return EditProposal(
        proposal_id=proposal.proposal_id,
        trip_id=proposal.trip_id,
        task_id=proposal.task_id,
        status=proposal.status,
        base_version=proposal.base_version,
        etag=f'"prop-{status_revision}"',
        instruction=proposal.instruction,
        ops=ops,
        summary=proposal.instruction or "局部调整提案",
        candidate=candidate_contract,
        diff=diff_contract,
        validation=validation,
        error=error,
        supersedes_proposal_id=None,
        superseded_by_proposal_id=None,
        expires_at=proposal.expires_at,
        created_at=proposal.created_at,
        updated_at=proposal.updated_at,
        confirmed_at=proposal.updated_at if proposal.status == "confirmed" else None,
        rejected_at=proposal.updated_at if proposal.status == "rejected" else None,
        confirmed_version=confirmed_row.version if confirmed_row else None,
    )


def task_snapshot_contract(
    session: Session,
    task: TaskRow,
    settings: Settings,
) -> TaskSnapshot:
    last_seq = session.scalar(
        select(func.coalesce(func.max(TaskEvent.seq), 0)).where(TaskEvent.task_id == task.task_id)
    )
    completed_rows = list(
        session.scalars(
            select(TaskEvent)
            .where(TaskEvent.task_id == task.task_id, TaskEvent.event == "node.finished")
            .order_by(TaskEvent.seq.asc())
        ).all()
    )
    completed: list[str] = []
    for row in completed_rows:
        stage = contract_stage(row.node)
        if stage and stage not in completed:
            completed.append(stage)
    refs: list[ResourceRef] = []
    if task.result_json:
        if task.result_json.get("plan_url"):
            refs.append(
                ResourceRef(
                    type="trip_version",
                    id=f"{task.trip_id}:{task.result_json.get('plan_version', 1)}",
                    url=task.result_json["plan_url"],
                    status="available",
                )
            )
        if task.result_json.get("proposal_url"):
            refs.append(
                ResourceRef(
                    type="edit_proposal",
                    id=str(task.proposal_id),
                    url=task.result_json["proposal_url"],
                    status="available",
                )
            )
    error = None
    if task.status in {"failed", "cancelled", "expired"}:
        unmet = []
        if task.result_json and isinstance(task.result_json.get("validation"), dict):
            unmet = [
                str(item.get("code")).upper()
                for item in task.result_json["validation"].get("hard_failures") or []
                if item.get("code")
            ]
        error = TaskError(
            code=str(task.error_code or task.status).upper(),
            message_key=f"error.task.{task.error_code or task.status}",
            retryable=bool(task.error_code in {"timeout", "provider_unavailable"}),
            unmet_constraints=unmet,
            partial_refs=[],
        )
    pending = None
    if task.pending_interrupt:
        try:
            pending = PendingInterrupt(**task.pending_interrupt)
        except Exception:  # noqa: BLE001
            pending = None
    mode = settings.app_mode
    degraded = mode == "demo" or bool((task.metrics_json or {}).get("provider_errors"))
    return TaskSnapshot(
        task_id=task.task_id,
        trip_id=task.trip_id,
        proposal_id=task.proposal_id,
        kind="initial_plan" if task.kind == "plan" else "edit_proposal",
        status=task.status,
        status_version=max(int(task.status_version or 1), 1),
        current_stage=contract_stage(task.current_node),
        completed_stages=completed,
        pending_interrupt=pending,
        resource_refs=refs,
        error=error,
        last_event_seq=int(last_seq or 0),
        attempt=max(int(task.attempt or 1), 1),
        degraded=degraded,
        mode=mode,
        retry_of_task_id=task.retry_of_task_id,
        cancel_requested_at=task.cancel_requested_at,
        created_at=task.created_at,
        started_at=task.started_at,
        finished_at=task.completed_at,
    )


def task_accepted_contract(task: TaskRow) -> dict[str, Any]:
    return {
        "task_id": task.task_id,
        "trip_id": task.trip_id,
        "proposal_id": task.proposal_id,
        "kind": "initial_plan" if task.kind == "plan" else "edit_proposal",
        "status": task.status,
        "status_url": f"/api/v1/tasks/{task.task_id}",
        "events_url": f"/api/v1/tasks/{task.task_id}/events",
        "created_at": task.created_at,
    }
