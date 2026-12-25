from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_ROOT.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.config import Settings  # noqa: E402
from app.contract_rag import (  # noqa: E402
    _validate_document,
    ingest_contract,
    search_contract,
)
from app.contract_schemas import (  # noqa: E402
    RagIngestDocument,
    RagIngestRequest,
    RagSearchFilters,
    RagSearchRequest,
)
from app.database import Database, begin_write_transaction  # noqa: E402
from app.errors import ApiError  # noqa: E402
from app.orm import RagChunk, RagDocument, RagIngestion  # noqa: E402
from app.rag_service import _split_chunks  # noqa: E402

DEFAULT_INPUT = PROJECT_ROOT / "knowledge" / "national" / "documents.approved.jsonl"
DEFAULT_MANIFEST = PROJECT_ROOT / "knowledge" / "national" / "manifest.json"
DEFAULT_MANIFEST_VERSION = "national-tourism-v1"
IMPORT_OWNER_KEY = "__local_kb_import__"
MAX_BATCH_SIZE = 20

VERIFY_QUERIES: tuple[dict[str, Any], ...] = (
    {
        "name": "beijing",
        "query": "北京 国家一级博物馆",
        "filters": {
            "region_codes": ["11"],
            "categories": ["national_first_class_museum"],
        },
    },
    {
        "name": "nanjing",
        "query": "南京 国家一级博物馆",
        "filters": {
            "city_codes": ["320100"],
            "categories": ["national_first_class_museum"],
        },
    },
    {
        "name": "chengdu",
        "query": "成都 国家一级博物馆",
        "filters": {
            "city_codes": ["510100"],
            "categories": ["national_first_class_museum"],
        },
    },
    {
        "name": "hangzhou",
        "query": "杭州 国家一级博物馆",
        "filters": {
            "city_codes": ["330100"],
            "categories": ["national_first_class_museum"],
        },
    },
    {
        "name": "ski",
        "query": "滑雪旅游度假地",
        "filters": {"categories": ["national_ski_resort"]},
    },
    {
        "name": "industrial",
        "query": "工业旅游示范基地",
        "filters": {"categories": ["national_industrial_tourism_demo_base"]},
    },
)


class ImportDatasetError(ValueError):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors[:10]))


