from __future__ import annotations

import copy
import hashlib
import re
from datetime import UTC, datetime
from typing import Any

MCT_DIRECTORY_SPECS: dict[int, dict[str, str]] = {
    4: {
        "prefix": "mct_5a",
        "display_name": "国家5A级旅游景区",
        "category": "5a_scenic_area",
        "batch": "",
    },
    56: {
        "prefix": "mct_resort",
        "display_name": "国家级旅游度假区",
        "category": "national_tourism_resort",
        "batch": "",
    },
    49: {
        "prefix": "mct_leisure",
        "display_name": "国家级旅游休闲街区",
        "category": "national_leisure_district",
        "batch": "第一批",
    },
    50: {
        "prefix": "mct_leisure",
        "display_name": "国家级旅游休闲街区",
        "category": "national_leisure_district",
        "batch": "第二批",
    },
    60: {
        "prefix": "mct_leisure",
        "display_name": "国家级旅游休闲街区",
        "category": "national_leisure_district",
        "batch": "第三批",
    },
    61: {
        "prefix": "mct_leisure",
        "display_name": "国家级旅游休闲街区",
        "category": "national_leisure_district",
        "batch": "第四批",
    },
    51: {
        "prefix": "mct_ski",
        "display_name": "国家级滑雪旅游度假地",
        "category": "national_ski_resort",
        "batch": "第一批",
    },
    52: {
        "prefix": "mct_ski",
        "display_name": "国家级滑雪旅游度假地",
        "category": "national_ski_resort",
        "batch": "第二批",
    },
    59: {
        "prefix": "mct_ski",
        "display_name": "国家级滑雪旅游度假地",
        "category": "national_ski_resort",
        "batch": "第三批",
    },
    54: {
        "prefix": "mct_industry",
        "display_name": "国家工业旅游示范基地",
        "category": "national_industrial_tourism_demo_base",
        "batch": "",
    },
}


