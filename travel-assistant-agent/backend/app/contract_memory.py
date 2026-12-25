from __future__ import annotations

import base64
import json
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.orm import Session

from .config import Settings
from .contract_schemas import (
    Memory,
    MemoryCategoryConsent,
    MemoryConsent,
    MemoryConsentUpdateRequest,
    MemoryCreateRequest,
    MemoryList,
    MemoryPatchRequest,
    MemorySource,
)
from .database import lock_writable_scope, utcnow
from .errors import ApiError
from .memory_service import (
    _active_long_term_count,
    _upsert_vector,
    category_allowed,
    get_device_setting,
)
from .memory_tombstones import redact_memory_idempotency
from .orm import DeviceSetting, MemoryRelation, MemoryVector
from .orm import Memory as MemoryRow
from .security import new_id
from .textutil import sha256_json

LONG_TERM_KINDS = ("preference", "semantic", "episodic")
CANONICAL_POLICY_VERSION = "memory-policy-v1"
LEGACY_POLICY_VERSION = "2026-12-25.v1"
KIND_CAP_DAYS = {
    "preference": "memory_preference_ttl_days",
    "semantic": "memory_semantic_ttl_days",
    "episodic": "memory_episodic_ttl_days",
}


def _categories(setting: DeviceSetting) -> dict[str, bool]:
    stored = setting.consent_categories_json or {}
    return {
        "episodic": bool(stored.get("episodic", False)),
        "semantic": bool(stored.get("semantic", False)),
        "preference": bool(stored.get("preference", False)),
    }


def consent_from_setting(setting: DeviceSetting) -> MemoryConsent:
    return MemoryConsent(
        status=setting.consent_status or "not_asked",
        policy_version=setting.policy_version or CANONICAL_POLICY_VERSION,
        categories=MemoryCategoryConsent(**_categories(setting)),
        consent_version=int(setting.consent_version or 0),
        updated_at=setting.consent_updated_at or setting.updated_at or utcnow(),
    )


def ensure_setting(session: Session, device_scope_id: str, settings: Settings) -> DeviceSetting:
    return get_device_setting(session, device_scope_id, settings.memory_default_enabled)


def update_consent(
    session: Session,
    *,
    setting: DeviceSetting,
    payload: MemoryConsentUpdateRequest,
) -> MemoryConsent:
    lock_writable_scope(session, setting.device_id)
    accepted_policies = {setting.policy_version, CANONICAL_POLICY_VERSION, LEGACY_POLICY_VERSION}
    if payload.policy_version not in accepted_policies:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "policy_version does not match the active memory policy.",
            field_errors=[
                {
                    "path": "/policy_version",
                    "code": "POLICY_VERSION_MISMATCH",
                    "message": f"Expected policy_version {CANONICAL_POLICY_VERSION}.",
                }
            ],
        )
    now = utcnow()
    values = payload.categories.model_dump()
    any_granted = any(values.values())
    if any_granted:
        new_status = "granted"
    elif setting.consent_status == "granted":
        new_status = "revoked"
    else:
        new_status = "denied"
    setting.consent_status = new_status
    setting.policy_version = CANONICAL_POLICY_VERSION
    setting.consent_categories_json = values
    setting.memory_enabled = new_status == "granted"
    setting.consent_version = int(setting.consent_version or 0) + 1
    setting.consent_updated_at = now
    setting.updated_at = now
    rows = session.scalars(
        select(MemoryRow).where(
            MemoryRow.device_id == setting.device_id,
            MemoryRow.kind.in_(LONG_TERM_KINDS),
        )
    ).all()
    revoked_ids: list[str] = []
    for row in rows:
        allowed = bool(values.get(row.kind, False))
        if allowed:
            row.consent = row.status == "active"
            continue
        revoked_ids.append(row.memory_id)
        changed = row.consent is not False or row.status == "active"
        row.consent = False
        if row.status == "active":
            row.status = "paused"
        if changed:
            metadata = dict(row.metadata_json or {})
            metadata["revision"] = int(metadata.get("revision") or 1) + 1
            row.metadata_json = metadata
            row.updated_at = now
        _upsert_vector(session, row, now)
    if revoked_ids:
        redact_memory_idempotency(
            session,
            scope=setting.device_id,
            memory_ids=revoked_ids,
        )
    session.flush()
    return consent_from_setting(setting)


