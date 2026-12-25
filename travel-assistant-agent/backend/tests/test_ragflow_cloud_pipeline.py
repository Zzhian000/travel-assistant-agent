from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

import app.providers as providers
from app.config import Settings
from app.providers import RAGFlowClient

BACKEND = Path(__file__).resolve().parent.parent
SCRIPT = BACKEND / "scripts" / "ragflow_cloud_bootstrap.py"


class _Response:
    def __init__(self, payload: Any, *, status_code: int = 200) -> None:
        self.payload = payload
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"http_{self.status_code}")

    def json(self) -> Any:
        return self.payload


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": f"sqlite:///{tmp_path / 'cloud.db'}",
        "app_mode": "live",
        "llm_provider": "deterministic_local",
        "map_provider": "local_demo",
        "weather_provider": "local_demo",
        "rag_provider": "ragflow",
        "ragflow_base_url": "https://ragflow.example.invalid",
        "ragflow_api_key": "test-ragflow-secret",
        "ragflow_dataset_id": "dataset-existing",
    }
    values.update(overrides)
    return Settings(**values)


def test_create_dataset_posts_cloud_parser_and_embedding_configuration(tmp_path, monkeypatch):
    captured: dict[str, Any] = {}

    def fake_post(url: str, **kwargs: Any):
        captured["url"] = url
        captured.update(kwargs)
        return _Response({"code": 0, "data": {"id": "dataset-new", "name": "全国旅游"}})

    monkeypatch.setattr(providers.httpx, "post", fake_post)
    client = RAGFlowClient(_settings(tmp_path, ragflow_dataset_id=None))
    result = client.create_dataset(
        name="全国旅游",
        embedding_model="bge-m3",
        parser_id="general",
        language="Chinese",
        parser_config={"chunk_token_num": 512, "delimiter": "\n"},
        description="全国重点旅游资源",
    )

    assert result["dataset_id"] == "dataset-new"
    assert captured["url"] == "https://ragflow.example.invalid/api/v1/datasets"
    assert captured["headers"]["Authorization"] == "Bearer test-ragflow-secret"
    assert captured["json"] == {
        "name": "全国旅游",
        "description": "全国重点旅游资源",
        "language": "Chinese",
        "embedding_model": "bge-m3",
        "parse_type": 1,
        "parser_id": "general",
        "permission": "me",
        "parser_config": {"chunk_token_num": 512, "delimiter": "\n"},
    }


def test_wait_for_documents_polls_async_parse_to_completion(tmp_path, monkeypatch):
    responses = [
        [{"id": "doc-1", "run": "RUNNING", "progress": 0.4}],
        [{"id": "doc-1", "run": "DONE", "progress": 1.0}],
    ]
    calls: list[dict[str, Any]] = []

    def fake_get(url: str, **kwargs: Any):
        calls.append({"url": url, **kwargs})
        if kwargs.get("params", {}).get("id"):
            return _Response({"code": 0, "data": {"docs": responses[min(len(calls) - 1, 1)]}})
        return _Response({"code": 0, "data": {"docs": responses[-1]}})

    monkeypatch.setattr(providers.httpx, "get", fake_get)
    client = RAGFlowClient(_settings(tmp_path))
    states = client.wait_for_documents(
        "dataset-existing",
        ["doc-1"],
        poll_interval_seconds=0.0,
        timeout_seconds=2.0,
    )

    assert states["doc-1"]["run"] == "DONE"
    assert all(call["params"]["id"] == "doc-1" for call in calls)
    assert all(call["params"]["page_size"] == 10 for call in calls)


def test_wait_for_documents_fails_fast_when_ragflow_parse_errors(tmp_path, monkeypatch):
    def fake_get(url: str, **kwargs: Any):
        return _Response(
            {
                "code": 0,
                "data": {
                    "docs": [
                        {
                            "id": "doc-bad",
                            "run": "FAIL",
                            "progress": -1,
                            "progress_msg": "unsupported parser",
                        }
                    ]
                },
            }
        )

    monkeypatch.setattr(providers.httpx, "get", fake_get)
    client = RAGFlowClient(_settings(tmp_path))
    with pytest.raises(RuntimeError, match="ragflow_parse_failed:doc-bad"):
        client.wait_for_documents(
            "dataset-existing",
            ["doc-bad"],
            poll_interval_seconds=0.0,
            timeout_seconds=2.0,
        )


