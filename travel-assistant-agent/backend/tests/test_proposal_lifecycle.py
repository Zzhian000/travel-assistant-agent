from __future__ import annotations

from datetime import timedelta

from conftest import auth_headers, authenticate, drain_worker, full_brief


def _create_plan(app, client, auth, *, locked: bool = False):
    payload = full_brief()
    if locked:
        payload["brief"]["locked_items"] = [
            {
                "target_kind": "place",
                "target_ref": "西湖风景名胜区",
                "reason": "同行者明确要求",
            }
        ]
    created = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "plan-lifecycle-0001"}),
        json=payload,
    )
    assert created.status_code == 202, created.text
    task_id, trip_id = created.json()["task_id"], created.json()["trip_id"]
    drain_worker(app, task_id)
    trip = client.get(f"/api/v1/trips/{trip_id}", headers=auth_headers(auth)).json()
    assert trip["current_plan_version"] == 1, trip
    return trip_id, trip["plan"]


def _replace_op(item, name="浙江省博物馆"):
    return {
        "op_id": "op_replace_001",
        "type": "replace_item",
        "item_id": item["item_id"],
        "payload": {"name": name},
    }


def test_confirm_reject_restore_stale_version_and_state_conflicts(app, client):
    auth = authenticate(client)
    trip_id, plan = _create_plan(app, client, auth)
    replace_item = next(
        item for day in plan["days"] for item in day["items"] if "丝绸博物馆" in item["title"]
    )
    first = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals",
        headers=auth_headers(auth, **{"Idempotency-Key": "proposal-create-0001"}),
        json={"base_version": 1, "ops": [_replace_op(replace_item)]},
    )
    assert first.status_code == 202, first.text
    proposal_id = first.json()["proposal_id"]
    drain_worker(app, first.json()["task_id"])

    missing_etag = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals/{proposal_id}/confirm",
        headers=auth_headers(auth, **{"Idempotency-Key": "confirm-missing-etag"}),
        json={"expected_current_plan_version": 1},
    )
    assert missing_etag.status_code == 412
    assert missing_etag.json()["error"]["code"] == "ETAG_REQUIRED"

    fields_mismatch = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals/{proposal_id}/confirm",
        headers=auth_headers(
            auth,
            **{"Idempotency-Key": "confirm-mismatch-001", "If-Match": '"plan-1"'},
        ),
        json={"expected_current_plan_version": 2},
    )
    assert fields_mismatch.status_code == 422
    assert fields_mismatch.json()["error"]["code"] == "VERSION_FIELDS_MISMATCH"

    stale = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals/{proposal_id}/confirm",
        headers=auth_headers(
            auth,
            **{"Idempotency-Key": "confirm-stale-0001", "If-Match": '"plan-2"'},
        ),
        json={"expected_current_plan_version": 2},
    )
    assert stale.status_code == 412
    assert stale.json()["error"]["code"] == "PLAN_VERSION_CONFLICT"
    assert stale.json()["error"]["details"]["latest_version"] == 1
    assert stale.json()["error"]["details"]["latest_etag"] == '"plan-1"'

    confirmed = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals/{proposal_id}/confirm",
        headers=auth_headers(
            auth,
            **{"Idempotency-Key": "confirm-valid-0001", "If-Match": '"plan-1"'},
        ),
        json={"expected_current_plan_version": 1, "reason": "确认替换"},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["committed_version"] == 2
    assert any(
        change["change_kind"] == "replaced"
        for day in confirmed.json()["proposal"]["diff"]["day_diffs"]
        for change in day["changes"]
    )

    repeated_confirm = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals/{proposal_id}/confirm",
        headers=auth_headers(
            auth,
            **{"Idempotency-Key": "confirm-other-0001", "If-Match": '"plan-1"'},
        ),
        json={"expected_current_plan_version": 1},
    )
    assert repeated_confirm.status_code == 409
    assert repeated_confirm.json()["error"]["code"] == "PROPOSAL_STATE_CONFLICT"

    trip = client.get(f"/api/v1/trips/{trip_id}", headers=auth_headers(auth)).json()
    target = next(
        item
        for day in trip["plan"]["days"]
        for item in day["items"]
        if item["title"] == "浙江省博物馆"
    )
    second = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals",
        headers=auth_headers(auth, **{"Idempotency-Key": "proposal-create-0002"}),
        json={"base_version": 2, "ops": [_replace_op(target, "中国丝绸博物馆")]},
    )
    assert second.status_code == 202, second.text
    second_proposal = second.json()["proposal_id"]
    drain_worker(app, second.json()["task_id"])
    rejected = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals/{second_proposal}/reject",
        headers=auth_headers(auth, **{"Idempotency-Key": "reject-proposal-001"}),
        json={"reason": "暂不修改"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    repeated_reject = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals/{second_proposal}/reject",
        headers=auth_headers(auth, **{"Idempotency-Key": "reject-proposal-002"}),
        json={"reason": "再次放弃"},
    )
    assert repeated_reject.status_code == 200
    assert repeated_reject.json()["status"] == "rejected"
    assert (
        client.get(f"/api/v1/trips/{trip_id}", headers=auth_headers(auth)).json()[
            "current_plan_version"
        ]
        == 2
    )

    stale_create = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals",
        headers=auth_headers(auth, **{"Idempotency-Key": "proposal-stale-0001"}),
        json={"base_version": 1, "instruction": "删除一个项目"},
    )
    assert stale_create.status_code == 412
    assert stale_create.json()["error"]["code"] == "PLAN_VERSION_CONFLICT"

    restore = client.post(
        f"/api/v1/trips/{trip_id}/versions/1/restore",
        headers=auth_headers(
            auth,
            **{"Idempotency-Key": "restore-version-0001", "If-Match": '"plan-2"'},
        ),
        json={"expected_current_plan_version": 2, "reason": "恢复初始方案"},
    )
    assert restore.status_code == 201, restore.text
    restored = restore.json()
    assert restored["committed_version"] == 3
    assert restored["restored_from"] == 1
    assert restored["trip"]["plan"]["source_kind"] == "restored_version"
    assert restored["trip"]["etag"] == '"plan-3"'

    replay = client.post(
        f"/api/v1/trips/{trip_id}/versions/1/restore",
        headers=auth_headers(
            auth,
            **{"Idempotency-Key": "restore-version-0001", "If-Match": '"plan-2"'},
        ),
        json={"expected_current_plan_version": 2, "reason": "恢复初始方案"},
    )
    assert replay.status_code == 201
    assert replay.json()["replayed"] is True

    noop = client.post(
        f"/api/v1/trips/{trip_id}/versions/3/restore",
        headers=auth_headers(
            auth,
            **{"Idempotency-Key": "restore-noop-0000001", "If-Match": '"plan-3"'},
        ),
        json={"expected_current_plan_version": 3, "reason": "无效恢复"},
    )
    assert noop.status_code == 409
    assert noop.json()["error"]["code"] == "RESTORE_NOOP"


