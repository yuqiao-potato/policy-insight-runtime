from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from policy_insight.domain.enums import EventState
from policy_insight.models.event import PolicyEvent
from policy_insight.services.knowledge_service import (
    KNOWLEDGE_SYNC_READY_STATES,
    sync_event_knowledge,
)


@dataclass(slots=True)
class KnowledgeRebuildResult:
    matched_count: int
    processed_count: int
    synced_count: int
    skipped_count: int
    no_fact_count: int
    conflict_event_count: int
    total_conflict_count: int
    failed_count: int
    processed_event_ids: list[UUID]
    conflict_event_ids: list[UUID]
    failed_event_ids: list[str]
    executed_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def _default_rebuild_states() -> list[EventState]:
    return [
        EventState(value)
        for value in sorted(KNOWLEDGE_SYNC_READY_STATES)
        if value in {item.value for item in EventState}
    ]


def _fetch_events_for_knowledge_rebuild(
    session: Session,
    *,
    event_ids: list[UUID] | None = None,
    states: list[EventState] | None = None,
    limit: int = 100,
) -> list[PolicyEvent]:
    stmt = sa.select(PolicyEvent).where(PolicyEvent.deleted_at.is_(None))
    if event_ids:
        stmt = stmt.where(PolicyEvent.id.in_(event_ids))
    else:
        effective_states = states or _default_rebuild_states()
        stmt = stmt.where(PolicyEvent.current_state.in_(effective_states))
    stmt = stmt.order_by(PolicyEvent.updated_at.desc(), PolicyEvent.created_at.desc()).limit(
        max(1, limit)
    )
    return list(session.scalars(stmt).all())


def rebuild_event_knowledge(
    session: Session,
    *,
    event_ids: list[UUID] | None = None,
    states: list[EventState] | None = None,
    limit: int = 100,
) -> KnowledgeRebuildResult:
    events = _fetch_events_for_knowledge_rebuild(
        session,
        event_ids=event_ids,
        states=states,
        limit=limit,
    )
    processed_event_ids: list[UUID] = []
    conflict_event_ids: list[UUID] = []
    failed_event_ids: list[str] = []
    synced_count = 0
    skipped_count = 0
    no_fact_count = 0
    total_conflict_count = 0

    for event in events:
        try:
            result = sync_event_knowledge(session, event.id)
        except Exception as exc:  # pragma: no cover
            rollback = getattr(session, "rollback", None)
            if callable(rollback):
                rollback()
            failed_event_ids.append(f"{event.id}:{exc}")
            continue

        processed_event_ids.append(event.id)
        if result.status == "synced":
            synced_count += 1
        elif result.status == "skipped":
            skipped_count += 1
        elif result.status == "no_facts":
            no_fact_count += 1

        if result.knowledge_conflict:
            conflict_event_ids.append(event.id)
        total_conflict_count += int(result.conflict_count)

    return KnowledgeRebuildResult(
        matched_count=len(events),
        processed_count=len(processed_event_ids),
        synced_count=synced_count,
        skipped_count=skipped_count,
        no_fact_count=no_fact_count,
        conflict_event_count=len(conflict_event_ids),
        total_conflict_count=total_conflict_count,
        failed_count=len(failed_event_ids),
        processed_event_ids=processed_event_ids,
        conflict_event_ids=conflict_event_ids,
        failed_event_ids=failed_event_ids,
    )


__all__ = ["KnowledgeRebuildResult", "rebuild_event_knowledge"]
