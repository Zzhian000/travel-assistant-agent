from __future__ import annotations

import math
import re
import time
from collections import Counter
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from .config import Settings
from .contract_schemas import (
    RagDocumentVersionRef,
    RagIngestDocument,
    RagIngestionAccepted,
    RagIngestionStatus,
    RagIngestRequest,
    RagRetireReceipt,
    RagRetireRequest,
    RagSearchRequest,
    RagSearchResponse,
    RetrievedChunk,
)
from .database import utcnow
from .errors import ApiError
from .orm import RagChunk, RagDocument, RagIngestion, ToolCache
from .providers import RAGFlowCleanupError, RAGFlowClient
from .rag_service import _chunk_ids, _normalize_city_codes, _split_chunks
from .security import new_id
from .textutil import sha256_text, term_frequencies

TIME_SENSITIVE_TOPIC_RE = re.compile(
    r"(天气|下雨|降雨|下雪|降雪|雨夹雪|有雨|阵雨|暴雨|雷阵雨|气温|温度|体感|台风|雾霾|"
    r"空气(?:质量|污染)|紫外线|防晒|刮风|大风|风力|风速|湿度|日出|日落|热吗|冷吗|"
    r"穿什么|穿短袖|短袖|穿外套|带伞|雨伞|"
    r"买票|购票|订票|抢票|退票|票务|门票价?|票价|价格|多少钱|收费|费用|余票|库存|"
    r"售罄|约满|预约|预订|开放(?:吗|么|了|中|状态|情况|时间|安排)|营业(?:吗|么|中|状态|时间)|"
    r"闭馆|闭园|开馆|开门|关门|停业|检修|维护|临时闭|暂停开放|封路|封山|封园|"
    r"限行|限流|管制|拥堵|堵车|路况|排队|人流|游客量|拥挤|停运|停航|停飞|晚点|延误|"
    r"取消(?:了|吗|状态)?|延期|"
    r"\b(?:weather|rain(?:fall|ing)?|snow(?:fall|ing)?|sleet|precipitation|temperature|"
    r"humidity|windy|typhoon|storm|forecast|sunrise|sunset|umbrella|sunscreen|"
    r"short\s+sleeves?|t-shirt|jacket|coat|tickets?|prices?|cost|admission|sold\s+out|"
    r"opening\s+hours?|closing\s+hours?|maintenance|outage|out\s+of\s+service|"
    r"traffic|crowded|delayed|delay|running|cancell?ed|postponed|"
    r"(?:is|are|will|does|do)\b[^?.!]{0,40}\b(?:open|closed)(?![-a-z]))\b)",
    re.I,
)
TIME_SENSITIVE_TIME_RE = re.compile(
    r"(现在|目前|当前|今天|今日|明天|明日|后天|今晚|明晚|明早|本周|这周|周末|"
    r"下周|下个月|下月|未来几天|未来|即将|实时|此刻|眼下|稍后|马上|"
    r"\b(?:now|currently|current|today|tonight|tomorrow|this\s+week|weekend|"
    r"this\s+weekend|next\s+week|upcoming|soon|later|live|real[-\s]?time)\b)",
    re.I,
)
TIME_SENSITIVE_UNCERTAINTY_RE = re.compile(
    r"(不确定|未知|不知道|待确认|会不会|是否会|是否能|能否|是否(?:需要|开放|营业|关闭|"
    r"停运|有票|售罄)|还有(?:票|位置|库存)?吗|要不(?:要|需要)|需要(?:买票|预约|预订)|"
    r"\b(?:not\s+sure|unsure|uncertain|maybe|possibly|might|could\s+be|whether)\b)",
    re.I,
)


def is_time_sensitive_query(query: str) -> bool:
    """Classify factual time-sensitive intent conservatively (fail closed)."""

    text = str(query or "")
    return bool(
        TIME_SENSITIVE_TOPIC_RE.search(text)
        or TIME_SENSITIVE_TIME_RE.search(text)
        or TIME_SENSITIVE_UNCERTAINTY_RE.search(text)
    )


def _now_naive() -> datetime:
    return utcnow()


def invalidate_rag_cache(session: Session) -> int:
    """Invalidate every planning/search cache entry in the publishing transaction."""

    return session.execute(delete(ToolCache).where(ToolCache.provider.like("rag:%"))).rowcount or 0