def test_ingest_batch_uploads_parses_waits_and_approves_verified_metadata(tmp_path, monkeypatch):
    remote: dict[str, dict[str, Any]] = {
        "remote-1": {
            "id": "remote-1",
            "name": "doc_abc_1.md",
            "run": "UNSTART",
            "progress": 0.0,
            "document_metadata": {},
        },
        "remote-2": {
            "id": "remote-2",
            "name": "doc_def_2.md",
            "run": "UNSTART",
            "progress": 0.0,
            "document_metadata": {},
        },
    }
    uploaded_names: list[str] = []
    post_urls: list[str] = []
    metadata_updates: list[list[dict[str, Any]]] = []
    poll_count = 0

    def fake_post(url: str, **kwargs: Any):
        nonlocal poll_count
        post_urls.append(url)
        if url.endswith("/documents"):
            for field, value in kwargs["files"]:
                assert field == "file"
                uploaded_names.append(value[0])
            return _Response(
                {
                    "code": 0,
                    "data": [{"id": "remote-1"}, {"id": "remote-2"}],
                }
            )
        if url.endswith("/chunks"):
            poll_count = 0
            return _Response({"code": 0})
        if url.endswith("/metadata/update"):
            document_ids = kwargs["json"]["selector"]["document_ids"]
            metadata_updates.append(kwargs["json"]["updates"])
            metadata = {item["key"]: item["value"] for item in kwargs["json"]["updates"]}
            for document_id in document_ids:
                remote[document_id]["document_metadata"] = dict(metadata)
            return _Response(
                {
                    "code": 0,
                    "data": {"updated": len(document_ids), "matched_docs": len(document_ids)},
                }
            )
        raise AssertionError(f"unexpected POST {url}")

    def fake_get(url: str, **kwargs: Any):
        nonlocal poll_count
        document_id = kwargs["params"]["id"]
        if remote[document_id]["run"] == "UNSTART":
            poll_count += 1
            if poll_count >= 2:
                for item in remote.values():
                    item.update({"run": "DONE", "progress": 1.0})
        return _Response({"code": 0, "data": {"docs": [dict(remote[document_id])]}})

    monkeypatch.setattr(providers.httpx, "post", fake_post)
    monkeypatch.setattr(providers.httpx, "get", fake_get)
    client = RAGFlowClient(_settings(tmp_path))
    documents = [
        {
            "document_id": "doc_abc_1",
            "title": "南京博物院",
            "content": "国家一级博物馆基础资料。",
            "source": "https://example.invalid/nanjing",
            "tags": ["博物馆", "南京"],
            "version": "2026-12-25",
            "metadata": {
                "logical_document_id": "doc_abc_1",
                "document_version": "1",
                "checksum": "sha256:" + "a" * 64,
                "manifest_version": "national-2026-12-25",
                "title": "南京博物院",
                "source_uri": "https://example.invalid/nanjing",
                "source_class": "official",
                "authority": "official",
                "license": "Official-Public-Information",
                "publisher": "南京博物院",
                "language": "zh-CN",
                "reviewer": "controlled-ingest",
                "retrieved_at": "2026-12-25T00:00:00Z",
                "valid_from": "2026-12-25T00:00:00Z",
                "valid_until": "2027-12-31T23:59:59Z",
                "city_codes": ["CN-320100"],
                "region_codes": ["CN-320000"],
                "categories": ["museum"],
                "entity_ids": ["museum-nanjing"],
            },
        },
        {
            "document_id": "doc_def_2",
            "title": "夫子庙秦淮风光带",
            "content": "国家5A级旅游景区基础资料。",
            "source": "https://example.invalid/confucius",
            "tags": ["5A", "南京"],
            "version": "2026-12-25",
            "metadata": {
                "logical_document_id": "doc_def_2",
                "document_version": "1",
                "checksum": "sha256:" + "b" * 64,
                "manifest_version": "national-2026-12-25",
                "title": "夫子庙秦淮风光带",
                "source_uri": "https://example.invalid/confucius",
                "source_class": "official",
                "authority": "official",
                "license": "Official-Public-Information",
                "publisher": "文化和旅游部",
                "language": "zh-CN",
                "reviewer": "controlled-ingest",
                "retrieved_at": "2026-12-25T00:00:00Z",
                "valid_from": "2026-12-25T00:00:00Z",
                "valid_until": "2027-12-31T23:59:59Z",
                "city_codes": ["CN-320100"],
                "region_codes": ["CN-320000"],
                "categories": ["5a_scenic_area"],
                "entity_ids": ["scenic-nanjing-confucius"],
            },
        },
    ]

    result = client.ingest_batch(
        documents,
        dataset_id="dataset-existing",
        poll_interval_seconds=0.0,
        timeout_seconds=2.0,
    )

    assert uploaded_names == ["doc_abc_1.md", "doc_def_2.md"]
    assert (
        post_urls.count(
            "https://ragflow.example.invalid/api/v1/datasets/dataset-existing/documents"
        )
        == 1
    )
    assert (
        post_urls.count("https://ragflow.example.invalid/api/v1/datasets/dataset-existing/chunks")
        == 1
    )
    assert [item["document_id"] for item in result["documents"]] == [
        "doc_abc_1",
        "doc_def_2",
    ]
    assert all(item["parse_state"]["run"] == "DONE" for item in result["documents"])
    assert all(item["metadata_verified"] for item in result["documents"])
    assert remote["remote-1"]["document_metadata"]["review_status"] == "approved"
    assert remote["remote-2"]["document_metadata"]["status"] == "approved"
    assert metadata_updates
    assert all("value_type" not in item for update in metadata_updates for item in update)
    assert all(
        item["valueType"] in {"list", "number", "string"}
        for update in metadata_updates
        for item in update
    )


