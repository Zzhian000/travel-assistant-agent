from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

# Production and the local developer .env enable the four-Agent runtime. Tests
# keep it opt-in so provider mocks remain deterministic unless a test explicitly
# exercises the multi-Agent path.
os.environ.setdefault("MULTI_AGENT_ENABLED", "false")


@pytest.fixture
def app(tmp_path: Path):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        app_mode="demo",
        inline_worker=False,
        worker_poll_interval=0.02,
        worker_lease_seconds=2,
        worker_max_attempts=3,
        sse_poll_interval=0.01,
        sse_heartbeat_seconds=0.05,
        proposal_ttl_seconds=3600,
        memory_default_enabled=False,
        llm_provider="deterministic_local",
        map_provider="local_demo",
        weather_provider="local_demo",
    )
    application = create_app(settings)
    yield application
    application.state.worker.stop()
    application.state.database.dispose()


@pytest.fixture
def client(app) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def authenticate(client: TestClient) -> dict[str, Any]:
    response = client.post(
        "/api/v1/auth/anonymous",
        headers={"Idempotency-Key": f"auth-{uuid.uuid4().hex}"},
        json={
            "installation_id": str(uuid.uuid4()),
            "client": {
                "platform": "android",
                "app_version": "1.0.0",
                "build_number": 100,
            },
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def auth_headers(auth: dict[str, Any], **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {auth['access_token']}", **extra}


def admin_headers(**extra: str) -> dict[str, str]:
    return {
        "Authorization": "Bearer test-admin-token-0123456789abcdef",
        **extra,
    }


def full_brief(**overrides: Any) -> dict[str, Any]:
    brief: dict[str, Any] = {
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
    }
    brief.update(overrides)
    return {
        "input_mode": "form",
        "brief": brief,
        "client_context": {"locale": "zh-CN", "timezone": "Asia/Shanghai"},
    }


def drain_worker(app, expected_task_id: str | None = None, max_rounds: int = 20) -> None:
    worker = app.state.worker
    for _ in range(max_rounds):
        if not worker.run_once():
            break
    if expected_task_id:
        with app.state.database.session() as session:
            from app.orm import TaskRow

            task = session.get(TaskRow, expected_task_id)
            assert task is not None
            assert task.status in {
                "succeeded",
                "failed",
                "cancelled",
                "expired",
                "awaiting_input",
            }
