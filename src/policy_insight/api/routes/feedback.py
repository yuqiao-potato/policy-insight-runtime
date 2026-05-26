from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, status

from policy_insight.api.deps import SessionDep
from policy_insight.schemas.feedback import FeedbackCreate, FeedbackRead
from policy_insight.services.feedback_service import (
    create_feedback_for_event,
    list_feedback_for_event,
)

router = APIRouter()


@router.get("/events/{event_id}/feedback", response_model=list[FeedbackRead])
def list_event_feedback(session: SessionDep, event_id: UUID) -> list[FeedbackRead]:
    return [
        FeedbackRead.model_validate(item) for item in list_feedback_for_event(session, event_id)
    ]


@router.post(
    "/events/{event_id}/feedback",
    response_model=FeedbackRead,
    status_code=status.HTTP_201_CREATED,
)
def create_event_feedback(
    session: SessionDep,
    event_id: UUID,
    payload: FeedbackCreate,
) -> FeedbackRead:
    return FeedbackRead.model_validate(create_feedback_for_event(session, event_id, payload))
