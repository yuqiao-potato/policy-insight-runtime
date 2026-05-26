from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from policy_insight.domain.enums import OutboxStatus
from policy_insight.models.ops import OutboxEvent


@dataclass(slots=True)
class OutboxRequeueResult:
    matched_count: int
    requeued_count: int
    updated_ids: list[UUID]
    previous_status_counts: dict[str, int]
    available_at: datetime
    reset_attempt_count: bool

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def _normalized_statuses(
    statuses: list[OutboxStatus] | None,
) -> list[OutboxStatus]:
    normalized = statuses or [OutboxStatus.FAILED, OutboxStatus.DEAD_LETTER]
    unique: list[OutboxStatus] = []
    for status in normalized:
        if status not in unique:
            unique.append(status)
    return unique


def _list_requeue_candidates(
    session: Session,
    *,
    event_ids: list[UUID] | None = None,
    event_name: str | None = None,
    aggregate_type: str | None = None,
    aggregate_id: UUID | None = None,
    statuses: list[OutboxStatus] | None = None,
    limit: int = 50,
) -> list[OutboxEvent]:
    stmt = sa.select(OutboxEvent)
    if event_ids:
        stmt = stmt.where(OutboxEvent.id.in_(event_ids))
    if event_name is not None:
        stmt = stmt.where(OutboxEvent.event_name == event_name)
    if aggregate_type is not None:
        stmt = stmt.where(OutboxEvent.aggregate_type == aggregate_type)
    if aggregate_id is not None:
        stmt = stmt.where(OutboxEvent.aggregate_id == aggregate_id)
    stmt = stmt.where(OutboxEvent.status.in_(_normalized_statuses(statuses)))
    stmt = stmt.order_by(OutboxEvent.available_at.asc(), OutboxEvent.created_at.asc()).limit(
        max(1, limit)
    )
    return list(session.scalars(stmt).all())


def requeue_outbox_events(
    session: Session,
    *,
    event_ids: list[UUID] | None = None,
    event_name: str | None = None,
    aggregate_type: str | None = None,
    aggregate_id: UUID | None = None,
    statuses: list[OutboxStatus] | None = None,
    limit: int = 50,
    reset_attempt_count: bool = False,
    as_of: datetime | None = None,
) -> OutboxRequeueResult:
    requeue_at = as_of or datetime.now(UTC)
    candidates = _list_requeue_candidates(
        session,
        event_ids=event_ids,
        event_name=event_name,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        statuses=statuses,
        limit=limit,
    )

    previous_status_counts: dict[str, int] = {}
    updated_ids: list[UUID] = []
    for event in candidates:
        previous_status = (
            event.status.value if hasattr(event.status, "value") else str(event.status)
        )
        previous_status_counts[previous_status] = previous_status_counts.get(previous_status, 0) + 1
        event.status = OutboxStatus.PENDING
        event.available_at = requeue_at
        event.delivered_at = None
        event.last_error = None
        event.updated_at = requeue_at
        if reset_attempt_count:
            event.attempt_count = 0
        session.add(event)
        updated_ids.append(event.id)

    session.commit()
    return OutboxRequeueResult(
        matched_count=len(candidates),
        requeued_count=len(updated_ids),
        updated_ids=updated_ids,
        previous_status_counts=previous_status_counts,
        available_at=requeue_at,
        reset_attempt_count=reset_attempt_count,
    )


__all__ = ["OutboxRequeueResult", "requeue_outbox_events"]
