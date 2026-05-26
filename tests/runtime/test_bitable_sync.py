from __future__ import annotations

import json
from datetime import UTC, datetime

from policy_runtime.app.workers import tasks
from policy_runtime.infrastructure.lark.client import LarkAPIError


class FakeBitableClient:
    def __init__(self) -> None:
        self.table_names_by_id: dict[str, str] = {}
        self.fields_by_table_id: dict[str, set[str]] = {}
        self.field_defs_by_table_id: dict[str, dict[str, dict[str, object]]] = {}
        self.records_by_table_id: dict[str, dict[str, dict[str, object]]] = {}
        self.created_tables: list[str] = []
        self.created_fields: list[dict[str, object]] = []
        self.deleted_fields: list[dict[str, object]] = []
        self.created_records: list[dict[str, object]] = []
        self.updated_records: list[dict[str, object]] = []

    def list_bitable_tables(self, *, app_token: str) -> dict[str, object]:
        return {
            "items": [
                {"table_id": table_id, "name": name}
                for table_id, name in self.table_names_by_id.items()
            ]
        }

    def create_bitable_table(self, *, app_token: str, name: str) -> dict[str, object]:
        table_id = f"tbl_{len(self.table_names_by_id) + 1}"
        self.table_names_by_id[table_id] = name
        self.fields_by_table_id.setdefault(table_id, set())
        self.field_defs_by_table_id.setdefault(table_id, {})
        self.records_by_table_id.setdefault(table_id, {})
        self.created_tables.append(name)
        return {"table_id": table_id, "status_code": 200}

    def list_bitable_fields(self, *, app_token: str, table_id: str) -> dict[str, object]:
        field_defs = self.field_defs_by_table_id.get(table_id, {})
        if field_defs:
            items = []
            for field_name in sorted(field_defs):
                payload = dict(field_defs[field_name])
                payload["field_name"] = field_name
                items.append(payload)
            return {"items": items}
        return {
            "items": [
                {"field_name": field_name}
                for field_name in sorted(self.fields_by_table_id.get(table_id, set()))
            ]
        }

    def create_bitable_field(
        self,
        *,
        app_token: str,
        table_id: str,
        field_name: str,
        field_type: int,
        property: dict[str, object] | None = None,
    ) -> dict[str, object]:
        self.fields_by_table_id.setdefault(table_id, set()).add(field_name)
        self.field_defs_by_table_id.setdefault(table_id, {})[field_name] = {
            "type": field_type,
            "property": dict(property or {}),
        }
        payload = {
            "table_id": table_id,
            "field_name": field_name,
            "field_type": field_type,
            "property": dict(property or {}),
        }
        self.created_fields.append(payload)
        return {"field_id": f"fld_{field_name}", "status_code": 200}

    def delete_bitable_field(
        self,
        *,
        app_token: str,
        table_id: str,
        field_id: str,
    ) -> dict[str, object]:
        field_defs = self.field_defs_by_table_id.setdefault(table_id, {})
        field_name = None
        for current_name, payload in list(field_defs.items()):
            if str(payload.get("field_id") or "") == field_id:
                field_name = current_name
                break
        if field_name is not None:
            field_defs.pop(field_name, None)
            self.fields_by_table_id.setdefault(table_id, set()).discard(field_name)
        self.deleted_fields.append(
            {
                "table_id": table_id,
                "field_id": field_id,
                "field_name": field_name,
            }
        )
        return {"field_id": field_id, "status_code": 200}

    def set_field_schema(
        self,
        table_id: str,
        field_name: str,
        *,
        field_type: int,
        options: list[str] | None = None,
    ) -> None:
        property_payload: dict[str, object] = {}
        if options is not None:
            property_payload["options"] = [{"name": option, "color": index % 54} for index, option in enumerate(options)]
        self.fields_by_table_id.setdefault(table_id, set()).add(field_name)
        self.field_defs_by_table_id.setdefault(table_id, {})[field_name] = {
            "field_id": f"fld_{field_name}",
            "type": field_type,
            "property": property_payload,
        }

    def _validate_fields(self, table_id: str, fields: dict[str, object]) -> None:
        field_defs = self.field_defs_by_table_id.get(table_id, {})
        for field_name, value in fields.items():
            field_def = field_defs.get(field_name)
            if not field_def:
                continue
            field_type = int(field_def.get("type") or 0)
            option_names = {
                str(option.get("name") or "").strip()
                for option in list((field_def.get("property") or {}).get("options") or [])
                if isinstance(option, dict) and str(option.get("name") or "").strip()
            }
            if field_type == 3:
                if not isinstance(value, str):
                    raise LarkAPIError("Failed Lark request: MultiSelectFieldConvFail")
                if option_names and value not in option_names:
                    raise LarkAPIError("Failed Lark request: MultiSelectFieldConvFail")
            if field_type == 4:
                if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                    raise LarkAPIError("Failed Lark request: MultiSelectFieldConvFail")
                if option_names and any(item not in option_names for item in value):
                    raise LarkAPIError("Failed Lark request: MultiSelectFieldConvFail")

    def search_bitable_records(
        self,
        *,
        app_token: str,
        table_id: str,
        filter_payload: dict[str, object] | None = None,
        page_size: int = 20,
    ) -> dict[str, object]:
        condition = list((filter_payload or {}).get("conditions") or [])[0]
        field_name = str(condition.get("field_name") or "")
        values = list(condition.get("value") or [])
        target_value = values[0] if values else None
        items = []
        for record_id, payload in self.records_by_table_id.get(table_id, {}).items():
            if payload["fields"].get(field_name) == target_value:
                items.append({"record_id": record_id, "fields": dict(payload["fields"])})
        return {"items": items}

    def list_bitable_records(
        self,
        *,
        app_token: str,
        table_id: str,
        page_size: int = 200,
        page_token: str | None = None,
    ) -> dict[str, object]:
        items = [
            {"record_id": record_id, "fields": dict(payload["fields"])}
            for record_id, payload in self.records_by_table_id.get(table_id, {}).items()
        ]
        return {"items": items, "has_more": False, "page_token": None}

    def create_bitable_record(
        self,
        *,
        app_token: str,
        table_id: str,
        fields: dict[str, object],
    ) -> dict[str, object]:
        self._validate_fields(table_id, fields)
        record_id = f"rec_{len(self.records_by_table_id.get(table_id, {})) + 1}"
        self.records_by_table_id.setdefault(table_id, {})[record_id] = {"fields": dict(fields)}
        self.created_records.append({"table_id": table_id, "record_id": record_id, "fields": dict(fields)})
        return {"record_id": record_id, "status_code": 200}

    def update_bitable_record(
        self,
        *,
        app_token: str,
        table_id: str,
        record_id: str,
        fields: dict[str, object],
    ) -> dict[str, object]:
        self._validate_fields(table_id, fields)
        self.records_by_table_id.setdefault(table_id, {})[record_id] = {"fields": dict(fields)}
        self.updated_records.append({"table_id": table_id, "record_id": record_id, "fields": dict(fields)})
        return {"record_id": record_id, "status_code": 200}

    def batch_create_bitable_records(
        self,
        *,
        app_token: str,
        table_id: str,
        records: list[dict[str, object]],
    ) -> dict[str, object]:
        items = []
        for fields in records:
            result = self.create_bitable_record(app_token=app_token, table_id=table_id, fields=fields)
            items.append(result)
        return {"items": items, "status_code": 200}

    def delete_bitable_record(
        self,
        *,
        app_token: str,
        table_id: str,
        record_id: str,
    ) -> dict[str, object]:
        self.records_by_table_id.setdefault(table_id, {}).pop(record_id, None)
        return {"record_id": record_id, "status_code": 200}

    def batch_delete_bitable_records(
        self,
        *,
        app_token: str,
        table_id: str,
        record_ids: list[str],
    ) -> dict[str, object]:
        items = []
        for record_id in record_ids:
            items.append(self.delete_bitable_record(app_token=app_token, table_id=table_id, record_id=record_id))
        return {"items": items, "status_code": 200}