def rag_document_eligibility_conditions(settings: Settings, now: datetime) -> list[Any]:
    """SQL predicates matching the current searchable, approved RAG index."""

    source_condition = (
        RagDocument.source_class == "seed_demo"
        if settings.app_mode == "demo"
        else RagDocument.source_class != "seed_demo"
    )
    return [
        RagDocument.owner_key == "__global__",
        RagDocument.review_status == "approved",
        source_condition,
        or_(RagDocument.retired_at.is_(None), RagDocument.retired_at > now),
        or_(RagDocument.valid_from.is_(None), RagDocument.valid_from <= now),
        or_(RagDocument.valid_until.is_(None), RagDocument.valid_until > now),
    ]


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            return parsed.astimezone(UTC).replace(tzinfo=None) if parsed.tzinfo else parsed
        except ValueError:
            return None
    return None


def _to_naive_utc(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value


def _chunk_row_content(doc: RagDocument, chunk: RagChunk) -> str:
    return chunk.content


def _freshness(doc: RagDocument, as_of: datetime) -> str:
    if doc.review_status == "retired" and (doc.retired_at is None or doc.retired_at <= as_of):
        return "expired"
    if doc.valid_until and doc.valid_until <= as_of:
        return "expired"
    # Controlled RAG documents are static references. Provider self-reported
    # "live" labels are never trusted; time-sensitive facts need a live tool.
    return "static_reference"


def _document_eligible(
    doc: RagDocument, payload: RagSearchRequest, settings: Settings, now: datetime
) -> bool:
    if doc.review_status != "approved":
        return False
    if doc.retired_at is not None and doc.retired_at <= now:
        return False
    as_of = payload.filters.as_of_date
    effective_now = now
    if as_of is not None:
        effective_now = datetime.combine(as_of, datetime.min.time())
    if settings.app_mode == "live" and doc.source_class == "seed_demo":
        return False
    if settings.app_mode == "demo":
        if doc.source_class != "seed_demo":
            return False
    filters = payload.filters
    if filters.source_classes and doc.source_class not in filters.source_classes:
        return False
    if filters.language and doc.language != filters.language:
        return False
    if doc.valid_from and doc.valid_from > effective_now:
        return False
    if doc.valid_until and doc.valid_until < effective_now:
        return False
    city_codes = filters.city_codes
    if city_codes:
        doc_cities = {str(value) for value in doc.city_codes_json or []}
        if not doc_cities.intersection(_normalize_city_codes(city_codes)):
            return False
    if filters.region_codes:
        doc_regions = set(doc.region_codes_json or [])
        if not doc_regions.intersection(filters.region_codes):
            return False
    if filters.categories:
        doc_categories = set(doc.categories_json or [])
        if not set(filters.categories).intersection(doc_categories):
            return False
    if filters.entity_ids:
        entities = set(doc.entity_ids_json or [])
        if not entities.intersection(filters.entity_ids):
            return False
    return True


def _index_version(session: Session) -> str:
    count = session.scalar(
        select(func.count()).select_from(RagDocument).where(RagDocument.review_status == "approved")
    )
    latest = session.scalar(select(func.max(RagDocument.updated_at)))
    stamp = int(latest.timestamp()) if latest else 0
    return f"local-{int(count or 0)}-{stamp}"


def _local_governed_match(
    session: Session,
    item: dict[str, Any],
    *,
    settings: Settings,
    now: datetime,
) -> RagDocument | None:
    logical_id = str(item.get("logical_document_id") or "").strip()
    version = item.get("document_version")
    checksum = str(item.get("checksum") or "").strip()
    manifest = str(item.get("manifest_version") or "").strip()
    if not logical_id or not isinstance(version, int) or not checksum or not manifest:
        return None
    row = session.scalar(
        select(RagDocument).where(
            RagDocument.owner_key == "__global__",
            RagDocument.logical_id == logical_id,
            RagDocument.document_version == version,
        )
    )
    if (
        row is None
        or row.checksum != checksum
        or row.manifest_version != manifest
        or row.review_status != "approved"
        or (row.retired_at is not None and row.retired_at <= now)
        or (row.valid_from is not None and row.valid_from > now)
        or (row.valid_until is None or row.valid_until <= now)
        or row.source_class != str(item.get("source_class") or "")
        or row.authority != str(item.get("authority") or "")
        or row.source != str(item.get("source_uri") or "")
        or row.license != str(item.get("license") or "")
        or (settings.app_mode == "live" and row.source_class == "seed_demo")
        or (settings.app_mode == "demo" and row.source_class != "seed_demo")
    ):
        return None
    return row


def search_contract(
    settings: Settings,
    session: Session,
    payload: RagSearchRequest,
    *,
    device_scope_id: str,
) -> RagSearchResponse:
    started = time.perf_counter()
    retrieval_id = new_id("ret")
    time_sensitive = is_time_sensitive_query(payload.query)
    ragflow_incomplete = settings.rag_provider == "ragflow" and not settings.rag_active
    mode = (
        "ragflow"
        if settings.rag_active
        else ("local_seed" if settings.app_mode == "demo" else "local")
    )
    degraded = ragflow_incomplete
    fallback_from: str | None = "ragflow" if ragflow_incomplete else None
    warnings: list[str] = []
    if ragflow_incomplete:
        warnings.append("RAGFlow configuration is incomplete; explicit local fallback used.")
    if time_sensitive and settings.app_mode == "demo":
        return RagSearchResponse(
            retrieval_id=retrieval_id,
            retrieval_mode="local_seed",
            provider="local_seed",
            degraded=True,
            fallback_from=fallback_from,
            index_version=_index_version(session),
            results=[],
            coverage_note="演示模式不提供实时天气、票价、营业或交通状态；请使用真实 provider 或官方渠道核验。",
            time_sensitive_fact_status="unavailable",
            latency_ms=max(int((time.perf_counter() - started) * 1000), 0),
        )
    results: list[RetrievedChunk] = []
    time_sensitive_status = "unavailable" if time_sensitive else "not_time_sensitive"
    coverage_prefix = (
        "查询包含实时天气/票价/开放/库存等时效事实；受控 RAG 只能提供 static_reference 背景，"
        "实时结论标为 unavailable，必须调用独立实时工具或官方渠道核验。"
        if time_sensitive
        else ""
    )
    if settings.rag_active:
        client = RAGFlowClient(settings)
        try:
            external = client.search(
                payload.query, payload.candidate_k, payload.filters.model_dump()
            )
            mapped_external = 0
            skipped_unversioned = 0
            skipped_governance = int(client.last_search_skipped_governance or 0)
            external_index = "ragflow:unversioned"
            external_now = utcnow()
            for item in external:
                if not item.get("metadata_verified"):
                    skipped_unversioned += 1
                    continue
                document_version = item.get("document_version")
                if not isinstance(document_version, int) or document_version < 1:
                    skipped_unversioned += 1
                    continue
                if item.get("review_status") != "approved":
                    skipped_unversioned += 1
                    continue
                valid_from = _parse_datetime(item.get("valid_from"))
                valid_until = _parse_datetime(item.get("valid_until"))
                if valid_until is None or valid_until <= external_now:
                    skipped_unversioned += 1
                    continue
                if valid_from is not None and valid_from > external_now:
                    skipped_unversioned += 1
                    continue
                if settings.app_mode == "live" and item.get("source_class") == "seed_demo":
                    skipped_unversioned += 1
                    continue
                governed = _local_governed_match(
                    session,
                    item,
                    settings=settings,
                    now=external_now,
                )
                if governed is None:
                    skipped_governance += 1
                    continue
                external_index = str(item.get("index_version") or external_index)
                results.append(
                    RetrievedChunk(
                        chunk_id=item["chunk_id"],
                        document_id=governed.logical_id or governed.document_id,
                        document_version=int(governed.document_version),
                        title=governed.title or item["title"],
                        text=item["snippet"],
                        snippet=item["snippet"][:500],
                        score=float(item["score"]),
                        source_class=governed.source_class,
                        authority=governed.authority,
                        source_uri=governed.source,
                        license=governed.license,
                        retrieved_at=governed.retrieved_at or utcnow(),
                        valid_until=governed.valid_until,
                        freshness="static_reference",
                    )
                )
                mapped_external += 1
            if external and mapped_external == 0 and skipped_unversioned:
                raise RuntimeError("ragflow_metadata_version_missing")
            if skipped_unversioned:
                warnings.append("RAGFlow 返回的块缺少真实 document_version，已丢弃，未伪造版本。")
            if skipped_governance:
                warnings.append("RAGFlow 返回的候选未通过本地当前批准/有效期治理校验，已拒绝。")
            return RagSearchResponse(
                retrieval_id=retrieval_id,
                retrieval_mode="ragflow",
                provider="ragflow",
                degraded=bool(time_sensitive or skipped_governance or skipped_unversioned),
                fallback_from=None,
                index_version=external_index,
                results=results[: payload.top_k],
                coverage_note=(
                    (
                        coverage_prefix
                        if time_sensitive
                        else "结果来自 RAGFlow，版本与来源取自 provider 元数据；"
                    )
                    + " 实时事实仍以独立工具证据为准。"
                    + (" " + " ".join(warnings) if warnings else "")
                ),
                time_sensitive_fact_status=time_sensitive_status,
                latency_ms=max(int((time.perf_counter() - started) * 1000), 0),
            )
        except Exception as exc:  # noqa: BLE001
            if not payload.allow_fallback:
                raise ApiError(
                    503,
                    "RAG_UNAVAILABLE",
                    "RAGFlow is unavailable and local fallback is disabled.",
                    retryable=True,
                ) from exc
            mode = "local_seed" if settings.app_mode == "demo" else "local"
            degraded = True
            fallback_from = "ragflow"
            warnings.append("RAGFlow unavailable; explicit local fallback used.")

    now = _now_naive()
    docs = list(
        session.scalars(
            select(RagDocument)
            .where(RagDocument.owner_key == "__global__")
            .order_by(RagDocument.logical_id, RagDocument.document_version.desc())
        ).all()
    )
    # Version selection happens before eligibility: retiring a newer version must
    # never make an older version silently become current again.
    newest_by_logical: dict[str, RagDocument] = {}
    for doc in docs:
        logical = doc.logical_id or doc.document_id
        if logical not in newest_by_logical:
            newest_by_logical[logical] = doc
    eligible = [
        doc for doc in newest_by_logical.values() if _document_eligible(doc, payload, settings, now)
    ]
    latest_by_logical = {(doc.logical_id or doc.document_id): doc for doc in eligible}
    doc_map = {doc.document_id: doc for doc in latest_by_logical.values()}
    if not doc_map:
        no_result_note = "本地受控知识库没有满足过滤条件且仍在有效期内的文档。"
        if time_sensitive:
            no_result_note = coverage_prefix + " " + no_result_note
        if warnings:
            no_result_note += " " + " ".join(warnings)
        return RagSearchResponse(
            retrieval_id=retrieval_id,
            retrieval_mode=mode,
            provider="local_bm25",
            degraded=degraded or time_sensitive,
            fallback_from=fallback_from,
            index_version=_index_version(session),
            results=[],
            coverage_note=no_result_note,
            time_sensitive_fact_status=time_sensitive_status,
            latency_ms=max(int((time.perf_counter() - started) * 1000), 0),
        )
    chunks = list(
        session.scalars(
            select(RagChunk)
            .where(RagChunk.document_id.in_(list(doc_map)))
            .order_by(RagChunk.document_id, RagChunk.chunk_index)
        ).all()
    )
    query_terms = term_frequencies(f"{payload.query} {' '.join(payload.filters.entity_ids)}")
    query_set = set(query_terms)
    corpus_size = max(len(chunks), 1)
    avg_len = sum(max(chunk.length, 1) for chunk in chunks) / corpus_size
    df: Counter[str] = Counter()
    for chunk in chunks:
        for term in set(chunk.terms_json):
            df[term] += 1
    k1, b = 1.5, 0.75
    authority_weight = {"official": 1.12, "curated": 1.06, "community": 1.0, "seed": 0.96}
    scored: list[tuple[float, RagChunk, RagDocument]] = []
    for chunk in chunks:
        doc = doc_map[chunk.document_id]
        counts = Counter(chunk.terms_json)
        score = 0.0
        for term in query_set:
            tf = counts.get(term, 0)
            if tf <= 0:
                continue
            idf = math.log(1 + (corpus_size - df[term] + 0.5) / (df[term] + 0.5))
            denom = tf + k1 * (1 - b + b * max(chunk.length, 1) / max(avg_len, 1))
            score += idf * (tf * (k1 + 1) / denom)
        if score > 0:
            score *= authority_weight.get(doc.authority, 1.0)
            scored.append((score, chunk, doc))
    scored.sort(key=lambda item: (-item[0], item[1].chunk_id))
    scored = scored[: payload.candidate_k]
    raw_max = max((item[0] for item in scored), default=1.0) or 1.0
    effective_as_of = (
        datetime.combine(payload.filters.as_of_date, datetime.min.time())
        if payload.filters.as_of_date
        else now
    )
    for raw_score, chunk, doc in scored[: payload.top_k]:
        content = chunk.content
        freshness = _freshness(doc, effective_as_of)
        results.append(
            RetrievedChunk(
                chunk_id=chunk.chunk_id,
                document_id=doc.logical_id or doc.document_id,
                document_version=max(int(doc.document_version or 1), 1),
                title=doc.title,
                text=content,
                snippet=content[:500],
                score=round(raw_score / raw_max, 6),
                source_class=doc.source_class,
                authority=doc.authority,
                source_uri=doc.source
                if doc.source.startswith(("http://", "https://"))
                else doc.source,
                license=doc.license,
                retrieved_at=doc.retrieved_at or doc.created_at,
                valid_until=doc.valid_until,
                freshness=freshness,
            )
        )
    coverage = (
        "命中本地受控 BM25 基线；结果携带版本、来源与有效期，不包含未审核内容。"
        if results
        else "查询没有可引用命中；未生成任何补造来源。"
    )
    if warnings:
        coverage += " " + " ".join(warnings)
    if time_sensitive:
        coverage = coverage_prefix + " " + coverage
    return RagSearchResponse(
        retrieval_id=retrieval_id,
        retrieval_mode=mode,
        provider="local_bm25",
        degraded=degraded or time_sensitive,
        fallback_from=fallback_from,
        index_version=_index_version(session),
        results=results,
        coverage_note=coverage,
        time_sensitive_fact_status=time_sensitive_status,
        latency_ms=max(int((time.perf_counter() - started) * 1000), 0),
    )


def _validate_document(document: RagIngestDocument, settings: Settings) -> None:
    parsed_source = urlparse(document.source_uri)
    if (
        parsed_source.scheme not in {"http", "https", "demo_seed"}
        or not parsed_source.netloc
        or parsed_source.username is not None
        or parsed_source.password is not None
    ):
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "source_uri must be an http(s) or demo_seed URI without embedded credentials.",
            field_errors=[
                {
                    "path": f"/documents/{document.document_id}/source_uri",
                    "code": "SOURCE_URI_INVALID",
                    "message": "Only http(s) or demo_seed URIs without user credentials are allowed.",
                }
            ],
        )
    expected = f"sha256:{sha256_text(document.content_text)}"
    if document.checksum != expected:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "Document checksum does not match content_text.",
            field_errors=[
                {
                    "path": f"/documents/{document.document_id}/checksum",
                    "code": "CHECKSUM_MISMATCH",
                    "message": f"Expected {expected}.",
                }
            ],
        )
    now = utcnow()
    retrieved_at = _to_naive_utc(document.retrieved_at)
    valid_from = _to_naive_utc(document.valid_from) if document.valid_from else None
    valid_until = _to_naive_utc(document.valid_until)
    if valid_until is None or valid_until <= now:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "valid_until must be in the future for a controlled RAG document.",
            field_errors=[
                {
                    "path": f"/documents/{document.document_id}/valid_until",
                    "code": "DOCUMENT_EXPIRED",
                    "message": "Expired documents cannot be approved or published.",
                }
            ],
        )
    if valid_from is not None and valid_from >= valid_until:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "valid_from must be earlier than valid_until.",
        )
    if valid_until <= retrieved_at:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "valid_until must be later than retrieved_at.",
            field_errors=[
                {
                    "path": f"/documents/{document.document_id}/valid_until",
                    "code": "INVALID_VALIDITY_WINDOW",
                    "message": "valid_until must be later than retrieved_at.",
                }
            ],
        )
    if document.review_status != "approved":
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "Only approved, reviewed documents can be published.",
            field_errors=[
                {
                    "path": f"/documents/{document.document_id}/review_status",
                    "code": "REVIEW_NOT_APPROVED",
                    "message": "review_status must be approved.",
                }
            ],
        )
    if settings.app_mode == "live" and document.source_class == "seed_demo":
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "Live mode cannot publish seed_demo documents as controlled knowledge.",
            field_errors=[
                {
                    "path": f"/documents/{document.document_id}/source_class",
                    "code": "LIVE_SEED_SOURCE_REJECTED",
                    "message": "Use an approved live source class; seed_demo is demo-only.",
                }
            ],
        )


