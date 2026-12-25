from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .config import Settings

CATEGORY_ORDER = [
    "intercity_transport",
    "local_transport",
    "accommodation",
    "meals",
    "tickets_activities",
    "other",
    "contingency",
]

CATEGORY_LABELS = {
    "intercity_transport": "城际/大交通",
    "local_transport": "当地交通",
    "accommodation": "住宿",
    "meals": "餐饮",
    "tickets_activities": "门票/活动",
    "other": "其他",
    "contingency": "机动金",
}

CATEGORY_ALIASES = {
    "intercity_transport": "intercity_transport",
    "intercity": "intercity_transport",
    "long_distance": "intercity_transport",
    "城际交通": "intercity_transport",
    "大交通": "intercity_transport",
    "城际/大交通": "intercity_transport",
    "local_transport": "local_transport",
    "transport": "local_transport",
    "当地交通": "local_transport",
    "accommodation": "accommodation",
    "hotel": "accommodation",
    "lodging": "accommodation",
    "住宿": "accommodation",
    "meals": "meals",
    "food": "meals",
    "餐饮": "meals",
    "tickets_activities": "tickets_activities",
    "tickets": "tickets_activities",
    "activities": "tickets_activities",
    "ticket_activity": "tickets_activities",
    "门票": "tickets_activities",
    "门票/活动": "tickets_activities",
    "other": "other",
    "其他": "other",
    "contingency": "contingency",
    "buffer": "contingency",
    "机动金": "contingency",
}


