from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, or_, select

from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.infrastructure.db.models.notifications import (
    NotificationReceiptStateModel,
    NotificationSendModel,
)
from policy_runtime.infrastructure.db.session import SessionLocal
from policy_runtime.infrastructure.lark.client import LarkClient
from policy_runtime.runtime.notifications.cards import build_notification_card
from policy_runtime.runtime.notifications.receipt import reconcile_notification_send_receipt_state


def _receipt_ttl_deadline(settings: RuntimeSettings, now: datetime) -> datetime:
    return now - timedelta(hours=settings.notification_receipt_ttl_hours)


def _remind_deadline(settings: RuntimeSettings, now: datetime) -> datetime:
    return now - timedelta(hours=settings.notification_receipt_remind_interval_hours)


def remind_runtime_notifications(
    *,
    session_factory=SessionLocal,
    settings: RuntimeSettings | None = None,
    lark_client: LarkClient | None = None,
    now: datetime | None = None,
) -> dict[str, object]:
    resolved_settings = settings or RuntimeSettings.from_env()
    client = lark_client or LarkClient(settings=resolved_settings)
    current_time = now or datetime.now(UTC)
    remind_after = _remind_deadline(resolved_settings, current_time)
    expires_after = _receipt_ttl_deadline(resolved_settings, current_time)
    reminded = 0
    failed = 0

    with session_factory() as session:
        rows = session.execute(
            select(NotificationReceiptStateModel, NotificationSendModel).join(
                NotificationSendModel,
                NotificationSendModel.id == NotificationReceiptStateModel.notification_send_id,
            ).where(
                NotificationSendModel.requires_receipt.is_(True),
                NotificationReceiptStateModel.state.in_(["pending", "reminded"]),
                NotificationReceiptStateModel.receipt_at.is_(None),
                NotificationReceiptStateModel.created_at > expires_after,
                or_(
                    and_(
                        NotificationReceiptStateModel.last_reminded_at.is_(None),
                        NotificationReceiptStateModel.created_at <= remind_after,
                    ),
                    NotificationReceiptStateModel.last_reminded_at <= remind_after,
                ),
            )
        ).all()
        touched_send_ids: set[str] = set()
        for receipt_row, send_row in rows:
            touched_send_ids.add(send_row.id)
            try:
                response = client.send_card(
                    receipt_row.user_id,
                    build_notification_card(
                        title=send_row.title,
                        body=send_row.body,
                        include_action=True,
                        notification_id=send_row.notification_id,
                        notification_key=send_row.notification_key,
                        user_open_id=receipt_row.user_id,
                        reminder_intro="请确认收到这条重要政策通知。该消息为自动提醒。",
                    ),
                    receive_id_type=receipt_row.receive_id_type,
                )
                receipt_row.message_id = str(response.get("message_id") or receipt_row.message_id or "")
                receipt_row.state = "reminded"
                receipt_row.remind_count += 1
                receipt_row.last_reminded_at = current_time
                receipt_row.last_error = ""
                reminded += 1
            except Exception as exc:
                receipt_row.last_error = str(exc) or "notification reminder failed"
                failed += 1
            receipt_row.updated_at = current_time

        if touched_send_ids:
            for send_row in session.execute(
                select(NotificationSendModel).where(
                    NotificationSendModel.id.in_(sorted(touched_send_ids))
                )
            ).scalars():
                reconcile_notification_send_receipt_state(session, send_row, current_time)
        session.commit()

    result: dict[str, object] = {"ok": True, "reminded": reminded}
    if failed:
        result["failed"] = failed
    return result


def expire_runtime_notifications(
    *,
    session_factory=SessionLocal,
    settings: RuntimeSettings | None = None,
    now: datetime | None = None,
) -> dict[str, object]:
    resolved_settings = settings or RuntimeSettings.from_env()
    current_time = now or datetime.now(UTC)
    expired_before = _receipt_ttl_deadline(resolved_settings, current_time)
    expired = 0

    with session_factory() as session:
        rows = session.execute(
            select(NotificationReceiptStateModel).join(
                NotificationSendModel,
                NotificationSendModel.id == NotificationReceiptStateModel.notification_send_id,
            ).where(
                NotificationSendModel.requires_receipt.is_(True),
                NotificationReceiptStateModel.state.in_(["pending", "reminded"]),
                NotificationReceiptStateModel.receipt_at.is_(None),
                NotificationReceiptStateModel.created_at <= expired_before,
            )
        ).scalars().all()
        for row in rows:
            row.state = "expired"
            row.last_error = "ttl_expired"
            row.updated_at = current_time
            expired += 1

        for send_row in session.execute(
            select(NotificationSendModel).where(NotificationSendModel.requires_receipt.is_(True))
        ).scalars().all():
            reconcile_notification_send_receipt_state(session, send_row, current_time)
        session.commit()

    return {"ok": True, "expired": expired}
