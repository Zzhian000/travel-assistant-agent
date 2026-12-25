from __future__ import annotations

import hashlib
import json
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from conftest import admin_headers, auth_headers, authenticate
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import delete, func, select

from app.config import Settings
from app.contract_rag import search_contract
from app.contract_schemas import RagSearchRequest
from app.database import Database, utcnow
from app.errors import ApiError
from app.main import create_app
from app.orm import RagChunk, RagDocument, RagIngestion

ADMIN_TOKEN = "test-admin-token-0123456789abcdef"


def _app(tmp_path: Path, name: str, **overrides):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / (name + '.db')}",
        app_mode=overrides.pop("app_mode", "demo"),
        inline_worker=False,
        rag_admin_token=ADMIN_TOKEN,
        **overrides,
    )
    return create_app(settings)


def _close(app) -> None:
    app.state.worker.stop()
    app.state.database.dispose()


def _doc(
    doc_id: str,
    content: str,
    *,
    city: str = "CN-330100",
    source_uri: str = "https://example.invalid/reviewed-guide",
):
    return {
        "document_id": doc_id,
        "title": f"受控文档 {doc_id}",
        "language": "zh-CN",
        "source_class": "user_provided_controlled",
        "source_uri": source_uri,
        "license": "CC-BY-4.0",
        "publisher": "QA Curated",
        "authority": "curated",
        "retrieved_at": "2026-12-25T00:00:00Z",
        "valid_from": "2026-01-01T00:00:00Z",
        "valid_until": "2028-12-31T00:00:00Z",
        "city_codes": [city],
        "region_codes": ["CN-ZJ"],
        "categories": ["guide", "opening_hours"],
        "entity_ids": [doc_id],
        "review_status": "approved",
        "reviewer": "qa",
        "checksum": f"sha256:{hashlib.sha256(content.encode()).hexdigest()}",
        "content_text": content,
    }


