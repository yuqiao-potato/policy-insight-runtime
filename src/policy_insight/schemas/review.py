from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from policy_insight.domain.enums import (
    CountryCode,
    EventState,
    FeedbackType,
    ImpactRating,
    PolicyType,
)
from policy_insight.schemas.event import EventDetailRead
from policy_insight.schemas.state_transition import StateTransitionRead


class ReviewDecisionAction(StrEnum):
    CONFIRM = "confirm"
    REJECT = "reject"
    NEEDS_REANALYSIS = "needs_reanalysis"


class ReviewEventListItem(BaseModel):
    id: UUID
    current_state: EventState
    validation_status: str | None = None
    countries: list[CountryCode] = Field(default_factory=list)
    impact_rating: ImpactRating | None = None
    policy_type: PolicyType | None = None
    summary_zh: str | None = None
    source_count: int
    review_reasons: list[str] = Field(default_factory=list)
    latest_feedback_type: FeedbackType | None = None
    priority_score: int = 0
    queue_age_hours: float = 0.0
    queue_age_bucket: str = "under_24h"
    risk_flags: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ReviewEventDetailRead(BaseModel):
    event: EventDetailRead
    transitions: list[StateTransitionRead] = Field(default_factory=list)
    review_reasons: list[str] = Field(default_factory=list)
    latest_feedback_type: FeedbackType | None = None
    validation_status: str | None = None


class ReviewReasonSummaryRead(BaseModel):
    reason: str
    count: int


class ReviewStateSummaryRead(BaseModel):
    current_state: str
    count: int


class ReviewValidationStatusSummaryRead(BaseModel):
    validation_status: str
    count: int


class ReviewCountrySummaryRead(BaseModel):
    country: str
    count: int


class ReviewImpactSummaryRead(BaseModel):
    impact_rating: str
    count: int


class ReviewStaleBucketRead(BaseModel):
    bucket: str
    count: int


class ReviewQueueSummaryRead(BaseModel):
    total_count: int
    knowledge_conflict_count: int
    by_reason: list[ReviewReasonSummaryRead] = Field(default_factory=list)
    by_state: list[ReviewStateSummaryRead] = Field(default_factory=list)
    by_validation_status: list[ReviewValidationStatusSummaryRead] = Field(default_factory=list)
    by_country: list[ReviewCountrySummaryRead] = Field(default_factory=list)
    by_impact_rating: list[ReviewImpactSummaryRead] = Field(default_factory=list)
    stale_buckets: list[ReviewStaleBucketRead] = Field(default_factory=list)


class ReviewWorkbenchRead(BaseModel):
    summary: ReviewQueueSummaryRead
    priority_items: list[ReviewEventListItem] = Field(default_factory=list)
    stale_items: list[ReviewEventListItem] = Field(default_factory=list)
    risk_items: list[ReviewEventListItem] = Field(default_factory=list)
    generated_at: datetime


class ReviewDecisionCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    action: ReviewDecisionAction
    operator: str = Field(min_length=1, max_length=255)
    comment: str | None = Field(default=None, max_length=4000)
    metadata: dict = Field(default_factory=dict)


class ReviewDecisionRead(BaseModel):
    event_id: UUID
    action: ReviewDecisionAction
    from_state: str | None = None
    to_state: EventState
    operator: str
    comment: str | None = None
    applied_at: datetime
    validation_status: str | None = None
    review_status: str | None = None
