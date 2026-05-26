from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from policy_insight.core.config import get_settings
from policy_insight.core.logging import get_logger
from policy_insight.domain.enums import OutboxStatus
from policy_insight.domain.events import (
    APPROVAL_DECIDED,
    BITABLE_SYNC_REQUESTED,
    NOTIFICATION_SENT,
    POLICY_EVENT_NEEDS_REANALYSIS,
    POLICY_EVENT_REVIEW_DECIDED,
    POLICY_EVENT_TIER2_ANALYZED,
    POLICY_EVENT_VALIDATED,
)
from policy_insight.integrations.lark import LarkAPIError, LarkClient
from policy_insight.models.event import PolicyEvent
from policy_insight.models.ops import ApprovalTask, Notification, OutboxEvent
from policy_insight.services.approval_service import get_latest_approval_for_event
from policy_insight.services.bitable_multi_table_service import sync_multitable_event
from policy_insight.services.event_date_policy import event_display_date
from policy_insight.services.notification_service import (
    get_latest_notification_for_event,
    notification_receipt_summary_payload,
)
from policy_insight.services.outbox_service import (
    list_deliverable_outbox_events,
    mark_outbox_event_delivered,
    mark_outbox_event_processing,
    mark_outbox_event_retry,
)

logger = get_logger(__name__)

BITABLE_SYNC_TRIGGER_EVENT_NAMES = (
    POLICY_EVENT_VALIDATED,
    POLICY_EVENT_NEEDS_REANALYSIS,
    POLICY_EVENT_TIER2_ANALYZED,
    POLICY_EVENT_REVIEW_DECIDED,
    NOTIFICATION_SENT,
    APPROVAL_DECIDED,
    "notification.receipt_confirmed",
)
BITABLE_SYNC_EVENT_NAMES = (BITABLE_SYNC_REQUESTED, *BITABLE_SYNC_TRIGGER_EVENT_NAMES)
DEFAULT_BITABLE_FIELD_NAMES = {
    "event_id": "event_id",
    "revision_no": "revision_no",
    "current_state": "current_state",
    "countries": "countries",
    "policy_type": "policy_type",
    "impact_rating": "impact_rating",
    "original_rating": "original_rating",
    "processing_tier": "processing_tier",
    "summary_zh": "summary_zh",
    "summary_en": "summary_en",
    "effective_date": "effective_date",
    "issuing_body": "issuing_body",
    "source_count": "source_count",
    "highest_source_tier": "highest_source_tier",
    "validation_status": "validation_status",
    "impact_analysis": "impact_analysis",
    "risk_assessment": "risk_assessment",
    "action_items": "action_items",
    "notification_type": "notification_type",
    "notification_status": "notification_status",
    "lark_message_id": "lark_message_id",
    "receipt_status": "receipt_status",
    "receipt_received_count": "receipt_received_count",
    "receipt_pending_count": "receipt_pending_count",
    "receipt_confirmed_at": "receipt_confirmed_at",
    "receipt_reminder_count": "receipt_reminder_count",
    "receipt_last_reminder_at": "receipt_last_reminder_at",
    "approval_status": "approval_status",
    "approved_by": "approved_by",
    "approved_at": "approved_at",
    "rejected_by": "rejected_by",
    "rejected_at": "rejected_at",
    "updated_at": "updated_at",
}
DEFAULT_BITABLE_FIELD_SPECS = {
    "event_id": {"type": 1},
    "revision_no": {"type": 2},
    "current_state": {"type": 1},
    "countries": {"type": 1},
    "policy_type": {"type": 1},
    "impact_rating": {"type": 1},
    "original_rating": {"type": 1},
    "processing_tier": {"type": 1},
    "summary_zh": {"type": 1},
    "summary_en": {"type": 1},
    "effective_date": {"type": 5, "property": {"date_formatter": "yyyy/MM/dd"}},
    "issuing_body": {"type": 1},
    "source_count": {"type": 2},
    "highest_source_tier": {"type": 1},
    "validation_status": {"type": 1},
    "impact_analysis": {"type": 1},
    "risk_assessment": {"type": 1},
    "action_items": {"type": 1},
    "notification_type": {"type": 1},
    "notification_status": {"type": 1},
    "lark_message_id": {"type": 1},
    "receipt_status": {"type": 1},
    "receipt_received_count": {"type": 2},
    "receipt_pending_count": {"type": 2},
    "receipt_confirmed_at": {"type": 5, "property": {"date_formatter": "yyyy/MM/dd HH:mm"}},
    "receipt_reminder_count": {"type": 2},
    "receipt_last_reminder_at": {"type": 5, "property": {"date_formatter": "yyyy/MM/dd HH:mm"}},
    "approval_status": {"type": 1},
    "approved_by": {"type": 1},
    "approved_at": {"type": 5, "property": {"date_formatter": "yyyy/MM/dd HH:mm"}},
    "rejected_by": {"type": 1},
    "rejected_at": {"type": 5, "property": {"date_formatter": "yyyy/MM/dd HH:mm"}},
    "updated_at": {"type": 5, "property": {"date_formatter": "yyyy/MM/dd HH:mm"}},
}


