from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from policy_insight.domain.enums import (
    ApprovalStatus,
    CountryCode,
    EventState,
    ImpactRating,
    MatchType,
    NotificationType,
    PolicyType,
    ProcessingTier,
    ReceiptStatus,
    SendStatus,
    SourceTier,
)
from policy_insight.schemas.feedback import FeedbackRead

EventFeedbackRead = FeedbackRead


class EventSourceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    source_name: str
    source_base_url: str
    source_tier: SourceTier
    article_id: UUID
    title: str | None = None
    published_at: datetime | None = None
    added_at: datetime
    is_independent: bool
    match_type: MatchType


class EventNotificationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    notification_type: NotificationType
    channel: str
    send_status: SendStatus
    target_user_ids: list[str] = Field(default_factory=list)
    sent_at: datetime | None = None
    created_at: datetime
    confirmed_at: datetime | None = None
    confirmed_by: str | None = None
    receipt_total_targets: int = 0
    receipt_received_count: int = 0
    receipt_pending_count: int = 0
    receipt_fully_received: bool = False
    latest_received_at: datetime | None = None
    latest_received_by: str | None = None


class EventNotificationReceiptRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    notification_id: UUID
    event_id: UUID
    target_id: str
    target_type: str
    status: ReceiptStatus
    message_id: str | None = None
    delivered_at: datetime | None = None
    received_at: datetime | None = None
    received_by: str | None = None
    response_payload: dict = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class EventApprovalRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: ApprovalStatus
    requested_to: list[str] = Field(default_factory=list)
    approved_by: str | None = None
    approved_at: datetime | None = None
    rejected_by: str | None = None
    rejected_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class EventListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    event_fingerprint: str | None = None
    revision_no: int
    countries: list[CountryCode] = Field(default_factory=list)
    policy_type: PolicyType | None = None
    summary_zh: str | None = None
    summary_en: str | None = None
    impact_rating: ImpactRating | None = None
    original_rating: ImpactRating | None = None
    effective_date: date | None = None
    display_date: date | None = None
    issuing_body: str | None = None
    processing_tier: ProcessingTier | None = None
    current_state: EventState
    confidence_score: Decimal | None = None
    highest_source_tier: SourceTier | None = None
    knowledge_conflict: bool
    source_count: int
    first_seen_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class EventDetailRead(EventListItem):
    rating_reason: str | None = None
    key_values: dict = Field(default_factory=dict)
    source_discrepancies: list[dict] = Field(default_factory=list)
    action_items: list[dict] = Field(default_factory=list)
    impact_analysis: str | None = None
    risk_assessment: str | None = None
    degraded_processing: bool
    validation_result: dict = Field(default_factory=dict)
    knowledge_conflict_detail: dict = Field(default_factory=dict)
    lark_record_id: str | None = None
    sources: list[EventSourceRead] = Field(default_factory=list)
    notifications: list[EventNotificationRead] = Field(default_factory=list)
    notification_receipts: list[EventNotificationReceiptRead] = Field(default_factory=list)
    latest_approval: EventApprovalRead | None = None
    feedbacks: list[FeedbackRead] = Field(default_factory=list)


class EventProgressSummaryRead(BaseModel):
    event_id: UUID
    current_state: EventState
    current_phase: str
    display_date: date | None = None
    started_at: datetime | None = None
    latest_activity_at: datetime | None = None
    duration_hours: float | None = None
    source_count: int = 0
    transition_count: int = 0
    notification_count: int = 0
    notification_receipt_count: int = 0
    notification_receipt_pending_count: int = 0
    approval_count: int = 0
    feedback_count: int = 0
    knowledge_entry_count: int = 0
    unresolved_conflict_count: int = 0


class EventProgressMilestoneRead(BaseModel):
    key: str
    label: str
    status: str
    reached_at: datetime | None = None
    detail: str | None = None
    related_node_id: str | None = None


class EventProgressTimelineItemRead(BaseModel):
    id: str
    item_type: str
    title: str
    occurred_at: datetime
    status: str | None = None
    actor: str | None = None
    detail: str | None = None
    data: dict = Field(default_factory=dict)


class EventProgressNodeRead(BaseModel):
    id: str
    node_type: str
    label: str
    status: str | None = None
    occurred_at: datetime | None = None
    data: dict = Field(default_factory=dict)


class EventProgressEdgeRead(BaseModel):
    source: str
    target: str
    edge_type: str
    label: str | None = None
    occurred_at: datetime | None = None
    data: dict = Field(default_factory=dict)


class EventProgressGraphRead(BaseModel):
    event: EventDetailRead
    summary: EventProgressSummaryRead
    milestones: list[EventProgressMilestoneRead] = Field(default_factory=list)
    timeline: list[EventProgressTimelineItemRead] = Field(default_factory=list)
    nodes: list[EventProgressNodeRead] = Field(default_factory=list)
    edges: list[EventProgressEdgeRead] = Field(default_factory=list)
