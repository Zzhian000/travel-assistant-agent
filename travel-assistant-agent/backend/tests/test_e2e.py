from __future__ import annotations

import json
import uuid

from conftest import auth_headers, authenticate, drain_worker, full_brief


def test_zero_key_plan_sse_and_edit_confirm_flow(app, client):
    auth = authenticate(client)
    headers = auth_headers(auth, **{"Idempotency-Key": "plan-zero-key-0001"})
    response = client.post("/api/v1/trips/plan", headers=headers, json=full_brief())
    assert response.status_code == 202, response.text
    accepted = response.json()
    assert accepted["status"] == "queued"
    assert accepted["kind"] == "initial_plan"
    assert accepted["trip_id"].startswith("trip_")
    task_id, trip_id = accepted["task_id"], accepted["trip_id"]

    drain_worker(app, task_id)
    task_response = client.get(f"/api/v1/tasks/{task_id}", headers=auth_headers(auth))
    assert task_response.status_code == 200, task_response.text
    task = task_response.json()
    assert task["status"] == "succeeded", json.dumps(task, ensure_ascii=False, indent=2)
    assert task["mode"] == "demo"
    assert task["degraded"] is True
    assert task["resource_refs"][0]["type"] == "trip_version"
    assert task["completed_stages"]

    with app.state.database.session() as session:
        from app.orm import TaskRow

        row = session.get(TaskRow, task_id)
        assert row.metrics_json["model_calls"] == 0
        assert row.metrics_json["provider_latency_ms"] == 0.0
        assert row.metrics_json["tool_calls"] <= app.state.settings.max_tool_calls

    trip_response = client.get(f"/api/v1/trips/{trip_id}", headers=auth_headers(auth))
    assert trip_response.status_code == 200, trip_response.text
    assert trip_response.headers["etag"] == '"plan-1"'
    trip = trip_response.json()
    assert trip["current_plan_version"] == 1
    assert trip["etag"] == '"plan-1"'
    plan = trip["plan"]
    assert plan["plan_version"] == 1
    assert plan["source_kind"] == "initial_task"
    assert len(plan["budget_summary"]["lines"]) == 7
    assert plan["budget_summary"]["unknown_count"] >= 1
    assert plan["budget_summary"]["within_budget"] is None
    assert plan["budget_summary"]["budget_gap_minor"] is None
    assert all(
        line["amount_min_minor"] is None and line["amount_max_minor"] is None
        for line in plan["budget_summary"]["lines"]
        if line["price_status"] == "unknown"
    )
    assert plan["warnings"]
    assert trip["degraded"] is True
    assert trip["mode"] == "demo"
    assert trip["evidence"]
    assert all(
        item["source_class"] in {"seed_demo", "user_provided", "estimated"}
        for item in trip["evidence"]
    )

    sse = client.get(f"/api/v1/tasks/{task_id}/events?once=true", headers=auth_headers(auth))
    assert sse.status_code == 200
    assert sse.headers["content-type"].startswith("text/event-stream")
    data_lines = [line for line in sse.text.splitlines() if line.startswith("data: ")]
    envelopes = [json.loads(line.removeprefix("data: ")) for line in data_lines]
    seqs = [item["seq"] for item in envelopes]
    assert seqs == sorted(seqs) and len(seqs) == len(set(seqs))
    assert envelopes[-1]["event"] == "plan.completed"
    assert all(
        item["event"]
        in {
            "task.queued",
            "task.started",
            "node.started",
            "node.finished",
            "clarify.required",
            "validation.failed",
            "plan.updated",
            "proposal.ready",
            "plan.completed",
            "plan.failed",
            "proposal.failed",
            "task.cancelled",
            "task.expired",
        }
        for item in envelopes
    )

    replay = client.get(
        f"/api/v1/tasks/{task_id}/events",
        headers=auth_headers(auth, **{"Last-Event-ID": str(seqs[2])}),
    )
    replay_envelopes = [
        json.loads(line.removeprefix("data: "))
        for line in replay.text.splitlines()
        if line.startswith("data: ")
    ]
    assert replay_envelopes[0]["seq"] == seqs[3]
    assert replay_envelopes[-1]["event"] == "plan.completed"

    target_item = next(
        item for day in plan["days"] for item in day["items"] if "丝绸博物馆" in item["title"]
    )
    edit_payload = {
        "base_version": 1,
        "ops": [
            {
                "op_id": "op_replace_001",
                "type": "replace_item",
                "item_id": target_item["item_id"],
                "payload": {"name": "浙江省博物馆"},
            }
        ],
        "preserve_locked": True,
    }
    edit = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals",
        headers=auth_headers(auth, **{"Idempotency-Key": "edit-zero-key-0001"}),
        json=edit_payload,
    )
    assert edit.status_code == 202, edit.text
    edit_task_id = edit.json()["task_id"]
    proposal_id = edit.json()["proposal_id"]
    drain_worker(app, edit_task_id)
    proposal_response = client.get(
        f"/api/v1/trips/{trip_id}/edit-proposals/{proposal_id}",
        headers=auth_headers(auth),
    )
    assert proposal_response.status_code == 200, proposal_response.text
    proposal = proposal_response.json()
    assert proposal["status"] == "ready", proposal
    assert proposal["etag"].startswith('"prop-')
    assert any(
        change["change_kind"] in {"added", "removed", "replaced"}
        for day_diff in proposal["diff"]["day_diffs"]
        for change in day_diff["changes"]
    )
    assert proposal["candidate"]["plan_version"] == 1

    before = client.get(f"/api/v1/trips/{trip_id}", headers=auth_headers(auth)).json()
    assert before["current_plan_version"] == 1
    assert before["active_proposal"]["proposal_id"] == proposal_id

    confirmed = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals/{proposal_id}/confirm",
        headers=auth_headers(
            auth,
            **{
                "If-Match": '"plan-1"',
                "Idempotency-Key": "confirm-zero-key-0001",
            },
        ),
        json={"expected_current_plan_version": 1, "reason": "用户确认"},
    )
    assert confirmed.status_code == 200, confirmed.text
    confirmed_body = confirmed.json()
    assert confirmed_body["committed_version"] == 2
    assert confirmed_body["replayed"] is False
    assert confirmed_body["trip"]["current_plan_version"] == 2

    replay_confirm = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals/{proposal_id}/confirm",
        headers=auth_headers(
            auth,
            **{
                "If-Match": '"plan-1"',
                "Idempotency-Key": "confirm-zero-key-0001",
            },
        ),
        json={"expected_current_plan_version": 1, "reason": "用户确认"},
    )
    assert replay_confirm.status_code == 200
    assert replay_confirm.json()["replayed"] is True
    assert replay_confirm.json()["committed_version"] == 2

    after = client.get(f"/api/v1/trips/{trip_id}", headers=auth_headers(auth)).json()
    assert after["current_plan_version"] == 2
    assert after["active_proposal"] is None
    versions = client.get(f"/api/v1/trips/{trip_id}/versions", headers=auth_headers(auth)).json()
    assert [item["version"] for item in versions["items"]] == [2, 1]


