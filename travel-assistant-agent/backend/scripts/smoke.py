from __future__ import annotations

import argparse
import json
import sys
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.orm import TaskRow  # noqa: E402


def _headers(auth: dict[str, Any], **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {auth['access_token']}", **extra}


def _drain(app, task_id: str) -> None:
    for _ in range(20):
        if not app.state.worker.run_once():
            break
    with app.state.database.session() as session:
        task = session.get(TaskRow, task_id)
    if task is None or task.status not in {"succeeded", "failed", "cancelled"}:
        raise RuntimeError(f"Task {task_id} ended in {getattr(task, 'status', None)}")


def run_smoke() -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="travel-smoke-") as directory:
        settings = Settings(
            database_url=f"sqlite:///{Path(directory) / 'smoke.db'}",
            app_mode="demo",
            inline_worker=False,
            memory_default_enabled=False,
            llm_provider="deterministic_local",
            map_provider="local_demo",
            weather_provider="local_demo",
            rag_provider="local",
        )
        app = create_app(settings)
        checks: list[dict[str, Any]] = []
        try:
            with TestClient(app) as client:
                ready = client.get("/api/v1/ready")
                assert ready.status_code == 200 and ready.json()["mode"] == "demo"
                checks.append({"step": "ready", "status": "ok", "degraded": True})

                auth_response = client.post(
                    "/api/v1/auth/anonymous",
                    headers={"Idempotency-Key": f"smoke-auth-{uuid.uuid4().hex}"},
                    json={
                        "installation_id": str(uuid.uuid4()),
                        "client": {
                            "platform": "android",
                            "app_version": "1.0.0",
                            "build_number": 100,
                        },
                    },
                )
                assert auth_response.status_code == 201
                auth = auth_response.json()
                assert auth["memory_consent"]["status"] == "not_asked"
                checks.append(
                    {
                        "step": "anonymous_auth",
                        "status": "ok",
                        "consent": "not_asked",
                    }
                )

                consent = client.put(
                    "/api/v1/memories/consent",
                    headers=_headers(auth, **{"Idempotency-Key": "smoke-consent-000001"}),
                    json={
                        "policy_version": "2026-12-25.v1",
                        "categories": {
                            "episodic": True,
                            "semantic": True,
                            "preference": True,
                        },
                    },
                )
                assert consent.status_code == 200
                checks.append({"step": "memory_consent_grant", "status": "ok"})

                brief_payload = {
                    "input_mode": "form",
                    "brief": {
                        "destinations": [
                            {
                                "city_code": "CN-330100",
                                "name": "杭州",
                                "country_code": "CN",
                            }
                        ],
                        "start_date": "2027-04-10",
                        "end_date": "2027-04-11",
                        "traveler_count": 2,
                        "budget": {
                            "amount_minor": 240000,
                            "currency": "CNY",
                            "basis": "total",
                            "includes": ["local_transport", "meals"],
                        },
                        "preferences": ["博物馆", "城市漫步"],
                        "must_visit": [{"name": "西湖风景名胜区"}],
                        "avoid": ["河坊街"],
                    },
                }
                plan_response = client.post(
                    "/api/v1/trips/plan",
                    headers=_headers(auth, **{"Idempotency-Key": "smoke-plan-00000001"}),
                    json=brief_payload,
                )
                assert plan_response.status_code == 202
                accepted = plan_response.json()
                _drain(app, accepted["task_id"])
                task = client.get(
                    f"/api/v1/tasks/{accepted['task_id']}", headers=_headers(auth)
                ).json()
                assert task["status"] == "succeeded", task
                trip = client.get(
                    f"/api/v1/trips/{accepted['trip_id']}", headers=_headers(auth)
                ).json()
                assert trip["plan"]["plan_version"] == 1
                assert len(trip["plan"]["budget_summary"]["lines"]) == 7
                checks.append(
                    {
                        "step": "plan",
                        "status": "succeeded",
                        "plan_version": 1,
                        "unknown_price_count": trip["plan"]["budget_summary"]["unknown_count"],
                    }
                )

                target = next(
                    item
                    for day in trip["plan"]["days"]
                    for item in day["items"]
                    if "丝绸博物馆" in item["title"]
                )
                proposal_response = client.post(
                    f"/api/v1/trips/{accepted['trip_id']}/edit-proposals",
                    headers=_headers(auth, **{"Idempotency-Key": "smoke-edit-00000001"}),
                    json={
                        "base_version": 1,
                        "ops": [
                            {
                                "op_id": "op_smoke_replace",
                                "type": "replace_item",
                                "item_id": target["item_id"],
                                "payload": {"name": "浙江省博物馆"},
                            }
                        ],
                    },
                )
                assert proposal_response.status_code == 202
                proposal = proposal_response.json()
                _drain(app, proposal["task_id"])
                ready_proposal = client.get(
                    f"/api/v1/trips/{accepted['trip_id']}/edit-proposals/{proposal['proposal_id']}",
                    headers=_headers(auth),
                ).json()
                assert ready_proposal["status"] == "ready"
                checks.append(
                    {
                        "step": "edit_proposal",
                        "status": "ready",
                        "current_version_unchanged": 1,
                    }
                )

                confirmed = client.post(
                    f"/api/v1/trips/{accepted['trip_id']}/edit-proposals/{proposal['proposal_id']}/confirm",
                    headers=_headers(
                        auth,
                        **{
                            "Idempotency-Key": "smoke-confirm-0001",
                            "If-Match": '"plan-1"',
                        },
                    ),
                    json={"expected_current_plan_version": 1, "reason": "smoke"},
                )
                assert confirmed.status_code == 200
                assert confirmed.json()["committed_version"] == 2
                checks.append(
                    {
                        "step": "proposal_confirm",
                        "status": "confirmed",
                        "committed_version": 2,
                    }
                )

                rag = client.post(
                    "/api/v1/rag/search",
                    headers=_headers(auth),
                    json={"query": "杭州 博物馆", "top_k": 5},
                )
                assert rag.status_code == 200
                assert rag.json()["retrieval_mode"] == "local_seed"
                checks.append(
                    {
                        "step": "rag_search",
                        "status": "ok",
                        "result_count": len(rag.json()["results"]),
                    }
                )

                cleared = client.delete(
                    f"/api/v1/sessions/{auth['session']['session_id']}",
                    headers=_headers(auth, **{"Idempotency-Key": "smoke-clear-00000001"}),
                )
                assert cleared.status_code == 200
                assert cleared.json()["logically_deleted"] is True
                checks.append({"step": "session_clear", "status": "completed"})
        finally:
            app.state.worker.stop()
            app.state.database.dispose()
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "mode": "demo",
        "external_api_keys_used": 0,
        "network_calls": 0,
        "status": "passed",
        "checks": checks,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run zero-key end-to-end smoke flow")
    parser.add_argument(
        "--output",
        type=Path,
        default=BACKEND_ROOT / "reports" / "smoke-demo.json",
    )
    args = parser.parse_args()
    report = run_smoke()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
