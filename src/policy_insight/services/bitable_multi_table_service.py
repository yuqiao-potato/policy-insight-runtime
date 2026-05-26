from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from policy_insight.core.config import get_settings
from policy_insight.domain.enums import ImpactRating, PolicyType
from policy_insight.integrations.lark import LarkClient
from policy_insight.models.event import PolicyEvent
from policy_insight.models.ops import Notification, NotificationReceipt, UserFeedback
from policy_insight.services.event_date_policy import event_display_date
from policy_insight.services.event_service import get_event_progress_graph

OPERATOR_FIELD_NAMES = {
    "event_id": "事件ID",
    "event_title": "事件标题",
    "country": "国家/地区",
    "policy_type": "政策类型",
    "impact_rating": "影响等级",
    "date": "日期",
    "issuing_body": "发布机构",
    "summary": "摘要",
    "business_insight": "业务洞察",
    "source_count": "来源数",
    "receipt_status": "签收状态",
    "receipt_received_count": "已签收人数",
    "receipt_pending_count": "待签收人数",
    "receipt_confirmed_at": "全部签收时间",
    "review_status": "复核状态",
    "updated_at": "更新时间",
}

STRONG_NOTIFICATION_BOARD_TABLE_NAME = "强通知运营看板"

STRONG_NOTIFICATION_FIELD_NAMES = {
    "event_id": "事件ID",
    "event_title": "事件标题",
    "country": "国家/地区",
    "policy_type": "政策类型",
    "impact_rating": "影响等级",
    "date": "日期",
    "issuing_body": "发布机构",
    "summary": "摘要",
    "business_insight": "业务洞察",
    "notification_type": "通知类型",
    "board_status": "处理状态",
    "receipt_received_count": "已签收人数",
    "receipt_pending_count": "待签收人数",
    "receipt_confirmed_at": "全部签收时间",
    "last_notified_at": "最近通知时间",
    "updated_at": "更新时间",
}

OPERATOR_FIELD_SPECS = {
    "event_id": {"type": 1},
    "event_title": {"type": 1},
    "country": {
        "type": 4,
        "property": {
            "options": [
                {"name": "NG", "color": 0},
                {"name": "KE", "color": 1},
                {"name": "UG", "color": 2},
                {"name": "TZ", "color": 3},
            ]
        },
    },
    "policy_type": {
        "type": 3,
        "property": {
            "options": [
                {"name": item.value, "color": index % 54}
                for index, item in enumerate(PolicyType)
            ]
        },
    },
    "impact_rating": {
        "type": 3,
        "property": {
            "options": [
                {"name": ImpactRating.CRITICAL.value, "color": 0},
                {"name": ImpactRating.HIGH.value, "color": 1},
                {"name": ImpactRating.MEDIUM.value, "color": 2},
                {"name": ImpactRating.LOW.value, "color": 3},
            ]
        },
    },
    "date": {"type": 5, "property": {"date_formatter": "yyyy/MM/dd"}},
    "issuing_body": {"type": 1},
    "summary": {"type": 1},
    "business_insight": {"type": 1},
    "source_count": {"type": 2},
    "receipt_status": {
        "type": 3,
        "property": {
            "options": [
                {"name": "pending", "color": 5},
                {"name": "received", "color": 2},
            ]
        },
    },
    "receipt_received_count": {"type": 2},
    "receipt_pending_count": {"type": 2},
    "receipt_confirmed_at": {"type": 5, "property": {"date_formatter": "yyyy/MM/dd HH:mm"}},
    "review_status": {
        "type": 3,
        "property": {
            "options": [
                {"name": "pending", "color": 5},
                {"name": "confirm", "color": 2},
                {"name": "reject", "color": 0},
                {"name": "needs_reanalysis", "color": 1},
            ]
        },
    },
    "updated_at": {"type": 5, "property": {"date_formatter": "yyyy/MM/dd HH:mm"}},
}

STRONG_NOTIFICATION_FIELD_SPECS = {
    "event_id": {"type": 1},
    "event_title": {"type": 1},
    "country": OPERATOR_FIELD_SPECS["country"],
    "policy_type": OPERATOR_FIELD_SPECS["policy_type"],
    "impact_rating": OPERATOR_FIELD_SPECS["impact_rating"],
    "date": {"type": 5, "property": {"date_formatter": "yyyy/MM/dd"}},
    "issuing_body": {"type": 1},
    "summary": {"type": 1},
    "business_insight": {"type": 1},
    "notification_type": {"type": 1},
    "board_status": {
        "type": 3,
        "property": {
            "options": [
                {"name": "已通知", "color": 5},
                {"name": "待签收", "color": 1},
                {"name": "已签收", "color": 2},
            ]
        },
    },
    "receipt_received_count": {"type": 2},
    "receipt_pending_count": {"type": 2},
    "receipt_confirmed_at": {"type": 5, "property": {"date_formatter": "yyyy/MM/dd HH:mm"}},
    "last_notified_at": {"type": 5, "property": {"date_formatter": "yyyy/MM/dd HH:mm"}},
    "updated_at": {"type": 5, "property": {"date_formatter": "yyyy/MM/dd HH:mm"}},
}

RECEIPT_DETAIL_TABLE_NAME = "签收明细表"

