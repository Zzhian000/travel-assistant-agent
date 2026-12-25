from __future__ import annotations

import math
from collections import Counter
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .config import Settings
from .database import utcnow
from .errors import ApiError
from .orm import RagChunk, RagDocument, ToolCache
from .schemas import (
    RagChunkHit,
    RagIngestRequest,
    RagIngestResponse,
    RagSearchRequest,
    RagSearchResponse,
    RagStatusResponse,
)
from .security import new_id
from .textutil import sha256_text, term_frequencies

DEMO_SEED_DOCUMENTS = [
    {
        "document_id": "doc_demo_hangzhou_guide",
        "title": "杭州演示知识条目（非实时）",
        "source": "demo_seed://hangzhou/non-realtime",
        "tags": ["demo_seed", "杭州", "短途", "非实时"],
        "version": "demo-1",
        "city_codes": ["CN-330100"],
        "categories": ["guide", "city_overview"],
        "content": (
            "demo_seed 非实时演示资料。本文仅用于验证检索与规划流程，不包含可依赖的实时开放时间、"
            "票价、交通耗时或天气承诺。流程可围绕西湖周边、博物馆与街区候选生成演示行程；"
            "每个候选的开放时间、票价和路线均必须在出行前通过官方渠道或已配置的真实 provider 核验。"
            "预算中的未知金额保持 null，不按 0 计算。"
        ),
    },
    {
        "document_id": "doc_demo_shanghai_guide",
        "title": "上海演示知识条目（非实时）",
        "source": "demo_seed://shanghai/non-realtime",
        "tags": ["demo_seed", "上海", "短途", "非实时"],
        "version": "demo-1",
        "city_codes": ["CN-310100"],
        "categories": ["guide", "city_overview"],
        "content": (
            "demo_seed 非实时演示资料。本文仅演示如何把城市漫步、博物馆和餐饮偏好组织为可行时间线，"
            "不声明任何景点实时开放状态、价格、预约要求或路线耗时。请在出发前核验官方信息。"
        ),
    },
    {
        "document_id": "doc_demo_beijing_guide",
        "title": "北京演示知识条目（非实时）",
        "source": "demo_seed://beijing/non-realtime",
        "tags": ["demo_seed", "北京", "短途", "非实时"],
        "version": "demo-1",
        "city_codes": ["CN-110100"],
        "categories": ["guide", "city_overview"],
        "content": (
            "demo_seed 非实时演示资料。本文只用于演示多日行程、锁定项、预算七分类和未知价格处理，"
            "不提供实时事实，也不构成预约或购票建议。所有开放与价格字段必须另行核验。"
        ),
    },
]

CITY_CODE_ALIASES = {
    "杭州": "CN-330100",
    "上海": "CN-310100",
    "北京": "CN-110100",
}


def _normalize_city_codes(values: Any) -> set[str]:
    raw_values = values if isinstance(values, (list, tuple, set)) else [values]
    return {CITY_CODE_ALIASES.get(str(value).strip(), str(value).strip()) for value in raw_values}


def _split_chunks(content: str, max_chars: int, overlap: int) -> list[str]:
    clean = content.strip()
    if len(clean) <= max_chars:
        return [clean]
    chunks: list[str] = []
    start = 0
    step = max(1, max_chars - overlap)
    while start < len(clean):
        chunk = clean[start : start + max_chars].strip()
        if chunk:
            chunks.append(chunk)
        if start + max_chars >= len(clean):
            break
        start += step
    return chunks


def _chunk_ids(document_id: str, chunks: list[str]) -> list[str]:
    return [
        f"chk_{sha256_text(f'{document_id}:{index}:{chunk}')[:24]}"
        for index, chunk in enumerate(chunks)
    ]