def _source_from_row(row: MemoryRow) -> MemorySource:
    metadata = row.metadata_json or {}
    source_created = metadata.get("source_created_at") or row.created_at
    if isinstance(source_created, str):
        source_created = datetime.fromisoformat(source_created.replace("Z", "+00:00")).replace(
            tzinfo=None
        )
    return MemorySource(
        type=row.source
        if row.source
        in {
            "user_explicit",
            "user_edited",
            "accepted_confirmation",
            "confirmed_trip",
            "confirmed_proposal",
        }
        else "user_explicit",
        ref_id=row.source_ref,
        policy_version=str(metadata.get("policy_version") or CANONICAL_POLICY_VERSION),
        created_at=source_created,
    )


def memory_from_row(row: MemoryRow) -> Memory:
    metadata = row.metadata_json or {}
    revision = max(int(metadata.get("revision") or 1), 1)
    value = dict(row.structured_json or {"summary": row.content})
    namespace = str(metadata.get("namespace") or f"travel.{row.kind}")
    key = row.key.split(".")[-1]
    if row.kind == "episodic" and not re.fullmatch(r"^[a-z][a-z0-9_]{1,63}$", key):
        key = f"episode_{sha256_json(row.key)[:24]}"
    content_hash = str(metadata.get("content_hash") or f"sha256:{sha256_json(value)[:64]}")
    if not content_hash.startswith("sha256:"):
        content_hash = f"sha256:{content_hash}"
    expires_at = row.expires_at or (row.created_at + timedelta(days=90))
    valid_from = row.valid_from or _parse_iso(metadata.get("valid_from"))
    valid_until = row.valid_until or _parse_iso(metadata.get("valid_until"))
    return Memory(
        memory_id=row.memory_id,
        kind=row.kind,
        namespace=namespace,
        key=key,
        value=value,
        summary=row.content,
        source=_source_from_row(row),
        confidence=float(row.confidence),
        importance=float(metadata.get("importance", 0.5)),
        status=row.status if row.status in {"active", "paused", "superseded"} else "paused",
        valid_from=valid_from,
        valid_until=valid_until,
        expires_at=expires_at,
        scope_context=dict(metadata.get("scope_context") or {}),
        evidence_refs=list(metadata.get("evidence_refs") or []),
        content_hash=content_hash,
        revision=revision,
        etag=f'"mem-{revision}"',
        created_at=row.created_at,
        updated_at=row.updated_at,
        last_recalled_at=row.last_used_at,
        recall_count=int(metadata.get("recall_count") or 0),
    )


def _compute_hash(payload: MemoryCreateRequest) -> str:
    canonical = {
        "kind": payload.kind,
        "namespace": payload.namespace,
        "key": payload.key,
        "scope_context": payload.scope_context,
        "value": payload.value,
    }
    return f"sha256:{sha256_json(canonical)}"


def _ttl_days(settings: Settings, kind: str) -> int:
    kind_cap = int(getattr(settings, KIND_CAP_DAYS[kind]))
    return max(1, min(kind_cap, int(settings.memory_retention_days)))


