from __future__ import annotations

import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest
from conftest import auth_headers, authenticate, drain_worker, full_brief
from sqlalchemy import func, select

from app.budget import TaskBudget
from app.config import Settings
from app.database import Database, utcnow
from app.graph import LeaseLost
from app.orm import (
    DeletionAudit,
    IdempotencyKey,
    MemoryVector,
    RagChunk,
    RagDocument,
    TaskEvent,
    TaskRow,
    ToolCache,
)
from app.orm import (
    Memory as MemoryRow,
)
from app.providers import ProviderHub, ToolBudgetExhausted
from app.textutil import sha256_json
from app.worker import TaskWorker


def test_old_android_synthetic_locks_are_mapped_without_relaxing_real_locks(app, client):
    auth = authenticate(client)
    payload = full_brief()
    arrival = "杭州东站 10:10 抵达"
    departure = "杭州东站 18:00 返程"
    payload["brief"].update(
        {
            "arrival_constraint": arrival,
            "departure_constraint": departure,
            "locked_items": [
                {"target_kind": "item", "target_ref": "locked_1", "reason": arrival},
                {"target_kind": "item", "target_ref": "locked_2", "reason": departure},
            ],
            "accessibility": ["少台阶", "无障碍"],
            "dietary": ["素食"],
            "traveler_profile": [
                {
                    "role": "adult_1",
                    "preferences": ["博物馆"],
                    "hard_constraints": ["每天最多2个景点"],
                }
            ],
        }
    )
    accepted = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "android-old-payload-01"}),
        json=payload,
    )
    assert accepted.status_code == 202, accepted.text
    drain_worker(app, accepted.json()["task_id"])
    task = client.get(
        f"/api/v1/tasks/{accepted.json()['task_id']}", headers=auth_headers(auth)
    ).json()
    assert task["status"] == "succeeded", json.dumps(task, ensure_ascii=False)
    trip = client.get(
        f"/api/v1/trips/{accepted.json()['trip_id']}", headers=auth_headers(auth)
    ).json()
    plan = trip["plan"]
    assert trip["brief"]["accessibility"] == ["少台阶", "无障碍"]
    assert trip["brief"]["dietary"] == ["素食"]
    assert trip["brief"]["traveler_profile"][0]["hard_constraints"] == ["每天最多2个景点"]
    assert plan["days"][0]["items"][0]["start_time"] >= "10:10"
    assert plan["days"][-1]["items"][-1]["end_time"] <= "18:00"
    assert all(len(day["items"]) <= 2 for day in plan["days"])
    assert len(trip["brief"]["locked_items"]) == 2

    # The same synthetic-looking reference is NOT relaxed when the legacy
    # top-level arrival/departure pair is absent and it does not match the plan.
    real_payload = full_brief()
    real_payload["brief"]["arrival_constraint"] = arrival
    real_payload["brief"]["locked_items"] = [
        {
            "target_kind": "item",
            "target_ref": "locked_1",
            "reason": "河坊街 10:10 抵达",
        }
    ]
    rejected = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "android-real-lock-001"}),
        json=real_payload,
    )
    assert rejected.status_code == 202
    drain_worker(app, rejected.json()["task_id"])
    failed = client.get(
        f"/api/v1/tasks/{rejected.json()['task_id']}", headers=auth_headers(auth)
    ).json()
    assert failed["status"] == "failed"
    assert "LOCKED_ITEM_MISSING" in failed["error"]["unmet_constraints"]


