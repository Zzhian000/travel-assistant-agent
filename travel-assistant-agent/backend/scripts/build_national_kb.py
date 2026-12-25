from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_ROOT.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.national_kb import (  # noqa: E402
    MCT_DIRECTORY_SPECS,
    PROVINCIAL_REGIONS,
    approve_documents,
    build_city_documents,
    build_province_documents,
    normalize_mct_record,
    normalize_museum_record,
    normalize_national_park_record,
    normalize_unesco_record,
    sanitize_mct_payload,
    sanitize_ncha_payload,
    validate_documents,
)

DEFAULT_OUTPUT = PROJECT_ROOT / "knowledge" / "national"
DEFAULT_VALID_UNTIL = "2027-06-30T23:59:59Z"
MCT_ROOT = "https://www.mct.gov.cn/tourism"
MCT_DIRECTORY_URL = f"{MCT_ROOT}/api/directory/getDirectoryList"
MCT_CONTENT_URL = f"{MCT_ROOT}/api/content/getContentListByDirId"
NCHA_LIST_URL = "http://nb.ncha.gov.cn/je/api/loadDataNBLNList"
NCHA_REFERER = "http://nb.ncha.gov.cn/museum.html"
UNESCO_URL = (
    "https://data.unesco.org/api/explore/v2.1/catalog/datasets/whc001/exports/json?"
    + urlencode(
        {
            "where": 'search(iso_codes,"CN")',
            "select": (
                "id_no,name_en,name_zh,date_inscribed,category,criteria_txt,"
                "area_hectares,states_names,iso_codes,transboundary,coordinates,geo_point_2d"
            ),
        }
    )
)
CHINACIV_WONDERS_URL = (
    "https://raw.githubusercontent.com/threeaus/chinaciv/main/web/data/wonders.json"
)


def _utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def _resolve_snapshot_retrieved_at(
    output_dir: Path,
    *,
    offline: bool,
    refresh: bool,
    explicit: str | None,
) -> str | None:
    if explicit:
        return explicit
    if not refresh:
        for path, key in (
            (output_dir / "raw" / "fetch-metadata.json", "retrieved_at"),
            (output_dir / "manifest.json", "snapshot_retrieved_at"),
        ):
            if not path.exists():
                continue
            value = str(_read_json(path).get(key) or "").strip()
            if value:
                return value
    return None if offline else _utc_now()


def _load_or_fetch_json(
    client: httpx.Client | None,
    path: Path,
    *,
    offline: bool,
    refresh: bool,
    source: str,
    method: str = "GET",
    url: str = "",
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    sanitizer: Callable[[Any], Any] | None = None,
) -> Any:
    if path.exists() and path.stat().st_size > 0 and not refresh:
        payload = _read_json(path)
    else:
        if offline:
            raise FileNotFoundError(f"offline cache missing: {path}")
        if client is None:
            raise RuntimeError("HTTP client is unavailable")
        response = client.request(
            method,
            url,
            params=params,
            json=json_body,
            headers=headers,
            timeout=60.0,
        )
        response.raise_for_status()
        payload = response.json()
    if sanitizer is not None:
        payload = sanitizer(payload)
    _write_json(path, payload)
    return payload


