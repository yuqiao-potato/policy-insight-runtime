from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, synonym

from policy_runtime.infrastructure.db.base import Base


class NotificationSendModel(Base):
    __tablename__ = "notification_sends"
    __table_args__ = {"schema": "policy_insight"}

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    notification_id: Mapped[str] = mapped_column(String(36), nullable=False)
    notification_key: Mapped[str] = mapped_column(Text, nullable=False)
    notification_type: Mapped[str] = mapped_column(Text, nullable=False, default="manual")
    requires_receipt: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    importance_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    title: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    body_payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    group_receive_id: Mapped[str] = mapped_column(Text, nullable=False)
    group_receive_id_type: Mapped[str] = mapped_column(Text, nullable=False, default="chat_id")
    group_message_id: Mapped[str | None] = mapped_column(Text)
    delivery_status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    receipt_status: Mapped[str] = mapped_column(Text, nullable=False, default="not_required")
    trace_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_kind: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_ref: Mapped[str] = mapped_column(Text, nullable=False, default="")
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    group_chat_id = synonym("group_receive_id")
    status = synonym("delivery_status")


class NotificationReceiptStateModel(Base):
    __tablename__ = "notification_receipt_states"
    __table_args__ = {"schema": "policy_insight"}

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    notification_send_id: Mapped[str] = mapped_column(String(36), nullable=False)
    notification_id: Mapped[str] = mapped_column(String(36), nullable=False)
    notification_key: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    receive_id_type: Mapped[str] = mapped_column(Text, nullable=False, default="open_id")
    message_id: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    receipt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    remind_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