def _parse_iso(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.astimezone(UTC).replace(tzinfo=None) if parsed.tzinfo else parsed
        except ValueError:
            return None
    return None


def _normalize_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value


def _decode_cursor(cursor: str | None) -> tuple[datetime, str] | None:
    if not cursor:
        return None
    try:
        padding = "=" * (-len(cursor) % 4)
        decoded = base64.urlsafe_b64decode((cursor + padding).encode("ascii")).decode("utf-8")
        value = json.loads(decoded)
        updated_at = _parse_iso(value.get("updated_at"))
        memory_id = str(value.get("memory_id") or "")
        if updated_at is None or not memory_id:
            raise ValueError("missing cursor key")
        return updated_at, memory_id
    except Exception as exc:  # noqa: BLE001
        raise ApiError(400, "INVALID_CURSOR", "cursor is invalid.") from exc


def _encode_cursor(row: MemoryRow) -> str:
    payload = json.dumps(
        {"updated_at": row.updated_at.isoformat(), "memory_id": row.memory_id},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def list_memory_contract(
    session: Session,
    *,
    settings: Settings,
    device_scope_id: str,
    kind: str | None,
    status: str,
    cursor: str | None,
    limit: int,
) -> MemoryList:
    setting = ensure_setting(session, device_scope_id, settings)
    now = utcnow()
    cursor_key = _decode_cursor(cursor)
    stmt = select(MemoryRow).where(
        MemoryRow.device_id == device_scope_id,
        MemoryRow.kind.in_(LONG_TERM_KINDS),
        or_(MemoryRow.expires_at.is_(None), MemoryRow.expires_at > now),
        or_(MemoryRow.valid_from.is_(None), MemoryRow.valid_from <= now),
        or_(MemoryRow.valid_until.is_(None), MemoryRow.valid_until > now),
    )
    if kind:
        stmt = stmt.where(MemoryRow.kind == kind)
    if status:
        stmt = stmt.where(MemoryRow.status == status)
    if cursor_key is not None:
        cursor_time, cursor_id = cursor_key
        stmt = stmt.where(
            or_(
                MemoryRow.updated_at < cursor_time,
                and_(
                    MemoryRow.updated_at == cursor_time,
                    MemoryRow.memory_id < cursor_id,
                ),
            )
        )
    rows = list(
        session.scalars(
            stmt.order_by(MemoryRow.updated_at.desc(), MemoryRow.memory_id.desc()).limit(limit + 1)
        ).all()
    )
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = _encode_cursor(rows[-1]) if has_more and rows else None
    return MemoryList(
        consent=consent_from_setting(setting),
        items=[memory_from_row(row) for row in rows],
        next_cursor=next_cursor,
    )


def create_memory_contract(
    session: Session,
    *,
    settings: Settings,
    device_scope_id: str,
    session_id: str,
    payload: MemoryCreateRequest,
) -> tuple[Memory, bool]:
    lock_writable_scope(session, device_scope_id)
    setting = ensure_setting(session, device_scope_id, settings)
    if not category_allowed(setting, payload.kind):
        raise ApiError(
            403,
            "MEMORY_CONSENT_REQUIRED",
            "Memory category consent is required.",
            extra={"required_categories": [payload.kind]},
        )
    now = utcnow()
    max_expires = now + timedelta(days=_ttl_days(settings, payload.kind))
    valid_from = _normalize_utc(payload.valid_from)
    valid_until = _normalize_utc(payload.valid_until)
    if valid_until is not None and valid_until <= now:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "valid_until must be in the future.",
            field_errors=[
                {
                    "path": "/valid_until",
                    "code": "VALIDITY_ENDED",
                    "message": "valid_until must be later than the current UTC time.",
                }
            ],
        )
    if valid_from is not None and valid_until is not None and valid_until <= valid_from:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "valid_until must be later than valid_from.",
            field_errors=[
                {
                    "path": "/valid_until",
                    "code": "INVALID_VALIDITY_WINDOW",
                    "message": "valid_until must be later than valid_from.",
                }
            ],
        )
    expires_at_input = _normalize_utc(payload.expires_at)
    if expires_at_input is not None and expires_at_input <= now:
        raise ApiError(422, "VALIDATION_ERROR", "expires_at must be in the future.")
    if expires_at_input is not None and expires_at_input > max_expires:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "expires_at exceeds the category retention maximum.",
            field_errors=[
                {
                    "path": "/expires_at",
                    "code": "TTL_EXCEEDS_MAXIMUM",
                    "message": f"{payload.kind} may be retained for at most {_ttl_days(settings, payload.kind)} days.",
                }
            ],
        )
    expires_at = expires_at_input or max_expires
    content_hash = _compute_hash(payload)
    candidates = session.scalars(
        select(MemoryRow).where(
            MemoryRow.device_id == device_scope_id,
            MemoryRow.kind == payload.kind,
            MemoryRow.key == payload.key,
            MemoryRow.status.in_(("active", "paused")),
        )
    ).all()
    for row in candidates:
        metadata = row.metadata_json or {}
        if (
            metadata.get("namespace") == payload.namespace
            and metadata.get("scope_context") == payload.scope_context
            and metadata.get("content_hash") == content_hash
        ):
            return memory_from_row(row), False
    if (
        _active_long_term_count(session, device_id=device_scope_id, now=now)
        >= settings.max_memory_rows
    ):
        raise ApiError(429, "RATE_LIMITED", "Memory limit reached.", retryable=False)
    metadata = {
        "namespace": payload.namespace,
        "importance": payload.importance,
        "valid_from": valid_from.isoformat() if valid_from else None,
        "valid_until": valid_until.isoformat() if valid_until else None,
        "scope_context": payload.scope_context,
        "evidence_refs": payload.evidence_refs,
        "content_hash": content_hash,
        "revision": 1,
        "recall_count": 0,
        "policy_version": setting.policy_version,
        "source_created_at": now.isoformat(),
    }
    row = MemoryRow(
        memory_id=new_id("mem"),
        device_id=device_scope_id,
        session_id=session_id,
        trip_id=None,
        kind=payload.kind,
        key=payload.key,
        content=payload.summary,
        structured_json=payload.value,
        source="user_explicit",
        source_ref=None,
        confidence=1.0,
        consent=True,
        status="active",
        metadata_json=metadata,
        created_at=now,
        updated_at=now,
        expires_at=expires_at,
        valid_from=valid_from,
        valid_until=valid_until,
    )
    session.add(row)
    session.flush()
    _upsert_vector(session, row, now)
    return memory_from_row(row), True


