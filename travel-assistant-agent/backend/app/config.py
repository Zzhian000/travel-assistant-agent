from __future__ import annotations

import ipaddress
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Settings(BaseSettings):
    """Runtime configuration. Secrets are never included in provider status."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        populate_by_name=True,
    )

    app_name: str = "Travel Assistant Agent"
    app_version: str = "1.0.0"
    app_mode: str = "demo"
    environment: str = "development"
    public_base_url: str = "http://localhost:8000"
    api_prefix: str = "/api/v1"
    database_url: str | None = Field(default=None, repr=False, exclude=True)
    db_host: str | None = None
    db_port: int = 5432
    db_user: str = "travel"
    db_password: SecretStr | None = None
    db_name: str = "travel_assistant"
    log_level: str = "INFO"

    inline_worker: bool = True
    worker_poll_interval: float = 0.25
    worker_lease_seconds: int = 30
    worker_max_attempts: int = 3
    worker_task_timeout_seconds: int = 120
    worker_cleanup_interval_seconds: int = 60
    sse_poll_interval: float = 0.1
    sse_heartbeat_seconds: float = 15.0
    sse_retention_days: int = 7
    task_event_retention_days: int = 7
    idempotency_ttl_hours: int = 24
    max_trip_days: int = 4

    anonymous_token_ttl_days: int = Field(
        default=90,
        validation_alias=AliasChoices(
            "ANONYMOUS_TOKEN_TTL_DAYS",
            "ANON_TOKEN_TTL_DAYS",
            "ANON_TOKEN_TTL",
            "anonymous_token_ttl_days",
            "anon_token_ttl_days",
            "anon_token_ttl",
        ),
    )
    # Frozen v1 policy: do not read or write long-term memory until explicit consent.
    memory_default_enabled: bool = False
    memory_policy_version: str = "memory-policy-v1"
    memory_preference_ttl_days: int = 90
    memory_semantic_ttl_days: int = 365
    memory_episodic_ttl_days: int = 180
    # Global hard ceiling for every long-term memory kind.
    memory_retention_days: int = 365
    max_request_bytes: int = 1_048_576
    max_tool_calls: int = 12
    tool_concurrency: int = 3
    tool_timeout_seconds: float = 8.0
    tool_cache_ttl_seconds: int = 900
    tool_cache_max_entries: int = 1000
    max_memory_rows: int = 5000
    max_rag_documents: int = 2000
    max_rag_chunks: int = 20000
    max_rag_chunk_chars: int = 1000
    rag_chunk_overlap_chars: int = 120
    proposal_ttl_seconds: int = 3600

    # Database-backed distributed rate limits (fixed windows).
    api_ip_rate_limit_per_minute: int = 300
    auth_rate_limit_per_minute: int = 10
    auth_rate_limit_per_hour: int = 60
    task_write_rate_limit_per_minute: int = 20
    task_write_rate_limit_per_hour: int = 100
    proposal_write_rate_limit_per_minute: int = 20
    memory_write_rate_limit_per_minute: int = 60
    rag_search_rate_limit_per_minute: int = 60
    rag_search_ip_rate_limit_per_minute: int = 120
    rag_admin_rate_limit_per_minute: int = 20
    sse_reconnect_rate_limit_per_minute: int = 30

    llm_provider: str = "deterministic_local"
    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None
    llm_timeout_seconds: float = 20.0
    llm_max_calls_per_task: int = 2
    llm_max_output_tokens: int = 2000
    llm_max_total_tokens_per_task: int = 8000

    map_provider: str = Field(
        default="local_demo",
        validation_alias=AliasChoices(
            "MAP_PROVIDER",
            "MAPS_PROVIDER",
            "map_provider",
            "maps_provider",
        ),
    )
    amap_api_key: SecretStr | None = None

    weather_provider: str = "local_demo"
    open_meteo_base_url: str = "https://api.open-meteo.com/v1"

    rag_provider: str = "local"
    ragflow_base_url: str | None = None
    ragflow_api_key: SecretStr | None = None
    ragflow_dataset_id: str | None = None
    ragflow_assistant_id: str | None = None
    ragflow_timeout_seconds: float = 12.0
    rag_admin_token: SecretStr | None = None

    cors_origins: str = "*"
    data_dir: Path = Path("./data")

    @model_validator(mode="before")
    @classmethod
    def _ignore_empty_values(cls, values: object) -> object:
        """Treat blank .env placeholders as unset while preserving explicit False/0."""

        if isinstance(values, dict):
            return {
                key: value
                for key, value in values.items()
                if not (isinstance(value, str) and value.strip() == "")
            }
        return values

    @field_validator(
        "llm_api_key",
        "amap_api_key",
        "ragflow_api_key",
        "rag_admin_token",
        "db_password",
        mode="before",
    )
    @classmethod
    def _empty_secret_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator(
        "llm_provider",
        "map_provider",
        "weather_provider",
        "rag_provider",
        mode="before",
    )
    @classmethod
    def _normalize_provider(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        normalized = value.strip().lower()
        return {
            "local": "local",
            "local_bm25": "local",
            "sqlite_fts": "local",
            "deterministic": "deterministic_local",
        }.get(normalized, normalized)

    @field_validator("app_mode", mode="before")
    @classmethod
    def _normalize_mode(cls, value: object) -> object:
        normalized = str(value).strip().lower()
        if normalized not in {"demo", "live"}:
            raise ValueError("APP_MODE must be demo or live")
        return normalized

    @field_validator(
        "public_base_url",
        "llm_base_url",
        "open_meteo_base_url",
        "ragflow_base_url",
        mode="before",
    )
    @classmethod
    def _validate_provider_urls(cls, value: object, info: object) -> object:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        raw = str(value).strip()
        parsed = urlparse(raw)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("Provider URLs must use http(s) and must not embed credentials.")
        hostname = parsed.hostname.strip().lower().rstrip(".")
        if hostname in {
            "metadata.google.internal",
            "metadata.azure.internal",
            "instance-data",
            "169.254.169.254",
        }:
            raise ValueError("Provider URL points to a cloud metadata endpoint.")
        try:
            address = ipaddress.ip_address(hostname)
        except ValueError:
            address = None
        if address is not None and (address.is_link_local or address.is_unspecified):
            raise ValueError("Provider URL points to a disallowed link-local/unspecified address.")
        return raw

    @model_validator(mode="after")
    def _validate_bounded_runtime(self) -> Settings:
        if not (1 <= self.max_trip_days <= 14):
            raise ValueError("MAX_TRIP_DAYS must be between 1 and 14.")
        if self.worker_lease_seconds <= 0:
            raise ValueError("WORKER_LEASE_SECONDS must be positive.")
        if self.worker_task_timeout_seconds < self.worker_lease_seconds:
            raise ValueError(
                "WORKER_TASK_TIMEOUT_SECONDS must be greater than or equal to WORKER_LEASE_SECONDS."
            )
        if not (1 <= self.tool_concurrency <= 8):
            raise ValueError("TOOL_CONCURRENCY must be between 1 and 8.")
        if self.max_request_bytes <= 0:
            raise ValueError("MAX_REQUEST_BYTES must be positive.")
        if (
            self.max_rag_chunk_chars < 32
            or self.rag_chunk_overlap_chars < 0
            or self.rag_chunk_overlap_chars >= self.max_rag_chunk_chars
        ):
            raise ValueError("RAG chunk limits require max chars >= 32 and 0 <= overlap < max.")
        for name in (
            "api_ip_rate_limit_per_minute",
            "auth_rate_limit_per_minute",
            "auth_rate_limit_per_hour",
            "task_write_rate_limit_per_minute",
            "task_write_rate_limit_per_hour",
            "proposal_write_rate_limit_per_minute",
            "memory_write_rate_limit_per_minute",
            "rag_search_rate_limit_per_minute",
            "rag_search_ip_rate_limit_per_minute",
            "rag_admin_rate_limit_per_minute",
            "sse_reconnect_rate_limit_per_minute",
        ):
            if int(getattr(self, name)) < 0:
                raise ValueError(f"{name.upper()} must be non-negative.")
        if self.database_url:
            pass
        elif self.db_host:
            if self.db_password is None:
                raise ValueError("DB_PASSWORD is required when DB_HOST is configured.")
            self.database_url = URL.create(
                drivername="postgresql+psycopg",
                username=self.db_user,
                password=self.db_password.get_secret_value(),
                host=self.db_host,
                port=self.db_port,
                database=self.db_name,
            ).render_as_string(hide_password=False)
        else:
            self.database_url = "sqlite:///./data/travel.db"
        return self

    @property
    def maps_provider(self) -> str:
        """Deprecated compatibility accessor; MAP_PROVIDER is canonical."""

        return self.map_provider

    @property
    def cors_origin_list(self) -> list[str]:
        if self.cors_origins.strip() == "*":
            return ["*"]
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    def provider_summary(self) -> dict[str, object]:
        """Safe, non-secret provider configuration for health and responses."""

        demo = self.app_mode == "demo"
        llm_active = (
            "openai_compatible"
            if not demo
            and self.llm_provider == "openai_compatible"
            and bool(self.llm_base_url)
            and self.llm_api_key is not None
            and bool(self.llm_model)
            else "deterministic_local"
        )
        maps_active = (
            "amap"
            if not demo and self.map_provider == "amap" and self.amap_api_key is not None
            else "local_demo"
        )
        weather_active = (
            "open_meteo"
            if not demo and self.weather_provider == "open_meteo" and bool(self.open_meteo_base_url)
            else "local_demo"
        )
        rag_configured = (
            not demo
            and self.rag_provider == "ragflow"
            and bool(self.ragflow_base_url)
            and self.ragflow_api_key is not None
            and (bool(self.ragflow_dataset_id) or bool(self.ragflow_assistant_id))
        )
        return {
            "mode": self.app_mode,
            "llm": {
                "configured_provider": self.llm_provider,
                "active_provider": llm_active,
                "status": "configured" if llm_active == "openai_compatible" else "demo",
                "model": self.llm_model if llm_active == "openai_compatible" else None,
            },
            "maps": {
                "configured_provider": self.map_provider,
                "active_provider": maps_active,
                "status": "configured" if maps_active == "amap" else "demo",
            },
            "weather": {
                "configured_provider": self.weather_provider,
                "active_provider": weather_active,
                "status": "configured" if weather_active == "open_meteo" else "demo",
            },
            "rag": {
                "configured_provider": self.rag_provider,
                "active_provider": "ragflow"
                if rag_configured
                else ("local_seed" if demo else "local"),
                "status": "configured" if rag_configured else ("seed_demo" if demo else "local"),
            },
        }

    @property
    def rag_active(self) -> bool:
        return self.provider_summary()["rag"]["active_provider"] == "ragflow"

    def live_missing_capabilities(self) -> dict[str, str]:
        if self.app_mode != "live":
            return {}
        missing: dict[str, str] = {}
        summary = self.provider_summary()
        if summary["llm"]["active_provider"] != "openai_compatible":
            missing["llm"] = "LLM_PROVIDER=openai_compatible requires base URL, API key and model."
        if summary["maps"]["active_provider"] != "amap":
            missing["maps"] = "MAP_PROVIDER=amap requires AMAP_API_KEY."
        if summary["weather"]["active_provider"] != "open_meteo":
            missing["weather"] = "WEATHER_PROVIDER=open_meteo requires base URL."
        if self.rag_provider == "ragflow" and not summary["rag"]["status"] == "configured":
            missing["rag"] = (
                "RAG_PROVIDER=ragflow requires base URL, API key and "
                "RAGFLOW_DATASET_ID or RAGFLOW_ASSISTANT_ID."
            )
        return missing


@lru_cache
def get_settings() -> Settings:
    return Settings()