def test_clarification_interruption_and_exact_idempotent_replay(app, client):
    auth = authenticate(client)
    payload = full_brief()
    del payload["brief"]["destinations"]
    headers = auth_headers(auth, **{"Idempotency-Key": "clarify-plan-0001"})
    created = client.post("/api/v1/trips/plan", headers=headers, json=payload)
    assert created.status_code == 202, created.text
    task_id = created.json()["task_id"]
    drain_worker(app, task_id)
    task = client.get(f"/api/v1/tasks/{task_id}", headers=auth_headers(auth)).json()
    assert task["status"] == "awaiting_input"
    interrupt = task["pending_interrupt"]
    assert interrupt["questions"][0]["question_id"] == "q_destination"

    answer = {
        "interrupt_id": interrupt["interrupt_id"],
        "answer_id": str(uuid.uuid4()),
        "answers": [
            {
                "question_id": "q_destination",
                "text": "上海",
                "choice_ids": [],
                "skipped": False,
            }
        ],
    }
    clarified = client.post(
        f"/api/v1/tasks/{task_id}/clarify",
        headers=auth_headers(auth, **{"Idempotency-Key": "clarify-answer-0001"}),
        json=answer,
    )
    assert clarified.status_code == 202, clarified.text
    assert clarified.json()["status"] == "queued"
    duplicate = client.post(
        f"/api/v1/tasks/{task_id}/clarify",
        headers=auth_headers(auth, **{"Idempotency-Key": "clarify-answer-0002"}),
        json=answer,
    )
    assert duplicate.status_code == 202
    drain_worker(app, task_id)
    final = client.get(f"/api/v1/tasks/{task_id}", headers=auth_headers(auth)).json()
    assert final["status"] == "succeeded", final
    events = client.get(
        f"/api/v1/tasks/{task_id}/events?once=true", headers=auth_headers(auth)
    ).text
    envelopes = [
        json.loads(line.removeprefix("data: "))
        for line in events.splitlines()
        if line.startswith("data: ")
    ]
    assert any(item["event"] == "clarify.required" for item in envelopes)
    assert envelopes[-1]["event"] == "plan.completed"
    trip = client.get(
        f"/api/v1/trips/{created.json()['trip_id']}", headers=auth_headers(auth)
    ).json()
    assert trip["brief"]["destinations"][0]["name"] == "上海"


def test_plan_idempotency_and_active_task_conflict(app, client):
    auth = authenticate(client)
    headers = auth_headers(auth, **{"Idempotency-Key": "idem-plan-0000001"})
    payload = full_brief()
    first = client.post("/api/v1/trips/plan", headers=headers, json=payload)
    assert first.status_code == 202, first.text
    second = client.post("/api/v1/trips/plan", headers=headers, json=payload)
    assert second.status_code == 202
    assert second.json() == first.json()

    conflict = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "idem-plan-0000001"}),
        json=full_brief(traveler_count=3),
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"

    active = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "idem-plan-0000002"}),
        json=payload,
    )
    assert active.status_code == 409
    assert active.json()["error"]["code"] == "ACTIVE_TASK_CONFLICT"