def get_memory_contract(session: Session, device_scope_id: str, memory_id: str) -> MemoryRow:
    row = session.scalar(
        select(MemoryRow).where(
            MemoryRow.memory_id == memory_id,
            MemoryRow.device_id == device_scope_id,
            MemoryRow.kind.in_(LONG_TERM_KINDS),
        )
    )
    if row is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Memory was not found.")
    return row


def patch_memory_contract(
    session: Session,
    *,
    settings: Settings,
    device_scope_id: str,
    memory_id: str,
    if_match: str,
    payload: MemoryPatchRequest,
) -> Memory:
    lock_writable_scope(session, device_scope_id)
    row = get_memory_contract(session, device_scope_id, memory_id)
    setting = ensure_setting(session, device_scope_id, settings)
    now = utcnow()
    if row.expires_at is not None and row.expires_at <= now:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Memory was not found.")
    if not category_allowed(setting, row.kind):
        raise ApiError(
            403,
            "MEMORY_CONSENT_REQUIRED",
            "Memory consent must be granted before editing or reactivating this memory.",
            extra={"required_categories": [row.kind]},
        )
    metadata = dict(row.metadata_json or {})
    revision = max(int(metadata.get("revision") or 1), 1)
    expected = f'"mem-{revision}"'
    if if_match != expected:
        raise ApiError(
            412,
            "MEMORY_VERSION_CONFLICT",
            "Memory was updated by another request.",
            extra={
                "expected_revision": revision,
                "latest_revision": revision,
                "latest_etag": expected,
            },
        )
    fields = payload.model_dump(exclude_unset=True)
    if fields.get("status") == "active" and (row.status != "active" or not row.consent):
        if (
            _active_long_term_count(
                session,
                device_id=device_scope_id,
                now=now,
                exclude_memory_id=row.memory_id,
            )
            >= settings.max_memory_rows
        ):
            raise ApiError(429, "RATE_LIMITED", "Memory limit reached.", retryable=False)
    if "value" in fields and fields["value"] is not None:
        row.structured_json = fields["value"]
    if "summary" in fields and fields["summary"] is not None:
        row.content = fields["summary"]
    if "importance" in fields and fields["importance"] is not None:
        metadata["importance"] = fields["importance"]
    if "status" in fields and fields["status"] is not None:
        row.status = fields["status"]
    if "valid_from" in fields:
        normalized_valid_from = _normalize_utc(fields["valid_from"])
        row.valid_from = normalized_valid_from
        metadata["valid_from"] = (
            normalized_valid_from.isoformat() if normalized_valid_from else None
        )
    if "valid_until" in fields:
        normalized_valid_until = _normalize_utc(fields["valid_until"])
        row.valid_until = normalized_valid_until
        metadata["valid_until"] = (
            normalized_valid_until.isoformat() if normalized_valid_until else None
        )
    if "scope_context" in fields and fields["scope_context"] is not None:
        metadata["scope_context"] = fields["scope_context"]
    if "expires_at" in fields and fields["expires_at"] is not None:
        expires = _normalize_utc(fields["expires_at"])
        assert expires is not None
        max_expires = row.created_at + timedelta(days=_ttl_days(settings, row.kind))
        if expires <= now or expires > max_expires:
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                "expires_at must be in the future and within the category retention maximum.",
            )
        row.expires_at = expires
    if fields.get("status") == "active":
        row.consent = True
    elif fields.get("status") == "paused":
        row.consent = False
    valid_from = row.valid_from or _parse_iso(metadata.get("valid_from"))
    valid_until = row.valid_until or _parse_iso(metadata.get("valid_until"))
    if valid_until is not None and valid_until <= now:
        raise ApiError(422, "VALIDATION_ERROR", "valid_until must be in the future.")
    if valid_from and valid_until and valid_until <= valid_from:
        raise ApiError(422, "VALIDATION_ERROR", "valid_until must be later than valid_from.")
    value_for_hash = row.structured_json or {}
    namespace = metadata.get("namespace") or f"travel.{row.kind}"
    scope_context = metadata.get("scope_context") or {}
    metadata["content_hash"] = (
        f"sha256:{sha256_json({'kind': row.kind, 'namespace': namespace, 'key': row.key, 'scope_context': scope_context, 'value': value_for_hash})}"
    )
    metadata["revision"] = revision + 1
    metadata["policy_version"] = CANONICAL_POLICY_VERSION
    row.source = "user_edited"
    row.source_ref = memory_id
    row.updated_at = now
    row.metadata_json = metadata
    _upsert_vector(session, row, now)
    session.flush()
    return memory_from_row(row)