class TaskBudget:
    """Thread-safe, reservation-first budget shared by every graph branch.

    Reservations are recorded before provider I/O so concurrent independent
    branches cannot oversubscribe the same task. Every reservation is closed in
    a finally block; failed calls remain visible in attempts/failures and never
    silently disappear from accounting.
    """

    def __init__(
        self,
        settings: Settings,
        initial: dict[str, Any] | None = None,
        *,
        persist_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.settings = settings
        self._lock = threading.Lock()
        self._persist_lock = threading.Lock()
        self._persist_callback = persist_callback
        self._legacy_model_reservations: deque[int] = deque()
        initial = dict(initial or {})
        recovered_inflight_calls = int(initial.get("in_flight_model_calls") or 0)
        recovered_inflight_tokens = int(initial.get("in_flight_model_tokens") or 0)
        self.metrics: dict[str, Any] = {
            "model_calls": int(initial.get("model_calls") or 0) + recovered_inflight_calls,
            "model_failures": int(initial.get("model_failures") or 0) + recovered_inflight_calls,
            "tool_calls": int(initial.get("tool_calls") or 0),
            "tool_failures": int(initial.get("tool_failures") or 0),
            "in_flight_model_calls": 0,
            "in_flight_model_tokens": 0,
            "in_flight_tool_calls": 0,
            "budget_reservations": int(initial.get("budget_reservations") or 0),
            "budget_rejections": int(initial.get("budget_rejections") or 0),
            "tool_cache_hits": int(initial.get("tool_cache_hits") or 0),
            "tool_cache_misses": int(initial.get("tool_cache_misses") or 0),
            "model_tokens": int(initial.get("model_tokens") or 0) + recovered_inflight_tokens,
            "model_tokens_recovered": int(initial.get("model_tokens_recovered") or 0)
            + recovered_inflight_tokens,
            "model_tokens_over_reservation": int(initial.get("model_tokens_over_reservation") or 0),
            "provider_latency_ms": float(initial.get("provider_latency_ms") or 0.0),
            "provider_errors": list(initial.get("provider_errors") or []),
            "warnings": list(initial.get("warnings") or []),
        }

    def _snapshot_locked(self) -> dict[str, Any]:
        snapshot = dict(self.metrics)
        snapshot["provider_errors"] = [dict(item) for item in self.metrics["provider_errors"]]
        snapshot["warnings"] = list(self.metrics["warnings"])
        return snapshot

    def _persist(self) -> None:
        if self._persist_callback is None:
            return
        # Serialize snapshot + callback so concurrent reservations cannot persist
        # an older snapshot after a newer one and lose an in-flight reservation.
        with self._persist_lock:
            self._persist_callback(self.snapshot())

    def replace_persist_callback(
        self, callback: Callable[[dict[str, Any]], None] | None
    ) -> Callable[[dict[str, Any]], None] | None:
        """Swap persistence transport; used to defer worker-thread commits to main."""

        with self._persist_lock:
            previous = self._persist_callback
            self._persist_callback = callback
            return previous

    def reserve_model(
        self,
        max_output_tokens: int,
        *,
        min_output_tokens: int = 64,
    ) -> int | None:
        """Reserve up to max_output_tokens before issuing a model request."""

        with self._lock:
            call_limit = max(0, int(self.settings.llm_max_calls_per_task))
            used_calls = int(self.metrics["model_calls"]) + int(
                self.metrics["in_flight_model_calls"]
            )
            total_limit = max(0, int(self.settings.llm_max_total_tokens_per_task))
            remaining_tokens = total_limit - (
                int(self.metrics["model_tokens"]) + int(self.metrics["in_flight_model_tokens"])
            )
            allocation = min(max(0, int(max_output_tokens)), remaining_tokens)
            if used_calls >= call_limit or allocation < max(1, int(min_output_tokens)):
                self.metrics["budget_rejections"] += 1
                self.metrics["provider_errors"].append(
                    {
                        "provider": "limits",
                        "code": "model_budget_exhausted",
                    }
                )
                rejection_snapshot = self._snapshot_locked()
            else:
                self.metrics["in_flight_model_calls"] += 1
                self.metrics["in_flight_model_tokens"] += allocation
                self.metrics["budget_reservations"] += 1
                rejection_snapshot = None
        if rejection_snapshot is not None:
            self._persist()
            return None
        self._persist()
        return allocation

    def reserve(self, kind: str) -> bool:
        if kind == "model":
            allocation = self.reserve_model(
                self.settings.llm_max_output_tokens,
                min_output_tokens=1,
            )
            if allocation is None:
                return False
            with self._lock:
                self._legacy_model_reservations.append(allocation)
            return True
        with self._lock:
            if kind == "tool":
                limit = max(0, int(self.settings.max_tool_calls))
                used = int(self.metrics["tool_calls"]) + int(self.metrics["in_flight_tool_calls"])
            else:
                raise ValueError(f"Unknown budget kind: {kind}")
            if used >= limit:
                self.metrics["budget_rejections"] += 1
                self.metrics["provider_errors"].append(
                    {
                        "provider": "limits",
                        "code": f"{kind}_budget_exhausted",
                    }
                )
                return False
            self.metrics[f"in_flight_{kind}_calls"] += 1
            self.metrics["budget_reservations"] += 1
            reserved = True
        self._persist()
        return reserved

    def finish(
        self,
        kind: str,
        *,
        success: bool,
        tokens: int = 0,
        latency_ms: float = 0.0,
        reserved_tokens: int | None = None,
    ) -> None:
        with self._lock:
            flight_key = f"in_flight_{kind}_calls"
            self.metrics[flight_key] = max(0, int(self.metrics[flight_key]) - 1)
            self.metrics[f"{kind}_calls"] += 1
            if not success:
                self.metrics[f"{kind}_failures"] += 1
            if kind == "model":
                if reserved_tokens is None:
                    reserved_tokens = (
                        self._legacy_model_reservations.popleft()
                        if self._legacy_model_reservations
                        else 0
                    )
                reserved_tokens = max(0, int(reserved_tokens))
                self.metrics["in_flight_model_tokens"] = max(
                    0, int(self.metrics["in_flight_model_tokens"]) - reserved_tokens
                )
                actual_tokens = max(0, int(tokens))
                self.metrics["model_tokens"] += actual_tokens
                if actual_tokens > reserved_tokens:
                    self.metrics["model_tokens_over_reservation"] += actual_tokens - reserved_tokens
            self.metrics["provider_latency_ms"] += max(0.0, float(latency_ms))
        self._persist()

    def record_cache(self, *, hit: bool) -> None:
        with self._lock:
            self.metrics["tool_cache_hits" if hit else "tool_cache_misses"] += 1

    def record_warning(self, warning: str) -> None:
        with self._lock:
            if warning and warning not in self.metrics["warnings"]:
                self.metrics["warnings"].append(warning)

    def record_error(self, error: dict[str, Any]) -> None:
        with self._lock:
            self.metrics["provider_errors"].append(error)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot_locked()


def _money(value: float | int | str | Decimal) -> float:
    decimal = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return float(decimal)


def _unknown_line(category: str, currency: str) -> dict[str, Any]:
    return {
        "category": category,
        "label": CATEGORY_LABELS[category],
        "amount_min": None,
        "amount_max": None,
        "currency": currency,
        "price_status": "unknown",
        "source": "unprovided",
        "source_ref": None,
        "basis": "未提供可靠价格，保持 null；不得按 0 计入确定总额。",
        "required": category != "contingency",
    }


def _user_line(raw: Any, category: str, currency: str) -> dict[str, Any]:
    if raw is None:
        return _unknown_line(category, currency)
    if isinstance(raw, dict):
        status = str(raw.get("price_status") or raw.get("status") or "user_provided")
        if status == "unknown" or (
            raw.get("amount") is None
            and raw.get("amount_min") is None
            and raw.get("amount_max") is None
        ):
            return _unknown_line(category, currency)
        amount_min = raw.get("amount_min", raw.get("amount"))
        amount_max = raw.get("amount_max", raw.get("amount", amount_min))
        if amount_min is None or amount_max is None:
            return _unknown_line(category, currency)
        line_min = _money(max(0, float(amount_min)))
        line_max = _money(max(line_min, float(amount_max)))
        return {
            "category": category,
            "label": CATEGORY_LABELS[category],
            "amount_min": line_min,
            "amount_max": line_max,
            "currency": str(raw.get("currency") or currency),
            "price_status": status
            if status in {"known", "estimated", "user_provided"}
            else "user_provided",
            "source": str(raw.get("source") or "user_brief"),
            "source_ref": raw.get("source_ref") or "trip_brief.known_costs",
            "basis": str(raw.get("basis") or "用户明确提供的预算分项。"),
            "required": bool(raw.get("required", category != "contingency")),
        }
    amount = _money(max(0, float(raw)))
    return {
        "category": category,
        "label": CATEGORY_LABELS[category],
        "amount_min": amount,
        "amount_max": amount,
        "currency": currency,
        "price_status": "user_provided",
        "source": "user_brief",
        "source_ref": "trip_brief.known_costs",
        "basis": "用户明确提供的预算分项。",
        "required": category != "contingency",
    }


def calculate_budget(
    brief: dict[str, Any],
    *,
    day_items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Deterministically calculate seven budget categories without treating unknown as zero."""

    currency = str(brief.get("currency") or "CNY").upper()
    supplied: dict[str, Any] = {}
    for raw_key, value in (brief.get("known_costs") or {}).items():
        category = CATEGORY_ALIASES.get(str(raw_key).strip().lower())
        if category:
            supplied[category] = value
    lines = [_user_line(supplied.get(category), category, currency) for category in CATEGORY_ORDER]
    by_category = {line["category"]: line for line in lines}

    # A sourced POI price can populate tickets only when every selected paid item has a price.
    if "tickets_activities" not in supplied and day_items:
        item_prices = [
            item.get("price")
            for day in day_items
            for item in day.get("items", [])
            if item.get("category") in {"sight", "museum", "activity", "ticket"}
        ]
        if item_prices:
            unknown_count = sum(price is None for price in item_prices)
            known_sum = _money(sum(float(price or 0) for price in item_prices))
            line = by_category["tickets_activities"]
            if unknown_count == 0:
                line.update(
                    {
                        "amount_min": known_sum,
                        "amount_max": known_sum,
                        "price_status": "sourced",
                        "source": "selected_poi_evidence",
                        "source_ref": "ticket_lines",
                        "basis": "所选门票项均带可靠价格证据。",
                    }
                )
            else:
                line["known_subtotal"] = known_sum
                line["unknown_count"] = unknown_count
                line["basis"] = (
                    f"{unknown_count} 个门票/活动价格未知；已知部分为 {known_sum:.2f}，"
                    "整类仍保持 unknown，不宣称总额满足。"
                )

    known_lines = [
        line
        for line in lines
        if line["price_status"] != "unknown" and line["amount_min"] is not None
    ]
    unknown_lines = [line for line in lines if line["price_status"] == "unknown"]
    required_unknown = [line for line in unknown_lines if line.get("required")]
    total_known_min = _money(sum(float(line["amount_min"]) for line in known_lines))
    total_known_max = _money(sum(float(line["amount_max"]) for line in known_lines))
    budget_total_raw = brief.get("budget_total")
    budget_total = _money(float(budget_total_raw)) if budget_total_raw is not None else None
    unknown_required_count = len(required_unknown)
    gap_min = (
        _money(budget_total - total_known_min)
        if budget_total is not None and unknown_required_count == 0
        else None
    )
    gap_max = (
        _money(budget_total - total_known_max)
        if budget_total is not None and unknown_required_count == 0
        else None
    )
    if budget_total is not None and unknown_required_count == 0:
        within_budget: bool | None = total_known_max <= budget_total
    else:
        within_budget = None
    if unknown_required_count > 0:
        status = "incomplete_unknown_prices"
    elif within_budget is False:
        status = "over_budget"
    else:
        status = "complete"
    return {
        "currency": currency,
        "categories": lines,
        "category_count": len(lines),
        "budget_total": budget_total,
        "total_known_min": total_known_min,
        "total_known_max": total_known_max,
        "unknown_count": len(unknown_lines),
        "unknown_required_count": unknown_required_count,
        "budget_gap_min": gap_min,
        "budget_gap_max": gap_max,
        "budget_gap": gap_min,
        "within_budget": within_budget,
        "is_complete": unknown_required_count == 0,
        "status": status,
        "can_claim_budget_satisfied": status == "complete" and within_budget is True,
        "arithmetic": {
            "known_categories_sum_min": total_known_min,
            "known_categories_sum_max": total_known_max,
            "checked": True,
            "unknown_is_zero": False,
        },
        "warnings": (
            ["存在未知必需价格，不判定为满足总预算，也不按 0 计费。"]
            if unknown_required_count > 0
            else []
        ),
    }


def budget_matches_arithmetic(budget: dict[str, Any]) -> bool:
    categories = budget.get("categories") or []
    if len(categories) != 7:
        return False
    expected_min = _money(
        sum(
            float(line["amount_min"])
            for line in categories
            if line.get("price_status") != "unknown" and line.get("amount_min") is not None
        )
    )
    expected_max = _money(
        sum(
            float(line["amount_max"])
            for line in categories
            if line.get("price_status") != "unknown" and line.get("amount_max") is not None
        )
    )
    unknown_ok = all(
        line.get("amount_min") is None and line.get("amount_max") is None
        for line in categories
        if line.get("price_status") == "unknown"
    )
    return (
        unknown_ok
        and _money(budget.get("total_known_min", -1)) == expected_min
        and _money(budget.get("total_known_max", -1)) == expected_max
    )
