from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status

from policy_insight.api.deps import OpsAccessDep, SessionDep
from policy_insight.domain.enums import EventState
from policy_insight.integrations.lark import (
    get_lark_runtime_status,
    probe_lark_connection,
)
from policy_insight.integrations.llm import (
    force_open_llm_circuit_breakers,
    get_llm_resilience_status,
    probe_llm_connection,
    reset_llm_circuit_breakers,
)
from policy_insight.schemas.ops import (
    AgentSelfHealRequest,
    AgentSelfHealResponse,
    AgentSelfImprovementRequest,
    AgentSelfImprovementResponse,
    AgentTracePanelRead,
    AnalysisReplayRequest,
    ApprovalReadinessRead,
    CleaningReplayRequest,
    KnowledgeRebuildRequest,
    KnowledgeRebuildResponse,
    LarkProbeResponse,
    LarkRuntimeStatusRead,
    LLMCircuitBreakerForceOpenRequest,
    LLMCircuitBreakerForceOpenResponse,
    LLMCircuitBreakerResetResponse,
    LLMProbeRequest,
    LLMProbeResponse,
    LLMResilienceStatusRead,
    ManualOperationAuditRead,
    ManualOperationAuditSummaryRead,
    NormalizationReplayRequest,
    NotificationReplayRequest,
    OpsDiagnosticsRead,
    OutboxRequeueRequest,
    OutboxRequeueResponse,
    PipelineReplayResponse,
    PolicyStatsSnapshotRead,
    QARecentTraceRead,
    QdrantRebuildRequest,
    QdrantRebuildResponse,
    ReportBackfillRequest,
    ReportBackfillResponse,
    SourceCoverageDiagnosticsRead,
    SourceHardeningReplayRequest,
    SourceHardeningReplayResponse,
)
from policy_insight.schemas.pagination import OffsetPageRead
from policy_insight.services.agent_autonomy_service import (
    run_agent_self_heal,
    run_agent_self_improvement,
)
from policy_insight.services.approval_service import (
    enrich_approval_readiness_with_recent_activity,
    get_approval_readiness,
)
from policy_insight.services.bitable_sync_service import probe_bitable_schema
from policy_insight.services.harness_service import build_harness_snapshot
from policy_insight.services.knowledge_ops_service import rebuild_event_knowledge
from policy_insight.services.manual_audit_service import (
    count_manual_operation_audits,
    get_manual_operation_audit_summary,
    list_manual_operation_audits,
    record_manual_operation,
)
from policy_insight.services.outbox_ops_service import requeue_outbox_events
from policy_insight.services.pipeline_ops_service import (
    backfill_report_snapshots,
    build_source_hardening_replay_plan,
    replay_article_normalization,
    replay_cleaning_pipeline,
    replay_event_analysis,
    replay_event_notifications,
)
from policy_insight.services.policy_stats_service import get_policy_stats_snapshot
from policy_insight.services.qa_service import (
    get_qa_usage_summary,
    list_recent_qa_traces,
    list_recent_qa_traces_window,
)
from policy_insight.services.qdrant_ops_service import rebuild_qdrant_vectors
from policy_insight.services.quality_governance_service import build_quality_governance_snapshot
from policy_insight.services.source_diagnostics_service import get_source_coverage_diagnostics
from policy_insight.workers.tasks import (
    analyze_event as analyze_event_task,
)
from policy_insight.workers.tasks import (
    clean_raw_content as clean_raw_content_task,
)
from policy_insight.workers.tasks import (
    normalize_article as normalize_article_task,
)
from policy_insight.workers.tasks import (
    notify_event as notify_event_task,
)

router = APIRouter(prefix="/ops")


def _single_resource_id(values: list) -> object | None:
    return values[0] if len(values) == 1 else None


def _serialize_model_like(item: object) -> dict:
    if hasattr(item, "to_dict"):
        return item.to_dict()
    if hasattr(item, "model_dump"):
        return item.model_dump(mode="json")
    if isinstance(item, dict):
        return item
    return vars(item)


def _apply_pipeline_replay_dispatch(
    result,
    *,
    dry_run: bool,
    dispatch,
):
    result.dry_run = dry_run
    if dry_run:
        result.dispatched_count = 0
        result.dispatched_ids = []
        return result

    dispatched_ids = []
    for item_id in result.queued_ids:
        dispatch(str(item_id))
        dispatched_ids.append(item_id)
    result.dispatched_ids = dispatched_ids
    result.dispatched_count = len(dispatched_ids)
    return result


