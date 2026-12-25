from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from conftest import auth_headers, authenticate, drain_worker, full_brief

from app.database import utcnow
from app.worker import TaskWorker


def _queued_plan(client, auth, key="reliability-plan-01"):
    response = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": key}),
        json=full_brief(),
    )
    assert response.status_code == 202, response.text
    return response.json()


def test_queued_and_running_cancel_wins_before_completion(app, client):
    auth = authenticate(client)
    queued = _queued_plan(client, auth, "cancel-queued-00001")
    cancel_key = "cancel-queued-key01"
    cancelled = client.post(
        f"/api/v1/tasks/{queued['task_id']}/cancel",
        headers=auth_headers(auth, **{"Idempotency-Key": cancel_key}),
    )
    assert cancelled.status_code == 202, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["cancel_requested_at"]
    replay = client.post(
        f"/api/v1/tasks/{queued['task_id']}/cancel",
        headers=auth_headers(auth, **{"Idempotency-Key": cancel_key}),
    )
    assert replay.status_code == 202
    assert replay.json() == cancelled.json()
    terminal = client.post(
        f"/api/v1/tasks/{queued['task_id']}/cancel",
        headers=auth_headers(auth, **{"Idempotency-Key": "cancel-queued-key02"}),
    )
    assert terminal.status_code == 409
    assert terminal.json()["error"]["code"] == "TASK_NOT_CANCELLABLE"
    assert (
        client.get(f"/api/v1/trips/{queued['trip_id']}", headers=auth_headers(auth)).json()[
            "current_plan_version"
        ]
        is None
    )

    running = _queued_plan(client, auth, "cancel-running-0001")
    claimed = app.state.worker.claim_task()
    assert claimed == running["task_id"]
    request_cancel = client.post(
        f"/api/v1/tasks/{running['task_id']}/cancel",
        headers=auth_headers(auth, **{"Idempotency-Key": "cancel-running-key1"}),
    )
    assert request_cancel.status_code == 202
    assert request_cancel.json()["status"] == "running"
    assert request_cancel.json()["cancel_requested_at"]
    app.state.worker.execute(running["task_id"])
    final = client.get(f"/api/v1/tasks/{running['task_id']}", headers=auth_headers(auth)).json()
    assert final["status"] == "cancelled"
    assert final["error"]["code"] == "CANCELLED"
    assert (
        client.get(f"/api/v1/trips/{running['trip_id']}", headers=auth_headers(auth)).json()[
            "current_plan_version"
        ]
        is None
    )
    events = client.get(
        f"/api/v1/tasks/{running['task_id']}/events?once=true",
        headers=auth_headers(auth),
    ).text
    terminal_events = [
        json.loads(line.removeprefix("data: "))
        for line in events.splitlines()
        if line.startswith("data: ")
        and json.loads(line.removeprefix("data: "))["event"] in {"task.cancelled", "plan.completed"}
    ]
    assert [item["event"] for item in terminal_events] == ["task.cancelled"]


def test_worker_lease_expiry_recovery_and_single_claim(app, client):
    auth = authenticate(client)
    accepted = _queued_plan(client, auth, "lease-recovery-0001")
    task_id, trip_id = accepted["task_id"], accepted["trip_id"]
    crashed = TaskWorker(app.state.settings, app.state.database, worker_id="crashed-worker")
    assert crashed.claim_task() == task_id
    with app.state.database.session() as session:
        from app.orm import TaskRow

        row = session.get(TaskRow, task_id)
        assert row.status == "running"
        assert row.attempt == 1
        row.lease_expires_at = utcnow() - timedelta(seconds=1)
        session.commit()

    first = TaskWorker(app.state.settings, app.state.database, worker_id="recovery-worker-1")
    second = TaskWorker(app.state.settings, app.state.database, worker_id="recovery-worker-2")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda worker: worker.run_once(), [first, second]))
    assert sum(results) == 1

    task = client.get(f"/api/v1/tasks/{task_id}", headers=auth_headers(auth)).json()
    assert task["status"] == "succeeded"
    assert task["attempt"] == 2
    trip = client.get(f"/api/v1/trips/{trip_id}", headers=auth_headers(auth)).json()
    assert trip["current_plan_version"] == 1
    with app.state.database.session() as session:
        from sqlalchemy import func, select

        from app.orm import PlanVersion, TaskEvent

        assert (
            session.scalar(
                select(func.count()).select_from(PlanVersion).where(PlanVersion.trip_id == trip_id)
            )
            == 1
        )
        events = list(
            session.scalars(
                select(TaskEvent).where(TaskEvent.task_id == task_id).order_by(TaskEvent.seq)
            ).all()
        )
        assert [event.seq for event in events] == list(range(1, len(events) + 1))
        assert events[-1].event == "plan.completed"