def test_current_android_payload_maps_constraints_and_explicit_locks(app, client):
    auth = authenticate(client)
    payload = full_brief()
    payload["brief"].update(
        {
            "arrival_constraint": "杭州东站 10:10 抵达",
            "departure_constraint": "杭州东站 17:40 返程",
            "accessibility": ["无障碍", "少台阶"],
            "dietary": ["素食", "不吃辣"],
            "locked_items": [
                {
                    "target_kind": "day",
                    "target_ref": "day_2",
                    "reason": "第2天",
                },
                {
                    "target_kind": "date",
                    "target_ref": "2027-04-11",
                    "reason": "2027-04-11",
                },
                {
                    "target_kind": "place",
                    "target_ref": "中国丝绸博物馆",
                    "reason": "中国丝绸博物馆（下午）",
                },
                {
                    "target_kind": "place",
                    "target_ref": "西湖",
                    "reason": "西湖 @ 14:00",
                },
            ],
        }
    )
    accepted = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "android-new-payload-001"}),
        json=payload,
    )
    assert accepted.status_code == 202
    drain_worker(app, accepted.json()["task_id"])
    task = client.get(
        f"/api/v1/tasks/{accepted.json()['task_id']}", headers=auth_headers(auth)
    ).json()
    assert task["status"] == "succeeded", json.dumps(task, ensure_ascii=False)
    trip = client.get(
        f"/api/v1/trips/{accepted.json()['trip_id']}", headers=auth_headers(auth)
    ).json()
    assert len(trip["brief"]["locked_items"]) == 4
    assert trip["plan"]["days"][0]["items"][0]["start_time"] >= "10:10"
    assert trip["plan"]["days"][-1]["items"][-1]["end_time"] <= "17:40"
    locked_titles = {
        item["title"] for day in trip["plan"]["days"] for item in day["items"] if item["locked"]
    }
    assert any("西湖" in title for title in locked_titles)
    assert any("丝绸博物馆" in title for title in locked_titles)


@pytest.mark.parametrize(
    "lock,expected",
    [
        ({"target_kind": "day", "target_ref": "day_2", "reason": "第二天固定"}, "succeeded"),
        ({"target_kind": "date", "target_ref": "2027-04-11", "reason": "返程日固定"}, "succeeded"),
        ({"target_kind": "day", "target_ref": "day_3", "reason": "第三天固定"}, "failed"),
        ({"target_kind": "date", "target_ref": "2027-04-12", "reason": "不在日期范围"}, "failed"),
        (
            {"target_kind": "place", "target_ref": "西湖风景名胜区", "reason": "用户锁定"},
            "succeeded",
        ),
    ],
)
def test_real_day_date_place_locks_are_validated(app, client, lock, expected):
    auth = authenticate(client)
    payload = full_brief()
    payload["brief"]["locked_items"] = [lock]
    accepted = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": f"real-lock-{uuid.uuid4().hex}"}),
        json=payload,
    )
    assert accepted.status_code == 202
    drain_worker(app, accepted.json()["task_id"])
    task = client.get(
        f"/api/v1/tasks/{accepted.json()['task_id']}", headers=auth_headers(auth)
    ).json()
    assert task["status"] == expected
    if expected == "failed":
        assert "LOCKED_ITEM_MISSING" in task["error"]["unmet_constraints"]


def test_unlock_item_releases_lock_and_allows_confirmed_removal(app, client):
    auth = authenticate(client)
    payload = full_brief()
    payload["brief"]["locked_items"] = [
        {
            "target_kind": "place",
            "target_ref": "中国丝绸博物馆",
            "reason": "同行者锁定",
        }
    ]
    accepted = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "unlock-plan-create-01"}),
        json=payload,
    )
    assert accepted.status_code == 202
    drain_worker(app, accepted.json()["task_id"])
    trip_id = accepted.json()["trip_id"]
    plan = client.get(f"/api/v1/trips/{trip_id}", headers=auth_headers(auth)).json()["plan"]
    silk = next(
        item for day in plan["days"] for item in day["items"] if "丝绸博物馆" in item["title"]
    )
    proposed = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals",
        headers=auth_headers(auth, **{"Idempotency-Key": "unlock-proposal-create1"}),
        json={
            "base_version": 1,
            "ops": [
                {
                    "op_id": "op_unlock_silk",
                    "type": "unlock_item",
                    "item_id": silk["item_id"],
                    "payload": {},
                },
                {
                    "op_id": "op_remove_silk",
                    "type": "remove_item",
                    "item_id": silk["item_id"],
                    "payload": {},
                },
            ],
        },
    )
    assert proposed.status_code == 202, proposed.text
    drain_worker(app, proposed.json()["task_id"])
    proposal = client.get(
        f"/api/v1/trips/{trip_id}/edit-proposals/{proposed.json()['proposal_id']}",
        headers=auth_headers(auth),
    ).json()
    assert proposal["status"] == "ready", json.dumps(proposal, ensure_ascii=False)
    assert all(
        "丝绸博物馆" not in item["title"]
        for day in proposal["candidate"]["days"]
        for item in day["items"]
    )
    confirmed = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals/{proposal['proposal_id']}/confirm",
        headers=auth_headers(
            auth,
            **{
                "Idempotency-Key": "unlock-confirm-00001",
                "If-Match": '"plan-1"',
            },
        ),
        json={"expected_current_plan_version": 1},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["committed_version"] == 2
    assert confirmed.json()["trip"]["brief"]["locked_items"] == []


