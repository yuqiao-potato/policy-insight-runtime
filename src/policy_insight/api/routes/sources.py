from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, status

from policy_insight.api.deps import OpsAccessDep, SessionDep
from policy_insight.domain.enums import CountryCode, JobStatus
from policy_insight.schemas.source import (
    CrawlDispatchResponse,
    CrawlEnqueueResponse,
    SourceCrawlRunRead,
    SourceCreate,
    SourceRead,
    SourceSeedResponse,
    SourceStatusUpdate,
)
from policy_insight.schemas.source_ops import (
    RecentCrawlRunRead,
    SourceAlertAcknowledgeRequest,
    SourceAlertAcknowledgmentRead,
    SourceAlertAcknowledgmentRecordRead,
    SourceAlertDeliveryRecordRead,
    SourceAlertHistorySummaryRead,
    SourceAlertRead,
    SourceDashboardRead,
)
from policy_insight.services.crawl_scheduler_service import (
    get_source_crawl_runtime,
    mark_source_crawl_queued,
    schedule_due_crawls,
)
from policy_insight.services.crawler_service import list_source_crawl_runs
from policy_insight.services.source_ops_service import (
    acknowledge_source_alert,
    get_source_alert_history_summary,
    get_source_dashboard,
    list_recent_crawl_runs,
    list_source_alert_acknowledgment_records,
    list_source_alert_delivery_records,
    list_source_alerts,
)
from policy_insight.services.source_seed_service import seed_default_sources
from policy_insight.services.source_service import (
    create_source,
    get_source,
    list_sources,
    update_source_status,
)
from policy_insight.workers.tasks import crawl_source as crawl_source_task

router = APIRouter()


def _build_source_read(source) -> SourceRead:
    runtime = get_source_crawl_runtime(source)
    return SourceRead.model_validate(
        {
            **SourceRead.model_validate(source).model_dump(),
            "is_due": runtime.is_due,
            "next_crawl_at": runtime.next_crawl_at,
            "due_reason": runtime.due_reason,
            "next_retry_at": runtime.next_retry_at,
            "consecutive_failures": runtime.consecutive_failures,
        }
    )


@router.get("/", response_model=list[SourceRead])
def list_registered_sources(
    session: SessionDep,
    _access: OpsAccessDep,
    active_only: Annotated[bool | None, Query()] = None,
    country: Annotated[CountryCode | None, Query()] = None,
) -> list[SourceRead]:
    return [
        _build_source_read(source)
        for source in list_sources(session, active_only=active_only, country=country)
    ]


@router.post("/seed", response_model=SourceSeedResponse)
def seed_registered_sources(
    session: SessionDep,
    _access: OpsAccessDep,
    force_update: Annotated[bool, Query()] = False,
) -> SourceSeedResponse:
    result = seed_default_sources(session, force_update=force_update)
    return SourceSeedResponse(**result.__dict__)


@router.post("/", response_model=SourceRead, status_code=status.HTTP_201_CREATED)
def create_registered_source(
    session: SessionDep,
    _access: OpsAccessDep,
    payload: SourceCreate,
) -> SourceRead:
    return _build_source_read(create_source(session, payload))


