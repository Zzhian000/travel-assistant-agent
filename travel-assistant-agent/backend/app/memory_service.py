from __future__ import annotations

import math
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from .database import lock_writable_scope, utcnow
from .errors import ApiError
from .memory_tombstones import redact_memory_idempotency
from .orm import DeviceSetting, Memory, MemoryRelation, MemoryVector
from .schemas import (
    MemoryBulkPut,
    MemoryClearResponse,
    MemoryCreate,
    MemoryListResponse,
    MemoryResponse,
    MemorySearchHit,
    MemorySearchRequest,
    MemorySearchResponse,
    MemorySettingsResponse,
    MemoryUpdate,
)
from .security import new_id
from .textutil import cosine, hash_vector, term_frequencies

LONG_TERM_MEMORY_KINDS = ("episodic", "semantic", "preference", "profile")


def memory_to_dict(row: Memory) -> dict[str, Any]:
    return {
        "memory_id": row.memory_id,
        "device_id": row.device_id,
        "session_id": row.session_id,
        "trip_id": row.trip_id,
        "kind": row.kind,
        "key": row.key,
        "content": row.content,
        "structured": row.structured_json,
        "source": row.source,
        "source_ref": row.source_ref,
        "confidence": row.confidence,
        "consent": row.consent,
        "status": row.status,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "last_used_at": row.last_used_at,
        "expires_at": row.expires_at,
        "metadata": row.metadata_json,
    }


def get_device_setting(session: Session, device_id: str, default_enabled: bool) -> DeviceSetting:
    row = session.get(DeviceSetting, device_id)
    if row is None:
        now = utcnow()
        categories = {
            "episodic": bool(default_enabled),
            "semantic": bool(default_enabled),
            "preference": bool(default_enabled),
        }
        row = DeviceSetting(
            device_id=device_id,
            memory_enabled=False,
            consent_status="granted" if default_enabled else "not_asked",
            consent_version=1 if default_enabled else 0,
            policy_version="memory-policy-v1",
            consent_categories_json=categories,
            updated_at=now,
            consent_updated_at=now,
        )
        session.add(row)
        session.flush()
    return row


def category_allowed(setting: DeviceSetting, kind: str) -> bool:
    mapped = "preference" if kind == "profile" else kind
    if mapped not in {"episodic", "semantic", "preference"}:
        return True
    categories = setting.consent_categories_json or {}
    return setting.consent_status == "granted" and bool(categories.get(mapped, False))


def long_term_consent_granted(setting: DeviceSetting) -> bool:
    return (
        setting.consent_status == "granted"
        and setting.memory_enabled is True
        and any(bool(value) for value in (setting.consent_categories_json or {}).values())
    )


def _active_long_term_count(
    session: Session,
    *,
    device_id: str,
    now: datetime,
    exclude_memory_id: str | None = None,
) -> int:
    setting = session.get(DeviceSetting, device_id)
    if setting is None:
        return 0
    allowed_kinds = [kind for kind in LONG_TERM_MEMORY_KINDS if category_allowed(setting, kind)]
    if not allowed_kinds:
        return 0
    stmt = (
        select(func.count())
        .select_from(Memory)
        .where(
            Memory.device_id == device_id,
            Memory.kind.in_(allowed_kinds),
            Memory.status == "active",
            Memory.consent.is_(True),
            or_(Memory.expires_at.is_(None), Memory.expires_at > now),
            or_(Memory.valid_from.is_(None), Memory.valid_from <= now),
            or_(Memory.valid_until.is_(None), Memory.valid_until > now),
        )
    )
    if exclude_memory_id:
        stmt = stmt.where(Memory.memory_id != exclude_memory_id)
    return int(session.scalar(stmt) or 0)


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            return None
    return None


