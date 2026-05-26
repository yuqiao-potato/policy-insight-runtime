from __future__ import annotations

from datetime import UTC, date, datetime
from dataclasses import dataclass
from typing import Any

from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.infrastructure.lark.client import LarkClient
from policy_runtime.infrastructure.bitable.cleanup import list_runtime_placeholder_tables

SYSTEM_DEFAULT_FIELD_NAMES = {"多行文本"}


@dataclass(slots=True)
class RuntimeBitableTableSpec:
    table_key: str
    table_name: str
    field_specs: dict[str, dict[str, Any]]
    record_key_field: str


def runtime_bitable_table_specs(
    settings: RuntimeSettings | None = None,
) -> dict[str, dict[str, Any]]:
    active = settings or RuntimeSettings.from_env()
    return {
        "technical_sync": {
            "table_name": active.lark_bitable_technical_table_name or "技术同步表",
            "record_key_field": "event_id",
            "field_specs": {
                "event_id": {"type": 1, "display_name": "事件ID"},
                "current_state": {"type": 1, "display_name": "当前状态"},
                "impact_rating": {"type": 1, "display_name": "影响等级"},
                "validation_status": {"type": 1, "display_name": "校验状态"},
                "notification_status": {"type": 1, "display_name": "通知状态"},
                "receipt_status": {"type": 1, "display_name": "签收状态"},
                "receipt_received_count": {"type": 2, "display_name": "已签收人数"},
                "receipt_pending_count": {"type": 2, "display_name": "待签收人数"},
                "updated_at": {
                    "type": 5,
                    "display_name": "更新时间",
                    "property": {"date_formatter": "yyyy/MM/dd HH:mm"},
                },
            },
        },
        "event_board": {
            "table_name": active.lark_bitable_event_board_table_name or "运营事件看板",
            "record_key_field": "event_id",
            "field_specs": {
                "event_id": {"type": 1, "display_name": "事件ID"},
                "event_title": {"type": 1, "display_name": "事件标题"},
                "country": {"type": 1, "display_name": "国家/地区"},
                "policy_type": {"type": 1, "display_name": "政策类型"},
                "impact_rating": {"type": 1, "display_name": "影响等级"},
                "date": {
                    "type": 5,
                    "display_name": "日期",
                    "property": {"date_formatter": "yyyy/MM/dd"},
                },
                "issuing_body": {"type": 1, "display_name": "发布机构"},
                "summary": {"type": 1, "display_name": "摘要"},
                "business_insight": {"type": 1, "display_name": "业务洞察"},
                "source_count": {"type": 2, "display_name": "来源数"},
                "receipt_status": {"type": 1, "display_name": "签收状态"},
                "review_status": {"type": 1, "display_name": "复核状态"},
                "updated_at": {
                    "type": 5,
                    "display_name": "更新时间",
                    "property": {"date_formatter": "yyyy/MM/dd HH:mm"},
                },
            },
        },
        "important_notification_board": {
            "table_name": active.lark_bitable_important_notification_table_name or "强通知运营看板",
            "record_key_field": "event_id",
            "field_specs": {
                "event_id": {"type": 1, "display_name": "事件ID"},
                "event_title": {"type": 1, "display_name": "事件标题"},
                "country": {"type": 1, "display_name": "国家/地区"},
                "policy_type": {"type": 1, "display_name": "政策类型"},
                "impact_rating": {"type": 1, "display_name": "影响等级"},
                "date": {
                    "type": 5,
                    "display_name": "日期",
                    "property": {"date_formatter": "yyyy/MM/dd"},
                },
                "issuing_body": {"type": 1, "display_name": "发布机构"},
                "summary": {"type": 1, "display_name": "摘要"},
                "business_insight": {"type": 1, "display_name": "业务洞察"},
                "notification_type": {"type": 1, "display_name": "通知类型"},
                "board_status": {"type": 1, "display_name": "处理状态"},
                "receipt_received_count": {"type": 2, "display_name": "已签收人数"},
                "receipt_pending_count": {"type": 2, "display_name": "待签收人数"},
                "receipt_confirmed_at": {
                    "type": 5,
                    "display_name": "全部签收时间",
                    "property": {"date_formatter": "yyyy/MM/dd HH:mm"},
                },
                "last_notified_at": {
                    "type": 5,
                    "display_name": "最近通知时间",
                    "property": {"date_formatter": "yyyy/MM/dd HH:mm"},
                },
                "updated_at": {
                    "type": 5,
                    "display_name": "更新时间",
                    "property": {"date_formatter": "yyyy/MM/dd HH:mm"},
                },
            },
        },
        "receipt_detail": {
            "table_name": active.lark_bitable_receipt_detail_table_name or "签收明细表",
            "record_key_field": "receipt_id",
            "field_specs": {
                "receipt_id": {"type": 1, "display_name": "回执ID"},
                "event_id": {"type": 1, "display_name": "事件ID"},
                "event_title": {"type": 1, "display_name": "事件标题"},
                "country": {"type": 1, "display_name": "国家/地区"},
                "impact_rating": {"type": 1, "display_name": "影响等级"},
                "notification_id": {"type": 1, "display_name": "通知ID"},
                "notification_type": {"type": 1, "display_name": "通知类型"},
                "recipient": {"type": 1, "display_name": "接收人"},
                "recipient_type": {"type": 1, "display_name": "接收人类型"},
                "receipt_status": {"type": 1, "display_name": "签收状态"},
                "message_id": {"type": 1, "display_name": "消息ID"},
                "delivered_at": {
                    "type": 5,
                    "display_name": "送达时间",
                    "property": {"date_formatter": "yyyy/MM/dd HH:mm"},
                },
                "received_at": {
                    "type": 5,
                    "display_name": "签收时间",
                    "property": {"date_formatter": "yyyy/MM/dd HH:mm"},
                },
                "updated_at": {
                    "type": 5,
                    "display_name": "最近更新时间",
                    "property": {"date_formatter": "yyyy/MM/dd HH:mm"},
                },
            },
        },
        "event_timeline": {
            "table_name": active.lark_bitable_event_timeline_table_name or "事件时间线",
            "record_key_field": "timeline_key",
            "field_specs": {
                "timeline_key": {"type": 1, "display_name": "时间线键"},
                "event_id": {"type": 1, "display_name": "事件ID"},
                "event_link_key": {"type": 1, "display_name": "事件关联键"},
                "event_title": {"type": 1, "display_name": "事件标题"},
                "stage": {"type": 1, "display_name": "阶段"},
                "item_type": {"type": 1, "display_name": "节点类型"},
                "status": {"type": 1, "display_name": "状态"},
                "actor": {"type": 1, "display_name": "处理人/系统"},
                "occurred_at": {
                    "type": 5,
                    "display_name": "发生时间",
                    "property": {"date_formatter": "yyyy/MM/dd HH:mm"},
                },
                "detail": {"type": 1, "display_name": "详情"},
                "payload": {"type": 1, "display_name": "扩展数据"},
                "updated_at": {
                    "type": 5,
                    "display_name": "更新时间",
                    "property": {"date_formatter": "yyyy/MM/dd HH:mm"},
                },
            },
        },
        "policy_archive_events": {
            "table_name": active.lark_bitable_policy_archive_events_table_name or "政策事件库",
            "record_key_field": "event_id",
            "field_specs": {
                "event_id": {"type": 1, "display_name": "事件ID"},
                "event_title": {"type": 1, "display_name": "事件标题"},
                "country": {"type": 1, "display_name": "国家/地区"},
                "policy_type": {"type": 1, "display_name": "政策类型"},
                "impact_rating": {"type": 1, "display_name": "影响等级"},
                "date": {
                    "type": 5,
                    "display_name": "发布日期",
                    "property": {"date_formatter": "yyyy/MM/dd"},
                },
                "issuing_body": {"type": 1, "display_name": "发布机构"},
                "summary": {"type": 1, "display_name": "一句结论"},
                "business_insight": {"type": 1, "display_name": "业务影响"},
                "source_name": {"type": 1, "display_name": "来源名称"},
                "source_url": {"type": 1, "display_name": "来源链接"},
                "source_tier": {"type": 1, "display_name": "来源等级"},
                "source_count": {"type": 2, "display_name": "来源数"},
                "evidence_status": {"type": 1, "display_name": "证据状态"},
                "current_state": {"type": 1, "display_name": "当前状态"},
                "updated_at": {
                    "type": 5,
                    "display_name": "更新时间",
                    "property": {"date_formatter": "yyyy/MM/dd HH:mm"},
                },
            },
        },
        "policy_archive_sources": {
            "table_name": active.lark_bitable_policy_archive_sources_table_name or "来源证据库",
            "record_key_field": "evidence_id",
            "field_specs": {
                "evidence_id": {"type": 1, "display_name": "证据ID"},
                "event_id": {"type": 1, "display_name": "事件ID"},
                "event_title": {"type": 1, "display_name": "事件标题"},
                "article_title": {"type": 1, "display_name": "文章标题"},
                "country": {"type": 1, "display_name": "国家/地区"},
                "published_at": {
                    "type": 5,
                    "display_name": "发布时间",
                    "property": {"date_formatter": "yyyy/MM/dd HH:mm"},
                },
                "collected_at": {
                    "type": 5,
                    "display_name": "采集时间",
                    "property": {"date_formatter": "yyyy/MM/dd HH:mm"},
                },
                "source_name": {"type": 1, "display_name": "来源名称"},
                "source_url": {"type": 1, "display_name": "来源链接"},
                "source_tier": {"type": 1, "display_name": "来源等级"},
                "source_kind": {"type": 1, "display_name": "来源类型"},
                "institution_role": {"type": 1, "display_name": "机构角色"},
                "relevance_label": {"type": 1, "display_name": "相关性"},
                "article_summary": {"type": 1, "display_name": "证据摘要"},
            },
        },
        "country_timeline": {
            "table_name": active.lark_bitable_country_timeline_table_name or "国家时间线",
            "record_key_field": "timeline_key",
            "field_specs": {
                "timeline_key": {"type": 1, "display_name": "时间线键"},
                "country": {"type": 1, "display_name": "国家/地区"},
                "month": {"type": 1, "display_name": "月份"},
                "event_id": {"type": 1, "display_name": "事件ID"},
                "event_title": {"type": 1, "display_name": "事件标题"},
                "policy_type": {"type": 1, "display_name": "政策类型"},
                "impact_rating": {"type": 1, "display_name": "影响等级"},
                "date": {
                    "type": 5,
                    "display_name": "发布日期",
                    "property": {"date_formatter": "yyyy/MM/dd"},
                },
                "summary": {"type": 1, "display_name": "摘要"},
                "source_name": {"type": 1, "display_name": "来源名称"},
            },
        },
        "management_summary": {
            "table_name": active.lark_bitable_management_summary_table_name or "管理层摘要视图",
            "record_key_field": "summary_id",
            "field_specs": {
                "summary_id": {"type": 1, "display_name": "摘要ID"},
                "country": {"type": 1, "display_name": "国家/地区"},
                "event_id": {"type": 1, "display_name": "事件ID"},
                "summary": {"type": 1, "display_name": "一句结论"},
                "why_it_matters": {"type": 1, "display_name": "为什么重要"},
                "impact_rating": {"type": 1, "display_name": "影响等级"},
                "confidence": {"type": 1, "display_name": "证据可信度"},
                "next_watch": {"type": 1, "display_name": "下一步关注"},
                "source_url": {"type": 1, "display_name": "来源链接"},
                "date": {
                    "type": 5,
                    "display_name": "发布日期",
                    "property": {"date_formatter": "yyyy/MM/dd"},
                },
            },
        },
        "operator_followup": {
            "table_name": active.lark_bitable_operator_followup_table_name or "运营跟进视图",
            "record_key_field": "followup_id",
            "field_specs": {
                "followup_id": {"type": 1, "display_name": "跟进ID"},
                "event_id": {"type": 1, "display_name": "事件ID"},
                "event_title": {"type": 1, "display_name": "事件标题"},
                "country": {"type": 1, "display_name": "国家/地区"},
                "policy_type": {"type": 1, "display_name": "政策类型"},
                "impact_rating": {"type": 1, "display_name": "影响等级"},
                "owner": {"type": 1, "display_name": "负责人"},
                "next_action": {"type": 1, "display_name": "下一步动作"},
                "notification_status": {"type": 1, "display_name": "通知状态"},
                "receipt_status": {"type": 1, "display_name": "签收状态"},
                "review_status": {"type": 1, "display_name": "复核状态"},
                "updated_at": {
                    "type": 5,
                    "display_name": "最近更新时间",
                    "property": {"date_formatter": "yyyy/MM/dd HH:mm"},
                },
            },
        },
    }


