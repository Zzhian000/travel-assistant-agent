from __future__ import annotations

import json

from conftest import auth_headers, authenticate, drain_worker, full_brief

from app.budget import CATEGORY_ORDER, budget_matches_arithmetic, calculate_budget
from app.validation import (
    add_missing_must_visit,
    normalize_brief,
    repair_plan,
    validate_budget_gate,
    validate_plan,
)


def _brief(**overrides):
    brief = {
        "destination": "杭州",
        "start_date": "2027-04-10",
        "end_date": "2027-04-11",
        "travelers": 2,
        "budget_total": 1000,
        "currency": "CNY",
        "preferences": [],
        "must_visit": [],
        "avoid": [],
        "locked_items": [],
        "known_costs": {},
        "daily_start_time": "09:00",
        "daily_end_time": "19:00",
    }
    brief.update(overrides)
    return normalize_brief(brief)


def _evidence():
    return [
        {
            "evidence_id": "ev_park",
            "kind": "poi",
            "provider": "user_input",
            "status": "user_provided",
            "title": "西湖",
            "content": "用户输入",
            "retrieved_at": "2026-12-25T00:00:00Z",
            "normalized": {
                "name": "西湖",
                "place_id": None,
                "opening_hours": None,
                "price": None,
                "price_status": "unknown",
            },
            "confidence": 1.0,
        },
        {
            "evidence_id": "ev_museum",
            "kind": "poi",
            "provider": "local_demo",
            "status": "demo",
            "title": "博物馆",
            "content": "演示候选",
            "retrieved_at": "2026-12-25T00:00:00Z",
            "normalized": {
                "name": "博物馆",
                "place_id": None,
                "opening_hours": "10:00-17:00",
                "price": None,
                "price_status": "unknown",
            },
            "confidence": 0.25,
        },
    ]


def _plan():
    return {
        "trip_id": "trip_unit",
        "days": [
            {
                "date": "2027-04-10",
                "items": [
                    {
                        "item_id": "item_ev_park",
                        "name": "西湖",
                        "start_time": "09:00",
                        "end_time": "11:00",
                        "duration_minutes": 120,
                        "evidence_id": "ev_park",
                        "price": None,
                        "price_status": "unknown",
                        "locked": False,
                    },
                    {
                        "item_id": "item_ev_museum",
                        "name": "博物馆",
                        "start_time": "11:40",
                        "end_time": "13:00",
                        "duration_minutes": 80,
                        "evidence_id": "ev_museum",
                        "price": None,
                        "price_status": "unknown",
                        "locked": False,
                    },
                ],
                "transport_legs": [
                    {
                        "from": "西湖",
                        "to": "博物馆",
                        "duration_minutes": 40,
                        "status": "estimated",
                    }
                ],
            },
            {
                "date": "2027-04-11",
                "items": [
                    {
                        "item_id": "item_ev_park_2",
                        "name": "西湖",
                        "start_time": "09:00",
                        "end_time": "11:00",
                        "duration_minutes": 120,
                        "evidence_id": "ev_park",
                        "price": None,
                        "price_status": "unknown",
                        "locked": False,
                    }
                ],
                "transport_legs": [],
            },
        ],
    }


def test_budget_seven_categories_unknown_null_and_deterministic_arithmetic():
    budget = calculate_budget(
        {
            "budget_total": 1000,
            "currency": "CNY",
            "known_costs": {
                "城际/大交通": {
                    "amount_min": 200,
                    "amount_max": 250,
                    "price_status": "user_provided",
                },
                "local_transport": 50,
                "accommodation": None,
                "餐饮": {"amount": 180, "price_status": "estimated"},
                "tickets": {"amount_min": 60, "amount_max": 80, "price_status": "known"},
            },
        }
    )
    assert [line["category"] for line in budget["categories"]] == CATEGORY_ORDER
    assert len(budget["categories"]) == 7
    unknown = [line for line in budget["categories"] if line["price_status"] == "unknown"]
    assert unknown
    assert all(line["amount_min"] is None and line["amount_max"] is None for line in unknown)
    assert budget["total_known_min"] == 490.0
    assert budget["total_known_max"] == 560.0
    assert budget["unknown_count"] == 3
    assert budget["unknown_required_count"] == 2
    assert budget["within_budget"] is None
    assert budget["budget_gap"] is None
    assert budget["can_claim_budget_satisfied"] is False
    assert budget_matches_arithmetic(budget)
    assert validate_budget_gate({"budget": budget})["passed"] is True

    all_known = calculate_budget(
        {
            "budget_total": 1000,
            "currency": "CNY",
            "known_costs": {
                "intercity_transport": 200,
                "local_transport": 100,
                "accommodation": 300,
                "meals": 200,
                "tickets_activities": 100,
                "other": 50,
                "contingency": 50,
            },
        }
    )
    assert all_known["unknown_count"] == 0
    assert all_known["total_known_min"] == 1000.0
    assert all_known["within_budget"] is True
    assert all_known["can_claim_budget_satisfied"] is True
    assert all_known["budget_gap"] == 0.0

    over = calculate_budget(
        {
            "budget_total": 500,
            "currency": "CNY",
            "known_costs": {category: 100 for category in CATEGORY_ORDER},
        }
    )
    assert over["within_budget"] is False
    assert over["budget_gap"] == -200.0