def _create_version(
    session: Session,
    settings: Settings,
    document: RagIngestDocument,
    manifest_version: str,
) -> tuple[RagDocument, bool]:
    existing_same = session.scalar(
        select(RagDocument)
        .where(
            RagDocument.owner_key == "__global__",
            RagDocument.logical_id == document.document_id,
            RagDocument.checksum == document.checksum,
            RagDocument.review_status == "approved",
        )
        .order_by(RagDocument.document_version.desc())
    )
    if existing_same:
        return existing_same, True
    existing_version_same_number = session.scalar(
        select(RagDocument).where(
            RagDocument.owner_key == "__global__",
            RagDocument.logical_id == document.document_id,
            RagDocument.document_version
            == (
                session.scalar(
                    select(func.coalesce(func.max(RagDocument.document_version), 0)).where(
                        RagDocument.logical_id == document.document_id
                    )
                )
                or 0
            )
            + 1,
            RagDocument.checksum == document.checksum,
        )
    )
    if existing_version_same_number:
        return existing_version_same_number, True
    max_version = int(
        session.scalar(
            select(func.coalesce(func.max(RagDocument.document_version), 0)).where(
                RagDocument.logical_id == document.document_id
            )
        )
        or 0
    )
    version = max_version + 1
    storage_id = f"{document.document_id}@v{version}"
    now = utcnow()
    doc = RagDocument(
        document_id=storage_id,
        logical_id=document.document_id,
        document_version=version,
        owner_key="__global__",
        device_id=None,
        session_id=None,
        title=document.title,
        content=document.content_text,
        source=document.source_uri,
        tags_json=[*document.categories, *document.city_codes],
        version=str(version),
        content_hash=sha256_text(document.content_text),
        is_demo_seed=document.source_class == "seed_demo",
        provider="local_bm25",
        language=document.language,
        source_class=document.source_class,
        license=document.license,
        publisher=document.publisher,
        authority=document.authority,
        retrieved_at=_to_naive_utc(document.retrieved_at),
        valid_from=_to_naive_utc(document.valid_from) if document.valid_from else None,
        valid_until=_to_naive_utc(document.valid_until),
        city_codes_json=document.city_codes,
        region_codes_json=document.region_codes,
        categories_json=document.categories,
        entity_ids_json=document.entity_ids,
        review_status="approved",
        checksum=document.checksum,
        manifest_version=manifest_version,
        created_at=now,
        updated_at=now,
    )
    session.add(doc)
    session.flush()
    chunks = _split_chunks(
        document.content_text,
        settings.max_rag_chunk_chars,
        settings.rag_chunk_overlap_chars,
    )
    for index, (chunk_id, content) in enumerate(
        zip(_chunk_ids(storage_id, chunks), chunks, strict=True)
    ):
        terms = term_frequencies(
            f"{document.title} {content} {' '.join(document.categories)} {' '.join(document.entity_ids)}"
        )
        session.add(
            RagChunk(
                chunk_id=chunk_id,
                document_id=storage_id,
                chunk_index=index,
                content=content,
                terms_json=terms,
                length=len(terms),
                created_at=now,
            )
        )
    session.flush()
    return doc, False