def _scope_matches(
    stored: dict[str, Any], requested: dict[str, Any], query: str | None = None
) -> bool:
    """A scoped memory is recallable only in a matching explicit context."""

    stored = stored or {}
    requested = requested or {}
    if not stored:
        return True
    query_folded = (query or "").strip().lower()
    for key, value in stored.items():
        values = (
            [str(item) for item in value] if isinstance(value, (list, tuple, set)) else [str(value)]
        )
        if key in requested:
            if str(requested[key]) not in values and str(requested[key]).strip().lower() not in {
                item.strip().lower() for item in values
            }:
                return False
            continue
        # Compatibility path: a query that names the scoped city/profile value
        # supplies the missing context without exposing unrelated memories.
        if query_folded and any(item.strip().lower() in query_folded for item in values):
            continue
        return False
    return True


def memory_recallable(
    row: Memory,
    *,
    now: datetime,
    scope_context: dict[str, Any] | None = None,
    query: str | None = None,
) -> bool:
    metadata = row.metadata_json or {}
    if row.consent is not True or row.status not in {"active", "candidate"}:
        return False
    if row.expires_at is not None and row.expires_at <= now:
        return False
    valid_from = _parse_datetime(metadata.get("valid_from"))
    valid_until = _parse_datetime(metadata.get("valid_until"))
    if valid_from is not None and valid_from > now:
        return False
    if valid_until is not None and valid_until <= now:
        return False
    return _scope_matches(
        dict(metadata.get("scope_context") or {}), scope_context or {}, query=query
    )


def _upsert_vector(session: Session, row: Memory, now: datetime) -> None:
    text = f"{row.key} {row.content}"
    if row.structured_json:
        import json

        text += " " + json.dumps(row.structured_json, ensure_ascii=False, sort_keys=True)
    vector = session.get(MemoryVector, row.memory_id)
    if vector is None:
        vector = MemoryVector(memory_id=row.memory_id, updated_at=now)
        session.add(vector)
    vector.terms_json = term_frequencies(text)
    vector.vector_json = hash_vector(text)
    vector.updated_at = now


def create_memory_in_session(
    session: Session,
    *,
    device_id: str,
    session_id: str | None,
    payload: MemoryCreate,
    max_rows: int | None = None,
    memory_enabled: bool | None = None,
) -> Memory:
    lock_writable_scope(session, device_id)
    now = utcnow()
    if (
        payload.kind in LONG_TERM_MEMORY_KINDS
        and max_rows is not None
        and _active_long_term_count(session, device_id=device_id, now=now) >= max_rows
    ):
        raise ApiError(429, "memory_limit_reached", "The device memory limit has been reached.")
    if payload.memory_id and session.get(Memory, payload.memory_id) is not None:
        raise ApiError(409, "memory_exists", "A memory with this memory_id already exists.")
    if payload.kind != "working" and memory_enabled is False:
        raise ApiError(
            403,
            "MEMORY_CONSENT_REQUIRED",
            "Long-term memory is disabled until the user grants category consent.",
            extra={"required_categories": [payload.kind]},
        )
    if payload.expires_at and payload.expires_at <= now:
        raise ApiError(422, "memory_already_expired", "expires_at must be in the future.")
    row = Memory(
        memory_id=payload.memory_id or new_id("mem"),
        device_id=device_id,
        session_id=session_id,
        trip_id=payload.trip_id,
        kind=payload.kind,
        key=payload.key,
        content=payload.content,
        structured_json=payload.structured,
        source=payload.source,
        source_ref=payload.source_ref,
        confidence=payload.confidence,
        consent=payload.consent and (memory_enabled is not False),
        status=payload.status,
        metadata_json=payload.metadata,
        created_at=now,
        updated_at=now,
        expires_at=payload.expires_at,
    )
    session.add(row)
    session.flush()
    _upsert_vector(session, row, now)
    return row


def _get_owned(session: Session, memory_id: str, device_id: str) -> Memory:
    row = session.scalar(
        select(Memory).where(Memory.memory_id == memory_id, Memory.device_id == device_id)
    )
    if row is None:
        raise ApiError(404, "not_found", "Memory was not found.")
    return row


def _update_vector(session: Session, row: Memory, now: datetime) -> None:
    _upsert_vector(session, row, now)