def test_validator_dates_time_sources_constraints_and_repair_rounds():
    brief = _brief(
        must_visit=["西湖"],
        avoid=["博物馆"],
        locked_items=[{"name": "西湖", "reason": "必去"}],
    )
    report = validate_plan(_plan(), brief, _evidence())
    assert report["passed"] is False
    codes = {failure["code"] for failure in report["hard_failures"]}
    assert "avoid_violated" in codes
    assert report["checks"]["date_sequence"] is True
    assert report["checks"]["time_continuity"] is True
    assert report["checks"]["evidence_references"] is True
    assert report["checks"]["must_visit"] is True

    repaired, actions = repair_plan(_plan(), brief, report, [])
    assert any("博物馆" in action for action in actions)
    after = validate_plan(repaired, brief, _evidence())
    assert after["passed"] is True, after

    # Missing must-visit can only be added from a real candidate/evidence pair.
    evidence = _evidence()
    candidate = {
        "name": "新地点",
        "evidence_id": "ev_new",
        "category": "sight",
        "duration_minutes": 90,
        "price": None,
        "price_status": "unknown",
        "provider": "user_input",
        "status": "user_provided",
    }
    evidence.append(
        {
            "evidence_id": "ev_new",
            "kind": "poi",
            "provider": "user_input",
            "status": "user_provided",
            "title": "新地点",
            "content": "用户输入",
            "retrieved_at": "2026-12-25T00:00:00Z",
            "normalized": {"name": "新地点", "place_id": None, "opening_hours": None},
            "confidence": 1.0,
        }
    )
    brief_new = _brief(must_visit=["新地点"])
    missing = validate_plan(_plan(), brief_new, evidence)
    assert any(f["code"] == "must_visit_missing" for f in missing["hard_failures"])
    added, add_actions = add_missing_must_visit(_plan(), brief_new, [candidate])
    assert add_actions == ["补充必去项：新地点"]
    scheduled, _ = repair_plan(added, brief_new, missing, [candidate])
    assert any(item["name"] == "新地点" for day in scheduled["days"] for item in day["items"])

    bad_dates = _plan()
    bad_dates["days"][1]["date"] = "2027-04-20"
    bad_dates["days"][0]["items"][0]["start_time"] = "08:00"
    bad_dates["days"][0]["items"][1]["start_time"] = "10:30"
    bad_dates["days"][0]["items"][1]["end_time"] = "12:00"
    bad = validate_plan(bad_dates, _brief(), _evidence())
    bad_codes = {failure["code"] for failure in bad["hard_failures"]}
    assert {"date_sequence_invalid", "outside_daily_window", "timeline_overlap"} <= bad_codes


def test_impossible_locked_constraint_fails_after_two_repairs_without_version(app, client):
    auth = authenticate(client)
    payload = full_brief()
    payload["brief"]["locked_items"] = [
        {
            "target_kind": "place",
            "target_ref": "不存在的锁定地点",
            "reason": "必须保留",
        }
    ]
    accepted = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "impossible-rule-0001"}),
        json=payload,
    )
    assert accepted.status_code == 202
    task_id, trip_id = accepted.json()["task_id"], accepted.json()["trip_id"]
    drain_worker(app, task_id)
    task = client.get(f"/api/v1/tasks/{task_id}", headers=auth_headers(auth)).json()
    assert task["status"] == "failed"
    assert task["error"]["code"] == "HARD_CONSTRAINT_FAILED"
    assert "LOCKED_ITEM_MISSING" in task["error"]["unmet_constraints"]
    trip = client.get(f"/api/v1/trips/{trip_id}", headers=auth_headers(auth)).json()
    assert trip["current_plan_version"] is None
    assert trip["plan"] is None
    events = client.get(
        f"/api/v1/tasks/{task_id}/events?once=true", headers=auth_headers(auth)
    ).text
    envelopes = [
        json.loads(line.removeprefix("data: "))
        for line in events.splitlines()
        if line.startswith("data: ")
    ]
    assert (
        sum(item["event"] == "node.started" and item["node"] == "repair" for item in envelopes) == 2
    )
    assert envelopes[-1]["event"] == "plan.failed"