def test_concurrent_plan_idempotency_confirm_and_cancel_conflicts(app, client):
    auth = authenticate(client)
    headers = auth_headers(auth, **{"Idempotency-Key": "concurrent-plan-0001"})

    def create_once(_: int):
        return client.post("/api/v1/trips/plan", headers=headers, json=full_brief())

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(create_once, [1, 2]))
    assert [response.status_code for response in responses] == [202, 202]
    assert responses[0].json()["task_id"] == responses[1].json()["task_id"]
    accepted = responses[0].json()
    task_id, trip_id = accepted["task_id"], accepted["trip_id"]
    drain_worker(app, task_id)
    plan = client.get(f"/api/v1/trips/{trip_id}", headers=auth_headers(auth)).json()["plan"]
    item = next(
        item for day in plan["days"] for item in day["items"] if "丝绸博物馆" in item["title"]
    )
    proposal_response = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals",
        headers=auth_headers(auth, **{"Idempotency-Key": "concurrent-proposal01"}),
        json={
            "base_version": 1,
            "ops": [
                {
                    "op_id": "op_concurrent_1",
                    "type": "replace_item",
                    "item_id": item["item_id"],
                    "payload": {"name": "并发替换地点"},
                }
            ],
        },
    )
    assert proposal_response.status_code == 202, proposal_response.text
    drain_worker(app, proposal_response.json()["task_id"])
    proposal_id = proposal_response.json()["proposal_id"]
    assert (
        client.get(
            f"/api/v1/trips/{trip_id}/edit-proposals/{proposal_id}",
            headers=auth_headers(auth),
        ).json()["status"]
        == "ready"
    )

    def confirm_once(index: int):
        return client.post(
            f"/api/v1/trips/{trip_id}/edit-proposals/{proposal_id}/confirm",
            headers=auth_headers(
                auth,
                **{
                    "Idempotency-Key": f"concurrent-confirm-{index:02d}",
                    "If-Match": '"plan-1"',
                },
            ),
            json={"expected_current_plan_version": 1},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        confirmations = list(pool.map(confirm_once, [1, 2]))
    assert sorted(response.status_code for response in confirmations) == [200, 409]
    conflict = next(response for response in confirmations if response.status_code == 409)
    assert conflict.json()["error"]["code"] == "PROPOSAL_STATE_CONFLICT"
    versions = client.get(f"/api/v1/trips/{trip_id}/versions", headers=auth_headers(auth)).json()
    assert [item["version"] for item in versions["items"]] == [2, 1]

    # A new edit task has one winner when cancel and worker execution race.
    second_proposal = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals",
        headers=auth_headers(auth, **{"Idempotency-Key": "race-edit-create-001"}),
        json={"base_version": 2, "instruction": "删除并发替换地点"},
    )
    assert second_proposal.status_code == 202
    race_task = second_proposal.json()["task_id"]
    barrier = threading.Barrier(2)

    def run_worker():
        barrier.wait()
        app.state.worker.execute(race_task)

    def cancel_task():
        barrier.wait()
        return client.post(
            f"/api/v1/tasks/{race_task}/cancel",
            headers=auth_headers(auth, **{"Idempotency-Key": "race-edit-cancel-001"}),
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        worker_future = pool.submit(run_worker)
        cancel_future = pool.submit(cancel_task)
        worker_future.result()
        cancel_response = cancel_future.result()
    final = client.get(f"/api/v1/tasks/{race_task}", headers=auth_headers(auth)).json()
    if cancel_response.status_code == 202:
        assert final["status"] == "cancelled"
    else:
        assert cancel_response.status_code == 409
        assert final["status"] in {"succeeded", "failed"}
    with app.state.database.session() as session:
        from sqlalchemy import func, select

        from app.orm import PlanVersion

        assert (
            session.scalar(
                select(func.count())
                .select_from(PlanVersion)
                .where(PlanVersion.trip_id == trip_id, PlanVersion.version == 3)
            )
            <= 1
        )


def test_idempotency_key_and_error_envelope_validation(client):
    auth = authenticate(client)
    bad_key = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "short"}),
        json=full_brief(),
    )
    assert bad_key.status_code == 422
    error = bad_key.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert error["user_message_key"] == "error.validation"
    assert error["retryable"] is False
    assert error["trace_id"].startswith("trace_")
    assert error["field_errors"]

    malformed = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "malformed-request-001"}),
        json={"input_mode": "form", "brief": {"start_date": "not-a-date"}},
    )
    assert malformed.status_code == 422
    assert malformed.json()["error"]["code"] == "VALIDATION_ERROR"
    assert malformed.json()["error"]["field_errors"][0]["path"].startswith("/brief/start_date")


def test_db_active_key_enforces_one_active_task_for_distinct_keys(app, client):
    auth = authenticate(client)

    def create_with_index(index: int):
        return client.post(
            "/api/v1/trips/plan",
            headers=auth_headers(auth, **{"Idempotency-Key": f"active-race-key-{index:02d}"}),
            json=full_brief(),
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(create_with_index, [1, 2]))
    assert sorted(response.status_code for response in responses) == [202, 409]
    conflict = next(response for response in responses if response.status_code == 409)
    assert conflict.json()["error"]["code"] == "ACTIVE_TASK_CONFLICT"
    with app.state.database.session() as session:
        from sqlalchemy import func, select

        from app.orm import TaskRow

        assert (
            session.scalar(
                select(func.count())
                .select_from(TaskRow)
                .where(
                    TaskRow.device_id == auth["session"]["device_scope_id"],
                    TaskRow.active_key.is_not(None),
                )
            )
            == 1
        )