def test_list_runtime_placeholder_tables_identifies_runtime_placeholder_table_names() -> None:
    from policy_runtime.infrastructure.bitable.cleanup import list_runtime_placeholder_tables

    tables = [
        {"table_id": "tbl_1", "name": "技术同步表"},
        {"table_id": "tbl_2", "name": "policy_runtime_event_board"},
        {"table_id": "tbl_3", "name": "policy_runtime_receipt_detail"},
        {"table_id": "tbl_4", "name": "其他表"},
        {"table_id": "tbl_5", "name": "policy_runtime_event_timeline"},
        {"table_id": "tbl_6", "name": "policy_runtime_important_notification_board"},
    ]

    placeholders = list_runtime_placeholder_tables(tables)

    assert placeholders == [
        {"table_id": "tbl_2", "name": "policy_runtime_event_board"},
        {"table_id": "tbl_3", "name": "policy_runtime_receipt_detail"},
        {"table_id": "tbl_5", "name": "policy_runtime_event_timeline"},
        {"table_id": "tbl_6", "name": "policy_runtime_important_notification_board"},
    ]


def test_fake_bitable_client_batch_delete_bitable_records_removes_requested_records() -> None:
    client = FakeBitableClient()
    client.records_by_table_id["tbl_1"] = {
        "rec_1": {"fields": {"name": "one"}},
        "rec_2": {"fields": {"name": "two"}},
        "rec_3": {"fields": {"name": "three"}},
    }

    result = client.batch_delete_bitable_records(
        app_token="bit_app_123",
        table_id="tbl_1",
        record_ids=["rec_1", "rec_3"],
    )

    assert result == {
        "items": [
            {"record_id": "rec_1", "status_code": 200},
            {"record_id": "rec_3", "status_code": 200},
        ],
        "status_code": 200,
    }
    assert client.records_by_table_id["tbl_1"] == {
        "rec_2": {"fields": {"name": "two"}},
    }


def test_runtime_bitable_service_lists_placeholder_tables_from_tables_payload() -> None:
    from policy_runtime.infrastructure.bitable.service import RuntimeBitableService
    from policy_runtime.infrastructure.config import RuntimeSettings

    class FakeClientWithCleanup(FakeBitableClient):
        def list_bitable_tables(self, *, app_token: str, page_size: int = 200, page_token: str | None = None) -> dict[str, object]:
            return {
                "items": [
                    {"table_id": "tbl_1", "name": "policy_runtime_event_board"},
                    {"table_id": "tbl_2", "name": "运营事件看板"},
                    {"table_id": "tbl_3", "name": "policy_runtime_event_timeline"},
                ]
            }

    service = RuntimeBitableService(settings=RuntimeSettings(lark_bitable_app_token="bit_app_123"), client=FakeClientWithCleanup())

    result = service.list_placeholder_tables()

    assert result == [
        {"table_id": "tbl_1", "name": "policy_runtime_event_board"},
        {"table_id": "tbl_3", "name": "policy_runtime_event_timeline"},
    ]


def test_runtime_bitable_service_audits_placeholder_tables_with_record_counts() -> None:
    from policy_runtime.infrastructure.bitable.service import RuntimeBitableService
    from policy_runtime.infrastructure.config import RuntimeSettings

    class FakeClientWithPlaceholderTables(FakeBitableClient):
        def list_bitable_tables(
            self,
            *,
            app_token: str,
            page_size: int = 200,
            page_token: str | None = None,
        ) -> dict[str, object]:
            return {
                "items": [
                    {"table_id": "tbl_1", "name": "policy_runtime_event_board"},
                    {"table_id": "tbl_2", "name": "运营事件看板"},
                    {"table_id": "tbl_3", "name": "policy_runtime_receipt_detail"},
                ]
            }

    client = FakeClientWithPlaceholderTables()
    client.records_by_table_id["tbl_1"] = {
        "rec_1": {"fields": {"事件ID": "evt-1"}},
        "rec_2": {"fields": {"事件ID": "evt-2"}},
    }
    client.records_by_table_id["tbl_3"] = {
        "rec_3": {"fields": {"回执ID": "rcpt-1"}},
    }
    service = RuntimeBitableService(
        settings=RuntimeSettings(lark_bitable_app_token="bit_app_123"),
        client=client,
    )

    result = service.audit_placeholder_tables()

    assert result == {
        "app_token": "bit_app_123",
        "placeholder_table_count": 2,
        "placeholders": [
            {
                "table_id": "tbl_1",
                "name": "policy_runtime_event_board",
                "record_count": 2,
            },
            {
                "table_id": "tbl_3",
                "name": "policy_runtime_receipt_detail",
                "record_count": 1,
            },
        ],
    }


def test_runtime_bitable_service_audits_table_contracts_and_separates_legacy_fields() -> None:
    from policy_runtime.infrastructure.bitable.service import RuntimeBitableService
    from policy_runtime.infrastructure.config import RuntimeSettings

    settings = RuntimeSettings(lark_bitable_app_token="bit_app_123")
    client = FakeBitableClient()
    service = RuntimeBitableService(settings=settings, client=client)
    workspace = service.ensure_workspace()

    important_table_id = workspace["tables"]["important_notification_board"]["table_id"]
    client.set_field_schema(important_table_id, "多行文本", field_type=1)
    client.set_field_schema(important_table_id, "父记录", field_type=18)

    result = service.audit_table_contracts()

    assert result["table_drift_count"] == 1
    assert result["tables"]["important_notification_board"] == {
        "table_name": "强通知运营看板",
        "table_id": important_table_id,
        "actual_field_count": 18,
        "expected_field_count": 16,
        "system_extra_fields": ["多行文本"],
        "legacy_extra_fields": ["父记录"],
        "missing_fields": [],
        "status": "drift",
    }


def test_runtime_bitable_service_clear_legacy_fields_defaults_to_dry_run() -> None:
    from policy_runtime.infrastructure.bitable.service import RuntimeBitableService
    from policy_runtime.infrastructure.config import RuntimeSettings

    settings = RuntimeSettings(lark_bitable_app_token="bit_app_123")
    client = FakeBitableClient()
    service = RuntimeBitableService(settings=settings, client=client)
    workspace = service.ensure_workspace()

    important_table_id = workspace["tables"]["important_notification_board"]["table_id"]
    client.set_field_schema(important_table_id, "父记录", field_type=18)

    result = service.clear_legacy_fields()

    assert result["dry_run"] is True
    assert result["delete_count"] == 1
    assert result["deleted"] == []
    assert result["planned"][0]["table_key"] == "important_notification_board"
    assert result["planned"][0]["field_name"] == "父记录"
    assert client.deleted_fields == []


def test_runtime_bitable_service_clear_legacy_fields_deletes_only_legacy_extra_fields() -> None:
    from policy_runtime.infrastructure.bitable.service import RuntimeBitableService
    from policy_runtime.infrastructure.config import RuntimeSettings

    settings = RuntimeSettings(lark_bitable_app_token="bit_app_123")
    client = FakeBitableClient()
    service = RuntimeBitableService(settings=settings, client=client)
    workspace = service.ensure_workspace()

    board_table_id = workspace["tables"]["event_board"]["table_id"]
    client.set_field_schema(board_table_id, "审批状态", field_type=3)
    client.set_field_schema(board_table_id, "多行文本", field_type=1)

    result = service.clear_legacy_fields(apply=True)

    assert result["dry_run"] is False
    assert result["delete_count"] == 1
    assert result["deleted"] == [
        {
            "table_key": "event_board",
            "table_name": "运营事件看板",
            "table_id": board_table_id,
            "field_id": "fld_审批状态",
            "field_name": "审批状态",
        }
    ]
    assert client.deleted_fields == [
        {
            "table_id": board_table_id,
            "field_id": "fld_审批状态",
            "field_name": "审批状态",
        }
    ]