def _grant(client, auth, *, episodic=True, semantic=True, preference=True):
    return client.put(
        "/api/v1/memories/consent",
        headers=auth_headers(auth, **{"Idempotency-Key": f"grant-{uuid.uuid4().hex}"}),
        json={
            "policy_version": "memory-policy-v1",
            "categories": {
                "episodic": episodic,
                "semantic": semantic,
                "preference": preference,
            },
        },
    )


def _memory(
    client,
    auth,
    *,
    key: str,
    value: dict,
    summary: str,
    scope: dict,
    valid_from: str | None = None,
    valid_until: str | None = None,
):
    return client.post(
        "/api/v1/memories",
        headers=auth_headers(auth, **{"Idempotency-Key": f"mem-create-{uuid.uuid4().hex}"}),
        json={
            "kind": "preference",
            "namespace": "travel.preference",
            "key": key,
            "value": value,
            "summary": summary,
            "importance": 0.9,
            "valid_from": valid_from,
            "valid_until": valid_until,
            "expires_at": None,
            "scope_context": scope,
            "evidence_refs": ["test:memory-lifecycle"],
        },
    )


def test_memory_consent_scope_validity_recall_and_planner_application(app, client):
    auth = authenticate(client)
    assert _grant(client, auth).status_code == 200

    future = _memory(
        client,
        auth,
        key="future_preference",
        value={"avoid": ["中国丝绸博物馆"]},
        summary="杭州未来生效的避雷偏好",
        scope={"city": "杭州"},
        valid_from=(utcnow() + timedelta(days=1)).isoformat(),
        valid_until=(utcnow() + timedelta(days=5)).isoformat(),
    )
    assert future.status_code == 201, future.text
    active = _memory(
        client,
        auth,
        key="planner_constraints",
        value={"avoid": ["中国丝绸博物馆"], "max_daily_stops": 1},
        summary="杭州避开中国丝绸博物馆，节奏轻松",
        scope={"city": "杭州"},
        valid_from=(utcnow() - timedelta(days=1)).isoformat(),
        valid_until=(utcnow() + timedelta(days=30)).isoformat(),
    )
    assert active.status_code == 201, active.text
    active_memory = active.json()
    expired = _memory(
        client,
        auth,
        key="expired_constraint",
        value={"avoid": ["西湖风景名胜区"]},
        summary="杭州已经过期的偏好",
        scope={"city": "杭州"},
        valid_from=(utcnow() - timedelta(days=5)).isoformat(),
        valid_until=(utcnow() + timedelta(days=1)).isoformat(),
    )
    assert expired.status_code == 201, expired.text
    expired_memory = expired.json()
    with app.state.database.session() as session:
        row = session.get(MemoryRow, expired_memory["memory_id"])
        metadata = dict(row.metadata_json or {})
        past = (utcnow() - timedelta(days=1)).isoformat()
        metadata["valid_until"] = past
        row.metadata_json = metadata
        row.valid_until = utcnow() - timedelta(days=1)
        session.commit()

    future_hit = client.post(
        "/api/v1/memories/search",
        headers=auth_headers(auth),
        json={
            "query": "杭州 未来 避雷",
            "kinds": ["preference"],
            "scope_context": {"city": "杭州"},
        },
    ).json()
    assert future.json()["memory_id"] not in {
        hit["memory"]["memory_id"] for hit in future_hit["items"]
    }
    expired_hit = client.post(
        "/api/v1/memories/search",
        headers=auth_headers(auth),
        json={
            "query": "杭州 过期",
            "kinds": ["preference"],
            "scope_context": {"city": "杭州"},
        },
    ).json()
    assert expired_memory["memory_id"] not in {
        hit["memory"]["memory_id"] for hit in expired_hit["items"]
    }
    wrong_scope = client.post(
        "/api/v1/memories/search",
        headers=auth_headers(auth),
        json={
            "query": "杭州 避开 中国丝绸博物馆",
            "kinds": ["preference"],
            "scope_context": {"city": "上海"},
        },
    ).json()
    assert wrong_scope["items"] == []

    accepted = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "memory-plan-apply-001"}),
        json=full_brief(),
    )
    assert accepted.status_code == 202
    drain_worker(app, accepted.json()["task_id"])
    trip = client.get(
        f"/api/v1/trips/{accepted.json()['trip_id']}", headers=auth_headers(auth)
    ).json()
    assert trip["plan"] is not None
    plan = trip["plan"]
    assert "中国丝绸博物馆" not in json.dumps(plan["days"], ensure_ascii=False)
    assert "中国丝绸博物馆" in trip["brief"]["avoid"]
    assert "每天最多1个景点" in trip["brief"]["traveler_profile"][0]["hard_constraints"]
    with app.state.database.session() as session:
        from app.orm import PlanVersion

        version = session.scalar(
            select(PlanVersion).where(PlanVersion.trip_id == accepted.json()["trip_id"])
        )
        assert version is not None
        assert active_memory["memory_id"] in version.snapshot_json["memory_context_ids"]
        assert version.snapshot_json["generation"]["planner_provider"] == "deterministic_local"

    revoked = _grant(client, auth, episodic=False, semantic=False, preference=False)
    assert revoked.status_code == 200
    with app.state.database.session() as session:
        row = session.get(MemoryRow, active_memory["memory_id"])
        assert row is not None
        assert row.consent is False
        assert row.status == "paused"
        revision = int((row.metadata_json or {})["revision"])
    blocked_patch = client.patch(
        f"/api/v1/memories/{active_memory['memory_id']}",
        headers=auth_headers(
            auth,
            **{
                "Idempotency-Key": "memory-revoked-patch-01",
                "If-Match": f'"mem-{revision}"',
            },
        ),
        json={"status": "active", "summary": "企图绕过撤回"},
    )
    assert blocked_patch.status_code == 403
    assert blocked_patch.json()["error"]["code"] == "MEMORY_CONSENT_REQUIRED"
    with app.state.database.session() as session:
        row = session.get(MemoryRow, active_memory["memory_id"])
        assert row is not None
        assert row.status == "paused"
        assert int((row.metadata_json or {})["revision"]) == revision
    after_revoke_search = client.post(
        "/api/v1/memories/search",
        headers=auth_headers(auth),
        json={"query": "杭州 避开 中国丝绸博物馆"},
    ).json()
    assert after_revoke_search["items"] == []