def _print(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _sha256_bytes(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _sha256_text(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _read_rows(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8-sig").strip()
    if not text:
        raise ValueError("input file is empty")
    if text.startswith("["):
        parsed = json.loads(text)
        if not isinstance(parsed, list) or not all(isinstance(item, dict) for item in parsed):
            raise ValueError("JSON array input must contain objects")
        return parsed
    rows: list[dict[str, Any]] = []
    for line_number, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError(f"line {line_number}: JSON object required")
        rows.append(parsed)
    return rows


def _validate_manifest(
    manifest_path: Path | None,
    input_path: Path,
    rows: list[dict[str, Any]],
) -> list[str]:
    if manifest_path is None:
        return []
    errors: list[str] = []
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"manifest cannot be read: {type(exc).__name__}"]
    if not isinstance(manifest, dict):
        return ["manifest root must be an object"]
    if manifest.get("review_state") != "approved":
        errors.append("manifest review_state must be approved")
    if manifest.get("approval_required") is not False:
        errors.append("manifest approval_required must be false")
    if int(manifest.get("document_count") or 0) != len(rows):
        errors.append(
            f"manifest document_count mismatch: expected {len(rows)}, "
            f"got {manifest.get('document_count')}"
        )
    approved_file = str(manifest.get("approved_file") or "").strip()
    if not approved_file or Path(approved_file).name != input_path.name:
        errors.append(
            f"manifest approved_file must reference {input_path.name}, got {approved_file or '<empty>'}"
        )
    expected_hash = str(manifest.get("approved_sha256") or "").strip().lower()
    actual_hash = _sha256_bytes(input_path)
    if expected_hash != actual_hash:
        errors.append(
            "manifest approved_sha256 mismatch: "
            f"expected {actual_hash}, got {expected_hash or '<empty>'}"
        )
    return errors


def _parse_reviewed_at(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _settings_for_database(database_url: str | None) -> Settings:
    overrides: dict[str, Any] = {
        "app_mode": "live",
        "rag_provider": "local",
        "inline_worker": False,
        "llm_provider": "deterministic_local",
        "map_provider": "local_demo",
        "weather_provider": "local_demo",
    }
    if database_url:
        overrides["database_url"] = database_url
        return Settings(_env_file=None, **overrides)
    return Settings().model_copy(update=overrides)


def load_approved_documents(
    input_path: Path,
    manifest_path: Path | None,
    *,
    settings: Settings,
) -> tuple[list[RagIngestDocument], bool]:
    errors: list[str] = []
    try:
        rows = _read_rows(input_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise ImportDatasetError([f"input cannot be read: {exc}"]) from exc
    manifest_errors = _validate_manifest(manifest_path, input_path, rows)
    errors.extend(manifest_errors)

    documents: list[RagIngestDocument] = []
    seen_ids: set[str] = set()
    seen_checksums: set[str] = set()
    allowed_fields = set(RagIngestDocument.model_fields)
    for line_number, row in enumerate(rows, start=1):
        prefix = f"line {line_number}"
        document_id = str(row.get("document_id") or "").strip()
        if row.get("review_status") != "approved":
            errors.append(f"{prefix}: review_status must be approved")
        if not str(row.get("reviewer") or "").strip():
            errors.append(f"{prefix}: approved document requires reviewer")
        if _parse_reviewed_at(row.get("reviewed_at")) is None:
            errors.append(f"{prefix}: approved document requires a valid reviewed_at timestamp")
        source_ids = row.get("source_ids")
        if (
            not isinstance(source_ids, list)
            or not source_ids
            or any(not str(item).strip() for item in source_ids)
        ):
            errors.append(f"{prefix}: source_ids must be a non-empty string list")
        if row.get("freshness") != "static_reference":
            errors.append(f"{prefix}: freshness must be static_reference")
        content = str(row.get("content_text") or "").strip()
        checksum = str(row.get("checksum") or "").strip().lower()
        if checksum != _sha256_text(content):
            errors.append(f"{prefix}: checksum mismatch for {document_id or '<missing>'}")
        if document_id:
            if document_id in seen_ids:
                errors.append(f"{prefix}: duplicate document_id {document_id}")
            seen_ids.add(document_id)
        if checksum:
            if checksum in seen_checksums:
                errors.append(f"{prefix}: duplicate checksum {checksum}")
            seen_checksums.add(checksum)

        mapped = {key: row[key] for key in allowed_fields if key in row}
        mapped["reviewer"] = str(row.get("reviewer") or "").strip() or None
        try:
            document = RagIngestDocument.model_validate(mapped)
            _validate_document(document, settings)
        except ValidationError as exc:
            first = exc.errors()[0]
            location = ".".join(str(item) for item in first.get("loc", ()))
            errors.append(f"{prefix}: {location or 'document'}: {first.get('msg')}")
            continue
        except ApiError as exc:
            detail = exc.field_errors[0].get("message") if exc.field_errors else exc.message
            errors.append(f"{prefix}: {detail}")
            continue
        documents.append(document)

    if errors:
        raise ImportDatasetError(errors)
    return documents, bool(manifest_path is not None and not manifest_errors)


def _newest_documents(documents: list[RagDocument]) -> dict[str, RagDocument]:
    newest: dict[str, RagDocument] = {}
    for document in sorted(documents, key=lambda item: item.document_version, reverse=True):
        logical_id = document.logical_id or document.document_id
        newest.setdefault(logical_id, document)
    return newest


def _load_formal_documents(session: Any) -> dict[str, RagDocument]:
    rows = list(
        session.scalars(
            select(RagDocument).where(
                RagDocument.owner_key == "__global__",
                RagDocument.source_class != "seed_demo",
            )
        ).all()
    )
    return _newest_documents(rows)


def _pending_documents(
    documents: list[RagIngestDocument],
    existing: dict[str, RagDocument],
) -> list[RagIngestDocument]:
    pending: list[RagIngestDocument] = []
    for document in documents:
        current = existing.get(document.document_id)
        if (
            current is not None
            and current.review_status == "approved"
            and current.retired_at is None
            and current.checksum == document.checksum
        ):
            continue
        pending.append(document)
    return pending


def _import_batches(
    settings: Settings,
    database: Database,
    documents: list[RagIngestDocument],
    *,
    manifest_version: str,
    batch_size: int,
) -> list[str]:
    ingestion_ids: list[str] = []
    for offset in range(0, len(documents), batch_size):
        batch = documents[offset : offset + batch_size]
        payload = RagIngestRequest(manifest_version=manifest_version, documents=batch)
        session = database.session()
        try:
            begin_write_transaction(session, database.engine)
            accepted = ingest_contract(
                settings,
                session,
                payload,
                owner_key=IMPORT_OWNER_KEY,
            )
            session.commit()
            ingestion_ids.append(accepted.ingestion_id)
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
    return ingestion_ids


def _database_summary(
    database: Database,
    documents: list[RagIngestDocument],
) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    with database.session() as session:
        current = _load_formal_documents(session)
        current_ids = [document.document_id for document in current.values()]
        chunks = (
            list(
                session.scalars(
                    select(RagChunk)
                    .join(RagDocument, RagDocument.document_id == RagChunk.document_id)
                    .where(RagDocument.document_id.in_(current_ids))
                ).all()
            )
            if current_ids
            else []
        )
        ingestion_count = len(
            list(
                session.scalars(
                    select(RagIngestion).where(RagIngestion.owner_key == IMPORT_OWNER_KEY)
                ).all()
            )
        )
    chunks_by_document = Counter(chunk.document_id for chunk in chunks)
    for expected in documents:
        actual = current.get(expected.document_id)
        if actual is None:
            errors.append(f"database missing document {expected.document_id}")
            continue
        if actual.checksum != expected.checksum:
            errors.append(f"database checksum mismatch for {expected.document_id}")
        if actual.review_status != "approved" or actual.retired_at is not None:
            errors.append(f"database document is not current/approved: {expected.document_id}")
        if chunks_by_document[actual.document_id] < 1:
            errors.append(f"database document has no chunks: {expected.document_id}")
    return (
        {
            "document_count": len(current),
            "chunk_count": len(chunks),
            "ingestion_count": ingestion_count,
        },
        errors,
    )


def _verify_queries(database: Database, settings: Settings) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    passed = 0
    with database.session() as session:
        for spec in VERIFY_QUERIES:
            payload = RagSearchRequest(
                query=spec["query"],
                filters=RagSearchFilters(**spec["filters"]),
                top_k=3,
                allow_fallback=True,
            )
            response = search_contract(
                settings,
                session,
                payload,
                device_scope_id="local_kb_import_verification",
            )
            hit = (
                response.provider == "local_bm25"
                and response.retrieval_mode == "local"
                and bool(response.results)
            )
            passed += int(hit)
            results.append(
                {
                    "name": spec["name"],
                    "query": spec["query"],
                    "passed": hit,
                    "hit_count": len(response.results),
                    "top_titles": [item.title for item in response.results],
                    "index_version": response.index_version,
                    "latency_ms": response.latency_ms,
                }
            )
    return {
        "passed": passed,
        "total": len(VERIFY_QUERIES),
        "valid": passed == len(VERIFY_QUERIES),
        "results": results,
    }


def run_import(
    *,
    input_path: Path,
    manifest_path: Path | None,
    database_url: str | None,
    manifest_version: str,
    batch_size: int,
    dry_run: bool,
    verify_queries: bool,
) -> tuple[dict[str, Any], int]:
    errors: list[str] = []
    if not 1 <= batch_size <= MAX_BATCH_SIZE:
        errors.append(f"batch_size must be between 1 and {MAX_BATCH_SIZE}")
    if not manifest_version.strip() or len(manifest_version.strip()) > 80:
        errors.append("manifest_version must contain 1-80 characters")
    if errors:
        return {"valid": False, "dry_run": dry_run, "errors": errors}, 2

    settings = _settings_for_database(database_url)
    try:
        documents, manifest_verified = load_approved_documents(
            input_path,
            manifest_path,
            settings=settings,
        )
    except ImportDatasetError as exc:
        return {
            "valid": False,
            "dry_run": dry_run,
            "error_count": len(exc.errors),
            "errors": exc.errors[:50],
        }, 2

    planned_chunks = sum(
        len(
            _split_chunks(
                document.content_text,
                settings.max_rag_chunk_chars,
                settings.rag_chunk_overlap_chars,
            )
        )
        for document in documents
    )
    base_output: dict[str, Any] = {
        "valid": True,
        "dry_run": dry_run,
        "manifest_verified": manifest_verified,
        "documents": len(documents),
        "planned_chunks": planned_chunks,
        "batches": (len(documents) + batch_size - 1) // batch_size,
        "batch_size": batch_size,
        "manifest_version": manifest_version,
    }
    if dry_run:
        return {
            **base_output,
            "imported_this_run": 0,
            "already_imported": 0,
            "queries": None,
        }, 0

    database = Database(settings)
    try:
        database.init()
        with database.session() as session:
            existing = _load_formal_documents(session)
        pending = _pending_documents(documents, existing)
        ingestion_ids = _import_batches(
            settings,
            database,
            pending,
            manifest_version=manifest_version,
            batch_size=batch_size,
        )
        database_summary, database_errors = _database_summary(database, documents)
        query_summary = (
            _verify_queries(database, settings)
            if verify_queries
            else {"passed": 0, "total": 0, "valid": True, "results": []}
        )
        valid = not database_errors and query_summary["valid"]
        output = {
            **base_output,
            "valid": valid,
            "imported_this_run": len(pending),
            "already_imported": len(documents) - len(pending),
            "ingestion_ids": ingestion_ids,
            "database": database_summary,
            "queries": query_summary,
            "errors": database_errors,
        }
        return output, 0 if valid else 1
    finally:
        database.dispose()


def _safe_error(exc: Exception) -> str:
    text = re.sub(r"://([^:@/\s]+):([^@/\s]+)@", r"://\1:***@", str(exc))
    return f"{type(exc).__name__}: {text}"[:500]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Import the reviewed national tourism KB into the local BM25 index."
    )
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--database-url")
    parser.add_argument("--manifest-version", default=DEFAULT_MANIFEST_VERSION)
    parser.add_argument("--batch-size", type=int, default=MAX_BATCH_SIZE)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--skip-query-check", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    input_path = args.input.resolve()
    manifest_path = args.manifest.resolve() if args.manifest else None
    if manifest_path is None and input_path == DEFAULT_INPUT.resolve():
        manifest_path = DEFAULT_MANIFEST.resolve()
    try:
        payload, code = run_import(
            input_path=input_path,
            manifest_path=manifest_path,
            database_url=args.database_url,
            manifest_version=args.manifest_version,
            batch_size=args.batch_size,
            dry_run=args.dry_run,
            verify_queries=not args.skip_query_check,
        )
    except Exception as exc:  # noqa: BLE001
        _print({"valid": False, "dry_run": args.dry_run, "error": _safe_error(exc)})
        return 1
    _print(payload)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