def list_memories(
    session: Session,
    *,
    device_id: str,
    kind: str | None,
    status: str | None,
    trip_id: str | None,
    memory_enabled: bool,
) -> MemoryListResponse:
    now = utcnow()
    stmt = select(Memory).where(
        Memory.device_id == device_id,
        or_(Memory.expires_at.is_(None), Memory.expires_at > now),
    )
    if kind:
        stmt = stmt.where(Memory.kind == kind)
    if status:
        stmt = stmt.where(Memory.status == status)
    if trip_id:
        stmt = stmt.where(Memory.trip_id == trip_id)
    rows = list(session.scalars(stmt.order_by(Memory.updated_at.desc())).all())
    return MemoryListResponse(
        items=[MemoryResponse(**memory_to_dict(row)) for row in rows],
        total=len(rows),
        memory_enabled=memory_enabled,
    )


def create_memory(
    session: Session,
    *,
    device_id: str,
    session_id: str,
    payload: MemoryCreate,
    max_rows: int,
    memory_enabled: bool,
) -> MemoryResponse:
    setting = get_device_setting(session, device_id, default_enabled=False)
    if not long_term_consent_granted(setting) or not category_allowed(setting, payload.kind):
        raise ApiError(
            403,
            "MEMORY_CONSENT_REQUIRED",
            "Memory category consent is required.",
            extra={"required_categories": [payload.kind]},
        )
    row = create_memory_in_session(
        session,
        device_id=device_id,
        session_id=session_id,
        payload=payload,
        max_rows=max_rows,
        memory_enabled=memory_enabled,
    )
    session.commit()
    return MemoryResponse(**memory_to_dict(row))


def get_memory(session: Session, *, device_id: str, memory_id: str) -> MemoryResponse:
    return MemoryResponse(**memory_to_dict(_get_owned(session, memory_id, device_id)))


def update_memory(
    session: Session,
    *,
    device_id: str,
    memory_id: str,
    payload: MemoryUpdate,
    commit: bool = True,
    max_rows: int | None = None,
) -> MemoryResponse:
    lock_writable_scope(session, device_id)
    row = _get_owned(session, memory_id, device_id)
    setting = get_device_setting(session, device_id, default_enabled=False)
    if row.kind in {"episodic", "semantic", "preference", "profile"} and not category_allowed(
        setting, row.kind
    ):
        raise ApiError(
            403,
            "MEMORY_CONSENT_REQUIRED",
            "Memory consent must be granted before editing or reactivating this memory.",
            extra={"required_categories": [row.kind]},
        )
    fields = payload.model_dump(exclude_unset=True)
    now = utcnow()
    if (
        max_rows is not None
        and row.kind in LONG_TERM_MEMORY_KINDS
        and fields.get("status") == "active"
        and (row.status != "active" or not row.consent)
        and _active_long_term_count(
            session,
            device_id=device_id,
            now=now,
            exclude_memory_id=row.memory_id,
        )
        >= max_rows
    ):
        raise ApiError(429, "memory_limit_reached", "The device memory limit has been reached.")
    mapping = {
        "key": "key",
        "content": "content",
        "structured": "structured_json",
        "source": "source",
        "source_ref": "source_ref",
        "confidence": "confidence",
        "consent": "consent",
        "status": "status",
        "metadata": "metadata_json",
        "expires_at": "expires_at",
    }
    for key, value in fields.items():
        attname = mapping.get(key)
        if attname:
            setattr(row, attname, value)
    if row.kind in {"episodic", "semantic", "preference", "profile"}:
        row.consent = bool(row.consent) and category_allowed(setting, row.kind)
    if payload.expires_at is not None and payload.expires_at <= now:
        raise ApiError(422, "memory_already_expired", "expires_at must be in the future.")
    row.updated_at = now
    _update_vector(session, row, now)
    if commit:
        session.commit()
    return MemoryResponse(**memory_to_dict(row))


