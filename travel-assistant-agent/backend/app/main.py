from __future__ import annotations

import json
import logging
import threading
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .api_v1 import router
from .config import Settings, get_settings
from .database import Database
from .errors import ApiError, api_error_handler, error_envelope
from .limits import EdgeProtectionMiddleware
from .providers import suppress_sensitive_http_client_logging
from .worker import TaskWorker

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    suppress_sensitive_http_client_logging()
    settings = settings or get_settings()
    database = Database(settings)
    database.init()
    worker = TaskWorker(settings, database)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if settings.inline_worker:
            worker.start()
        yield
        worker.stop()
        database.dispose()

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "Android-first anonymous travel planning backend with persistent tasks, SSE, "
            "versioned edit proposals, device memories, and pluggable local/RAGFlow retrieval."
        ),
        openapi_url="/openapi.json",
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.database = database
    app.state.worker = worker

    frozen_openapi_path = Path(__file__).resolve().parent.parent / "openapi_v1.json"
    if frozen_openapi_path.exists():
        frozen_spec = json.loads(frozen_openapi_path.read_text(encoding="utf-8"))

        def custom_openapi() -> dict:
            return frozen_spec

        app.openapi = custom_openapi  # type: ignore[method-assign]

    # Added first so CORS is the outermost middleware; edge-generated 400/413/
    # 429 responses therefore remain consumable by Android browsers/origins.
    app.add_middleware(
        EdgeProtectionMiddleware,
        database=database,
        settings=settings,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=settings.cors_origin_list != ["*"],
        allow_methods=["*"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "If-Match",
            "Last-Event-ID",
            "X-Request-ID",
        ],
        expose_headers=["Location", "ETag", "X-Request-ID", "Retry-After"],
    )

    app.add_exception_handler(ApiError, api_error_handler)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_request: Request, exc: RequestValidationError):
        field_errors = []
        for item in exc.errors():
            location = "".join(
                f"/{part}" if isinstance(part, str) else f"/{part}"
                for part in item.get("loc", ())
                if part not in {"body", "query", "path", "header"}
            )
            code = str(item.get("type") or "VALUE_INVALID").upper().replace(".", "_")
            field_errors.append(
                {
                    "path": location or "/",
                    "code": code,
                    "message": str(item.get("msg") or "Invalid value."),
                    "user_message_key": "error.validation",
                }
            )
        return JSONResponse(
            status_code=422,
            content=error_envelope(
                code="VALIDATION_ERROR",
                message="One or more fields are invalid.",
                retryable=False,
                field_errors=field_errors,
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(_request: Request, exc: StarletteHTTPException):
        code = {
            400: "BAD_REQUEST",
            401: "AUTH_REQUIRED",
            403: "FORBIDDEN",
            404: "RESOURCE_NOT_FOUND",
            405: "METHOD_NOT_ALLOWED",
            409: "CONFLICT",
            413: "REQUEST_TOO_LARGE",
            429: "RATE_LIMITED",
            503: "SERVICE_UNAVAILABLE",
        }.get(exc.status_code, "HTTP_ERROR")
        return JSONResponse(
            status_code=exc.status_code,
            content=error_envelope(
                code=code,
                message=str(exc.detail or "Request failed."),
                retryable=exc.status_code in {429, 503},
            ),
            headers=exc.headers,
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(_request: Request, exc: Exception):
        trace_id = f"trace_{uuid.uuid4().hex}"
        logger.error(
            "Unhandled request error trace_id=%s error_type=%s",
            trace_id,
            type(exc).__name__,
        )
        return JSONResponse(
            status_code=500,
            content=error_envelope(
                code="INTERNAL_ERROR",
                message="An internal server error occurred.",
                retryable=True,
                trace_id=trace_id,
            ),
        )

    app.include_router(router, prefix=settings.api_prefix)
    return app


class _LazyApplication:
    """Defer default database initialization until the ASGI server actually runs."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._application: FastAPI | None = None

    def _get(self) -> FastAPI:
        if self._application is None:
            with self._lock:
                if self._application is None:
                    self._application = create_app()
        return self._application

    async def __call__(self, scope, receive, send) -> None:
        await self._get()(scope, receive, send)

    def __getattr__(self, name: str):
        return getattr(self._get(), name)


app = _LazyApplication()
