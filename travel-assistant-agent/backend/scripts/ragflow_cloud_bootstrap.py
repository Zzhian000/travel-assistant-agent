from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.config import Settings  # noqa: E402
from app.providers import RAGFlowClient  # noqa: E402
from app.textutil import sha256_text  # noqa: E402


def _print(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _read_manifest(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8-sig").strip()
    if not text:
        return []
    if text.startswith("["):
        parsed = json.loads(text)
        if not isinstance(parsed, list):
            raise ValueError("manifest JSON root must be an array")
        return [item for item in parsed if isinstance(item, dict)]
    documents: list[dict[str, Any]] = []
    for line_number, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError(f"line {line_number}: JSON object required")
        documents.append(parsed)
    return documents


def _required_fields(row: dict[str, Any]) -> list[str]:
    missing = [name for name in ("document_id", "title") if not str(row.get(name) or "").strip()]
    if not str(row.get("content_text") or row.get("content") or "").strip():
        missing.append("content_text")
    if not str(row.get("source_uri") or row.get("source") or "").strip():
        missing.append("source_uri")
    return missing


def _validate_documents(rows: list[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    seen: set[str] = set()
    unapproved_lines: list[int] = []
    for index, row in enumerate(rows, start=1):
        missing = _required_fields(row)
        if missing:
            errors.append(f"line {index}: missing required fields: {', '.join(missing)}")
        document_id = str(row.get("document_id") or "").strip()
        if document_id and document_id in seen:
            errors.append(f"line {index}: duplicate document_id: {document_id}")
        seen.add(document_id)
        checksum = str(row.get("checksum") or "").strip()
        content = str(row.get("content_text") or row.get("content") or "").strip()
        if checksum and checksum != f"sha256:{sha256_text(content)}":
            errors.append(f"line {index}: checksum mismatch for {document_id or '<missing>'}")
        review_status = str(row.get("review_status") or "").strip()
        if review_status != "approved":
            unapproved_lines.append(index)
        else:
            if not str(row.get("reviewer") or "").strip():
                errors.append(f"line {index}: approved document requires reviewer")
            if not str(row.get("reviewed_at") or "").strip():
                errors.append(f"line {index}: approved document requires reviewed_at")
    if unapproved_lines:
        first_lines = ", ".join(str(line) for line in unapproved_lines[:10])
        suffix = ", ..." if len(unapproved_lines) > 10 else ""
        errors.append(
            f"{len(unapproved_lines)} documents have review_status other than approved "
            f"(lines {first_lines}{suffix}); review them and run the national KB approve "
            "command before upload"
        )
    return errors


def _normalize_document(
    row: dict[str, Any],
    *,
    manifest_version: str,
    now: datetime,
) -> dict[str, Any]:
    document_id = str(row["document_id"]).strip()
    content = str(row.get("content_text") or row.get("content") or "").strip()
    source = str(row.get("source_uri") or row.get("source") or "").strip()
    title = str(row["title"]).strip()
    categories = row.get("categories") or row.get("tags") or ["national_tourism"]
    if isinstance(categories, str):
        categories = [categories]
    tags = row.get("tags") or categories
    if isinstance(tags, str):
        tags = [tags]
    source_ids = row.get("source_ids") or []
    if isinstance(source_ids, str):
        source_ids = [source_ids]
    version = str(row.get("document_version") or 1)
    valid_from = str(row.get("valid_from") or now.isoformat().replace("+00:00", "Z"))
    valid_until = str(
        row.get("valid_until") or (now + timedelta(days=370)).isoformat().replace("+00:00", "Z")
    )
    supplied_metadata = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    metadata = {
        "logical_document_id": document_id,
        "document_version": version,
        "checksum": row.get("checksum") or f"sha256:{sha256_text(content)}",
        "manifest_version": row.get("manifest_version") or manifest_version,
        "title": title,
        "source_uri": source,
        "source_ids": [str(item) for item in source_ids],
        "source_class": row.get("source_class") or "official",
        "authority": row.get("authority") or "official",
        "license": row.get("license") or "Official-Public-Information",
        "publisher": row.get("publisher") or "官方公开资料",
        "language": row.get("language") or "zh-CN",
        "reviewer": str(row["reviewer"]).strip(),
        "reviewed_at": str(row["reviewed_at"]).strip(),
        "freshness": row.get("freshness") or "static_reference",
        "tags": [str(item) for item in tags],
        "retrieved_at": row.get("retrieved_at") or valid_from,
        "valid_from": valid_from,
        "valid_until": valid_until,
        "city_codes": row.get("city_codes") or [],
        "region_codes": row.get("region_codes") or [],
        "categories": categories,
        "entity_ids": row.get("entity_ids") or [],
        **supplied_metadata,
    }
    return {
        "document_id": document_id,
        "title": title,
        "content": content,
        "source": source,
        "tags": [str(item) for item in tags],
        "version": str(row.get("manifest_version") or manifest_version),
        "metadata": metadata,
    }


def _settings_with_dataset(dataset_id: str | None) -> Settings:
    settings = Settings()
    overrides: dict[str, Any] = {"rag_provider": "ragflow"}
    if dataset_id:
        overrides["ragflow_dataset_id"] = dataset_id
    return settings.model_copy(update=overrides)


def _state_path(value: str | None) -> Path:
    return Path(value) if value else BACKEND / "data" / "ragflow-ingest-state.json"


def _load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"documents": {}}
    parsed = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict) or not isinstance(parsed.get("documents"), dict):
        raise ValueError("state file must contain a documents object")
    return parsed


def _save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def _state_receipt_matches(
    state: dict[str, Any],
    document: dict[str, Any],
    dataset_id: str,
) -> bool:
    receipt = state.get("documents", {}).get(document.get("document_id"))
    metadata = document.get("metadata") or {}
    return bool(
        isinstance(receipt, dict)
        and receipt.get("dataset_id") == dataset_id
        and receipt.get("manifest_version") == metadata.get("manifest_version")
        and receipt.get("checksum") == metadata.get("checksum")
    )


def _client(args: argparse.Namespace) -> tuple[Settings, RAGFlowClient]:
    settings = _settings_with_dataset(getattr(args, "dataset_id", None))
    if not settings.ragflow_base_url or not settings.ragflow_api_key:
        raise ValueError("RAGFLOW_BASE_URL and RAGFLOW_API_KEY are required for cloud mode")
    return settings, RAGFlowClient(settings)


def command_doctor(args: argparse.Namespace) -> int:
    settings = Settings()
    summary = {
        "provider": settings.rag_provider,
        "base_url_configured": bool(settings.ragflow_base_url),
        "api_key_configured": bool(settings.ragflow_api_key),
        "dataset_id_configured": bool(settings.ragflow_dataset_id),
        "assistant_id_configured": bool(settings.ragflow_assistant_id),
        "dry_run": args.dry_run,
    }
    if args.dry_run:
        _print(summary)
        return 0
    _, client = _client(args)
    probe = client.probe(timeout_seconds=min(5.0, settings.ragflow_timeout_seconds))
    _print({**summary, "probe": probe})
    return 0 if probe.get("healthy") else 1


def command_create_dataset(args: argparse.Namespace) -> int:
    try:
        parser_config = json.loads(args.parser_config) if args.parser_config else None
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid --parser-config JSON: {exc}") from exc
    if args.dry_run:
        _print(
            {
                "dry_run": True,
                "name": args.name,
                "embedding_model": args.embedding_model,
                "parser_id": args.parser_id,
                "parse_type": args.parse_type,
                "language": args.language,
                "api_style": args.api_style,
                "chunk_method": args.chunk_method,
                "parser_config": parser_config,
            }
        )
        return 0
    _, client = _client(args)
    result = client.create_dataset(
        name=args.name,
        embedding_model=args.embedding_model,
        parser_id=args.parser_id,
        parse_type=args.parse_type,
        language=args.language,
        parser_config=parser_config,
        description=args.description,
        api_style=args.api_style,
        chunk_method=args.chunk_method,
    )
    _print({"created": True, **result})
    return 0


def command_ingest(args: argparse.Namespace) -> int:
    input_path = Path(args.input)
    try:
        rows = _read_manifest(input_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        _print({"dry_run": args.dry_run, "valid": False, "errors": [str(exc)]})
        return 2
    errors = _validate_documents(rows)
    if errors:
        _print(
            {
                "dry_run": args.dry_run,
                "valid": False,
                "documents": len(rows),
                "error_count": len(errors),
                "errors": errors[:50],
            }
        )
        return 2
    rows = rows[: args.limit] if args.limit is not None else rows
    if args.dry_run:
        _print(
            {
                "dry_run": True,
                "valid": True,
                "documents": len(rows),
                "input": str(input_path),
                "batch_size": args.batch_size,
                "state_file": str(_state_path(args.state_file)),
            }
        )
        return 0

    settings, client = _client(args)
    dataset_id = args.dataset_id or settings.ragflow_dataset_id
    if not dataset_id:
        raise ValueError("--dataset-id or RAGFLOW_DATASET_ID is required")
    state_path = _state_path(args.state_file)
    state = _load_state(state_path)
    now = datetime.now(UTC)
    normalized = [
        _normalize_document(row, manifest_version=args.manifest_version, now=now) for row in rows
    ]
    pending = [
        document
        for document in normalized
        if not _state_receipt_matches(state, document, dataset_id)
    ]
    completed_now: list[dict[str, Any]] = []
    for offset in range(0, len(pending), max(1, args.batch_size)):
        batch = pending[offset : offset + max(1, args.batch_size)]
        result = client.ingest_batch(
            batch,
            dataset_id=dataset_id,
            poll_interval_seconds=args.poll_interval,
            timeout_seconds=args.timeout,
        )
        batch_by_id = {document["document_id"]: document for document in batch}
        for item in result["documents"]:
            source_document = batch_by_id[item["document_id"]]
            state["documents"][item["document_id"]] = {
                "remote_document_id": item["remote_document_id"],
                "filename": item["filename"],
                "dataset_id": dataset_id,
                "manifest_version": args.manifest_version,
                "checksum": source_document["metadata"]["checksum"],
                "completed_at": datetime.now(UTC).isoformat(),
            }
            completed_now.append(
                {
                    "document_id": item["document_id"],
                    "remote_document_id": item["remote_document_id"],
                    "parse_run": item["parse_state"].get("run"),
                    "progress": item["parse_state"].get("progress"),
                }
            )
        _save_state(state_path, state)
    _print(
        {
            "completed": True,
            "dataset_id": dataset_id,
            "input_documents": len(rows),
            "already_completed": len(rows) - len(pending),
            "completed_this_run": len(completed_now),
            "state_file": str(state_path),
            "documents": completed_now,
        }
    )
    return 0


def command_verify_search(args: argparse.Namespace) -> int:
    settings, client = _client(args)
    query = args.query
    body = {
        "database_url": str(settings.database_url),
        "app_mode": settings.app_mode,
        "rag_provider": "ragflow",
        "ragflow_base_url": settings.ragflow_base_url,
        "ragflow_api_key": settings.ragflow_api_key,
        "ragflow_dataset_id": args.dataset_id or settings.ragflow_dataset_id,
        "ragflow_assistant_id": settings.ragflow_assistant_id,
        "ragflow_timeout_seconds": settings.ragflow_timeout_seconds,
    }
    if args.dataset_id:
        settings = Settings(**body)
        client = RAGFlowClient(settings)
    probe = client.probe(timeout_seconds=min(5.0, settings.ragflow_timeout_seconds))
    items = client.search(query, args.top_k, {}) if probe["healthy"] else []
    _print(
        {
            "query": query,
            "probe": probe,
            "result_count": len(items),
            "results": [
                {
                    "document_id": item.get("logical_document_id") or item.get("document_id"),
                    "chunk_id": item.get("chunk_id"),
                    "title": item.get("title"),
                    "score": item.get("score"),
                    "source": item.get("source_uri"),
                    "freshness": item.get("freshness"),
                }
                for item in items
            ],
        }
    )
    return 0 if probe["healthy"] and items else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Bootstrap and ingest the controlled national tourism knowledge base into RAGFlow Cloud."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    doctor = subparsers.add_parser("doctor", help="check RAGFlow cloud configuration/connectivity")
    doctor.add_argument("--dry-run", action="store_true")
    doctor.add_argument("--dataset-id")
    doctor.set_defaults(handler=command_doctor)

    create = subparsers.add_parser("create-dataset", help="create a cloud RAGFlow dataset")
    create.add_argument("--name", required=True)
    create.add_argument("--embedding-model", default="")
    create.add_argument("--parser-id", default="general")
    create.add_argument("--parse-type", type=int, default=1)
    create.add_argument("--language", default="Chinese")
    create.add_argument("--parser-config", default="")
    create.add_argument("--description", default="全国重点旅游资源知识库")
    create.add_argument("--api-style", choices=["v1.1", "legacy"], default="v1.1")
    create.add_argument("--chunk-method", default=None)
    create.add_argument("--dataset-id")
    create.add_argument("--dry-run", action="store_true")
    create.set_defaults(handler=command_create_dataset)

    ingest = subparsers.add_parser(
        "ingest", help="upload, parse, embed and approve a JSONL manifest"
    )
    ingest.add_argument("--input", required=True)
    ingest.add_argument("--dataset-id")
    ingest.add_argument("--batch-size", type=int, default=20)
    ingest.add_argument("--limit", type=int)
    ingest.add_argument("--manifest-version", default="national-tourism-v1")
    ingest.add_argument("--state-file")
    ingest.add_argument("--poll-interval", type=float, default=2.0)
    ingest.add_argument("--timeout", type=float, default=900.0)
    ingest.add_argument("--dry-run", action="store_true")
    ingest.set_defaults(handler=command_ingest)

    verify = subparsers.add_parser("verify-search", help="probe and run one retrieval query")
    verify.add_argument("--query", required=True)
    verify.add_argument("--dataset-id")
    verify.add_argument("--top-k", type=int, default=5)
    verify.set_defaults(handler=command_verify_search)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except httpx.HTTPStatusError as exc:
        _print({"ok": False, "error": f"ragflow_http_{exc.response.status_code}"})
        return 1
    except httpx.HTTPError as exc:
        _print({"ok": False, "error": f"ragflow_network_error:{type(exc).__name__}"})
        return 1
    except (RuntimeError, ValueError, TimeoutError) as exc:
        _print({"ok": False, "error": str(exc)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