def bulk_put_memories(
    session: Session,
    *,
    device_id: str,
    session_id: str,
    payload: MemoryBulkPut,
    max_rows: int,
    memory_enabled: bool,
) -> MemoryListResponse:
    lock_writable_scope(session, device_id)
    setting = get_device_setting(session, device_id, default_enabled=False)
    if not long_term_consent_granted(setting):
        raise ApiError(
            403,
            "MEMORY_CONSENT_REQUIRED",
            "Explicit category consent is required before writing long-term memories.",
        )
    # Validate the complete batch before replace/clear/write so a later denied
    # category can never leave earlier rows committed.
    for item in payload.items:
        if item.kind not in {"episodic", "semantic", "preference", "profile"}:
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                "Only long-term memory kinds are accepted by this compatibility endpoint.",
            )
        if not category_allowed(setting, item.kind):
            raise ApiError(
                403,
                "MEMORY_CONSENT_REQUIRED",
                "Memory category consent is required.",
                extra={"required_categories": [item.kind]},
            )
        if item.expires_at is not None and item.expires_at.replace(tzinfo=None) <= utcnow():
            raise ApiError(422, "VALIDATION_ERROR", "expires_at must be in the future.")
    if payload.replace_existing:
        clear_memories_in_session(
            session,
            device_id=device_id,
            kinds=None,
            session_id=None,
            trip_id=None,
            include_working=True,
        )
    for item in payload.items:
        existing = session.scalar(
            select(Memory).where(
                Memory.device_id == device_id,
                Memory.kind == item.kind,
                Memory.key == item.key,
                Memory.status != "disabled",
            )
        )
        if existing:
            redact_memory_idempotency(
                session,
                scope=device_id,
                memory_ids=[existing.memory_id],
            )
            update_memory(
                session,
                device_id=device_id,
                memory_id=existing.memory_id,
                payload=MemoryUpdate(
                    content=item.content,
                    structured=item.structured,
                    source=item.source,
                    source_ref=item.source_ref,
                    confidence=item.confidence,
                    consent=item.consent,
                    status=item.status,
                    metadata=item.metadata,
                    expires_at=item.expires_at,
                ),
                commit=False,
                max_rows=max_rows,
            )
        else:
            create_memory_in_session(
                session,
                device_id=device_id,
                session_id=session_id,
                payload=item,
                max_rows=max_rows,
                memory_enabled=memory_enabled,
            )
    session.commit()
    return list_memories(
        session,
        device_id=device_id,
        kind=None,
        status=None,
        trip_id=None,
        memory_enabled=memory_enabled,
    )


def delete_memory(session: Session, *, device_id: str, memory_id: str) -> dict[str, Any]:
    row = _get_owned(session, memory_id, device_id)
    redact_memory_idempotency(session, scope=device_id, memory_ids=[memory_id])
    relation_count = (
        session.execute(
            delete(MemoryRelation).where(
                or_(
                    MemoryRelation.source_memory_id == memory_id,
                    MemoryRelation.target_memory_id == memory_id,
                )
            )
        ).rowcount
        or 0
    )
    vector_count = (
        session.execute(delete(MemoryVector).where(MemoryVector.memory_id == memory_id)).rowcount
        or 0
    )
    session.delete(row)
    session.commit()
    return {
        "memory_id": memory_id,
        "deleted": True,
        "relations_deleted": relation_count,
        "vectors_deleted": vector_count,
    }


def clear_memories_in_session(
    session: Session,
    *,
    device_id: str,
    kinds: list[str] | None,
    session_id: str | None,
    trip_id: str | None,
    include_working: bool,
) -> MemoryClearResponse:
    lock_writable_scope(session, device_id)
    stmt = select(Memory).where(Memory.device_id == device_id)
    if kinds:
        stmt = stmt.where(Memory.kind.in_(kinds))
    if session_id:
        stmt = stmt.where(Memory.session_id == session_id)
    if trip_id:
        stmt = stmt.where(Memory.trip_id == trip_id)
    if not include_working:
        stmt = stmt.where(Memory.kind != "working")
    rows = list(session.scalars(stmt).all())
    ids = [row.memory_id for row in rows]
    relation_count = 0
    vector_count = 0
    if ids:
        redact_memory_idempotency(session, scope=device_id, memory_ids=ids)
        relation_count = (
            session.execute(
                delete(MemoryRelation).where(
                    or_(
                        MemoryRelation.source_memory_id.in_(ids),
                        MemoryRelation.target_memory_id.in_(ids),
                    )
                )
            ).rowcount
            or 0
        )
        vector_count = (
            session.execute(delete(MemoryVector).where(MemoryVector.memory_id.in_(ids))).rowcount
            or 0
        )
        session.execute(delete(Memory).where(Memory.memory_id.in_(ids)))
    return MemoryClearResponse(
        cleared=len(ids),
        vectors_deleted=vector_count,
        relations_deleted=relation_count,
        scope={
            "kinds": kinds or "all",
            "session_id": session_id,
            "trip_id": trip_id,
            "include_working": include_working,
        },
    )


