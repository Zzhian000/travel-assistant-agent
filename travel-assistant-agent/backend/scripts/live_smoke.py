from __future__ import annotations

import argparse
import json
import sys
import uuid
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

BACKEND_ROOT = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_ROOT.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.providers import ProviderHub  # noqa: E402


def _headers(auth: dict[str, Any], **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {auth['access_token']}", **extra}


def _drain(app, task_id: str) -> None:
    for _ in range(30):
        if not app.state.worker.run_once():
            break


def _plan_payload() -> dict[str, Any]:
    start = date.today() + timedelta(days=2)
    end = start + timedelta(days=1)
    return {
        "input_mode": "form",
        "client_context": {"locale": "zh-CN", "timezone": "Asia/Shanghai"},
        "brief": {
            "destinations": [{"city_code": "CN-330100", "name": "杭州", "country_code": "CN"}],
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "traveler_count": 2,
            "traveler_profile": [{"role": "adult_1", "preferences": ["博物馆", "城市漫步"]}],
            "budget": {
                "amount_minor": 240000,
                "currency": "CNY",
                "basis": "total",
                "includes": ["local_transport", "meals", "tickets_activities"],
            },
            "preferences": ["博物馆", "城市漫步"],
            "pace": "moderate",
            "transport_modes": ["public_transit", "walking"],
            "must_visit": [{"name": "西湖风景名胜区", "city_code": "CN-330100"}],
            "avoid": ["河坊街"],
        },
    }


def run_live_smoke() -> tuple[dict[str, Any], int]:
    settings = Settings()
    if settings.app_mode != "live":
        return {"status": "failed", "error": "APP_MODE must be live"}, 2
    if settings.rag_provider != "local" or settings.rag_active:
        return {
            "status": "failed",
            "error": "live smoke requires RAG_PROVIDER=local and no active RAGFlow call",
        }, 2

    app = create_app(settings)
    checks: list[dict[str, Any]] = []
    passed = False
    try:
        with TestClient(app) as client:
            ready_response = client.get("/api/v1/ready")
            if ready_response.status_code != 200:
                return {
                    "status": "failed",
                    "step": "ready",
                    "http_status": ready_response.status_code,
                }, 1
            ready = ready_response.json()
            capabilities = ready.get("capabilities") or {}
            rag_ready = bool(
                ready.get("degraded") is False
                and capabilities.get("rag_ready") is True
                and int(capabilities.get("local_documents") or 0) >= 1304
            )
            checks.append(
                {
                    "step": "ready",
                    "passed": rag_ready,
                    "status": ready.get("status"),
                    "degraded": ready.get("degraded"),
                    "local_documents": capabilities.get("local_documents"),
                    "local_chunks": capabilities.get("local_chunks"),
                    "providers": {
                        name: (ready.get("checks", {}).get(name) or {}).get("status")
                        for name in ("llm", "maps", "weather", "rag_local")
                    },
                }
            )
            if not rag_ready:
                return {"status": "failed", "checks": checks}, 1

            auth_response = client.post(
                "/api/v1/auth/anonymous",
                headers={"Idempotency-Key": f"live-auth-{uuid.uuid4().hex}"},
                json={
                    "installation_id": str(uuid.uuid4()),
                    "client": {
                        "platform": "android",
                        "app_version": "1.0.0",
                        "build_number": 1,
                    },
                },
            )
            if auth_response.status_code != 201:
                return {
                    "status": "failed",
                    "step": "anonymous_auth",
                    "http_status": auth_response.status_code,
                }, 1
            auth = auth_response.json()
            checks.append({"step": "anonymous_auth", "passed": True})

            started = datetime.now(UTC)
            plan_response = client.post(
                "/api/v1/trips/plan",
                headers=_headers(auth, **{"Idempotency-Key": f"live-plan-{uuid.uuid4().hex}"}),
                json=_plan_payload(),
            )
            if plan_response.status_code != 202:
                return {
                    "status": "failed",
                    "step": "plan_accept",
                    "http_status": plan_response.status_code,
                }, 1
            accepted = plan_response.json()
            _drain(app, accepted["task_id"])
            task = client.get(
                f"/api/v1/tasks/{accepted['task_id']}",
                headers=_headers(auth),
            ).json()
            plan_latency_ms = int((datetime.now(UTC) - started).total_seconds() * 1000)
            checks.append(
                {
                    "step": "real_plan",
                    "passed": task.get("status") == "succeeded",
                    "status": task.get("status"),
                    "degraded": task.get("degraded"),
                    "latency_ms": plan_latency_ms,
                    "error_code": (task.get("error") or {}).get("code")
                    if isinstance(task.get("error"), dict)
                    else None,
                }
            )
            if task.get("status") != "succeeded":
                return {"status": "failed", "checks": checks}, 1

            trip = client.get(
                f"/api/v1/trips/{accepted['trip_id']}",
                headers=_headers(auth),
            ).json()
            evidence = trip.get("evidence") or []
            provider_counts = Counter(
                str(item.get("provider") or item.get("source_class") or "unknown")
                for item in evidence
                if isinstance(item, dict)
            )
            checks.append(
                {
                    "step": "trip_readback",
                    "passed": bool(trip.get("plan", {}).get("days"))
                    and len(trip.get("plan", {}).get("budget_summary", {}).get("lines") or []) == 7,
                    "degraded": trip.get("degraded"),
                    "plan_version": trip.get("plan", {}).get("plan_version"),
                    "day_count": len(trip.get("plan", {}).get("days") or []),
                    "evidence_count": len(evidence),
                    "evidence_providers": dict(sorted(provider_counts.items())),
                    "evidence": [
                        {
                            "source_type": item.get("source_type"),
                            "provider": item.get("provider"),
                            "status": item.get("status"),
                            "degraded": item.get("degraded"),
                        }
                        for item in evidence
                        if isinstance(item, dict)
                    ],
                    "warning_codes": [
                        warning.get("code")
                        for warning in (trip.get("plan", {}).get("warnings") or [])
                        if isinstance(warning, dict)
                    ],
                }
            )

            with app.state.database.session() as session:
                map_hub = ProviderHub(
                    settings,
                    session,
                    device_id=auth["session"]["device_scope_id"],
                    session_id=auth["session"]["session_id"],
                    trip_id=accepted["trip_id"],
                    task_id=f"live-map-smoke-{uuid.uuid4().hex[:8]}",
                )
                candidates = map_hub.discover_pois(
                    {
                        "destination": "杭州",
                        "preferences": ["博物馆", "城市漫步"],
                        "avoid": ["河坊街"],
                        "must_visit": ["西湖风景名胜区"],
                    }
                )
                route: dict[str, Any] | None = None
                with_coordinates = [
                    item
                    for item in candidates
                    if isinstance(item.get("coordinates"), (list, tuple))
                    and len(item["coordinates"]) == 2
                ]
                if len(with_coordinates) >= 2:
                    route = map_hub.estimate_route(
                        with_coordinates[0],
                        with_coordinates[1],
                        _plan_payload()["brief"]["start_date"],
                        mode="public_transit",
                        city="杭州",
                    )
                session.commit()
            place_live = bool(candidates) and all(
                item.get("provider") == "amap" for item in candidates
            )
            route_live = isinstance(route, dict) and route.get("provider") == "amap"
            checks.append(
                {
                    "step": "real_amap",
                    "passed": place_live and route_live,
                    "candidate_count": len(candidates),
                    "candidate_provider": (candidates[0].get("provider") if candidates else None),
                    "route_provider": route.get("provider") if isinstance(route, dict) else None,
                    "warning_count": len(map_hub.metrics.get("warnings") or []),
                }
            )

            rag_response = client.post(
                "/api/v1/rag/search",
                headers=_headers(auth),
                json={
                    "query": "南京 国家一级博物馆",
                    "filters": {
                        "city_codes": ["320100"],
                        "categories": ["national_first_class_museum"],
                    },
                    "top_k": 3,
                },
            )
            rag = rag_response.json() if rag_response.status_code == 200 else {}
            rag_passed = bool(
                rag.get("provider") == "local_bm25"
                and rag.get("retrieval_mode") == "local"
                and rag.get("results")
            )
            checks.append(
                {
                    "step": "local_bm25_search",
                    "passed": rag_passed,
                    "http_status": rag_response.status_code,
                    "provider": rag.get("provider"),
                    "retrieval_mode": rag.get("retrieval_mode"),
                    "result_count": len(rag.get("results") or []),
                    "latency_ms": rag.get("latency_ms"),
                }
            )

            cleared = client.delete(
                f"/api/v1/sessions/{auth['session']['session_id']}",
                headers=_headers(auth, **{"Idempotency-Key": f"live-clear-{uuid.uuid4().hex}"}),
            )
            checks.append(
                {
                    "step": "session_clear",
                    "passed": cleared.status_code == 200
                    and cleared.json().get("logically_deleted") is True,
                    "http_status": cleared.status_code,
                }
            )
            passed = all(item.get("passed") is True for item in checks)
    finally:
        app.state.worker.stop()
        app.state.database.dispose()

    return {
        "generated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "mode": "live",
        "status": "passed" if passed else "failed",
        "checks": checks,
        "secrets_included": False,
    }, 0 if passed else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run a bounded real-provider live smoke against the configured backend"
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=BACKEND_ROOT / "reports" / "live-smoke.json",
    )
    args = parser.parse_args()
    report, code = run_live_smoke()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
