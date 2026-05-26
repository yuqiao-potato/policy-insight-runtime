from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from policy_insight.domain.enums import ArticleState, EventState, OutboxStatus, ReportType


class OutboxRequeueRequest(BaseModel):
    event_ids: list[UUID] = Field(default_factory=list)
    event_name: str | None = None
    aggregate_type: str | None = None
    aggregate_id: UUID | None = None
    statuses: list[OutboxStatus] = Field(
        default_factory=lambda: [OutboxStatus.FAILED, OutboxStatus.DEAD_LETTER]
    )
    limit: int = Field(default=50, ge=1, le=500)
    reset_attempt_count: bool = False


class OutboxRequeueResponse(BaseModel):
    matched_count: int
    requeued_count: int
    updated_ids: list[UUID] = Field(default_factory=list)
    previous_status_counts: dict[str, int] = Field(default_factory=dict)
    available_at: datetime
    reset_attempt_count: bool


class QdrantRebuildRequest(BaseModel):
    target: Literal["articles", "events", "all"] = "all"
    article_ids: list[UUID] = Field(default_factory=list)
    event_ids: list[UUID] = Field(default_factory=list)
    limit: int = Field(default=100, ge=1, le=500)


class QdrantRebuildItemResponse(BaseModel):
    requested_count: int
    rebuilt_count: int
    failed_count: int
    rebuilt_ids: list[UUID] = Field(default_factory=list)
    failed_ids: list[str] = Field(default_factory=list)


class QdrantRebuildResponse(BaseModel):
    target: str
    articles: QdrantRebuildItemResponse | None = None
    events: QdrantRebuildItemResponse | None = None
    executed_at: datetime


class KnowledgeRebuildRequest(BaseModel):
    event_ids: list[UUID] = Field(default_factory=list)
    states: list[Literal["validated", "notified", "confirmed"]] = Field(
        default_factory=lambda: ["validated", "notified", "confirmed"]
    )
    limit: int = Field(default=100, ge=1, le=500)


class KnowledgeRebuildResponse(BaseModel):
    matched_count: int
    processed_count: int
    synced_count: int
    skipped_count: int
    no_fact_count: int
    conflict_event_count: int
    total_conflict_count: int
    failed_count: int
    processed_event_ids: list[UUID] = Field(default_factory=list)
    conflict_event_ids: list[UUID] = Field(default_factory=list)
    failed_event_ids: list[str] = Field(default_factory=list)
    executed_at: datetime


class PipelineReplayPreviewItemRead(BaseModel):
    entity_type: str
    entity_id: UUID
    source_id: UUID | None = None
    current_state: str | None = None
    title: str | None = None
    url: str | None = None
    summary: str | None = None
    timestamp: datetime | None = None
    metadata: dict = Field(default_factory=dict)


class PipelineReplayPreviewFacetRead(BaseModel):
    key: str
    count: int


class PipelineReplayPreviewSummaryRead(BaseModel):
    total_count: int
    by_entity_type: list[PipelineReplayPreviewFacetRead] = Field(default_factory=list)
    by_source_id: list[PipelineReplayPreviewFacetRead] = Field(default_factory=list)
    by_current_state: list[PipelineReplayPreviewFacetRead] = Field(default_factory=list)
    by_country: list[PipelineReplayPreviewFacetRead] = Field(default_factory=list)
    by_relevance_label: list[PipelineReplayPreviewFacetRead] = Field(default_factory=list)
    by_impact_rating: list[PipelineReplayPreviewFacetRead] = Field(default_factory=list)
    by_policy_type: list[PipelineReplayPreviewFacetRead] = Field(default_factory=list)


class PipelineReplayResponse(BaseModel):
    stage: str
    matched_count: int
    queued_count: int
    updated_state_count: int
    dry_run: bool = False
    dispatched_count: int = 0
    preview_count: int = 0
    queued_ids: list[UUID] = Field(default_factory=list)
    dispatched_ids: list[UUID] = Field(default_factory=list)
    updated_state_ids: list[UUID] = Field(default_factory=list)
    skipped_count: int
    skipped_ids: list[str] = Field(default_factory=list)
    preview_items: list[PipelineReplayPreviewItemRead] = Field(default_factory=list)
    preview_summary: PipelineReplayPreviewSummaryRead = Field(
        default_factory=lambda: PipelineReplayPreviewSummaryRead(total_count=0)
    )
    queued_at: datetime


class ReplayWindowRequest(BaseModel):
    window_start: datetime | None = None
    window_end: datetime | None = None
    dry_run: bool = False
    preview_limit: int = Field(default=5, ge=0, le=20)

    @model_validator(mode="after")
    def validate_window_range(self) -> ReplayWindowRequest:
        if self.window_start and self.window_end and self.window_start > self.window_end:
            raise ValueError("window_start must be on or before window_end")
        return self


