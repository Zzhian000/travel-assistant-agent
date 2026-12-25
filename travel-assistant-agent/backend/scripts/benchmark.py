from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import tempfile
import time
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


def _percentile(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * percentile
    lower = int(rank)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = rank - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def _auth(client: TestClient) -> dict[str, Any]:
    response = client.post(
        "/api/v1/auth/anonymous",
        headers={"Idempotency-Key": f"bench-auth-{uuid.uuid4().hex}"},
        json={
            "installation_id": str(uuid.uuid4()),
            "client": {
                "platform": "android",
                "app_version": "1.0.0",
                "build_number": 100,
            },
        },
    )
    response.raise_for_status()
    return response.json()


def _payload() -> dict[str, Any]:
    return {
        "input_mode": "form",
        "brief": {
            "destinations": [{"city_code": "CN-330100", "name": "杭州", "country_code": "CN"}],
            "start_date": "2027-04-10",
            "end_date": "2027-04-11",
            "traveler_count": 2,
            "traveler_profile": [{"role": "adult_1", "preferences": ["博物馆"]}],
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
        "client_context": {"locale": "zh-CN", "timezone": "Asia/Shanghai"},
    }


def _run_sample(app, client: TestClient, auth: dict[str, Any], index: int) -> dict[str, Any]:
    headers = {
        "Authorization": f"Bearer {auth['access_token']}",
        "Idempotency-Key": f"bench-plan-{uuid.uuid4().hex}",
    }
    started = time.perf_counter()
    accepted = client.post("/api/v1/trips/plan", headers=headers, json=_payload())
    accepted.raise_for_status()
    task_id = accepted.json()["task_id"]
    trip_id = accepted.json()["trip_id"]
    for _ in range(20):
        if not app.state.worker.run_once():
            break
    trip_response = client.get(
        f"/api/v1/trips/{trip_id}",
        headers={"Authorization": f"Bearer {auth['access_token']}"},
    )
    trip_response.raise_for_status()
    elapsed_ms = (time.perf_counter() - started) * 1000
    trip = trip_response.json()
    if trip["current_plan_version"] != 1:
        raise RuntimeError(f"Sample {index} did not commit plan v1")
    with app.state.database.session() as session:
        task = session.get(TaskRow, task_id)
        metrics = dict(task.metrics_json or {})
    return {
        "sample": index,
        "latency_ms": round(elapsed_ms, 3),
        "model_calls": int(metrics.get("model_calls", 0)),
        "tool_calls": int(metrics.get("tool_calls", 0)),
        "cache_hits": int(metrics.get("tool_cache_hits", 0)),
        "cache_misses": int(metrics.get("tool_cache_misses", 0)),
        "model_tokens": int(metrics.get("model_tokens", 0)),
        "repair_count": int(trip["plan"]["validation_summary"]["repair_count"]),
        "hard_constraints_passed": bool(
            trip["plan"]["validation_summary"]["hard_constraints_passed"]
        ),
    }


def _summarize(samples: list[dict[str, Any]]) -> dict[str, Any]:
    latencies = [item["latency_ms"] for item in samples]
    hits = sum(item["cache_hits"] for item in samples)
    misses = sum(item["cache_misses"] for item in samples)
    model_calls = [item["model_calls"] for item in samples]
    tool_calls = [item["tool_calls"] for item in samples]
    return {
        "sample_count": len(samples),
        "latency_ms": {
            "min": round(min(latencies), 3),
            "p50": round(_percentile(latencies, 0.50), 3),
            "p95": round(_percentile(latencies, 0.95), 3),
            "max": round(max(latencies), 3),
            "mean": round(statistics.fmean(latencies), 3),
        },
        "model_calls_total": sum(model_calls),
        "model_calls_per_task_avg": round(statistics.fmean(model_calls), 3),
        "tool_calls_total": sum(tool_calls),
        "tool_calls_per_task_avg": round(statistics.fmean(tool_calls), 3),
        "cache_hits": hits,
        "cache_misses": misses,
        "cache_hit_rate": round(hits / max(hits + misses, 1), 4),
        "all_correct": all(
            item["hard_constraints_passed"] and item["repair_count"] <= 2 for item in samples
        ),
        "samples": samples,
    }


def run_benchmark(samples: int) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="travel-benchmark-") as directory:
        # Benchmark-only finite quotas: production defaults stay enabled in the
        # application; these values are sized to the measured endpoint mix.
        auth_minute_limit = max(100, samples * 4 + 20)
        auth_hour_limit = max(500, samples * 10 + 100)
        task_minute_limit = max(200, samples * 4 + 20)
        task_hour_limit = max(1000, samples * 10 + 100)
        api_ip_minute_limit = max(5000, samples * 100 + 1000)
        settings = Settings(
            database_url=f"sqlite:///{Path(directory) / 'benchmark.db'}",
            app_mode="demo",
            inline_worker=False,
            memory_default_enabled=False,
            llm_provider="deterministic_local",
            map_provider="local_demo",
            weather_provider="local_demo",
            rag_provider="local",
            api_ip_rate_limit_per_minute=api_ip_minute_limit,
            auth_rate_limit_per_minute=auth_minute_limit,
            auth_rate_limit_per_hour=auth_hour_limit,
            task_write_rate_limit_per_minute=task_minute_limit,
            task_write_rate_limit_per_hour=task_hour_limit,
        )
        app = create_app(settings)
        try:
            with TestClient(app) as client:
                cold_samples = []
                for index in range(samples):
                    auth = _auth(client)
                    cold_samples.append(_run_sample(app, client, auth, index))
                warm_auth = _auth(client)
                # Warmup populates the scope-scoped exact tool cache and is not counted.
                _run_sample(app, client, warm_auth, -1)
                warm_samples = [
                    _run_sample(app, client, warm_auth, index) for index in range(samples)
                ]
        finally:
            app.state.worker.stop()
            app.state.database.dispose()
    cold = _summarize(cold_samples)
    warm = _summarize(warm_samples)
    speedup = (
        round(cold["latency_ms"]["p50"] / max(warm["latency_ms"]["p50"], 0.001), 3)
        if cold["latency_ms"]["p50"] > 0
        else None
    )
    return {
        "schema_version": "1.0",
        "generated_at": datetime.now(UTC).isoformat(),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "database": "sqlite",
            "mode": "demo",
            "llm_provider": "deterministic_local",
            "map_provider": "local_demo",
            "weather_provider": "local_demo",
            "rag_provider": "local",
            "network_calls": 0,
            "benchmark_rate_limit_config": {
                "api_ip_rate_limit_per_minute": api_ip_minute_limit,
                "auth_rate_limit_per_minute": auth_minute_limit,
                "auth_rate_limit_per_hour": auth_hour_limit,
                "task_write_rate_limit_per_minute": task_minute_limit,
                "task_write_rate_limit_per_hour": task_hour_limit,
            },
        },
        "method": {
            "samples_per_regime": samples,
            "measurement": "HTTP POST /trips/plan through local Worker and confirmed trip snapshot",
            "cold": "new anonymous device scope per sample (empty tool cache)",
            "warm": "same device scope after one untimed warmup; identical normalized query",
            "dataset": "demo-seed-1",
        },
        "cold": cold,
        "warm": warm,
        "comparison": {
            "p50_speedup_warm_vs_cold": speedup,
            "warm_model_calls_per_task": warm["model_calls_per_task_avg"],
            "warm_cache_hit_rate": warm["cache_hit_rate"],
            "claim_100x": False,
            "note": (
                "Results are measured on the stated local environment only. "
                "They do not establish an unconditional 100x LLM speedup and must be "
                "re-measured before any release performance claim."
            ),
        },
    }


