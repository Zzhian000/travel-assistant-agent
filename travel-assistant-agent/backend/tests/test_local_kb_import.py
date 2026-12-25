from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
SCRIPT = BACKEND / "scripts" / "import_local_kb.py"


def _checksum(content: str) -> str:
    return "sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest()


def _document(
    *,
    document_id: str,
    title: str,
    region_code: str,
    city_code: str = "",
    categories: list[str] | None = None,
    entity_id: str = "",
    content: str,
) -> dict[str, Any]:
    return {
        "document_id": document_id,
        "title": title,
        "language": "zh-CN",
        "source_class": "official",
        "source_uri": f"https://official.example/{document_id}",
        "source_ids": ["SOURCE-TEST"],
        "license": "Official-Public-Information",
        "publisher": "测试官方机构",
        "authority": "official",
        "retrieved_at": "2026-12-25T00:00:00Z",
        "valid_from": "2026-12-25T00:00:00Z",
        "valid_until": "2099-12-31T23:59:59Z",
        "city_codes": [city_code] if city_code else [],
        "region_codes": [region_code],
        "categories": categories or ["museum", "national_first_class_museum"],
        "entity_ids": [entity_id],
        "review_status": "approved",
        "reviewer": "测试负责人",
        "reviewed_at": "2026-12-25T01:00:00Z",
        "checksum": _checksum(content),
        "content_text": content,
        "freshness": "static_reference",
        "tags": categories or ["museum", "national_first_class_museum"],
    }


def _national_query_rows() -> list[dict[str, Any]]:
    return [
        _document(
            document_id="museum_beijing_110100",
            title="国家一级博物馆｜故宫博物院",
            region_code="11",
            city_code="110100",
            entity_id="museum_beijing",
            content="北京国家一级博物馆故宫博物院，位于北京市东城区。",
        ),
        _document(
            document_id="museum_nanjing_320100",
            title="国家一级博物馆｜南京博物院",
            region_code="32",
            city_code="320100",
            entity_id="museum_nanjing",
            content="南京国家一级博物馆南京博物院，位于江苏省南京市。",
        ),
        _document(
            document_id="museum_chengdu_510100",
            title="国家一级博物馆｜成都博物馆",
            region_code="51",
            city_code="510100",
            entity_id="museum_chengdu",
            content="成都国家一级博物馆成都博物馆，位于四川省成都市。",
        ),
        _document(
            document_id="museum_hangzhou_330100",
            title="国家一级博物馆｜杭州博物馆",
            region_code="33",
            city_code="330100",
            entity_id="museum_hangzhou",
            content="杭州国家一级博物馆杭州博物馆，位于浙江省杭州市。",
        ),
        _document(
            document_id="ski_23",
            title="国家级滑雪旅游度假地｜亚布力",
            region_code="23",
            categories=["national_ski_resort", "winter_travel"],
            entity_id="ski_yalibo",
            content="国家级滑雪旅游度假地亚布力，适合冬季滑雪旅游。",
        ),
        _document(
            document_id="industry_37",
            title="国家工业旅游示范基地｜张裕葡萄酒文化旅游区",
            region_code="37",
            categories=[
                "national_industrial_tourism_demo_base",
                "industrial_tourism",
            ],
            entity_id="industry_zhangyu",
            content="国家工业旅游示范基地张裕葡萄酒文化旅游区，位于山东省烟台。",
        ),
    ]


def _write_dataset(
    tmp_path: Path,
    rows: list[dict[str, Any]],
) -> tuple[Path, Path]:
    input_path = tmp_path / "documents.approved.jsonl"
    payload = "".join(
        json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows
    )
    input_path.write_text(payload, encoding="utf-8", newline="\n")
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "review_state": "approved",
                "approval_required": False,
                "document_count": len(rows),
                "approved_file": input_path.name,
                "approved_sha256": hashlib.sha256(input_path.read_bytes()).hexdigest(),
                "approved_by": "测试负责人",
                "approved_at": "2026-12-25T01:00:00Z",
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return input_path, manifest_path


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
    )


