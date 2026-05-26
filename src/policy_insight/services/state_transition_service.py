from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import Session

from policy_insight.domain.enums import EntityType
from policy_insight.models.ops import StateTransition


def record_state_transition(
    session: Session,
    *,
    entity_type: EntityType,
    entity_id,
    from_state: str | None,
    to_state: str,
    triggered_by: str,
    reason: str | None = None,
    metadata: dict | None = None,
) -> StateTransition:
    transition = StateTransition(
        entity_type=entity_type,
        entity_id=entity_id,
        from_state=from_state,
        to_state=to_state,
        triggered_by=triggered_by,
        reason=reason,
        metadata_=(metadata or {}),
    )
    session.add(transition)
    session.flush()
    return transition


def list_state_transitions(
    session: Session,
    *,
    entity_type: EntityType,
    entity_id,
) -> list[StateTransition]:
    stmt = (
        sa.select(StateTransition)
        .where(
            StateTransition.entity_type == entity_type,
            StateTransition.entity_id == entity_id,
        )
        .order_by(StateTransition.created_at.desc(), StateTransition.id.desc())
    )
    return list(session.scalars(stmt).all())
