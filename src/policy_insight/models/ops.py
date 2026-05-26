from __future__ import annotations

from datetime import date, datetime
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from policy_insight.db.base import SCHEMA_NAME, Base
from policy_insight.db.types import (
    approval_status_enum,
    entity_type_enum,
    feedback_type_enum,
    job_status_enum,
    llm_call_type_enum,
    model_tier_enum,
    notification_channel_enum,
    notification_type_enum,
    outbox_status_enum,
    receipt_status_enum,
    send_status_enum,
)


class StateTransition(Base):
    __tablename__ = "state_transitions"

    id: Mapped[int] = mapped_column(sa.BigInteger, primary_key=True, autoincrement=True)
    entity_type = mapped_column(entity_type_enum, nullable=False)
    entity_id: Mapped[UUID] = mapped_column(sa.UUID(as_uuid=True), nullable=False)
    from_state: Mapped[str | None] = mapped_column(sa.Text)
    to_state: Mapped[str] = mapped_column(sa.Text, nullable=False)
    triggered_by: Mapped[str] = mapped_column(sa.Text, nullable=False)
    reason: Mapped[str | None] = mapped_column(sa.Text)
    metadata_: Mapped[dict] = mapped_column(
        "metadata", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )


class UserFeedback(Base):
    __tablename__ = "user_feedback"

    id: Mapped[int] = mapped_column(sa.BigInteger, primary_key=True, autoincrement=True)
    event_id: Mapped[UUID] = mapped_column(
        sa.UUID(as_uuid=True), sa.ForeignKey(f"{SCHEMA_NAME}.policy_events.id"), nullable=False
    )
    feedback_type = mapped_column(feedback_type_enum, nullable=False)
    feedback_by: Mapped[str] = mapped_column(sa.Text, nullable=False)
    notes: Mapped[str | None] = mapped_column(sa.Text)
    feedback_source: Mapped[str] = mapped_column(
        sa.Text,
        nullable=False,
        server_default=sa.text("'user_feedback'"),
    )
    feedback_channel: Mapped[str | None] = mapped_column(sa.Text)
    feedback_priority: Mapped[str | None] = mapped_column(sa.Text)
    review_status: Mapped[str | None] = mapped_column(sa.Text)
    reviewed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    supersedes_ai: Mapped[bool] = mapped_column(
        sa.Boolean,
        nullable=False,
        server_default=sa.text("false"),
    )
    metadata_: Mapped[dict] = mapped_column(
        "metadata", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )


class ManualOperationAudit(Base):
    __tablename__ = "manual_operation_audit"

    id: Mapped[UUID] = mapped_column(sa.UUID(as_uuid=True), primary_key=True, default=uuid4)
    operation_type: Mapped[str] = mapped_column(sa.Text, nullable=False)
    resource_type: Mapped[str | None] = mapped_column(sa.Text)
    resource_id: Mapped[UUID | None] = mapped_column(sa.UUID(as_uuid=True))
    operator_id: Mapped[str] = mapped_column(sa.Text, nullable=False)
    auth_mode: Mapped[str] = mapped_column(
        sa.Text,
        nullable=False,
        server_default=sa.text("'open'"),
    )
    result_status: Mapped[str] = mapped_column(
        sa.Text,
        nullable=False,
        server_default=sa.text("'succeeded'"),
    )
    payload_snapshot: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")
    )
    result_summary: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[UUID] = mapped_column(sa.UUID(as_uuid=True), primary_key=True, default=uuid4)
    event_id: Mapped[UUID] = mapped_column(
        sa.UUID(as_uuid=True), sa.ForeignKey(f"{SCHEMA_NAME}.policy_events.id"), nullable=False
    )
    event_revision_no: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, server_default=sa.text("1")
    )
    notification_type = mapped_column(notification_type_enum, nullable=False)
    channel = mapped_column(notification_channel_enum, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(sa.Text, nullable=False, unique=True)
    lark_message_id: Mapped[str | None] = mapped_column(sa.Text)
    target_user_ids: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")
    )
    sent_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    send_status = mapped_column(
        send_status_enum,
        nullable=False,
        server_default=sa.text(f"'pending'::{SCHEMA_NAME}.send_status"),
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    confirmed_by: Mapped[str | None] = mapped_column(sa.Text)
    escalation_level: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, server_default=sa.text("0")
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )


