from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from conftest import auth_headers, authenticate
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import Settings
from app.main import create_app


def _app(tmp_path: Path, name: str, **overrides):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / (name + '.db')}",
        app_mode=overrides.pop("app_mode", "demo"),
        inline_worker=False,
        **overrides,
    )
    return create_app(settings)


def _close(app) -> None:
    app.state.worker.stop()
    app.state.database.dispose()


@pytest.mark.parametrize(
    "base_url",
    [
        "file:///etc/passwd",
        "http://169.254.169.254/latest/meta-data",
        "https://user:password@example.invalid/v1",
    ],
)
def test_provider_urls_reject_ssrf_and_embedded_credentials(tmp_path: Path, base_url: str):
    with pytest.raises(ValidationError):
        Settings(
            database_url=f"sqlite:///{tmp_path / 'url.db'}",
            llm_base_url=base_url,
            _env_file=None,
        )


def test_400_404_409_422_429_500_503_use_safe_error_envelopes(tmp_path, monkeypatch):
    app = _app(
        tmp_path,
        "error-shapes",
        auth_rate_limit_per_minute=1,
        auth_rate_limit_per_hour=10,
    )
    client = TestClient(app, raise_server_exceptions=False)
    try:
        not_found = client.get("/api/v1/tasks/missing")
        assert not_found.status_code == 401
        assert not_found.json()["error"]["code"] == "AUTH_REQUIRED"
        malformed = client.post(
            "/api/v1/auth/anonymous",
            headers={"Idempotency-Key": "malformed-json-0001"},
            content=b"{",
        )
        assert malformed.status_code == 422
        assert malformed.json()["error"]["code"] == "VALIDATION_ERROR"
        method = client.get("/api/v1/auth/anonymous")
        assert method.status_code == 405
        assert method.json()["error"]["code"] == "METHOD_NOT_ALLOWED"
        invalid_length = client.post(
            "/api/v1/auth/anonymous",
            headers={"Content-Length": "bad", "Idempotency-Key": "bad-length-key-001"},
            content=b"{}",
        )
        assert invalid_length.status_code == 400
        assert invalid_length.json()["error"]["code"] == "BAD_REQUEST"
        auth = authenticate(client)
        limited = client.post(
            "/api/v1/auth/anonymous",
            headers={"Idempotency-Key": "rate-error-shape-01"},
            json={
                "installation_id": str(uuid.uuid4()),
                "client": {
                    "platform": "android",
                    "app_version": "1.0.0",
                    "build_number": 1,
                },
            },
        )
        assert limited.status_code == 429
        assert int(limited.headers["Retry-After"]) >= 1
        assert limited.json()["error"]["code"] == "RATE_LIMITED"

        original_session = app.state.database.session

        def fail_session():
            raise RuntimeError("internal secret key=super-secret-500")

        monkeypatch.setattr(app.state.database, "session", fail_session)
        internal = client.get("/api/v1/tasks/any-task", headers=auth_headers(auth))
        assert internal.status_code == 500
        assert internal.json()["error"]["code"] == "INTERNAL_ERROR"
        assert "super-secret-500" not in internal.text
        assert "Traceback" not in internal.text

        import app.limits as limits

        monkeypatch.setattr(app.state.database, "session", original_session)
        monkeypatch.setattr(
            limits,
            "check_rate_limit",
            lambda *args, **kwargs: (_ for _ in ()).throw(
                RuntimeError("edge secret token=edge-secret-500")
            ),
        )
        edge_failure = client.get(
            "/api/v1/tasks/any-task",
            headers={**auth_headers(auth), "Origin": "http://android.local"},
        )
        assert edge_failure.status_code == 500
        assert edge_failure.json()["error"]["code"] == "INTERNAL_ERROR"
        assert edge_failure.headers["access-control-allow-origin"] == "*"
        assert "edge-secret-500" not in edge_failure.text
    finally:
        client.close()
        _close(app)

    live_missing = Settings(
        database_url=f"sqlite:///{tmp_path / 'missing-live.db'}",
        app_mode="live",
        inline_worker=False,
        _env_file=None,
    )
    live_app = create_app(live_missing)
    try:
        with TestClient(live_app) as live_client:
            unavailable = live_client.get("/api/v1/ready")
            assert unavailable.status_code == 503
            assert unavailable.json()["error"]["code"] == "PROVIDER_UNAVAILABLE"
    finally:
        _close(live_app)
