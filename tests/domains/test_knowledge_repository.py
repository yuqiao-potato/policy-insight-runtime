from policy_runtime.domains.knowledge.repository import normalize_knowledge_record


def test_normalize_knowledge_record_exposes_runtime_knowledge_contract():
    record = normalize_knowledge_record(
        {
            "knowledge_id": "  kb-123  ",
            "country": "  TZ  ",
            "topic": "  license_change.policy_status  ",
            "current_value": "  审批收紧  ",
            "value_type": "  text  ",
            "effective_date": "2026-05-01",
            "source_event_id": "  evt-123  ",
            "source_url": " https://regulator.example/tz/rule ",
            "source_name": "  Tanzania Gaming Board  ",
            "event_title": "  Licensing circular  ",
            "summary": "  New rule confirmed.  ",
        }
    )

    assert record == {
        "knowledge_id": "kb-123",
        "country": "TZ",
        "topic": "license_change.policy_status",
        "current_value": "审批收紧",
        "value_type": "text",
        "effective_date": "2026-05-01",
        "source_event_id": "evt-123",
        "source_url": "https://regulator.example/tz/rule",
        "source_name": "Tanzania Gaming Board",
        "event_title": "Licensing circular",
        "summary": "New rule confirmed.",
    }
