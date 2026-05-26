from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query

from policy_insight.api.deps import SessionDep
from policy_insight.domain.enums import CountryCode
from policy_insight.schemas.qa import (
    QAAnswerRead,
    QAAskRequest,
    QARetrievalResponseRead,
    QAUsageSummaryRead,
)
from policy_insight.services.qa_service import (
    answer_policy_question,
    get_qa_usage_summary,
    retrieve_policy_context,
)

router = APIRouter(prefix="/qa")


@router.get("/summary", response_model=QAUsageSummaryRead)
def get_qa_summary(
    session: SessionDep,
    days: Annotated[int, Query(ge=1, le=90)] = 7,
    end_date: Annotated[date | None, Query()] = None,
    country: Annotated[CountryCode | None, Query()] = None,
) -> QAUsageSummaryRead:
    return QAUsageSummaryRead.model_validate(
        get_qa_usage_summary(
            session,
            days=days,
            end_date=end_date,
            country=country,
        ).to_dict()
    )


@router.get("/retrieve", response_model=QARetrievalResponseRead)
def retrieve_policy_qa_context(
    session: SessionDep,
    query: Annotated[str, Query(min_length=3)],
    country: Annotated[list[CountryCode] | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=10)] = 3,
) -> QARetrievalResponseRead:
    return QARetrievalResponseRead.model_validate(
        retrieve_policy_context(
            session,
            query=query,
            countries=list(country or []),
            limit=limit,
        ).to_dict()
    )


@router.post("/answer", response_model=QAAnswerRead)
def answer_policy_qa(
    session: SessionDep,
    payload: QAAskRequest,
) -> QAAnswerRead:
    return QAAnswerRead.model_validate(
        answer_policy_question(
            session,
            query=payload.query,
            countries=payload.countries,
            limit=payload.limit,
        ).to_dict()
    )