def test_import_rejects_draft_rows_and_checksum_mismatch(tmp_path):
    rows = _national_query_rows()
    rows[0]["review_status"] = "draft"
    rows[1]["checksum"] = "sha256:" + "0" * 64
    input_path, manifest_path = _write_dataset(tmp_path, rows)

    result = _run(
        "--input",
        str(input_path),
        "--manifest",
        str(manifest_path),
        "--dry-run",
    )

    assert result.returncode == 2
    payload = json.loads(result.stdout)
    assert payload["valid"] is False
    assert any("review_status" in item for item in payload["errors"])
    assert any("checksum mismatch" in item for item in payload["errors"])


def test_import_rejects_manifest_hash_mismatch(tmp_path):
    rows = _national_query_rows()
    input_path, manifest_path = _write_dataset(tmp_path, rows)
    input_path.write_text(
        input_path.read_text(encoding="utf-8").replace("故宫博物院", "故宫测试", 1),
        encoding="utf-8",
    )

    result = _run(
        "--input",
        str(input_path),
        "--manifest",
        str(manifest_path),
        "--dry-run",
    )

    assert result.returncode == 2
    payload = json.loads(result.stdout)
    assert any("manifest approved_sha256" in item for item in payload["errors"])


def test_dry_run_validates_strict_whitelist_without_creating_database(tmp_path):
    rows = _national_query_rows()
    input_path, manifest_path = _write_dataset(tmp_path, rows)
    database_path = tmp_path / "never-created.db"

    result = _run(
        "--input",
        str(input_path),
        "--manifest",
        str(manifest_path),
        "--database-url",
        f"sqlite:///{database_path}",
        "--manifest-version",
        "national-test-v1",
        "--dry-run",
    )

    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert payload["valid"] is True
    assert payload["dry_run"] is True
    assert payload["documents"] == 6
    assert payload["planned_chunks"] == 6
    assert payload["manifest_verified"] is True
    assert database_path.exists() is False


def test_real_import_is_idempotent_and_all_national_query_classes_are_searchable(tmp_path):
    rows = _national_query_rows()
    input_path, manifest_path = _write_dataset(tmp_path, rows)
    database_path = tmp_path / "local-kb.db"
    common = [
        "--input",
        str(input_path),
        "--manifest",
        str(manifest_path),
        "--database-url",
        f"sqlite:///{database_path}",
        "--manifest-version",
        "national-test-v1",
        "--batch-size",
        "4",
    ]

    first = _run(*common)

    assert first.returncode == 0, first.stdout + first.stderr
    first_payload = json.loads(first.stdout)
    assert first_payload["valid"] is True
    assert first_payload["imported_this_run"] == 6
    assert first_payload["already_imported"] == 0
    assert first_payload["database"]["document_count"] == 6
    assert first_payload["database"]["chunk_count"] == 6
    assert first_payload["queries"]["passed"] == 6
    assert all(item["hit_count"] >= 1 for item in first_payload["queries"]["results"])

    second = _run(*common)

    assert second.returncode == 0, second.stdout + second.stderr
    second_payload = json.loads(second.stdout)
    assert second_payload["imported_this_run"] == 0
    assert second_payload["already_imported"] == 6
    assert second_payload["database"]["document_count"] == 6
    assert second_payload["database"]["chunk_count"] == 6

    with sqlite3.connect(database_path) as connection:
        ingestion_count = connection.execute("SELECT COUNT(*) FROM rag_ingestions").fetchone()[0]
        formal_count = connection.execute(
            "SELECT COUNT(*) FROM rag_documents "
            "WHERE source_class != 'seed_demo' AND review_status = 'approved'"
        ).fetchone()[0]
    assert ingestion_count == 2
    assert formal_count == 6


def test_missing_reviewer_or_freshness_is_rejected(tmp_path):
    rows = _national_query_rows()
    rows[0]["reviewer"] = ""
    rows[1]["freshness"] = "live"
    input_path, manifest_path = _write_dataset(tmp_path, rows)

    result = _run(
        "--input",
        str(input_path),
        "--manifest",
        str(manifest_path),
        "--dry-run",
    )

    assert result.returncode == 2
    payload = json.loads(result.stdout)
    assert any("reviewer" in item for item in payload["errors"])
    assert any("freshness" in item for item in payload["errors"])
