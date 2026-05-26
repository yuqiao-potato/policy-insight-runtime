from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class SourceAlertDeliveryAuditRead(BaseModel):
    delivery_id: UUID
    outbox_event_id: UUID
    delivery_mode: str
    delivered: bool
    attempt_no: int
    target_count: int
    target_ids: list[str] = Field(default_factory=list)
    response_refs: list[str] = Field(default_factory=list)
    notification_reason: str | None = None
    error_message: str | None = None
    attempted_at: datetime
    delivered_at: datetime | None = None
    failure_category: str | None = None
    failure_code: str | None = None
    response_status: int | None = None
    response_details: dict | None = None


class SourceAlertAcknowledgmentRead(BaseModel):
    acknowledgment_id: UUID
    source_id: UUID
    alert_key: str
    triggered_at: datetime
    acknowledged_by: str
    note: str | None = None
    acknowledged_at: datetime


class SourceAlertAcknowledgeRequest(BaseModel):
    alert_key: str
    acknowledged_by: str
    note: str | None = None


class SourceAlertDeliveryRecordRead(BaseModel):
    delivery_id: UUID
    outbox_event_id: UUID
    source_id: UUID
    source_name: str
    alert_key: str
    event_name: str
    triggered_at: datetime
    notification_reason: str | None = None
    delivery_mode: str
    delivered: bool
    attempt_no: int
    target_count: int
    target_ids: list[str] = Field(default_factory=list)
    response_refs: list[str] = Field(default_factory=list)
    error_message: str | None = None
    attempted_at: datetime
    delivered_at: datetime | None = None
    failure_category: str | None = None
    failure_code: str | None = None
    response_status: int | None = None
    response_details: dict | None = None


class SourceAlertAcknowledgmentRecordRead(BaseModel):
    acknowledgment_id: UUID
    source_id: UUID
    source_name: str
    alert_key: str
    triggered_at: datetime
    acknowledged_by: str
    note: str | None = None
    acknowledged_at: datetime


class SourceAlertDeliverySummaryRead(BaseModel):
    total_count: int
    delivered_count: int
    failed_count: int
    unique_source_count: int
    unique_alert_key_count: int


class SourceAlertAcknowledgmentSummaryRead(BaseModel):
    total_count: int
    unique_source_count: int
    unique_alert_key_count: int
    unique_operator_count: int


class SourceAlertSourceSummaryRead(BaseModel):
    source_id: UUID
    source_name: str
    delivery_count: int
    failed_delivery_count: int
    acknowledgment_count: int


class SourceAlertSeveritySummaryRead(BaseModel):
    severity: str
    delivery_count: int
    failed_delivery_count: int


class SourceAlertDeliveryModeSummaryRead(BaseModel):
    delivery_mode: str
    total_count: int
    delivered_count: int
    failed_count: int


class SourceAlertFailureCategorySummaryRead(BaseModel):
    failure_category: str
    failed_count: int


class SourceAlertFailureCodeSummaryRead(BaseModel):
    failure_code: str
    failure_category: str | None = None
    failed_count: int


class SourceAlertKeySummaryRead(BaseModel):
    alert_key: str
    delivery_count: int
    failed_delivery_count: int
    acknowledgment_count: int


class SourceAlertOperatorSummaryRead(BaseModel):
    acknowledged_by: str
    acknowledgment_count: int


class SourceAlertHistorySummaryRead(BaseModel):
    lookback_hours: int
    window_start: datetime
    as_of: datetime
    delivery_summary: SourceAlertDeliverySummaryRead
    acknowledgment_summary: SourceAlertAcknowledgmentSummaryRead
    by_source: list[SourceAlertSourceSummaryRead] = Field(default_factory=list)
    by_severity: list[SourceAlertSeveritySummaryRead] = Field(default_factory=list)
    by_delivery_mode: list[SourceAlertDeliveryModeSummaryRead] = Field(default_factory=list)
    by_failure_category: list[SourceAlertFailureCategorySummaryRead] = Field(default_factory=list)
    by_failure_code: list[SourceAlertFailureCodeSummaryRead] = Field(default_factory=list)
    by_alert_key: list[SourceAlertKeySummaryRead] = Field(default_factory=list)
    by_operator: list[SourceAlertOperatorSummaryRead] = Field(default_factory=list)


class SourceAlertRead(BaseModel):
    source_id: UUID
    source_name: str
    alert_key: str
    alert_type: str
    severity: str
    current_status: str | None = None
    consecutive_failures: int = 0
    triggered_at: datetime
    last_seen_at: datetime
    next_retry_at: datetime | None = None
    message: str
    metadata: dict = Field(default_factory=dict)
    last_delivery: SourceAlertDeliveryAuditRead | None = None
    acknowledgment: SourceAlertAcknowledgmentRead | None = None


class SourceDashboardSummaryRead(BaseModel):
    total_sources: int
    active_sources: int
    due_sources: int
    queued_sources: int
    running_sources: int
    failed_sources: int
    retrying_sources: int
    alerting_sources: int


class SourceProblemItemRead(BaseModel):
    source_id: UUID
    source_name: str
    country: str | None = None
    is_active: bool
    is_due: bool
    due_reason: str | None = None
    last_crawl_status: str | None = None
    last_crawled_at: datetime | None = None
    next_crawl_at: datetime | None = None
    next_retry_at: datetime | None = None
    consecutive_failures: int = 0
    active_alert_count: int = 0
    active_alert_keys: list[str] = Field(default_factory=list)
    last_error: str | None = None


class RecentCrawlRunRead(BaseModel):
    run_id: UUID
    source_id: UUID
    source_name: str
    status: str
    attempt_no: int
    error_message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class SourceDashboardRead(BaseModel):
    summary: SourceDashboardSummaryRead
    active_alerts: list[SourceAlertRead] = Field(default_factory=list)
    problem_sources: list[SourceProblemItemRead] = Field(default_factory=list)
    recent_runs: list[RecentCrawlRunRead] = Field(default_factory=list)