@dataclass(slots=True)
class BitableSyncResult:
    outbox_event_id: str
    event_id: str
    event_name: str
    delivery_mode: str
    synced: bool
    operation: str
    record_id: str
    synced_at: str
    error_message: str | None = None
    failure_category: str | None = None
    failure_code: str | None = None
    response_status: int | None = None
    response_details: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class BitableSyncOutboxProcessResult:
    processed_count: int
    delivered_count: int
    failed_count: int
    skipped_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class BitableSyncError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        delivery_mode: str,
        failure_category: str,
        failure_code: str | None = None,
        response_status: int | None = None,
        response_details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.delivery_mode = delivery_mode
        self.failure_category = failure_category
        self.failure_code = failure_code
        self.response_status = response_status
        self.response_details = response_details or {}


def _retry_available_at(attempt_count: int, *, as_of: datetime) -> datetime:
    base_seconds = 30
    max_seconds = 30 * 60
    delay_seconds = min(base_seconds * (2 ** max(0, attempt_count - 1)), max_seconds)
    return as_of + timedelta(seconds=delay_seconds)


def _bitable_config() -> tuple[str | None, str | None]:
    settings = get_settings()
    return settings.lark_bitable_app_token, settings.lark_bitable_table_id


def _has_bitable_config() -> bool:
    app_token, table_id = _bitable_config()
    return bool(app_token and table_id)


def _field_name(key: str) -> str:
    settings = get_settings()
    field_names = dict(getattr(settings, "lark_bitable_field_names", {}) or {})
    return str(field_names.get(key) or DEFAULT_BITABLE_FIELD_NAMES.get(key) or key)


def expected_bitable_fields() -> dict[str, str]:
    return {key: _field_name(key) for key in DEFAULT_BITABLE_FIELD_NAMES}


def expected_bitable_field_specs() -> dict[str, dict[str, Any]]:
    specs: dict[str, dict[str, Any]] = {}
    for key, raw_spec in DEFAULT_BITABLE_FIELD_SPECS.items():
        specs[key] = {
            "field_name": _field_name(key),
            "type": int(raw_spec["type"]),
            "property": dict(raw_spec.get("property") or {}),
        }
    return specs


def _event_value(value: object) -> str | None:
    if value is None:
        return None
    return value.value if hasattr(value, "value") else str(value)