def test_search_fetches_document_metadata_when_ragflow_chunk_omits_it(tmp_path, monkeypatch):
    metadata = {
        "logical_document_id": "doc-real",
        "document_version": "3",
        "checksum": "sha256:" + "a" * 64,
        "manifest_version": "national-tourism-v1",
        "source_uri": "https://official.example/guide",
        "source_class": "official",
        "authority": "official",
        "review_status": "approved",
        "reviewer": "项目负责人",
        "reviewed_at": "2026-12-25T01:00:00Z",
        "license": "Official-Public-Information",
        "publisher": "官方公开资料",
        "language": "zh-CN",
        "title": "Official Guide",
        "city_codes": ["320100"],
        "region_codes": ["32"],
        "categories": ["museum"],
        "entity_ids": ["museum-1"],
        "retrieved_at": "2026-12-25T00:00:00Z",
        "valid_from": "2026-12-25T00:00:00Z",
        "valid_until": "2027-12-31T23:59:59Z",
    }

    def fake_post(url: str, **kwargs: Any):
        assert url.endswith("/api/v1/retrieval")
        return _Response(
            {
                "code": 0,
                "data": {
                    "search_id": "search-1",
                    "chunks": [
                        {
                            "id": "chunk-1",
                            "document_id": "doc-real",
                            "document_keyword": "doc_real.md",
                            "content": "南京国家一级博物馆。",
                            "similarity": 0.91,
                        }
                    ],
                },
            }
        )

    def fake_get(url: str, **kwargs: Any):
        assert url.endswith("/api/v1/datasets/dataset-existing/documents")
        assert kwargs["params"]["id"] == "doc-real"
        return _Response(
            {
                "code": 0,
                "data": {
                    "docs": [
                        {
                            "id": "doc-real",
                            "name": "doc_real.md",
                            "meta_fields": metadata,
                        }
                    ]
                },
            }
        )

    monkeypatch.setattr(providers.httpx, "post", fake_post)
    monkeypatch.setattr(providers.httpx, "get", fake_get)
    items = RAGFlowClient(_settings(tmp_path)).search("南京博物馆", 5, {})

    assert len(items) == 1
    assert items[0]["logical_document_id"] == "doc-real"
    assert items[0]["metadata_verified"] is True
    assert items[0]["city_codes"] == ["320100"]


