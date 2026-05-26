from policy_runtime.domains.inventory.repository import normalize_inventory_record
from policy_runtime.domains.policy_events.repository import normalize_event_record
from policy_runtime.domains.inventory.repository import (
    get_inventory_source_type_overview,
    list_regulator_sources_by_country,
)


def test_normalize_inventory_record_exposes_name_country_and_source_tier():
    record = normalize_inventory_record(
        {
            "name": "Betting Control and Licensing Board",
            "country": "KE",
            "source_tier": "t1",
        }
    )
    assert record["name"] == "Betting Control and Licensing Board"
    assert record["country"] == "KE"
    assert record["source_tier"] == "t1"


def test_normalize_inventory_record_trims_whitespace_and_falls_back_to_empty_strings():
    record = normalize_inventory_record(
        {
            "name": "  Betting Control and Licensing Board  ",
            "country": "  KE  ",
            "source_tier": None,
        }
    )

    assert record == {
        "name": "Betting Control and Licensing Board",
        "country": "KE",
        "source_tier": "",
        "source_kind": "",
        "institution_role": "",
    }


def test_normalize_event_record_exposes_trimmed_event_contract():
    record = normalize_event_record(
        {
            "event_id": "  evt-123  ",
            "country": "  KE  ",
            "title": "  Licensing notice  ",
        }
    )

    assert record == {
        "event_id": "evt-123",
        "country": "KE",
        "title": "Licensing notice",
    }


def test_list_regulator_sources_by_country_reads_default_inventory_semantics():
    records = list_regulator_sources_by_country("KE")

    assert records
    assert any(record["name"] == "Betting Control and Licensing Board" for record in records)
    assert all(record["country"] == "KE" for record in records)
    assert all(record["source_kind"] == "official_regulator" for record in records)


def test_get_inventory_source_type_overview_groups_tracked_sources():
    overview = get_inventory_source_type_overview()

    assert overview["regulator"] > 0
    assert overview["government_or_legislature"] > 0
    assert overview["tax_or_finance"] > 0
    assert overview["credible_media"] > 0