def _isoformat(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _parse_iso_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _normalize_bitable_cell_value(key: str, value: object) -> object:
    if value is None:
        return None
    if key == "action_items":
        if isinstance(value, list):
            parts: list[str] = []
            for item in value:
                if isinstance(item, dict):
                    owner = str(item.get("owner") or "").strip()
                    task = str(item.get("task") or item.get("action") or "").strip()
                    if owner and task:
                        parts.append(f"{owner}: {task}")
                    elif task:
                        parts.append(task)
                elif item is not None:
                    parts.append(str(item))
            return "\n".join(part for part in parts if part)
        return str(value)
    if key in {
        "effective_date",
        "approved_at",
        "rejected_at",
        "updated_at",
        "receipt_confirmed_at",
        "receipt_last_reminder_at",
    }:
        if isinstance(value, datetime):
            return int(value.astimezone(UTC).timestamp() * 1000)
        if isinstance(value, date):
            return int(datetime(value.year, value.month, value.day, tzinfo=UTC).timestamp() * 1000)
        return value
    return value


def _validation_payload(event: PolicyEvent) -> dict[str, Any]:
    if isinstance(event.validation_result, dict):
        return dict(event.validation_result)
    return {}


def _validation_status(event: PolicyEvent) -> str | None:
    value = _validation_payload(event).get("status")
    return str(value) if value is not None else None


def _bitable_record_id(event: PolicyEvent) -> str | None:
    raw_value = getattr(event, "lark_record_id", None)
    if raw_value is None:
        return None
    value = str(raw_value).strip()
    if value.startswith("mock-bitable-"):
        return None
    return value or None


def _build_bitable_fields(
    event: PolicyEvent,
    *,
    latest_notification: Notification | None,
    latest_approval: ApprovalTask | None,
    receipt_summary: dict[str, object] | None = None,
) -> dict[str, Any]:
    receipt_summary = dict(receipt_summary or {})
    countries = ",".join(_event_value(country) or "" for country in list(event.countries or []))
    receipt_last_reminder_at = _parse_iso_datetime(receipt_summary.get("last_reminder_at"))
    raw_fields = {
        "event_id": str(event.id),
        "revision_no": int(event.revision_no or 1),
        "current_state": _event_value(event.current_state),
        "countries": countries,
        "policy_type": _event_value(event.policy_type),
        "impact_rating": _event_value(event.impact_rating),
        "original_rating": _event_value(event.original_rating),
        "processing_tier": _event_value(event.processing_tier),
        "summary_zh": event.summary_zh,
        "summary_en": event.summary_en,
        "effective_date": event_display_date(event),
        "issuing_body": event.issuing_body,
        "source_count": int(event.source_count or 0),
        "highest_source_tier": _event_value(event.highest_source_tier),
        "validation_status": _validation_status(event),
        "impact_analysis": event.impact_analysis,
        "risk_assessment": event.risk_assessment,
        "action_items": list(event.action_items or []),
        "notification_type": (
            _event_value(latest_notification.notification_type)
            if latest_notification is not None
            else None
        ),
        "notification_status": (
            _event_value(latest_notification.send_status)
            if latest_notification is not None
            else None
        ),
        "lark_message_id": (
            latest_notification.lark_message_id if latest_notification is not None else None
        ),
        "receipt_status": (
            "received"
            if bool(receipt_summary.get("fully_received"))
            else "pending"
            if latest_notification is not None
            and int(receipt_summary.get("total_targets") or 0) > 0
            else None
        ),
        "receipt_received_count": (
            int(receipt_summary.get("received_count") or 0)
            if latest_notification is not None
            else None
        ),
        "receipt_pending_count": (
            int(receipt_summary.get("pending_count") or 0)
            if latest_notification is not None
            else None
        ),
        "receipt_confirmed_at": (
            latest_notification.confirmed_at if latest_notification is not None else None
        ),
        "receipt_reminder_count": (
            int(receipt_summary.get("reminder_count") or 0)
            if latest_notification is not None
            and int(receipt_summary.get("total_targets") or 0) > 0
            else None
        ),
        "receipt_last_reminder_at": (
            receipt_last_reminder_at
            if latest_notification is not None
            and int(receipt_summary.get("total_targets") or 0) > 0
            else None
        ),
        "approval_status": (
            _event_value(latest_approval.status) if latest_approval is not None else None
        ),
        "approved_by": (latest_approval.approved_by if latest_approval is not None else None),
        "approved_at": latest_approval.approved_at if latest_approval is not None else None,
        "rejected_by": (latest_approval.rejected_by if latest_approval is not None else None),
        "rejected_at": latest_approval.rejected_at if latest_approval is not None else None,
        "updated_at": event.updated_at,
    }
    fields = {
        _field_name(key): _normalize_bitable_cell_value(key, value)
        for key, value in raw_fields.items()
        if value is not None
    }
    return {key: value for key, value in fields.items() if value is not None}


def probe_bitable_schema(*, client: LarkClient | None = None) -> dict[str, Any]:
    app_token, table_id = _bitable_config()
    if not app_token or not table_id:
        return {
            "ok": False,
            "error": "Bitable app_token/table_id 未配置",
            "missing_expected_fields": list(expected_bitable_fields().values()),
            "actual_fields": [],
        }

    active_client = client or LarkClient()
    response = active_client.list_bitable_fields(
        app_token=str(app_token),
        table_id=str(table_id),
    )
    items = list(response.get("items") or response.get("fields") or [])
    actual_names: list[str] = []
    actual_map: dict[str, dict[str, Any]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        field_name = str(item.get("field_name") or item.get("name") or "").strip()
        if not field_name:
            continue
        actual_names.append(field_name)
        actual_map[field_name] = item

    expected = expected_bitable_fields()
    missing = [field_name for field_name in expected.values() if field_name not in actual_map]
    return {
        "ok": not missing,
        "request_id": response.get("request_id"),
        "status_code": response.get("status_code"),
        "expected_fields": expected,
        "actual_fields": actual_names,
        "missing_expected_fields": missing,
        "raw": response,
    }


def provision_bitable_schema(
    *,
    app_token: str | None = None,
    table_id: str | None = None,
    client: LarkClient | None = None,
) -> dict[str, Any]:
    settings_app_token, settings_table_id = _bitable_config()
    resolved_app_token = app_token or settings_app_token
    resolved_table_id = table_id or settings_table_id
    if not resolved_app_token or not resolved_table_id:
        raise ValueError("Bitable app_token/table_id 未配置")

    active_client = client or LarkClient()
    schema = (
        probe_bitable_schema(client=active_client)
        if (resolved_app_token == settings_app_token and resolved_table_id == settings_table_id)
        else probe_bitable_schema_with_target(
            app_token=str(resolved_app_token),
            table_id=str(resolved_table_id),
            client=active_client,
        )
    )
    actual_fields = set(schema.get("actual_fields") or [])
    created_fields: list[dict[str, Any]] = []
    for key, spec in expected_bitable_field_specs().items():
        field_name = str(spec["field_name"])
        if field_name in actual_fields:
            continue
        response = active_client.create_bitable_field(
            app_token=str(resolved_app_token),
            table_id=str(resolved_table_id),
            field_name=field_name,
            field_type=int(spec["type"]),
            property=dict(spec.get("property") or {}),
        )
        created_fields.append(
            {
                "key": key,
                "field_name": field_name,
                "type": int(spec["type"]),
                "response": response,
            }
        )
        actual_fields.add(field_name)

    final_schema = probe_bitable_schema_with_target(
        app_token=str(resolved_app_token),
        table_id=str(resolved_table_id),
        client=active_client,
    )
    return {
        "app_token": str(resolved_app_token),
        "table_id": str(resolved_table_id),
        "created_count": len(created_fields),
        "created_fields": created_fields,
        "schema": final_schema,
    }


def probe_bitable_schema_with_target(
    *,
    app_token: str,
    table_id: str,
    client: LarkClient | None = None,
) -> dict[str, Any]:
    active_client = client or LarkClient()
    response = active_client.list_bitable_fields(
        app_token=str(app_token),
        table_id=str(table_id),
    )
    items = list(response.get("items") or response.get("fields") or [])
    actual_names: list[str] = []
    actual_map: dict[str, dict[str, Any]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        field_name = str(item.get("field_name") or item.get("name") or "").strip()
        if not field_name:
            continue
        actual_names.append(field_name)
        actual_map[field_name] = item
    expected = expected_bitable_fields()
    missing = [field_name for field_name in expected.values() if field_name not in actual_map]
    return {
        "ok": not missing,
        "request_id": response.get("request_id"),
        "status_code": response.get("status_code"),
        "expected_fields": expected,
        "actual_fields": actual_names,
        "missing_expected_fields": missing,
        "raw": response,
    }


def _sync_event_id(outbox_event: OutboxEvent) -> UUID:
    payload = dict(outbox_event.payload or {})
    event_id = payload.get("event_id")
    if event_id is None and outbox_event.aggregate_type == "policy_event":
        event_id = outbox_event.aggregate_id
    if event_id is None:
        raise BitableSyncError(
            "Bitable sync payload is missing event_id",
            delivery_mode="bitable",
            failure_category="invalid_payload",
        )
    try:
        return UUID(str(event_id))
    except (TypeError, ValueError) as exc:
        raise BitableSyncError(
            "Bitable sync payload has invalid event_id",
            delivery_mode="bitable",
            failure_category="invalid_payload",
        ) from exc


def _trigger_event_name(outbox_event: OutboxEvent) -> str:
    payload = dict(outbox_event.payload or {})
    raw_value = payload.get("trigger_event_name")
    if raw_value is not None and str(raw_value).strip():
        return str(raw_value).strip()
    if outbox_event.event_name in BITABLE_SYNC_TRIGGER_EVENT_NAMES:
        return str(outbox_event.event_name)
    raise BitableSyncError(
        "Bitable sync payload is missing trigger_event_name",
        delivery_mode="bitable",
        failure_category="invalid_payload",
    )


def _extract_bitable_record_id(payload: dict[str, Any]) -> str | None:
    record_id = payload.get("record_id")
    if record_id is not None:
        return str(record_id)
    record = payload.get("record")
    if isinstance(record, dict) and record.get("record_id") is not None:
        return str(record.get("record_id"))
    data = payload.get("data")
    if isinstance(data, dict) and data.get("record_id") is not None:
        return str(data.get("record_id"))
    if isinstance(data, dict) and isinstance(data.get("record"), dict):
        nested_record_id = data["record"].get("record_id")
        if nested_record_id is not None:
            return str(nested_record_id)
    return None


def _extract_search_record_id(payload: dict[str, Any]) -> str | None:
    items = list(payload.get("items") or [])
    for item in items:
        if not isinstance(item, dict):
            continue
        record_id = item.get("record_id")
        if record_id is not None:
            return str(record_id)
        record = item.get("record")
        if isinstance(record, dict) and record.get("record_id") is not None:
            return str(record.get("record_id"))
    data = payload.get("data")
    if isinstance(data, dict):
        nested_items = list(data.get("items") or [])
        for item in nested_items:
            if not isinstance(item, dict):
                continue
            record_id = item.get("record_id")
            if record_id is not None:
                return str(record_id)
            record = item.get("record")
            if isinstance(record, dict) and record.get("record_id") is not None:
                return str(record.get("record_id"))
    return None


def _lookup_bitable_record_id_by_event_id(
    *,
    client: LarkClient,
    app_token: str,
    table_id: str,
    event_id: UUID,
) -> str | None:
    event_field_name = _field_name("event_id")
    filter_payload = {
        "conjunction": "and",
        "conditions": [
            {
                "field_name": event_field_name,
                "operator": "is",
                "value": [str(event_id)],
            }
        ],
    }
    response = client.search_bitable_records(
        app_token=app_token,
        table_id=table_id,
        filter_payload=filter_payload,
        page_size=1,
    )
    return _extract_search_record_id(response)


def _classify_sync_exception(exc: Exception) -> BitableSyncError:
    if isinstance(exc, BitableSyncError):
        return exc
    if isinstance(exc, LarkAPIError):
        category_map = {
            "business_error": "remote_business_error",
            "http_error": "remote_http_error",
            "timeout_error": "timeout_error",
            "network_error": "network_error",
            "invalid_response": "invalid_response",
        }
        return BitableSyncError(
            str(exc),
            delivery_mode="bitable",
            failure_category=category_map.get(exc.category, exc.category),
            failure_code=exc.code,
            response_status=exc.status_code,
            response_details=exc.payload,
        )
    return BitableSyncError(
        str(exc),
        delivery_mode="bitable",
        failure_category="unexpected_error",
    )


def _update_event_sync_metadata(
    event: PolicyEvent,
    *,
    record_id: str,
    event_name: str,
    operation: str,
    delivery_mode: str,
    synced_at: datetime,
    response_status: int | None,
) -> None:
    payload = _validation_payload(event)
    payload["bitable_sync"] = {
        "record_id": record_id,
        "last_event_name": event_name,
        "operation": operation,
        "delivery_mode": delivery_mode,
        "synced_at": synced_at.isoformat(),
        "response_status": response_status,
    }
    event.validation_result = payload
    event.lark_record_id = record_id


def deliver_bitable_sync_outbox_event(
    session: Session,
    outbox_event: OutboxEvent,
) -> BitableSyncResult:
    if outbox_event.event_name not in BITABLE_SYNC_EVENT_NAMES:
        raise ValueError(f"Unsupported bitable sync event: {outbox_event.event_name}")

    trigger_event_name = _trigger_event_name(outbox_event)
    event_id = _sync_event_id(outbox_event)
    event = session.get(PolicyEvent, event_id)
    if event is None or event.deleted_at is not None:
        raise BitableSyncError(
            "Policy event not found for bitable sync",
            delivery_mode="bitable",
            failure_category="missing_event",
        )

    latest_notification = get_latest_notification_for_event(session, event.id)
    latest_approval = get_latest_approval_for_event(session, event.id)
    receipt_summary = (
        notification_receipt_summary_payload(session, latest_notification)
        if latest_notification is not None
        else {}
    )
    fields = _build_bitable_fields(
        event,
        latest_notification=latest_notification,
        latest_approval=latest_approval,
        receipt_summary=receipt_summary,
    )
    existing_record_id = _bitable_record_id(event)
    operation = "update" if existing_record_id else "create"
    synced_at = datetime.now(UTC)

    if not _has_bitable_config():
        record_id = existing_record_id or f"mock-bitable-{event.id}"
        _update_event_sync_metadata(
            event,
            record_id=record_id,
            event_name=trigger_event_name,
            operation=operation,
            delivery_mode="mock",
            synced_at=synced_at,
            response_status=200,
        )
        session.add(event)
        logger.info(
            "bitable_sync.delivery.mock",
            outbox_event_id=str(outbox_event.id),
            event_id=str(event.id),
            operation=operation,
        )
        return BitableSyncResult(
            outbox_event_id=str(outbox_event.id),
            event_id=str(event.id),
            event_name=trigger_event_name,
            delivery_mode="mock",
            synced=True,
            operation=operation,
            record_id=record_id,
            synced_at=synced_at.isoformat(),
            response_status=200,
            response_details={"fields": fields},
        )

    app_token, table_id = _bitable_config()
    client = LarkClient()
    if existing_record_id is None:
        existing_record_id = _lookup_bitable_record_id_by_event_id(
            client=client,
            app_token=str(app_token),
            table_id=str(table_id),
            event_id=event.id,
        )
        if existing_record_id:
            event.lark_record_id = existing_record_id
            operation = "update"
    if existing_record_id:
        response = client.update_bitable_record(
            app_token=str(app_token),
            table_id=str(table_id),
            record_id=existing_record_id,
            fields=fields,
        )
        record_id = existing_record_id
    else:
        response = client.create_bitable_record(
            app_token=str(app_token),
            table_id=str(table_id),
            fields=fields,
        )
        record_id = _extract_bitable_record_id(response) or f"bitable-{event.id}"

    _update_event_sync_metadata(
        event,
        record_id=record_id,
        event_name=trigger_event_name,
        operation=operation,
        delivery_mode="bitable",
        synced_at=synced_at,
        response_status=response.get("status_code"),
    )
    session.add(event)
    if hasattr(session, "execute"):
        sync_multitable_event(session, event_id=event.id, client=client)
    return BitableSyncResult(
        outbox_event_id=str(outbox_event.id),
        event_id=str(event.id),
        event_name=trigger_event_name,
        delivery_mode="bitable",
        synced=True,
        operation=operation,
        record_id=record_id,
        synced_at=synced_at.isoformat(),
        response_status=response.get("status_code"),
        response_details=response,
    )


def process_bitable_sync_outbox_batch(
    session: Session,
    *,
    limit: int | None = None,
    as_of: datetime | None = None,
) -> BitableSyncOutboxProcessResult:
    settings = get_settings()
    as_of = as_of or datetime.now(UTC)
    limit = limit or settings.lark_bitable_sync_batch_size
    events = list_deliverable_outbox_events(
        session,
        event_names=BITABLE_SYNC_EVENT_NAMES,
        limit=limit,
        as_of=as_of,
    )

    processed_count = 0
    delivered_count = 0
    failed_count = 0
    skipped_count = 0

    for outbox_event in events:
        if outbox_event.status == OutboxStatus.DELIVERED:
            skipped_count += 1
            continue

        processed_count += 1
        processing_time = datetime.now(UTC)
        mark_outbox_event_processing(session, outbox_event, processed_at=processing_time)
        session.commit()

        try:
            result = deliver_bitable_sync_outbox_event(session, outbox_event)
        except Exception as exc:
            failed_at = datetime.now(UTC)
            failed_count += 1
            classified_error = _classify_sync_exception(exc)
            payload = dict(outbox_event.payload or {})
            payload["bitable_sync"] = {
                "synced": False,
                "error_message": str(classified_error),
                "failure_category": classified_error.failure_category,
                "failure_code": classified_error.failure_code,
                "response_status": classified_error.response_status,
                "response_details": dict(classified_error.response_details or {}),
                "failed_at": failed_at.isoformat(),
            }
            outbox_event.payload = payload
            mark_outbox_event_retry(
                session,
                outbox_event,
                error_message=str(classified_error),
                available_at=_retry_available_at(
                    int(outbox_event.attempt_count or 1),
                    as_of=failed_at,
                ),
                failed_at=failed_at,
            )
            session.commit()
            logger.warning(
                "bitable_sync.delivery.failed",
                outbox_event_id=str(outbox_event.id),
                event_name=outbox_event.event_name,
                error=str(classified_error),
                failure_category=classified_error.failure_category,
                failure_code=classified_error.failure_code,
            )
            continue

        delivered_count += 1
        payload = dict(outbox_event.payload or {})
        payload["bitable_sync"] = result.to_dict()
        outbox_event.payload = payload
        mark_outbox_event_delivered(session, outbox_event, delivered_at=datetime.now(UTC))
        session.commit()
        logger.info(
            "bitable_sync.delivery.delivered",
            outbox_event_id=str(outbox_event.id),
            event_name=outbox_event.event_name,
            delivery_mode=result.delivery_mode,
            operation=result.operation,
            record_id=result.record_id,
        )

    return BitableSyncOutboxProcessResult(
        processed_count=processed_count,
        delivered_count=delivered_count,
        failed_count=failed_count,
        skipped_count=skipped_count,
    )


__all__ = [
    "BITABLE_SYNC_EVENT_NAMES",
    "BitableSyncError",
    "BitableSyncOutboxProcessResult",
    "BitableSyncResult",
    "deliver_bitable_sync_outbox_event",
    "expected_bitable_field_specs",
    "expected_bitable_fields",
    "process_bitable_sync_outbox_batch",
    "probe_bitable_schema",
    "probe_bitable_schema_with_target",
    "provision_bitable_schema",
]