PROVINCIAL_REGIONS: tuple[dict[str, str], ...] = (
    {"code": "11", "name": "北京市", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "12", "name": "天津市", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "13", "name": "河北省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "14", "name": "山西省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "15", "name": "内蒙古自治区", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "21", "name": "辽宁省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "22", "name": "吉林省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "23", "name": "黑龙江省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "31", "name": "上海市", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "32", "name": "江苏省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "33", "name": "浙江省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "34", "name": "安徽省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "35", "name": "福建省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "36", "name": "江西省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "37", "name": "山东省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "41", "name": "河南省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "42", "name": "湖北省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "43", "name": "湖南省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "44", "name": "广东省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "45", "name": "广西壮族自治区", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "46", "name": "海南省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "50", "name": "重庆市", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "51", "name": "四川省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "52", "name": "贵州省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "53", "name": "云南省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "54", "name": "西藏自治区", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "61", "name": "陕西省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "62", "name": "甘肃省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "63", "name": "青海省", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "64", "name": "宁夏回族自治区", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "65", "name": "新疆维吾尔自治区", "official_url": "https://www.mct.gov.cn/tourism/"},
    {"code": "71", "name": "台湾省", "official_url": "https://www.taiwan.net.tw/"},
    {"code": "81", "name": "香港特别行政区", "official_url": "https://www.discoverhongkong.com/"},
    {"code": "82", "name": "澳门特别行政区", "official_url": "https://www.macaotourism.gov.mo/"},
)

_REGION_BY_NAME = {item["name"]: item for item in PROVINCIAL_REGIONS}
_REGION_BY_SHORT_NAME = {
    item["name"]
    .removesuffix("市")
    .removesuffix("省")
    .removesuffix("壮族自治区")
    .removesuffix("回族自治区")
    .removesuffix("维吾尔自治区")
    .removesuffix("自治区")
    .removesuffix("特别行政区"): item
    for item in PROVINCIAL_REGIONS
}

MCT_RECORD_FIELDS: tuple[str, ...] = (
    "id",
    "directoryId",
    "name",
    "provinceCodeDb",
    "provinceName",
    "provinceCode2",
    "provinceName2",
    "provinceCode3",
    "provinceName3",
    "year",
    "gradesName",
    "introduction",
    "contentSource",
    "updateTime",
    "provinceCode",
)
MCT_DIRECTORY_NODE_FIELDS: tuple[str, ...] = (
    "id",
    "name",
    "parentId",
    "orderNo",
    "hierarchy",
    "isDel",
    "isPublic",
)
NCHA_RECORD_FIELDS: tuple[str, ...] = (
    "nb_ID",
    "bwg_NB_ID",
    "nb_ND",
    "nb_BWGMC",
    "nb_ZLDJ_NAME",
    "nb_S_CODE",
    "nb_S_NAME",
    "nb_SS_CODE",
    "nb_SS_NAME",
    "nb_X_NAME",
    "nb_GSDZ",
    "nb_KFSJ",
    "nb_YYCGXX",
    "nb_MFKF",
    "nb_HLWZ",
    "nb_NDGZZS",
)
CONTACT_TEXT_FIELDS = {
    "introduction",
    "nb_BWGMC",
    "nb_S_NAME",
    "nb_SS_NAME",
    "nb_X_NAME",
    "nb_GSDZ",
    "nb_KFSJ",
    "nb_YYCGXX",
}
_EMAIL_PATTERN = re.compile(
    r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
    re.IGNORECASE,
)
_PHONE_PATTERN = re.compile(
    r"(?<!\d)(?:"
    r"(?:\+?86[-\s—–]*)?1[3-9]\d{9}"
    r"|(?:\+?86[-\s—–]*)?(?:\(0\d{2,3}\)|0\d{2,3}|\d{2})?"
    r"[\s\-—–~“”‘’\"']*\d{7,8}(?:\s*转\s*\d{1,6})?"
    r"|400[-\s—–]?\d{3}[-\s—–]?\d{4}"
    r")(?!\d)"
)


def _redact_contact_details(text: str) -> str:
    text = _EMAIL_PATTERN.sub("[联系方式已移除]", text)
    return _PHONE_PATTERN.sub("[联系方式已移除]", text)


def _pick_fields(source: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(source, dict):
        return {}
    clean: dict[str, Any] = {}
    for key in fields:
        if key not in source:
            continue
        value = source[key]
        clean[key] = (
            _redact_contact_details(value)
            if isinstance(value, str) and key in CONTACT_TEXT_FIELDS
            else copy.deepcopy(value)
        )
    return clean


def _sanitize_mct_directory_node(node: Any) -> dict[str, Any]:
    clean = _pick_fields(node, MCT_DIRECTORY_NODE_FIELDS)
    children = node.get("list") if isinstance(node, dict) else None
    if isinstance(children, list):
        clean["list"] = [_sanitize_mct_directory_node(child) for child in children]
    return clean


def sanitize_mct_payload(payload: Any) -> dict[str, Any]:
    """Keep only public catalog fields needed by the national KB builder."""
    if not isinstance(payload, dict):
        raise ValueError("MCT payload must be an object")
    clean: dict[str, Any] = {
        key: copy.deepcopy(payload[key]) for key in ("code", "message") if key in payload
    }
    data = payload.get("data")
    if isinstance(data, list):
        clean["data"] = [_sanitize_mct_directory_node(item) for item in data]
        return clean
    if isinstance(data, dict) and isinstance(data.get("contentList"), dict):
        content_list = data["contentList"]
        records = content_list.get("content")
        clean_content_list = {
            key: copy.deepcopy(content_list[key])
            for key in ("totalElements", "totalPages", "current", "size")
            if key in content_list
        }
        clean_content_list["content"] = [
            _pick_fields(record, MCT_RECORD_FIELDS)
            for record in (records if isinstance(records, list) else [])
        ]
        clean["data"] = {"contentList": clean_content_list}
        return clean
    clean["data"] = None
    return clean


def sanitize_ncha_payload(payload: Any) -> dict[str, Any]:
    """Keep annual-report museum fields used by RAG and drop personal/contact data."""
    if not isinstance(payload, dict):
        raise ValueError("NCHA payload must be an object")
    clean: dict[str, Any] = {
        key: copy.deepcopy(payload[key])
        for key in ("code", "message", "totalCount")
        if key in payload
    }
    rows = payload.get("rows")
    if isinstance(rows, dict):
        clean_rows = {
            key: copy.deepcopy(rows[key])
            for key in ("current", "size", "total", "pages", "totalCount")
            if key in rows
        }
        records = rows.get("records")
        clean_rows["records"] = [
            _pick_fields(record, NCHA_RECORD_FIELDS)
            for record in (records if isinstance(records, list) else [])
        ]
        clean["rows"] = clean_rows
    return clean


def _utc_iso(value: str | datetime) -> str:
    if isinstance(value, datetime):
        parsed = value if value.tzinfo else value.replace(tzinfo=UTC)
        return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _checksum(content: str) -> str:
    return "sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest()


def _tag(name: str) -> dict[str, str]:
    return {"name": name}


def _base_document(
    *,
    document_id: str,
    title: str,
    source_uri: str,
    license_name: str,
    publisher: str,
    source_ids: list[str],
    retrieved_at: str | datetime,
    valid_from: str | datetime | None,
    valid_until: str | datetime,
    region_codes: list[str],
    city_codes: list[str],
    categories: list[str],
    entity_ids: list[str],
    content_text: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    retrieved_iso = _utc_iso(retrieved_at)
    valid_from_iso = _utc_iso(valid_from or retrieved_at)
    valid_until_iso = _utc_iso(valid_until)
    content_text = _redact_contact_details(content_text)
    document = {
        "document_id": document_id,
        "title": title,
        "language": "zh-CN",
        "source_class": "official",
        "source_uri": source_uri,
        "source_ids": source_ids,
        "license": license_name,
        "publisher": publisher,
        "authority": "official",
        "retrieved_at": retrieved_iso,
        "valid_from": valid_from_iso,
        "valid_until": valid_until_iso,
        "city_codes": city_codes,
        "region_codes": region_codes,
        "categories": categories,
        "entity_ids": entity_ids,
        "review_status": "draft",
        "reviewer": None,
        "checksum": _checksum(content_text),
        "content_text": content_text,
        "freshness": "static_reference",
        "tags": list(categories),
    }
    if extra:
        document.update(extra)
    return document


def _region_code(raw: Any) -> str | None:
    digits = "".join(character for character in str(raw or "") if character.isdigit())
    return digits[:2] if len(digits) >= 2 else None


def normalize_mct_record(
    row: dict[str, Any],
    spec: dict[str, str],
    *,
    retrieved_at: str | datetime,
    valid_until: str | datetime,
) -> dict[str, Any]:
    name = str(row.get("name") or "").strip()
    record_id = str(row.get("id") or "").strip()
    if not name or not record_id:
        raise ValueError("MCT record requires id and name")

    regions: list[str] = []
    province_names: list[str] = []
    for code_key, name_key in (
        ("provinceCodeDb", "provinceName"),
        ("provinceCode2", "provinceName2"),
        ("provinceCode3", "provinceName3"),
    ):
        code = _region_code(row.get(code_key))
        if code and code not in regions:
            regions.append(code)
        province_name = str(row.get(name_key) or "").strip()
        if province_name and province_name not in province_names:
            province_names.append(province_name)

    display_name = spec["display_name"]
    category = spec["category"]
    batch = spec.get("batch") or ""
    year = str(row.get("year") or "").strip()
    introduction = str(row.get("introduction") or "").strip()
    source = str(row.get("contentSource") or "文化和旅游部政府门户网站").strip()
    categories = [category, "national_tourism_resource"]
    if category == "national_ski_resort":
        categories.append("winter_travel")
    elif category == "national_leisure_district":
        categories.append("city_walk")
    elif category == "national_tourism_resort":
        categories.append("vacation")
    elif category == "national_industrial_tourism_demo_base":
        categories.append("industrial_tourism")

    lines = [
        f"# {display_name}｜{name}",
        "",
        f"- 资源名称：{name}",
        f"- 资源类别：{display_name}",
        f"- 所属省级地区：{'、'.join(province_names) if province_names else '未标注'}",
    ]
    if batch:
        lines.append(f"- 批次：{batch}")
    if year:
        lines.append(f"- 名录年份：{year}")
    if introduction:
        lines.extend(["", "## 官方资料摘要", introduction])
    lines.extend(
        [
            "",
            "## 使用说明",
            "该条目来自国家级旅游资源名录，适合用于目的地候选发现、主题分类与行程组合。"
            "开放时间、预约、票价和临时闭园可能变化，不属于本静态知识条目的实时事实；"
            "出发前请以主管部门、景区或场馆官方渠道为准。",
        ]
    )
    content = "\n".join(lines).strip()
    return _base_document(
        document_id=f"{spec['prefix']}_{record_id}",
        title=f"{display_name}｜{name}",
        source_uri=f"https://www.mct.gov.cn/tourism/content?contentId={record_id}",
        license_name="Official-Public-Information",
        publisher="中华人民共和国文化和旅游部",
        source_ids=["SOURCE-MCT-TOURISM"],
        retrieved_at=retrieved_at,
        valid_from=retrieved_at,
        valid_until=valid_until,
        region_codes=regions,
        city_codes=[],
        categories=categories,
        entity_ids=[f"mct_resource_{record_id}"],
        content_text=content,
        extra={
            "source_record_id": record_id,
            "reported_year": year,
            "official_source": source,
            "batch": batch,
            "tags": [display_name, "national_tourism_resource"],
        },
    )


def normalize_museum_record(
    row: dict[str, Any],
    *,
    retrieved_at: str | datetime,
    valid_until: str | datetime,
) -> dict[str, Any]:
    record_id = str(row.get("nb_ID") or "").strip()
    name = str(row.get("nb_BWGMC") or "").strip()
    if not record_id or not name:
        raise ValueError("museum record requires nb_ID and nb_BWGMC")
    region_code = _region_code(row.get("nb_S_CODE"))
    city_code_digits = "".join(
        character for character in str(row.get("nb_SS_CODE") or "") if character.isdigit()
    )
    city_code = city_code_digits if len(city_code_digits) == 6 else ""
    website = str(row.get("nb_HLWZ") or "").strip()
    source_uri = (
        website
        if website.startswith(("http://", "https://"))
        else (
            "http://nb.ncha.gov.cn/museumdetail.html"
            f"?msg={row.get('bwg_NB_ID') or record_id}&nianfen={row.get('nb_ND') or 2025}"
        )
    )
    free_status = "是" if str(row.get("nb_MFKF") or "").upper() == "YES" else "否或未标注"
    lines = [
        f"# 国家一级博物馆｜{name}",
        "",
        f"- 博物馆名称：{name}",
        f"- 质量等级：国家{str(row.get('nb_ZLDJ_NAME') or '一级').replace('国家', '')}博物馆",
        f"- 年度报告：{row.get('nb_ND') or '2025'} 年",
        f"- 所在地：{' '.join(filter(None, [row.get('nb_S_NAME'), row.get('nb_SS_NAME'), row.get('nb_X_NAME')]))}",
        f"- 地址：{row.get('nb_GSDZ') or '未标注'}",
        f"- 免费开放：{free_status}",
        f"- 官方网址：{website or '未标注'}",
    ]
    if row.get("nb_KFSJ"):
        lines.append(f"- 开放时间：{row['nb_KFSJ']}")
    if row.get("nb_YYCGXX"):
        lines.append(f"- 预约与参观说明：{row['nb_YYCGXX']}")
    lines.extend(
        [
            "",
            "## 博物馆需预约与开放参考",
            "以上开放时间与预约说明来自全国博物馆年度报告信息系统，属于静态参考信息。"
            "临时闭馆、节假日安排、预约名额与展览变化须以博物馆官方公告为准。",
        ]
    )
    content = "\n".join(lines).strip()
    categories = [
        "museum",
        "national_first_class_museum",
        "culture",
        "reservation_reference",
        "rainy_day",
    ]
    return _base_document(
        document_id=f"museum_{record_id}",
        title=f"国家一级博物馆｜{name}",
        source_uri=source_uri,
        license_name="Official-Public-Information",
        publisher="国家文物局·全国博物馆年度报告信息系统",
        source_ids=["SOURCE-NCHA-MUSEUMS"],
        retrieved_at=retrieved_at,
        valid_from=retrieved_at,
        valid_until=valid_until,
        region_codes=[region_code] if region_code else [],
        city_codes=[city_code] if city_code else [],
        categories=categories,
        entity_ids=[f"museum_{record_id}"],
        content_text=content,
        extra={
            "source_record_id": record_id,
            "museum_name": name,
            "province_name": str(row.get("nb_S_NAME") or ""),
            "city_name": str(row.get("nb_SS_NAME") or ""),
            "reported_year": str(row.get("nb_ND") or ""),
            "tags": ["一级博物馆", *categories],
        },
    )


def normalize_unesco_record(
    row: dict[str, Any],
    province_mapping: dict[str, dict[str, list[str]]],
    *,
    retrieved_at: str | datetime,
    valid_until: str | datetime,
) -> dict[str, Any]:
    whc_id = str(row.get("id_no") or "").strip()
    name = str(row.get("name_zh") or row.get("name_en") or "").strip()
    if not whc_id or not name:
        raise ValueError("UNESCO record requires id_no and name")
    category_raw = str(row.get("category") or "").lower()
    category_label = {
        "cultural": "文化遗产",
        "natural": "自然遗产",
        "mixed": "文化和自然双遗产",
    }.get(category_raw, "世界遗产")
    regions = [
        _region_code(item) for item in (province_mapping.get(whc_id, {}).get("provinces") or [])
    ]
    regions = [item for index, item in enumerate(regions) if item and item not in regions[:index]]
    area = row.get("area_hectares")
    lines = [
        f"# 世界遗产｜{name}",
        "",
        f"- 遗产名称：{name}",
        f"- 英文名称：{row.get('name_en') or name}",
        f"- UNESCO 编号：{whc_id}",
        f"- 遗产类别：{category_label}",
        f"- 列入年份：{row.get('date_inscribed') or '未标注'}",
        f"- 符合标准：{row.get('criteria_txt') or '未标注'}",
        f"- 遗产区面积：{area if area not in (None, '') else '未标注'} 公顷",
        f"- 跨国遗产：{'是' if row.get('transnational') else '否'}",
        "",
        "## 旅行规划提示",
        "世界遗产信息用于文化背景、资源等级和目的地选择。遗产地可能由多个片区组成，"
        "开放范围、预约、交通与临时保护措施须以遗产地官方渠道为准。",
    ]
    categories = ["world_heritage", category_raw or "heritage", "culture"]
    if category_raw in {"natural", "mixed"}:
        categories.append("nature")
    return _base_document(
        document_id=f"unesco_{whc_id}",
        title=f"世界遗产｜{name}",
        source_uri=f"https://whc.unesco.org/en/list/{whc_id}/",
        license_name="CC-BY-SA-3.0-IGO",
        publisher="UNESCO World Heritage Centre",
        source_ids=["SOURCE-UNESCO-WHC", "SOURCE-CHINACIV-MAPPING"],
        retrieved_at=retrieved_at,
        valid_from=retrieved_at,
        valid_until=valid_until,
        region_codes=regions,
        city_codes=[],
        categories=categories,
        entity_ids=[f"whc_{whc_id}"],
        content_text="\n".join(lines).strip(),
        extra={
            "source_record_id": whc_id,
            "unesco_category": category_raw,
            "inscribed_year": str(row.get("date_inscribed") or ""),
        },
    )


def normalize_national_park_record(
    row: dict[str, Any],
    *,
    retrieved_at: str | datetime,
    valid_until: str | datetime,
    ordinal: int,
) -> dict[str, Any]:
    name = str(row.get("name") or "").strip()
    if not name:
        raise ValueError("national park record requires name")
    metrics = row.get("metrics") or {}
    area = metrics.get("area_km2", row.get("area_km2"))
    established = str(metrics.get("established") or row.get("established") or "2021-10-12")
    regions = [
        _region_code(item) for item in (metrics.get("provinces") or row.get("provinces") or [])
    ]
    regions = [item for index, item in enumerate(regions) if item and item not in regions[:index]]
    area_text = f"{int(area):,}" if isinstance(area, (int, float)) else "未标注"
    lines = [
        f"# 国家公园｜{name}",
        "",
        f"- 国家公园名称：{name}",
        f"- 正式设立时间：{established}",
        f"- 保护面积：{area_text} 平方公里",
        f"- 所属省级地区代码：{'、'.join(regions) if regions else '未标注'}",
        "",
        "## 旅行规划提示",
        "国家公园强调生态保护与分区管理，旅游开放范围、预约、交通和露营规则可能随季节和保护要求调整。"
        "本条目用于识别国家级自然保护与生态旅游目的地，具体进入规则以国家林草部门和公园管理机构公告为准。",
    ]
    categories = ["national_park", "nature", "outdoor", "eco_tourism"]
    return _base_document(
        document_id=f"national_park_{ordinal:02d}",
        title=f"国家公园｜{name}",
        source_uri="https://www.news.cn/politics/2021-10/13/c_1127950871.htm",
        license_name="Official-Public-Information; mapping: see source_ids",
        publisher="国家林业和草原局（国家公园管理局）·新华网",
        source_ids=["SOURCE-NATIONAL-PARKS", "SOURCE-CHINACIV-MAPPING"],
        retrieved_at=retrieved_at,
        valid_from=retrieved_at,
        valid_until=valid_until,
        region_codes=regions,
        city_codes=[],
        categories=categories,
        entity_ids=[f"national_park_{ordinal:02d}"],
        content_text="\n".join(lines).strip(),
        extra={
            "source_record_id": str(row.get("id") or f"national_park_{ordinal:02d}"),
            "established": established,
            "area_km2": area,
        },
    )


def _tag_names(document: dict[str, Any]) -> set[str]:
    tags = document.get("tags") or []
    return {str(item.get("name")) if isinstance(item, dict) else str(item) for item in tags if item}


def _source_urls_for_region(region: dict[str, str], documents: list[dict[str, Any]]) -> str:
    if region["code"] in {
        "11",
        "12",
        "13",
        "14",
        "15",
        "21",
        "22",
        "23",
        "31",
        "32",
        "33",
        "34",
        "35",
        "36",
        "37",
        "41",
        "42",
        "43",
        "44",
        "45",
        "46",
        "50",
        "51",
        "52",
        "53",
        "54",
        "61",
        "62",
        "63",
        "64",
        "65",
    }:
        return "https://www.mct.gov.cn/tourism/"
    return region["official_url"]


def build_province_documents(
    documents: list[dict[str, Any]],
    *,
    retrieved_at: str | datetime,
    valid_until: str | datetime,
) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for region in PROVINCIAL_REGIONS:
        code = region["code"]
        matching = [doc for doc in documents if code in (doc.get("region_codes") or [])]
        counts = {
            "国家5A级旅游景区": sum(
                "5a_scenic_area" in doc.get("categories", []) for doc in matching
            ),
            "国家级旅游度假区": sum(
                "national_tourism_resort" in doc.get("categories", []) for doc in matching
            ),
            "国家级旅游休闲街区": sum(
                "national_leisure_district" in doc.get("categories", []) for doc in matching
            ),
            "国家级滑雪旅游度假地": sum(
                "national_ski_resort" in doc.get("categories", []) for doc in matching
            ),
            "国家工业旅游示范基地": sum(
                "national_industrial_tourism_demo_base" in doc.get("categories", [])
                for doc in matching
            ),
            "国家一级博物馆": sum(
                "national_first_class_museum" in doc.get("categories", []) for doc in matching
            ),
            "世界遗产": sum("world_heritage" in doc.get("categories", []) for doc in matching),
            "国家公园": sum("national_park" in doc.get("categories", []) for doc in matching),
        }
        lines = [
            f"# {region['name']}全国重点旅游资源概览",
            "",
            f"- 省级行政区：{region['name']}",
            f"- 行政区划代码：{code}",
            *[f"- {label}：{count} 家" for label, count in counts.items()],
        ]
        listed = []
        for category, label in (
            ("5a_scenic_area", "国家5A级旅游景区"),
            ("national_tourism_resort", "国家级旅游度假区"),
            ("national_leisure_district", "国家级旅游休闲街区"),
            ("national_ski_resort", "国家级滑雪旅游度假地"),
            ("national_industrial_tourism_demo_base", "国家工业旅游示范基地"),
            ("national_first_class_museum", "国家一级博物馆"),
            ("world_heritage", "世界遗产"),
            ("national_park", "国家公园"),
        ):
            names = [
                str(doc.get("title", "")).split("｜")[-1]
                for doc in matching
                if category in doc.get("categories", [])
            ]
            if names:
                listed.extend(
                    [
                        "",
                        f"## {label}",
                        "、".join(names[:80]) + ("等" if len(names) > 80 else ""),
                    ]
                )
        if not matching and code in {"71", "81", "82"}:
            lines.extend(
                [
                    "",
                    "本次国家级名录数据中未收录该地区的全国5A景区、国家级度假区或国家一级博物馆记录；"
                    "不能据此判断当地没有旅游资源。请通过当地官方旅游网站进一步核实。",
                ]
            )
        lines.extend(
            [
                "",
                "## 使用说明",
                "本概览汇总国家级公开名录，用于区域目的地发现与行程规划。"
                "各资源和场馆的开放、预约、票价、天气及交通状态需在出发前通过官方渠道复核。",
            ]
        )
        content = "\n".join(lines + listed).strip()
        output.append(
            _base_document(
                document_id=f"region_{code}",
                title=f"{region['name']}全国重点旅游资源概览",
                source_uri=_source_urls_for_region(region, documents),
                license_name="Mixed-Official-Public-Information-and-CC-BY-SA-3.0-IGO",
                publisher="文化和旅游部、国家文物局及地区官方旅游机构公开名录",
                source_ids=[
                    "SOURCE-MCT-TOURISM",
                    "SOURCE-NCHA-MUSEUMS",
                    "SOURCE-UNESCO-WHC",
                    "SOURCE-NATIONAL-PARKS",
                    "SOURCE-CHINACIV-MAPPING",
                ],
                retrieved_at=retrieved_at,
                valid_from=retrieved_at,
                valid_until=valid_until,
                region_codes=[code],
                city_codes=[],
                categories=["province_overview", "travel_planning", "national_tourism_resource"],
                entity_ids=[f"region_{code}"],
                content_text=content,
                extra={"region_name": region["name"], "region_counts": counts},
            )
        )
    return output


def build_city_documents(
    documents: list[dict[str, Any]],
    *,
    retrieved_at: str | datetime,
    valid_until: str | datetime,
    min_museums: int = 2,
) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for document in documents:
        if "national_first_class_museum" not in document.get("categories", []):
            continue
        city_code = (document.get("city_codes") or [""])[0]
        if city_code:
            grouped.setdefault(city_code, []).append(document)

    output: list[dict[str, Any]] = []
    for city_code, museums in sorted(grouped.items()):
        if len(museums) < min_museums:
            continue
        first = museums[0]
        city_name = str(first.get("city_name") or first.get("title") or city_code)
        province_name = str(first.get("province_name") or "")
        region_codes = sorted(
            {code for museum in museums for code in (museum.get("region_codes") or [])}
        )
        names = [
            str(museum.get("museum_name") or museum.get("title") or "").split("｜")[-1]
            for museum in museums
        ]
        lines = [
            f"# {city_name}重点旅游城市概览",
            "",
            f"- 所在地：{province_name or '未标注'} {city_name}",
            f"- 国家一级博物馆 {len(museums)} 家",
            "",
            "## 国家一级博物馆",
            "、".join(names[:80]) + ("等" if len(names) > 80 else ""),
            "",
            "## 旅行规划提示",
            "本城市条目的入选依据是拥有至少 2 家国家一级博物馆，可作为文化、博物馆及雨天室内行程候选。"
            "具体开放时间、预约与闭馆信息须通过各馆官方渠道核实。",
        ]
        output.append(
            _base_document(
                document_id=f"city_{city_code}",
                title=f"{city_name}重点旅游城市概览",
                source_uri="http://nb.ncha.gov.cn/museum.html",
                license_name="Official-Public-Information",
                publisher="国家文物局·全国博物馆年度报告信息系统",
                source_ids=["SOURCE-NCHA-MUSEUMS"],
                retrieved_at=retrieved_at,
                valid_from=retrieved_at,
                valid_until=valid_until,
                region_codes=region_codes,
                city_codes=[city_code],
                categories=["key_city", "city_overview", "museum", "rainy_day"],
                entity_ids=[f"city_{city_code}"]
                + [str(museum.get("document_id")) for museum in museums],
                content_text="\n".join(lines).strip(),
                extra={
                    "city_name": city_name,
                    "province_name": province_name,
                    "museum_count": len(museums),
                },
            )
        )
    return output


def validate_documents(documents: list[dict[str, Any]]) -> dict[str, Any]:
    errors: list[str] = []
    seen_ids: set[str] = set()
    seen_checksums: set[str] = set()
    required = {
        "document_id",
        "title",
        "language",
        "source_class",
        "source_uri",
        "source_ids",
        "license",
        "publisher",
        "authority",
        "retrieved_at",
        "valid_until",
        "categories",
        "review_status",
        "freshness",
        "checksum",
        "content_text",
    }
    for index, document in enumerate(documents):
        missing = required - set(document)
        if missing:
            errors.append(f"document[{index}] missing fields: {sorted(missing)}")
            continue
        document_id = str(document["document_id"])
        if document_id in seen_ids:
            errors.append(f"duplicate document_id: {document_id}")
        seen_ids.add(document_id)
        if document["checksum"] in seen_checksums:
            errors.append(f"duplicate checksum: {document['checksum']}")
        seen_checksums.add(document["checksum"])
        if document["checksum"] != _checksum(str(document["content_text"])):
            errors.append(f"checksum mismatch: {document_id}")
        if document["review_status"] not in {"draft", "approved"}:
            errors.append(f"invalid review_status: {document_id}")
        if not document["categories"]:
            errors.append(f"empty categories: {document_id}")
        if str(document["license"]).strip().upper() in {"", "UNKNOWN"}:
            errors.append(f"invalid license: {document_id}")
    return {
        "valid": not errors,
        "errors": errors,
        "total": len(documents),
        "draft_count": sum(doc.get("review_status") == "draft" for doc in documents),
        "approved_count": sum(doc.get("review_status") == "approved" for doc in documents),
    }


def approve_documents(
    documents: list[dict[str, Any]],
    *,
    confirm: bool,
    reviewer: str,
    approved_at: datetime,
) -> list[dict[str, Any]]:
    if not confirm:
        raise ValueError("explicit confirmation is required before approving the national dataset")
    report = validate_documents(documents)
    if not report["valid"]:
        raise ValueError("dataset validation failed: " + "; ".join(report["errors"][:5]))
    timestamp = _utc_iso(approved_at)
    approved: list[dict[str, Any]] = []
    for source in documents:
        document = copy.deepcopy(source)
        document["review_status"] = "approved"
        document["reviewer"] = reviewer
        document["reviewed_at"] = timestamp
        approved.append(document)
    return approved