def test_runtime_bitable_service_clear_table_records_deletes_all_records() -> None:
    from policy_runtime.infrastructure.bitable.service import RuntimeBitableService
    from policy_runtime.infrastructure.config import RuntimeSettings

    settings = RuntimeSettings(lark_bitable_app_token="bit_app_123")
    client = FakeBitableClient()
    service = RuntimeBitableService(settings=settings, client=client)
    service.ensure_workspace()
    event_table_id = next(
        table_id for table_id, name in client.table_names_by_id.items() if name == "运营事件看板"
    )
    client.records_by_table_id[event_table_id] = {
        "rec_1": {"fields": {"事件ID": "evt-1"}},
        "rec_2": {"fields": {"事件ID": "evt-2"}},
    }

    result = service.clear_table_records("event_board")

    assert result == {
        "table_key": "event_board",
        "table_id": event_table_id,
        "listed": 2,
        "deleted": 2,
        "delete_batches": 1,
    }
    assert client.records_by_table_id[event_table_id] == {}


def test_runtime_bitable_service_clear_placeholder_tables_deletes_placeholder_records() -> None:
    from policy_runtime.infrastructure.bitable.service import RuntimeBitableService
    from policy_runtime.infrastructure.config import RuntimeSettings

    class FakeClientWithPlaceholderTables(FakeBitableClient):
        def list_bitable_tables(
            self,
            *,
            app_token: str,
            page_size: int = 200,
            page_token: str | None = None,
        ) -> dict[str, object]:
            return {
                "items": [
                    {"table_id": "tbl_1", "name": "policy_runtime_event_board"},
                    {"table_id": "tbl_2", "name": "运营事件看板"},
                    {"table_id": "tbl_3", "name": "policy_runtime_receipt_detail"},
                ]
            }

    client = FakeClientWithPlaceholderTables()
    client.fields_by_table_id["tbl_1"] = {"事件ID", "摘要"}
    client.fields_by_table_id["tbl_3"] = {"回执ID", "事件ID"}
    client.records_by_table_id["tbl_1"] = {
        "rec_1": {"fields": {"事件ID": "evt-1"}},
        "rec_2": {"fields": {"事件ID": "evt-2"}},
    }
    client.records_by_table_id["tbl_3"] = {
        "rec_3": {"fields": {"回执ID": "rcpt-1"}},
    }
    service = RuntimeBitableService(
        settings=RuntimeSettings(lark_bitable_app_token="bit_app_123"),
        client=client,
    )

    result = service.clear_placeholder_tables()

    assert result == {
        "app_token": "bit_app_123",
        "placeholder_table_count": 2,
        "clears": [
            {
                "table_id": "tbl_1",
                "name": "policy_runtime_event_board",
                "listed": 2,
                "deleted": 2,
                "delete_batches": 1,
            },
            {
                "table_id": "tbl_3",
                "name": "policy_runtime_receipt_detail",
                "listed": 1,
                "deleted": 1,
                "delete_batches": 1,
            },
        ],
    }
    assert client.records_by_table_id["tbl_1"] == {}
    assert client.records_by_table_id["tbl_3"] == {}


def test_runtime_bitable_service_clear_table_records_does_not_skip_records_when_pages_shift() -> None:
    from policy_runtime.infrastructure.bitable.service import RuntimeBitableService
    from policy_runtime.infrastructure.config import RuntimeSettings

    class OffsetPagingClient(FakeBitableClient):
        def list_bitable_records(
            self,
            *,
            app_token: str,
            table_id: str,
            page_size: int = 200,
            page_token: str | None = None,
        ) -> dict[str, object]:
            start = int(page_token or "0")
            items = [
                {"record_id": record_id, "fields": dict(payload["fields"])}
                for record_id, payload in self.records_by_table_id.get(table_id, {}).items()
            ]
            page = items[start : start + page_size]
            next_offset = start + page_size
            has_more = next_offset < len(items)
            return {
                "items": page,
                "has_more": has_more,
                "page_token": str(next_offset) if has_more else None,
            }

    settings = RuntimeSettings(lark_bitable_app_token="bit_app_123")
    client = OffsetPagingClient()
    service = RuntimeBitableService(settings=settings, client=client)
    service.ensure_workspace()
    event_table_id = next(
        table_id for table_id, name in client.table_names_by_id.items() if name == "运营事件看板"
    )
    client.records_by_table_id[event_table_id] = {
        "rec_1": {"fields": {"事件ID": "evt-1"}},
        "rec_2": {"fields": {"事件ID": "evt-2"}},
        "rec_3": {"fields": {"事件ID": "evt-3"}},
    }

    result = service.clear_table_records("event_board", page_size=2)

    assert result == {
        "table_key": "event_board",
        "table_id": event_table_id,
        "listed": 3,
        "deleted": 3,
        "delete_batches": 2,
    }
    assert client.records_by_table_id[event_table_id] == {}


def test_runtime_bitable_rebuild_runs_all_final_tables(monkeypatch) -> None:
    from policy_runtime.infrastructure.bitable.rebuild import rebuild_runtime_bitable_workspace

    calls: list[tuple[str, int]] = []

    class FakeService:
        def clear_table_records(self, table_key: str) -> dict[str, object]:
            calls.append((f"clear:{table_key}", 0))
            return {"table_key": table_key, "deleted": 0}

        def sync_table(
            self,
            table_key: str,
            *,
            records: list[dict[str, object]],
            assume_empty: bool = False,
        ) -> dict[str, object]:
            calls.append((table_key, len(records)))
            return {
                "table_key": table_key,
                "processed": len(records),
                "created": len(records),
                "updated": 0,
            }

    monkeypatch.setattr(
        "policy_runtime.infrastructure.bitable.rebuild.build_runtime_bitable_service",
        lambda: FakeService(),
    )
    monkeypatch.setattr(
        "policy_runtime.infrastructure.bitable.rebuild.collect_runtime_bitable_projection_rows",
        lambda: {
            "technical_sync": [{"事件ID": "evt-1"}],
            "event_board": [{"事件ID": "evt-1"}],
            "important_notification_board": [{"事件ID": "evt-1"}],
            "receipt_detail": [{"回执ID": "rcpt-1"}],
            "event_timeline": [{"时间线键": "timeline-1"}],
            "policy_archive_events": [{"事件ID": "evt-1"}],
            "policy_archive_sources": [{"证据ID": "src-1"}],
            "country_timeline": [{"时间线键": "NG:2026-04:evt-1"}],
            "management_summary": [{"摘要ID": "summary:evt-1"}],
            "operator_followup": [{"跟进ID": "followup:evt-1"}],
        },
    )

    result = rebuild_runtime_bitable_workspace(clear_first=True)

    assert result["ok"] is True
    assert list(result["tables"]) == [
        "technical_sync",
        "event_board",
        "important_notification_board",
        "receipt_detail",
        "event_timeline",
        "policy_archive_events",
        "policy_archive_sources",
        "country_timeline",
        "management_summary",
        "operator_followup",
    ]
    assert calls == [
        ("clear:technical_sync", 0),
        ("technical_sync", 1),
        ("clear:event_board", 0),
        ("event_board", 1),
        ("clear:important_notification_board", 0),
        ("important_notification_board", 1),
        ("clear:receipt_detail", 0),
        ("receipt_detail", 1),
        ("clear:event_timeline", 0),
        ("event_timeline", 1),
        ("clear:policy_archive_events", 0),
        ("policy_archive_events", 1),
        ("clear:policy_archive_sources", 0),
        ("policy_archive_sources", 1),
        ("clear:country_timeline", 0),
        ("country_timeline", 1),
        ("clear:management_summary", 0),
        ("management_summary", 1),
        ("clear:operator_followup", 0),
        ("operator_followup", 1),
    ]


