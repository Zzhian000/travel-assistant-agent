from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from app.national_kb import (
    MCT_DIRECTORY_SPECS,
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

RETRIEVED_AT = "2026-12-25T00:00:00Z"
VALID_UNTIL = "2027-06-30T23:59:59Z"


def _mct_5a_row(**overrides):
    row = {
        "id": 97745,
        "name": "故宫博物院",
        "provinceCodeDb": "110000",
        "provinceName": "北京市",
        "provinceCode2": None,
        "provinceName2": None,
        "provinceCode3": None,
        "provinceName3": None,
        "year": "2007年",
        "gradesName": "5A",
        "introduction": None,
        "contentSource": "文化和旅游部政府门户网站",
        "updateTime": "2025-02-22T03:38:49.910+00:00",
    }
    row.update(overrides)
    return row


def _museum_row(**overrides):
    row = {
        "nb_ID": 63057,
        "bwg_NB_ID": "f619ea6139264560ab4f3d8190f731bc",
        "nb_ND": "2025",
        "nb_BWGMC": "故宫博物院",
        "nb_ZLDJ_NAME": "一级",
        "nb_S_CODE": "110000",
        "nb_S_NAME": "北京市",
        "nb_SS_CODE": "110100",
        "nb_SS_NAME": "北京市",
        "nb_X_NAME": "东城区",
        "nb_GSDZ": "北京市东城区景山前街4号",
        "nb_KFSJ": "除法定节假日外，周一全天闭馆。",
        "nb_YYCGXX": "须提前实名预约，以官方渠道为准。",
        "nb_MFKF": "NO",
        "nb_HLWZ": "https://www.dpm.org.cn",
        "nb_BWGJJ": "故宫博物院是在明清皇宫及其收藏基础上建立的综合性博物馆。",
        "nb_NDGZZS": 18672050,
    }
    row.update(overrides)
    return row


def test_normalize_mct_record_captures_all_provinces_and_keeps_draft():
    row = _mct_5a_row(
        id=97778,
        name="黄河壶口瀑布旅游区",
        provinceCodeDb="610000",
        provinceName="陕西省",
        provinceCode2="140000",
        provinceName2="山西省",
        year="2022年",
    )
    document = normalize_mct_record(
        row,
        MCT_DIRECTORY_SPECS[4],
        retrieved_at=RETRIEVED_AT,
        valid_until=VALID_UNTIL,
    )

    assert document["document_id"] == "mct_5a_97778"
    assert document["region_codes"] == ["61", "14"]
    assert document["source_class"] == "official"
    assert document["authority"] == "official"
    assert document["review_status"] == "draft"
    assert document["reported_year"] == "2022年"
    assert document["source_uri"].endswith("contentId=97778")
    assert set(document["tags"]) == {
        "国家5A级旅游景区",
        "national_tourism_resource",
    }
    assert "开放时间、预约、票价和临时闭园" in document["content_text"]


def test_normalize_museum_record_preserves_reservation_and_open_hours_as_static_reference():
    document = normalize_museum_record(
        _museum_row(
            nb_YYCGXX=(
                "须提前实名预约，以官方渠道为准。"
                "团队预约邮箱：team@example.test，电话：010-12345678。"
                "预约电话：0351“8789188”；传真：(010)87654321；"
                "值班电话 59199760/59199761；境外预约 86-21-68283691。"
            )
        ),
        retrieved_at=RETRIEVED_AT,
        valid_until=VALID_UNTIL,
    )

    assert document["document_id"] == "museum_63057"
    assert document["region_codes"] == ["11"]
    assert document["city_codes"] == ["110100"]
    assert "一级博物馆" in document["tags"]
    assert "博物馆需预约与开放参考" in document["content_text"]
    assert "除法定节假日外，周一全天闭馆" in document["content_text"]
    assert "须提前实名预约" in document["content_text"]
    assert "team@example.test" not in document["content_text"]
    for removed in (
        "010-12345678",
        "8789188",
        "87654321",
        "59199760",
        "59199761",
        "68283691",
    ):
        assert removed not in document["content_text"]
    assert document["content_text"].count("[联系方式已移除]") >= 2
    assert "故宫博物院是在明清皇宫" not in document["content_text"]
    assert document["freshness"] == "static_reference"
    assert document["review_status"] == "draft"


def test_normalize_unesco_record_uses_official_fields_and_mapped_provinces():
    row = {
        "id_no": 437,
        "name_zh": "泰山",
        "name_en": "Mount Taishan",
        "date_inscribed": "1987",
        "category": "Mixed",
        "criteria_txt": "(i)(ii)(iii)(iv)(v)(vii)",
        "area_hectares": 25000,
        "states_names": ["China"],
        "iso_codes": ["CN"],
        "transboundary": False,
    }
    document = normalize_unesco_record(
        row,
        {"437": {"provinces": ["37"]}},
        retrieved_at=RETRIEVED_AT,
        valid_until=VALID_UNTIL,
    )

    assert document["document_id"] == "unesco_437"
    assert document["region_codes"] == ["37"]
    assert document["license"] == "CC-BY-SA-3.0-IGO"
    assert document["source_ids"] == ["SOURCE-UNESCO-WHC", "SOURCE-CHINACIV-MAPPING"]
    assert "文化和自然双遗产" in document["content_text"]
    assert "1987" in document["content_text"]


def test_normalize_national_park_record_carries_official_area_and_provinces():
    document = normalize_national_park_record(
        {
            "id": "park-1",
            "name": "三江源国家公园",
            "desc": "保护面积19.07万平方公里",
            "metrics": {
                "established": "2021-10-12",
                "area_km2": 190700,
                "provinces": ["63"],
            },
        },
        retrieved_at=RETRIEVED_AT,
        valid_until=VALID_UNTIL,
        ordinal=1,
    )

    assert document["document_id"] == "national_park_01"
    assert document["region_codes"] == ["63"]
    assert "三江源国家公园" in document["content_text"]
    assert "190,700 平方公里" in document["content_text"]
    assert document["source_ids"] == ["SOURCE-NATIONAL-PARKS", "SOURCE-CHINACIV-MAPPING"]
    assert "mapping" in document["license"].lower()
    assert document["review_status"] == "draft"


def test_province_and_city_documents_complete_34_region_coverage():
    beijing_museum_a = normalize_museum_record(
        _museum_row(nb_ID=1, nb_BWGMC="故宫博物院"),
        retrieved_at=RETRIEVED_AT,
        valid_until=VALID_UNTIL,
    )
    beijing_museum_b = normalize_museum_record(
        _museum_row(nb_ID=2, nb_BWGMC="中国国家博物馆"),
        retrieved_at=RETRIEVED_AT,
        valid_until=VALID_UNTIL,
    )
    shanghai_museum = normalize_museum_record(
        _museum_row(
            nb_ID=3,
            nb_BWGMC="上海博物馆",
            nb_S_CODE="310000",
            nb_S_NAME="上海市",
            nb_SS_CODE="310100",
            nb_SS_NAME="上海市",
        ),
        retrieved_at=RETRIEVED_AT,
        valid_until=VALID_UNTIL,
    )
    source_documents = [beijing_museum_a, beijing_museum_b, shanghai_museum]

    provinces = build_province_documents(
        source_documents,
        retrieved_at=RETRIEVED_AT,
        valid_until=VALID_UNTIL,
    )
    cities = build_city_documents(
        source_documents,
        retrieved_at=RETRIEVED_AT,
        valid_until=VALID_UNTIL,
        min_museums=2,
    )

    assert len(provinces) == 34
    assert {doc["document_id"] for doc in provinces} >= {
        "region_11",
        "region_31",
        "region_71",
        "region_81",
        "region_82",
    }
    beijing = next(doc for doc in provinces if doc["document_id"] == "region_11")
    assert "国家一级博物馆：2 家" in beijing["content_text"]
    hong_kong = next(doc for doc in provinces if doc["document_id"] == "region_81")
    assert "本次国家级名录数据中未收录" in hong_kong["content_text"]
    assert set(beijing["source_ids"]) >= {
        "SOURCE-MCT-TOURISM",
        "SOURCE-NCHA-MUSEUMS",
        "SOURCE-UNESCO-WHC",
    }
    assert "CC-BY-SA-3.0-IGO" in beijing["license"]
    assert [doc["document_id"] for doc in cities] == ["city_110100"]
    assert "国家一级博物馆 2 家" in cities[0]["content_text"]


def test_validation_detects_duplicates_and_approval_requires_explicit_confirmation():
    museum_a = normalize_museum_record(
        _museum_row(nb_ID=1),
        retrieved_at=RETRIEVED_AT,
        valid_until=VALID_UNTIL,
    )
    museum_b = normalize_museum_record(
        _museum_row(nb_ID=2, nb_BWGMC="中国国家博物馆"),
        retrieved_at=RETRIEVED_AT,
        valid_until=VALID_UNTIL,
    )
    documents = [museum_a, museum_b]

    report = validate_documents(documents)
    assert report["valid"]
    assert report["draft_count"] == 2

    duplicate = [museum_a, dict(museum_a)]
    duplicate_report = validate_documents(duplicate)
    assert not duplicate_report["valid"]
    assert any("duplicate" in error for error in duplicate_report["errors"])

    with pytest.raises(ValueError, match="confirmation"):
        approve_documents(
            documents,
            confirm=False,
            reviewer="project-owner",
            approved_at=datetime(2026, 12, 25, tzinfo=UTC),
        )

    approved = approve_documents(
        documents,
        confirm=True,
        reviewer="project-owner",
        approved_at=datetime(2026, 12, 25, tzinfo=UTC),
    )
    assert all(doc["review_status"] == "approved" for doc in approved)
    assert all(doc["reviewer"] == "project-owner" for doc in approved)
    assert json.dumps(approved[0], ensure_ascii=False).find(museum_a["document_id"]) >= 0


def test_mct_industry_demo_bases_are_part_of_tier_b_catalog():
    assert MCT_DIRECTORY_SPECS[54] == {
        "prefix": "mct_industry",
        "display_name": "国家工业旅游示范基地",
        "category": "national_industrial_tourism_demo_base",
        "batch": "",
    }
    document = normalize_mct_record(
        _mct_5a_row(
            id=57505,
            name="山东省烟台张裕葡萄酒文化旅游区",
            provinceCodeDb="370000",
            provinceName="山东省",
            year="2017",
        ),
        MCT_DIRECTORY_SPECS[54],
        retrieved_at=RETRIEVED_AT,
        valid_until=VALID_UNTIL,
    )

    assert document["document_id"] == "mct_industry_57505"
    assert document["categories"] == [
        "national_industrial_tourism_demo_base",
        "national_tourism_resource",
        "industrial_tourism",
    ]
    assert "国家工业旅游示范基地" in document["content_text"]


def test_source_sanitizers_discard_contact_and_legal_representative_fields():
    mct_payload = {
        "code": 200,
        "message": "success",
        "data": {
            "contentList": {
                "totalElements": 1,
                "content": [
                    {
                        **_mct_5a_row(),
                        "introduction": "咨询邮箱 mct@example.test，电话 0772-8853830。",
                        "phone": "010-SECRET-PHONE",
                        "fax": "010-SECRET-FAX",
                        "mailBox": "secret@example.test",
                        "legalPerson": "SECRET-LEGAL-PERSON",
                        "unrelated": "SECRET-UNRELATED",
                    }
                ],
            }
        },
    }
    ncha_payload = {
        "code": "1000",
        "totalCount": 1,
        "rows": {
            "records": [
                {
                    **_museum_row(),
                    "nb_BWGJJ": "法定代表人：SECRET-LEGAL-PERSON；内部安防配置。",
                    "nb_YYCGXX": "预约邮箱 museum@example.test，电话 0772-8853830。",
                    "nb_FRR": "SECRET-LEGAL-PERSON",
                    "nb_DH": "010-SECRET-PHONE",
                    "nb_DZYJ": "secret@example.test",
                    "NB_BWGMC": "duplicate-case-field",
                }
            ]
        },
    }

    clean_mct = sanitize_mct_payload(mct_payload)
    clean_ncha = sanitize_ncha_payload(ncha_payload)
    serialized = json.dumps(
        {"mct": clean_mct, "ncha": clean_ncha},
        ensure_ascii=False,
    )

    assert "SECRET-" not in serialized
    assert "secret@example.test" not in serialized
    assert "mct@example.test" not in serialized
    assert "museum@example.test" not in serialized
    assert "0772-8853830" not in serialized
    assert serialized.count("[联系方式已移除]") == 4
    assert "内部安防配置" not in serialized
    assert "nb_BWGJJ" not in serialized
    assert clean_mct["data"]["contentList"]["content"][0]["name"] == "故宫博物院"
    assert clean_ncha["rows"]["records"][0]["nb_BWGMC"] == "故宫博物院"


def test_national_builder_offline_fails_clearly_when_cache_is_missing(tmp_path):
    import subprocess
    import sys
    from pathlib import Path

    backend = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [
            sys.executable,
            "scripts/build_national_kb.py",
            "--output-dir",
            str(tmp_path),
            "build",
            "--offline",
        ],
        cwd=backend,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    assert "offline cache missing" in (result.stdout + result.stderr)


def test_national_builder_reuses_original_snapshot_time_for_offline_rebuild(tmp_path):
    import importlib.util
    import sys
    from pathlib import Path

    backend = Path(__file__).resolve().parents[1]
    script_path = backend / "scripts" / "build_national_kb.py"
    spec = importlib.util.spec_from_file_location("build_national_kb_test_module", script_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    metadata_path = tmp_path / "raw" / "fetch-metadata.json"
    metadata_path.parent.mkdir(parents=True)
    metadata_path.write_text(
        json.dumps({"retrieved_at": "2026-12-20T01:02:03Z"}),
        encoding="utf-8",
    )

    resolved = module._resolve_snapshot_retrieved_at(
        tmp_path,
        offline=True,
        refresh=False,
        explicit=None,
    )

    assert resolved == "2026-12-20T01:02:03Z"
