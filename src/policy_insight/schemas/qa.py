from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field

from policy_insight.domain.enums import (
    CountryCode,
    EventState,
    ImpactRating,
    PolicyType,
    SourceTier,
)


class QAAskRequest(BaseModel):
    query: str = Field(min_length=3)
    countries: list[CountryCode] = Field(default_factory=list)
    limit: int = Field(default=3, ge=1, le=10)


class QAArticleCitationRead(BaseModel):
    event_id: UUID
    article_id: UUID
    score: float
    title: str | None = None
    source_name: str | None = None
    source_tier: SourceTier | None = None
    url: str | None = None
    published_at: datetime | None = None
    snippet: str


class QARetrievalItemRead(BaseModel):
    event_id: UUID
    score: float
    countries: list[CountryCode] = Field(default_factory=list)
    policy_type: PolicyType | None = None
    impact_rating: ImpactRating | None = None
    current_state: EventState | None = None
    effective_date: date | None = None
    summary_zh: str | None = None
    summary_en: str | None = None
    issuing_body: str | None = None
    source_count: int
    knowledge_conflict: bool
    article_citations: list[QAArticleCitationRead] = Field(default_factory=list)


class QARetrievalResponseRead(BaseModel):
    query: str
    retrieval_mode: str
    used_fallback: bool
    candidate_count: int
    items: list[QARetrievalItemRead] = Field(default_factory=list)


class QAAnswerRead(BaseModel):
    query: str
    answer: str
    provider: str
    used_llm: bool
    retrieval_mode: str
    used_fallback: bool
    used_retrieval_fallback: bool
    used_answer_fallback: bool
    citation_count: int
    citations: list[QARetrievalItemRead] = Field(default_factory=list)


class QAUsageProviderSummaryRead(BaseModel):
    provider: str
    count: int


class QAUsageRetrievalModeSummaryRead(BaseModel):
    retrieval_mode: str
    count: int


class QAUsageTrendPointRead(BaseModel):
    date: date
    request_count: int
    llm_count: int
    retrieval_fallback_count: int
    answer_fallback_count: int
    success_count: int


class QAUsageSummaryRead(BaseModel):
    days: int
    start_date: date
    end_date: date
    total_requests: int
    successful_requests: int
    llm_requests: int
    heuristic_requests: int
    retrieval_fallback_requests: int
    answer_fallback_requests: int
    average_citation_count: float
    average_latency_ms: float
    by_provider: list[QAUsageProviderSummaryRead] = Field(default_factory=list)
    by_retrieval_mode: list[QAUsageRetrievalModeSummaryRead] = Field(default_factory=list)
    daily_usage: list[QAUsageTrendPointRead] = Field(default_factory=list)
