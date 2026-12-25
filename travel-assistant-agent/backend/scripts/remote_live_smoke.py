from __future__ import annotations

import argparse
import json
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

DEFAULT_BASE_URL = "https://39.108.174.91/api/v1"


def _headers(access_token: str, **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {access_token}", **extra}


def _plan_payload() -> dict[str, Any]:
    start = date.today() + timedelta(days=2)
    end = start + timedelta(days=1)
    return {
        "input_mode": "form",
        "client_context": {"locale": "zh-CN", "timezone": "Asia/Shanghai"},
        "brief": {
            "destinations": [
                {"city_code": "CN-330100", "name": "杭州", "country_code": "CN"}
            ],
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


def _wait_task(
    client: httpx.Client,
    base_url: str,
    token: str,
    task_id: str,
    timeout_seconds: float,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        response = client.get(
            f"{base_url}/tasks/{task_id}",
            headers=_headers(token),
        )
        response.raise_for_status()
        task = response.json()
        if task.get("status") in {
            "succeeded",
            "failed",
            "cancelled",
            "expired",
            "awaiting_input",
        }:
            return task
        time.sleep(1.0)
    raise TimeoutError(f"task {task_id} did not finish within {timeout_seconds}s")


def run_remote_live_smoke(
    base_url: str,
    *,
    task_timeout_seconds: float = 90.0,
    keep_session: bool = False,
) -> tuple[dict[str, Any], int]:
    base_url = base_url.rstrip("/")
    checks: list[dict[str, Any]] = []
    passed = False
    with httpx.Client(timeout=20.0, follow_redirects=False) as client:
        health_response = client.get(f"{base_url}/health")
        ready_response = client.get(f"{base_url}/ready")
        health = health_response.json() if health_response.status_code == 200 else {}
        ready = ready_response.json() if ready_response.status_code == 200 else {}
        capabilities = ready.get("capabilities") or {}
        checks.append(
            {
                "step": "public_ready",
                "passed": bool(
                    health_response.status_code == 200
                    and health.get("status") == "ok"
                    and ready_response.status_code == 200
                    and ready.get("status") == "ready"
                    and ready.get("degraded") is False
                    and capabilities.get("db_dialect") == "postgresql"
                    and capabilities.get("rag_ready") is True
                    and capabilities.get("worker_observed") is True
                    and int(capabilities.get("local_documents") or 0) == 1304
                ),
                "health_http": health_response.status_code,
                "ready_http": ready_response.status_code,
                "status": ready.get("status"),
                "degraded": ready.get("degraded"),
                "database_dialect": capabilities.get("db_dialect"),
                "worker_observed": capabilities.get("worker_observed"),
                "local_documents": capabilities.get("local_documents"),
                "local_chunks": capabilities.get("local_chunks"),
            }
        )
        if not checks[-1]["passed"]:
            return {"status": "failed", "checks": checks}, 1

        auth_response = client.post(
            f"{base_url}/auth/anonymous",
            headers={"Idempotency-Key": f"remote-live-auth-{uuid.uuid4().hex}"},
            json={
                "installation_id": str(uuid.uuid4()),
                "client": {
                    "platform": "android",
                    "app_version": "1.0.0",
                    "build_number": 1,
                },
            },
        )
        checks.append(
            {
                "step": "anonymous_auth",
                "passed": auth_response.status_code == 201,
                "http_status": auth_response.status_code,
            }
        )
        if auth_response.status_code != 201:
            return {"status": "failed", "checks": checks}, 1
        auth = auth_response.json()
        token = auth["access_token"]

        started = datetime.now(UTC)
        plan_response = client.post(
            f"{base_url}/trips/plan",
            headers=_headers(token, **{"Idempotency-Key": f"remote-live-plan-{uuid.uuid4().hex}"}),
            json=_plan_payload(),
        )
        checks.append(
            {
                "step": "plan_accept",
                "passed": plan_response.status_code == 202,
                "http_status": plan_response.status_code,
            }
        )
        if plan_response.status_code != 202:
            return {"status": "failed", "checks": checks}, 1
        accepted = plan_response.json()
        task = _wait_task(
            client,
            base_url,
            token,
            accepted["task_id"],
            task_timeout_seconds,
        )
        checks.append(
            {
                "step": "distributed_worker_plan",
                "passed": task.get("status") == "succeeded" and task.get("degraded") is False,
                "status": task.get("status"),
                "degraded": task.get("degraded"),
                "mode": task.get("mode"),
                "latency_ms": int((datetime.now(UTC) - started).total_seconds() * 1000),
                "error_code": (task.get("error") or {}).get("code"),
            }
        )

        trip_response = client.get(
            f"{base_url}/trips/{accepted['trip_id']}",
            headers=_headers(token),
        )
        trip = trip_response.json() if trip_response.status_code == 200 else {}
        evidence = trip.get("evidence") or []
        providers = sorted(
            {
                str(item.get("provider"))
                for item in evidence
                if isinstance(item, dict) and item.get("provider")
            }
        )
        checks.append(
            {
                "step": "trip_evidence",
                "passed": bool(
                    trip_response.status_code == 200
                    and trip.get("degraded") is False
                    and trip.get("plan", {}).get("days")
                    and "amap" in providers
                    and "open_meteo" in providers
                ),
                "http_status": trip_response.status_code,
                "degraded": trip.get("degraded"),
                "providers": providers,
                "warning_codes": [
                    item.get("code")
                    for item in (trip.get("plan", {}).get("warnings") or [])
                    if isinstance(item, dict)
                ],
            }
        )

        rag_response = client.post(
            f"{base_url}/rag/search",
            headers=_headers(token),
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
        checks.append(
            {
                "step": "local_bm25_search",
                "passed": bool(
                    rag.get("provider") == "local_bm25"
                    and rag.get("retrieval_mode") == "local"
                    and len(rag.get("results") or []) == 3
                ),
                "http_status": rag_response.status_code,
                "provider": rag.get("provider"),
                "result_count": len(rag.get("results") or []),
                "latency_ms": rag.get("latency_ms"),
            }
        )

        if keep_session:
            checks.append(
                {
                    "step": "session_clear",
                    "passed": True,
                    "skipped_for_diagnostics": True,
                    "session_id": auth["session"]["session_id"],
                    "task_id": accepted["task_id"],
                }
            )
        else:
            cleared = client.delete(
                f"{base_url}/sessions/{auth['session']['session_id']}",
                headers=_headers(
                    token,
                    **{"Idempotency-Key": f"remote-live-clear-{uuid.uuid4().hex}"},
                ),
            )
            checks.append(
                {
                    "step": "session_clear",
                    "passed": bool(
                        cleared.status_code == 200
                        and cleared.json().get("logically_deleted") is True
                    ),
                    "http_status": cleared.status_code,
                }
            )
        passed = all(item.get("passed") is True for item in checks)
    return {
        "generated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "base_url": base_url,
        "status": "passed" if passed else "failed",
        "checks": checks,
        "secrets_included": False,
    }, 0 if passed else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run a bounded production HTTPS smoke with the distributed worker"
    )
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--keep-session", action="store_true")
    args = parser.parse_args()
    report, code = run_remote_live_smoke(args.base_url, keep_session=args.keep_session)
    output = args.output or Path(__file__).resolve().parents[1] / "reports" / "remote-live-smoke.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