def fetch_sources(
    output_dir: Path,
    *,
    offline: bool,
    refresh: bool,
    retrieved_at: str | None = None,
) -> dict[str, Any]:
    raw_dir = output_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    client = None if offline else httpx.Client(follow_redirects=True)
    resolved_retrieved_at = (
        _resolve_snapshot_retrieved_at(
            output_dir,
            offline=offline,
            refresh=refresh,
            explicit=retrieved_at,
        )
        or _utc_now()
    )
    fetched: dict[str, Any] = {
        "fetched_at": _utc_now(),
        "retrieved_at": resolved_retrieved_at,
        "mct_directories": {},
        "mct_categories": {},
        "ncha_museums": {},
        "unesco": {},
        "chinaciv_mapping": {},
    }
    try:
        directory_path = raw_dir / "mct_directory.json"
        directory_payload = _load_or_fetch_json(
            client,
            directory_path,
            offline=offline,
            refresh=refresh,
            source="mct-directory",
            method="POST",
            url=MCT_DIRECTORY_URL,
            json_body={},
            sanitizer=sanitize_mct_payload,
        )
        if directory_payload.get("code") != 200:
            raise RuntimeError("MCT directory API returned a non-success response")
        fetched["mct_directory"] = {
            "file": "raw/mct_directory.json",
            "sha256": _sha256_file(directory_path),
        }

        for directory_id in MCT_DIRECTORY_SPECS:
            target = raw_dir / f"mct_{directory_id}.json"
            payload = _load_or_fetch_json(
                client,
                target,
                offline=offline,
                refresh=refresh,
                source=f"mct-{directory_id}",
                method="POST",
                url=MCT_CONTENT_URL,
                json_body={"directoryId": directory_id, "page": 1, "size": 1000},
                sanitizer=sanitize_mct_payload,
            )
            if payload.get("code") != 200:
                raise RuntimeError(f"MCT category {directory_id} returned non-success")
            content_list = payload.get("data", {}).get("contentList", {})
            fetched["mct_categories"][str(directory_id)] = {
                "file": f"raw/mct_{directory_id}.json",
                "sha256": _sha256_file(target),
                "records": len(content_list.get("content") or []),
                "reported_total": content_list.get("totalElements"),
            }

        museum_path = raw_dir / "ncha_museums_2025.json"
        museum_payload = _load_or_fetch_json(
            client,
            museum_path,
            offline=offline,
            refresh=refresh,
            source="ncha-museums-2025",
            method="GET",
            url=NCHA_LIST_URL,
            params={
                "current": 1,
                "size": 1000,
                "NB_ND": "2025",
                "NB_BWGXZ_NAME": "",
                "NB_ZLDJ_NAME": "一级",
                "NB_MFKF": "",
                "NB_S_NAME": "",
                "NB_SS_NAME": "",
                "NB_BWGMC": "",
            },
            headers={"Referer": NCHA_REFERER, "User-Agent": "Mozilla/5.0"},
            sanitizer=sanitize_ncha_payload,
        )
        museum_records = museum_payload.get("rows", {}).get("records") or []
        if str(museum_payload.get("code")) != "1000" or len(museum_records) != 327:
            raise RuntimeError(
                f"NCHA museum source returned code={museum_payload.get('code')} "
                f"records={len(museum_records)}"
            )
        fetched["ncha_museums"] = {
            "file": "raw/ncha_museums_2025.json",
            "sha256": _sha256_file(museum_path),
            "records": len(museum_records),
            "reported_total": museum_payload.get("totalCount"),
        }

        unesco_path = raw_dir / "unesco_whc001_cn.json"
        unesco_payload = _load_or_fetch_json(
            client,
            unesco_path,
            offline=offline,
            refresh=refresh,
            source="unesco-whc001",
            url=UNESCO_URL,
        )
        if len(unesco_payload) != 61:
            raise RuntimeError(f"UNESCO source returned {len(unesco_payload)} records, expected 61")
        fetched["unesco"] = {
            "file": "raw/unesco_whc001_cn.json",
            "sha256": _sha256_file(unesco_path),
            "records": len(unesco_payload),
        }

        wonder_path = raw_dir / "chinaciv_wonders.json"
        wonder_payload = _load_or_fetch_json(
            client,
            wonder_path,
            offline=offline,
            refresh=refresh,
            source="chinaciv-mapping",
            url=CHINACIV_WONDERS_URL,
        )
        wonders = wonder_payload.get("wonders") or []
        park_count = sum(item.get("rule") == "national_park" for item in wonders)
        unesco_count = sum(item.get("rule") == "unesco_whs" for item in wonders)
        if park_count != 5 or unesco_count != 61:
            raise RuntimeError(
                f"chinaciv mapping has parks={park_count}, unesco={unesco_count}; expected 5/61"
            )
        fetched["chinaciv_mapping"] = {
            "file": "raw/chinaciv_wonders.json",
            "sha256": _sha256_file(wonder_path),
            "national_parks": park_count,
            "unesco": unesco_count,
        }
    finally:
        if client is not None:
            client.close()
    _write_json(
        raw_dir / "fetch-metadata.json",
        {
            "schema_version": 1,
            "retrieved_at": resolved_retrieved_at,
            "last_build_at": fetched["fetched_at"],
        },
    )
    return fetched