def seed_demo_documents(session: Session, settings: Settings) -> int:
    created = 0
    for item in DEMO_SEED_DOCUMENTS:
        content_hash = sha256_text(item["content"])
        existing = session.scalar(
            select(RagDocument).where(
                RagDocument.owner_key == "__global__",
                RagDocument.content_hash == content_hash,
            )
        )
        if existing:
            existing.logical_id = existing.logical_id or existing.document_id
            existing.document_version = existing.document_version or 1
            existing.title = item["title"]
            existing.source = item["source"]
            existing.tags_json = list(item["tags"])
            existing.version = item["version"]
            existing.is_demo_seed = True
            existing.provider = "local_bm25"
            existing.source_class = "seed_demo"
            existing.authority = "seed"
            existing.review_status = "approved"
            existing.checksum = existing.checksum or f"sha256:{content_hash}"
            existing.language = "zh-CN"
            existing.city_codes_json = list(item["city_codes"])
            existing.categories_json = list(item["categories"])
            existing.license = "LicenseRef-Demo-Fixture"
            existing.publisher = "Travel Assistant Demo Seed"
            existing.manifest_version = "seed-demo-1"
            existing.updated_at = utcnow()
            continue
        _create_document(
            session,
            settings=settings,
            document_id=item["document_id"],
            owner_key="__global__",
            device_id=None,
            session_id=None,
            title=item["title"],
            content=item["content"],
            source=item["source"],
            tags=item["tags"],
            version=item["version"],
            is_demo_seed=True,
            provider="local_bm25",
            city_codes=list(item["city_codes"]),
            categories=list(item["categories"]),
        )
        created += 1
    return created


def _create_document(
    session: Session,
    *,
    settings: Settings,
    document_id: str,
    owner_key: str,
    device_id: str | None,
    session_id: str | None,
    title: str,
    content: str,
    source: str,
    tags: list[str],
    version: str,
    is_demo_seed: bool,
    provider: str,
    city_codes: list[str] | None = None,
    categories: list[str] | None = None,
    source_class: str | None = None,
    license_text: str | None = None,
    publisher: str | None = None,
    authority: str | None = None,
) -> RagDocument:
    now = utcnow()
    doc = RagDocument(
        document_id=document_id,
        logical_id=document_id,
        document_version=1,
        owner_key=owner_key,
        device_id=device_id,
        session_id=session_id,
        title=title,
        content=content,
        source=source,
        tags_json=tags,
        version=version,
        content_hash=sha256_text(content),
        is_demo_seed=is_demo_seed,
        provider=provider,
        language="zh-CN",
        source_class=source_class or ("seed_demo" if is_demo_seed else "curated_guide"),
        license=license_text
        or ("LicenseRef-Demo-Fixture" if is_demo_seed else "LicenseRef-Controlled-Review"),
        publisher=publisher
        or ("Travel Assistant Demo Seed" if is_demo_seed else "Controlled Admin Ingest"),
        authority=authority or ("seed" if is_demo_seed else "curated"),
        city_codes_json=list(
            city_codes
            or [
                {"杭州": "CN-330100", "上海": "CN-310100", "北京": "CN-110100"}.get(tag)
                for tag in tags
                if tag in {"杭州", "上海", "北京"}
            ]
        ),
        region_codes_json=[],
        categories_json=list(categories or ["guide"]),
        entity_ids_json=[],
        review_status="approved",
        checksum=f"sha256:{sha256_text(content)}",
        manifest_version="seed-demo-1" if is_demo_seed else settings.app_version,
        created_at=now,
        updated_at=now,
    )
    session.add(doc)
    session.flush()
    chunks = _split_chunks(content, settings.max_rag_chunk_chars, settings.rag_chunk_overlap_chars)
    for index, (chunk_id, chunk) in enumerate(
        zip(_chunk_ids(document_id, chunks), chunks, strict=True)
    ):
        terms = term_frequencies(f"{title} {chunk} {' '.join(tags)}")
        session.add(
            RagChunk(
                chunk_id=chunk_id,
                document_id=document_id,
                chunk_index=index,
                content=chunk,
                terms_json=terms,
                length=len(terms),
                created_at=now,
            )
        )
    session.flush()
    return doc