def test_cli_ingest_dry_run_validates_jsonl_without_cloud_credentials(tmp_path):
    manifest = tmp_path / "national.jsonl"
    rows = [
        {
            "document_id": "doc_1",
            "title": "故宫博物院",
            "content_text": "国家5A级旅游景区基础资料。",
            "source_uri": "https://example.invalid/gugong",
            "review_status": "approved",
            "reviewer": "项目负责人",
            "reviewed_at": "2026-12-25T01:00:00Z",
        },
        {
            "document_id": "doc_2",
            "title": "天坛公园",
            "content_text": "国家5A级旅游景区基础资料。",
            "source_uri": "https://example.invalid/tiantan",
            "review_status": "approved",
            "reviewer": "项目负责人",
            "reviewed_at": "2026-12-25T01:00:00Z",
        },
    ]
    manifest.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )
    environment = os.environ.copy()
    for key in (
        "RAGFLOW_BASE_URL",
        "RAGFLOW_API_KEY",
        "RAGFLOW_DATASET_ID",
        "RAGFLOW_ASSISTANT_ID",
    ):
        environment.pop(key, None)

    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "ingest",
            "--input",
            str(manifest),
            "--dry-run",
        ],
        cwd=BACKEND,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert payload["dry_run"] is True
    assert payload["documents"] == 2
    assert payload["valid"] is True


def test_cli_ingest_dry_run_rejects_missing_required_fields(tmp_path):
    manifest = tmp_path / "invalid.jsonl"
    manifest.write_text(
        json.dumps({"document_id": "doc_bad"}, ensure_ascii=False), encoding="utf-8"
    )
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "ingest",
            "--input",
            str(manifest),
            "--dry-run",
        ],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )

    assert result.returncode == 2
    assert "missing required fields" in result.stdout.lower()