class CleaningReplayRequest(ReplayWindowRequest):
    raw_content_ids: list[UUID] = Field(default_factory=list)
    source_id: UUID | None = None
    article_states: list[ArticleState] = Field(default_factory=list)
    limit: int = Field(default=50, ge=1, le=500)


class NormalizationReplayRequest(ReplayWindowRequest):
    article_ids: list[UUID] = Field(default_factory=list)
    source_id: UUID | None = None
    states: list[ArticleState] = Field(default_factory=list)
    limit: int = Field(default=50, ge=1, le=500)
    reset_state_to_matching: bool = False


class AnalysisReplayRequest(ReplayWindowRequest):
    event_ids: list[UUID] = Field(default_factory=list)
    states: list[EventState] = Field(default_factory=list)
    limit: int = Field(default=50, ge=1, le=500)
    target_state: Literal["pending_analysis", "needs_reanalysis"] = (
        EventState.NEEDS_REANALYSIS.value
    )


class NotificationReplayRequest(ReplayWindowRequest):
    event_ids: list[UUID] = Field(default_factory=list)
    states: list[EventState] = Field(default_factory=list)
    limit: int = Field(default=50, ge=1, le=500)


class SourceHardeningReplayRequest(ReplayWindowRequest):
    stages: list[Literal["cleaning", "normalization", "analysis", "notification"]] = Field(
        default_factory=lambda: ["cleaning", "normalization", "analysis", "notification"]
    )
    article_states: list[ArticleState] = Field(default_factory=list)
    normalization_states: list[ArticleState] = Field(default_factory=list)
    analysis_states: list[EventState] = Field(default_factory=list)
    notification_states: list[EventState] = Field(default_factory=list)
    limit_per_stage: int = Field(default=50, ge=1, le=500)
    reset_state_to_matching: bool = False
    analysis_target_state: Literal["pending_analysis", "needs_reanalysis"] = (
        EventState.NEEDS_REANALYSIS.value
    )


class SourceHardeningReplayResponse(BaseModel):
    source_id: UUID
    source_name: str
    dry_run: bool
    stage_count: int
    source_event_count: int
    source_event_ids: list[UUID] = Field(default_factory=list)
    source_event_preview_items: list[PipelineReplayPreviewItemRead] = Field(default_factory=list)
    source_event_preview_summary: PipelineReplayPreviewSummaryRead = Field(
        default_factory=lambda: PipelineReplayPreviewSummaryRead(total_count=0)
    )
    total_matched_count: int
    total_queued_count: int
    total_dispatched_count: int
    total_updated_state_count: int
    total_skipped_count: int
    stages: list[PipelineReplayResponse] = Field(default_factory=list)
    executed_at: datetime


class ReportBackfillRequest(BaseModel):
    report_type: ReportType
    start_date: date
    end_date: date
    force: bool = False
    generation_trigger: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def validate_date_range(self) -> ReportBackfillRequest:
        if self.start_date > self.end_date:
            raise ValueError("start_date must be on or before end_date")
        return self


class ReportBackfillItemResponse(BaseModel):
    report_id: UUID
    report_type: ReportType
    window_start: date
    window_end: date
    status: str
    generated_at: datetime


class ReportBackfillResponse(BaseModel):
    report_type: ReportType
    requested_window_count: int
    created_count: int
    updated_count: int
    reused_count: int
    failed_count: int
    items: list[ReportBackfillItemResponse] = Field(default_factory=list)
    failed_windows: list[str] = Field(default_factory=list)
    executed_at: datetime


class LLMProviderRuntimeStatusRead(BaseModel):
    role: str
    provider: str
    model: str
    configured: bool
    api_key_configured: bool
    base_url_configured: bool
    circuit_open: bool
    consecutive_failures: int
    opened_until: datetime | None = None


class LLMResilienceStatusRead(BaseModel):
    fallback_enabled: bool
    circuit_breaker_enabled: bool
    degraded_processing_enabled: bool
    failure_threshold: int
    recovery_seconds: int
    providers: list[LLMProviderRuntimeStatusRead] = Field(default_factory=list)


class LLMCircuitBreakerResetResponse(BaseModel):
    reset_count: int
    status: LLMResilienceStatusRead


class LLMCircuitBreakerForceOpenRequest(BaseModel):
    roles: list[Literal["primary", "fallback"]] = Field(default_factory=lambda: ["primary"])
    duration_seconds: int = Field(default=300, ge=1, le=3600)


class LLMCircuitBreakerForceOpenItemRead(BaseModel):
    role: str
    provider: str
    model: str
    opened_until: datetime