def clear_memories(
    session: Session,
    *,
    device_id: str,
    kinds: list[str] | None,
    session_id: str | None,
    trip_id: str | None,
    include_working: bool,
) -> MemoryClearResponse:
    result = clear_memories_in_session(
        session,
        device_id=device_id,
        kinds=kinds,
        session_id=session_id,
        trip_id=trip_id,
        include_working=include_working,
    )
    session.commit()
    return result


def get_memory_settings(
    session: Session, *, device_id: str, default_enabled: bool
) -> MemorySettingsResponse:
    lock_writable_scope(session, device_id)
    setting = get_device_setting(session, device_id, default_enabled)
    session.commit()
    return MemorySettingsResponse(
        device_id=setting.device_id,
        memory_enabled=setting.memory_enabled,
        updated_at=setting.updated_at,
    )


def update_memory_settings(
    session: Session, *, device_id: str, default_enabled: bool, enabled: bool
) -> MemorySettingsResponse:
    lock_writable_scope(session, device_id)
    setting = get_device_setting(session, device_id, default_enabled)
    if enabled and not long_term_consent_granted(setting):
        raise ApiError(
            403,
            "MEMORY_CONSENT_REQUIRED",
            "Use PUT /api/v1/memories/consent to explicitly grant category consent.",
        )
    if not enabled and long_term_consent_granted(setting):
        setting.memory_enabled = False
        setting.consent_status = "revoked"
        setting.consent_categories_json = {
            "episodic": False,
            "semantic": False,
            "preference": False,
        }
        setting.consent_version += 1
        now = utcnow()
        revoked_rows = list(
            session.scalars(
                select(Memory).where(
                    Memory.device_id == device_id,
                    Memory.kind.in_(("episodic", "semantic", "preference", "profile")),
                )
            ).all()
        )
        redact_memory_idempotency(
            session,
            scope=device_id,
            memory_ids=[row.memory_id for row in revoked_rows],
        )
        for row in revoked_rows:
            row.consent = False
            if row.status == "active":
                row.status = "paused"
            row.updated_at = now
            _upsert_vector(session, row, now)
    setting.updated_at = utcnow()
    setting.consent_updated_at = setting.updated_at
    session.commit()
    return MemorySettingsResponse(
        device_id=setting.device_id,
        memory_enabled=setting.memory_enabled,
        updated_at=setting.updated_at,
    )


