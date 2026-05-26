from __future__ import annotations

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from policy_insight.api.deps import ReviewAccessDep, SessionDep
from policy_insight.domain.enums import (
    CountryCode,
    EventState,
    KnowledgeValueType,
    PolicyType,
)
from policy_insight.schemas.knowledge import (
    KnowledgeConflictListItemRead,
    KnowledgeConflictResolutionRead,
    KnowledgeConflictResolveCreate,
    KnowledgeConflictSummaryRead,
    KnowledgeConflictTrendRead,
    KnowledgeConflictWorkbenchRead,
    KnowledgeEntryRead,
)
from policy_insight.schemas.pagination import OffsetPageRead
from policy_insight.services.knowledge_service import (
    count_knowledge_conflict_events,
    count_knowledge_entries,
    get_knowledge_conflict_summary,
    get_knowledge_conflict_trends,
    get_knowledge_conflict_workbench,
    list_knowledge_conflict_events,
    list_knowledge_entries,
    resolve_knowledge_conflicts,
)
from policy_insight.services.manual_audit_service import record_manual_operation

router = APIRouter(prefix="/knowledge")


@router.get("/summary", response_model=KnowledgeConflictSummaryRead)
def get_knowledge_summary(
    session: SessionDep,
    _access: ReviewAccessDep,
    state: Annotated[EventState | None, Query()] = None,
    country: Annotated[CountryCode | None, Query()] = None,
    policy_type: Annotated[PolicyType | None, Query()] = None,
) -> KnowledgeConflictSummaryRead:
    return KnowledgeConflictSummaryRead.model_validate(
        get_knowledge_conflict_summary(
            session,
            state=state,
            country=country,
            policy_type=policy_type,
        ).to_dict()
    )


@router.get("/trends", response_model=KnowledgeConflictTrendRead)
def get_knowledge_trends(
    session: SessionDep,
    _access: ReviewAccessDep,
    days: Annotated[int, Query(ge=1, le=90)] = 7,
    end_date: Annotated[date | None, Query()] = None,
    state: Annotated[EventState | None, Query()] = None,
    country: Annotated[CountryCode | None, Query()] = None,
    policy_type: Annotated[PolicyType | None, Query()] = None,
) -> KnowledgeConflictTrendRead:
    return KnowledgeConflictTrendRead.model_validate(
        get_knowledge_conflict_trends(
            session,
            days=days,
            end_date=end_date,
            state=state,
            country=country,
            policy_type=policy_type,
        ).to_dict()
    )


@router.get("/", response_model=OffsetPageRead[KnowledgeEntryRead])
def list_knowledge_base_entries(
    session: SessionDep,
    _access: ReviewAccessDep,
    country: Annotated[CountryCode | None, Query()] = None,
    topic_prefix: Annotated[str | None, Query()] = None,
    value_type: Annotated[KnowledgeValueType | None, Query()] = None,
    confirmed: Annotated[bool | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OffsetPageRead[KnowledgeEntryRead]:
    return OffsetPageRead[KnowledgeEntryRead].model_validate(
        {
            "items": [
                KnowledgeEntryRead.model_validate(item)
                for item in list_knowledge_entries(
                    session,
                    country=country,
                    topic_prefix=topic_prefix,
                    value_type=value_type,
                    confirmed=confirmed,
                    limit=limit,
                    offset=offset,
                )
            ],
            "total": count_knowledge_entries(
                session,
                country=country,
                topic_prefix=topic_prefix,
                value_type=value_type,
                confirmed=confirmed,
            ),
            "limit": limit,
            "offset": offset,
        }
    )


@router.get("/conflicts", response_model=OffsetPageRead[KnowledgeConflictListItemRead])
def list_knowledge_conflicts(
    session: SessionDep,
    _access: ReviewAccessDep,
    state: Annotated[EventState | None, Query()] = None,
    country: Annotated[CountryCode | None, Query()] = None,
    policy_type: Annotated[PolicyType | None, Query()] = None,
    topic: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OffsetPageRead[KnowledgeConflictListItemRead]:
    return OffsetPageRead[KnowledgeConflictListItemRead].model_validate(
        {
            "items": [
                KnowledgeConflictListItemRead.model_validate(item.to_dict())
                for item in list_knowledge_conflict_events(
                    session,
                    state=state,
                    country=country,
                    policy_type=policy_type,
                    topic=topic,
                    limit=limit,
                    offset=offset,
                )
            ],
            "total": count_knowledge_conflict_events(
                session,
                state=state,
                country=country,
                policy_type=policy_type,
                topic=topic,
            ),
            "limit": limit,
            "offset": offset,
        }
    )


@router.get("/workbench", response_model=KnowledgeConflictWorkbenchRead)
def get_knowledge_workbench(
    session: SessionDep,
    _access: ReviewAccessDep,
    state: Annotated[EventState | None, Query()] = None,
    country: Annotated[CountryCode | None, Query()] = None,
    policy_type: Annotated[PolicyType | None, Query()] = None,
    topic: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
) -> KnowledgeConflictWorkbenchRead:
    return KnowledgeConflictWorkbenchRead.model_validate(
        get_knowledge_conflict_workbench(
            session,
            state=state,
            country=country,
            policy_type=policy_type,
            topic=topic,
            limit=limit,
        ).to_dict()
    )


@router.post(
    "/conflicts/{event_id}/resolve",
    response_model=KnowledgeConflictResolutionRead,
)
def resolve_knowledge_conflict_event(
    session: SessionDep,
    access: ReviewAccessDep,
    event_id: UUID,
    payload: KnowledgeConflictResolveCreate,
) -> KnowledgeConflictResolutionRead:
    response = KnowledgeConflictResolutionRead.model_validate(
        resolve_knowledge_conflicts(
            session,
            event_id,
            action=payload.action,
            operator=payload.operator,
            comment=payload.comment,
            topics=payload.topics,
        ).to_dict()
    )
    record_manual_operation(
        session,
        operation_type="knowledge.conflicts.resolve",
        operator_id=access.operator_id,
        auth_mode=access.auth_mode,
        resource_type="policy_event",
        resource_id=event_id,
        payload_snapshot=payload.model_dump(mode="json"),
        result_summary=response.model_dump(mode="json"),
    )
    session.commit()
    return response