class RuntimeBitableService:
    def __init__(
        self,
        *,
        settings: RuntimeSettings | None = None,
        client: LarkClient | None = None,
    ) -> None:
        self._settings = settings or RuntimeSettings.from_env()
        self._client = client or LarkClient(settings=self._settings)

    @property
    def app_token(self) -> str:
        return str(self._settings.lark_bitable_app_token or "").strip()

    def ensure_workspace(self, *, collaborator_open_id: str | None = None) -> dict[str, Any]:
        if not self.app_token:
            raise ValueError("Bitable app token is not configured")
        tables: dict[str, dict[str, Any]] = {}
        for table_key, spec in runtime_bitable_table_specs(self._settings).items():
            table_id = self._ensure_table(spec["table_name"])
            created_field_count = self._ensure_fields(table_id, spec["field_specs"])
            tables[table_key] = {
                "table_id": table_id,
                "table_name": spec["table_name"],
                "created_field_count": created_field_count,
            }
        collaborators: list[dict[str, Any]] = []
        if collaborator_open_id:
            collaborators.append(
                self._client.add_drive_member(
                    token=self.app_token,
                    type_="bitable",
                    member_id=collaborator_open_id,
                    member_type="openid",
                    perm="full_access",
                )
                )
        return {"ok": True, "app_token": self.app_token, "tables": tables, "collaborators": collaborators}

    def list_placeholder_tables(self) -> list[dict[str, Any]]:
        tables = self._client.list_bitable_tables(app_token=self.app_token)
        return list_runtime_placeholder_tables(list(tables.get("items") or []))

    def audit_placeholder_tables(self, *, page_size: int = 200) -> dict[str, Any]:
        placeholders = self.list_placeholder_tables()
        rows: list[dict[str, Any]] = []
        for table in placeholders:
            table_id = str(table.get("table_id") or "").strip()
            if not table_id:
                continue
            result = self._client.list_bitable_records(
                app_token=self.app_token,
                table_id=table_id,
                page_size=page_size,
            )
            items = [
                item
                for item in list(result.get("items") or [])
                if isinstance(item, dict) and str(item.get("record_id") or "").strip()
            ]
            rows.append(
                {
                    "table_id": table_id,
                    "name": str(table.get("name") or "").strip(),
                    "record_count": len(items),
                }
            )
        return {
            "app_token": self.app_token,
            "placeholder_table_count": len(rows),
            "placeholders": rows,
        }

    def clear_placeholder_tables(
        self,
        *,
        page_size: int = 200,
        batch_size: int = 500,
    ) -> dict[str, Any]:
        placeholders = self.list_placeholder_tables()
        clears: list[dict[str, Any]] = []
        for table in placeholders:
            table_id = str(table.get("table_id") or "").strip()
            table_name = str(table.get("name") or "").strip()
            if not table_id:
                continue

            listed = 0
            deleted = 0
            delete_batches = 0
            while True:
                result = self._client.list_bitable_records(
                    app_token=self.app_token,
                    table_id=table_id,
                    page_size=page_size,
                )
                items = [
                    item
                    for item in list(result.get("items") or [])
                    if isinstance(item, dict) and str(item.get("record_id") or "").strip()
                ]
                record_ids = [str(item["record_id"]).strip() for item in items]
                listed += len(record_ids)
                for start in range(0, len(record_ids), batch_size):
                    batch_ids = record_ids[start : start + batch_size]
                    if not batch_ids:
                        continue
                    self._client.batch_delete_bitable_records(
                        app_token=self.app_token,
                        table_id=table_id,
                        record_ids=batch_ids,
                    )
                    deleted += len(batch_ids)
                    delete_batches += 1
                if not record_ids:
                    break

            clears.append(
                {
                    "table_id": table_id,
                    "name": table_name,
                    "listed": listed,
                    "deleted": deleted,
                    "delete_batches": delete_batches,
                }
            )

        return {
            "app_token": self.app_token,
            "placeholder_table_count": len(clears),
            "clears": clears,
        }

    def audit_table_contracts(self) -> dict[str, Any]:
        tables: dict[str, dict[str, Any]] = {}
        drift_count = 0
        for table_key, spec in runtime_bitable_table_specs(self._settings).items():
            table_id = self._ensure_table(spec["table_name"])
            fields_response = self._client.list_bitable_fields(
                app_token=self.app_token,
                table_id=table_id,
            )
            actual_names = [
                str(item.get("field_name") or "").strip()
                for item in list(fields_response.get("items") or [])
                if isinstance(item, dict) and str(item.get("field_name") or "").strip()
            ]
            expected_names = [
                _display_field_name(spec["field_specs"], field_name)
                for field_name in spec["field_specs"]
            ]
            system_extra_fields = [
                field_name
                for field_name in actual_names
                if field_name in SYSTEM_DEFAULT_FIELD_NAMES and field_name not in expected_names
            ]
            legacy_extra_fields = [
                field_name
                for field_name in actual_names
                if field_name not in expected_names and field_name not in SYSTEM_DEFAULT_FIELD_NAMES
            ]
            missing_fields = [
                field_name
                for field_name in expected_names
                if field_name not in actual_names
            ]
            status = "ok"
            if legacy_extra_fields or missing_fields:
                status = "drift"
                drift_count += 1
            tables[table_key] = {
                "table_name": spec["table_name"],
                "table_id": table_id,
                "actual_field_count": len(actual_names),
                "expected_field_count": len(expected_names),
                "system_extra_fields": system_extra_fields,
                "legacy_extra_fields": legacy_extra_fields,
                "missing_fields": missing_fields,
                "status": status,
            }
        return {
            "app_token": self.app_token,
            "table_drift_count": drift_count,
            "tables": tables,
        }

    def clear_legacy_fields(self, *, apply: bool = False) -> dict[str, Any]:
        audit = self.audit_table_contracts()
        planned: list[dict[str, Any]] = []
        deleted: list[dict[str, Any]] = []

        for table_key, row in dict(audit.get("tables") or {}).items():
            table_name = str(row.get("table_name") or "").strip()
            table_id = str(row.get("table_id") or "").strip()
            if not table_name or not table_id:
                continue
            legacy_extra_fields = [
                str(name).strip()
                for name in list(row.get("legacy_extra_fields") or [])
                if str(name).strip()
            ]
            if not legacy_extra_fields:
                continue
            field_defs = self._list_field_definitions(table_id)
            for field_name in legacy_extra_fields:
                field_def = dict(field_defs.get(field_name) or {})
                field_id = str(field_def.get("field_id") or "").strip()
                item = {
                    "table_key": table_key,
                    "table_name": table_name,
                    "table_id": table_id,
                    "field_id": field_id,
                    "field_name": field_name,
                }
                planned.append(item)
                if apply and field_id:
                    self._client.delete_bitable_field(
                        app_token=self.app_token,
                        table_id=table_id,
                        field_id=field_id,
                    )
                    deleted.append(item)

        return {
            "app_token": self.app_token,
            "dry_run": not apply,
            "delete_count": len(planned),
            "planned": planned,
            "deleted": deleted,
        }

    def sync_table(
        self,
        table_key: str,
        *,
        records: list[dict[str, Any]],
        assume_empty: bool = False,
    ) -> dict[str, Any]:
        if not self.app_token:
            raise ValueError("Bitable app token is not configured")
        spec = runtime_bitable_table_specs(self._settings)[table_key]
        table_id = self._ensure_table(spec["table_name"])
        self._ensure_fields(table_id, spec["field_specs"])
        actual_field_defs = self._list_field_definitions(table_id)
        processed = 0
        created = 0
        updated = 0
        for record in records:
            processed += 1
            fields = self._normalize_fields(
                dict(record),
                field_specs=spec["field_specs"],
                actual_field_defs=actual_field_defs,
            )
            record_key_field = _display_field_name(spec["field_specs"], spec["record_key_field"])
            record_key = str(fields.get(record_key_field) or "").strip()
            if not record_key:
                continue
            existing_record_id = None
            if not assume_empty:
                existing_record_id = self._search_record_id(
                    table_id,
                    field_name=record_key_field,
                    value=record_key,
                )
            if existing_record_id:
                self._client.update_bitable_record(
                    app_token=self.app_token,
                    table_id=table_id,
                    record_id=existing_record_id,
                    fields=fields,
                )
                updated += 1
            else:
                self._client.create_bitable_record(
                    app_token=self.app_token,
                    table_id=table_id,
                    fields=fields,
                )
                created += 1
        return {
            "table_key": table_key,
            "processed": processed,
            "created": created,
            "updated": updated,
        }

    def clear_table_records(self, table_key: str, *, page_size: int = 200, batch_size: int = 500) -> dict[str, Any]:
        if not self.app_token:
            raise ValueError("Bitable app token is not configured")
        if page_size <= 0:
            raise ValueError("page_size must be positive")
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        spec = runtime_bitable_table_specs(self._settings)[table_key]
        table_id = self._ensure_table(spec["table_name"])
        self._ensure_fields(table_id, spec["field_specs"])

        listed = 0
        deleted = 0
        delete_batches = 0

        while True:
            result = self._client.list_bitable_records(
                app_token=self.app_token,
                table_id=table_id,
                page_size=page_size,
            )
            items = [
                item
                for item in list(result.get("items") or [])
                if isinstance(item, dict) and str(item.get("record_id") or "").strip()
            ]
            record_ids = [str(item["record_id"]).strip() for item in items]
            listed += len(record_ids)

            for start in range(0, len(record_ids), batch_size):
                batch_ids = record_ids[start : start + batch_size]
                if not batch_ids:
                    continue
                self._client.batch_delete_bitable_records(
                    app_token=self.app_token,
                    table_id=table_id,
                    record_ids=batch_ids,
                )
                deleted += len(batch_ids)
                delete_batches += 1

            if not record_ids:
                break

        return {
            "table_key": table_key,
            "table_id": table_id,
            "listed": listed,
            "deleted": deleted,
            "delete_batches": delete_batches,
        }

    def _normalize_fields(
        self,
        fields: dict[str, Any],
        *,
        field_specs: dict[str, dict[str, Any]],
        actual_field_defs: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        normalized: dict[str, Any] = {}
        for field_name, spec in field_specs.items():
            display_name = _display_field_name(field_specs, field_name)
            raw_value = fields.get(field_name)
            if raw_value is None and display_name != field_name:
                raw_value = fields.get(display_name)
            if raw_value is None:
                continue
            field_def = dict((actual_field_defs or {}).get(display_name) or {})
            normalized_value = _normalize_bitable_field_value(
                raw_value,
                display_name=display_name,
                expected_field_type=int(spec.get("type", 0) or 0),
                actual_field_type=int(field_def.get("type", 0) or 0),
                option_names=_field_option_names(field_def),
            )
            if normalized_value is None:
                continue
            normalized[display_name] = normalized_value
        return normalized

    def sync_event_board(self, records: list[dict[str, Any]], *, assume_empty: bool = False) -> dict[str, Any]:
        return self.sync_table("event_board", records=records, assume_empty=assume_empty)

    def sync_important_notification_board(
        self,
        records: list[dict[str, Any]],
        *,
        assume_empty: bool = False,
    ) -> dict[str, Any]:
        return self.sync_table("important_notification_board", records=records, assume_empty=assume_empty)

    def sync_receipt_detail(
        self,
        records: list[dict[str, Any]],
        *,
        assume_empty: bool = False,
    ) -> dict[str, Any]:
        return self.sync_table("receipt_detail", records=records, assume_empty=assume_empty)

    def sync_event_timeline(
        self,
        records: list[dict[str, Any]],
        *,
        assume_empty: bool = False,
    ) -> dict[str, Any]:
        return self.sync_table("event_timeline", records=records, assume_empty=assume_empty)

    def _ensure_table(self, table_name: str) -> str:
        tables = self._client.list_bitable_tables(app_token=self.app_token)
        for item in list(tables.get("items") or []):
            if isinstance(item, dict) and str(item.get("name") or "").strip() == table_name:
                return str(item.get("table_id") or "").strip()
        created = self._client.create_bitable_table(app_token=self.app_token, name=table_name)
        return str(created.get("table_id") or "").strip()

    def _ensure_fields(self, table_id: str, field_specs: dict[str, dict[str, Any]]) -> int:
        fields = self._client.list_bitable_fields(app_token=self.app_token, table_id=table_id)
        actual = {
            str(item.get("field_name") or "").strip()
            for item in list(fields.get("items") or [])
            if isinstance(item, dict)
        }
        created = 0
        for field_name, spec in field_specs.items():
            display_name = str(spec.get("display_name") or field_name).strip()
            if field_name in actual or display_name in actual:
                continue
            self._client.create_bitable_field(
                app_token=self.app_token,
                table_id=table_id,
                field_name=display_name,
                field_type=int(spec["type"]),
                property=dict(spec.get("property") or {}),
            )
            created += 1
        return created

    def _search_record_id(self, table_id: str, *, field_name: str, value: str) -> str | None:
        result = self._client.search_bitable_records(
            app_token=self.app_token,
            table_id=table_id,
            filter_payload={
                "conditions": [
                    {
                        "field_name": field_name,
                        "operator": "is",
                        "value": [value],
                    }
                ]
            },
        )
        for item in list(result.get("items") or []):
            if isinstance(item, dict) and str(item.get("record_id") or "").strip():
                return str(item["record_id"]).strip()
        return None

    def _list_field_definitions(self, table_id: str) -> dict[str, dict[str, Any]]:
        response = self._client.list_bitable_fields(app_token=self.app_token, table_id=table_id)
        definitions: dict[str, dict[str, Any]] = {}
        for item in list(response.get("items") or []):
            if not isinstance(item, dict):
                continue
            field_name = str(item.get("field_name") or "").strip()
            if not field_name:
                continue
            definitions[field_name] = dict(item)
        return definitions


def build_runtime_bitable_service(
    *,
    settings: RuntimeSettings | None = None,
    client: LarkClient | None = None,
) -> RuntimeBitableService:
    return RuntimeBitableService(settings=settings, client=client)


def _epoch_ms(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return int(dt.astimezone(UTC).timestamp() * 1000)
    if isinstance(value, date):
        return int(datetime(value.year, value.month, value.day, tzinfo=UTC).timestamp() * 1000)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        parsed = _parse_datetime_string(value)
        if parsed is not None:
            return int(parsed.astimezone(UTC).timestamp() * 1000)
    return None


def _parse_datetime_string(value: str) -> datetime | None:
    text = value.strip()
    if not text:
        return None
    iso_candidate = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(iso_candidate)
    except ValueError:
        parsed = None
    if parsed is not None:
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
    for fmt in ("%Y/%m/%d %H:%M", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def _display_field_name(field_specs: dict[str, dict[str, Any]], field_name: str) -> str:
    spec = field_specs.get(field_name) or {}
    return str(spec.get("display_name") or field_name).strip()


def _field_option_names(field_def: dict[str, Any]) -> set[str]:
    property_payload = field_def.get("property") or {}
    if not isinstance(property_payload, dict):
        return set()
    return {
        str(option.get("name") or "").strip()
        for option in list(property_payload.get("options") or [])
        if isinstance(option, dict) and str(option.get("name") or "").strip()
    }


def _normalize_bitable_field_value(
    value: Any,
    *,
    display_name: str,
    expected_field_type: int,
    actual_field_type: int,
    option_names: set[str],
) -> Any:
    target_field_type = actual_field_type or expected_field_type
    if target_field_type == 5:
        return _epoch_ms(value)
    if target_field_type == 4:
        return _normalize_multi_select_value(value, option_names=option_names)
    if target_field_type == 3:
        return _normalize_single_select_value(
            value,
            display_name=display_name,
            option_names=option_names,
        )
    if target_field_type == 1 and isinstance(value, list):
        parts = [str(item).strip() for item in value if str(item).strip()]
        return ",".join(parts) or None
    return value


def _normalize_single_select_value(
    value: Any,
    *,
    display_name: str,
    option_names: set[str],
) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    if not option_names or text in option_names:
        return text
    mapped = _map_select_option_name(display_name, text, option_names)
    return mapped or text


def _normalize_multi_select_value(value: Any, *, option_names: set[str]) -> list[str] | None:
    items: list[str] = []
    if isinstance(value, list):
        candidates = value
    else:
        candidates = [item.strip() for item in str(value or "").replace("，", ",").split(",")]
    for candidate in candidates:
        text = str(candidate or "").strip()
        if not text:
            continue
        mapped = _map_country_option_name(text, option_names)
        items.append(mapped or text)
    return items or None


def _map_select_option_name(display_name: str, value: str, option_names: set[str]) -> str | None:
    lowered = value.lower()
    lower_options = {option.lower(): option for option in option_names}
    if lowered in lower_options:
        return lower_options[lowered]

    aliases: dict[str, str] = {}
    if display_name == "影响等级":
        aliases = {
            "高": "high",
            "中": "medium",
            "低": "low",
            "极高": "critical",
            "严重": "critical",
        }
    elif display_name == "签收状态":
        aliases = {
            "待签收": "pending",
            "未签收": "pending",
            "已签收": "received",
        }
    elif display_name == "复核状态":
        aliases = {
            "待复核": "pending",
            "待确认": "pending",
            "已确认": "confirm",
            "确认": "confirm",
            "已拒绝": "reject",
            "拒绝": "reject",
            "需重分析": "needs_reanalysis",
            "需要重分析": "needs_reanalysis",
            "待重分析": "needs_reanalysis",
        }
    elif display_name == "政策类型":
        aliases = {
            "牌照调整": "license_change",
            "税务调整": "tax_change",
            "经营合规要求": "operating_compliance",
            "经营合规": "operating_compliance",
            "广告限制": "advertising_restriction",
            "消费者保护": "consumer_protection",
            "反洗钱合规": "aml_compliance",
            "市场准入限制": "market_access_restriction",
            "执法处罚": "enforcement_penalty",
            "其他政策变化": "other",
            "其他": "other",
        }

    mapped = aliases.get(value) or aliases.get(lowered)
    if mapped and mapped in option_names:
        return mapped
    return None


def _map_country_option_name(value: str, option_names: set[str]) -> str | None:
    aliases = {
        "尼日利亚": "NG",
        "nigeria": "NG",
        "肯尼亚": "KE",
        "kenya": "KE",
        "乌干达": "UG",
        "uganda": "UG",
        "坦桑尼亚": "TZ",
        "tanzania": "TZ",
    }
    mapped = aliases.get(value) or aliases.get(value.lower())
    if mapped and (not option_names or mapped in option_names):
        return mapped
    if value in option_names:
        return value
    upper_value = value.upper()
    if upper_value in option_names:
        return upper_value
    return None