@router.get("/manual-audits", response_model=OffsetPageRead[ManualOperationAuditRead])
def list_manual_audits(
    session: SessionDep,
    _access: OpsAccessDep,
    operation_type: Annotated[str | None, Query()] = None,
    operator_id: Annotated[str | None, Query()] = None,
    auth_mode: Annotated[str | None, Query()] = None,
    resource_type: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OffsetPageRead[ManualOperationAuditRead]:
    return OffsetPageRead[ManualOperationAuditRead].model_validate(
        {
            "items": [
                ManualOperationAuditRead.model_validate(item)
                for item in list_manual_operation_audits(
                    session,
                    operation_type=operation_type,
                    operator_id=operator_id,
                    auth_mode=auth_mode,
                    resource_type=resource_type,
                    limit=limit,
                    offset=offset,
                )
            ],
            "total": count_manual_operation_audits(
                session,
                operation_type=operation_type,
                operator_id=operator_id,
                auth_mode=auth_mode,
                resource_type=resource_type,
            ),
            "limit": limit,
            "offset": offset,
        }
    )


@router.get("/manual-audits/summary", response_model=ManualOperationAuditSummaryRead)
def get_manual_audits_summary(
    session: SessionDep,
    _access: OpsAccessDep,
    operation_type: Annotated[str | None, Query()] = None,
    operator_id: Annotated[str | None, Query()] = None,
    auth_mode: Annotated[str | None, Query()] = None,
    resource_type: Annotated[str | None, Query()] = None,
    lookback_hours: Annotated[int, Query(ge=1, le=24 * 30)] = 24,
    top_n: Annotated[int, Query(ge=1, le=50)] = 10,
) -> ManualOperationAuditSummaryRead:
    return ManualOperationAuditSummaryRead.model_validate(
        get_manual_operation_audit_summary(
            session,
            operation_type=operation_type,
            operator_id=operator_id,
            auth_mode=auth_mode,
            resource_type=resource_type,
            lookback_hours=lookback_hours,
            top_n=top_n,
        ).to_dict()
    )


@router.get("/lark/status", response_model=LarkRuntimeStatusRead)
def get_lark_status(_access: OpsAccessDep) -> LarkRuntimeStatusRead:
    return LarkRuntimeStatusRead.model_validate(get_lark_runtime_status().to_dict())


@router.get(
    "/lark/approval-readiness",
    response_model=ApprovalReadinessRead,
    include_in_schema=False,
)
def get_lark_approval_readiness(
    session: SessionDep,
    _access: OpsAccessDep,
) -> ApprovalReadinessRead:
    payload = enrich_approval_readiness_with_recent_activity(
        session,
        get_approval_readiness(),
    )
    return ApprovalReadinessRead.model_validate(payload)


@router.get("/qa/recent-traces", response_model=list[QARecentTraceRead])
def get_recent_qa_traces(
    session: SessionDep,
    _access: OpsAccessDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    provider: Annotated[str | None, Query()] = None,
    country: Annotated[str | None, Query()] = None,
    skill: Annotated[str | None, Query()] = None,
    channel: Annotated[str | None, Query()] = None,
    fallback_only: Annotated[bool, Query()] = False,
    start_at: Annotated[datetime | None, Query()] = None,
    end_at: Annotated[datetime | None, Query()] = None,
) -> list[QARecentTraceRead]:
    country_enum = None
    if country:
        from policy_insight.domain.enums import CountryCode

        country_enum = CountryCode(country.upper())
    rows = list_recent_qa_traces(
        session,
        limit=limit,
        offset=offset,
        provider=provider,
        country=country_enum,
        skill=skill,
        channel=channel,
        fallback_only=fallback_only,
        start_at=start_at,
        end_at=end_at,
    )
    return [QARecentTraceRead.model_validate(_serialize_model_like(item)) for item in rows]


@router.get("/agent/trace-panel", response_model=AgentTracePanelRead)
def get_agent_trace_panel(
    session: SessionDep,
    _access: OpsAccessDep,
    trace_limit: Annotated[int, Query(ge=1, le=100)] = 20,
    days: Annotated[int, Query(ge=1, le=30)] = 7,
) -> AgentTracePanelRead:
    recent_trace_window = list_recent_qa_traces_window(
        session,
        limit=trace_limit,
    )
    recent_traces = [
        QARecentTraceRead.model_validate(_serialize_model_like(item))
        for item in recent_trace_window.traces
    ]
    usage = get_qa_usage_summary(session, days=days)
    by_skill: dict[str, int] = {}
    by_country: dict[str, int] = {}
    for trace in recent_traces:
        trace_payload = _serialize_model_like(trace)
        agent_trace = dict(trace_payload.get("agent_trace") or {})
        skill_name = str(agent_trace.get("selected_skill") or "-")
        by_skill[skill_name] = by_skill.get(skill_name, 0) + 1
        for country in list(trace_payload.get("countries") or []):
            by_country[str(country)] = by_country.get(str(country), 0) + 1
    return AgentTracePanelRead.model_validate(
        {
            "recent_traces": [trace.model_dump(mode="json") for trace in recent_traces],
            "recent_traces_meta": _serialize_model_like(recent_trace_window.meta),
            "by_skill": [
                {"skill_name": skill_name, "count": count}
                for skill_name, count in sorted(
                    by_skill.items(),
                    key=lambda item: (-item[1], item[0]),
                )
            ],
            "by_country": [
                {"country": country, "count": count}
                for country, count in sorted(
                    by_country.items(),
                    key=lambda item: (-item[1], item[0]),
                )
            ],
            "by_provider": [_serialize_model_like(item) for item in usage.by_provider],
            "by_retrieval_mode": [
                _serialize_model_like(item) for item in usage.by_retrieval_mode
            ],
            "timeline": [_serialize_model_like(item) for item in usage.daily_usage],
            "total_requests": usage.total_requests,
            "successful_requests": usage.successful_requests,
            "llm_requests": usage.llm_requests,
            "heuristic_requests": usage.heuristic_requests,
            "retrieval_fallback_requests": usage.retrieval_fallback_requests,
            "answer_fallback_requests": usage.answer_fallback_requests,
            "average_latency_ms": usage.average_latency_ms,
            "average_citation_count": usage.average_citation_count,
        }
    )


@router.get("/sources/coverage", response_model=SourceCoverageDiagnosticsRead)
def get_source_coverage(
    session: SessionDep,
    _access: OpsAccessDep,
) -> SourceCoverageDiagnosticsRead:
    return SourceCoverageDiagnosticsRead.model_validate(
        get_source_coverage_diagnostics(session).to_dict()
    )


@router.get("/policy-stats", response_model=PolicyStatsSnapshotRead)
def get_policy_stats(
    session: SessionDep,
    _access: OpsAccessDep,
    window_days: Annotated[int, Query(ge=1, le=366)] = 30,
) -> PolicyStatsSnapshotRead:
    return PolicyStatsSnapshotRead.model_validate(
        get_policy_stats_snapshot(session, window_days=window_days).to_dict()
    )


@router.post("/agent/self-improvement", response_model=AgentSelfImprovementResponse)
def run_ops_agent_self_improvement(
    session: SessionDep,
    access: OpsAccessDep,
    payload: AgentSelfImprovementRequest,
) -> AgentSelfImprovementResponse:
    response = AgentSelfImprovementResponse.model_validate(
        run_agent_self_improvement(
            session,
            lookback_hours=payload.lookback_hours,
            max_traces=payload.max_traces,
            max_manual_reviews=payload.max_manual_reviews,
            persist_memory=payload.persist_memory,
        ).to_dict()
    )
    record_manual_operation(
        session,
        operation_type="ops.agent.self_improvement",
        operator_id=access.operator_id,
        auth_mode=access.auth_mode,
        resource_type="agent_runtime",
        payload_snapshot=payload.model_dump(mode="json"),
        result_summary=response.model_dump(mode="json"),
    )
    session.commit()
    return response


@router.post("/agent/self-heal", response_model=AgentSelfHealResponse)
def run_ops_agent_self_heal(
    session: SessionDep,
    access: OpsAccessDep,
    payload: AgentSelfHealRequest,
) -> AgentSelfHealResponse:
    response = AgentSelfHealResponse.model_validate(
        run_agent_self_heal(
            session,
            dry_run=payload.dry_run,
            fix_llm_circuit_breakers=payload.fix_llm_circuit_breakers,
            fix_bitable_schema=payload.fix_bitable_schema,
            fix_safe_outbox_backlog=payload.fix_safe_outbox_backlog,
            outbox_limit_per_event=payload.outbox_limit_per_event,
        ).to_dict()
    )
    record_manual_operation(
        session,
        operation_type="ops.agent.self_heal",
        operator_id=access.operator_id,
        auth_mode=access.auth_mode,
        resource_type="agent_runtime",
        payload_snapshot=payload.model_dump(mode="json"),
        result_summary=response.model_dump(mode="json"),
    )
    session.commit()
    return response


@router.get("/diagnostics", response_model=OpsDiagnosticsRead)
def get_ops_diagnostics(
    session: SessionDep,
    _access: OpsAccessDep,
    trace_limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> OpsDiagnosticsRead:
    recent_trace_window = list_recent_qa_traces_window(session, limit=trace_limit)
    bitable_probe = probe_bitable_schema()
    llm_resilience = get_llm_resilience_status().to_dict()
    manual_summary = get_manual_operation_audit_summary(
        session,
        lookback_hours=24,
        top_n=10,
    ).to_dict()
    source_coverage = get_source_coverage_diagnostics(session).to_dict()
    policy_stats = get_policy_stats_snapshot(session, window_days=30).to_dict()
    quality_governance = build_quality_governance_snapshot(session).to_dict()
    return OpsDiagnosticsRead.model_validate(
        {
            "qa_recent_traces": [
                _serialize_model_like(item) for item in recent_trace_window.traces
            ],
            "qa_recent_traces_meta": _serialize_model_like(recent_trace_window.meta),
            "manual_audit_summary": manual_summary,
            "bitable": bitable_probe,
            "llm_resilience": llm_resilience,
            "source_coverage": source_coverage,
            "policy_stats": policy_stats,
            "quality_governance": quality_governance,
        }
    )


@router.get("/harness", response_model=dict[str, Any])
def get_harness_snapshot(
    session: SessionDep,
    _access: OpsAccessDep,
    trace_limit: Annotated[int, Query(ge=1, le=50)] = 10,
    usage_days: Annotated[int, Query(ge=1, le=30)] = 7,
    probe_lark_live: bool = False,
    probe_llm_live: bool = False,
) -> dict[str, Any]:
    snapshot = build_harness_snapshot(
        session,
        trace_limit=trace_limit,
        usage_days=usage_days,
        probe_lark=probe_lark_live,
        probe_llm=probe_llm_live,
    )
    return snapshot.to_dict()


@router.post("/lark/probe", response_model=LarkProbeResponse)
def probe_lark(
    session: SessionDep,
    access: OpsAccessDep,
) -> LarkProbeResponse:
    response = LarkProbeResponse.model_validate(probe_lark_connection())
    record_manual_operation(
        session,
        operation_type="ops.lark.probe",
        operator_id=access.operator_id,
        auth_mode=access.auth_mode,
        resource_type="lark_app",
        result_status="succeeded" if response.ok else "failed",
        payload_snapshot={},
        result_summary=response.model_dump(mode="json"),
    )
    session.commit()
    return response


@router.get("/llm/resilience", response_model=LLMResilienceStatusRead)
def get_llm_resilience(_access: OpsAccessDep) -> LLMResilienceStatusRead:
    return LLMResilienceStatusRead.model_validate(get_llm_resilience_status().to_dict())


@router.post("/llm/probe", response_model=LLMProbeResponse)
def probe_llm(
    session: SessionDep,
    access: OpsAccessDep,
    payload: LLMProbeRequest,
) -> LLMProbeResponse:
    response = LLMProbeResponse.model_validate(probe_llm_connection(payload.message))
    record_manual_operation(
        session,
        operation_type="ops.llm.probe",
        operator_id=access.operator_id,
        auth_mode=access.auth_mode,
        resource_type="llm_provider",
        result_status="succeeded" if response.ok else "failed",
        payload_snapshot=payload.model_dump(mode="json"),
        result_summary=response.model_dump(mode="json"),
    )
    session.commit()
    return response


@router.post(
    "/llm/circuit-breakers/force-open",
    response_model=LLMCircuitBreakerForceOpenResponse,
)
def force_open_llm_circuits(
    session: SessionDep,
    access: OpsAccessDep,
    payload: LLMCircuitBreakerForceOpenRequest,
) -> LLMCircuitBreakerForceOpenResponse:
    result = force_open_llm_circuit_breakers(
        roles=list(payload.roles),
        duration_seconds=payload.duration_seconds,
    )
    status_payload = LLMResilienceStatusRead.model_validate(
        get_llm_resilience_status().to_dict()
    )
    response = LLMCircuitBreakerForceOpenResponse(
        opened_count=int(result.get("opened_count") or 0),
        duration_seconds=int(result.get("duration_seconds") or payload.duration_seconds),
        opened=list(result.get("opened") or []),
        status=status_payload,
    )
    record_manual_operation(
        session,
        operation_type="ops.llm.circuit_breakers.force_open",
        operator_id=access.operator_id,
        auth_mode=access.auth_mode,
        resource_type="llm_provider",
        result_status="succeeded" if response.opened_count > 0 else "failed",
        payload_snapshot=payload.model_dump(mode="json"),
        result_summary=response.model_dump(mode="json"),
    )
    session.commit()
    return response


@router.post("/llm/circuit-breakers/reset", response_model=LLMCircuitBreakerResetResponse)
def reset_llm_circuits(
    session: SessionDep,
    access: OpsAccessDep,
) -> LLMCircuitBreakerResetResponse:
    reset_count = reset_llm_circuit_breakers()
    status_payload = LLMResilienceStatusRead.model_validate(
        get_llm_resilience_status().to_dict()
    )
    response = LLMCircuitBreakerResetResponse(
        reset_count=reset_count,
        status=status_payload,
    )
    record_manual_operation(
        session,
        operation_type="ops.llm.circuit_breakers.reset",
        operator_id=access.operator_id,
        auth_mode=access.auth_mode,
        resource_type="llm_provider",
        payload_snapshot={},
        result_summary=response.model_dump(mode="json"),
    )
    session.commit()
    return response


@router.post("/outbox/requeue", response_model=OutboxRequeueResponse)
def requeue_outbox(
    session: SessionDep,
    access: OpsAccessDep,
    payload: OutboxRequeueRequest,
) -> OutboxRequeueResponse:
    result = requeue_outbox_events(
        session,
        event_ids=payload.event_ids,
        event_name=payload.event_name,
        aggregate_type=payload.aggregate_type,
        aggregate_id=payload.aggregate_id,
        statuses=payload.statuses,
        limit=payload.limit,
        reset_attempt_count=payload.reset_attempt_count,
    )
    response = OutboxRequeueResponse.model_validate(result.to_dict())
    record_manual_operation(
        session,
        operation_type="ops.outbox.requeue",
        operator_id=access.operator_id,
        auth_mode=access.auth_mode,
        resource_type=payload.aggregate_type or "outbox_event",
        resource_id=payload.aggregate_id or _single_resource_id(payload.event_ids),
        payload_snapshot=payload.model_dump(mode="json"),
        result_summary=response.model_dump(mode="json"),
    )
    session.commit()
    return response


@router.post("/qdrant/rebuild", response_model=QdrantRebuildResponse)
def rebuild_qdrant(
    session: SessionDep,
    access: OpsAccessDep,
    payload: QdrantRebuildRequest,
) -> QdrantRebuildResponse:
    result = rebuild_qdrant_vectors(
        session,
        target=payload.target,
        article_ids=payload.article_ids,
        event_ids=payload.event_ids,
        limit=payload.limit,
    )
    response = QdrantRebuildResponse.model_validate(result.to_dict())
    record_manual_operation(
        session,
        operation_type="ops.qdrant.rebuild",
        operator_id=access.operator_id,
        auth_mode=access.auth_mode,
        resource_type=payload.target,
        resource_id=_single_resource_id(payload.event_ids or payload.article_ids),
        payload_snapshot=payload.model_dump(mode="json"),
        result_summary=response.model_dump(mode="json"),
    )
    session.commit()
    return response


@router.post("/knowledge/rebuild", response_model=KnowledgeRebuildResponse)
def rebuild_knowledge(
    session: SessionDep,
    access: OpsAccessDep,
    payload: KnowledgeRebuildRequest,
) -> KnowledgeRebuildResponse:
    result = rebuild_event_knowledge(
        session,
        event_ids=payload.event_ids,
        states=[EventState(value) for value in payload.states],
        limit=payload.limit,
    )
    response = KnowledgeRebuildResponse.model_validate(result.to_dict())
    record_manual_operation(
        session,
        operation_type="ops.knowledge.rebuild",
        operator_id=access.operator_id,
        auth_mode=access.auth_mode,
        resource_type="policy_event",
        resource_id=_single_resource_id(payload.event_ids),
        payload_snapshot=payload.model_dump(mode="json"),
        result_summary=response.model_dump(mode="json"),
    )
    session.commit()
    return response


@router.post("/pipeline/cleaning/replay", response_model=PipelineReplayResponse)
def replay_cleaning(
    session: SessionDep,
    access: OpsAccessDep,
    payload: CleaningReplayRequest,
) -> PipelineReplayResponse:
    result = replay_cleaning_pipeline(
        session,
        raw_content_ids=payload.raw_content_ids,
        source_id=payload.source_id,
        article_states=payload.article_states,
        window_start=payload.window_start,
        window_end=payload.window_end,
        limit=payload.limit,
        preview_limit=payload.preview_limit,
    )
    _apply_pipeline_replay_dispatch(
        result,
        dry_run=payload.dry_run,
        dispatch=clean_raw_content_task.delay,
    )
    response = PipelineReplayResponse.model_validate(result.to_dict())
    record_manual_operation(
        session,
        operation_type="ops.pipeline.cleaning.replay",
        operator_id=access.operator_id,
        auth_mode=access.auth_mode,
        resource_type="raw_content",
        resource_id=_single_resource_id(payload.raw_content_ids),
        payload_snapshot=payload.model_dump(mode="json"),
        result_summary=response.model_dump(mode="json"),
    )
    session.commit()
    return response


@router.post("/pipeline/normalization/replay", response_model=PipelineReplayResponse)
def replay_normalization(
    session: SessionDep,
    access: OpsAccessDep,
    payload: NormalizationReplayRequest,
) -> PipelineReplayResponse:
    result = replay_article_normalization(
        session,
        article_ids=payload.article_ids,
        source_id=payload.source_id,
        states=payload.states,
        window_start=payload.window_start,
        window_end=payload.window_end,
        limit=payload.limit,
        reset_state_to_matching=payload.reset_state_to_matching,
        dry_run=payload.dry_run,
        preview_limit=payload.preview_limit,
    )
    _apply_pipeline_replay_dispatch(
        result,
        dry_run=payload.dry_run,
        dispatch=normalize_article_task.delay,
    )
    response = PipelineReplayResponse.model_validate(result.to_dict())
    record_manual_operation(
        session,
        operation_type="ops.pipeline.normalization.replay",
        operator_id=access.operator_id,
        auth_mode=access.auth_mode,
        resource_type="cleaned_article",
        resource_id=_single_resource_id(payload.article_ids),
        payload_snapshot=payload.model_dump(mode="json"),
        result_summary=response.model_dump(mode="json"),
    )
    session.commit()
    return response


@router.post("/pipeline/analysis/replay", response_model=PipelineReplayResponse)
def replay_analysis(
    session: SessionDep,
    access: OpsAccessDep,
    payload: AnalysisReplayRequest,
) -> PipelineReplayResponse:
    result = replay_event_analysis(
        session,
        event_ids=payload.event_ids,
        states=payload.states,
        window_start=payload.window_start,
        window_end=payload.window_end,
        limit=payload.limit,
        target_state=EventState(payload.target_state),
        dry_run=payload.dry_run,
        preview_limit=payload.preview_limit,
    )
    _apply_pipeline_replay_dispatch(
        result,
        dry_run=payload.dry_run,
        dispatch=analyze_event_task.delay,
    )
    response = PipelineReplayResponse.model_validate(result.to_dict())
    record_manual_operation(
        session,
        operation_type="ops.pipeline.analysis.replay",
        operator_id=access.operator_id,
        auth_mode=access.auth_mode,
        resource_type="policy_event",
        resource_id=_single_resource_id(payload.event_ids),
        payload_snapshot=payload.model_dump(mode="json"),
        result_summary=response.model_dump(mode="json"),
    )
    session.commit()
    return response


@router.post("/pipeline/notification/replay", response_model=PipelineReplayResponse)
def replay_notifications(
    session: SessionDep,
    access: OpsAccessDep,
    payload: NotificationReplayRequest,
) -> PipelineReplayResponse:
    result = replay_event_notifications(
        session,
        event_ids=payload.event_ids,
        states=payload.states,
        window_start=payload.window_start,
        window_end=payload.window_end,
        limit=payload.limit,
        preview_limit=payload.preview_limit,
    )
    _apply_pipeline_replay_dispatch(
        result,
        dry_run=payload.dry_run,
        dispatch=notify_event_task.delay,
    )
    response = PipelineReplayResponse.model_validate(result.to_dict())
    record_manual_operation(
        session,
        operation_type="ops.pipeline.notification.replay",
        operator_id=access.operator_id,
        auth_mode=access.auth_mode,
        resource_type="policy_event",
        resource_id=_single_resource_id(payload.event_ids),
        payload_snapshot=payload.model_dump(mode="json"),
        result_summary=response.model_dump(mode="json"),
    )
    session.commit()
    return response


@router.post(
    "/sources/{source_id}/hardening-replay",
    response_model=SourceHardeningReplayResponse,
)
def source_hardening_replay(
    session: SessionDep,
    access: OpsAccessDep,
    source_id: UUID,
    payload: SourceHardeningReplayRequest,
) -> SourceHardeningReplayResponse:
    try:
        plan = build_source_hardening_replay_plan(
            session,
            source_id=source_id,
            stages=payload.stages,
            article_states=payload.article_states,
            normalization_states=payload.normalization_states,
            analysis_states=payload.analysis_states,
            notification_states=payload.notification_states,
            window_start=payload.window_start,
            window_end=payload.window_end,
            limit_per_stage=payload.limit_per_stage,
            reset_state_to_matching=payload.reset_state_to_matching,
            analysis_target_state=EventState(payload.analysis_target_state),
            dry_run=payload.dry_run,
            preview_limit=payload.preview_limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    dispatchers = {
        "cleaning": clean_raw_content_task.delay,
        "normalization": normalize_article_task.delay,
        "analysis": analyze_event_task.delay,
        "notification": notify_event_task.delay,
    }
    for stage_result in plan.stages:
        _apply_pipeline_replay_dispatch(
            stage_result,
            dry_run=payload.dry_run,
            dispatch=dispatchers[stage_result.stage],
        )

    response = SourceHardeningReplayResponse.model_validate(
        {
            **plan.to_dict(),
            "dry_run": payload.dry_run,
            "total_matched_count": sum(item.matched_count for item in plan.stages),
            "total_queued_count": sum(item.queued_count for item in plan.stages),
            "total_dispatched_count": sum(item.dispatched_count for item in plan.stages),
            "total_updated_state_count": sum(item.updated_state_count for item in plan.stages),
            "total_skipped_count": sum(item.skipped_count for item in plan.stages),
        }
    )
    record_manual_operation(
        session,
        operation_type="ops.sources.hardening.replay",
        operator_id=access.operator_id,
        auth_mode=access.auth_mode,
        resource_type="source",
        resource_id=source_id,
        payload_snapshot=payload.model_dump(mode="json"),
        result_summary=response.model_dump(mode="json"),
    )
    session.commit()
    return response


@router.post("/reports/backfill", response_model=ReportBackfillResponse)
def backfill_reports(
    session: SessionDep,
    access: OpsAccessDep,
    payload: ReportBackfillRequest,
) -> ReportBackfillResponse:
    result = backfill_report_snapshots(
        session,
        report_type=payload.report_type,
        start_date=payload.start_date,
        end_date=payload.end_date,
        force=payload.force,
        generation_trigger=payload.generation_trigger,
    )
    response = ReportBackfillResponse.model_validate(result.to_dict())
    record_manual_operation(
        session,
        operation_type="ops.reports.backfill",
        operator_id=access.operator_id,
        auth_mode=access.auth_mode,
        resource_type="report_snapshot",
        resource_id=(response.items[0].report_id if len(response.items) == 1 else None),
        payload_snapshot=payload.model_dump(mode="json"),
        result_summary=response.model_dump(mode="json"),
    )
    session.commit()
    return response
