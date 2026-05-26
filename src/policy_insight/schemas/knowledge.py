from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from policy_insight.domain.enums import (
    CountryCode,
    EventState,
    ImpactRating,
    KnowledgeValueType,
    PolicyType,
)


class KnowledgeEntryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    country: CountryCode
    topic: str
    current_value: str
    value_type: KnowledgeValueType
    effective_date: date | None = None
    source_event_id: UUID | None = None
    is_confirmed: bool
    confirmed_by: str | None = None
    confirmed_at: datetime | None = None
    previous_value: str | None = None
    created_at: datetime
    updated_at: datetime


class KnowledgeConflictListItemRead(BaseModel):
    event_id: UUID
    countries: list[CountryCode] = Field(default_factory=list)
    policy_type: PolicyType | None = None
    impact_rating: ImpactRating | None = None
    current_state: EventState | None = None
    summary_zh: str | None = None
    validation_status: str | None = None
    conflict_count: int
    conflict_topics: list[str] = Field(default_factory=list)
    conflict_age_hours: float = 0.0
    conflict_age_bucket: str = "under_24h"
    created_at: datetime
    updated_at: datetime


class KnowledgeConflictResolveCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    action: Literal["apply_candidate", "keep_existing"]
    operator: str
    comment: str | None = None
    topics: list[str] = Field(default_factory=list)


class KnowledgeConflictResolutionRead(BaseModel):
    event_id: UUID
    action: str
    operator: str
    resolved_count: int
    remaining_count: int
    resolved_topics: list[str] = Field(default_factory=list)
    remaining_topics: list[str] = Field(default_factory=list)
    knowledge_conflict: bool
    resolved_at: datetime


class KnowledgeTopicSummaryRead(BaseModel):
    topic: str
    count: int


class KnowledgeActionSummaryRead(BaseModel):
    action: str
    count: int


class KnowledgeOperatorSummaryRead(BaseModel):
    operator: str
    count: int


class KnowledgeConflictSummaryRead(BaseModel):
    unresolved_event_count: int
    unresolved_conflict_count: int
    resolved_event_count: int
    resolved_conflict_count: int
    unresolved_by_topic: list[KnowledgeTopicSummaryRead] = Field(default_factory=list)
    resolved_by_topic: list[KnowledgeTopicSummaryRead] = Field(default_factory=list)
    by_resolution_action: list[KnowledgeActionSummaryRead] = Field(default_factory=list)
    by_operator: list[KnowledgeOperatorSummaryRead] = Field(default_factory=list)


class KnowledgeConflictTrendPointRead(BaseModel):
    date: date
    opened_event_count: int
    opened_conflict_count: int
    resolved_event_count: int
    resolved_conflict_count: int
    backlog_event_count: int
    backlog_conflict_count: int


class KnowledgeConflictTrendRead(BaseModel):
    days: int
    start_date: date
    end_date: date
    points: list[KnowledgeConflictTrendPointRead] = Field(default_factory=list)


class KnowledgeConflictWorkbenchRead(BaseModel):
    summary: KnowledgeConflictSummaryRead
    hot_topics: list[KnowledgeTopicSummaryRead] = Field(default_factory=list)
    priority_items: list[KnowledgeConflictListItemRead] = Field(default_factory=list)
    stale_items: list[KnowledgeConflictListItemRead] = Field(default_factory=list)
    generated_at: datetime
