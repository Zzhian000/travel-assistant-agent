from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from conftest import admin_headers, auth_headers, drain_worker, full_brief
from jsonschema import Draft202012Validator, RefResolver


def _validator(spec: dict[str, Any], path: str, method: str, code: int) -> Draft202012Validator:
    response = spec["paths"][path][method]["responses"][str(code)]
    schema = response["content"]["application/json"]["schema"]
    resolver = RefResolver.from_schema(spec)
    return Draft202012Validator(schema, resolver=resolver)


def _assert_contract(spec: dict[str, Any], path: str, method: str, response):
    code = response.status_code
    contract_responses = spec["paths"][path][method]["responses"]
    if str(code) not in contract_responses:
        return
    response_model = (
        contract_responses[str(code)].get("content", {}).get("application/json", {}).get("schema")
    )
    if response_model is None:
        return
    body = response.json()
    errors = sorted(
        _validator(spec, path, method, code).iter_errors(body), key=lambda e: list(e.path)
    )
    details = []
    for error in errors[:10]:
        details.append(f"{'/'.join(map(str, error.path))}: {error.message}")
        for child in error.context[:8]:
            details.append(f"  context {'/'.join(map(str, child.path))}: {child.message}")
    assert not errors, f"{method.upper()} {path} {code} violates frozen schema: " + "; ".join(
        details
    )