def _existing_same_version(session: Session, document: RagIngestDocument) -> RagDocument | None:
    return session.scalar(
        select(RagDocument)
        .where(
            RagDocument.owner_key == "__global__",
            RagDocument.logical_id == document.document_id,
            RagDocument.checksum == document.checksum,
            RagDocument.review_status == "approved",
        )
        .order_by(RagDocument.document_version.desc())
    )


def ingest_contract(
    settings: Settings,
    session: Session,
    payload: RagIngestRequest,
    *,
    owner_key: str,
) -> RagIngestionAccepted:
    if len(payload.documents) > max(0, settings.max_rag_documents):
        raise ApiError(
            413,
            "RAG_LIMIT_EXCEEDED",
            "Ingestion exceeds MAX_RAG_DOCUMENTS.",
        )
    if (
        settings.max_rag_chunk_chars < 32
        or settings.rag_chunk_overlap_chars >= settings.max_rag_chunk_chars
    ):
        raise ApiError(
            503,
            "RAG_CONFIGURATION_INVALID",
            "RAG chunk limits are invalid; max chars must be > overlap and at least 32.",
            retryable=False,
        )
    seen_ids: set[str] = set()
    seen_checksums: set[str] = set()
    planned_new: dict[str, list[str]] = {}
    for document in payload.documents:
        _validate_document(document, settings)
        if document.document_id in seen_ids:
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                "documents contains duplicate document_id values.",
            )
        if document.checksum in seen_checksums:
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                "documents contains duplicate content checksums.",
            )
        seen_ids.add(document.document_id)
        seen_checksums.add(document.checksum)
        if _existing_same_version(session, document) is None:
            chunks = _split_chunks(
                document.content_text,
                settings.max_rag_chunk_chars,
                settings.rag_chunk_overlap_chars,
            )
            if len(chunks) > settings.max_rag_chunks:
                raise ApiError(
                    413,
                    "RAG_LIMIT_EXCEEDED",
                    "A document exceeds MAX_RAG_CHUNKS.",
                )
            planned_new[document.document_id] = chunks
    current_docs = int(session.scalar(select(func.count()).select_from(RagDocument)) or 0)
    current_chunks = int(session.scalar(select(func.count()).select_from(RagChunk)) or 0)
    planned_docs = len(planned_new)
    planned_chunks = sum(len(chunks) for chunks in planned_new.values())
    if current_docs + planned_docs > settings.max_rag_documents:
        raise ApiError(
            413,
            "RAG_LIMIT_EXCEEDED",
            "Ingestion would exceed MAX_RAG_DOCUMENTS.",
        )
    if current_chunks + planned_chunks > settings.max_rag_chunks:
        raise ApiError(
            413,
            "RAG_LIMIT_EXCEEDED",
            "Ingestion would exceed MAX_RAG_CHUNKS.",
        )
    now = utcnow()
    ingestion = RagIngestion(
        ingestion_id=new_id("ing"),
        owner_key=owner_key,
        manifest_version=payload.manifest_version,
        status="indexing",
        document_versions_json=[],
        index_version=None,
        accepted_at=now,
        started_at=now,
        finished_at=None,
        error_json=None,
        degraded=False,
    )
    session.add(ingestion)
    references: list[dict[str, Any]] = []
    external_client = RAGFlowClient(settings) if settings.rag_active else None
    external_done: list[list[str]] = []
    # Every manifest, checksum, retention and size check happens before the
    # first write. Rows are flushed as a shadow index in one transaction and
    # become visible only when the API layer commits them atomically.
    for document in payload.documents:
        doc, _ = _create_version(session, settings, document, payload.manifest_version)
        references.append(
            {
                "document_id": document.document_id,
                "document_version": int(doc.document_version),
                "checksum": document.checksum,
            }
        )
        if external_client is not None:
            try:
                external_metadata = {
                    "logical_document_id": doc.logical_id,
                    "title": document.title,
                    "document_version": str(doc.document_version),
                    "version": str(doc.document_version),
                    "source_uri": document.source_uri,
                    "source": document.source_uri,
                    "source_class": document.source_class,
                    "authority": document.authority,
                    "license": document.license,
                    "publisher": document.publisher,
                    "language": document.language,
                    "review_status": document.review_status,
                    "status": document.review_status,
                    "reviewer": document.reviewer or "",
                    "retrieved_at": _to_naive_utc(document.retrieved_at).isoformat() + "Z",
                    "valid_from": (
                        _to_naive_utc(document.valid_from).isoformat() + "Z"
                        if document.valid_from
                        else ""
                    ),
                    "valid_until": _to_naive_utc(document.valid_until).isoformat() + "Z",
                    "city_codes": list(document.city_codes),
                    "city_code": document.city_codes[0] if document.city_codes else "",
                    "region_codes": list(document.region_codes),
                    "categories": list(document.categories),
                    "tags": list(document.categories),
                    "entity_ids": list(document.entity_ids),
                    "manifest_version": payload.manifest_version,
                    "checksum": document.checksum,
                }
                ingested_external = external_client.ingest(
                    title=document.title,
                    content=document.content_text,
                    source=document.source_uri,
                    tags=document.categories,
                    version=str(doc.document_version),
                    metadata=external_metadata,
                )
                external_ids = list(ingested_external.get("document_ids") or [])
                if not external_ids:
                    raise RuntimeError("ragflow_document_id_missing")
                doc.external_ids_json = external_ids
                external_done.append(external_ids)
            except Exception as exc:  # noqa: BLE001
                cleanup_pending = isinstance(exc, RAGFlowCleanupError)
                for previous_ids in external_done:
                    try:
                        external_client.delete_documents(previous_ids)
                    except Exception:  # noqa: BLE001
                        cleanup_pending = True
                raise ApiError(
                    503,
                    "RAGFLOW_CLEANUP_PENDING" if cleanup_pending else "RAGFLOW_INGEST_FAILED",
                    (
                        "RAGFlow ingestion was rolled back, but external cleanup is pending."
                        if cleanup_pending
                        else "RAGFlow metadata staging or activation verification failed; no version was published."
                    ),
                    retryable=True,
                    extra={"cleanup_pending": cleanup_pending},
                ) from exc
    ingestion.document_versions_json = references
    ingestion.status = "completed"
    ingestion.finished_at = utcnow()
    ingestion.index_version = f"{payload.manifest_version}:{_index_version(session)}"
    ingestion.degraded = False
    session.flush()
    invalidate_rag_cache(session)
    return RagIngestionAccepted(
        ingestion_id=ingestion.ingestion_id,
        status="indexing",
        status_url=f"/api/v1/rag/ingestions/{ingestion.ingestion_id}",
        document_versions=[RagDocumentVersionRef(**item) for item in references],
        accepted_at=now,
        degraded=ingestion.degraded,
    )