def test_memory_clear_purges_private_rag_vectors_cache_and_keeps_audit(app, client):
    auth = authenticate(client)
    assert _grant(client, auth).status_code == 200
    created = _memory(
        client,
        auth,
        key="clear_me",
        value={"avoid": ["河坊街"]},
        summary="需要彻底清除的偏好",
        scope={"city": "杭州"},
    )
    assert created.status_code == 201
    memory_id = created.json()["memory_id"]
    scope = auth["session"]["device_scope_id"]
    with app.state.database.session() as session:
        from app.orm import MemoryRelation

        session.add(
            MemoryRelation(
                source_memory_id=memory_id,
                target_memory_id=memory_id,
                relation="self",
                created_at=utcnow(),
            )
        )
        session.add(
            ToolCache(
                cache_key=f"cache-{uuid.uuid4().hex}",
                owner_key=scope,
                provider="test",
                value_json={"secret": "private"},
                created_at=utcnow(),
                expires_at=utcnow() + timedelta(hours=1),
                hits=0,
            )
        )
        session.add(
            ToolCache(
                cache_key=f"other-{uuid.uuid4().hex}",
                owner_key="other-scope",
                provider="test",
                value_json={"secret": "must-survive"},
                created_at=utcnow(),
                expires_at=utcnow() + timedelta(hours=1),
                hits=0,
            )
        )
        session.add(
            RagDocument(
                document_id=f"private-{uuid.uuid4().hex[:12]}",
                logical_id="private",
                document_version=1,
                owner_key=scope,
                device_id=scope,
                session_id=auth["session"]["session_id"],
                title="private",
                content="private content",
                source="https://example.invalid/private",
                tags_json=[],
                version="1",
                content_hash=uuid.uuid4().hex,
                is_demo_seed=False,
                provider="local_bm25",
                created_at=utcnow(),
                updated_at=utcnow(),
            )
        )
        session.commit()
        private_doc = session.scalar(
            select(RagDocument.document_id).where(RagDocument.device_id == scope)
        )
        assert private_doc
        session.add(
            RagChunk(
                chunk_id=f"chk-{uuid.uuid4().hex[:12]}",
                document_id=private_doc,
                chunk_index=0,
                content="private chunk",
                terms_json=["private"],
                length=1,
                created_at=utcnow(),
            )
        )
        session.commit()

    cleared = client.delete(
        "/api/v1/memories?confirm=true",
        headers=auth_headers(auth, **{"Idempotency-Key": "clear-all-content-01"}),
    )
    assert cleared.status_code == 200, cleared.text
    with app.state.database.session() as session:
        assert session.get(MemoryRow, memory_id) is None
        assert (
            session.scalar(
                select(func.count())
                .select_from(MemoryVector)
                .where(MemoryVector.memory_id == memory_id)
            )
            == 0
        )
        assert (
            session.scalar(
                select(func.count())
                .select_from(MemoryRelation)
                .where(MemoryRelation.source_memory_id == memory_id)
            )
            == 0
        )
        assert (
            session.scalar(
                select(func.count()).select_from(RagDocument).where(RagDocument.device_id == scope)
            )
            == 0
        )
        remaining_cache = session.scalars(
            select(ToolCache).where(ToolCache.owner_key == scope)
        ).all()
        assert remaining_cache == []
        assert (
            session.scalar(
                select(func.count())
                .select_from(ToolCache)
                .where(ToolCache.owner_key == "other-scope")
            )
            == 1
        )
        assert session.scalar(select(func.count()).select_from(DeletionAudit)) >= 1
        stored_idem = session.scalar(
            select(IdempotencyKey).where(IdempotencyKey.key == "clear-all-content-01")
        )
        assert stored_idem is not None
        assert "需要彻底清除的偏好" not in json.dumps(stored_idem.response_json, ensure_ascii=False)