def test_collect_runtime_bitable_projection_rows_builds_rows_from_legacy_event_and_notifications(
    monkeypatch,
) -> None:
    from datetime import UTC, datetime

    from policy_runtime.infrastructure.bitable.rebuild import (
        collect_runtime_bitable_projection_rows,
    )

    class FakeAdapter:
        def list_recent_policy_events_by_countries(
            self,
            *,
            country_codes: list[str],
            limit: int,
        ) -> list[dict[str, object]]:
            return [
                {
                    "event_id": "evt-legacy-1",
                    "title": "Legacy Event Title",
                    "country": "PH",
                    "summary": "Legacy summary",
                    "published_at": "2026-05-20T08:00:00+00:00",
                    "source_name": "Legacy Regulator",
                    "source_tier": "1",
                }
            ]

    fixed_now = datetime(2026, 5, 21, 8, 30, tzinfo=UTC)
    latest_notification = {
        "id": "notif-1",
        "notification_id": "notif-1",
        "notification_type": "update",
        "sent_at": fixed_now,
        "updated_at": fixed_now,
    }
    receipt_summary = {
        "total_targets": 1,
        "received_count": 1,
        "pending_count": 0,
        "fully_received": True,
        "confirmed_at": fixed_now.isoformat(),
    }

    class FakeNotificationService:
        @staticmethod
        def get_latest_notification_for_event(session, event_id):
            assert event_id == "evt-legacy-1"
            return latest_notification

        @staticmethod
        def notification_receipt_summary_payload(session, notification):
            assert notification == latest_notification
            return receipt_summary

    class FakeGraph:
        def model_dump(self, mode: str = "json") -> dict[str, object]:
            assert mode == "json"
            return {
                "event": {
                    "id": "evt-legacy-1",
                    "summary_zh": "Legacy Event Title",
                    "summary_en": "Legacy Event Title",
                },
                "timeline": [
                    {
                        "id": "timeline-1",
                        "item_type": "event",
                        "status": "new",
                        "actor": "system",
                        "occurred_at": fixed_now.isoformat(),
                        "detail": "Timeline detail",
                        "data": {"step": 1},
                    }
                ],
            }

    class FakeEventService:
        @staticmethod
        def get_event_progress_graph(session, event_id):
            assert event_id == "evt-legacy-1"
            return FakeGraph()

    def fake_import_module(name: str):
        if name == "policy_insight.services.notification_service":
            return FakeNotificationService
        if name == "policy_insight.services.event_service":
            return FakeEventService
        raise AssertionError(f"unexpected import: {name}")

    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(
        "policy_runtime.infrastructure.bitable.rebuild.get_policy_substrate_adapter",
        lambda: FakeAdapter(),
    )
    monkeypatch.setattr(
        "policy_runtime.infrastructure.bitable.rebuild.import_module",
        fake_import_module,
    )
    monkeypatch.setattr(
        "policy_runtime.infrastructure.bitable.rebuild.SessionLocal",
        lambda: FakeSession(),
    )
    monkeypatch.setattr(
        "policy_runtime.infrastructure.bitable.rebuild._list_notification_receipts",
        lambda session, notification_id: [
            {
                "id": "receipt-1",
                "receipt_id": "receipt-1",
                "notification_id": notification_id,
                "user_id": "user-1",
                "receive_id_type": "user_id",
                "state": "received",
                "message_id": "msg-1",
                "created_at": fixed_now,
                "updated_at": fixed_now,
                "receipt_at": fixed_now,
            }
        ],
    )
    monkeypatch.setattr(
        "policy_runtime.infrastructure.bitable.rebuild._latest_review_status",
        lambda session, event_id: "reviewed",
    )

    rows = collect_runtime_bitable_projection_rows()

    assert rows["technical_sync"]
    assert rows["technical_sync"][0]["事件ID"] == "evt-legacy-1"
    assert rows["event_board"]
    assert rows["event_board"][0]["事件标题"] == "Legacy Event Title"
    assert rows["important_notification_board"]
    assert rows["important_notification_board"][0]["处理状态"] == "已签收"
    assert rows["receipt_detail"]
    assert rows["receipt_detail"][0]["回执ID"] == "receipt-1"
    assert rows["event_timeline"]
    assert rows["event_timeline"][0]["时间线键"] == "timeline-1"
    assert rows["policy_archive_events"]
    assert rows["policy_archive_events"][0]["事件ID"] == "evt-legacy-1"
    assert rows["policy_archive_sources"]
    assert rows["policy_archive_sources"][0]["来源名称"] == "Legacy Regulator"
    assert rows["country_timeline"]
    assert rows["country_timeline"][0]["时间线键"] == "PH:2026-05:evt-legacy-1"
    assert rows["management_summary"]
    assert rows["management_summary"][0]["摘要ID"] == "summary:evt-legacy-1"
    assert rows["operator_followup"]
    assert rows["operator_followup"][0]["跟进ID"] == "followup:evt-legacy-1"


def test_collect_runtime_bitable_projection_rows_falls_back_to_legacy_receipts_when_runtime_receipt_states_empty(
    monkeypatch,
) -> None:
    from datetime import UTC, datetime

    from policy_runtime.infrastructure.bitable.rebuild import (
        collect_runtime_bitable_projection_rows,
    )

    class FakeAdapter:
        def list_recent_policy_events_by_countries(
            self,
            *,
            country_codes: list[str],
            limit: int,
        ) -> list[dict[str, object]]:
            return [
                {
                    "event_id": "evt-legacy-2",
                    "title": "Legacy Event With Receipt",
                    "country": "NG",
                    "summary": "Legacy summary",
                    "published_at": "2026-05-20T08:00:00+00:00",
                    "source_name": "Legacy Regulator",
                    "source_tier": "1",
                }
            ]

    fixed_now = datetime(2026, 5, 21, 8, 30, tzinfo=UTC)
    latest_notification = {
        "id": "notif-legacy-2",
        "notification_id": "d41fb336-4db9-4290-9cd8-ab9ca9e8f6da",
        "notification_type": "new",
        "sent_at": fixed_now,
        "updated_at": fixed_now,
    }

    class FakeNotificationService:
        @staticmethod
        def get_latest_notification_for_event(session, event_id):
            assert event_id == "evt-legacy-2"
            return latest_notification

        @staticmethod
        def notification_receipt_summary_payload(session, notification):
            assert notification == latest_notification
            return {
                "total_targets": 1,
                "received_count": 1,
                "pending_count": 0,
                "fully_received": True,
                "confirmed_at": fixed_now.isoformat(),
            }

    class FakeGraph:
        def model_dump(self, mode: str = "json") -> dict[str, object]:
            return {"event": {"id": "evt-legacy-2"}, "timeline": []}

    class FakeEventService:
        @staticmethod
        def get_event_progress_graph(session, event_id):
            assert event_id == "evt-legacy-2"
            return FakeGraph()

    class FakeLegacyReceipt:
        def __init__(self) -> None:
            self.id = "legacy-receipt-1"
            self.notification_id = "d41fb336-4db9-4290-9cd8-ab9ca9e8f6da"
            self.target_id = "ou_legacy_1"
            self.target_type = "open_id"
            self.status = "received"
            self.message_id = "msg-legacy-1"
            self.delivered_at = fixed_now
            self.received_at = fixed_now
            self.created_at = fixed_now
            self.updated_at = fixed_now

    def fake_import_module(name: str):
        if name == "policy_insight.services.notification_service":
            return FakeNotificationService
        if name == "policy_insight.services.event_service":
            return FakeEventService
        raise AssertionError(f"unexpected import: {name}")

    class FakeScalarResult:
        def __init__(self, rows):
            self._rows = list(rows)

        def all(self):
            return list(self._rows)

    class FakeSession:
        def __init__(self) -> None:
            self.scalar_calls = 0

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def scalars(self, stmt):
            self.scalar_calls += 1
            if self.scalar_calls == 1:
                return FakeScalarResult([])
            if self.scalar_calls == 2:
                return FakeScalarResult([FakeLegacyReceipt()])
            raise AssertionError(f"unexpected scalar call {self.scalar_calls}")

    monkeypatch.setattr(
        "policy_runtime.infrastructure.bitable.rebuild.get_policy_substrate_adapter",
        lambda: FakeAdapter(),
    )
    monkeypatch.setattr(
        "policy_runtime.infrastructure.bitable.rebuild.import_module",
        fake_import_module,
    )
    monkeypatch.setattr(
        "policy_runtime.infrastructure.bitable.rebuild.SessionLocal",
        lambda: FakeSession(),
    )
    monkeypatch.setattr(
        "policy_runtime.infrastructure.bitable.rebuild._latest_review_status",
        lambda session, event_id: "pending",
    )
    monkeypatch.setattr(
        "policy_runtime.infrastructure.bitable.rebuild._list_notification_receipts",
        lambda session, notification_id: [],
    )
    monkeypatch.setattr(
        "policy_runtime.infrastructure.bitable.rebuild._list_legacy_notification_receipts",
        lambda session, notification_id: [
            {
                "id": "legacy-receipt-1",
                "receipt_id": "legacy-receipt-1",
                "notification_id": notification_id,
                "user_id": "ou_legacy_1",
                "receive_id_type": "open_id",
                "state": "received",
                "message_id": "msg-legacy-1",
                "created_at": fixed_now,
                "updated_at": fixed_now,
                "delivered_at": fixed_now,
                "receipt_at": fixed_now,
                "last_reminded_at": None,
                "remind_count": 0,
            }
        ],
    )

    rows = collect_runtime_bitable_projection_rows()

    assert rows["receipt_detail"]
    assert rows["receipt_detail"][0]["回执ID"] == "legacy-receipt-1"
    assert rows["receipt_detail"][0]["接收人"] == "ou_legacy_1"
    assert rows["receipt_detail"][0]["签收状态"] == "已签收"