def ingestion_status(session: Session, ingestion_id: str) -> RagIngestionStatus:
    row = session.get(RagIngestion, ingestion_id)
    if row is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "RAG ingestion was not found.")
    error = None
    if row.error_json:
        error = {
            "code": row.error_json.get("code", "INGESTION_FAILED"),
            "message": row.error_json.get("message", "Ingestion failed."),
            "user_message_key": "error.rag.ingestion_failed",
            "retryable": False,
            "trace_id": row.error_json.get("trace_id") or new_id("trace"),
            "details": row.error_json.get("details") or {},
            "field_errors": row.error_json.get("field_errors") or [],
        }
    return RagIngestionStatus(
        ingestion_id=row.ingestion_id,
        status=row.status,
        document_versions=list(row.document_versions_json or []),
        index_version=row.index_version,
        accepted_at=row.accepted_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
        error=error,
    )


def retire_document(
    session: Session,
    *,
    settings: Settings,
    document_id: str,
    document_version: int,
    payload: RagRetireRequest,
) -> RagRetireReceipt:
    row = session.scalar(
        select(RagDocument).where(
            RagDocument.owner_key == "__global__",
            RagDocument.logical_id == document_id,
            RagDocument.document_version == document_version,
        )
    )
    if row is None or row.review_status == "retired":
        raise ApiError(
            404, "RESOURCE_NOT_FOUND", "Document version was not found or already retired."
        )
    now = utcnow()
    effective = _to_naive_utc(payload.effective_at)
    truncated_until = min(row.valid_until, effective) if row.valid_until else effective
    if settings.rag_active and row.external_ids_json:
        client = RAGFlowClient(settings)
        try:
            client.deactivate(
                document_ids=list(row.external_ids_json),
                logical_document_id=row.logical_id or document_id,
                document_version=document_version,
                checksum=row.checksum,
                manifest_version=row.manifest_version,
                effective_at=effective,
                immediate=effective <= now,
                valid_until=truncated_until,
            )
        except Exception as exc:  # noqa: BLE001
            cleanup_pending = isinstance(exc, RAGFlowCleanupError)
            raise ApiError(
                503,
                "RAGFLOW_CLEANUP_PENDING" if cleanup_pending else "RAGFLOW_RETIRE_FAILED",
                (
                    "RAGFlow deactivation failed and cleanup could not be confirmed."
                    if cleanup_pending
                    else "RAGFlow deactivation or readback verification failed; local state was not retired."
                ),
                retryable=True,
                extra={"cleanup_pending": cleanup_pending},
            ) from exc
    row.retired_at = effective
    if effective <= now:
        row.review_status = "retired"
        row.valid_until = truncated_until
        status = "retired"
    else:
        row.valid_until = truncated_until
        status = "retiring"
    row.updated_at = now
    session.flush()
    invalidate_rag_cache(session)
    return RagRetireReceipt(
        document_id=document_id,
        document_version=document_version,
        status=status,
        effective_at=effective.replace(tzinfo=UTC),
        index_version=_index_version(session),
        message=(
            "文档版本已下线，新检索立即不再命中。"
            if status == "retired"
            else "文档版本已安排在 effective_at 下线，新检索将遵守有效截止时间。"
        ),
    )
