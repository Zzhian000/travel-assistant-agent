from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from sqlalchemy.engine import make_url

from app.config import Settings

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"


def test_env_example_lists_only_empty_canonical_placeholders_and_all_settings():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    assignments: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        assignments[key] = value
    assert assignments
    assert all(value == "" for value in assignments.values())
    expected = {name.upper() for name in Settings.model_fields}
    expected |= {"POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB"}
    assert expected <= set(assignments), sorted(expected - set(assignments))
    assert "MAP_PROVIDER" in assignments
    assert "ANONYMOUS_TOKEN_TTL_DAYS" in assignments
    assert "MEMORY_RETENTION_DAYS" in assignments
    assert "WEATHER_API_KEY" not in text
    assert "# MAPS_PROVIDER=" in text
    assert "# ANON_TOKEN_TTL_DAYS=" in text
    assert "# ANON_TOKEN_TTL=" in text


def test_compose_default_is_zero_key_split_worker_without_duplicate_inline():
    raw_text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    compose = yaml.safe_load(raw_text)
    services = compose["services"]
    assert services["api"]["environment"]["APP_MODE"] == "${APP_MODE:-demo}"
    assert services["api"]["environment"]["INLINE_WORKER"] == "${INLINE_WORKER:-false}"
    worker = services["worker"]
    assert not worker.get("profiles")
    assert worker["command"] == ["python", "-m", "app.worker"]
    assert worker["environment"]["INLINE_WORKER"] == "false"
    assert services["api-postgres"]["environment"]["INLINE_WORKER"] == "false"
    assert services["worker-postgres"]["environment"]["INLINE_WORKER"] == "false"
    postgres = services["postgres"]["environment"]
    assert postgres["POSTGRES_PASSWORD"].startswith("${POSTGRES_PASSWORD:-")
    assert "travel-local-demo-only" in postgres["POSTGRES_PASSWORD"]
    anchor = services["api"]["environment"]
    assert "MAP_PROVIDER" in anchor
    assert "MAPS_PROVIDER" not in anchor
    assert "WEATHER_API_KEY" not in anchor
    assert "ANONYMOUS_TOKEN_TTL_DAYS" in anchor
    assert "MEMORY_RETENTION_DAYS" in anchor
    assert "TASK_EVENT_RETENTION_DAYS" in anchor
    assert "SSE_RETENTION_DAYS" in anchor
    assert "IDEMPOTENCY_TTL_HOURS" in anchor
    assert "RAG_ADMIN_TOKEN" in anchor
    for db_key in ("DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD", "DB_NAME"):
        assert db_key in services["api-postgres"]["environment"]
        assert db_key in services["worker-postgres"]["environment"]
    assert "postgresql+psycopg://" not in raw_text


@pytest.mark.skipif(shutil.which("docker") is None, reason="Docker Compose CLI is unavailable")
def test_compose_config_renders_default_workers_and_postgres_profiles():
    compose_env_file = str(ROOT / ".env.example")
    for profile_args, expected, inline_false_count in [
        ([], {"api", "worker"}, 3),
        (
            ["--profile", "workers"],
            {"api", "worker"},
            3,
        ),
        (
            ["--profile", "postgres"],
            {"api", "worker", "postgres", "api-postgres", "worker-postgres"},
            5,
        ),
    ]:
        services_result = subprocess.run(
            [
                "docker",
                "compose",
                "--env-file",
                compose_env_file,
                *profile_args,
                "config",
                "--services",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        assert services_result.returncode == 0, services_result.stderr
        assert set(services_result.stdout.splitlines()) == expected
        config_result = subprocess.run(
            [
                "docker",
                "compose",
                "--env-file",
                compose_env_file,
                *profile_args,
                "config",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        assert config_result.returncode == 0, config_result.stderr
        assert config_result.stdout.count('INLINE_WORKER: "false"') == inline_false_count

    special_password = "p@ss:w#rd/%?with spaces"
    environment = os.environ.copy()
    environment["POSTGRES_PASSWORD"] = special_password
    special_result = subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            compose_env_file,
            "--profile",
            "postgres",
            "config",
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    assert special_result.returncode == 0, special_result.stderr
    assert "postgresql+psycopg://" not in special_result.stdout
    assert "DB_PASSWORD:" in special_result.stdout
    assert special_password in special_result.stdout


def test_discrete_postgres_settings_encodes_special_password_without_leaking_repr(monkeypatch):
    password = "p@ss:w#rd/%?with spaces"
    for key in ("DATABASE_URL", "DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD", "DB_NAME"):
        monkeypatch.delenv(key, raising=False)
    default = Settings(_env_file=None)
    monkeypatch.setenv("DB_HOST", "postgres.internal")
    monkeypatch.setenv("DB_PORT", "5433")
    monkeypatch.setenv("DB_USER", "user@example")
    monkeypatch.setenv("DB_PASSWORD", password)
    monkeypatch.setenv("DB_NAME", "travel#archive")
    settings = Settings(_env_file=None)
    assert settings.database_url is not None
    assert settings.database_url.startswith("postgresql+psycopg://")
    parsed = make_url(settings.database_url)
    assert parsed.host == "postgres.internal"
    assert parsed.port == 5433
    assert parsed.username == "user@example"
    assert parsed.password == password
    assert parsed.database == "travel#archive"
    assert password not in repr(settings)
    assert password not in json.dumps(settings.model_dump(mode="json"), ensure_ascii=False)
    assert default.database_url == "sqlite:///./data/travel.db"


def test_dockerfile_nginx_and_dockerignore_are_release_safe():
    dockerfile = (BACKEND / "Dockerfile").read_text(encoding="utf-8")
    assert "USER travel" in dockerfile
    assert "python -m app.migrate" in dockerfile
    assert "forwarded-allow-ips=${FORWARDED_ALLOW_IPS:-127.0.0.1}" in dockerfile
    assert "forwarded-allow-ips='*'" not in dockerfile

    nginx = (ROOT / "infra" / "nginx.conf").read_text(encoding="utf-8")
    assert "listen 443 ssl" in nginx
    assert "Strict-Transport-Security" in nginx
    assert "proxy_buffering off" in nginx
    assert "client_max_body_size 1m" in nginx
    assert "X-Forwarded-For" in nginx
    assert "proxy_read_timeout 3600s" in nginx

    ignored = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in ignored
    assert "android" in ignored
    assert "docs" in ignored
    assert "backend/data" in ignored
    assert "backend/openapi_v1.json" not in ignored


def test_postgres_baseline_sql_is_repeatable_and_matches_expanded_orm():
    sql = (ROOT / "migrations" / "001_initial.sql").read_text(encoding="utf-8")
    required = [
        "CREATE TABLE IF NOT EXISTS rate_limit_buckets",
        "CREATE TABLE IF NOT EXISTS deletion_audits",
        "ADD COLUMN IF NOT EXISTS expires_at",
        "ADD COLUMN IF NOT EXISTS attempt_started_at",
        "ADD COLUMN IF NOT EXISTS owner_key",
        "ADD COLUMN IF NOT EXISTS external_ids_json",
        "ON CONFLICT (version) DO NOTHING",
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_tasks_active_key",
    ]
    for statement in required:
        assert statement in sql
    assert sql.index("ALTER TABLE rag_documents") < sql.index(
        "CREATE INDEX IF NOT EXISTS ix_idempotency_keys_expires_at"
    )
    assert not re.search(r"\bDROP\s+(?:TABLE|COLUMN|INDEX)\b", sql, re.I)
