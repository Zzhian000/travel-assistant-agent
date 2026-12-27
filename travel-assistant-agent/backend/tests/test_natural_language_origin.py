from __future__ import annotations

from datetime import UTC, datetime

from app.contract_mapping import contract_brief_from_internal, legacy_brief_from_request
from app.contract_schemas import TripPlanCreateRequest


def test_raw_text_keeps_origin_and_destination_distinct() -> None:
    payload = TripPlanCreateRequest(
        input_mode="natural_language",
        raw_text="从北京出发去湛江玩3天，预算3000元，1个人，想慢一点",
    )
    brief = legacy_brief_from_request(payload)

    assert brief["origin"] == "北京"
    assert brief["destination"] == "湛江"


def test_structured_origin_is_preserved_in_contract_brief() -> None:
    payload = TripPlanCreateRequest(
        input_mode="form",
        brief={
            "origin": "湛江",
            "destinations": [{"name": "北京"}],
            "start_date": "2027-01-01",
            "end_date": "2027-01-03",
            "traveler_count": 1,
            "budget": {"amount_minor": 300000, "currency": "CNY", "basis": "total"},
            "preferences": ["慢节奏"],
            "pace": "relaxed",
        },
    )
    internal = legacy_brief_from_request(payload)
    contract = contract_brief_from_internal(
        internal,
        normalized_at=datetime(2026, 12, 26, tzinfo=UTC),
    )

    assert internal["origin"] == "湛江"
    assert contract.origin == "湛江"
    assert contract.destinations[0].name == "北京"