class LLMCircuitBreakerForceOpenResponse(BaseModel):
    opened_count: int
    duration_seconds: int
    opened: list[LLMCircuitBreakerForceOpenItemRead] = Field(default_factory=list)
    status: LLMResilienceStatusRead


class LLMProbeRequest(BaseModel):
    message: str = Field(default="policy_insight health probe", min_length=1, max_length=240)


class LLMProbeResponse(BaseModel):
    ok: bool
    provider: str | None = None
    provider_role: str | None = None
    model: str | None = None
    used_fallback_provider: bool = False
    degraded: bool = False
    error: str | None = None
    response: dict[str, Any] = Field(default_factory=dict)
    attempts: list[dict[str, Any]] = Field(default_factory=list)
    skipped: list[dict[str, Any]] = Field(default_factory=list)


class LarkRuntimeStatusRead(BaseModel):
    app_credentials_ready: bool
    app_id_configured: bool
    app_secret_configured: bool
    bot_token_configured: bool
    verification_token_configured: bool
    encrypt_key_configured: bool
    bitable_app_token_configured: bool
    bitable_table_id_configured: bool
    approval_code_configured: bool
    approval_user_id_configured: bool
    approval_open_id_configured: bool
    approval_approver_node_id_configured: bool
    approval_form_widget_ids_configured: bool
    approval_approver_id_type: str
    notification_ready: bool
    approval_ready: bool
    approval_routing_ready: bool
    callback_verification_ready: bool
    callback_signature_ready: bool
    bitable_ready: bool
    missing_for_notification: list[str] = Field(default_factory=list)
    missing_for_approval: list[str] = Field(default_factory=list)
    missing_for_approval_routing: list[str] = Field(default_factory=list)
    missing_for_callback: list[str] = Field(default_factory=list)
    missing_for_bitable: list[str] = Field(default_factory=list)


class ApprovalChecklistItemRead(BaseModel):
    key: str
    label: str
    ready: bool
    required: bool = True
    details: str | None = None


class ApprovalReadinessRead(BaseModel):
    ready_for_card: bool
    ready_for_native: bool
    routing_ready: bool
    recommended_mode: str
    configured_targets: list[str] = Field(default_factory=list)
    diagnostics: dict[str, Any] = Field(default_factory=dict)
    checks: list[ApprovalChecklistItemRead] = Field(default_factory=list)


class QARecentTraceRead(BaseModel):
    id: UUID
    created_at: datetime
    query_text: str
    countries: list[str] = Field(default_factory=list)
    provider: str | None = None
    used_llm: bool
    retrieval_mode: str
    used_retrieval_fallback: bool
    used_answer_fallback: bool
    success: bool
    citation_count: int
    latency_ms: int
    top_event_id: UUID | None = None
    error_message: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    agent_trace: dict[str, Any] = Field(default_factory=dict)


class QARecentTraceMetaRead(BaseModel):
    limit: int
    offset: int
    scanned_rows: int
    max_scan_rows: int
    batch_size: int
    matched_count: int
    returned_count: int
    truncated: bool


class OpsDiagnosticsRead(BaseModel):
    qa_recent_traces: list[QARecentTraceRead] = Field(default_factory=list)
    qa_recent_traces_meta: QARecentTraceMetaRead | None = None
    manual_audit_summary: dict[str, Any] = Field(default_factory=dict)
    bitable: dict[str, Any] = Field(default_factory=dict)
    llm_resilience: dict[str, Any] = Field(default_factory=dict)
    source_coverage: dict[str, Any] = Field(default_factory=dict)
    policy_stats: dict[str, Any] = Field(default_factory=dict)
    quality_governance: dict[str, Any] = Field(default_factory=dict)


class SourceCoverageIssueRead(BaseModel):
    source_id: str
    source_name: str
    country: str | None = None
    severity: str
    issue_type: str
    message: str
    base_url: str
    entrypoint_urls: list[str] = Field(default_factory=list)


class SourceCoverageCountryRead(BaseModel):
    country: str
    total_sources: int
    active_sources: int
    official_sources: int
    active_official_sources: int
    media_sources: int
    regulator_sources: int = 0
    government_sources: int = 0
    tax_sources: int = 0
    fallback_sources: int = 0
    missing_official_coverage: bool
    misconfigured_sources: int


class SourceCoverageDiagnosticsRead(BaseModel):
    generated_count: int
    countries: list[SourceCoverageCountryRead] = Field(default_factory=list)
    issues: list[SourceCoverageIssueRead] = Field(default_factory=list)


class PolicyStatsFacetRead(BaseModel):
    key: str
    count: int