def _source_registry(fetch_record: dict[str, Any], retrieved_at: str) -> list[dict[str, Any]]:
    return [
        {
            "source_id": "SOURCE-MCT-TOURISM",
            "title": "文化和旅游部旅游资源公开名录",
            "publisher": "中华人民共和国文化和旅游部",
            "homepage": f"{MCT_ROOT}/",
            "api_url": MCT_CONTENT_URL,
            "license": "Official-Public-Information",
            "terms_note": "仅保存公开名录事实字段与摘要，保留官方链接；不复制完整受版权保护作品。",
            "retrieved_at": retrieved_at,
            "raw_files": [
                value["file"]
                for value in [
                    fetch_record.get("mct_directory"),
                    *fetch_record.get("mct_categories", {}).values(),
                ]
                if value
            ],
        },
        {
            "source_id": "SOURCE-NCHA-MUSEUMS",
            "title": "全国博物馆年度报告信息系统（2025 年一级博物馆）",
            "publisher": "国家文物局",
            "homepage": "http://nb.ncha.gov.cn/museum.html",
            "api_url": NCHA_LIST_URL,
            "license": "Official-Public-Information",
            "terms_note": "仅保存公开年报事实字段、开放/预约静态参考与摘要，保留年度报告入口。",
            "retrieved_at": retrieved_at,
            "raw_files": [fetch_record.get("ncha_museums", {}).get("file")],
        },
        {
            "source_id": "SOURCE-UNESCO-WHC",
            "title": "UNESCO World Heritage List (China)",
            "publisher": "UNESCO World Heritage Centre",
            "homepage": "https://whc.unesco.org/en/list/",
            "api_url": "https://data.unesco.org/explore/dataset/whc001/",
            "license": "CC-BY-SA-3.0-IGO",
            "terms_note": "保留 UNESCO 数据字段、署名与许可标识。",
            "retrieved_at": retrieved_at,
            "raw_files": [fetch_record.get("unesco", {}).get("file")],
        },
        {
            "source_id": "SOURCE-NATIONAL-PARKS",
            "title": "首批国家公园正式设立公告",
            "publisher": "国家林业和草原局（国家公园管理局）·新华网",
            "homepage": "https://www.news.cn/politics/2021-10/13/c_1127950871.htm",
            "license": "Official-Public-Information",
            "terms_note": (
                "以新华社正式设立公告为事实回链；5 个国家公园名称、面积与省份字段"
                "由公开映射文件整理，最终事实以官方公告为准。"
            ),
            "retrieved_at": "2021-10-13",
            "raw_files": [fetch_record.get("chinaciv_mapping", {}).get("file")],
        },
        {
            "source_id": "SOURCE-CHINACIV-MAPPING",
            "title": "chinaciv 省域映射中间数据",
            "publisher": "threeaus/chinaciv",
            "homepage": "https://github.com/threeaus/chinaciv",
            "license": "MIT (code); upstream data terms apply",
            "terms_note": (
                "MIT 仅适用于映射仓库代码；其中数据不因代码许可自动重新授权。"
                "本项目仅用于省域映射与国家公园公开字段整理，不复制地图几何，"
                "最终事实仍链接 UNESCO/官方公告。"
            ),
            "retrieved_at": retrieved_at,
            "raw_files": [fetch_record.get("chinaciv_mapping", {}).get("file")],
        },
    ]