def test_all_primary_responses_validate_against_frozen_json_schema(app, client):
    spec = json.loads(
        (Path(__file__).resolve().parent.parent / "openapi_v1.json").read_text(encoding="utf-8")
    )
    ready = client.get("/api/v1/ready")
    _assert_contract(spec, "/api/v1/ready", "get", ready)
    auth_response = client.post(
        "/api/v1/auth/anonymous",
        headers={"Idempotency-Key": "schema-auth-00000001"},
        json={
            "installation_id": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
            "client": {
                "platform": "android",
                "app_version": "1.0.0",
                "build_number": 100,
            },
        },
    )
    _assert_contract(spec, "/api/v1/auth/anonymous", "post", auth_response)
    auth = auth_response.json()

    consent = client.put(
        "/api/v1/memories/consent",
        headers=auth_headers(auth, **{"Idempotency-Key": "schema-consent-0001"}),
        json={
            "policy_version": "2026-12-25.v1",
            "categories": {"episodic": True, "semantic": True, "preference": True},
        },
    )
    _assert_contract(spec, "/api/v1/memories/consent", "put", consent)
    consent_get = client.get("/api/v1/memories/consent", headers=auth_headers(auth))
    _assert_contract(spec, "/api/v1/memories/consent", "get", consent_get)

    memory_post = client.post(
        "/api/v1/memories",
        headers=auth_headers(auth, **{"Idempotency-Key": "schema-memory-00001"}),
        json={
            "kind": "semantic",
            "namespace": "travel.constraint",
            "key": "mobility",
            "value": {"requires": ["step_free_access"]},
            "summary": "需要无台阶路线。",
            "importance": 0.95,
            "valid_from": None,
            "valid_until": None,
            "expires_at": None,
            "scope_context": {"global": True},
            "evidence_refs": [],
        },
    )
    assert memory_post.status_code == 201, memory_post.text
    _assert_contract(spec, "/api/v1/memories", "post", memory_post)
    memory = memory_post.json()
    memory_list = client.get("/api/v1/memories", headers=auth_headers(auth))
    _assert_contract(spec, "/api/v1/memories", "get", memory_list)
    memory_patch = client.patch(
        f"/api/v1/memories/{memory['memory_id']}",
        headers=auth_headers(
            auth,
            **{"Idempotency-Key": "schema-mempatch-001", "If-Match": '"mem-1"'},
        ),
        json={"summary": "需要全程无台阶路线。"},
    )
    _assert_contract(spec, "/api/v1/memories/{memory_id}", "patch", memory_patch)
    memory_delete = client.delete(
        f"/api/v1/memories/{memory['memory_id']}",
        headers=auth_headers(auth, **{"Idempotency-Key": "schema-memdel-0001"}),
    )
    assert memory_delete.status_code == 204

    plan_accepted = client.post(
        "/api/v1/trips/plan",
        headers=auth_headers(auth, **{"Idempotency-Key": "schema-plan-000001"}),
        json=full_brief(),
    )
    assert plan_accepted.status_code == 202, plan_accepted.text
    _assert_contract(spec, "/api/v1/trips/plan", "post", plan_accepted)
    task_id, trip_id = plan_accepted.json()["task_id"], plan_accepted.json()["trip_id"]
    queued = client.get(f"/api/v1/tasks/{task_id}", headers=auth_headers(auth))
    _assert_contract(spec, "/api/v1/tasks/{task_id}", "get", queued)
    drain_worker(app, task_id)
    done = client.get(f"/api/v1/tasks/{task_id}", headers=auth_headers(auth))
    _assert_contract(spec, "/api/v1/tasks/{task_id}", "get", done)
    trip_response = client.get(f"/api/v1/trips/{trip_id}", headers=auth_headers(auth))
    _assert_contract(spec, "/api/v1/trips/{trip_id}", "get", trip_response)
    versions = client.get(f"/api/v1/trips/{trip_id}/versions", headers=auth_headers(auth))
    _assert_contract(spec, "/api/v1/trips/{trip_id}/versions", "get", versions)
    plan = trip_response.json()["plan"]
    target = next(
        item for day in plan["days"] for item in day["items"] if "丝绸博物馆" in item["title"]
    )
    edit = client.post(
        f"/api/v1/trips/{trip_id}/edit-proposals",
        headers=auth_headers(auth, **{"Idempotency-Key": "schema-edit-000001"}),
        json={
            "base_version": 1,
            "ops": [
                {
                    "op_id": "op_schema_1",
                    "type": "replace_item",
                    "item_id": target["item_id"],
                    "payload": {"name": "浙江省博物馆"},
                }
            ],
        },
    )
    _assert_contract(spec, "/api/v1/trips/{trip_id}/edit-proposals", "post", edit)
    drain_worker(app, edit.json()["task_id"])
    proposal_path = f"/api/v1/trips/{trip_id}/edit-proposals/{edit.json()['proposal_id']}"
    proposal = client.get(proposal_path, headers=auth_headers(auth))
    _assert_contract(
        spec,
        "/api/v1/trips/{trip_id}/edit-proposals/{proposal_id}",
        "get",
        proposal,
    )
    confirm = client.post(
        proposal_path + "/confirm",
        headers=auth_headers(
            auth,
            **{
                "Idempotency-Key": "schema-confirm-0001",
                "If-Match": '"plan-1"',
            },
        ),
        json={"expected_current_plan_version": 1},
    )
    _assert_contract(
        spec,
        "/api/v1/trips/{trip_id}/edit-proposals/{proposal_id}/confirm",
        "post",
        confirm,
    )
    restore = client.post(
        f"/api/v1/trips/{trip_id}/versions/1/restore",
        headers=auth_headers(
            auth,
            **{
                "Idempotency-Key": "schema-restore-0001",
                "If-Match": '"plan-2"',
            },
        ),
        json={"expected_current_plan_version": 2, "reason": "schema validation"},
    )
    _assert_contract(
        spec,
        "/api/v1/trips/{trip_id}/versions/{version}/restore",
        "post",
        restore,
    )

    content = "gamma schema validation non-realtime seed."
    checksum = hashlib.sha256(content.encode("utf-8")).hexdigest()
    ingest = client.post(
        "/api/v1/rag/ingest",
        headers=admin_headers(**{"Idempotency-Key": "schema-rag-ingest01"}),
        json={
            "manifest_version": "schema-manifest-1",
            "documents": [
                {
                    "document_id": "schema-demo-doc",
                    "title": "Schema Demo",
                    "language": "en",
                    "source_class": "seed_demo",
                    "source_uri": "https://example.invalid/schema-demo",
                    "license": "LicenseRef-Schema-Test",
                    "publisher": "Test",
                    "authority": "seed",
                    "retrieved_at": datetime.now(UTC).isoformat(),
                    "valid_from": None,
                    "valid_until": (datetime.now(UTC) + timedelta(days=30)).isoformat(),
                    "city_codes": ["CN-330100"],
                    "region_codes": [],
                    "categories": ["test"],
                    "entity_ids": ["schema_demo"],
                    "review_status": "approved",
                    "reviewer": "pytest",
                    "checksum": f"sha256:{checksum}",
                    "content_text": content,
                }
            ],
        },
    )
    _assert_contract(spec, "/api/v1/rag/ingest", "post", ingest)
    ingestion = client.get(
        f"/api/v1/rag/ingestions/{ingest.json()['ingestion_id']}",
        headers=admin_headers(),
    )
    _assert_contract(spec, "/api/v1/rag/ingestions/{ingestion_id}", "get", ingestion)
    rag_search = client.post(
        "/api/v1/rag/search",
        headers=auth_headers(auth),
        json={"query": "gamma", "top_k": 5},
    )
    _assert_contract(spec, "/api/v1/rag/search", "post", rag_search)

    clear_plan = client.delete(
        f"/api/v1/sessions/{auth['session']['session_id']}",
        headers=auth_headers(auth, **{"Idempotency-Key": "schema-clear-00001"}),
    )
    _assert_contract(spec, "/api/v1/sessions/{session_id}", "delete", clear_plan)
