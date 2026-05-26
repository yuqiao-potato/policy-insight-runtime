from __future__ import annotations

from importlib import import_module
from typing import Any

import sqlalchemy as sa

from policy_runtime.infrastructure.adapters.legacy_substrate import (
    get_policy_substrate_adapter,
)
from policy_runtime.infrastructure.bitable.projections import (
    build_country_timeline_record,
    build_management_summary_record,
    build_operator_event_board_record,
    build_operator_followup_record,
    build_policy_archive_event_record,
    build_policy_archive_source_record,
    build_receipt_detail_record,
    build_strong_notification_board_record,
    build_technical_sync_record,
    build_timeline_record,
)
from policy_runtime.infrastructure.db.models.notifications import NotificationReceiptStateModel
from policy_runtime.infrastructure.db.session import SessionLocal
from policy_runtime.infrastructure.bitable.service import build_runtime_bitable_service

FINAL_TABLE_KEYS = [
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


def _list_legacy_policy_events(limit: int = 50) -> list[dict[str, Any]]:
    adapter = get_policy_substrate_adapter()
    list_recent = getattr(adapter, "list_recent_policy_events_by_countries", None)
    if callable(list_recent):
        rows = list_recent(country_codes=[], limit=limit)
        return [dict(row) for row in rows]
    return []


def _normalize_datetime(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            return value.replace("Z", "+00:00")
        except Exception:
            return value
    return value


def _normalize_legacy_event(event: dict[str, Any], *, review_status: str | None = None) -> dict[str, Any]:
    event_id = str(event.get("event_id") or "").strip()
    event_title = str(
        event.get("event_title") or event.get("title") or event.get("article_title") or event_id
    ).strip()
    updated_at = event.get("updated_at") or event.get("published_at")
    normalized = {
        "event_id": event_id,
        "event_title": event_title,
        "country": event.get("country") or "",
        "policy_type": event.get("policy_type") or "",
        "impact_rating": event.get("impact_rating") or "",
        "date": _normalize_datetime(event.get("date") or event.get("published_at")),
        "issuing_body": event.get("issuing_body") or event.get("source_name") or "",
        "summary": event.get("summary") or "",
        "business_insight": event.get("business_insight") or "",
        "source_name": event.get("source_name") or "",
        "source_url": event.get("source_url") or "",
        "source_tier": event.get("source_tier") or "",
        "source_kind": event.get("source_kind") or "",
        "institution_role": event.get("institution_role") or "",
        "source_semantic_class": event.get("source_semantic_class") or "",
        "article_id": event.get("article_id") or event.get("event_id") or "",
        "article_title": event.get("article_title") or event.get("title") or "",
        "article_summary": event.get("article_summary") or event.get("summary") or "",
        "published_at": _normalize_datetime(event.get("published_at")),
        "collected_at": _normalize_datetime(event.get("collected_at")),
        "relevance_label": event.get("relevance_label") or event.get("source_semantic_class") or "",
        "confidence": event.get("confidence") or event.get("confidence_score") or event.get("source_tier") or "",
        "next_watch": event.get("next_watch") or "",
        "owner": event.get("owner") or "",
        "next_action": event.get("next_action") or event.get("business_insight") or "",
        "source_count": event.get("source_count") or 1,
        "receipt_status": event.get("receipt_status") or "",
        "review_status": review_status or event.get("review_status") or "pending",
        "updated_at": _normalize_datetime(updated_at),
        "current_state": event.get("current_state") or "collected",
        "validation_status": event.get("validation_status") or "legacy_loaded",
        "notification_status": event.get("notification_status") or "pending",
        "receipt_received_count": event.get("receipt_received_count") or 0,
        "receipt_pending_count": event.get("receipt_pending_count") or 0,
    }
    return normalized


def _load_legacy_notification_services() -> tuple[Any, Any]:
    notification_service = import_module("policy_insight.services.notification_service")
    event_service = import_module("policy_insight.services.event_service")
    return notification_service, event_service


def _notification_attr(notification: Any, key: str) -> Any:
    if isinstance(notification, dict):
        return notification.get(key)
    return getattr(notification, key, None)


def _list_notification_receipts(session: Any, notification_id: str) -> list[dict[str, Any]]:
    if not notification_id:
        return []
    stmt = (
        sa.select(NotificationReceiptStateModel)
        .where(NotificationReceiptStateModel.notification_id == notification_id)
        .order_by(
            NotificationReceiptStateModel.created_at.asc(),
            NotificationReceiptStateModel.updated_at.asc(),
        )
    )
    rows = session.scalars(stmt).all()
    return [
        {
            "id": row.id,
            "receipt_id": row.id,
            "notification_id": row.notification_id,
            "user_id": row.user_id,
            "receive_id_type": row.receive_id_type,
            "state": row.state,
            "message_id": row.message_id,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
            "receipt_at": row.receipt_at,
            "last_reminded_at": row.last_reminded_at,
            "remind_count": row.remind_count,
        }
        for row in rows
    ]


def _list_legacy_notification_receipts(session: Any, notification_id: str) -> list[dict[str, Any]]:
    if not notification_id:
        return []
    try:
        ops_module = import_module("policy_insight.models.ops")
    except Exception:
        return []
    notification_receipt_model = getattr(ops_module, "NotificationReceipt", None)
    if notification_receipt_model is None:
        return []
    stmt = (
        sa.select(notification_receipt_model)
        .where(notification_receipt_model.notification_id == notification_id)
        .order_by(
            notification_receipt_model.created_at.asc(),
            notification_receipt_model.updated_at.asc(),
        )
    )
    rows = session.scalars(stmt).all()
    return [
        {
            "id": row.id,
            "receipt_id": row.id,
            "notification_id": row.notification_id,
            "user_id": getattr(row, "target_id", None),
            "receive_id_type": getattr(row, "target_type", None),
            "state": getattr(row, "status", None),
            "message_id": getattr(row, "message_id", None),
            "created_at": getattr(row, "created_at", None),
            "updated_at": getattr(row, "updated_at", None),
            "delivered_at": getattr(row, "delivered_at", None),
            "receipt_at": getattr(row, "received_at", None),
            "last_reminded_at": None,
            "remind_count": 0,
        }
        for row in rows
    ]


def _list_notification_receipts_with_fallback(session: Any, notification_id: str) -> list[dict[str, Any]]:
    runtime_rows = _list_notification_receipts(session, notification_id)
    if runtime_rows:
        return runtime_rows
    return _list_legacy_notification_receipts(session, notification_id)


def _latest_review_status(session: Any, event_id: str) -> str:
    return "pending"


def _apply_notification_summary(
    event: dict[str, Any],
    *,
    notification: dict[str, Any] | None,
    receipt_summary: dict[str, Any],
) -> dict[str, Any]:
    if notification is None:
        return event
    next_event = dict(event)
    next_event["notification_status"] = "sent"
    total_targets = int(receipt_summary.get("total_targets") or 0)
    received_count = int(receipt_summary.get("received_count") or 0)
    pending_count = int(receipt_summary.get("pending_count") or max(total_targets - received_count, 0))
    next_event["receipt_received_count"] = received_count
    next_event["receipt_pending_count"] = pending_count
    if total_targets > 0:
        next_event["receipt_status"] = "已签收" if bool(receipt_summary.get("fully_received")) else "待签收"
    next_event["updated_at"] = (
        _notification_attr(notification, "updated_at")
        or next_event.get("updated_at")
    )
    return next_event


def _collect_event_projection_bundle(
    session: Any,
    event: dict[str, Any],
    *,
    notification_service: Any,
    event_service: Any,
) -> dict[str, list[dict[str, Any]]]:
    normalized_event = _normalize_legacy_event(
        event,
        review_status=_latest_review_status(session, str(event.get("event_id") or "")),
    )
    latest_notification = notification_service.get_latest_notification_for_event(
        session,
        normalized_event["event_id"],
    )
    receipt_summary = (
        notification_service.notification_receipt_summary_payload(session, latest_notification)
        if latest_notification is not None
        else {}
    )
    notification_payload = (
        {
            "notification_id": _notification_attr(latest_notification, "notification_id")
            or _notification_attr(latest_notification, "id"),
            "notification_type": _notification_attr(latest_notification, "notification_type"),
            "sent_at": _notification_attr(latest_notification, "sent_at"),
            "updated_at": _notification_attr(latest_notification, "updated_at"),
            "confirmed_at": receipt_summary.get("confirmed_at")
            or _notification_attr(latest_notification, "confirmed_at"),
            "remind_count": receipt_summary.get("reminder_count", 0),
            "last_reminded_at": _notification_attr(latest_notification, "last_reminded_at"),
        }
        if latest_notification is not None
        else None
    )
    receipts = (
        _list_notification_receipts_with_fallback(
            session,
            str(notification_payload.get("notification_id") or ""),
        )
        if notification_payload is not None
        else []
    )
    normalized_event = _apply_notification_summary(
        normalized_event,
        notification=notification_payload,
        receipt_summary=receipt_summary,
    )
    rows = {table_key: [] for table_key in FINAL_TABLE_KEYS}
    rows["technical_sync"].append(build_technical_sync_record(normalized_event))
    rows["event_board"].append(build_operator_event_board_record(normalized_event))
    rows["policy_archive_events"].append(build_policy_archive_event_record(normalized_event))
    rows["policy_archive_sources"].append(build_policy_archive_source_record(normalized_event))
    rows["country_timeline"].append(build_country_timeline_record(normalized_event))
    rows["management_summary"].append(build_management_summary_record(normalized_event))
    rows["operator_followup"].append(build_operator_followup_record(normalized_event))

    if notification_payload is not None:
        board_record = build_strong_notification_board_record(
            normalized_event,
            notification_payload,
            receipts,
            receipt_summary=receipt_summary,
        )
        if board_record is not None:
            rows["important_notification_board"].append(board_record)
        for receipt in receipts:
            rows["receipt_detail"].append(
                build_receipt_detail_record(normalized_event, notification_payload, receipt)
            )

    graph = event_service.get_event_progress_graph(session, normalized_event["event_id"])
    graph_payload = graph.model_dump(mode="json") if hasattr(graph, "model_dump") else dict(graph)
    for item in list(graph_payload.get("timeline") or []):
        timeline_item = {
            "timeline_key": item.get("id"),
            "event_id": normalized_event["event_id"],
            "stage": item.get("item_type"),
            "status": item.get("status"),
            "detail": item.get("detail") or item.get("title"),
            "updated_at": item.get("occurred_at"),
        }
        rows["event_timeline"].append(build_timeline_record(timeline_item))

    return rows


def collect_runtime_bitable_projection_rows() -> dict[str, list[dict[str, Any]]]:
    rows_by_table = {table_key: [] for table_key in FINAL_TABLE_KEYS}
    events = _list_legacy_policy_events(limit=50)
    if not events:
        return rows_by_table

    notification_service, event_service = _load_legacy_notification_services()
    with SessionLocal() as session:
        for event in events:
            bundle = _collect_event_projection_bundle(
                session,
                event,
                notification_service=notification_service,
                event_service=event_service,
            )
            for table_key in FINAL_TABLE_KEYS:
                rows_by_table[table_key].extend(bundle.get(table_key) or [])
    return rows_by_table


def rebuild_runtime_bitable_workspace(clear_first: bool = True) -> dict[str, Any]:
    service = build_runtime_bitable_service()
    rows_by_table = collect_runtime_bitable_projection_rows()
    tables: dict[str, dict[str, Any]] = {}
    clears: dict[str, dict[str, Any]] = {}

    for table_key in FINAL_TABLE_KEYS:
        if clear_first:
            clears[table_key] = service.clear_table_records(table_key)
        tables[table_key] = service.sync_table(
            table_key,
            records=list(rows_by_table.get(table_key) or []),
            assume_empty=clear_first,
        )

    result: dict[str, Any] = {
        "ok": True,
        "clear_first": clear_first,
        "tables": tables,
    }
    if clear_first:
        result["clears"] = clears
    return result