def _expected_counts() -> dict[str, int]:
    return {
        "mct_5a": 358,
        "mct_resort": 85,
        "mct_leisure": 204,
        "mct_ski": 26,
        "mct_industry": 142,
        "museum": 327,
        "unesco": 61,
        "national_park": 5,
        "region": 34,
        "key_city": 62,
    }


def _category_bucket(document: dict[str, Any]) -> str:
    document_id = str(document["document_id"])
    if document_id.startswith("mct_5a_"):
        return "mct_5a"
    if document_id.startswith("mct_resort_"):
        return "mct_resort"
    if document_id.startswith("mct_leisure_"):
        return "mct_leisure"
    if document_id.startswith("mct_ski_"):
        return "mct_ski"
    if document_id.startswith("mct_industry_"):
        return "mct_industry"
    if document_id.startswith("museum_"):
        return "museum"
    if document_id.startswith("unesco_"):
        return "unesco"
    if document_id.startswith("national_park_"):
        return "national_park"
    if document_id.startswith("region_"):
        return "region"
    if document_id.startswith("city_"):
        return "key_city"
    return "other"


def build_dataset(
    output_dir: Path,
    *,
    offline: bool,
    refresh: bool,
    retrieved_at: str | None,
    valid_until: str,
) -> dict[str, Any]:
    fetch_record = fetch_sources(
        output_dir,
        offline=offline,
        refresh=refresh,
        retrieved_at=retrieved_at,
    )
    retrieved_at = str(fetch_record["retrieved_at"])
    raw_dir = output_dir / "raw"
    base_documents: list[dict[str, Any]] = []
    mct_counts: dict[str, int] = {}

    for directory_id, spec in MCT_DIRECTORY_SPECS.items():
        payload = _read_json(raw_dir / f"mct_{directory_id}.json")
        rows = payload["data"]["contentList"]["content"]
        mct_counts[spec["prefix"]] = mct_counts.get(spec["prefix"], 0) + len(rows)
        base_documents.extend(
            normalize_mct_record(
                row,
                spec,
                retrieved_at=retrieved_at,
                valid_until=valid_until,
            )
            for row in rows
        )

    museum_rows = _read_json(raw_dir / "ncha_museums_2025.json")["rows"]["records"]
    base_documents.extend(
        normalize_museum_record(
            row,
            retrieved_at=retrieved_at,
            valid_until=valid_until,
        )
        for row in museum_rows
    )

    wonders = _read_json(raw_dir / "chinaciv_wonders.json")["wonders"]
    province_mapping = {
        str(item["metrics"]["whc_id"]): {
            "provinces": list(item["metrics"].get("provinces") or []),
            "name": item.get("name"),
        }
        for item in wonders
        if item.get("rule") == "unesco_whs"
    }
    unesco_rows = _read_json(raw_dir / "unesco_whc001_cn.json")
    for row in unesco_rows:
        mapping = province_mapping.get(str(row.get("id_no")), {})
        row["name_zh"] = row.get("name_zh") or mapping.get("name")
        base_documents.append(
            normalize_unesco_record(
                row,
                province_mapping,
                retrieved_at=retrieved_at,
                valid_until=valid_until,
            )
        )

    parks = [item for item in wonders if item.get("rule") == "national_park"]
    for ordinal, park in enumerate(parks, start=1):
        base_documents.append(
            normalize_national_park_record(
                park,
                retrieved_at=retrieved_at,
                valid_until=valid_until,
                ordinal=ordinal,
            )
        )

    province_documents = build_province_documents(
        base_documents,
        retrieved_at=retrieved_at,
        valid_until=valid_until,
    )
    city_documents = build_city_documents(
        base_documents,
        retrieved_at=retrieved_at,
        valid_until=valid_until,
        min_museums=2,
    )
    documents = base_documents + province_documents + city_documents

    validation = validate_documents(documents)
    counts = dict(sorted(Counter(_category_bucket(doc) for doc in documents).items()))
    expected = _expected_counts()
    count_errors = [
        f"{key}: expected {value}, got {counts.get(key, 0)}"
        for key, value in expected.items()
        if counts.get(key, 0) != value
    ]
    region_coverage = sorted(
        {
            code
            for document in documents
            for code in (document.get("region_codes") or [])
            if code in {region["code"] for region in PROVINCIAL_REGIONS}
        }
    )
    resource_region_coverage = sorted(
        {
            code
            for document in base_documents
            for code in (document.get("region_codes") or [])
            if code in {region["code"] for region in PROVINCIAL_REGIONS}
        }
    )
    if len(region_coverage) != 34:
        validation["errors"].append(f"province coverage expected 34, got {len(region_coverage)}")
    if len(resource_region_coverage) != 32:
        validation["errors"].append(
            f"resource province coverage expected 32, got {len(resource_region_coverage)}"
        )
    validation["errors"].extend(count_errors)
    validation["valid"] = not validation["errors"]

    draft_path = output_dir / "documents.draft.jsonl"
    _write_jsonl(draft_path, documents)
    source_registry = _source_registry(fetch_record, retrieved_at)
    _write_json(output_dir / "source-registry.json", source_registry)

    review_path = output_dir / "review-index.csv"
    with review_path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=[
                "document_id",
                "title",
                "source_class",
                "authority",
                "license",
                "publisher",
                "source_ids",
                "source_uri",
                "region_codes",
                "city_codes",
                "categories",
                "freshness",
                "review_status",
                "checksum",
            ],
        )
        writer.writeheader()
        for document in documents:
            writer.writerow(
                {
                    key: (
                        "|".join(document.get(key) or [])
                        if isinstance(document.get(key), list)
                        else document.get(key)
                    )
                    for key in writer.fieldnames
                }
            )

    quality_json_path = output_dir / "quality-report.json"
    _write_json(
        quality_json_path,
        {
            "validation": validation,
            "counts": counts,
            "expected_counts": expected,
            "province_coverage": region_coverage,
            "resource_province_coverage": resource_region_coverage,
            "source_fetches": fetch_record,
        },
    )
    quality_md = [
        "# 全国旅游知识库构建报告",
        "",
        f"- 构建时间：{_utc_now()}",
        f"- 数据快照时间：{retrieved_at}",
        f"- 复核提醒有效期：{valid_until}",
        f"- 总文档数：{len(documents)}",
        f"- 省级行政区建档：{len(region_coverage)} / 34",
        f"- 有本次重点资源条目的地区：{len(resource_region_coverage)} / 34",
        "- 审批状态：draft（必须先人工确认再执行 approve）",
        "",
        "## 文档类型",
        "",
        *[f"- {key}：{value}" for key, value in counts.items()],
        "",
        "## 质量门禁",
        "",
        f"- 结构化校验：{'PASS' if validation['valid'] else 'FAIL'}",
        *[f"- 错误：{error}" for error in validation["errors"]],
        "",
        "## 来源",
        "",
        *[
            f"- {source['source_id']}：{source['title']}（{source['license']}）"
            for source in source_registry
        ],
    ]
    (output_dir / "quality-report.md").write_text(
        "\n".join(quality_md) + "\n",
        encoding="utf-8",
    )
    manifest = {
        "schema_version": 1,
        "dataset": "全国旅游知识库·国家重点版（B）",
        "coverage_tier": "B",
        "built_at": _utc_now(),
        "snapshot_retrieved_at": retrieved_at,
        "valid_until": valid_until,
        "document_count": len(documents),
        "counts": counts,
        "expected_counts": expected,
        "province_coverage_count": len(region_coverage),
        "resource_province_coverage_count": len(resource_region_coverage),
        "resource_province_coverage": resource_region_coverage,
        "review_state": "draft",
        "approval_required": True,
        "validation": validation,
        "draft_file": "documents.draft.jsonl",
        "draft_sha256": _sha256_file(draft_path),
        "source_registry": "source-registry.json",
        "review_index": "review-index.csv",
        "quality_report": "quality-report.md",
        "approved_file": None,
        "approved_sha256": None,
    }
    _write_json(output_dir / "manifest.json", manifest)
    if not validation["valid"]:
        raise RuntimeError("national KB validation failed: " + "; ".join(validation["errors"][:8]))
    return manifest