def search_memories(
    session: Session,
    *,
    device_id: str,
    payload: MemorySearchRequest,
    memory_enabled: bool,
) -> MemorySearchResponse:
    setting = get_device_setting(session, device_id, default_enabled=False)
    if not long_term_consent_granted(setting):
        return MemorySearchResponse(
            query=payload.query, provider="local_hash", items=[], total_searched=0
        )
    now = utcnow()
    stmt = select(Memory).where(
        Memory.device_id == device_id,
        Memory.consent.is_(True),
        or_(Memory.expires_at.is_(None), Memory.expires_at > now),
    )
    requested_kinds = payload.kinds or ["episodic", "semantic", "preference", "profile"]
    allowed_kinds = [kind for kind in requested_kinds if category_allowed(setting, kind)]
    if not allowed_kinds:
        return MemorySearchResponse(
            query=payload.query, provider="local_hash", items=[], total_searched=0
        )
    stmt = stmt.where(Memory.kind.in_(allowed_kinds))
    allowed_statuses = ["active"]
    if payload.include_candidates:
        allowed_statuses.append("candidate")
    stmt = stmt.where(
        Memory.status.in_(allowed_statuses), Memory.confidence >= payload.min_confidence
    )
    requested_scope = dict(getattr(payload, "scope_context", {}) or {})
    rows = [
        row
        for row in session.scalars(stmt).all()
        if memory_recallable(row, now=now, scope_context=requested_scope, query=payload.query)
        and category_allowed(setting, row.kind)
    ]
    if not rows:
        return MemorySearchResponse(
            query=payload.query, provider="local_hash", items=[], total_searched=0
        )

    query_terms = term_frequencies(payload.query)
    query_vector = hash_vector(payload.query)
    doc_vectors = {row.memory_id: session.get(MemoryVector, row.memory_id) for row in rows}
    valid_vectors = [vec.terms_json for vec in doc_vectors.values() if vec is not None]
    corpus_size = max(len(rows), 1)
    avg_len = (
        sum(len(terms) for terms in valid_vectors) / max(len(valid_vectors), 1)
        if valid_vectors
        else 1.0
    )
    df: Counter[str] = Counter()
    for terms in valid_vectors:
        for term in set(terms):
            df[term] += 1

    k1 = 1.5
    b = 0.75
    scored: list[tuple[float, Memory, list[str]]] = []
    for row in rows:
        vector = doc_vectors[row.memory_id]
        terms = vector.terms_json if vector else term_frequencies(f"{row.key} {row.content}")
        counts = Counter(terms)
        lexical = 0.0
        matched: list[str] = []
        for term in set(query_terms):
            tf = counts.get(term, 0)
            if tf == 0:
                continue
            matched.append(term)
            idf = math.log(1 + (corpus_size - df[term] + 0.5) / (df[term] + 0.5))
            denom = tf + k1 * (1 - b + b * len(terms) / max(avg_len, 1.0))
            lexical += idf * (tf * (k1 + 1) / denom)
        semantic = cosine(query_vector, vector.vector_json if vector else {})
        recency = 0.0
        age_days = max((now - row.updated_at).total_seconds() / 86400, 0)
        recency = 1.0 / (1.0 + age_days / 30.0)
        score = 0.68 * lexical + 0.22 * semantic + 0.05 * recency + 0.05 * row.confidence
        if score > 0.0:
            scored.append((score, row, matched[:12]))
    scored.sort(key=lambda item: (-item[0], item[1].memory_id))
    selected = scored[: payload.top_k]
    used_at = utcnow()
    for _, row, _ in selected:
        row.last_used_at = used_at
        metadata = dict(row.metadata_json or {})
        metadata["recall_count"] = int(metadata.get("recall_count") or 0) + 1
        row.metadata_json = metadata
    session.commit()
    max_score = max((item[0] for item in selected), default=1.0) or 1.0
    return MemorySearchResponse(
        query=payload.query,
        provider="local_hash",
        items=[
            MemorySearchHit(
                memory=MemoryResponse(**memory_to_dict(row)),
                score=round(score / max_score, 6),
                matched_terms=matched,
            )
            for score, row, matched in selected
        ],
        total_searched=len(rows),
    )