def test_runtime_bitable_task_wrappers_delegate_rebuild(monkeypatch) -> None:
    calls: list[dict[str, object]] = []

    monkeypatch.setattr(
        tasks,
        "rebuild_runtime_bitable_workspace",
        lambda *, clear_first=True: calls.append({"clear_first": clear_first})
        or {"ok": True, "tables": {"technical_sync": {"processed": 1}}},
        raising=False,
    )

    result = tasks.run_runtime_bitable_rebuild(clear_first=False)

    assert result == {"ok": True, "tables": {"technical_sync": {"processed": 1}}}
    assert calls == [{"clear_first": False}]


def test_runtime_bitable_table_specs_expose_final_five_tables() -> None:
    from policy_runtime.infrastructure.bitable.service import runtime_bitable_table_specs
    from policy_runtime.infrastructure.config import RuntimeSettings

    settings = RuntimeSettings(lark_bitable_app_token="bit_app_123")

    specs = runtime_bitable_table_specs(settings)

    assert set(specs) == {
        "technical_sync",
        "event_board",
        "important_notification_board",
        "receipt_detail",
        "event_timeline",
        "policy_archive_events",
        "policy_archive_sources",
        "country_timeline",
        "management_summary",
        "operator_followup",
    }
    assert specs["technical_sync"]["table_name"] == "技术同步表"
    assert specs["event_board"]["table_name"] == "运营事件看板"
    assert specs["important_notification_board"]["table_name"] == "强通知运营看板"
    assert specs["receipt_detail"]["table_name"] == "签收明细表"
    assert specs["event_timeline"]["table_name"] == "事件时间线"
    assert specs["policy_archive_events"]["table_name"] == "政策事件库"
    assert specs["policy_archive_sources"]["table_name"] == "来源证据库"
    assert specs["country_timeline"]["table_name"] == "国家时间线"
    assert specs["management_summary"]["table_name"] == "管理层摘要视图"
    assert specs["operator_followup"]["table_name"] == "运营跟进视图"
    assert specs["technical_sync"]["record_key_field"] == "event_id"
    assert specs["event_board"]["record_key_field"] == "event_id"
    assert specs["important_notification_board"]["record_key_field"] == "event_id"
    assert specs["receipt_detail"]["record_key_field"] == "receipt_id"
    assert specs["event_timeline"]["record_key_field"] == "timeline_key"
    assert specs["policy_archive_events"]["record_key_field"] == "event_id"
    assert specs["policy_archive_sources"]["record_key_field"] == "evidence_id"
    assert specs["country_timeline"]["record_key_field"] == "timeline_key"
    assert specs["management_summary"]["record_key_field"] == "summary_id"
    assert specs["operator_followup"]["record_key_field"] == "followup_id"
    assert specs["technical_sync"]["field_specs"]["event_id"]["display_name"] == "事件ID"
    assert specs["technical_sync"]["field_specs"]["current_state"]["display_name"] == "当前状态"
    assert specs["technical_sync"]["field_specs"]["impact_rating"]["display_name"] == "影响等级"
    assert specs["technical_sync"]["field_specs"]["validation_status"]["display_name"] == "校验状态"
    assert specs["technical_sync"]["field_specs"]["notification_status"]["display_name"] == "通知状态"
    assert specs["technical_sync"]["field_specs"]["receipt_status"]["display_name"] == "签收状态"
    assert specs["technical_sync"]["field_specs"]["receipt_received_count"]["display_name"] == "已签收人数"
    assert specs["technical_sync"]["field_specs"]["receipt_pending_count"]["display_name"] == "待签收人数"
    assert specs["technical_sync"]["field_specs"]["updated_at"]["display_name"] == "更新时间"
    assert specs["event_board"]["field_specs"]["country"]["display_name"] == "国家/地区"
    assert specs["event_board"]["field_specs"]["policy_type"]["display_name"] == "政策类型"
    assert specs["event_board"]["field_specs"]["review_status"]["display_name"] == "复核状态"
    assert specs["important_notification_board"]["field_specs"]["board_status"]["display_name"] == "处理状态"
    assert specs["important_notification_board"]["field_specs"]["last_notified_at"]["display_name"] == "最近通知时间"
    assert specs["receipt_detail"]["field_specs"]["receipt_id"]["display_name"] == "回执ID"
    assert specs["receipt_detail"]["field_specs"]["recipient"]["display_name"] == "接收人"
    assert specs["receipt_detail"]["field_specs"]["updated_at"]["display_name"] == "最近更新时间"
    assert specs["event_timeline"]["field_specs"]["timeline_key"]["display_name"] == "时间线键"
    assert specs["event_timeline"]["field_specs"]["event_title"]["display_name"] == "事件标题"
    assert specs["event_timeline"]["field_specs"]["actor"]["display_name"] == "处理人/系统"
    assert specs["event_timeline"]["field_specs"]["payload"]["display_name"] == "扩展数据"
    assert specs["event_timeline"]["field_specs"]["updated_at"]["display_name"] == "更新时间"
    assert specs["policy_archive_events"]["field_specs"]["source_url"]["display_name"] == "来源链接"
    assert specs["policy_archive_sources"]["field_specs"]["evidence_id"]["display_name"] == "证据ID"
    assert specs["country_timeline"]["field_specs"]["month"]["display_name"] == "月份"
    assert specs["management_summary"]["field_specs"]["why_it_matters"]["display_name"] == "为什么重要"
    assert specs["operator_followup"]["field_specs"]["next_action"]["display_name"] == "下一步动作"


def test_runtime_bitable_table_specs_use_runtime_owned_settings() -> None:
    from policy_runtime.infrastructure.bitable.service import runtime_bitable_table_specs
    from policy_runtime.infrastructure.config import RuntimeSettings

    settings = RuntimeSettings(
        lark_bitable_app_token="bit_app_123",
        lark_bitable_technical_table_name="custom_runtime_technical_sync",
        lark_bitable_event_board_table_name="custom_runtime_event_board",
        lark_bitable_important_notification_table_name="custom_runtime_important_board",
        lark_bitable_receipt_detail_table_name="custom_runtime_receipt_detail",
        lark_bitable_event_timeline_table_name="custom_runtime_event_timeline",
        lark_bitable_policy_archive_events_table_name="custom_policy_archive_events",
        lark_bitable_policy_archive_sources_table_name="custom_policy_archive_sources",
        lark_bitable_country_timeline_table_name="custom_country_timeline",
        lark_bitable_management_summary_table_name="custom_management_summary",
        lark_bitable_operator_followup_table_name="custom_operator_followup",
    )

    specs = runtime_bitable_table_specs(settings)

    assert set(specs) == {
        "technical_sync",
        "event_board",
        "important_notification_board",
        "receipt_detail",
        "event_timeline",
        "policy_archive_events",
        "policy_archive_sources",
        "country_timeline",
        "management_summary",
        "operator_followup",
    }
    assert specs["technical_sync"]["table_name"] == "custom_runtime_technical_sync"
    assert specs["event_board"]["table_name"] == "custom_runtime_event_board"
    assert specs["important_notification_board"]["table_name"] == "custom_runtime_important_board"
    assert specs["receipt_detail"]["table_name"] == "custom_runtime_receipt_detail"
    assert specs["event_timeline"]["table_name"] == "custom_runtime_event_timeline"
    assert specs["policy_archive_events"]["table_name"] == "custom_policy_archive_events"
    assert specs["policy_archive_sources"]["table_name"] == "custom_policy_archive_sources"
    assert specs["country_timeline"]["table_name"] == "custom_country_timeline"
    assert specs["management_summary"]["table_name"] == "custom_management_summary"
    assert specs["operator_followup"]["table_name"] == "custom_operator_followup"