def approve_dataset(
    output_dir: Path,
    *,
    reviewer: str,
    confirm: bool,
) -> dict[str, Any]:
    draft_path = output_dir / "documents.draft.jsonl"
    if not draft_path.exists():
        raise FileNotFoundError(f"draft dataset not found: {draft_path}")
    documents = _read_jsonl(draft_path)
    approved = approve_documents(
        documents,
        confirm=confirm,
        reviewer=reviewer,
        approved_at=datetime.now(UTC),
    )
    approved_path = output_dir / "documents.approved.jsonl"
    _write_jsonl(approved_path, approved)
    manifest_path = output_dir / "manifest.json"
    manifest = _read_json(manifest_path)
    manifest.update(
        {
            "review_state": "approved",
            "approval_required": False,
            "approved_file": "documents.approved.jsonl",
            "approved_sha256": _sha256_file(approved_path),
            "approved_by": reviewer,
            "approved_at": _utc_now(),
        }
    )
    _write_json(manifest_path, manifest)
    return manifest


def validate_output(output_dir: Path) -> dict[str, Any]:
    draft_path = output_dir / "documents.draft.jsonl"
    if not draft_path.exists():
        raise FileNotFoundError(f"draft dataset not found: {draft_path}")
    documents = _read_jsonl(draft_path)
    report = validate_documents(documents)
    region_ids = {
        doc["document_id"] for doc in documents if doc["document_id"].startswith("region_")
    }
    report["province_coverage_count"] = len(region_ids)
    resource_region_ids = {
        code
        for document in documents
        if not document["document_id"].startswith(("region_", "city_"))
        for code in (document.get("region_codes") or [])
        if code in {region["code"] for region in PROVINCIAL_REGIONS}
    }
    report["resource_province_coverage_count"] = len(resource_region_ids)
    if len(region_ids) != 34:
        report["errors"].append(f"province coverage expected 34, got {len(region_ids)}")
        report["valid"] = False
    if len(resource_region_ids) != 32:
        report["errors"].append(
            f"resource province coverage expected 32, got {len(resource_region_ids)}"
        )
        report["valid"] = False
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Build and govern the national tourism KB")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Dataset directory (default: travel-assistant-agent/knowledge/national)",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    build = subparsers.add_parser("build", help="Fetch official sources and build draft JSONL")
    build.add_argument("--offline", action="store_true", help="Use cached raw source files")
    build.add_argument("--refresh", action="store_true", help="Refetch raw source files")
    build.add_argument("--retrieved-at", default=None)
    build.add_argument("--valid-until", default=DEFAULT_VALID_UNTIL)

    subparsers.add_parser("validate", help="Validate the generated draft dataset")
    approve = subparsers.add_parser("approve", help="Approve reviewed draft documents")
    approve.add_argument(
        "--confirm", action="store_true", help="Explicit content-review confirmation"
    )
    approve.add_argument("--reviewer", required=True)
    subparsers.add_parser("status", help="Show the current dataset manifest")

    args = parser.parse_args()
    output_dir = args.output_dir.resolve()
    if args.command == "build":
        manifest = build_dataset(
            output_dir,
            offline=args.offline,
            refresh=args.refresh,
            retrieved_at=args.retrieved_at,
            valid_until=args.valid_until,
        )
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return 0
    if args.command == "validate":
        report = validate_output(output_dir)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["valid"] else 1
    if args.command == "approve":
        manifest = approve_dataset(
            output_dir,
            reviewer=args.reviewer,
            confirm=args.confirm,
        )
        print(
            json.dumps(
                {
                    "review_state": manifest["review_state"],
                    "document_count": manifest["document_count"],
                    "approved_file": manifest["approved_file"],
                    "approved_sha256": manifest["approved_sha256"],
                    "approved_by": manifest["approved_by"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    if args.command == "status":
        print(
            json.dumps(
                _read_json(output_dir / "manifest.json"),
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
