from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "docker-compose.prod.yml"
CADDY_OVERLAY = ROOT / "docker-compose.caddy.yml"
ROLLBACK_OVERLAY = ROOT / "docker-compose.rollback.yml"
DEPLOY = ROOT / "deploy"


def _bash() -> str | None:
    direct = shutil.which("bash")
    candidates = [
        direct,
        r"C:\msys64\usr\bin\bash.exe",
        r"C:\Program Files\Git\bin\bash.exe",
        r"C:\Program Files\Git\usr\bin\bash.exe",
    ]
    for candidate in candidates:
        if not candidate or not Path(candidate).exists():
            continue
        try:
            result = subprocess.run(
                [candidate, "-c", "printf ok"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=_bash_env(candidate),
                check=False,
                timeout=10,
            )
        except subprocess.TimeoutExpired:
            continue
        if result.returncode == 0 and "ok" in result.stdout:
            return candidate
    return None


def _bash_env(bash: str) -> dict[str, str]:
    environment = os.environ.copy()
    bash_path = Path(bash)
    if bash_path.name.lower() == "bash.exe" and "msys64" in str(bash_path).lower():
        environment["PATH"] = r"C:\msys64\usr\bin;C:\msys64\mingw64\bin;" + environment.get(
            "PATH", ""
        )
    return environment


def test_production_compose_is_postgres_split_worker_and_exposes_only_tls_proxy():
    compose = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    services = compose["services"]

    assert set(services) == {"postgres", "api", "worker", "nginx", "certbot"}
    assert not services["postgres"].get("ports")
    assert not services["api"].get("ports")
    assert not services["worker"].get("ports")
    assert services["nginx"]["ports"] == ["80:80", "443:443"]
    assert services["certbot"]["profiles"] == ["tools"]

    api_environment = services["api"]["environment"]
    worker_environment = services["worker"]["environment"]
    assert api_environment["APP_MODE"] == "live"
    assert api_environment["ENVIRONMENT"] == "production"
    assert api_environment["RAG_PROVIDER"] == "local"
    assert api_environment["INLINE_WORKER"] == "false"
    assert api_environment["DATABASE_URL"] == ""
    assert api_environment["DB_HOST"] == "travel-agent-postgres"
    assert api_environment["PUBLIC_BASE_URL"] == "https://${DOMAIN:?DOMAIN is required}"
    assert api_environment["CORS_ORIGINS"] == "https://${DOMAIN:?DOMAIN is required}"
    assert worker_environment["INLINE_WORKER"] == "false"
    assert services["worker"]["command"] == ["python", "-m", "app.worker"]
    assert "LLM_API_KEY" not in services["postgres"]["environment"]
    assert "AMAP_API_KEY" not in services["postgres"]["environment"]
    dockerfile = (ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")
    assert "DATABASE_URL=" not in dockerfile
    assert "requirements.lock" in dockerfile
    assert (ROOT / "backend" / "requirements.lock").is_file()
    database_source = (ROOT / "backend" / "app" / "database.py").read_text(encoding="utf-8")
    assert "SELECT :insert_version, :applied_at" in database_source
    assert "version = :existing_version" in database_source


def test_production_compose_fits_two_gib_server_and_rotates_logs():
    services = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]
    memory_mb = {
        name: int(str(services[name]["mem_limit"]).removesuffix("m"))
        for name in ("postgres", "api", "worker", "nginx")
    }

    assert sum(memory_mb.values()) <= 1536
    for name in ("postgres", "api", "worker", "nginx"):
        logging = services[name]["logging"]
        assert logging["driver"] == "json-file"
        assert logging["options"]["max-size"] == "10m"
        assert logging["options"]["max-file"] == "3"
    assert services["api"]["healthcheck"]
    assert services["postgres"]["healthcheck"]
    assert services["worker"]["depends_on"]["api"]["condition"] == "service_healthy"


def test_caddy_overlay_reuses_existing_proxy_without_taking_public_ports():
    compose = yaml.safe_load(CADDY_OVERLAY.read_text(encoding="utf-8"))
    services = compose["services"]

    assert services["nginx"]["profiles"] == ["standalone"]
    assert services["certbot"]["profiles"] == ["standalone-tools"]
    assert services["api"]["networks"]["shared_caddy"]["aliases"] == ["travel-agent-api"]
    assert services["worker"]["networks"] == {"default": {}}
    assert services["postgres"]["networks"]["default"]["aliases"] == ["travel-agent-postgres"]
    shared = compose["networks"]["shared_caddy"]
    assert shared["external"] is True
    assert "CADDY_NETWORK" in shared["name"]
    assert "career-evidence" not in shared["name"]
    installer = (DEPLOY / "install_caddy_site.sh").read_text(encoding="utf-8")
    assert "caddy validate" in installer
    assert "caddy reload" in installer
    assert "restored" in installer
    assert "default_sni" in installer
    assert "profile shortlived" in installer
    assert "AI-Portfolio" not in installer
    assert "career-evidence" not in installer
    restore = (DEPLOY / "restore_postgres.sh").read_text(encoding="utf-8")
    assert "from schema_migrations" in restore
    rollback = yaml.safe_load(ROLLBACK_OVERLAY.read_text(encoding="utf-8"))
    assert "ROLLBACK_TAG" in rollback["services"]["api"]["image"]
    assert "ROLLBACK_TAG" in rollback["services"]["worker"]["image"]


def test_nginx_template_has_tls_sse_acme_and_trusted_forwarded_headers():
    template = (DEPLOY / "nginx" / "travel-agent.conf.template").read_text(encoding="utf-8")

    assert "listen 80;" in template
    assert "listen 443 ssl;" in template
    assert "return 308 https://$host$request_uri;" in template
    assert "location ^~ /.well-known/acme-challenge/" in template
    assert "/etc/letsencrypt/live/${DOMAIN}/fullchain.pem" in template
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in template
    assert "proxy_buffering off;" in template
    assert "proxy_read_timeout 3600s;" in template
    assert "client_max_body_size 1m;" in template
    assert "Strict-Transport-Security" in template


def test_production_env_example_has_no_real_secrets():
    text = (DEPLOY / "production.env.example").read_text(encoding="utf-8")
    assignments = {
        line.split("=", 1)[0]: line.split("=", 1)[1]
        for line in text.splitlines()
        if line and not line.startswith("#") and "=" in line
    }

    for key in (
        "DOMAIN",
        "LETSENCRYPT_EMAIL",
        "POSTGRES_PASSWORD",
        "LLM_API_KEY",
        "AMAP_API_KEY",
        "RAG_ADMIN_TOKEN",
    ):
        assert assignments[key] == ""
    assert assignments["RAG_PROVIDER"] == "local"
    assert assignments["PROXY_MODE"] == "nginx"
    assert assignments["TRAVEL_COMPOSE_FILE"] == "docker-compose.prod.yml"
    assert "RAGFLOW_API_KEY" in assignments
    assert assignments["RAGFLOW_API_KEY"] == ""


@pytest.mark.skipif(_bash() is None, reason="a working bash shell is unavailable")
def test_shell_scripts_parse_and_dry_runs_are_non_mutating(tmp_path):
    bash = _bash()
    assert bash is not None
    bash_environment = _bash_env(bash)
    scripts = sorted(DEPLOY.rglob("*.sh"))
    assert scripts
    for script in scripts:
        result = subprocess.run(
            [bash, "-n", script.relative_to(ROOT).as_posix()],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=bash_environment,
            timeout=20,
            check=False,
        )
        assert result.returncode == 0, f"{script}: {result.stderr}"

    env_file = tmp_path / "production.env"
    env_file.write_text(
        "\n".join(
            [
                "DOMAIN=travel.example.invalid",
                "LETSENCRYPT_EMAIL=ops@example.invalid",
                "POSTGRES_PASSWORD=test-only",
                "BACKUP_RETENTION_DAYS=14",
                "TLS_WARNING_DAYS=14",
                "BACKUP_MAX_AGE_HOURS=36",
                "DISK_USAGE_WARNING_PERCENT=85",
                "MIN_LOCAL_RAG_DOCUMENTS=1304",
                "PROXY_MODE=nginx",
                "TRAVEL_COMPOSE_FILE=docker-compose.prod.yml",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    key_file = tmp_path / "backup.key"
    key_file.write_text("test-only", encoding="utf-8")
    posix_env = env_file.as_posix()
    posix_key = key_file.as_posix()
    commands = [
        ["deploy/bootstrap_tls.sh", "--env-file", posix_env, "--dry-run"],
        ["deploy/renew_tls.sh", "--env-file", posix_env, "--dry-run"],
        [
            "deploy/backup_postgres.sh",
            "--env-file",
            posix_env,
            "--key-file",
            posix_key,
            "--output-dir",
            (tmp_path / "backups").as_posix(),
            "--dry-run",
        ],
        [
            "deploy/monitor.sh",
            "--env-file",
            posix_env,
            "--backup-dir",
            (tmp_path / "backups").as_posix(),
            "--dry-run",
        ],
    ]
    for command in commands:
        result = subprocess.run(
            [bash, *command],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=bash_environment,
            timeout=20,
            check=False,
        )
        assert result.returncode == 0, f"{command}: {result.stdout}\n{result.stderr}"
        assert "DRY_RUN:" in result.stdout

    caddy_env = tmp_path / "caddy.env"
    caddy_env.write_text(
        "\n".join(
            [
                "DOMAIN=trip.example.invalid",
                "PROXY_MODE=caddy",
                "TRAVEL_COMPOSE_FILE=docker-compose.prod.yml:docker-compose.caddy.yml",
                "BACKUP_RETENTION_DAYS=14",
                "TLS_WARNING_DAYS=14",
                "BACKUP_MAX_AGE_HOURS=36",
                "DISK_USAGE_WARNING_PERCENT=85",
                "MIN_LOCAL_RAG_DOCUMENTS=1304",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    for command in (
        ["deploy/renew_tls.sh", "--env-file", caddy_env.as_posix(), "--dry-run"],
        [
            "deploy/monitor.sh",
            "--env-file",
            caddy_env.as_posix(),
            "--backup-dir",
            (tmp_path / "backups").as_posix(),
            "--dry-run",
        ],
    ):
        result = subprocess.run(
            [bash, *command],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=bash_environment,
            timeout=20,
            check=False,
        )
        assert result.returncode == 0, f"{command}: {result.stdout}\n{result.stderr}"
        if command[0].endswith("renew_tls.sh"):
            assert "shared external Caddy" in result.stdout


def test_systemd_assets_cover_backup_monitor_and_tls_renewal():
    units = sorted((DEPLOY / "systemd").glob("*.timer"))
    names = {path.name for path in units}
    assert names == {
        "travel-agent-backup.timer",
        "travel-agent-monitor.timer",
        "travel-agent-tls-renew.timer",
    }
    backup_service = (DEPLOY / "systemd" / "travel-agent-backup.service").read_text(
        encoding="utf-8"
    )
    monitor_service = (DEPLOY / "systemd" / "travel-agent-monitor.service").read_text(
        encoding="utf-8"
    )
    assert "--key-file /etc/travel-agent/backup.key" in backup_service
    assert "monitor.sh" in monitor_service
    assert "ProtectSystem=full" in monitor_service
    assert "Persistent=true" in (DEPLOY / "systemd" / "travel-agent-backup.timer").read_text(
        encoding="utf-8"
    )


def test_deployment_runbook_contains_backup_restore_and_no_volume_deletion():
    runbook = (ROOT / "docs" / "DEPLOYMENT_RUNBOOK.md").read_text(encoding="utf-8")

    assert "bootstrap_tls.sh" in runbook
    assert "backup_postgres.sh" in runbook
    assert "restore_postgres.sh" in runbook
    assert "不得执行 `docker compose down -v`" in runbook
    assert "local_documents=1304" in runbook
    assert "GitHub" in runbook
    assert ".env.production" in runbook