@router.post(
    "/dispatch-due-crawls",
    response_model=CrawlDispatchResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def dispatch_due_source_crawls(
    session: SessionDep,
    _access: OpsAccessDep,
    limit: Annotated[int | None, Query(ge=1, le=100)] = None,
) -> CrawlDispatchResponse:
    result = schedule_due_crawls(session, limit=limit)
    for item in result.queued_sources:
        crawl_source_task.delay(item.source_id, item.run_token)
    return CrawlDispatchResponse.model_validate(result.to_dict())


@router.get("/dashboard", response_model=SourceDashboardRead)
def get_registered_source_dashboard(
    session: SessionDep,
    _access: OpsAccessDep,
    country: Annotated[CountryCode | None, Query()] = None,
    crawl_status: Annotated[str | None, Query()] = None,
    due_only: Annotated[bool | None, Query()] = None,
    severity: Annotated[str | None, Query()] = None,
    alert_type: Annotated[str | None, Query()] = None,
    run_status: Annotated[JobStatus | None, Query()] = None,
    active_alert_limit: Annotated[int | None, Query(ge=1, le=100)] = None,
    active_alert_offset: Annotated[int, Query(ge=0)] = 0,
    active_alert_sort_by: Annotated[
        Literal["severity", "source_name", "triggered_at", "consecutive_failures"],
        Query(),
    ] = "severity",
    active_alert_sort_order: Annotated[Literal["asc", "desc"], Query()] = "desc",
    recent_runs_limit: Annotated[int, Query(ge=1, le=100)] = 10,
    recent_runs_offset: Annotated[int, Query(ge=0)] = 0,
    recent_runs_sort_by: Annotated[
        Literal["created_at", "started_at", "finished_at", "attempt_no", "status", "source_name"],
        Query(),
    ] = "created_at",
    recent_runs_sort_order: Annotated[Literal["asc", "desc"], Query()] = "desc",
    problem_source_limit: Annotated[int, Query(ge=1, le=100)] = 10,
    problem_source_offset: Annotated[int, Query(ge=0)] = 0,
    problem_source_sort_by: Annotated[
        Literal["risk", "source_name", "consecutive_failures", "next_retry_at"],
        Query(),
    ] = "risk",
    problem_source_sort_order: Annotated[Literal["asc", "desc"], Query()] = "desc",
) -> SourceDashboardRead:
    return SourceDashboardRead.model_validate(
        get_source_dashboard(
            session,
            country=country.value if country is not None else None,
            crawl_status=crawl_status,
            due_only=due_only,
            severity=severity,
            alert_type=alert_type,
            run_status=run_status,
            active_alert_limit=active_alert_limit,
            active_alert_offset=active_alert_offset,
            active_alert_sort_by=active_alert_sort_by,
            active_alert_sort_order=active_alert_sort_order,
            recent_runs_limit=recent_runs_limit,
            recent_runs_offset=recent_runs_offset,
            recent_runs_sort_by=recent_runs_sort_by,
            recent_runs_sort_order=recent_runs_sort_order,
            problem_source_limit=problem_source_limit,
            problem_source_offset=problem_source_offset,
            problem_source_sort_by=problem_source_sort_by,
            problem_source_sort_order=problem_source_sort_order,
        ).to_dict()
    )


@router.get("/alerts", response_model=list[SourceAlertRead])
def list_registered_source_alerts(
    session: SessionDep,
    _access: OpsAccessDep,
    source_id: Annotated[UUID | None, Query()] = None,
    country: Annotated[CountryCode | None, Query()] = None,
    severity: Annotated[str | None, Query()] = None,
    alert_type: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    sort_by: Annotated[
        Literal["severity", "source_name", "triggered_at", "consecutive_failures"],
        Query(),
    ] = "severity",
    sort_order: Annotated[Literal["asc", "desc"], Query()] = "desc",
) -> list[SourceAlertRead]:
    return [
        SourceAlertRead.model_validate(item.to_dict())
        for item in list_source_alerts(
            session,
            source_id=source_id,
            country=country.value if country is not None else None,
            severity=severity,
            alert_type=alert_type,
            limit=limit,
            offset=offset,
            sort_by=sort_by,
            sort_order=sort_order,
        )
    ]


@router.get("/alerts/summary", response_model=SourceAlertHistorySummaryRead)
def get_registered_source_alert_history_summary(
    session: SessionDep,
    _access: OpsAccessDep,
    source_id: Annotated[UUID | None, Query()] = None,
    country: Annotated[CountryCode | None, Query()] = None,
    alert_key: Annotated[str | None, Query()] = None,
    delivered: Annotated[bool | None, Query()] = None,
    delivery_mode: Annotated[str | None, Query()] = None,
    notification_reason: Annotated[str | None, Query()] = None,
    failure_category: Annotated[str | None, Query()] = None,
    failure_code: Annotated[str | None, Query()] = None,
    severity: Annotated[str | None, Query()] = None,
    acknowledged_by: Annotated[str | None, Query()] = None,
    lookback_hours: Annotated[int, Query(ge=1, le=24 * 30)] = 24,
    top_n: Annotated[int, Query(ge=1, le=50)] = 10,
) -> SourceAlertHistorySummaryRead:
    return SourceAlertHistorySummaryRead.model_validate(
        get_source_alert_history_summary(
            session,
            source_id=source_id,
            country=country.value if country is not None else None,
            alert_key=alert_key,
            delivered=delivered,
            delivery_mode=delivery_mode,
            notification_reason=notification_reason,
            failure_category=failure_category,
            failure_code=failure_code,
            severity=severity,
            acknowledged_by=acknowledged_by,
            lookback_hours=lookback_hours,
            top_n=top_n,
        ).to_dict()
    )


@router.get("/alerts/deliveries", response_model=list[SourceAlertDeliveryRecordRead])
def list_registered_source_alert_deliveries(
    session: SessionDep,
    _access: OpsAccessDep,
    source_id: Annotated[UUID | None, Query()] = None,
    country: Annotated[CountryCode | None, Query()] = None,
    alert_key: Annotated[str | None, Query()] = None,
    delivered: Annotated[bool | None, Query()] = None,
    delivery_mode: Annotated[str | None, Query()] = None,
    notification_reason: Annotated[str | None, Query()] = None,
    event_name: Annotated[str | None, Query()] = None,
    failure_category: Annotated[str | None, Query()] = None,
    failure_code: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    sort_by: Annotated[
        Literal["attempted_at", "delivered_at", "triggered_at", "attempt_no", "source_name"],
        Query(),
    ] = "attempted_at",
    sort_order: Annotated[Literal["asc", "desc"], Query()] = "desc",
) -> list[SourceAlertDeliveryRecordRead]:
    return [
        SourceAlertDeliveryRecordRead.model_validate(item.to_dict())
        for item in list_source_alert_delivery_records(
            session,
            source_id=source_id,
            country=country.value if country is not None else None,
            alert_key=alert_key,
            delivered=delivered,
            delivery_mode=delivery_mode,
            notification_reason=notification_reason,
            event_name=event_name,
            failure_category=failure_category,
            failure_code=failure_code,
            limit=limit,
            offset=offset,
            sort_by=sort_by,
            sort_order=sort_order,
        )
    ]


@router.get(
    "/alerts/acknowledgments",
    response_model=list[SourceAlertAcknowledgmentRecordRead],
)
def list_registered_source_alert_acknowledgments(
    session: SessionDep,
    _access: OpsAccessDep,
    source_id: Annotated[UUID | None, Query()] = None,
    country: Annotated[CountryCode | None, Query()] = None,
    alert_key: Annotated[str | None, Query()] = None,
    acknowledged_by: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    sort_by: Annotated[
        Literal["acknowledged_at", "triggered_at", "source_name"],
        Query(),
    ] = "acknowledged_at",
    sort_order: Annotated[Literal["asc", "desc"], Query()] = "desc",
) -> list[SourceAlertAcknowledgmentRecordRead]:
    return [
        SourceAlertAcknowledgmentRecordRead.model_validate(item.to_dict())
        for item in list_source_alert_acknowledgment_records(
            session,
            source_id=source_id,
            country=country.value if country is not None else None,
            alert_key=alert_key,
            acknowledged_by=acknowledged_by,
            limit=limit,
            offset=offset,
            sort_by=sort_by,
            sort_order=sort_order,
        )
    ]


@router.post("/alerts/{source_id}/acknowledge", response_model=SourceAlertAcknowledgmentRead)
def acknowledge_registered_source_alert(
    session: SessionDep,
    _access: OpsAccessDep,
    source_id: UUID,
    payload: SourceAlertAcknowledgeRequest,
) -> SourceAlertAcknowledgmentRead:
    return SourceAlertAcknowledgmentRead.model_validate(
        acknowledge_source_alert(
            session,
            source_id,
            alert_key=payload.alert_key,
            acknowledged_by=payload.acknowledged_by,
            note=payload.note,
        ).to_dict()
    )


@router.get("/crawl-runs", response_model=list[RecentCrawlRunRead])
def list_registered_crawl_runs(
    session: SessionDep,
    _access: OpsAccessDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    source_id: Annotated[UUID | None, Query()] = None,
    status: Annotated[JobStatus | None, Query()] = None,
    country: Annotated[CountryCode | None, Query()] = None,
    sort_by: Annotated[
        Literal["created_at", "started_at", "finished_at", "attempt_no", "status", "source_name"],
        Query(),
    ] = "created_at",
    sort_order: Annotated[Literal["asc", "desc"], Query()] = "desc",
) -> list[RecentCrawlRunRead]:
    return [
        RecentCrawlRunRead.model_validate(item.to_dict())
        for item in list_recent_crawl_runs(
            session,
            limit=limit,
            offset=offset,
            source_id=source_id,
            status=status,
            country=country.value if country is not None else None,
            sort_by=sort_by,
            sort_order=sort_order,
        )
    ]


@router.get("/{source_id}", response_model=SourceRead)
def get_registered_source(
    session: SessionDep,
    _access: OpsAccessDep,
    source_id: UUID,
) -> SourceRead:
    return _build_source_read(get_source(session, source_id))


@router.get("/{source_id}/crawl-runs", response_model=list[SourceCrawlRunRead])
def list_registered_source_crawl_runs(
    session: SessionDep,
    _access: OpsAccessDep,
    source_id: UUID,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[SourceCrawlRunRead]:
    return list_source_crawl_runs(session, source_id, limit=limit)


@router.post(
    "/{source_id}/crawl", response_model=CrawlEnqueueResponse, status_code=status.HTTP_202_ACCEPTED
)
def enqueue_source_crawl(
    session: SessionDep,
    _access: OpsAccessDep,
    source_id: UUID,
) -> CrawlEnqueueResponse:
    result = mark_source_crawl_queued(session, source_id)
    if not result.already_queued:
        crawl_source_task.delay(result.source_id, result.run_token)
    return CrawlEnqueueResponse(
        source_id=source_id,
        status=result.status,
        task_name="policy_insight.tasks.crawl_source",
        already_queued=result.already_queued,
        run_token=result.run_token,
        queued_at=result.queued_at,
        due_reason=result.due_reason,
    )


@router.patch("/{source_id}/status", response_model=SourceRead)
def patch_source_status(
    session: SessionDep,
    _access: OpsAccessDep,
    source_id: UUID,
    payload: SourceStatusUpdate,
) -> SourceRead:
    return _build_source_read(update_source_status(session, source_id, is_active=payload.is_active))
