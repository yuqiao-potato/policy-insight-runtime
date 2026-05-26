from __future__ import annotations

from typing import Any

RUNTIME_PLACEHOLDER_TABLE_NAMES = {
    "policy_runtime_event_board",
    "policy_runtime_important_notification_board",
    "policy_runtime_receipt_detail",
    "policy_runtime_event_timeline",
}


def list_runtime_placeholder_tables(tables: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        table
        for table in tables
        if str(table.get("name") or "").strip() in RUNTIME_PLACEHOLDER_TABLE_NAMES
    ]