def test_demo_rag_seed_city_code_filters_are_real_and_nonzero(app, client):
    auth = authenticate(client)
    response = client.post(
        "/api/v1/rag/search",
        headers=auth_headers(auth),
        json={
            "query": "演示 杭州 景点 资料",
            "filters": {
                "city_codes": ["CN-330100"],
                "categories": ["guide"],
                "language": "zh-CN",
                "source_classes": ["seed_demo"],
            },
            "top_k": 5,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["results"], body
    assert {item["document_id"] for item in body["results"]} == {"doc_demo_hangzhou_guide"}
    assert all(item["source_class"] == "seed_demo" for item in body["results"])
    empty = client.post(
        "/api/v1/rag/search",
        headers=auth_headers(auth),
        json={
            "query": "演示",
            "filters": {"city_codes": ["CN-999999"]},
            "top_k": 5,
        },
    ).json()
    assert empty["results"] == []


def test_rag_ingest_limits_validation_atomicity_and_retire(tmp_path: Path):
    app = _app(
        tmp_path,
        "rag-limits",
        app_mode="live",
        max_rag_documents=4,
        max_rag_chunks=20,
        max_rag_chunk_chars=40,
        rag_chunk_overlap_chars=5,
    )
    try:
        with TestClient(app) as client:
            auth = authenticate(client)
            oversized_payload = {
                "manifest_version": "qa-1",
                "documents": [_doc("doc_oversized", "A" * 500)],
            }
            oversized = client.post(
                "/api/v1/rag/ingest",
                headers=admin_headers(**{"Idempotency-Key": "rag-oversized-00001"}),
                json=oversized_payload,
            )
            assert oversized.status_code == 413
            assert oversized.json()["error"]["code"] == "RAG_LIMIT_EXCEEDED"
            invalid_uri = client.post(
                "/api/v1/rag/ingest",
                headers=admin_headers(**{"Idempotency-Key": "rag-invalid-uri-001"}),
                json={
                    "manifest_version": "qa-1",
                    "documents": [
                        _doc(
                            "doc_file_uri",
                            "测试内容",
                            source_uri="file:///etc/passwd",
                        )
                    ],
                },
            )
            assert invalid_uri.status_code == 422
            assert invalid_uri.json()["error"]["field_errors"][0]["code"] == "SOURCE_URI_INVALID"

            valid_content = "B" * 100
            accepted = client.post(
                "/api/v1/rag/ingest",
                headers=admin_headers(**{"Idempotency-Key": "rag-valid-doc-00001"}),
                json={
                    "manifest_version": "qa-1",
                    "documents": [_doc("doc_bounded", valid_content)],
                },
            )
            assert accepted.status_code == 202, accepted.text
            status = client.get(accepted.json()["status_url"], headers=admin_headers())
            assert status.status_code == 200
            assert status.json()["status"] == "completed"
            with app.state.database.session() as session:
                chunks = list(
                    session.scalars(
                        select(RagChunk)
                        .join(RagDocument, RagDocument.document_id == RagChunk.document_id)
                        .where(RagDocument.logical_id == "doc_bounded")
                    ).all()
                )
                assert len(chunks) == 3
                assert all(len(chunk.content) <= 40 for chunk in chunks)
                assert session.scalar(select(func.count()).select_from(RagIngestion)) == 1
                assert (
                    session.scalar(
                        select(func.count())
                        .select_from(RagDocument)
                        .where(RagDocument.logical_id.in_(["doc_oversized", "doc_file_uri"]))
                    )
                    == 0
                )
            over_docs = client.post(
                "/api/v1/rag/ingest",
                headers=admin_headers(**{"Idempotency-Key": "rag-over-doc-000001"}),
                json={
                    "manifest_version": "qa-2",
                    "documents": [_doc("doc_over_limit", "CCCC")],
                },
            )
            assert over_docs.status_code == 413
            assert over_docs.json()["error"]["code"] == "RAG_LIMIT_EXCEEDED"
            assert (
                client.get("/api/v1/rag/ingestions/missing", headers=admin_headers()).status_code
                == 404
            )

            found = client.post(
                "/api/v1/rag/search",
                headers=auth_headers(auth),
                json={
                    "query": "受控文档 doc_bounded",
                    "filters": {"city_codes": ["CN-330100"]},
                    "top_k": 5,
                },
            ).json()
            assert any(item["document_id"] == "doc_bounded" for item in found["results"])
            retired = client.post(
                "/api/v1/rag/documents/doc_bounded/versions/1/retire",
                headers=admin_headers(**{"Idempotency-Key": "rag-retire-doc-00001"}),
                json={
                    "reason": "QA retirement",
                    "effective_at": (utcnow() - timedelta(minutes=1)).isoformat() + "Z",
                },
            )
            assert retired.status_code == 200, retired.text
            assert retired.json()["status"] == "retired"
            after = client.post(
                "/api/v1/rag/search",
                headers=auth_headers(auth),
                json={
                    "query": "受控文档 doc_bounded",
                    "filters": {"city_codes": ["CN-330100"]},
                    "top_k": 5,
                },
            ).json()
            assert all(item["document_id"] != "doc_bounded" for item in after["results"])
    finally:
        _close(app)


def test_ragflow_search_sends_real_filters_and_never_fabricates_metadata(tmp_path, monkeypatch):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'ragflow.db'}",
        app_mode="live",
        inline_worker=False,
        llm_provider="openai_compatible",
        llm_base_url="https://llm.invalid/v1",
        llm_api_key="llm-test",
        llm_model="model",
        map_provider="amap",
        amap_api_key="amap-test",
        weather_provider="open_meteo",
        rag_provider="ragflow",
        ragflow_base_url="https://ragflow.invalid",
        ragflow_api_key="ragflow-secret",
        ragflow_dataset_id="dataset-1",
        ragflow_assistant_id="assistant-1",
    )
    database = Database(settings)
    database.init()
    captured: list[dict] = []

    class FakeResponse:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

    def fake_post(url, **kwargs):
        captured.append({"url": url, **kwargs})
        return FakeResponse(
            {
                "code": 0,
                "data": {
                    "index_version": "ragflow-index-v9",
                    "chunks": [
                        {
                            "id": "chunk-real",
                            "document_id": "doc-real",
                            "document_name": "Official Guide",
                            "content": "West Lake official access information.",
                            "similarity": 0.93,
                            "document_metadata": {
                                "logical_document_id": "doc-real",
                                "document_version": 3,
                                "checksum": "sha256:" + "a" * 64,
                                "manifest_version": "ragflow-manifest-v1",
                                "source_uri": "https://official.example/guide",
                                "source_class": "official",
                                "authority": "official",
                                "review_status": "approved",
                                "license": "CC-BY-4.0",
                                "language": "zh-CN",
                                "city_codes": ["CN-330100"],
                                "categories": ["opening_hours"],
                                "retrieved_at": "2026-12-25T00:00:00Z",
                                "valid_from": "2026-01-01T00:00:00Z",
                                "valid_until": "2027-12-31T00:00:00Z",
                                "freshness": "static_reference",
                            },
                        }
                    ],
                },
            }
        )

    import app.providers as providers

    monkeypatch.setattr(providers.httpx, "post", fake_post)
    now = utcnow()
    with database.session() as session:
        session.add(
            RagDocument(
                document_id="doc-real@v3",
                logical_id="doc-real",
                document_version=3,
                owner_key="__global__",
                title="Official Guide",
                content="West Lake official access information.",
                source="https://official.example/guide",
                tags_json=[],
                version="3",
                content_hash="a" * 64,
                provider="ragflow",
                language="zh-CN",
                source_class="official",
                license="CC-BY-4.0",
                publisher="Official",
                authority="official",
                retrieved_at=now,
                valid_from=now.replace(year=2026, month=1, day=1, hour=0, minute=0, second=0),
                valid_until=now.replace(year=2027, month=12, day=31, hour=0, minute=0, second=0),
                city_codes_json=["CN-330100"],
                region_codes_json=[],
                categories_json=["opening_hours"],
                entity_ids_json=[],
                review_status="approved",
                checksum="sha256:" + "a" * 64,
                manifest_version="ragflow-manifest-v1",
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()
    try:
        with database.session() as session:
            payload = RagSearchRequest(
                query="杭州 开放信息",
                filters={
                    "city_codes": ["CN-330100"],
                    "categories": ["opening_hours"],
                    "language": "zh-CN",
                    "as_of_date": "2026-12-25",
                    "source_classes": ["official"],
                },
                top_k=5,
            )
            result = search_contract(settings, session, payload, device_scope_id="scope-ragflow")
            assert len(captured) == 1
            body = captured[0]["json"]
            assert body["dataset_ids"] == ["dataset-1"]
            assert body["include_metadata"] is True
            assert "assistant_id" not in body
            actions = body["metadata_condition"]["conditions"]
            assert any(
                item["name"] == "city_codes" and "CN-330100" in str(item["value"])
                for item in actions
            )
            assert any(item["name"] == "language" and item["value"] == "zh-CN" for item in actions)
            valid_from = next(item for item in actions if item["name"] == "valid_from")
            valid_until = next(item for item in actions if item["name"] == "valid_until")
            assert valid_from == {
                "name": "valid_from",
                "comparison_operator": "<=",
                "value": "2026-12-25T23:59:59Z",
            }
            assert valid_until == {
                "name": "valid_until",
                "comparison_operator": ">=",
                "value": "2026-12-25T00:00:00Z",
            }
            assert result.retrieval_mode == "ragflow"
            assert result.index_version == "ragflow-index-v9"
            hit = result.results[0]
            assert hit.document_version == 3
            assert hit.source_uri == "https://official.example/guide"
            assert "ragflow.invalid" not in json.dumps(result.model_dump(mode="json"))
            assert hit.freshness == "static_reference"
            assert hit.license == "CC-BY-4.0"
            assert hit.valid_until is not None

            # Missing provider version metadata must not become a fabricated 1.
            monkeypatch.setattr(
                providers.httpx,
                "post",
                lambda *args, **kwargs: FakeResponse(
                    {
                        "code": 0,
                        "data": {
                            "chunks": [
                                {
                                    "id": "chunk-unversioned",
                                    "document_id": "doc-unversioned",
                                    "content": "Unversioned content",
                                    "similarity": 0.8,
                                    "document_metadata": {
                                        "city_codes": ["CN-330100"],
                                        "language": "zh-CN",
                                        "source_class": "official",
                                    },
                                }
                            ]
                        },
                    }
                ),
            )
            with pytest.raises(ApiError) as unavailable:
                search_contract(
                    settings,
                    session,
                    RagSearchRequest(
                        query="杭州 开放信息",
                        filters={"city_codes": ["CN-330100"]},
                        allow_fallback=False,
                    ),
                    device_scope_id="scope-ragflow",
                )
            assert unavailable.value.status_code == 503
            fallback = search_contract(
                settings,
                session,
                RagSearchRequest(
                    query="杭州 开放信息",
                    filters={"city_codes": ["CN-330100"]},
                    allow_fallback=True,
                ),
                device_scope_id="scope-ragflow",
            )
            assert fallback.degraded is True
            assert fallback.fallback_from == "ragflow"
            assert fallback.results == []
    finally:
        database.dispose()


def test_rag_status_matches_android_dto_and_reflects_empty_index(app, client):
    auth = authenticate(client)
    status = client.get("/api/v1/rag/status", headers=auth_headers(auth))
    assert status.status_code == 200
    body = status.json()
    for field in (
        "provider",
        "retrieval_mode",
        "degraded",
        "ready",
        "local_documents",
        "local_chunks",
        "index_version",
        "warnings",
    ):
        assert field in body
    assert body["provider"] == "local_seed"
    assert body["ready"] is True
    assert body["local_documents"] >= 3
    assert body["local_chunks"] >= 3
    assert body["index_version"].startswith("local-")
    ready = client.get("/api/v1/ready").json()
    assert ready["capabilities"]["configured_rag_provider"] == "local"
    assert ready["capabilities"]["local_documents"] == body["local_documents"]
    assert ready["capabilities"]["local_chunks"] == body["local_chunks"]
    with app.state.database.session() as session:
        session.execute(delete(RagChunk))
        session.execute(delete(RagDocument))
        session.commit()
    empty = client.get("/api/v1/rag/status", headers=auth_headers(auth)).json()
    assert empty["provider"] == "local_bm25"
    assert empty["retrieval_mode"] == "local"
    assert empty["ready"] is False
    assert empty["degraded"] is True
    assert empty["local_documents"] == 0


@pytest.mark.parametrize(
    "base_url",
    [
        "file:///etc/passwd",
        "http://169.254.169.254/latest/meta-data",
        "https://user:password@example.invalid/v1",
    ],
)
def test_provider_urls_reject_ssrf_and_embedded_credentials(tmp_path: Path, base_url: str):
    with pytest.raises(ValidationError):
        Settings(
            database_url=f"sqlite:///{tmp_path / 'url.db'}",
            llm_base_url=base_url,
            _env_file=None,
        )


def test_400_404_409_422_429_500_503_use_safe_error_envelopes(tmp_path: Path, monkeypatch):
    app = _app(
        tmp_path,
        "error-shapes",
        auth_rate_limit_per_minute=1,
        auth_rate_limit_per_hour=10,
    )
    client = TestClient(app, raise_server_exceptions=False)
    try:
        not_found = client.get("/api/v1/tasks/missing")
        assert not_found.status_code == 401
        assert not_found.json()["error"]["code"] == "AUTH_REQUIRED"
        malformed = client.post(
            "/api/v1/auth/anonymous",
            headers={"Idempotency-Key": "malformed-json-0001"},
            content=b"{",
        )
        assert malformed.status_code == 422
        assert malformed.json()["error"]["code"] == "VALIDATION_ERROR"
        method = client.get("/api/v1/auth/anonymous")
        assert method.status_code == 405
        assert method.json()["error"]["code"] == "METHOD_NOT_ALLOWED"
        invalid_length = client.post(
            "/api/v1/auth/anonymous",
            headers={"Content-Length": "bad", "Idempotency-Key": "bad-length-key-001"},
            content=b"{}",
        )
        assert invalid_length.status_code == 400
        assert invalid_length.json()["error"]["code"] == "BAD_REQUEST"
        auth = authenticate(client)
        limited = client.post(
            "/api/v1/auth/anonymous",
            headers={"Idempotency-Key": "rate-error-shape-01"},
            json={
                "installation_id": str(uuid.uuid4()),
                "client": {
                    "platform": "android",
                    "app_version": "1.0.0",
                    "build_number": 1,
                },
            },
        )
        assert limited.status_code == 429
        assert int(limited.headers["Retry-After"]) >= 1
        assert limited.json()["error"]["code"] == "RATE_LIMITED"

        original_session = app.state.database.session

        def fail_session():
            raise RuntimeError("internal secret key=super-secret-500")

        monkeypatch.setattr(app.state.database, "session", fail_session)
        internal = client.get("/api/v1/tasks/any-task", headers=auth_headers(auth))
        assert internal.status_code == 500
        assert internal.json()["error"]["code"] == "INTERNAL_ERROR"
        assert "super-secret-500" not in internal.text
        assert "Traceback" not in internal.text

        import app.limits as limits

        monkeypatch.setattr(app.state.database, "session", original_session)
        monkeypatch.setattr(
            limits,
            "check_rate_limit",
            lambda *args, **kwargs: (_ for _ in ()).throw(
                RuntimeError("edge secret token=edge-secret-500")
            ),
        )
        edge_failure = client.get(
            "/api/v1/tasks/any-task",
            headers={**auth_headers(auth), "Origin": "http://android.local"},
        )
        assert edge_failure.status_code == 500
        assert edge_failure.json()["error"]["code"] == "INTERNAL_ERROR"
        assert edge_failure.headers["access-control-allow-origin"] == "*"
        assert "edge-secret-500" not in edge_failure.text
    finally:
        client.close()
        _close(app)

    live_missing = Settings(
        database_url=f"sqlite:///{tmp_path / 'missing-live.db'}",
        app_mode="live",
        inline_worker=False,
        _env_file=None,
    )
    live_app = create_app(live_missing)
    try:
        with TestClient(live_app) as live_client:
            unavailable = live_client.get("/api/v1/ready")
            assert unavailable.status_code == 503
            assert unavailable.json()["error"]["code"] == "PROVIDER_UNAVAILABLE"
    finally:
        _close(live_app)