class PolicyStatsSnapshotRead(BaseModel):
    window_days: int
    as_of: datetime
    total_events: int
    by_country: list[PolicyStatsFacetRead] = Field(default_factory=list)
    by_policy_type: list[PolicyStatsFacetRead] = Field(default_factory=list)
    by_impact_rating: list[PolicyStatsFacetRead] = Field(default_factory=list)
    by_state: list[PolicyStatsFacetRead] = Field(default_factory=list)


class AgentTraceTimelinePointRead(BaseModel):
    date: date
    request_count: int
    llm_count: int
    retrieval_fallback_count: int
    answer_fallback_count: int
    success_count: int


class AgentTracePanelRead(BaseModel):
    recent_traces: list[QARecentTraceRead] = Field(default_factory=list)
    recent_traces_meta: QARecentTraceMetaRead | None = None
    by_skill: list[dict[str, Any]] = Field(default_factory=list)
    by_country: list[dict[str, Any]] = Field(default_factory=list)
    by_provider: list[dict[str, Any]] = Field(default_factory=list)
    by_retrieval_mode: list[dict[str, Any]] = Field(default_factory=list)
    timeline: list[AgentTraceTimelinePointRead] = Field(default_factory=list)
    total_requests: int = 0
    successful_requests: int = 0
    llm_requests: int = 0
    heuristic_requests: int = 0
    retrieval_fallback_requests: int = 0
    answer_fallback_requests: int = 0
    average_latency_ms: float = 0.0
    average_citation_count: float = 0.0


class AgentAutonomyFindingRead(BaseModel):
    key: str
    category: Literal["self_improvement", "self_heal"]
    severity: Literal["low", "medium", "high", "critical"]
    title: str
    summary: str
    recommendation: str
    evidence: dict[str, Any] = Field(default_factory=dict)
    auto_fix_available: bool = False
    proposed_fix: str | None = None


class AgentSelfImprovementRequest(BaseModel):
    lookback_hours: int = Field(default=72, ge=1, le=24 * 30)
    max_traces: int = Field(default=50, ge=1, le=200)
    max_manual_reviews: int = Field(default=50, ge=1, le=200)
    persist_memory: bool = True


class AgentSelfImprovementResponse(BaseModel):
    lookback_hours: int
    trace_count: int
    manual_review_count: int
    finding_count: int
    improvement_brief: str
    findings: list[AgentAutonomyFindingRead] = Field(default_factory=list)
    persisted_memory_id: str | None = None
    persisted_memory_kind: str | None = None
    generated_at: datetime


class AgentSelfHealActionRead(BaseModel):
    key: str
    status: Literal["proposed", "executed", "skipped", "failed", "noop"]
    description: str
    details: dict[str, Any] = Field(default_factory=dict)


class AgentSelfHealRequest(BaseModel):
    dry_run: bool = True
    fix_llm_circuit_breakers: bool = True
    fix_bitable_schema: bool = True
    fix_safe_outbox_backlog: bool = True
    outbox_limit_per_event: int = Field(default=20, ge=1, le=200)


class AgentSelfHealResponse(BaseModel):
    dry_run: bool
    finding_count: int
    action_count: int
    executed_action_count: int
    findings: list[AgentAutonomyFindingRead] = Field(default_factory=list)
    actions: list[AgentSelfHealActionRead] = Field(default_factory=list)
    diagnostics: dict[str, Any] = Field(default_factory=dict)
    generated_at: datetime


class LarkProbeResponse(BaseModel):
    ok: bool
    tenant_access_token_acquired: bool
    expire_seconds: int | None = None
    expires_at: datetime | None = None
    request_id: str | None = None
    status_code: int | None = None
    error: str | None = None
    error_category: str | None = None
    error_code: str | None = None
    response: dict[str, Any] = Field(default_factory=dict)
    status: LarkRuntimeStatusRead


class ManualOperationAuditRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    operation_type: str
    resource_type: str | None = None
    resource_id: UUID | None = None
    operator_id: str
    auth_mode: str
    result_status: str
    payload_snapshot: dict = Field(default_factory=dict)
    result_summary: dict = Field(default_factory=dict)
    created_at: datetime


class ManualAuditOperationSummaryRead(BaseModel):
    operation_type: str
    count: int


class ManualAuditOperatorSummaryRead(BaseModel):
    operator_id: str
    count: int


class ManualAuditAuthModeSummaryRead(BaseModel):
    auth_mode: str
    count: int


class ManualOperationAuditSummaryRead(BaseModel):
    lookback_hours: int
    window_start: datetime
    as_of: datetime
    total_count: int
    unique_operator_count: int
    success_count: int
    failed_count: int
    by_operation: list[ManualAuditOperationSummaryRead] = Field(default_factory=list)
    by_operator: list[ManualAuditOperatorSummaryRead] = Field(default_factory=list)
    by_auth_mode: list[ManualAuditAuthModeSummaryRead] = Field(default_factory=list)