def test_runtime_bitable_service_ensures_runtime_owned_tables_and_fields() -> None:
    from policy_runtime.infrastructure.bitable.service import RuntimeBitableService
    from policy_runtime.infrastructure.config import RuntimeSettings

    settings = RuntimeSettings(lark_bitable_app_token="bit_app_123")
    client = FakeBitableClient()
    service = RuntimeBitableService(settings=settings, client=client)

    result = service.ensure_workspace()

    assert result["app_token"] == "bit_app_123"
    assert set(result["tables"]) == {
        "technical_sync",
        "event_board",
        "important_notification_board",
        "receipt_detail",
        "event_timeline",
        "policy_archive_events",
        "policy_archive_sources",
        "country_timeline",
        "management_summary",
        "operator_followup",
    }
    assert client.created_tables == [
        "技术同步表",
        "运营事件看板",
        "强通知运营看板",
        "签收明细表",
        "事件时间线",
        "政策事件库",
        "来源证据库",
        "国家时间线",
        "管理层摘要视图",
        "运营跟进视图",
    ]
    assert {field["field_name"] for field in client.created_fields} >= {
        "事件ID",
        "当前状态",
        "影响等级",
        "校验状态",
        "通知状态",
        "签收状态",
        "已签收人数",
        "待签收人数",
        "事件标题",
        "国家/地区",
        "政策类型",
        "日期",
        "发布机构",
        "摘要",
        "业务洞察",
        "来源数",
        "复核状态",
        "更新时间",
        "通知类型",
        "处理状态",
        "全部签收时间",
        "最近通知时间",
        "回执ID",
        "通知ID",
        "接收人",
        "接收人类型",
        "签收时间",
        "送达时间",
        "最近更新时间",
        "消息ID",
        "时间线键",
        "节点类型",
        "阶段",
        "处理人/系统",
        "发生时间",
        "详情",
        "扩展数据",
        "证据ID",
        "来源链接",
        "证据摘要",
        "月份",
        "为什么重要",
        "下一步关注",
        "跟进ID",
        "负责人",
        "下一步动作",
    }
    assert result["tables"]["event_board"]["created_field_count"] > 0
    assert result["tables"]["important_notification_board"]["created_field_count"] > 0
    assert result["tables"]["receipt_detail"]["created_field_count"] > 0
    assert result["tables"]["event_timeline"]["created_field_count"] > 0
    assert result["tables"]["policy_archive_events"]["created_field_count"] > 0
    assert result["tables"]["policy_archive_sources"]["created_field_count"] > 0
    assert result["tables"]["country_timeline"]["created_field_count"] > 0
    assert result["tables"]["management_summary"]["created_field_count"] > 0
    assert result["tables"]["operator_followup"]["created_field_count"] > 0


def test_runtime_bitable_service_sync_event_board_creates_then_updates() -> None:
    from policy_runtime.infrastructure.bitable.service import RuntimeBitableService
    from policy_runtime.infrastructure.config import RuntimeSettings

    settings = RuntimeSettings(lark_bitable_app_token="bit_app_123")
    client = FakeBitableClient()
    service = RuntimeBitableService(settings=settings, client=client)
    service.ensure_workspace()

    created = service.sync_event_board(
        [
            {
                "event_id": "evt-1",
                "event_title": "Kenya telecom tax update",
                "country": "KE",
                "summary": "Draft tax amendment moved to consultation.",
            }
        ]
    )
    updated = service.sync_event_board(
        [
            {
                "event_id": "evt-1",
                "event_title": "Kenya telecom tax update",
                "country": "KE",
                "summary": "Consultation window was extended by two weeks.",
            }
        ]
    )

    assert created == {
        "table_key": "event_board",
        "processed": 1,
        "created": 1,
        "updated": 0,
    }
    assert updated == {
        "table_key": "event_board",
        "processed": 1,
        "created": 0,
        "updated": 1,
    }
    assert len(client.created_records) == 1
    assert len(client.updated_records) == 1
    assert set(client.created_records[0]["fields"]) == {
        "事件ID",
        "事件标题",
        "国家/地区",
        "摘要",
    }


def test_runtime_bitable_service_sync_projection_record_creates_strong_notification_board_row() -> None:
    from policy_runtime.infrastructure.bitable.projections import build_strong_notification_board_record
    from policy_runtime.infrastructure.bitable.service import RuntimeBitableService
    from policy_runtime.infrastructure.config import RuntimeSettings

    settings = RuntimeSettings(lark_bitable_app_token="bit_app_123")
    client = FakeBitableClient()
    service = RuntimeBitableService(settings=settings, client=client)
    service.ensure_workspace()

    record = build_strong_notification_board_record(
        event={
            "event_id": "evt-1",
            "event_title": "Nigeria tax change",
            "country": "NG",
            "policy_type": "tax_change",
            "impact_rating": "高",
            "summary": "Board approved a tax revision.",
        },
        notification={
            "notification_id": "notif-1",
            "notification_type": "important_policy_alert",
            "sent_at": "2026-05-20T10:00:00+00:00",
        },
        receipts=[{"state": "待签收"}],
        as_of=datetime(2026, 5, 20, 10, 30, tzinfo=UTC),
    )
    assert record is not None

    result = service.sync_important_notification_board([record], assume_empty=True)

    assert result == {
        "table_key": "important_notification_board",
        "processed": 1,
        "created": 1,
        "updated": 0,
    }
    assert len(client.created_records) == 1
    created_fields = client.created_records[0]["fields"]
    assert created_fields["事件ID"] == "evt-1"
    assert created_fields["处理状态"] == "已通知"


def test_runtime_bitable_service_sync_projection_record_creates_receipt_detail_row() -> None:
    from policy_runtime.infrastructure.bitable.projections import build_receipt_detail_record
    from policy_runtime.infrastructure.bitable.service import RuntimeBitableService
    from policy_runtime.infrastructure.config import RuntimeSettings

    settings = RuntimeSettings(lark_bitable_app_token="bit_app_123")
    client = FakeBitableClient()
    service = RuntimeBitableService(settings=settings, client=client)
    service.ensure_workspace()

    record = build_receipt_detail_record(
        event={
            "event_id": "evt-1",
            "event_title": "TZ license halt",
            "country": "TZ",
            "impact_rating": "高",
        },
        notification={
            "notification_id": "notif-1",
            "notification_type": "important_policy_alert",
        },
        receipt={
            "receipt_id": "rcpt-1",
            "user_id": "ou_1",
            "receive_id_type": "open_id",
            "state": "待签收",
            "message_id": "msg-1",
            "created_at": "2026-05-20T09:00:00+00:00",
            "updated_at": "2026-05-20T10:00:00+00:00",
        },
    )

    result = service.sync_receipt_detail([record], assume_empty=True)

    assert result == {
        "table_key": "receipt_detail",
        "processed": 1,
        "created": 1,
        "updated": 0,
    }
    assert len(client.created_records) == 1
    created_fields = client.created_records[0]["fields"]
    assert created_fields["回执ID"] == "rcpt-1"
    assert created_fields["接收人"] == "ou_1"


