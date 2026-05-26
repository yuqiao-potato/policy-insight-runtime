def get_capability_catalog() -> dict[str, list[str]]:
    return {
        "supports": [
            "capability_intro",
            "inventory_qa",
            "ops_status_qa",
            "evidence_answer",
        ]
    }