class RagService:
    def __init__(self, settings: Settings, session: Session) -> None:
        self.settings = settings
        self.session = session

    def _provider_active(self) -> bool:
        return self.settings.provider_summary()["rag"]["active_provider"] == "ragflow"

    def status(self, device_id: str | None = None) -> RagStatusResponse:
        if device_id:
            doc_count = self.session.scalar(
                select(func.count())
                .select_from(RagDocument)
                .where(RagDocument.owner_key.in_(["__global__", device_id]))
            )
            chunk_count = self.session.scalar(
                select(func.count())
                .select_from(RagChunk)
                .join(RagDocument, RagDocument.document_id == RagChunk.document_id)
                .where(RagDocument.owner_key.in_(["__global__", device_id]))
            )
        else:
            doc_count = self.session.scalar(select(func.count()).select_from(RagDocument))
            chunk_count = self.session.scalar(select(func.count()).select_from(RagChunk))
        configured = self._provider_active()
        warnings: list[str] = []
        if configured:
            warnings.append(
                "RAGFlow 已配置；不可用时会自动降级到本地 BM25，并在响应中显式标记 provider 与 warnings。"
            )
        else:
            warnings.append(
                "RAGFlow 未配置，当前明确使用 local_bm25 本地检索；示例资料标记 demo_seed。"
            )
        index_versions = list(
            self.session.scalars(
                select(RagDocument.updated_at).order_by(RagDocument.updated_at.desc()).limit(1)
            ).all()
        )
        index_stamp = int(index_versions[0].timestamp()) if index_versions else 0
        return RagStatusResponse(
            configured_provider=self.settings.rag_provider,
            active_provider="ragflow" if configured else "local_bm25",
            configured=configured,
            local_documents=int(doc_count or 0),
            local_chunks=int(chunk_count or 0),
            filters=[
                "tags",
                "source",
                "version",
                "document_id",
                "is_demo_seed",
                "provider",
                "city_codes",
                "region_codes",
                "categories",
                "entity_ids",
                "language",
                "as_of_date",
                "source_classes",
            ],
            index_version=f"local-{int(doc_count or 0)}-{index_stamp}",
            warnings=warnings,
        )

    def ingest(
        self,
        payload: RagIngestRequest,
        *,
        device_id: str,
        session_id: str,
    ) -> RagIngestResponse:
        existing_docs = self.session.scalar(
            select(func.count()).select_from(RagDocument).where(RagDocument.owner_key == device_id)
        )
        if (existing_docs or 0) >= self.settings.max_rag_documents:
            raise ApiError(
                429, "rag_document_limit_reached", "The device RAG document limit has been reached."
            )
        content_hash = sha256_text(payload.content)
        duplicate = self.session.scalar(
            select(RagDocument).where(
                RagDocument.owner_key == device_id,
                RagDocument.content_hash == content_hash,
            )
        )
        if duplicate:
            chunk_ids = list(
                self.session.scalars(
                    select(RagChunk.chunk_id)
                    .where(RagChunk.document_id == duplicate.document_id)
                    .order_by(RagChunk.chunk_index)
                ).all()
            )
            return RagIngestResponse(
                document_id=duplicate.document_id,
                chunk_ids=chunk_ids,
                chunk_count=len(chunk_ids),
                deduplicated=True,
                provider=duplicate.provider,
                warnings=["相同内容已存在，本次幂等去重，未重复写入。"],
            )
        if payload.document_id and self.session.get(RagDocument, payload.document_id):
            raise ApiError(409, "document_exists", "document_id already exists.")
        document_id = payload.document_id or new_id("doc")
        doc = _create_document(
            self.session,
            settings=self.settings,
            document_id=document_id,
            owner_key=device_id,
            device_id=device_id,
            session_id=session_id,
            title=payload.title,
            content=payload.content,
            source=payload.source,
            tags=list(dict.fromkeys(payload.tags)),
            version=payload.version,
            is_demo_seed=payload.is_demo_seed,
            provider="local_bm25",
        )
        chunk_ids = list(
            self.session.scalars(
                select(RagChunk.chunk_id)
                .where(RagChunk.document_id == doc.document_id)
                .order_by(RagChunk.chunk_index)
            ).all()
        )
        warnings: list[str] = []
        external_provider: str | None = None
        provider = "local_bm25"
        if self._provider_active():
            from .providers import RAGFlowClient

            try:
                RAGFlowClient(self.settings).ingest(
                    title=payload.title,
                    content=payload.content,
                    source=payload.source,
                    tags=payload.tags,
                    version=payload.version,
                )
                external_provider = "ragflow"
                provider = "ragflow+local_mirror"
                doc.provider = "ragflow+local_mirror"
            except Exception as exc:  # noqa: BLE001
                warnings.append(
                    f"RAGFlow ingest 失败（{type(exc).__name__}），本地 BM25 已保存；请检查服务状态。"
                )
        self.session.execute(
            delete(ToolCache).where(
                ToolCache.owner_key == device_id,
                ToolCache.provider.like("rag:%"),
            )
        )
        self.session.commit()
        return RagIngestResponse(
            document_id=doc.document_id,
            chunk_ids=chunk_ids,
            chunk_count=len(chunk_ids),
            deduplicated=False,
            provider=provider,
            external_provider=external_provider,
            warnings=warnings,
        )

    def search_owned(
        self,
        *,
        owner_device_id: str | None,
        query: str,
        top_k: int,
        filters: dict[str, Any],
    ) -> RagSearchResponse:
        warnings: list[str] = []
        if self._provider_active():
            from .providers import RAGFlowClient

            try:
                items = RAGFlowClient(self.settings).search(query, top_k, filters)
                items = self._apply_external_filters(items, filters)[:top_k]
                return RagSearchResponse(
                    query=query,
                    provider="ragflow",
                    items=[RagChunkHit(**item) for item in items],
                    degraded=False,
                    warnings=[],
                )
            except Exception as exc:  # noqa: BLE001
                warnings.append(
                    f"RAGFlow search 失败（{type(exc).__name__}），已显式降级为 local_bm25；结果不含 RAGFlow 数据。"
                )
        result = self._search_local(
            owner_device_id=owner_device_id,
            query=query,
            top_k=top_k,
            filters=filters,
        )
        result.degraded = bool(warnings)
        result.warnings = [*warnings, *result.warnings]
        return result

    @staticmethod
    def _apply_external_filters(
        items: list[dict[str, Any]], filters: dict[str, Any]
    ) -> list[dict[str, Any]]:
        selected = items
        if filters.get("city_codes"):
            wanted = _normalize_city_codes(filters["city_codes"])
            selected = [
                item
                for item in selected
                if item.get("city_codes") is not None
                and wanted.intersection(set(item.get("city_codes") or []))
            ]
        if filters.get("region_codes"):
            wanted = {str(value) for value in filters["region_codes"]}
            selected = [
                item
                for item in selected
                if wanted.intersection(set(item.get("region_codes") or []))
            ]
        if filters.get("categories"):
            wanted = {str(value) for value in filters["categories"]}
            selected = [
                item for item in selected if wanted.intersection(set(item.get("categories") or []))
            ]
        if filters.get("entity_ids"):
            wanted = {str(value) for value in filters["entity_ids"]}
            selected = [
                item for item in selected if wanted.intersection(set(item.get("entity_ids") or []))
            ]
        if filters.get("language"):
            selected = [
                item for item in selected if item.get("language") == str(filters["language"])
            ]
        if filters.get("source_classes"):
            selected = [
                item
                for item in selected
                if item.get("source_class") in set(filters["source_classes"])
            ]
        if filters.get("document_id"):
            selected = [
                item for item in selected if item["document_id"] == str(filters["document_id"])
            ]
        if filters.get("version"):
            selected = [item for item in selected if item["version"] == str(filters["version"])]
        if filters.get("source"):
            selected = [item for item in selected if str(filters["source"]) in item["source"]]
        if filters.get("tags"):
            required = (
                filters["tags"] if isinstance(filters["tags"], list) else [str(filters["tags"])]
            )
            selected = [
                item
                for item in selected
                if all(str(tag) in item.get("tags", []) for tag in required)
            ]
        return selected

    def _eligible_document_query(self, owner_device_id: str | None) -> Any:
        owners = ["__global__"]
        if owner_device_id:
            owners.append(owner_device_id)
        return select(RagDocument).where(RagDocument.owner_key.in_(owners))

    def _filter_docs(self, docs: list[RagDocument], filters: dict[str, Any]) -> list[RagDocument]:
        selected = docs
        if filters.get("document_id"):
            selected = [doc for doc in selected if doc.document_id == str(filters["document_id"])]
        if filters.get("source"):
            wanted = str(filters["source"])
            selected = [doc for doc in selected if wanted == doc.source or wanted in doc.source]
        if filters.get("version"):
            selected = [doc for doc in selected if doc.version == str(filters["version"])]
        if filters.get("provider"):
            selected = [doc for doc in selected if doc.provider == str(filters["provider"])]
        if "is_demo_seed" in filters:
            selected = [
                doc for doc in selected if doc.is_demo_seed is bool(filters["is_demo_seed"])
            ]
        if filters.get("tags"):
            tags = filters["tags"] if isinstance(filters["tags"], list) else [str(filters["tags"])]
            selected = [doc for doc in selected if all(str(tag) in doc.tags_json for tag in tags)]
        if filters.get("city_codes"):
            wanted = _normalize_city_codes(filters["city_codes"])
            selected = [
                doc for doc in selected if wanted.intersection(set(doc.city_codes_json or []))
            ]
        if filters.get("region_codes"):
            wanted = {str(value) for value in filters["region_codes"]}
            selected = [
                doc for doc in selected if wanted.intersection(set(doc.region_codes_json or []))
            ]
        if filters.get("categories"):
            wanted = {str(value) for value in filters["categories"]}
            selected = [
                doc for doc in selected if wanted.intersection(set(doc.categories_json or []))
            ]
        if filters.get("language"):
            selected = [doc for doc in selected if doc.language == str(filters["language"])]
        return selected

    def _search_local(
        self,
        *,
        owner_device_id: str | None,
        query: str,
        top_k: int,
        filters: dict[str, Any],
    ) -> RagSearchResponse:
        docs = list(
            self.session.scalars(
                self._eligible_document_query(owner_device_id).order_by(RagDocument.document_id)
            ).all()
        )
        docs = self._filter_docs(docs, filters)
        doc_by_id = {doc.document_id: doc for doc in docs}
        if not doc_by_id:
            return RagSearchResponse(
                query=query, provider="local_bm25", items=[], degraded=False, warnings=[]
            )
        chunks = list(
            self.session.scalars(
                select(RagChunk)
                .where(RagChunk.document_id.in_(doc_by_id))
                .order_by(RagChunk.document_id, RagChunk.chunk_index)
            ).all()
        )
        query_terms = term_frequencies(query)
        if not query_terms or not chunks:
            return RagSearchResponse(
                query=query, provider="local_bm25", items=[], degraded=False, warnings=[]
            )
        corpus_size = len(chunks)
        avg_len = sum(max(chunk.length, 1) for chunk in chunks) / max(corpus_size, 1)
        df: Counter[str] = Counter()
        for chunk in chunks:
            for term in set(chunk.terms_json):
                df[term] += 1
        k1, b = 1.5, 0.75
        scored: list[tuple[float, RagChunk, RagDocument, list[str]]] = []
        query_set = set(query_terms)
        for chunk in chunks:
            doc = doc_by_id[chunk.document_id]
            counts = Counter(chunk.terms_json)
            score = 0.0
            matched: list[str] = []
            for term in query_set:
                tf = counts.get(term, 0)
                if tf <= 0:
                    continue
                matched.append(term)
                idf = math.log(1 + (corpus_size - df[term] + 0.5) / (df[term] + 0.5))
                denom = tf + k1 * (1 - b + b * max(chunk.length, 1) / max(avg_len, 1))
                score += idf * (tf * (k1 + 1) / denom)
            if score > 0:
                scored.append((score, chunk, doc, matched))
        scored.sort(key=lambda item: (-item[0], item[1].chunk_id))
        selected = scored[:top_k]
        raw_max = max((item[0] for item in scored), default=1.0) or 1.0
        items: list[RagChunkHit] = []
        for raw_score, chunk, doc, _matched in selected:
            snippet = chunk.content[:500]
            provider = doc.provider
            status = "demo" if doc.is_demo_seed else "sourced"
            items.append(
                RagChunkHit(
                    document_id=doc.document_id,
                    chunk_id=chunk.chunk_id,
                    title=doc.title,
                    snippet=snippet,
                    source=doc.source,
                    tags=doc.tags_json,
                    version=doc.version,
                    score=round(raw_score / raw_max, 6),
                    provider=provider,
                    status=status,
                    is_demo_seed=doc.is_demo_seed,
                )
            )
        warnings: list[str] = []
        if any(item.is_demo_seed for item in items):
            warnings.append("结果包含 demo_seed 非实时演示资料，不具备实时事实效力。")
        return RagSearchResponse(
            query=query,
            provider="local_bm25",
            items=items,
            degraded=False,
            warnings=list(dict.fromkeys(warnings)),
        )

    def search(self, payload: RagSearchRequest, *, device_id: str) -> RagSearchResponse:
        result = self.search_owned(
            owner_device_id=device_id,
            query=payload.query,
            top_k=payload.top_k,
            filters=payload.filter,
        )
        self.session.commit()
        return result