def retrieve_context_memories(
    session: Session,
    *,
    device_id: str,
    query: str,
    default_enabled: bool,
    scope_context: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    setting = get_device_setting(session, device_id, default_enabled)
    if not long_term_consent_granted(setting):
        return []
    enabled_kinds = [
        kind
        for kind in ["episodic", "semantic", "preference", "profile"]
        if category_allowed(setting, kind)
    ]
    if not enabled_kinds:
        return []
    payload = MemorySearchRequest(
        query=query,
        top_k=8,
        kinds=enabled_kinds,
        min_confidence=0.5,
        scope_context=scope_context or {},
    )
    result = search_memories(
        session,
        device_id=device_id,
        payload=payload,
        memory_enabled=setting.memory_enabled,
    )
    return [hit.model_dump(mode="json") for hit in result.items]


def write_episodic_memory(
    session: Session,
    *,
    device_id: str,
    session_id: str,
    trip_id: str,
    version: int,
    summary: str,
    source_ref: str,
    default_enabled: bool,
    retention_days: int = 180,
    source: str = "confirmed_trip",
    max_rows: int | None = None,
) -> Memory | None:
    lock_writable_scope(session, device_id)
    setting = get_device_setting(session, device_id, default_enabled)
    if not category_allowed(setting, "episodic"):
        return None
    now = utcnow()
    expires_at = now + timedelta(days=max(1, retention_days))
    key = f"episode_{trip_id}_v{version}"
    legacy_key = f"trip:{trip_id}:v{version}"
    payload = MemoryCreate(
        kind="episodic",
        key=key,
        content=summary,
        structured={"trip_id": trip_id, "version": version, "summary": summary},
        source=source,
        source_ref=source_ref,
        confidence=1.0,
        consent=True,
        status="active",
        trip_id=trip_id,
        metadata={
            "namespace": "travel.episodic",
            "importance": 0.8,
            "valid_from": now.isoformat(),
            "valid_until": expires_at.isoformat(),
            "scope_context": {},
            "evidence_refs": [source_ref],
            "revision": 1,
            "recall_count": 0,
            "policy_version": setting.policy_version,
            "source_created_at": now.isoformat(),
        },
        expires_at=expires_at,
    )
    existing = session.scalar(
        select(Memory).where(
            Memory.device_id == device_id,
            Memory.kind == "episodic",
            Memory.key.in_((key, legacy_key)),
        )
    )
    if existing:
        if (
            max_rows is not None
            and (existing.status != "active" or not existing.consent)
            and _active_long_term_count(
                session,
                device_id=device_id,
                now=now,
                exclude_memory_id=existing.memory_id,
            )
            >= max_rows
        ):
            return None
        redact_memory_idempotency(
            session,
            scope=device_id,
            memory_ids=[existing.memory_id],
        )
        existing.key = key
        existing.content = summary
        existing.structured_json = payload.structured
        existing.source = payload.source
        existing.source_ref = source_ref
        existing.confidence = 1.0
        existing.consent = True
        existing.status = "active"
        existing.metadata_json = dict(payload.metadata or {})
        existing.updated_at = now
        existing.expires_at = payload.expires_at
        _upsert_vector(session, existing, existing.updated_at)
        return existing
    if (
        max_rows is not None
        and _active_long_term_count(session, device_id=device_id, now=now) >= max_rows
    ):
        return None
    return create_memory_in_session(
        session,
        device_id=device_id,
        session_id=session_id,
        payload=payload,
        memory_enabled=True,
        max_rows=max_rows,
    )


def write_preference_memory(
    session: Session,
    *,
    device_id: str,
    session_id: str,
    task_id: str,
    brief: dict[str, Any],
    default_enabled: bool,
    retention_days: int = 365,
    max_rows: int | None = None,
) -> Memory | None:
    """Persist stable preferences inferred from a trip brief for later trips."""

    lock_writable_scope(session, device_id)
    setting = get_device_setting(session, device_id, default_enabled)
    if not category_allowed(setting, "preference"):
        return None

    list_fields = (
        "preferences",
        "avoid",
        "dietary",
        "accessibility",
        "hard_constraints",
        "transport_modes",
    )
    incoming: dict[str, Any] = {}
    for field in list_fields:
        raw_values = brief.get(field) or []
        if isinstance(raw_values, str):
            raw_values = [raw_values]
        cleaned = list(dict.fromkeys(str(item).strip() for item in raw_values if str(item).strip()))
        if cleaned:
            incoming[field] = cleaned

    raw_pace = str(brief.get("pace") or "").strip()
    pace = {
        "relaxed": "relaxed",
        "slow": "relaxed",
        "松弛": "relaxed",
        "很松弛": "relaxed",
        "balanced": "balanced",
        "moderate": "balanced",
        "适中": "balanced",
        "intensive": "fast",
        "fast": "fast",
        "紧凑": "fast",
    }.get(raw_pace.lower(), raw_pace)
    if pace in {"relaxed", "balanced", "fast"}:
        incoming["pace"] = pace

    accommodation = str(brief.get("accommodation") or "").strip()[:120]
    if accommodation and any(
        token in accommodation
        for token in ("经济", "青旅", "民宿", "市中心", "地铁", "安静", "干净", "舒适", "交通便利")
    ):
        incoming["accommodation"] = accommodation

    if not incoming:
        return None

    key = "travel_preferences"
    now = utcnow()
    expires_at = now + timedelta(days=max(1, retention_days))
    existing = session.scalar(
        select(Memory).where(
            Memory.device_id == device_id,
            Memory.kind == "preference",
            Memory.key == key,
        )
    )
    merged: dict[str, Any] = dict(existing.structured_json or {}) if existing else {}
    for field, value in incoming.items():
        if isinstance(value, list):
            previous = merged.get(field)
            previous_list = previous if isinstance(previous, list) else []
            merged[field] = list(dict.fromkeys([*previous_list, *value]))
        else:
            merged[field] = value

    content_parts: list[str] = []
    preferences = merged.get("preferences") or []
    if preferences:
        content_parts.append(f"旅行偏好：{'、'.join(str(item) for item in preferences)}")
    if merged.get("pace"):
        content_parts.append(
            "节奏偏好："
            + {"relaxed": "松弛", "balanced": "适中", "fast": "紧凑"}.get(
                str(merged["pace"]), str(merged["pace"])
            )
        )
    if merged.get("transport_modes"):
        content_parts.append(
            f"交通偏好：{'、'.join(str(item) for item in merged['transport_modes'])}"
        )
    if merged.get("accommodation"):
        content_parts.append(f"住宿偏好：{merged['accommodation']}")
    if merged.get("avoid"):
        content_parts.append(f"尽量避免：{'、'.join(str(item) for item in merged['avoid'])}")
    if merged.get("dietary"):
        content_parts.append(f"饮食要求：{'、'.join(str(item) for item in merged['dietary'])}")
    if merged.get("accessibility"):
        content_parts.append(
            f"无障碍要求：{'、'.join(str(item) for item in merged['accessibility'])}"
        )
    content = "；".join(content_parts) + "。后续规划默认沿用，除非用户在本次对话中明确更改。"

    payload = MemoryCreate(
        kind="preference",
        key=key,
        content=content[:8000],
        structured=merged,
        source="auto_learned_from_trip",
        source_ref=f"task:{task_id}:preferences",
        confidence=0.92,
        consent=True,
        status="active",
        metadata={
            "namespace": "travel.preferences",
            "importance": 0.9,
            "valid_from": now.isoformat(),
            "valid_until": expires_at.isoformat(),
            "scope_context": {},
            "evidence_refs": [f"task:{task_id}:brief"],
            "revision": int((existing.metadata_json or {}).get("revision", 1)) + 1
            if existing
            else 1,
            "recall_count": int((existing.metadata_json or {}).get("recall_count", 0))
            if existing
            else 0,
            "policy_version": setting.policy_version,
            "source_created_at": (existing.metadata_json or {}).get(
                "source_created_at", now.isoformat()
            )
            if existing
            else now.isoformat(),
        },
        expires_at=expires_at,
    )

    if existing:
        if (
            max_rows is not None
            and (existing.status != "active" or not existing.consent)
            and _active_long_term_count(
                session,
                device_id=device_id,
                now=now,
                exclude_memory_id=existing.memory_id,
            )
            >= max_rows
        ):
            return None
        redact_memory_idempotency(
            session,
            scope=device_id,
            memory_ids=[existing.memory_id],
        )
        existing.content = payload.content
        existing.structured_json = payload.structured
        existing.source = payload.source
        existing.source_ref = payload.source_ref
        existing.confidence = payload.confidence
        existing.consent = True
        existing.status = "active"
        existing.metadata_json = dict(payload.metadata)
        existing.expires_at = payload.expires_at
        existing.updated_at = now
        _upsert_vector(session, existing, existing.updated_at)
        return existing

    if (
        max_rows is not None
        and _active_long_term_count(session, device_id=device_id, now=now) >= max_rows
    ):
        return None
    return create_memory_in_session(
        session,
        device_id=device_id,
        session_id=session_id,
        payload=payload,
        memory_enabled=True,
        max_rows=max_rows,
    )