RECEIPT_DETAIL_FIELD_NAMES = {
    "receipt_id": "回执ID",
    "event_id": "事件ID",
    "event_title": "事件标题",
    "country": "国家/地区",
    "impact_rating": "影响等级",
    "notification_id": "通知ID",
    "notification_type": "通知类型",
    "recipient": "接收人",
    "recipient_type": "接收人类型",
    "receipt_status": "签收状态",
    "message_id": "消息ID",
    "delivered_at": "送达时间",
    "received_at": "签收时间",
    "updated_at": "最近更新时间",
}

RECEIPT_DETAIL_FIELD_SPECS = {
    "receipt_id": {"type": 1},
    "event_id": {"type": 1},
    "event_title": {"type": 1},
    "country": OPERATOR_FIELD_SPECS["country"],
    "impact_rating": OPERATOR_FIELD_SPECS["impact_rating"],
    "notification_id": {"type": 1},
    "notification_type": {"type": 1},
    "recipient": {"type": 1},
    "recipient_type": {"type": 1},
    "receipt_status": OPERATOR_FIELD_SPECS["receipt_status"],
    "message_id": {"type": 1},
    "delivered_at": {"type": 5, "property": {"date_formatter": "yyyy/MM/dd HH:mm"}},
    "received_at": {"type": 5, "property": {"date_formatter": "yyyy/MM/dd HH:mm"}},
    "updated_at": {"type": 5, "property": {"date_formatter": "yyyy/MM/dd HH:mm"}},
}

TIMELINE_FIELD_NAMES = {
    "timeline_key": "时间线主键",
    "event_id": "事件ID",
    "event_link_key": "事件关联键",
    "event_title": "事件标题",
    "stage": "阶段",
    "item_type": "节点类型",
    "status": "状态",
    "actor": "处理人/系统",
    "occurred_at": "发生时间",
    "detail": "详情",
    "payload": "扩展数据",
}

TIMELINE_FIELD_SPECS = {
    "timeline_key": {"type": 1},
    "event_id": {"type": 1},
    "event_link_key": {"type": 1},
    "event_title": {"type": 1},
    "stage": {
        "type": 3,
        "property": {
            "options": [
                {"name": "source", "color": 3},
                {"name": "analysis", "color": 4},
                {"name": "validation", "color": 2},
                {"name": "notification", "color": 5},
                {"name": "receipt", "color": 2},
                {"name": "approval", "color": 1},
                {"name": "review", "color": 6},
                {"name": "knowledge", "color": 0},
            ]
        },
    },
    "item_type": {"type": 1},
    "status": {"type": 1},
    "actor": {"type": 1},
    "occurred_at": {"type": 5, "property": {"date_formatter": "yyyy/MM/dd HH:mm"}},
    "detail": {"type": 1},
    "payload": {"type": 1},
}


@dataclass(slots=True)
class BitableWorkspaceTables:
    technical_table_id: str
    operator_table_id: str
    strong_notification_table_id: str
    receipt_detail_table_id: str
    timeline_table_id: str


@dataclass(slots=True)
class MultiTableSyncItem:
    event_id: str
    operator_operation: str
    operator_status_code: int | None
    strong_notification_operation: str
    strong_notification_status_code: int | None
    receipt_detail_processed: int
    receipt_detail_created: int
    receipt_detail_updated: int
    timeline_processed: int
    timeline_created: int
    timeline_updated: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class MultiTableSyncResult:
    processed_count: int
    items: list[MultiTableSyncItem]

    def to_dict(self) -> dict[str, Any]:
        return {
            "processed_count": self.processed_count,
            "items": [item.to_dict() for item in self.items],
        }


@dataclass(slots=True)
class BitableClearResult:
    table_id: str
    listed_count: int
    deleted_count: int
    delete_batches: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class TechnicalBackfillResult:
    processed_count: int
    created_count: int
    updated_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class BitableRebuildResult:
    cleared: dict[str, BitableClearResult]
    technical: TechnicalBackfillResult
    multitable: MultiTableSyncResult

    def to_dict(self) -> dict[str, Any]:
        return {
            "cleared": {key: value.to_dict() for key, value in self.cleared.items()},
            "technical": self.technical.to_dict(),
            "multitable": self.multitable.to_dict(),
        }


def _field_name(
    mapping: dict[str, str],
    key: str,
    override_mapping: dict[str, str] | None = None,
) -> str:
    override_mapping = override_mapping or {}
    return str(override_mapping.get(key) or mapping[key])


def _operator_field_names(settings: Any | None = None) -> dict[str, str]:
    active_settings = settings or get_settings()
    override_mapping = dict(active_settings.lark_bitable_operator_field_names or {})
    return {
        key: _field_name(OPERATOR_FIELD_NAMES, key, override_mapping)
        for key in OPERATOR_FIELD_NAMES
    }


def _timeline_field_names(settings: Any | None = None) -> dict[str, str]:
    active_settings = settings or get_settings()
    override_mapping = dict(active_settings.lark_bitable_timeline_field_names or {})
    return {
        key: _field_name(TIMELINE_FIELD_NAMES, key, override_mapping)
        for key in TIMELINE_FIELD_NAMES
    }


def _strong_notification_field_names(settings: Any | None = None) -> dict[str, str]:
    active_settings = settings or get_settings()
    override_mapping = dict(
        getattr(active_settings, "lark_bitable_strong_notification_table_field_names", {}) or {}
    )
    return {
        key: _field_name(STRONG_NOTIFICATION_FIELD_NAMES, key, override_mapping)
        for key in STRONG_NOTIFICATION_FIELD_NAMES
    }


