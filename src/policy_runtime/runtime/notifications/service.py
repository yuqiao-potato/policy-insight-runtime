from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.infrastructure.db.models.notifications import (
    NotificationReceiptStateModel,
    NotificationSendModel,
)
from policy_runtime.infrastructure.db.session import SessionLocal
from policy_runtime.infrastructure.lark.client import LarkClient
from policy_runtime.runtime.notifications.cards import build_notification_card


@dataclass(slots=True)
class NotificationRecipient:
    user_id: str
    receive_id_type: str = "user_id"
    user_name: str = ""

    @property
    def user_open_id(self) -> str:
        return self.user_id


@dataclass(slots=True)
class NotificationRequest:
    notification_key: str
    title: str
    body: str
    group_chat_id: str
    recipients: list[NotificationRecipient]
    source_ref: str = ""


@dataclass(slots=True)
class NotificationReceiptResult:
    user_id: str
    message_id: str
    receive_id_type: str
    state: str = "pending"

    @property
    def user_open_id(self) -> str:
        return self.user_id


@dataclass(slots=True)
class NotificationSendResult:
    notification_id: str
    group_message_id: str
    receipts: list[NotificationReceiptResult]


class NotificationService:
    def __init__(self, *, session_factory=SessionLocal, lark_client: LarkClient | None = None) -> None:
        self._session_factory = session_factory
        self._lark_client = lark_client or LarkClient()
        self._settings = RuntimeSettings.from_env()

    @staticmethod
    def classify_target(target_id: str) -> tuple[str, str]:
        normalized = str(target_id or "").strip()
        return ("chat_id", "group") if normalized.startswith("oc_") else ("open_id", "dm")

    def _is_important(self, notification_key: str) -> tuple[bool, str]:
        if notification_key in {"breaking-news", "breaking-news-alert"}:
            return True, f"matched:{notification_key}"
        keys = {
            key.strip()
            for key in self._settings.notification_important_notification_keys
            if key.strip()
        }
        if notification_key in keys:
            return True, f"matched:{notification_key}"
        return False, ""

    def send_notification(self, request: NotificationRequest) -> NotificationSendResult:
        notification_id = str(uuid4())
        now = datetime.now(UTC)
        important, importance_reason = self._is_important(request.notification_key)
        group_receive_id_type, _ = self.classify_target(request.group_chat_id)
        with self._session_factory() as session:
            send_row = NotificationSendModel(
                notification_id=notification_id,
                notification_key=request.notification_key,
                notification_type="manual",
                requires_receipt=important,
                importance_reason=importance_reason,
                title=request.title,
                body=request.body,
                body_payload_json="{}",
                group_receive_id=request.group_chat_id,
                group_receive_id_type=group_receive_id_type,
                delivery_status="pending",
                receipt_status="pending" if important and request.recipients else "not_required",
                trace_id="",
                source_kind="api",
                source_ref=str(request.source_ref or "").strip(),
                last_error="",
                created_at=now,
                updated_at=now,
            )
            session.add(send_row)
            session.flush()

            try:
                group_response = self._lark_client.send_card(
                    request.group_chat_id,
                    build_notification_card(
                        title=request.title,
                        body=request.body,
                        include_action=False,
                        notification_id=notification_id,
                        notification_key=request.notification_key,
                    ),
                    receive_id_type=group_receive_id_type,
                )
                send_row.group_message_id = str(group_response.get("message_id") or "")
                send_row.delivery_status = "sent"
                send_row.sent_at = datetime.now(UTC)

                receipt_results: list[NotificationReceiptResult] = []
                if important:
                    for recipient in request.recipients:
                        receipt_row = NotificationReceiptStateModel(
                            notification_send_id=send_row.id,
                            notification_id=notification_id,
                            notification_key=request.notification_key,
                            user_id=recipient.user_id,
                            user_name=recipient.user_name,
                            receive_id_type=recipient.receive_id_type,
                            message_id="",
                            state="pending",
                            receipt_at=None,
                            remind_count=0,
                            last_reminded_at=None,
                            last_error="",
                            created_at=now,
                            updated_at=now,
                        )
                        session.add(receipt_row)
                        session.flush()
                        response = self._lark_client.send_card(
                            recipient.user_id,
                            build_notification_card(
                                title=request.title,
                                body=request.body,
                                include_action=True,
                                notification_id=notification_id,
                                notification_key=request.notification_key,
                                user_open_id=recipient.user_id,
                            ),
                            receive_id_type=recipient.receive_id_type,
                        )
                        receipt_row.message_id = str(response.get("message_id") or "")
                        receipt_row.updated_at = datetime.now(UTC)
                        receipt_results.append(
                            NotificationReceiptResult(
                                user_id=recipient.user_id,
                                message_id=receipt_row.message_id or "",
                                receive_id_type=recipient.receive_id_type,
                            )
                        )

                session.commit()
                return NotificationSendResult(
                    notification_id=notification_id,
                    group_message_id=send_row.group_message_id or "",
                    receipts=receipt_results,
                )
            except Exception as exc:
                send_row.delivery_status = "partial_failure" if send_row.group_message_id else "send_failed"
                send_row.last_error = _format_notification_error(exc)
                if important:
                    for receipt_row in session.query(NotificationReceiptStateModel).filter(
                        NotificationReceiptStateModel.notification_send_id == send_row.id
                    ):
                        if receipt_row.message_id:
                            continue
                        receipt_row.state = "send_failed"
                        receipt_row.last_error = send_row.last_error
                        receipt_row.updated_at = datetime.now(UTC)
                session.commit()
                raise


def build_notification_service() -> NotificationService:
    return NotificationService()


def _format_notification_error(exc: Exception) -> str:
    message = str(exc).strip()
    exc_type = type(exc).__name__
    return f"{exc_type}: {message}" if message else exc_type