class NotificationReceipt(Base):
    __tablename__ = "notification_receipts"
    __table_args__ = (
        sa.UniqueConstraint("notification_id", "target_id", name="uq_notification_receipts_target"),
    )

    id: Mapped[UUID] = mapped_column(sa.UUID(as_uuid=True), primary_key=True, default=uuid4)
    notification_id: Mapped[UUID] = mapped_column(
        sa.UUID(as_uuid=True),
        sa.ForeignKey(f"{SCHEMA_NAME}.notifications.id"),
        nullable=False,
    )
    event_id: Mapped[UUID] = mapped_column(
        sa.UUID(as_uuid=True),
        sa.ForeignKey(f"{SCHEMA_NAME}.policy_events.id"),
        nullable=False,
    )
    target_id: Mapped[str] = mapped_column(sa.Text, nullable=False)
    target_type: Mapped[str] = mapped_column(
        sa.Text, nullable=False, server_default=sa.text("'user_id'")
    )
    status = mapped_column(
        receipt_status_enum,
        nullable=False,
        server_default=sa.text(f"'pending'::{SCHEMA_NAME}.receipt_status"),
    )
    message_id: Mapped[str | None] = mapped_column(sa.Text)
    delivered_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    received_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    received_by: Mapped[str | None] = mapped_column(sa.Text)
    response_payload: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )


class LLMCallLog(Base):
    __tablename__ = "llm_call_log"

    id: Mapped[UUID] = mapped_column(sa.UUID(as_uuid=True), primary_key=True, default=uuid4)
    trace_id: Mapped[str | None] = mapped_column(sa.Text)
    call_type = mapped_column(llm_call_type_enum, nullable=False)
    model_name: Mapped[str] = mapped_column(sa.Text, nullable=False)
    model_tier = mapped_column(model_tier_enum, nullable=False)
    entity_type = mapped_column(entity_type_enum, nullable=True)
    entity_id: Mapped[UUID | None] = mapped_column(sa.UUID(as_uuid=True))
    prompt_version: Mapped[str] = mapped_column(sa.Text, nullable=False)
    input_tokens: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, server_default=sa.text("0")
    )
    output_tokens: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, server_default=sa.text("0")
    )
    latency_ms: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default=sa.text("0"))
    success: Mapped[bool] = mapped_column(sa.Boolean, nullable=False)
    error_message: Mapped[str | None] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )


class QAQueryLog(Base):
    __tablename__ = "qa_query_log"

    id: Mapped[UUID] = mapped_column(sa.UUID(as_uuid=True), primary_key=True, default=uuid4)
    query_text: Mapped[str] = mapped_column(sa.Text, nullable=False)
    countries: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")
    )
    provider: Mapped[str | None] = mapped_column(sa.Text)
    used_llm: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("false")
    )
    retrieval_mode: Mapped[str] = mapped_column(sa.Text, nullable=False)
    used_retrieval_fallback: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("false")
    )
    used_answer_fallback: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("false")
    )
    success: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("true")
    )
    citation_count: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, server_default=sa.text("0")
    )
    answer_length: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, server_default=sa.text("0")
    )
    latency_ms: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default=sa.text("0"))
    top_event_id: Mapped[UUID | None] = mapped_column(sa.UUID(as_uuid=True))
    error_message: Mapped[str | None] = mapped_column(sa.Text)
    details: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )


class ReportSnapshot(Base):
    __tablename__ = "report_snapshots"
    __table_args__ = (
        sa.UniqueConstraint(
            "report_type",
            "window_start",
            "window_end",
            name="uq_report_snapshots_type_window",
        ),
    )

    id: Mapped[UUID] = mapped_column(sa.UUID(as_uuid=True), primary_key=True, default=uuid4)
    report_type: Mapped[str] = mapped_column(sa.Text, nullable=False)
    window_start: Mapped[date] = mapped_column(sa.Date, nullable=False)
    window_end: Mapped[date] = mapped_column(sa.Date, nullable=False)
    title: Mapped[str] = mapped_column(sa.Text, nullable=False)
    headline: Mapped[str | None] = mapped_column(sa.Text)
    summary: Mapped[str | None] = mapped_column(sa.Text)
    payload: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")
    )
    generation_trigger: Mapped[str] = mapped_column(
        sa.Text,
        nullable=False,
        server_default=sa.text("'manual'"),
    )
    generated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )


class OutboxEvent(Base):
    __tablename__ = "outbox_events"

    id: Mapped[UUID] = mapped_column(sa.UUID(as_uuid=True), primary_key=True, default=uuid4)
    aggregate_type: Mapped[str] = mapped_column(sa.Text, nullable=False)
    aggregate_id: Mapped[UUID] = mapped_column(sa.UUID(as_uuid=True), nullable=False)
    event_name: Mapped[str] = mapped_column(sa.Text, nullable=False)
    payload: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")
    )
    idempotency_key: Mapped[str] = mapped_column(sa.Text, nullable=False, unique=True)
    status = mapped_column(
        outbox_status_enum,
        nullable=False,
        server_default=sa.text(f"'pending'::{SCHEMA_NAME}.outbox_status"),
    )
    attempt_count: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, server_default=sa.text("0")
    )
    available_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )
    delivered_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )


