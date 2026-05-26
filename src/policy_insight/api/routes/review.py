from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status

from policy_insight.api.deps import ReviewAccessDep, SessionDep
from policy_insight.domain.enums import CountryCode, EventState, ImpactRating
from policy_insight.schemas.review import (
    ReviewDecisionCreate,
    ReviewDecisionRead,
    ReviewEventDetailRead,
    ReviewEventListItem,
    ReviewQueueSummaryRead,
    ReviewWorkbenchRead,
)
from policy_insight.services.review_service import (
    apply_review_decision,
    get_review_event_detail,
    get_review_queue_summary,
    get_review_workbench,
    list_review_events,
)
from policy_insight.workers.tasks import analyze_event

router = APIRouter(prefix="/review")


@router.get("/summary", response_model=ReviewQueueSummaryRead)
def get_manual_review_summary(
    session: SessionDep,
    _access: ReviewAccessDep,
    state: Annotated[EventState | None, Query()] = None,
    country: Annotated[CountryCode | None, Query()] = None,
    impact_rating: Annotated[ImpactRating | None, Query()] = None,
    validation_status: Annotated[str | None, Query()] = None,
    knowledge_conflict: Annotated[bool | None, Query()] = None,
) -> ReviewQueueSummaryRead:
    return ReviewQueueSummaryRead.model_validate(
        get_review_queue_summary(
            session,
            state=state,
            country=country,
            impact_rating=impact_rating,
            validation_status=validation_status,
            knowledge_conflict=knowledge_conflict,
        ).to_dict()
    )


@router.get("/workbench", response_model=ReviewWorkbenchRead)
def get_manual_review_workbench(
    session: SessionDep,
    _access: ReviewAccessDep,
    state: Annotated[EventState | None, Query()] = None,
    country: Annotated[CountryCode | None, Query()] = None,
    impact_rating: Annotated[ImpactRating | None, Query()] = None,
    validation_status: Annotated[str | None, Query()] = None,
    knowledge_conflict: Annotated[bool | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
) -> ReviewWorkbenchRead:
    return ReviewWorkbenchRead.model_validate(
        get_review_workbench(
            session,
            state=state,
            country=country,
            impact_rating=impact_rating,
            validation_status=validation_status,
            knowledge_conflict=knowledge_conflict,
            limit=limit,
        ).to_dict()
    )


@router.get("/events", response_model=list[ReviewEventListItem])
def list_manual_review_events(
    session: SessionDep,
    _access: ReviewAccessDep,
    state: Annotated[EventState | None, Query()] = None,
    country: Annotated[CountryCode | None, Query()] = None,
    impact_rating: Annotated[ImpactRating | None, Query()] = None,
    validation_status: Annotated[str | None, Query()] = None,
    knowledge_conflict: Annotated[bool | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ReviewEventListItem]:
    return list_review_events(
        session,
        state=state,
        country=country,
        impact_rating=impact_rating,
        validation_status=validation_status,
        knowledge_conflict=knowledge_conflict,
        limit=limit,
        offset=offset,
    )


@router.get("/events/{event_id}", response_model=ReviewEventDetailRead)
def get_manual_review_event(
    session: SessionDep,
    _access: ReviewAccessDep,
    event_id: UUID,
) -> ReviewEventDetailRead:
    return get_review_event_detail(session, event_id)


@router.post(
    "/events/{event_id}/decision",
    response_model=ReviewDecisionRead,
    status_code=status.HTTP_200_OK,
)
def decide_manual_review_event(
    session: SessionDep,
    access: ReviewAccessDep,
    event_id: UUID,
    payload: ReviewDecisionCreate,
) -> ReviewDecisionRead:
    result = apply_review_decision(
        session,
        event_id,
        payload,
        auth_mode=access.auth_mode,
    )
    if result.to_state == EventState.NEEDS_REANALYSIS:
        analyze_event.delay(str(event_id))
    return result