def test_stale_worker_cannot_renew_or_finalize_after_new_owner_takes_lease(app, client):
    auth = authenticate(client)
    accepted = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "stale-lease-plan-01"}),
        json=full_brief(),
    ).json()
    task_id = accepted["task_id"]
    stale_worker = TaskWorker(app.state.settings, app.state.database, worker_id="stale-worker")
    assert stale_worker.claim_task() == task_id
    with app.state.database.session() as session:
        task = session.get(TaskRow, task_id)
        task.lease_expires_at = utcnow() - timedelta(seconds=1)
        session.commit()
    replacement = TaskWorker(app.state.settings, app.state.database, worker_id="replacement-worker")
    assert replacement.claim_task() == task_id
    with pytest.raises(LeaseLost):
        stale_worker._commit_plan_success(task_id, {"plan": {}, "metrics": {}}, attempt=1)
    with app.state.database.session() as session:
        task = session.get(TaskRow, task_id)
        assert task.status == "running"
        assert task.attempt == 2
        assert task.lease_owner == "replacement-worker"
    replacement.execute(task_id)
    final = client.get(f"/api/v1/tasks/{task_id}", headers=auth_headers(auth)).json()
    assert final["status"] == "succeeded"
    assert final["attempt"] == 2


def test_worker_timeout_is_fenced_requeued_and_then_recoverable(app, client):
    auth = authenticate(client)
    accepted = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "timeout-requeue-01"}),
        json=full_brief(),
    ).json()
    task_id = accepted["task_id"]
    worker = TaskWorker(app.state.settings, app.state.database, worker_id="timeout-worker")
    assert worker.claim_task() == task_id
    with app.state.database.session() as session:
        task = session.get(TaskRow, task_id)
        task.attempt_started_at = utcnow() - timedelta(
            seconds=app.state.settings.worker_task_timeout_seconds + 5
        )
        # Lease itself is still valid: timeout must be enforced independently.
        task.lease_expires_at = utcnow() + timedelta(seconds=30)
        session.commit()
    worker.execute(task_id)
    with app.state.database.session() as session:
        task = session.get(TaskRow, task_id)
        assert task.status == "queued"
        assert task.attempt == 1
        assert task.lease_owner is None
        assert task.lease_expires_at is None
        assert task.error_code == "worker_task_timeout"
        task.available_at = utcnow() - timedelta(seconds=1)
        session.commit()
    drain_worker(app, task_id)
    final = client.get(f"/api/v1/tasks/{task_id}", headers=auth_headers(auth)).json()
    assert final["status"] == "succeeded"
    assert final["attempt"] == 2


