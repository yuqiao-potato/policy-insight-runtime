from __future__ import annotations

from uuid import UUID

import sqlalchemy as sa
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from policy_insight.domain.events import USER_FEEDBACK_RECORDED
from policy_insight.models.event import PolicyEvent
from policy_insight.models.ops import UserFeedback
from policy_insight.schemas.feedback import FeedbackCreate
from policy_insight.services.outbox_service import enqueue_outbox_event


def _get_event_or_404(session: Session, event_id: UUID) -> PolicyEvent:
    event = session.get(PolicyEvent, event_id)
    if event is None or event.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")
    return event


def list_feedback_for_event(session: Session, event_id: UUID) -> list[UserFeedback]:
    event = _get_event_or_404(session, event_id)
    stmt = (
        sa.select(UserFeedback)
        .where(UserFeedback.event_id == event.id)
        .order_by(UserFeedback.created_at.desc(), UserFeedback.id.desc())
    )
    return list(session.scalars(stmt).all())


def create_feedback_for_event(
    session: Session,
    event_id: UUID,
    payload: FeedbackCreate,
) -> UserFeedback:
    event = _get_event_or_404(session, event_id)
    feedback = UserFeedback(
        event_id=event.id,
        feedback_type=payload.feedback_type,
        feedback_by=payload.feedback_by,
        notes=payload.notes,
        feedback_source=payload.feedback_source or "user_feedback",
        feedback_channel=payload.feedback_channel,
        feedback_priority=payload.feedback_priority,
        review_status=payload.review_status,
        reviewed_at=payload.reviewed_at,
        supersedes_ai=bool(payload.supersedes_ai),
        metadata_=dict(payload.metadata or {}),
    )
    session.add(feedback)
    session.flush()

    enqueue_outbox_event(
        session,
        aggregate_type="policy_event",
        aggregate_id=event.id,
        event_name=USER_FEEDBACK_RECORDED,
        payload={
            "event_id": str(event.id),
            "feedback_id": int(feedback.id),
            "feedback_type": feedback.feedback_type.value,
            "feedback_by": feedback.feedback_by,
            "feedback_source": feedback.feedback_source,
            "feedback_channel": feedback.feedback_channel,
            "feedback_priority": feedback.feedback_priority,
            "review_status": feedback.review_status,
            "reviewed_at": (
                feedback.reviewed_at.isoformat() if feedback.reviewed_at is not None else None
            ),
            "supersedes_ai": bool(feedback.supersedes_ai),
        },
        idempotency_key=f"user_feedback:{feedback.id}",
    )
    session.commit()
    return feedback