class SourceAlertDelivery(Base):
    __tablename__ = "source_alert_deliveries"

    id: Mapped[UUID] = mapped_column(sa.UUID(as_uuid=True), primary_key=True, default=uuid4)
    outbox_event_id: Mapped[UUID] = mapped_column(
        sa.UUID(as_uuid=True),
        sa.ForeignKey(f"{SCHEMA_NAME}.outbox_events.id"),
        nullable=False,
    )
    source_id: Mapped[UUID] = mapped_column(
        sa.UUID(as_uuid=True),
        sa.ForeignKey(f"{SCHEMA_NAME}.sources.id"),
        nullable=False,
    )
    alert_key: Mapped[str] = mapped_column(sa.Text, nullable=False)
    event_name: Mapped[str] = mapped_column(sa.Text, nullable=False)
    triggered_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    notification_reason: Mapped[str | None] = mapped_column(sa.Text)
    delivery_mode: Mapped[str] = mapped_column(sa.Text, nullable=False)
    delivered: Mapped[bool] = mapped_column(
        sa.Boolean,
        nullable=False,
        server_default=sa.text("false"),
    )
    attempt_no: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default=sa.text("1"))
    target_count: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, server_default=sa.text("0")
    )
    target_ids: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")
    )
    response_refs: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")
    )
    failure_category: Mapped[str | None] = mapped_column(sa.Text)
    failure_code: Mapped[str | None] = mapped_column(sa.Text)
    response_status: Mapped[int | None] = mapped_column(sa.Integer)
    response_details: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")
    )
    payload_snapshot: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")
    )
    error_message: Mapped[str | None] = mapped_column(sa.Text)
    attempted_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )
    delivered_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )


class SourceAlertAcknowledgment(Base):
    __tablename__ = "source_alert_acknowledgments"
    __table_args__ = (sa.UniqueConstraint("source_id", "alert_key", "triggered_at"),)

    id: Mapped[UUID] = mapped_column(sa.UUID(as_uuid=True), primary_key=True, default=uuid4)
    source_id: Mapped[UUID] = mapped_column(
        sa.UUID(as_uuid=True),
        sa.ForeignKey(f"{SCHEMA_NAME}.sources.id"),
        nullable=False,
    )
    alert_key: Mapped[str] = mapped_column(sa.Text, nullable=False)
    triggered_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    acknowledged_by: Mapped[str] = mapped_column(sa.Text, nullable=False)
    note: Mapped[str | None] = mapped_column(sa.Text)
    acknowledged_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )


class JobRun(Base):
    __tablename__ = "job_runs"

    id: Mapped[UUID] = mapped_column(sa.UUID(as_uuid=True), primary_key=True, default=uuid4)
    trace_id: Mapped[str | None] = mapped_column(sa.Text)
    job_type: Mapped[str] = mapped_column(sa.Text, nullable=False)
    queue_name: Mapped[str] = mapped_column(sa.Text, nullable=False)
    entity_type: Mapped[str | None] = mapped_column(sa.Text)
    entity_id: Mapped[UUID | None] = mapped_column(sa.UUID(as_uuid=True))
    attempt_no: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default=sa.text("1"))
    status = mapped_column(
        job_status_enum,
        nullable=False,
        server_default=sa.text(f"'queued'::{SCHEMA_NAME}.job_status"),
    )
    payload: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")
    )
    error_message: Mapped[str | None] = mapped_column(sa.Text)
    started_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )


class ApprovalTask(Base):
    __tablename__ = "approval_tasks"

    id: Mapped[UUID] = mapped_column(sa.UUID(as_uuid=True), primary_key=True, default=uuid4)
    event_id: Mapped[UUID] = mapped_column(
        sa.UUID(as_uuid=True), sa.ForeignKey(f"{SCHEMA_NAME}.policy_events.id"), nullable=False
    )
    notification_id: Mapped[UUID | None] = mapped_column(
        sa.UUID(as_uuid=True), sa.ForeignKey(f"{SCHEMA_NAME}.notifications.id")
    )
    lark_approval_code: Mapped[str | None] = mapped_column(sa.Text)
    requested_to: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")
    )
    status = mapped_column(
        approval_status_enum,
        nullable=False,
        server_default=sa.text(f"'pending'::{SCHEMA_NAME}.approval_status"),
    )
    approved_by: Mapped[str | None] = mapped_column(sa.Text)
    approved_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    rejected_by: Mapped[str | None] = mapped_column(sa.Text)
    rejected_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    response_payload: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )
