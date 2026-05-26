from __future__ import annotations

from typing import Any
from datetime import UTC, datetime

from sqlalchemy import select

from policy_runtime.infrastructure.db.models.notifications import (
    NotificationReceiptStateModel,
    NotificationSendModel,
)
from policy_runtime.infrastructure.db.session import SessionLocal


LARK_CARD_RECEIPT_ACTION = "policy_insight_notification_receipt"


def reconcile_notification_send_receipt_state(
    session,
    send_row: NotificationSendModel,
    current_time: datetime,
) -> str:
    receipt_rows = session.execute(
        select(NotificationReceiptStateModel).where(
            NotificationReceiptStateModel.notification_send_id == send_row.id
        )
    ).scalars().all()

    if not receipt_rows:
        send_row.receipt_status = "not_required"
    elif all(row.state == "received" for row in receipt_rows):
        send_row.receipt_status = "acknowledged"
        send_row.acknowledged_at = send_row.acknowledged_at or current_time
    elif any(row.state in {"expired", "send_failed"} for row in receipt_rows):
        send_row.receipt_status = "partial_failure"
    elif any(row.state in {"received", "reminded"} for row in receipt_rows):
        send_row.receipt_status = "in_progress"
    else:
        send_row.receipt_status = "pending"

    if send_row.receipt_status == "acknowledged":
        send_row.status = "acknowledged"
    elif send_row.receipt_status == "partial_failure":
        if send_row.group_message_id:
            send_row.status = "partial_failure"
    elif send_row.group_message_id:
        send_row.status = "sent"

    send_row.updated_at = current_time
    return send_row.receipt_status


def _extract_event_type(payload: dict[str, Any]) -> str:
    header = payload.get("header")
    if isinstance(header, dict) and header.get("event_type") is not None:
        return str(header.get("event_type"))
    event = payload.get("event")
    if isinstance(event, dict) and event.get("type") is not None:
        return str(event.get("type"))
    return str(payload.get("type") or "")


def _card_action_value(payload: dict[str, Any]) -> dict[str, Any]:
    event = payload.get("event")
    if isinstance(event, dict):
        action = event.get("action")
        if isinstance(action, dict) and isinstance(action.get("value"), dict):
            return dict(action["value"])
    action = payload.get("action")
    if isinstance(action, dict) and isinstance(action.get("value"), dict):
        return dict(action["value"])
    return {}


def is_lark_notification_receipt_action(payload: dict[str, Any]) -> bool:
    event_type = _extract_event_type(payload)
    if event_type and event_type not in {"card.action.trigger", "card_callback"}:
        return False
    return _card_action_value(payload).get("action") == LARK_CARD_RECEIPT_ACTION


def apply_lark_notification_receipt_action(payload: dict[str, Any]) -> dict[str, Any]:
    if not is_lark_notification_receipt_action(payload):
        return {"status": "ignored"}
    action_value = _card_action_value(payload)
    notification_id = str(action_value.get("notification_id") or "").strip()
    user_open_id = str(action_value.get("user_open_id") or "").strip()
    if not notification_id:
        return {"status": "ignored"}
    if not user_open_id:
        return {
            "status": "receipt_recorded",
            "result_card": _result_card(),
        }

    with SessionLocal() as session:
        receipt = session.scalar(
            select(NotificationReceiptStateModel).where(
                NotificationReceiptStateModel.notification_id == notification_id,
                NotificationReceiptStateModel.user_id == user_open_id,
            )
        )
        if receipt is None:
            return {
                "status": "receipt_recorded",
                "result_card": _result_card(),
            }
        if receipt.state == "received":
            return {
                "status": "receipt_already_recorded",
                "result_card": _result_card(),
            }

        current_time = datetime.now(UTC)
        receipt.state = "received"
        receipt.receipt_at = current_time
        receipt.updated_at = current_time
        notification_send_id = receipt.notification_send_id
        session.add(receipt)
        session.flush()
        send_row = session.scalar(
            select(NotificationSendModel).where(
                NotificationSendModel.id == notification_send_id
            )
        )
        if send_row is not None:
            reconcile_notification_send_receipt_state(session, send_row, current_time)
            session.add(send_row)
        session.commit()

    return {
        "status": "receipt_recorded",
        "result_card": _result_card(),
    }


def _result_card() -> dict[str, Any]:
    return {
        "config": {"wide_screen_mode": True, "enable_forward": True},
        "header": {
            "title": {"tag": "plain_text", "content": "政策通知已确认接收"},
            "template": "green",
        },
        "elements": [
            {"tag": "markdown", "content": "已确认收到该条政策通知"}
        ],
    }


def build_lark_notification_receipt_action_response(
    outcome: dict[str, Any],
) -> dict[str, Any]:
    result_card = outcome.get("result_card")
    response: dict[str, Any] = {}
    if isinstance(result_card, dict):
        response["card"] = {"type": "raw", "data": result_card}
    status_value = str(outcome.get("status") or "")
    if status_value == "receipt_recorded":
        response["toast"] = {"type": "success", "content": "已确认收到该条政策通知"}
        return response
    if status_value == "receipt_already_recorded":
        response["toast"] = {"type": "warning", "content": "你已经确认过这条政策通知"}
        return response
    response["toast"] = {"type": "warning", "content": "未处理该卡片操作"}
    return response