def test_expired_clarification_releases_active_task_slot(app, client):
    auth = authenticate(client)
    clarification = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "clarify-expiry-old-01"}),
        json={
            "input_mode": "natural_language",
            "raw_text": "杭州，2人，预算2000元，节奏轻松",
        },
    ).json()
    drain_worker(app, clarification["task_id"])
    with app.state.database.session() as session:
        task = session.get(TaskRow, clarification["task_id"])
        assert task.status == "awaiting_input"
        interrupt = dict(task.pending_interrupt)
        interrupt["expires_at"] = (utcnow() - timedelta(minutes=1)).isoformat()
        task.pending_interrupt = interrupt
        session.commit()
    replacement = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "clarify-expiry-new-01"}),
        json=full_brief(),
    )
    assert replacement.status_code == 202, replacement.text
    old_task = client.get(
        f"/api/v1/tasks/{clarification['task_id']}", headers=auth_headers(auth)
    ).json()
    assert old_task["status"] == "expired"
    assert old_task["pending_interrupt"] is None
    assert replacement.json()["task_id"] != clarification["task_id"]


def test_retention_cleanup_applies_all_configured_ttls(app, client):
    auth = authenticate(client)
    accepted = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "retention-plan-0001"}),
        json=full_brief(),
    ).json()
    drain_worker(app, accepted["task_id"])
    assert _grant(client, auth).status_code == 200
    memory = _memory(
        client,
        auth,
        key="retention_memory",
        value={"avoid": ["河坊街"]},
        summary="即将过期",
        scope={"city": "杭州"},
    ).json()
    scope = auth["session"]["device_scope_id"]
    now = utcnow()
    with app.state.database.session() as session:
        task = session.get(TaskRow, accepted["task_id"])
        task.completed_at = now - timedelta(days=20)
        for event in session.scalars(
            select(TaskEvent).where(TaskEvent.task_id == task.task_id)
        ).all():
            event.ts = now - timedelta(days=20)
        memory_row = session.get(MemoryRow, memory["memory_id"])
        memory_row.expires_at = now - timedelta(days=1)
        for row in session.scalars(
            select(MemoryRow).where(MemoryRow.device_id == scope, MemoryRow.kind == "working")
        ).all():
            row.updated_at = now - timedelta(days=20)
        for key in session.scalars(
            select(IdempotencyKey).where(IdempotencyKey.session_id == scope)
        ).all():
            key.expires_at = now - timedelta(hours=1)
        session.add(
            ToolCache(
                cache_key=f"expired-{uuid.uuid4().hex}",
                owner_key=scope,
                provider="test",
                value_json={},
                created_at=now - timedelta(days=2),
                expires_at=now - timedelta(days=1),
                hits=0,
            )
        )
        session.commit()
    counts = app.state.worker.run_cleanup()
    assert counts["memories_expired"] >= 1
    assert counts["working_memories_deleted"] >= 1
    assert counts["task_events_deleted"] >= 1
    assert counts["idempotency_keys_deleted"] >= 1
    assert counts["tool_cache_deleted"] >= 1
    with app.state.database.session() as session:
        assert session.get(MemoryRow, memory["memory_id"]) is None
        assert (
            session.scalar(
                select(func.count())
                .select_from(TaskEvent)
                .where(TaskEvent.task_id == accepted["task_id"])
            )
            == 0
        )
        remaining_cache = session.scalars(
            select(ToolCache).where(ToolCache.owner_key == scope)
        ).all()
        assert all(row.expires_at > now for row in remaining_cache)