def _markdown(report: dict[str, Any]) -> str:
    cold = report["cold"]
    warm = report["warm"]
    return "\n".join(
        [
            "# 零密钥 Demo 性能基准",
            "",
            f"- 生成时间：`{report['generated_at']}`",
            f"- 环境：Python `{report['environment']['python']}` / `{report['environment']['platform']}`",
            f"- 样本：冷缓存 `{cold['sample_count']}` 次；热缓存 `{warm['sample_count']}` 次",
            "- 测量口径：`POST /api/v1/trips/plan` 到 Worker 提交 v1、`GET /trips/{id}` 确认快照。",
            "- 演示数据：`demo-seed-1`；不访问网络或真实 LLM。",
            "",
            "| 缓存状态 | P50 (ms) | P95 (ms) | 模型调用/任务 | 工具调用/任务 | 缓存命中率 | 硬校验通过 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | --- |",
            f"| 冷缓存 | {cold['latency_ms']['p50']:.3f} | {cold['latency_ms']['p95']:.3f} | {cold['model_calls_per_task_avg']:.3f} | {cold['tool_calls_per_task_avg']:.3f} | {cold['cache_hit_rate']:.2%} | {cold['all_correct']} |",
            f"| 热缓存 | {warm['latency_ms']['p50']:.3f} | {warm['latency_ms']['p95']:.3f} | {warm['model_calls_per_task_avg']:.3f} | {warm['tool_calls_per_task_avg']:.3f} | {warm['cache_hit_rate']:.2%} | {warm['all_correct']} |",
            "",
            "## 结论边界",
            "",
            f"- 本次实测冷/热 P50 比值为 `{report['comparison']['p50_speedup_warm_vs_cold']}x`，仅描述当前机器的本地确定性快路径。",
            "- 无 Key 路径的模型调用为 0，事件、校验、预算与记忆处理不依赖 LLM；真实 LLM 路径的 100 倍加速不作无条件承诺。",
            "- 任何发布性能声明都需在冻结设备、数据集、provider、并发与质量门禁下复测。",
            "",
            "原始逐样本数据见同目录 JSON 报告。",
            "",
        ]
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run reproducible demo planning benchmark")
    parser.add_argument("--samples", type=int, default=12, help="Samples per cache regime")
    parser.add_argument(
        "--output",
        type=Path,
        default=BACKEND_ROOT / "reports" / "benchmark-demo.json",
    )
    args = parser.parse_args()
    if args.samples < 3:
        parser.error("--samples must be at least 3 for meaningful P95 output")
    report = run_benchmark(args.samples)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    markdown_path = args.output.with_suffix(".md")
    markdown_path.write_text(_markdown(report), encoding="utf-8")
    print(
        json.dumps(
            {
                "report": str(args.output),
                "markdown": str(markdown_path),
                "cold_p50_ms": report["cold"]["latency_ms"]["p50"],
                "cold_p95_ms": report["cold"]["latency_ms"]["p95"],
                "warm_p50_ms": report["warm"]["latency_ms"]["p50"],
                "warm_p95_ms": report["warm"]["latency_ms"]["p95"],
                "cold_model_calls": report["cold"]["model_calls_total"],
                "warm_model_calls": report["warm"]["model_calls_total"],
                "warm_cache_hit_rate": report["warm"]["cache_hit_rate"],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