def test_runtime_bitable_service_filters_fields_outside_table_contract() -> None:
    from policy_runtime.infrastructure.bitable.service import RuntimeBitableService
    from policy_runtime.infrastructure.config import RuntimeSettings

    settings = RuntimeSettings(lark_bitable_app_token="bit_app_123")
    client = FakeBitableClient()
    service = RuntimeBitableService(settings=settings, client=client)
    service.ensure_workspace()

    service.sync_event_board(
        [
            {
                "事件ID": "evt-1",
                "事件标题": "Kenya telecom tax update",
                "国家/地区": "KE",
                "摘要": "Draft tax amendment moved to consultation.",
                "未知字段": "should not leak into bitable payload",
            }
        ],
        assume_empty=True,
    )

    assert len(client.created_records) == 1
    created_fields = client.created_records[0]["fields"]
    assert created_fields["事件ID"] == "evt-1"
    assert "未知字段" not in created_fields


def test_runtime_bitable_service_normalizes_event_board_values_for_legacy_select_schema() -> None:
    from policy_runtime.infrastructure.bitable.service import RuntimeBitableService
    from policy_runtime.infrastructure.config import RuntimeSettings

    settings = RuntimeSettings(lark_bitable_app_token="bit_app_123")
    client = FakeBitableClient()
    service = RuntimeBitableService(settings=settings, client=client)
    service.ensure_workspace()
    event_table_id = next(
        table_id for table_id, name in client.table_names_by_id.items() if name == "运营事件看板"
    )
    client.set_field_schema(event_table_id, "国家/地区", field_type=4, options=["NG", "KE", "UG", "TZ"])
    client.set_field_schema(
        event_table_id,
        "政策类型",
        field_type=3,
        options=[
            "license_change",
            "tax_change",
            "operating_compliance",
            "advertising_restriction",
            "consumer_protection",
            "aml_compliance",
            "market_access_restriction",
            "enforcement_penalty",
            "other",
        ],
    )
    client.set_field_schema(event_table_id, "影响等级", field_type=3, options=["critical", "high", "medium", "low"])
    client.set_field_schema(event_table_id, "签收状态", field_type=3, options=["pending", "received"])
    client.set_field_schema(
        event_table_id,
        "复核状态",
        field_type=3,
        options=["pending", "confirm", "reject", "needs_reanalysis"],
    )

    result = service.sync_event_board(
        [
            {
                "event_id": "evt-1",
                "event_title": "TZ policy event",
                "country": "TZ",
                "policy_type": "",
                "impact_rating": "高",
                "receipt_status": "待签收",
                "review_status": "待复核",
                "summary": "Seminar update.",
            }
        ],
        assume_empty=True,
    )

    assert result == {
        "table_key": "event_board",
        "processed": 1,
        "created": 1,
        "updated": 0,
    }
    assert len(client.created_records) == 1
    created_fields = client.created_records[0]["fields"]
    assert created_fields["国家/地区"] == ["TZ"]
    assert "政策类型" not in created_fields
    assert created_fields["影响等级"] == "high"
    assert created_fields["签收状态"] == "pending"
    assert created_fields["复核状态"] == "pending"


def test_runtime_bitable_service_normalizes_strong_notification_values_for_legacy_select_schema() -> None:
    from policy_runtime.infrastructure.bitable.projections import build_strong_notification_board_record
    from policy_runtime.infrastructure.bitable.service import RuntimeBitableService
    from policy_runtime.infrastructure.config import RuntimeSettings

    settings = RuntimeSettings(lark_bitable_app_token="bit_app_123")
    client = FakeBitableClient()
    service = RuntimeBitableService(settings=settings, client=client)
    service.ensure_workspace()
    table_id = next(
        table_id for table_id, name in client.table_names_by_id.items() if name == "强通知运营看板"
    )
    client.set_field_schema(table_id, "国家/地区", field_type=4, options=["NG", "KE", "UG", "TZ"])
    client.set_field_schema(
        table_id,
        "政策类型",
        field_type=3,
        options=[
            "license_change",
            "tax_change",
            "operating_compliance",
            "advertising_restriction",
            "consumer_protection",
            "aml_compliance",
            "market_access_restriction",
            "enforcement_penalty",
            "other",
        ],
    )
    client.set_field_schema(table_id, "影响等级", field_type=3, options=["critical", "high", "medium", "low"])
    client.set_field_schema(table_id, "处理状态", field_type=3, options=["已通知", "待签收", "已签收"])

    record = build_strong_notification_board_record(
        event={
            "event_id": "evt-2",
            "event_title": "NG tax event",
            "country": "NG",
            "policy_type": "tax_change",
            "impact_rating": "高",
            "summary": "Board approved a tax revision.",
        },
        notification={
            "notification_id": "notif-2",
            "notification_type": "important_policy_alert",
            "sent_at": "2026-05-20T10:00:00+00:00",
            "remind_count": 1,
            "last_reminded_at": "2026-05-20T12:00:00+00:00",
        },
        receipts=[{"state": "待签收"}],
    )
    assert record is not None

    result = service.sync_important_notification_board([record], assume_empty=True)

    assert result == {
        "table_key": "important_notification_board",
        "processed": 1,
        "created": 1,
        "updated": 0,
    }
    assert len(client.created_records) == 1
    created_fields = client.created_records[0]["fields"]
    assert created_fields["国家/地区"] == ["NG"]
    assert created_fields["政策类型"] == "tax_change"
    assert created_fields["影响等级"] == "high"
    assert created_fields["处理状态"] == "待签收"


def test_runtime_bitable_service_serializes_datetime_fields_before_sync() -> None:
    from policy_runtime.infrastructure.bitable.service import RuntimeBitableService
    from policy_runtime.infrastructure.config import RuntimeSettings

    settings = RuntimeSettings(lark_bitable_app_token="bit_app_123")
    client = FakeBitableClient()
    service = RuntimeBitableService(settings=settings, client=client)
    service.ensure_workspace()

    service.sync_event_timeline(
        [
            {
                "timeline_key": "timeline-1",
                "event_id": "evt-1",
                "stage": "bitable_validation",
                "status": "ok",
                "detail": "runtime live sync validation",
                "updated_at": datetime(2026, 5, 19, 12, 0, tzinfo=UTC),
            }
        ],
        assume_empty=True,
    )

    assert len(client.created_records) == 1
    created_fields = client.created_records[0]["fields"]
    assert created_fields["更新时间"] == 1779192000000


def test_runtime_bitable_service_serializes_datetime_strings_before_sync() -> None:
    from policy_runtime.infrastructure.bitable.service import RuntimeBitableService
    from policy_runtime.infrastructure.config import RuntimeSettings

    settings = RuntimeSettings(lark_bitable_app_token="bit_app_123")
    client = FakeBitableClient()
    service = RuntimeBitableService(settings=settings, client=client)
    service.ensure_workspace()

    service.sync_event_timeline(
        [
            {
                "timeline_key": "timeline-2",
                "event_id": "evt-2",
                "stage": "bitable_validation",
                "status": "ok",
                "detail": "runtime live sync validation",
                "updated_at": "2026/05/19 12:00",
            }
        ],
        assume_empty=True,
    )

    assert len(client.created_records) == 1
    created_fields = client.created_records[0]["fields"]
    assert created_fields["更新时间"] == 1779192000000