def _receipt_detail_field_names(settings: Any | None = None) -> dict[str, str]:
    active_settings = settings or get_settings()
    override_mapping = dict(
        getattr(active_settings, "lark_bitable_receipt_detail_table_field_names", {}) or {}
    )
    return {
        key: _field_name(RECEIPT_DETAIL_FIELD_NAMES, key, override_mapping)
        for key in RECEIPT_DETAIL_FIELD_NAMES
    }


def _epoch_ms(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return int(dt.astimezone(UTC).timestamp() * 1000)
    if hasattr(value, "year") and hasattr(value, "month") and hasattr(value, "day"):
        dt = datetime(value.year, value.month, value.day, tzinfo=UTC)
        return int(dt.timestamp() * 1000)
    return None


def _stringify(value: object) -> str | None:
    if value is None:
        return None
    return value.value if hasattr(value, "value") else str(value)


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


def _notification_type_value(value: object) -> str | None:
    if value is None:
        return None
    return value.value if hasattr(value, "value") else str(value)


def _country_values(values: list[object] | None) -> list[str]:
    items: list[str] = []
    for value in list(values or []):
        scalar = value.value if hasattr(value, "value") else value
        if scalar is None:
            continue
        items.append(str(scalar))
    return items


def _ensure_table(
    *,
    client: LarkClient,
    app_token: str,
    table_name: str,
) -> str:
    response = client.list_bitable_tables(app_token=app_token)
    for item in list(response.get("items") or []):
        if not isinstance(item, dict):
            continue
        if str(item.get("name") or "").strip() == table_name:
            return str(item["table_id"])
    created = client.create_bitable_table(app_token=app_token, name=table_name)
    return str(created["table_id"])


def _ensure_fields(
    *,
    client: LarkClient,
    app_token: str,
    table_id: str,
    field_names: dict[str, str],
    field_specs: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    response = client.list_bitable_fields(app_token=app_token, table_id=table_id)
    actual = {
        str(item.get("field_name")): item
        for item in list(response.get("items") or [])
        if isinstance(item, dict) and item.get("field_name")
    }
    created: list[dict[str, Any]] = []
    for key, spec in field_specs.items():
        field_name = field_names[key]
        if field_name in actual:
            continue
        payload = client.create_bitable_field(
            app_token=app_token,
            table_id=table_id,
            field_name=field_name,
            field_type=int(spec["type"]),
            property=dict(spec.get("property") or {}),
        )
        created.append(payload)
    return {"created_count": len(created), "created": created}


def ensure_bitable_workspace(
    *,
    collaborator_open_id: str | None = None,
    client: LarkClient | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    app_token = settings.lark_bitable_app_token
    technical_table_id = settings.lark_bitable_table_id
    if not app_token or not technical_table_id:
        raise ValueError("Bitable technical table is not configured")
    active_client = client or LarkClient()

    operator_table_id = _ensure_table(
        client=active_client,
        app_token=app_token,
        table_name="运营事件看板",
    )
    strong_notification_table_id = _ensure_table(
        client=active_client,
        app_token=app_token,
        table_name=STRONG_NOTIFICATION_BOARD_TABLE_NAME,
    )
    receipt_detail_table_id = _ensure_table(
        client=active_client,
        app_token=app_token,
        table_name=RECEIPT_DETAIL_TABLE_NAME,
    )
    timeline_table_id = _ensure_table(
        client=active_client,
        app_token=app_token,
        table_name="事件时间线",
    )

    operator_names = _operator_field_names(settings)
    strong_notification_names = _strong_notification_field_names(settings)
    receipt_detail_names = _receipt_detail_field_names(settings)
    timeline_names = _timeline_field_names(settings)

    operator_result = _ensure_fields(
        client=active_client,
        app_token=app_token,
        table_id=operator_table_id,
        field_names=operator_names,
        field_specs=OPERATOR_FIELD_SPECS,
    )
    strong_notification_result = _ensure_fields(
        client=active_client,
        app_token=app_token,
        table_id=strong_notification_table_id,
        field_names=strong_notification_names,
        field_specs=STRONG_NOTIFICATION_FIELD_SPECS,
    )
    receipt_detail_result = _ensure_fields(
        client=active_client,
        app_token=app_token,
        table_id=receipt_detail_table_id,
        field_names=receipt_detail_names,
        field_specs=RECEIPT_DETAIL_FIELD_SPECS,
    )
    timeline_result = _ensure_fields(
        client=active_client,
        app_token=app_token,
        table_id=timeline_table_id,
        field_names=timeline_names,
        field_specs=TIMELINE_FIELD_SPECS,
    )

    collaborator_results: list[dict[str, Any]] = []
    if collaborator_open_id:
        collaborator_results.append(
            active_client.add_drive_member(
                token=app_token,
                type_="bitable",
                member_id=collaborator_open_id,
                member_type="openid",
                perm="full_access",
            )
        )

    return {
        "app_token": app_token,
        "technical_table_id": technical_table_id,
        "operator_table_id": operator_table_id,
        "strong_notification_table_id": strong_notification_table_id,
        "receipt_detail_table_id": receipt_detail_table_id,
        "timeline_table_id": timeline_table_id,
        "operator_schema": operator_result,
        "strong_notification_schema": strong_notification_result,
        "receipt_detail_schema": receipt_detail_result,
        "timeline_schema": timeline_result,
        "collaborators": collaborator_results,
    }


def _latest_review_feedback(session: Session, event_id) -> UserFeedback | None:
    if not hasattr(session, "scalar"):
        return None
    return session.scalar(
        sa.select(UserFeedback)
        .where(UserFeedback.event_id == event_id)
        .order_by(UserFeedback.created_at.desc(), UserFeedback.id.desc())
        .limit(1)
    )
def build_operator_record(event: PolicyEvent, *, session: Session) -> dict[str, Any]:
    settings = get_settings()
    names = _operator_field_names(settings)
    latest_feedback = _latest_review_feedback(session, event.id)
    latest_notification = None
    try:
        from policy_insight.services.notification_service import (
            get_latest_notification_for_event,
            notification_receipt_summary_payload,
        )

        latest_notification = get_latest_notification_for_event(session, event.id)
        receipt_summary = (
            notification_receipt_summary_payload(session, latest_notification)
            if latest_notification is not None
            else {}
        )
    except Exception:
        receipt_summary = {}
    fields = {
        names["event_id"]: str(event.id),
        names["event_title"]: event.summary_zh or event.summary_en or str(event.id),
        names["country"]: _country_values(list(event.countries or [])),
        names["policy_type"]: _stringify(event.policy_type),
        names["impact_rating"]: _stringify(event.impact_rating),
        names["date"]: _epoch_ms(event_display_date(event)),
        names["issuing_body"]: event.issuing_body,
        names["summary"]: event.summary_zh or event.summary_en,
        names["business_insight"]: event.impact_analysis or event.risk_assessment,
        names["source_count"]: int(event.source_count or 0),
        names["receipt_status"]: (
            "received"
            if bool(receipt_summary.get("fully_received"))
            else "pending"
            if (
                latest_notification is not None
                and int(receipt_summary.get("total_targets") or 0) > 0
            )
            else None
        ),
        names["receipt_received_count"]: (
            int(receipt_summary.get("received_count") or 0)
            if latest_notification is not None
            else None
        ),
        names["receipt_pending_count"]: (
            int(receipt_summary.get("pending_count") or 0)
            if latest_notification is not None
            else None
        ),
        names["receipt_confirmed_at"]: _epoch_ms(
            getattr(latest_notification, "confirmed_at", None)
        ),
        names["review_status"]: latest_feedback.review_status if latest_feedback else "pending",
        names["updated_at"]: _epoch_ms(event.updated_at),
    }
    return {key: value for key, value in fields.items() if value is not None}


def _strong_notification_board_status(
    *,
    latest_notification: Any,
    receipt_summary: dict[str, Any],
    as_of: datetime,
) -> str | None:
    total_targets = int(receipt_summary.get("total_targets") or 0)
    if latest_notification is None or total_targets <= 0:
        return None
    if bool(receipt_summary.get("fully_received")):
        return "已签收"
    reminder_count = int(receipt_summary.get("reminder_count") or 0)
    if reminder_count > 0:
        return "待签收"
    reminder_after_hours = max(
        1,
        int(getattr(get_settings(), "notification_receipt_reminder_after_hours", 24) or 24),
    )
    sent_at = getattr(latest_notification, "sent_at", None)
    if isinstance(sent_at, datetime):
        normalized_sent_at = sent_at if sent_at.tzinfo is not None else sent_at.replace(tzinfo=UTC)
        if normalized_sent_at <= as_of - timedelta(hours=reminder_after_hours):
            return "待签收"
    return "已通知"


def build_strong_notification_board_record(
    event: PolicyEvent,
    *,
    latest_notification: Any,
    receipt_summary: dict[str, Any],
    as_of: datetime | None = None,
) -> dict[str, Any] | None:
    as_of = as_of or datetime.now(UTC)
    total_targets = int(receipt_summary.get("total_targets") or 0)
    if latest_notification is None or total_targets <= 0:
        return None
    settings = get_settings()
    names = _strong_notification_field_names(settings)
    fields = {
        names["event_id"]: str(event.id),
        names["event_title"]: event.summary_zh or event.summary_en or str(event.id),
        names["country"]: _country_values(list(event.countries or [])),
        names["policy_type"]: _stringify(event.policy_type),
        names["impact_rating"]: _stringify(event.impact_rating),
        names["date"]: _epoch_ms(event_display_date(event)),
        names["issuing_body"]: event.issuing_body,
        names["summary"]: event.summary_zh or event.summary_en,
        names["business_insight"]: event.impact_analysis or event.risk_assessment,
        names["notification_type"]: _notification_type_value(
            getattr(latest_notification, "notification_type", None)
        ),
        names["board_status"]: _strong_notification_board_status(
            latest_notification=latest_notification,
            receipt_summary=receipt_summary,
            as_of=as_of,
        ),
        names["receipt_received_count"]: int(receipt_summary.get("received_count") or 0),
        names["receipt_pending_count"]: int(receipt_summary.get("pending_count") or 0),
        names["receipt_confirmed_at"]: _epoch_ms(
            getattr(latest_notification, "confirmed_at", None)
        ),
        names["last_notified_at"]: _epoch_ms(getattr(latest_notification, "sent_at", None)),
        names["updated_at"]: _epoch_ms(event.updated_at),
    }
    return {key: value for key, value in fields.items() if value is not None}


def build_receipt_detail_record(
    event: PolicyEvent,
    *,
    notification: Notification,
    receipt: NotificationReceipt,
) -> dict[str, Any]:
    settings = get_settings()
    names = _receipt_detail_field_names(settings)
    fields = {
        names["receipt_id"]: str(receipt.id),
        names["event_id"]: str(event.id),
        names["event_title"]: event.summary_zh or event.summary_en or str(event.id),
        names["country"]: _country_values(list(event.countries or [])),
        names["impact_rating"]: _stringify(event.impact_rating),
        names["notification_id"]: str(notification.id),
        names["notification_type"]: _notification_type_value(notification.notification_type),
        names["recipient"]: receipt.target_id,
        names["recipient_type"]: receipt.target_type,
        names["receipt_status"]: _stringify(receipt.status),
        names["message_id"]: receipt.message_id,
        names["delivered_at"]: _epoch_ms(receipt.delivered_at),
        names["received_at"]: _epoch_ms(receipt.received_at),
        names["updated_at"]: _epoch_ms(receipt.updated_at),
    }
    return {key: value for key, value in fields.items() if value is not None}


def _timeline_stage(item_type: str) -> str:
    mapping = {
        "source": "source",
        "transition": "analysis",
        "notification": "notification",
        "notification_receipt": "receipt",
        "approval": "approval",
        "feedback": "review",
        "knowledge": "knowledge",
        "knowledge_conflict": "knowledge",
        "event": "analysis",
    }
    return mapping.get(item_type, "analysis")


def build_timeline_records(event_graph: dict[str, Any]) -> list[dict[str, Any]]:
    settings = get_settings()
    names = _timeline_field_names(settings)
    event = dict(event_graph["event"])
    event_id = str(event["id"])
    event_title = event.get("summary_zh") or event.get("summary_en") or event_id
    records: list[dict[str, Any]] = []
    for item in list(event_graph.get("timeline") or []):
        occurred = item.get("occurred_at")
        occurred_dt = (
            datetime.fromisoformat(occurred.replace("Z", "+00:00"))
            if isinstance(occurred, str)
            else None
        )
        fields = {
            names["timeline_key"]: str(item["id"]),
            names["event_id"]: event_id,
            names["event_link_key"]: event_id,
            names["event_title"]: event_title,
            names["stage"]: _timeline_stage(str(item.get("item_type") or "")),
            names["item_type"]: item.get("item_type"),
            names["status"]: item.get("status"),
            names["actor"]: item.get("actor"),
            names["occurred_at"]: _epoch_ms(occurred_dt),
            names["detail"]: item.get("detail") or item.get("title"),
            names["payload"]: str(item.get("data") or {}),
        }
        records.append({key: value for key, value in fields.items() if value is not None})
    return records


def _search_record_id(
    *,
    client: LarkClient,
    app_token: str,
    table_id: str,
    field_name: str,
    value: str,
) -> str | None:
    response = client.search_bitable_records(
        app_token=app_token,
        table_id=table_id,
        filter_payload={
            "conjunction": "and",
            "conditions": [
                {
                    "field_name": field_name,
                    "operator": "is",
                    "value": [value],
                }
            ],
        },
        page_size=1,
    )
    items = list(response.get("items") or response.get("data", {}).get("items") or [])
    if items and isinstance(items[0], dict):
        record_id = items[0].get("record_id")
        if record_id is not None:
            return str(record_id)
    return None


def clear_bitable_table(
    *,
    app_token: str,
    table_id: str,
    client: LarkClient | None = None,
    batch_size: int = 200,
) -> dict[str, Any]:
    active_client = client or LarkClient()
    active_batch_size = max(1, min(int(batch_size), 500))
    page_token: str | None = None
    record_ids: list[str] = []
    while True:
        response = active_client.list_bitable_records(
            app_token=app_token,
            table_id=table_id,
            page_size=active_batch_size,
            page_token=page_token,
        )
        items = list(response.get("items") or response.get("data", {}).get("items") or [])
        for item in items:
            if not isinstance(item, dict):
                continue
            record_id = item.get("record_id")
            if record_id is not None:
                record_ids.append(str(record_id))
        has_more = bool(response.get("has_more") or response.get("data", {}).get("has_more"))
        if not has_more:
            break
        next_page_token = response.get("page_token") or response.get("data", {}).get("page_token")
        page_token = str(next_page_token) if next_page_token is not None else None
        if not page_token:
            break
    deleted_count = 0
    delete_batches = 0
    for start in range(0, len(record_ids), active_batch_size):
        batch = record_ids[start : start + active_batch_size]
        if not batch:
            continue
        active_client.batch_delete_bitable_records(
            app_token=app_token,
            table_id=table_id,
            record_ids=batch,
        )
        deleted_count += len(batch)
        delete_batches += 1
    return BitableClearResult(
        table_id=table_id,
        listed_count=len(record_ids),
        deleted_count=deleted_count,
        delete_batches=delete_batches,
    ).to_dict()


def backfill_technical_table(
    session: Session,
    *,
    client: LarkClient | None = None,
    assume_empty: bool = False,
) -> dict[str, Any]:
    from policy_insight.services.bitable_sync_service import _build_bitable_fields

    settings = get_settings()
    if not settings.lark_bitable_app_token or not settings.lark_bitable_table_id:
        return TechnicalBackfillResult(
            processed_count=0,
            created_count=0,
            updated_count=0,
        ).to_dict()
    active_client = client or LarkClient()
    stmt = (
        sa.select(PolicyEvent)
        .where(PolicyEvent.deleted_at.is_(None))
        .order_by(PolicyEvent.created_at.asc(), PolicyEvent.id.asc())
    )
    events = list(session.scalars(stmt).all())
    if assume_empty and events and hasattr(active_client, "batch_create_bitable_records"):
        records = [
            _build_bitable_fields(
                event,
                latest_notification=None,
                latest_approval=None,
            )
            for event in events
        ]
        for start in range(0, len(records), 500):
            batch = records[start : start + 500]
            active_client.batch_create_bitable_records(
                app_token=settings.lark_bitable_app_token,
                table_id=settings.lark_bitable_table_id,
                records=batch,
            )
        return TechnicalBackfillResult(
            processed_count=len(events),
            created_count=len(events),
            updated_count=0,
        ).to_dict()
    created_count = 0
    updated_count = 0
    for event in events:
        fields = _build_bitable_fields(
            event,
            latest_notification=None,
            latest_approval=None,
        )
        record_id = None
        if not assume_empty:
            record_id = _search_record_id(
                client=active_client,
                app_token=settings.lark_bitable_app_token,
                table_id=settings.lark_bitable_table_id,
                field_name="event_id",
                value=str(event.id),
            )
        if record_id:
            active_client.update_bitable_record(
                app_token=settings.lark_bitable_app_token,
                table_id=settings.lark_bitable_table_id,
                record_id=record_id,
                fields=fields,
            )
            updated_count += 1
        else:
            active_client.create_bitable_record(
                app_token=settings.lark_bitable_app_token,
                table_id=settings.lark_bitable_table_id,
                fields=fields,
            )
            created_count += 1
    return TechnicalBackfillResult(
        processed_count=len(events),
        created_count=created_count,
        updated_count=updated_count,
    ).to_dict()


def rebuild_bitable_tables(
    session: Session,
    *,
    client: LarkClient | None = None,
    clear_batch_size: int = 200,
) -> BitableRebuildResult:
    settings = get_settings()
    if not settings.lark_bitable_app_token:
        raise ValueError("Bitable app token is not configured")
    active_client = client or LarkClient()
    cleared = {
        "technical": BitableClearResult(
            **clear_bitable_table(
                app_token=settings.lark_bitable_app_token,
                table_id=settings.lark_bitable_table_id,
                client=active_client,
                batch_size=clear_batch_size,
            )
        ),
        "operator": BitableClearResult(
            **clear_bitable_table(
                app_token=settings.lark_bitable_app_token,
                table_id=settings.lark_bitable_operator_table_id,
                client=active_client,
                batch_size=clear_batch_size,
            )
        ),
        "strong_notification": BitableClearResult(
            **clear_bitable_table(
                app_token=settings.lark_bitable_app_token,
                table_id=settings.lark_bitable_strong_notification_table_id,
                client=active_client,
                batch_size=clear_batch_size,
            )
        ),
        "receipt_detail": BitableClearResult(
            **clear_bitable_table(
                app_token=settings.lark_bitable_app_token,
                table_id=settings.lark_bitable_receipt_detail_table_id,
                client=active_client,
                batch_size=clear_batch_size,
            )
        ),
        "timeline": BitableClearResult(
            **clear_bitable_table(
                app_token=settings.lark_bitable_app_token,
                table_id=settings.lark_bitable_timeline_table_id,
                client=active_client,
                batch_size=clear_batch_size,
            )
        ),
    }
    technical = TechnicalBackfillResult(
        **backfill_technical_table(
            session,
            client=active_client,
            assume_empty=True,
        )
    )
    multitable = backfill_multitable_sync(
        session,
        client=active_client,
        assume_empty=True,
    )
    return BitableRebuildResult(
        cleared=cleared,
        technical=technical,
        multitable=multitable,
    )


def sync_operator_event_record(
    session: Session,
    *,
    event: PolicyEvent,
    client: LarkClient | None = None,
    assume_empty: bool = False,
) -> dict[str, Any]:
    settings = get_settings()
    if not settings.lark_bitable_app_token or not settings.lark_bitable_operator_table_id:
        return {"operation": "skipped", "status_code": None}
    active_client = client or LarkClient()
    names = _operator_field_names(settings)
    fields = build_operator_record(event, session=session)
    if assume_empty and hasattr(active_client, "batch_create_bitable_records"):
        active_client.batch_create_bitable_records(
            app_token=settings.lark_bitable_app_token,
            table_id=settings.lark_bitable_operator_table_id,
            records=[fields],
        )
        return {"operation": "create", "status_code": 200}
    record_id = None
    if not assume_empty:
        record_id = _search_record_id(
            client=active_client,
            app_token=settings.lark_bitable_app_token,
            table_id=settings.lark_bitable_operator_table_id,
            field_name=names["event_id"],
            value=str(event.id),
        )
    if record_id:
        response = active_client.update_bitable_record(
            app_token=settings.lark_bitable_app_token,
            table_id=settings.lark_bitable_operator_table_id,
            record_id=record_id,
            fields=fields,
        )
        return {"operation": "update", "status_code": response.get("status_code")}
    response = active_client.create_bitable_record(
        app_token=settings.lark_bitable_app_token,
        table_id=settings.lark_bitable_operator_table_id,
        fields=fields,
    )
    return {"operation": "create", "status_code": response.get("status_code")}


def sync_strong_notification_board_record(
    session: Session,
    *,
    event: PolicyEvent,
    client: LarkClient | None = None,
    assume_empty: bool = False,
) -> dict[str, Any]:
    settings = get_settings()
    table_id = getattr(settings, "lark_bitable_strong_notification_table_id", None)
    if not settings.lark_bitable_app_token or not table_id:
        return {"operation": "skipped", "status_code": None}
    active_client = client or LarkClient()
    names = _strong_notification_field_names(settings)
    try:
        from policy_insight.services.notification_service import (
            get_latest_notification_for_event,
            notification_receipt_summary_payload,
        )

        latest_notification = get_latest_notification_for_event(session, event.id)
        receipt_summary = (
            notification_receipt_summary_payload(session, latest_notification)
            if latest_notification is not None
            else {}
        )
    except Exception:
        latest_notification = None
        receipt_summary = {}
    fields = build_strong_notification_board_record(
        event,
        latest_notification=latest_notification,
        receipt_summary=receipt_summary,
    )
    if fields is None:
        return {"operation": "skipped", "status_code": None}
    if assume_empty and hasattr(active_client, "batch_create_bitable_records"):
        active_client.batch_create_bitable_records(
            app_token=settings.lark_bitable_app_token,
            table_id=table_id,
            records=[fields],
        )
        return {"operation": "create", "status_code": 200}
    record_id = None
    if not assume_empty:
        record_id = _search_record_id(
            client=active_client,
            app_token=settings.lark_bitable_app_token,
            table_id=table_id,
            field_name=names["event_id"],
            value=str(event.id),
        )
    if record_id:
        response = active_client.update_bitable_record(
            app_token=settings.lark_bitable_app_token,
            table_id=table_id,
            record_id=record_id,
            fields=fields,
        )
        return {"operation": "update", "status_code": response.get("status_code")}
    response = active_client.create_bitable_record(
        app_token=settings.lark_bitable_app_token,
        table_id=table_id,
        fields=fields,
    )
    return {"operation": "create", "status_code": response.get("status_code")}


def sync_timeline_event_records(
    session: Session,
    *,
    event_id: UUID,
    client: LarkClient | None = None,
    assume_empty: bool = False,
) -> dict[str, int]:
    settings = get_settings()
    if not settings.lark_bitable_app_token or not settings.lark_bitable_timeline_table_id:
        return {"processed": 0, "created": 0, "updated": 0}
    active_client = client or LarkClient()
    names = _timeline_field_names(settings)
    graph = get_event_progress_graph(session, event_id).model_dump(mode="json")
    records = build_timeline_records(graph)
    if assume_empty and records and hasattr(active_client, "batch_create_bitable_records"):
        for start in range(0, len(records), 500):
            batch = records[start : start + 500]
            active_client.batch_create_bitable_records(
                app_token=settings.lark_bitable_app_token,
                table_id=settings.lark_bitable_timeline_table_id,
                records=batch,
            )
        return {"processed": len(records), "created": len(records), "updated": 0}
    created = 0
    updated = 0
    for fields in records:
        record_id = None
        if not assume_empty:
            timeline_key = str(fields[names["timeline_key"]])
            record_id = _search_record_id(
                client=active_client,
                app_token=settings.lark_bitable_app_token,
                table_id=settings.lark_bitable_timeline_table_id,
                field_name=names["timeline_key"],
                value=timeline_key,
            )
        if record_id:
            active_client.update_bitable_record(
                app_token=settings.lark_bitable_app_token,
                table_id=settings.lark_bitable_timeline_table_id,
                record_id=record_id,
                fields=fields,
            )
            updated += 1
        else:
            active_client.create_bitable_record(
                app_token=settings.lark_bitable_app_token,
                table_id=settings.lark_bitable_timeline_table_id,
                fields=fields,
            )
            created += 1
    return {"processed": len(records), "created": created, "updated": updated}


def _event_notification_receipts(session: Session, event_id: UUID) -> list[NotificationReceipt]:
    rows = session.scalars(
        sa.select(NotificationReceipt)
        .where(NotificationReceipt.event_id == event_id)
        .order_by(NotificationReceipt.created_at.asc(), NotificationReceipt.updated_at.asc())
    )
    return list(rows.all())


def sync_receipt_detail_records(
    session: Session,
    *,
    event: PolicyEvent,
    client: LarkClient | None = None,
    assume_empty: bool = False,
) -> dict[str, int]:
    settings = get_settings()
    table_id = getattr(settings, "lark_bitable_receipt_detail_table_id", None)
    if not settings.lark_bitable_app_token or not table_id:
        return {"processed": 0, "created": 0, "updated": 0}
    active_client = client or LarkClient()
    names = _receipt_detail_field_names(settings)
    receipts = _event_notification_receipts(session, event.id)
    if not receipts:
        return {"processed": 0, "created": 0, "updated": 0}

    notification_ids = {receipt.notification_id for receipt in receipts}
    notifications = {
        item.id: item
        for item in session.scalars(
            sa.select(Notification).where(Notification.id.in_(list(notification_ids)))
        ).all()
    }
    records = [
        build_receipt_detail_record(event, notification=notification, receipt=receipt)
        for receipt in receipts
        if (notification := notifications.get(receipt.notification_id)) is not None
    ]
    if assume_empty and records and hasattr(active_client, "batch_create_bitable_records"):
        for start in range(0, len(records), 500):
            batch = records[start : start + 500]
            active_client.batch_create_bitable_records(
                app_token=settings.lark_bitable_app_token,
                table_id=table_id,
                records=batch,
            )
        return {"processed": len(records), "created": len(records), "updated": 0}

    created = 0
    updated = 0
    for fields in records:
        record_id = None
        if not assume_empty:
            record_id = _search_record_id(
                client=active_client,
                app_token=settings.lark_bitable_app_token,
                table_id=table_id,
                field_name=names["receipt_id"],
                value=str(fields[names["receipt_id"]]),
            )
        if record_id:
            active_client.update_bitable_record(
                app_token=settings.lark_bitable_app_token,
                table_id=table_id,
                record_id=record_id,
                fields=fields,
            )
            updated += 1
        else:
            active_client.create_bitable_record(
                app_token=settings.lark_bitable_app_token,
                table_id=table_id,
                fields=fields,
            )
            created += 1
    return {"processed": len(records), "created": created, "updated": updated}


def sync_multitable_event(
    session: Session,
    *,
    event_id: UUID,
    client: LarkClient | None = None,
    assume_empty: bool = False,
) -> MultiTableSyncItem:
    active_client = client or LarkClient()
    event = session.get(PolicyEvent, event_id)
    if event is None or event.deleted_at is not None:
        raise ValueError(f"event not found: {event_id}")
    operator_result = sync_operator_event_record(
        session,
        event=event,
        client=active_client,
        assume_empty=assume_empty,
    )
    strong_notification_result = sync_strong_notification_board_record(
        session,
        event=event,
        client=active_client,
        assume_empty=assume_empty,
    )
    receipt_detail_result = sync_receipt_detail_records(
        session,
        event=event,
        client=active_client,
        assume_empty=assume_empty,
    )
    timeline_result = sync_timeline_event_records(
        session,
        event_id=event.id,
        client=active_client,
        assume_empty=assume_empty,
    )
    return MultiTableSyncItem(
        event_id=str(event.id),
        operator_operation=str(operator_result["operation"]),
        operator_status_code=operator_result.get("status_code"),
        strong_notification_operation=str(strong_notification_result["operation"]),
        strong_notification_status_code=strong_notification_result.get("status_code"),
        receipt_detail_processed=int(receipt_detail_result["processed"]),
        receipt_detail_created=int(receipt_detail_result["created"]),
        receipt_detail_updated=int(receipt_detail_result["updated"]),
        timeline_processed=int(timeline_result["processed"]),
        timeline_created=int(timeline_result["created"]),
        timeline_updated=int(timeline_result["updated"]),
    )


def backfill_multitable_sync(
    session: Session,
    *,
    limit: int | None = None,
    offset: int = 0,
    client: LarkClient | None = None,
    assume_empty: bool = False,
) -> MultiTableSyncResult:
    active_client = client or LarkClient()
    stmt = (
        sa.select(PolicyEvent)
        .where(PolicyEvent.deleted_at.is_(None))
        .order_by(PolicyEvent.created_at.asc(), PolicyEvent.id.asc())
    )
    if offset > 0:
        stmt = stmt.offset(offset)
    if limit is not None and limit > 0:
        stmt = stmt.limit(limit)
    events = list(session.scalars(stmt).all())
    items = [
        sync_multitable_event(
            session,
            event_id=event.id,
            client=active_client,
            assume_empty=assume_empty,
        )
        for event in events
    ]
    return MultiTableSyncResult(processed_count=len(items), items=items)


def reconcile_multitable_sync(
    session: Session,
    *,
    lookback_hours: int | None = None,
    limit: int | None = None,
    client: LarkClient | None = None,
) -> MultiTableSyncResult:
    settings = get_settings()
    active_client = client or LarkClient()
    active_limit = (
        limit
        if limit is not None
        else int(getattr(settings, "lark_bitable_multitable_reconcile_batch_size", 50))
    )
    active_lookback_hours = (
        lookback_hours
        if lookback_hours is not None
        else int(getattr(settings, "lark_bitable_multitable_reconcile_lookback_hours", 168))
    )
    cutoff = datetime.now(UTC) - timedelta(hours=max(active_lookback_hours, 0))
    stmt = (
        sa.select(PolicyEvent)
        .where(PolicyEvent.deleted_at.is_(None))
        .where(PolicyEvent.updated_at >= cutoff)
        .order_by(
            PolicyEvent.updated_at.desc(),
            PolicyEvent.created_at.desc(),
            PolicyEvent.id.desc(),
        )
    )
    if active_limit > 0:
        stmt = stmt.limit(active_limit)
    events = list(session.scalars(stmt).all())
    items = [
        sync_multitable_event(session, event_id=event.id, client=active_client)
        for event in events
    ]
    return MultiTableSyncResult(processed_count=len(items), items=items)