def test_new_proposal_supersedes_ready_and_locked_item_cannot_be_modified(app, client):
    auth = authenticate(client)
    trip_id, plan = _create_plan(app, client, auth, locked=True)
    locked = next(
        item for day in plan["days"] for item in day["items"] if item["title"] == "西湖风景名胜区"
    )
    assert locked["locked"] is True
    locked_edit = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals",
        headers=auth_headers(auth, **{"Idempotency-Key": "locked-edit-000001"}),
        json={
            "base_version": 1,
            "ops": [_replace_op(locked, "灵隐寺")],
        },
    )
    assert locked_edit.status_code == 202
    drain_worker(app, locked_edit.json()["task_id"])
    locked_proposal = client.get(
        f"/api/v1/trips/{trip_id}/edit-proposals/{locked_edit.json()['proposal_id']}",
        headers=auth_headers(auth),
    ).json()
    assert locked_proposal["status"] == "failed"
    assert "LOCKED" in locked_proposal["error"]["code"].upper()
    assert (
        client.get(f"/api/v1/trips/{trip_id}", headers=auth_headers(auth)).json()[
            "current_plan_version"
        ]
        == 1
    )

    replaceable = next(
        item for day in plan["days"] for item in day["items"] if "丝绸博物馆" in item["title"]
    )
    first = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals",
        headers=auth_headers(auth, **{"Idempotency-Key": "supersede-first-01"}),
        json={"base_version": 1, "ops": [_replace_op(replaceable, "浙江省博物馆")]},
    )
    assert first.status_code == 202
    drain_worker(app, first.json()["task_id"])
    first_id = first.json()["proposal_id"]
    second = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals",
        headers=auth_headers(auth, **{"Idempotency-Key": "supersede-second1"}),
        json={"base_version": 1, "ops": [_replace_op(replaceable, "中国美术学院美术馆")]},
    )
    assert second.status_code == 202, second.text
    old = client.get(
        f"/api/v1/trips/{trip_id}/edit-proposals/{first_id}",
        headers=auth_headers(auth),
    ).json()
    assert old["status"] == "superseded"
    drain_worker(app, second.json()["task_id"])
    new = client.get(
        f"/api/v1/trips/{trip_id}/edit-proposals/{second.json()['proposal_id']}",
        headers=auth_headers(auth),
    ).json()
    assert new["status"] == "ready"

    # Expired ready proposals are never confirmable.
    with app.state.database.session() as session:
        from app.orm import ChangeProposal

        row = session.get(ChangeProposal, new["proposal_id"])
        row.expires_at = row.expires_at - timedelta(days=2)
        session.commit()
    expired = client.get(
        f"/api/v1/trips/{trip_id}/edit-proposals/{new['proposal_id']}",
        headers=auth_headers(auth),
    )
    assert expired.status_code == 200
    assert expired.json()["status"] == "expired"
    confirm_expired = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals/{new['proposal_id']}/confirm",
        headers=auth_headers(
            auth,
            **{"Idempotency-Key": "expired-confirm-01", "If-Match": '"plan-1"'},
        ),
        json={"expected_current_plan_version": 1},
    )
    assert confirm_expired.status_code == 409
    assert confirm_expired.json()["error"]["code"] == "PROPOSAL_EXPIRED"