def test_runtime_bitable_task_wrappers_delegate_to_runtime_service(monkeypatch) -> None:
    calls: list[dict[str, object]] = []

    class FakeService:
        def ensure_workspace(self, *, collaborator_open_id: str | None = None) -> dict[str, object]:
            calls.append(
                {
                    "operation": "ensure_workspace",
                    "collaborator_open_id": collaborator_open_id,
                }
            )
            return {"ok": True, "tables": {}}

        def sync_table(
            self,
            table_key: str,
            *,
            records: list[dict[str, object]],
            assume_empty: bool = False,
        ) -> dict[str, object]:
            calls.append(
                {
                    "operation": "sync_table",
                    "table_key": table_key,
                    "records": records,
                    "assume_empty": assume_empty,
                }
            )
            return {"table_key": table_key, "processed": len(records), "created": len(records), "updated": 0}

        def audit_placeholder_tables(self) -> dict[str, object]:
            calls.append({"operation": "audit_placeholder_tables"})
            return {"placeholder_table_count": 2, "placeholders": []}

        def clear_placeholder_tables(self) -> dict[str, object]:
            calls.append({"operation": "clear_placeholder_tables"})
            return {"placeholder_table_count": 2, "clears": []}

        def audit_table_contracts(self) -> dict[str, object]:
            calls.append({"operation": "audit_table_contracts"})
            return {"table_drift_count": 1, "tables": {}}

        def clear_legacy_fields(self, *, apply: bool = False) -> dict[str, object]:
            calls.append({"operation": "clear_legacy_fields", "apply": apply})
            return {"dry_run": not apply, "delete_count": 1, "planned": [], "deleted": []}

    monkeypatch.setattr(tasks, "build_runtime_bitable_service", lambda: FakeService(), raising=False)

    workspace = tasks.run_runtime_bitable_workspace_sync(collaborator_open_id="ou_runtime_collab")
    sync_result = tasks.run_runtime_bitable_sync(
        table_key="receipt_detail",
        records=[{"receipt_id": "rcpt-1", "notification_id": "notif-1"}],
        assume_empty=True,
    )
    audit_result = tasks.run_runtime_bitable_placeholder_audit()
    clear_result = tasks.run_runtime_bitable_placeholder_clear()
    contract_audit_result = tasks.run_runtime_bitable_contract_audit()
    legacy_clear_result = tasks.run_runtime_bitable_legacy_field_clear(apply=False)

    assert workspace == {"ok": True, "tables": {}}
    assert sync_result == {
        "table_key": "receipt_detail",
        "processed": 1,
        "created": 1,
        "updated": 0,
    }
    assert audit_result == {"placeholder_table_count": 2, "placeholders": []}
    assert clear_result == {"placeholder_table_count": 2, "clears": []}
    assert contract_audit_result == {"table_drift_count": 1, "tables": {}}
    assert legacy_clear_result == {"dry_run": True, "delete_count": 1, "planned": [], "deleted": []}
    assert calls == [
        {
            "operation": "ensure_workspace",
            "collaborator_open_id": "ou_runtime_collab",
        },
        {
            "operation": "sync_table",
            "table_key": "receipt_detail",
            "records": [{"receipt_id": "rcpt-1", "notification_id": "notif-1"}],
            "assume_empty": True,
        },
        {"operation": "audit_placeholder_tables"},
        {"operation": "clear_placeholder_tables"},
        {"operation": "audit_table_contracts"},
        {"operation": "clear_legacy_fields", "apply": False},
    ]


def test_cli_bitable_commands_delegate_to_runtime_service(monkeypatch, tmp_path, capsys) -> None:
    from policy_runtime.app import cli

    workspace_calls: list[dict[str, object]] = []
    sync_calls: list[dict[str, object]] = []
    placeholder_audit_calls: list[dict[str, object]] = []
    placeholder_clear_calls: list[dict[str, object]] = []
    contract_audit_calls: list[dict[str, object]] = []
    legacy_clear_calls: list[dict[str, object]] = []
    rebuild_calls: list[dict[str, object]] = []

    monkeypatch.setattr(
        cli,
        "run_runtime_bitable_workspace_sync",
        lambda *, collaborator_open_id=None: workspace_calls.append(
            {"collaborator_open_id": collaborator_open_id}
        )
        or {"ok": True, "tables": {"event_board": {"table_id": "tbl_1"}}},
        raising=False,
    )
    monkeypatch.setattr(
        cli,
        "run_runtime_bitable_sync",
        lambda *, table_key, records, assume_empty=False: sync_calls.append(
            {
                "table_key": table_key,
                "records": records,
                "assume_empty": assume_empty,
            }
        )
        or {"table_key": table_key, "processed": len(records), "created": len(records), "updated": 0},
        raising=False,
    )
    monkeypatch.setattr(
        cli,
        "run_runtime_bitable_placeholder_audit",
        lambda: placeholder_audit_calls.append({"operation": "audit"})
        or {"placeholder_table_count": 2, "placeholders": [{"name": "policy_runtime_event_board"}]},
        raising=False,
    )
    monkeypatch.setattr(
        cli,
        "run_runtime_bitable_placeholder_clear",
        lambda: placeholder_clear_calls.append({"operation": "clear"})
        or {"placeholder_table_count": 2, "clears": [{"name": "policy_runtime_event_board"}]},
        raising=False,
    )
    monkeypatch.setattr(
        cli,
        "run_runtime_bitable_rebuild",
        lambda *, clear_first=True: rebuild_calls.append({"clear_first": clear_first})
        or {"ok": True, "tables": {"technical_sync": {"processed": 1}}},
        raising=False,
    )
    monkeypatch.setattr(
        cli,
        "run_runtime_bitable_contract_audit",
        lambda: contract_audit_calls.append({"operation": "audit_contracts"})
        or {
            "table_drift_count": 1,
            "tables": {
                "important_notification_board": {
                    "legacy_extra_fields": ["父记录"],
                }
            },
        },
        raising=False,
    )
    monkeypatch.setattr(
        cli,
        "run_runtime_bitable_legacy_field_clear",
        lambda *, apply=False: legacy_clear_calls.append({"operation": "clear_legacy_fields", "apply": apply})
        or {"dry_run": not apply, "delete_count": 1, "planned": [{"field_name": "父记录"}], "deleted": []},
        raising=False,
    )

    records_file = tmp_path / "timeline-records.json"
    records_file.write_text(
        json.dumps(
            [
                {
                    "timeline_key": "timeline-1",
                    "event_id": "evt-1",
                    "stage": "notification",
                    "status": "sent",
                }
            ]
        ),
        encoding="utf-8",
    )

    ensure_exit_code = cli.main(
        [
            "bitable-ensure-workspace",
            "--collaborator-open-id",
            "ou_runtime_collab",
        ]
    )
    sync_exit_code = cli.main(
        [
            "bitable-sync",
            "--table-key",
            "event_timeline",
            "--records-file",
            str(records_file),
            "--assume-empty",
        ]
    )
    audit_exit_code = cli.main(["bitable-audit-placeholders"])
    clear_exit_code = cli.main(["bitable-clear-placeholders"])
    contract_audit_exit_code = cli.main(["bitable-audit-contracts"])
    legacy_clear_exit_code = cli.main(["bitable-clear-legacy-fields"])
    rebuild_exit_code = cli.main(["bitable-rebuild", "--no-clear-first"])

    captured = capsys.readouterr()
    assert ensure_exit_code == 0
    assert sync_exit_code == 0
    assert audit_exit_code == 0
    assert clear_exit_code == 0
    assert contract_audit_exit_code == 0
    assert legacy_clear_exit_code == 0
    assert rebuild_exit_code == 0
    assert workspace_calls == [{"collaborator_open_id": "ou_runtime_collab"}]
    assert sync_calls == [
        {
            "table_key": "event_timeline",
            "records": [
                {
                    "timeline_key": "timeline-1",
                    "event_id": "evt-1",
                    "stage": "notification",
                    "status": "sent",
                }
            ],
            "assume_empty": True,
        }
    ]
    assert placeholder_audit_calls == [{"operation": "audit"}]
    assert placeholder_clear_calls == [{"operation": "clear"}]
    assert contract_audit_calls == [{"operation": "audit_contracts"}]
    assert legacy_clear_calls == [{"operation": "clear_legacy_fields", "apply": False}]
    assert rebuild_calls == [{"clear_first": False}]
    assert "event_board" in captured.out
    assert "event_timeline" in captured.out
    assert "placeholder_table_count" in captured.out
    assert "table_drift_count" in captured.out
    assert "delete_count" in captured.out
    assert "technical_sync" in captured.out
