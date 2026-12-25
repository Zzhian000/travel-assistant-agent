from __future__ import annotations

import calendar
import logging
from contextvars import ContextVar
from datetime import timedelta

from fastapi import Request
from sqlalchemy import delete
from sqlalchemy.dialects import postgresql, sqlite
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .config import Settings
from .database import Database, begin_write_transaction, utcnow
from .errors import ApiError, error_envelope
from .orm import RateLimitBucket

_CURRENT_SETTINGS: ContextVar[Settings | None] = ContextVar("travel_runtime_settings", default=None)
logger = logging.getLogger(__name__)


def current_runtime_settings() -> Settings | None:
    return _CURRENT_SETTINGS.get()


def client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return str(request.client.host)
    return "unknown"


def check_rate_limit(
    database: Database,
    *,
    rule: str,
    subject: str,
    limit: int,
    window_seconds: int,
) -> int | None:
    """Atomically increment a fixed-window bucket and return Retry-After seconds."""

    if limit <= 0:
        return max(1, window_seconds)
    now = utcnow()
    epoch = int(calendar.timegm(now.utctimetuple()))
    window_start = epoch - (epoch % window_seconds)
    session = database.session()
    try:
        begin_write_transaction(session, database.engine)
        values = {
            "rule": rule[:64],
            "subject": subject[:160],
            "window_start": window_start,
            "window_seconds": window_seconds,
            "count": 1,
            "updated_at": now,
        }
        if database.engine.dialect.name == "sqlite":
            statement = (
                sqlite.insert(RateLimitBucket)
                .values(**values)
                .on_conflict_do_update(
                    index_elements=["rule", "subject", "window_start"],
                    set_={
                        "count": RateLimitBucket.count + 1,
                        "window_seconds": window_seconds,
                        "updated_at": now,
                    },
                )
                .returning(RateLimitBucket.count)
            )
        else:
            statement = (
                postgresql.insert(RateLimitBucket)
                .values(**values)
                .on_conflict_do_update(
                    index_elements=["rule", "subject", "window_start"],
                    set_={
                        "count": RateLimitBucket.count + 1,
                        "window_seconds": window_seconds,
                        "updated_at": now,
                    },
                )
                .returning(RateLimitBucket.count)
            )
        count = int(session.scalar(statement) or 0)
        if count == 1 and (window_start + len(subject)) % 100 == 0:
            session.execute(
                delete(RateLimitBucket).where(RateLimitBucket.updated_at < now - timedelta(days=2))
            )
        session.commit()
        if count > limit:
            return max(1, window_start + window_seconds - epoch)
        return None
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def enforce_rate_limit(
    request: Request,
    *,
    rule: str,
    subject: str,
    limit: int,
    window_seconds: int = 60,
) -> None:
    retry_after = check_rate_limit(
        request.app.state.database,
        rule=rule,
        subject=subject,
        limit=limit,
        window_seconds=window_seconds,
    )
    if retry_after is not None:
        raise ApiError(
            429,
            "RATE_LIMITED",
            f"Rate limit exceeded for {rule}; retry after {retry_after} seconds.",
            retryable=True,
            extra={"retry_after_seconds": retry_after, "rule": rule},
            headers={"Retry-After": str(retry_after)},
        )


def _json_bytes(status: int, code: str, message: str, *, retry_after: int | None = None) -> bytes:
    import json

    envelope = error_envelope(
        code=code,
        message=message,
        retryable=status == 429 or status >= 500,
        details={"retry_after_seconds": retry_after} if retry_after is not None else {},
    )
    return json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


async def _send_json(
    send: Send,
    status: int,
    code: str,
    message: str,
    *,
    retry_after: int | None = None,
) -> None:
    body = _json_bytes(status, code, message, retry_after=retry_after)
    headers = [
        (b"content-type", b"application/json; charset=utf-8"),
        (b"content-length", str(len(body)).encode("ascii")),
        (b"x-content-type-options", b"nosniff"),
    ]
    if retry_after is not None:
        headers.append((b"retry-after", str(retry_after).encode("ascii")))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class EdgeProtectionMiddleware:
    """Bounded request buffering plus database-backed per-IP protection."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        database: Database,
        settings: Settings,
    ) -> None:
        self.app = app
        self.database = database
        self.settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        settings_token = _CURRENT_SETTINGS.set(self.settings)
        response_started = False

        async def tracked_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self._handle_http(scope, receive, tracked_send)
        except Exception as exc:  # noqa: BLE001
            # Middleware exceptions sit outside FastAPI's exception handlers;
            # emit the same safe envelope without leaking provider details.
            logger.error("Edge middleware failure error_type=%s", type(exc).__name__)
            if not response_started:
                await _send_json(
                    send,
                    500,
                    "INTERNAL_ERROR",
                    "An internal server error occurred.",
                )
            else:
                raise
        finally:
            _CURRENT_SETTINGS.reset(settings_token)

    async def _handle_http(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = str(scope.get("path") or "")
        method = str(scope.get("method") or "GET").upper()
        if method == "OPTIONS":
            await self.app(scope, receive, send)
            return

        if (
            path.startswith(self.settings.api_prefix)
            and path
            not in {
                f"{self.settings.api_prefix}/health",
                f"{self.settings.api_prefix}/ready",
            }
            and self.settings.api_ip_rate_limit_per_minute > 0
        ):
            client = scope.get("client")
            host = str(client[0]) if client and client[0] else "unknown"
            retry_after = check_rate_limit(
                self.database,
                rule="api_ip_minute",
                subject=host,
                limit=self.settings.api_ip_rate_limit_per_minute,
                window_seconds=60,
            )
            if retry_after is not None:
                await _send_json(
                    send,
                    429,
                    "RATE_LIMITED",
                    "Global API IP rate limit exceeded.",
                    retry_after=retry_after,
                )
                return

        headers = {key.lower(): value for key, value in scope.get("headers") or []}
        content_length_raw = headers.get(b"content-length")
        if content_length_raw is not None:
            try:
                content_length = int(content_length_raw)
            except ValueError:
                await _send_json(
                    send,
                    400,
                    "BAD_REQUEST",
                    "Invalid Content-Length header.",
                )
                return
            if content_length < 0:
                await _send_json(send, 400, "BAD_REQUEST", "Invalid Content-Length header.")
                return
            if content_length > self.settings.max_request_bytes:
                await _send_json(
                    send,
                    413,
                    "REQUEST_TOO_LARGE",
                    "Request body exceeds the configured size limit.",
                )
                return

        if method not in {"POST", "PUT", "PATCH", "DELETE"}:
            await self.app(scope, receive, send)
            return

        messages: list[Message] = []
        total = 0
        while True:
            message = await receive()
            messages.append(message)
            if message["type"] == "http.disconnect":
                break
            total += len(message.get("body") or b"")
            if total > self.settings.max_request_bytes:
                await _send_json(
                    send,
                    413,
                    "REQUEST_TOO_LARGE",
                    "Request body exceeds the configured size limit.",
                )
                return
            if not message.get("more_body", False):
                break
        index = 0

        async def replay_receive() -> Message:
            nonlocal index
            if index < len(messages):
                message = messages[index]
                index += 1
                return message
            return await receive()

        await self.app(scope, replay_receive, send)