def test_idempotency_key_conflicts_across_path_resources_and_cancel_replay_race(app, client):
    auth = authenticate(client)
    first = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "cross-resource-plan1"}),
        json=full_brief(),
    ).json()
    shared_key = "cross-resource-cancel1"
    cancelled = client.post(
        f"/api/v1/tasks/{first['task_id']}/cancel",
        headers=auth_headers(auth, **{"Idempotency-Key": shared_key}),
    )
    assert cancelled.status_code == 202
    second = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "cross-resource-plan2"}),
        json=full_brief(),
    ).json()
    conflict = client.post(
        f"/api/v1/tasks/{second['task_id']}/cancel",
        headers=auth_headers(auth, **{"Idempotency-Key": shared_key}),
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    drain_worker(app, second["task_id"])

    third = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "cancel-race-plan-001"}),
        json=full_brief(),
    ).json()
    race_key = "same-cancel-key-00001"

    def cancel_once(_):
        return client.post(
            f"/api/v1/tasks/{third['task_id']}/cancel",
            headers=auth_headers(auth, **{"Idempotency-Key": race_key}),
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(cancel_once, [1, 2]))
    assert [response.status_code for response in responses] == [202, 202]
    assert responses[0].json() == responses[1].json()


def test_task_budget_reserves_before_calls_and_tracks_failures(tmp_path: Path):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'budget.db'}",
        app_mode="demo",
        inline_worker=False,
        max_tool_calls=2,
        llm_max_calls_per_task=1,
    )
    database = Database(settings)
    database.init()
    try:
        budget = TaskBudget(settings)
        with ThreadPoolExecutor(max_workers=8) as pool:
            reservations = list(pool.map(lambda _: budget.reserve("tool"), range(8)))
        assert sum(reservations) == 2
        assert budget.metrics["in_flight_tool_calls"] == 2
        assert budget.metrics["budget_rejections"] == 6
        budget.finish("tool", success=True)
        budget.finish("tool", success=False)
        assert budget.metrics["tool_calls"] == 2
        assert budget.metrics["tool_failures"] == 1
        assert budget.metrics["in_flight_tool_calls"] == 0
        with database.session() as session:
            hub = ProviderHub(
                settings,
                session,
                device_id="budget-scope",
                session_id="budget-session",
                trip_id="budget-trip",
                task_id="budget-task",
                budget=budget,
            )
            called = False

            def should_not_run():
                nonlocal called
                called = True
                return {"bad": True}

            with pytest.raises(ToolBudgetExhausted):
                hub._cached_call(
                    "test:tool",
                    {"queued": True},
                    should_not_run,
                    cache_context={"timezone": "UTC", "time_window": "day"},
                )
            assert called is False
        model_budget = TaskBudget(settings)
        assert model_budget.reserve("model") is True
        assert model_budget.reserve("model") is False
        model_budget.finish("model", success=False, tokens=0, latency_ms=5)
        assert model_budget.metrics["model_calls"] == 1
        assert model_budget.metrics["model_failures"] == 1
    finally:
        database.dispose()