def delete_memory_contract(session: Session, *, device_scope_id: str, memory_id: str) -> bool:
    lock_writable_scope(session, device_scope_id)
    row = session.scalar(
        select(MemoryRow).where(
            MemoryRow.memory_id == memory_id,
            MemoryRow.device_id == device_scope_id,
            MemoryRow.kind.in_(LONG_TERM_KINDS),
        )
    )
    if row is None:
        return False
    redact_memory_idempotency(
        session,
        scope=device_scope_id,
        memory_ids=[memory_id],
    )
    session.execute(
        delete(MemoryRelation).where(
            or_(
                MemoryRelation.source_memory_id == memory_id,
                MemoryRelation.target_memory_id == memory_id,
            )
        )
    )
    session.execute(delete(MemoryVector).where(MemoryVector.memory_id == memory_id))
    session.delete(row)
    session.flush()
    return True


def clear_memory_contract(
    session: Session,
    *,
    device_scope_id: str,
    settings: Settings,
) -> tuple[int, list[str]]:
    lock_writable_scope(session, device_scope_id)
    ensure_setting(session, device_scope_id, settings)
    rows = list(
        session.scalars(
            select(MemoryRow).where(
                MemoryRow.device_id == device_scope_id,
            )
        ).all()
    )
    ids = [row.memory_id for row in rows]
    if ids:
        redact_memory_idempotency(
            session,
            scope=device_scope_id,
            memory_ids=ids,
        )
        session.execute(
            delete(MemoryRelation).where(
                or_(
                    MemoryRelation.source_memory_id.in_(ids),
                    MemoryRelation.target_memory_id.in_(ids),
                )
            )
        )
        session.execute(delete(MemoryVector).where(MemoryVector.memory_id.in_(ids)))
        session.execute(delete(MemoryRow).where(MemoryRow.memory_id.in_(ids)))
    session.flush()
    cleared_categories = list(
        dict.fromkeys(["working", *(row.kind for row in rows), *LONG_TERM_KINDS])
    )
    return len(ids), cleared_categories