def test_cli_ingest_dry_run_rejects_unreviewed_draft_content(tmp_path):
    manifest = tmp_path / "draft.jsonl"
    manifest.write_text(
        json.dumps(
            {
                "document_id": "doc_draft",
                "title": "待复核景点",
                "content_text": "尚未完成人工复核。",
                "source_uri": "https://example.invalid/draft",
                "review_status": "draft",
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "ingest",
            "--input",
            str(manifest),
            "--dry-run",
        ],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )

    assert result.returncode == 2
    payload = json.loads(result.stdout)
    assert payload["valid"] is False
    assert any("review_status" in error and "approved" in error for error in payload["errors"])


def test_cli_ingest_dry_run_rejects_stale_checksum(tmp_path):
    manifest = tmp_path / "stale.jsonl"
    manifest.write_text(
        json.dumps(
            {
                "document_id": "doc_stale",
                "title": "已修改但未重新生成的文档",
                "content_text": "内容已经被改动。",
                "source_uri": "https://example.invalid/stale",
                "review_status": "approved",
                "reviewer": "项目负责人",
                "reviewed_at": "2026-12-25T01:00:00Z",
                "checksum": "sha256:" + "0" * 64,
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "ingest",
            "--input",
            str(manifest),
            "--dry-run",
        ],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )

    assert result.returncode == 2
    payload = json.loads(result.stdout)
    assert payload["valid"] is False
    assert any("checksum mismatch" in error for error in payload["errors"])


def test_normalized_cloud_metadata_preserves_national_source_and_freshness_fields():
    module_spec = spec_from_file_location("ragflow_cloud_bootstrap_test_module", SCRIPT)
    assert module_spec and module_spec.loader
    module = module_from_spec(module_spec)
    sys.modules[module_spec.name] = module
    module_spec.loader.exec_module(module)
    row = {
        "document_id": "museum_1",
        "title": "国家一级博物馆｜示例博物馆",
        "content_text": "博物馆静态参考资料。",
        "source_uri": "https://example.invalid/museum",
        "source_ids": ["SOURCE-NCHA-MUSEUMS"],
        "review_status": "approved",
        "reviewer": "项目负责人",
        "reviewed_at": "2026-12-25T01:00:00Z",
        "freshness": "static_reference",
        "categories": ["museum"],
        "tags": ["一级博物馆", "museum"],
        "valid_from": "2026-12-25T00:00:00Z",
        "valid_until": "2027-06-30T23:59:59Z",
    }

    normalized = module._normalize_document(
        row,
        manifest_version="national-tourism-v1",
        now=datetime(2026, 12, 25, tzinfo=UTC),
    )

    metadata = normalized["metadata"]
    assert metadata["source_ids"] == ["SOURCE-NCHA-MUSEUMS"]
    assert metadata["freshness"] == "static_reference"
    assert metadata["reviewer"] == "项目负责人"
    assert metadata["reviewed_at"] == "2026-12-25T01:00:00Z"
    assert metadata["tags"] == ["一级博物馆", "museum"]


def test_doctor_returns_failure_when_cloud_probe_is_unhealthy(monkeypatch):
    module_spec = spec_from_file_location("ragflow_cloud_bootstrap_doctor_module", SCRIPT)
    assert module_spec and module_spec.loader
    module = module_from_spec(module_spec)
    sys.modules[module_spec.name] = module
    module_spec.loader.exec_module(module)
    settings = SimpleNamespace(
        rag_provider="ragflow",
        ragflow_base_url="https://cloud.example.invalid",
        ragflow_api_key="configured",
        ragflow_dataset_id="dataset-1",
        ragflow_assistant_id=None,
        ragflow_timeout_seconds=60,
    )
    client = SimpleNamespace(
        probe=lambda timeout_seconds: {
            "healthy": False,
            "code": "RAGFLOW_PROBE_FAILED",
            "latency_ms": 1,
        }
    )
    monkeypatch.setattr(module, "Settings", lambda: settings)
    monkeypatch.setattr(module, "_client", lambda args: (settings, client))

    result = module.command_doctor(SimpleNamespace(dry_run=False, dataset_id=None))

    assert result == 1


def test_verify_search_returns_failure_when_healthy_probe_has_no_hits(monkeypatch):
    module_spec = spec_from_file_location("ragflow_cloud_bootstrap_search_module", SCRIPT)
    assert module_spec and module_spec.loader
    module = module_from_spec(module_spec)
    sys.modules[module_spec.name] = module
    module_spec.loader.exec_module(module)
    settings = SimpleNamespace(
        database_url="sqlite:///tmp.db",
        app_mode="live",
        ragflow_base_url="https://cloud.example.invalid",
        ragflow_api_key="configured",
        ragflow_dataset_id="dataset-1",
        ragflow_assistant_id=None,
        ragflow_timeout_seconds=60,
    )
    client = SimpleNamespace(
        probe=lambda timeout_seconds: {
            "healthy": True,
            "code": "RAGFLOW_READY",
            "latency_ms": 1,
        },
        search=lambda query, top_k, filters: [],
    )
    monkeypatch.setattr(module, "_client", lambda args: (settings, client))

    result = module.command_verify_search(
        SimpleNamespace(
            dataset_id=None,
            query="南京有哪些国家一级博物馆",
            top_k=5,
        )
    )

    assert result == 1


def test_ingest_resume_receipt_requires_same_dataset_manifest_and_checksum():
    module_spec = spec_from_file_location("ragflow_cloud_bootstrap_state_module", SCRIPT)
    assert module_spec and module_spec.loader
    module = module_from_spec(module_spec)
    sys.modules[module_spec.name] = module
    module_spec.loader.exec_module(module)
    state = {
        "documents": {
            "doc-1": {
                "dataset_id": "dataset-a",
                "manifest_version": "v1",
                "checksum": "sha256:" + "a" * 64,
            }
        }
    }
    document = {
        "document_id": "doc-1",
        "metadata": {
            "manifest_version": "v1",
            "checksum": "sha256:" + "a" * 64,
        },
    }

    assert module._state_receipt_matches(state, document, "dataset-a") is True
    assert module._state_receipt_matches(state, document, "dataset-b") is False
    assert (
        module._state_receipt_matches(
            state,
            {
                **document,
                "metadata": {
                    **document["metadata"],
                    "checksum": "sha256:" + "b" * 64,
                },
            },
            "dataset-a",
        )
        is False
    )


def test_cli_main_reports_network_failures_without_traceback(monkeypatch, capsys):
    module_spec = spec_from_file_location("ragflow_cloud_bootstrap_error_module", SCRIPT)
    assert module_spec and module_spec.loader
    module = module_from_spec(module_spec)
    sys.modules[module_spec.name] = module
    module_spec.loader.exec_module(module)

    def fail(_args):
        raise httpx.ConnectError("network unavailable")

    monkeypatch.setattr(module, "command_doctor", fail)

    result = module.main(["doctor", "--dry-run"])
    captured = capsys.readouterr()

    assert result == 1
    assert "ragflow_network_error:ConnectError" in captured.out
    assert "Traceback" not in captured.out + captured.err
