from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from policy_insight.domain.enums import OutboxStatus
from policy_insight.models.ops import OutboxEvent


def enqueue_outbox_event(
    session: Session,
    *,
    aggregate_type: str,
    aggregate_id,
    event_name: str,
    payload: dict,
    idempotency_key: str,
) -> OutboxEvent:
    existing = session.scalar(
        sa.select(OutboxEvent).where(OutboxEvent.idempotency_key == idempotency_key)
    )
    if existing is not None:
        return existing

    outbox_event = OutboxEvent(
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        event_name=event_name,
        payload=payload,
        idempotency_key=idempotency_key,
    )
    session.add(outbox_event)
    session.flush()
    return outbox_event


def list_deliverable_outbox_events(
    session: Session,
    *,
    event_names: list[str] | tuple[str, ...] | set[str] | None = None,
    limit: int = 20,
    as_of: datetime | None = None,
) -> list[OutboxEvent]:
    as_of = as_of or datetime.now(UTC)
    stmt = (
        sa.select(OutboxEvent)
        .where(OutboxEvent.available_at <= as_of)
        .where(OutboxEvent.status.in_([OutboxStatus.PENDING, OutboxStatus.FAILED]))
        .order_by(OutboxEvent.available_at.asc(), OutboxEvent.created_at.asc())
        .limit(max(1, limit))
    )
    if event_names:
        stmt = stmt.where(OutboxEvent.event_name.in_(list(event_names)))
    return list(session.scalars(stmt).all())


def mark_outbox_event_processing(
    session: Session,
    outbox_event: OutboxEvent,
    *,
    processed_at: datetime | None = None,
) -> OutboxEvent:
    processed_at = processed_at or datetime.now(UTC)
    outbox_event.status = OutboxStatus.PROCESSING
    outbox_event.attempt_count = int(outbox_event.attempt_count or 0) + 1
    outbox_event.updated_at = processed_at
    session.add(outbox_event)
    return outbox_event


def mark_outbox_event_delivered(
    session: Session,
    outbox_event: OutboxEvent,
    *,
    delivered_at: datetime | None = None,
) -> OutboxEvent:
    delivered_at = delivered_at or datetime.now(UTC)
    outbox_event.status = OutboxStatus.DELIVERED
    outbox_event.delivered_at = delivered_at
    outbox_event.last_error = None
    outbox_event.updated_at = delivered_at
    session.add(outbox_event)
    return outbox_event


def mark_outbox_event_retry(
    session: Session,
    outbox_event: OutboxEvent,
    *,
    error_message: str,
    available_at: datetime,
    failed_at: datetime | None = None,
) -> OutboxEvent:
    failed_at = failed_at or datetime.now(UTC)
    outbox_event.status = OutboxStatus.FAILED
    outbox_event.last_error = error_message[:1000]
    outbox_event.available_at = available_at
    outbox_event.updated_at = failed_at
    session.add(outbox_event)
    return outbox_event
