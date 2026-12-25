from __future__ import annotations

import hashlib
import secrets
import uuid

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from .database import utcnow
from .errors import ApiError
from .orm import SessionRow

bearer_scheme = HTTPBearer(auto_error=False)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def new_token() -> str:
    return f"atk_{secrets.token_urlsafe(32)}"


def new_device_credential() -> str:
    return f"dvc_{secrets.token_urlsafe(40)}"


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def request_fingerprint(body: object) -> str:
    import json

    canonical = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def authenticate(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> SessionRow:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise ApiError(401, "AUTH_REQUIRED", "A Bearer anonymous session token is required.")
    db = request.app.state.database
    digest = token_hash(credentials.credentials)
    with db.session() as session:
        row = session.scalar(select(SessionRow).where(SessionRow.token_hash == digest))
        now = utcnow()
        if row is None:
            raise ApiError(401, "AUTH_INVALID", "The anonymous session token is invalid.")
        if row.cleared_at is not None or row.revoked_at is not None:
            raise ApiError(401, "SESSION_CLEARED", "The anonymous session has been cleared.")
        if row.expires_at <= now:
            raise ApiError(401, "SESSION_EXPIRED", "The anonymous session token has expired.")
        row.last_seen_at = now
        session.commit()
        session.expunge(row)
        return row


def require_owner(row_device_id: str, auth: SessionRow) -> None:
    if row_device_id != auth.device_id:
        # Do not reveal whether an object exists in another device scope.
        raise ApiError(404, "not_found", "The requested resource was not found.")


def session_for_auth(request: Request, auth: SessionRow) -> Session:
    return request.app.state.database.session()