def test_tool_cache_scope_timezone_window_version_and_prune_isolation(tmp_path: Path):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'cache-scope.db'}",
        app_mode="demo",
        inline_worker=False,
        tool_cache_max_entries=1,
    )
    database = Database(settings)
    database.init()
    try:
        calls = 0

        def compute(label: str):
            nonlocal calls
            calls += 1
            return {"label": label, "call": calls}

        with database.session() as session:
            hub_a = ProviderHub(
                settings,
                session,
                device_id="scope-a",
                session_id="sess-a",
                trip_id="trip-a",
                task_id="task-a",
            )
            context = {
                "timezone": "Asia/Shanghai",
                "time_window": "2027-04-10/2027-04-10",
                "provider_version": "v1",
            }
            first, first_hit = hub_a._cached_call(
                "test:cache",
                {"q": "西湖"},
                lambda: compute("first"),
                cache_context=context,
                use_budget=False,
            )
            assert first_hit is False
            cached, hit = hub_a._cached_call(
                "test:cache",
                {"q": "西湖"},
                lambda: compute("should-not-run"),
                cache_context=context,
                use_budget=False,
            )
            assert hit is True and cached == first
            cache_key = sha256_json(
                {
                    "scope": {
                        "device_scope_id": "scope-a",
                        "timezone": "Asia/Shanghai",
                        "time_window": "2027-04-10/2027-04-10",
                        "provider": "test:cache",
                        "provider_version": "v1",
                    },
                    "payload": {"q": "西湖"},
                }
            )
            assert session.get(ToolCache, cache_key).owner_key == "scope-a"
            session.commit()

        for scope, overrides in [
            ("scope-b", {}),
            ("scope-a", {"timezone": "UTC"}),
            ("scope-a", {"time_window": "2027-04-11/2027-04-11"}),
            ("scope-a", {"provider_version": "v2"}),
        ]:
            with database.session() as session:
                hub = ProviderHub(
                    settings,
                    session,
                    device_id=scope,
                    session_id=f"sess-{scope}",
                    trip_id=f"trip-{scope}",
                    task_id=f"task-{scope}",
                )
                _value, was_hit = hub._cached_call(
                    "test:cache",
                    {"q": "西湖"},
                    lambda suffix=overrides, scope=scope: compute(f"{scope}:{suffix}"),
                    cache_context={**context, **overrides},
                    use_budget=False,
                )
                assert was_hit is False
                session.commit()
        with database.session() as session:
            owners = list(session.scalars(select(ToolCache.owner_key)).all())
            assert sorted(owners) == ["scope-a", "scope-b"]
            assert calls == 5
    finally:
        database.dispose()


def test_idempotent_anonymous_replay_rotates_and_invalidates_previous_token(app, client):
    installation_id = str(uuid.uuid4())
    headers = {"Idempotency-Key": "auth-replay-rotation-01"}
    payload = {
        "installation_id": installation_id,
        "client": {
            "platform": "android",
            "app_version": "1.0.0",
            "build_number": 100,
        },
    }
    first = client.post("/api/v1/auth/anonymous", headers=headers, json=payload)
    assert first.status_code == 201
    original = first.json()
    replay = client.post("/api/v1/auth/anonymous", headers=headers, json=payload)
    assert replay.status_code == 201
    rotated = replay.json()
    assert rotated["session"]["session_id"] == original["session"]["session_id"]
    assert rotated["access_token"] != original["access_token"]
    assert client.get("/api/v1/memories/consent", headers=auth_headers(original)).status_code == 401
    assert client.get("/api/v1/memories/consent", headers=auth_headers(rotated)).status_code == 200


def test_worker_unhandled_exception_is_safely_classified_without_secret_leak(
    app, client, monkeypatch, caplog
):
    import logging

    import app.worker as worker_module

    app.state.settings.worker_max_attempts = 1
    secret = "RAW-PROVIDER-SECRET-token=never-leak-this"

    def explode(*args, **kwargs):
        raise RuntimeError(f"provider body says {secret}")

    monkeypatch.setattr(worker_module, "run_trip_graph", explode)
    auth = authenticate(client)
    accepted = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "worker-fault-inject-1"}),
        json=full_brief(),
    )
    assert accepted.status_code == 202
    with caplog.at_level(logging.ERROR, logger="app.worker"):
        drain_worker(app, accepted.json()["task_id"])
    task = client.get(f"/api/v1/tasks/{accepted.json()['task_id']}", headers=auth_headers(auth))
    events = client.get(
        f"/api/v1/tasks/{accepted.json()['task_id']}/events?once=true",
        headers=auth_headers(auth),
    )
    assert task.status_code == 200
    assert task.json()["status"] == "failed"
    assert task.json()["error"]["code"] == "WORKER_INTERNAL_ERROR"
    assert task.json()["error"]["message_key"] == "error.task.worker_internal_error"
    with app.state.database.session() as session:
        row = session.get(TaskRow, accepted.json()["task_id"])
        assert row.error_message == "Task execution failed due to an internal worker error."
    combined = "\n".join(
        [
            task.text,
            events.text,
            json.dumps(task.json().get("metrics") or {}, ensure_ascii=False),
            caplog.text,
        ]
    )
    assert "never-leak-this" not in combined
    assert "provider body says" not in combined
    assert "worker_internal_error" in combined
    assert "Traceback" not in caplog.text
