from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from policy_insight.domain.enums import ApprovalStatus, EventState, ImpactRating


class ApprovalCreate(BaseModel):
    requested_to: list[str] = Field(default_factory=list)


class ApprovalCallback(BaseModel):
    status: ApprovalStatus
    operator: str
    comment: str | None = None
    response_payload: dict = Field(default_factory=dict)


class ApprovalRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    event_id: UUID
    notification_id: UUID | None = None
    lark_approval_code: str | None = None
    approval_mode: str | None = None
    requested_to: list[str] = Field(default_factory=list)
    status: ApprovalStatus
    approved_by: str | None = None
    approved_at: datetime | None = None
    rejected_by: str | None = None
    rejected_at: datetime | None = None
    response_payload: dict = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class ApprovalRecordRead(BaseModel):
    approval_task_id: UUID
    event_id: UUID
    notification_id: UUID | None = None
    lark_approval_code: str | None = None
    approval_mode: str
    requested_to: list[str] = Field(default_factory=list)
    status: ApprovalStatus
    event_summary_zh: str | None = None
    impact_rating: ImpactRating | None = None
    event_current_state: EventState | None = None
    approved_by: str | None = None
    approved_at: datetime | None = None
    rejected_by: str | None = None
    rejected_at: datetime | None = None
    response_payload: dict = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class ApprovalSummaryRead(BaseModel):
    total_count: int
    pending_count: int
    approved_count: int
    rejected_count: int
    expired_count: int
    cancelled_count: int
    unique_event_count: int


class ApprovalStatusSummaryRead(BaseModel):
    status: str
    count: int


class ApprovalModeSummaryRead(BaseModel):
    approval_mode: str
    count: int


class ApprovalImpactSummaryRead(BaseModel):
    impact_rating: str
    count: int


class ApprovalOperatorSummaryRead(BaseModel):
    operator: str
    count: int


class ApprovalHistorySummaryRead(BaseModel):
    lookback_hours: int
    window_start: datetime
    as_of: datetime
    approval_summary: ApprovalSummaryRead
    by_status: list[ApprovalStatusSummaryRead] = Field(default_factory=list)
    by_approval_mode: list[ApprovalModeSummaryRead] = Field(default_factory=list)
    by_impact_rating: list[ApprovalImpactSummaryRead] = Field(default_factory=list)
    by_operator: list[ApprovalOperatorSummaryRead] = Field(default_factory=list)


class ApprovalOpsProcessRead(BaseModel):
    scanned_count: int
    processed_count: int
    expired_count: int
    reminded_count: int
    failed_count: int
    skipped_count: int
    as_of: datetime
