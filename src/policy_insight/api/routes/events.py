from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from policy_insight.api.deps import SessionDep
from policy_insight.domain.enums import CountryCode, EventState, ImpactRating, PolicyType
from policy_insight.schemas.event import EventDetailRead, EventListItem, EventProgressGraphRead
from policy_insight.schemas.pagination import OffsetPageRead
from policy_insight.schemas.state_transition import StateTransitionRead
from policy_insight.services.event_service import (
    count_events,
    get_event,
    get_event_progress_graph,
    list_event_transitions,
    list_events,
)

router = APIRouter()


@router.get("/", response_model=OffsetPageRead[EventListItem])
def list_policy_events(
    session: SessionDep,
    state: Annotated[EventState | None, Query()] = None,
    country: Annotated[CountryCode | None, Query()] = None,
    impact_rating: Annotated[ImpactRating | None, Query()] = None,
    policy_type: Annotated[PolicyType | None, Query()] = None,
    knowledge_conflict: Annotated[bool | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OffsetPageRead[EventListItem]:
    return OffsetPageRead[EventListItem].model_validate(
        {
            "items": list_events(
                session,
                state=state,
                country=country,
                impact_rating=impact_rating,
                policy_type=policy_type,
                knowledge_conflict=knowledge_conflict,
                limit=limit,
                offset=offset,
            ),
            "total": count_events(
                session,
                state=state,
                country=country,
                impact_rating=impact_rating,
                policy_type=policy_type,
                knowledge_conflict=knowledge_conflict,
            ),
            "limit": limit,
            "offset": offset,
        }
    )


@router.get("/{event_id}", response_model=EventDetailRead)
def get_policy_event(session: SessionDep, event_id: UUID) -> EventDetailRead:
    return get_event(session, event_id)


@router.get("/{event_id}/transitions", response_model=list[StateTransitionRead])
def list_policy_event_transitions(
    session: SessionDep,
    event_id: UUID,
) -> list[StateTransitionRead]:
    return [
        StateTransitionRead.model_validate(item)
        for item in list_event_transitions(session, event_id)
    ]


@router.get("/{event_id}/progress-graph", response_model=EventProgressGraphRead)
def get_policy_event_progress_graph(
    session: SessionDep,
    event_id: UUID,
) -> EventProgressGraphRead:
    return get_event_progress_graph(session, event_id)
