from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from policy_insight.domain.enums import CrawlMethod, JobStatus
from policy_insight.models.ops import JobRun
from policy_insight.models.source import Source
from policy_insight.services.crawl_scheduler_service import (
    CRAWL_STATUS_FAILED,
    CRAWL_STATUS_RUNNING,
    CRAWL_STATUS_SUCCEEDED,
    build_circuit_breaker_state_after_failure,
    build_circuit_breaker_state_after_success,
    build_retry_state_after_failure,
    build_retry_state_after_success,
    get_source_crawl_runtime,
)
from policy_insight.services.crawlers import (
    APICrawler,
    CrawlBatch,
    PDFCrawler,
    RSSCrawler,
    WebCrawler,
)
from policy_insight.services.raw_content_service import ingest_raw_content
from policy_insight.services.source_ops_service import sync_source_crawl_alerts
from policy_insight.services.source_service import get_source


@dataclass(slots=True)
class CrawlSourceResult:
    source_id: str
    fetched_count: int
    created_count: int
    duplicate_count: int
    raw_content_ids: list[str]
    attempt_no: int = 1
    skipped: bool = False
    skip_reason: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


CRAWL_JOB_TYPE = "crawl_source"
CRAWL_QUEUE_NAME = "crawl"


def _resolve_crawler(source: Source):
    crawl_method = source.crawl_method
    if hasattr(crawl_method, "value"):
        crawl_method = crawl_method.value
    crawl_config = source.crawl_config if isinstance(source.crawl_config, dict) else {}

    if crawl_method == CrawlMethod.RSS.value:
        return RSSCrawler()

    if crawl_method == CrawlMethod.API.value:
        return APICrawler()

    content_type = str(crawl_config.get("content_type", "")).lower()
    if content_type == "pdf" or str(source.base_url).lower().endswith(".pdf"):
        return PDFCrawler()

    return WebCrawler()


def _source_crawl_state(source: Source) -> dict[str, Any]:
    if isinstance(source.crawl_state, dict):
        return source.crawl_state
    return {}


def _merge_crawl_state(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    merged = dict(existing)
    for key, value in incoming.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    return merged


def _create_job_run(
    source: Source,
    *,
    crawler_name: str,
    started_at: datetime,
    attempt_no: int,
    run_token: str | None,
    trigger: str | None,
) -> JobRun:
    return JobRun(
        job_type=CRAWL_JOB_TYPE,
        queue_name=CRAWL_QUEUE_NAME,
        entity_type="source",
        entity_id=source.id,
        attempt_no=attempt_no,
        status=JobStatus.RUNNING,
        started_at=started_at,
        payload={
            "source_id": str(source.id),
            "source_name": str(source.name),
            "crawler": crawler_name,
            "attempt_no": attempt_no,
            "run_token": run_token,
            "trigger": trigger,
        },
    )


def _finalize_job_run(
    job_run: JobRun,
    *,
    status: JobStatus,
    finished_at: datetime,
    payload: dict[str, Any],
    error_message: str | None = None,
) -> None:
    existing_payload = job_run.payload if isinstance(job_run.payload, dict) else {}
    job_run.status = status
    job_run.finished_at = finished_at
    job_run.error_message = error_message
    job_run.payload = {**existing_payload, **payload}


def _dispatch_state(source: Source) -> dict[str, Any]:
    crawl_state = _source_crawl_state(source)
    dispatch = crawl_state.get("dispatch")
    if isinstance(dispatch, dict):
        return dict(dispatch)
    return {}


def list_source_crawl_runs(
    session: Session,
    source_id: UUID,
    *,
    limit: int = 20,
) -> list[JobRun]:
    get_source(session, source_id)
    stmt = (
        sa.select(JobRun)
        .where(JobRun.job_type == CRAWL_JOB_TYPE)
        .where(JobRun.entity_type == "source")
        .where(JobRun.entity_id == source_id)
        .order_by(JobRun.created_at.desc())
        .limit(max(1, limit))
    )
    return list(session.scalars(stmt).all())


def crawl_source_and_ingest(
    session: Session,
    source_id: UUID,
    *,
    run_token: str | None = None,
) -> CrawlSourceResult:
    source = get_source(session, source_id)
    dispatch_state = _dispatch_state(source)
    if run_token is not None:
        current_token = dispatch_state.get("run_token")
        if isinstance(current_token, str) and current_token != run_token:
            runtime = get_source_crawl_runtime(source)
            return CrawlSourceResult(
                source_id=str(source.id),
                fetched_count=0,
                created_count=0,
                duplicate_count=0,
                raw_content_ids=[],
                attempt_no=runtime.attempt_no,
                skipped=True,
                skip_reason="stale_dispatch",
            )

    crawler = _resolve_crawler(source)
    started_at = datetime.now(UTC)
    runtime = get_source_crawl_runtime(source, as_of=started_at)
    attempt_no = int(dispatch_state.get("attempt_no") or runtime.attempt_no)
    trigger = (
        dispatch_state.get("trigger") if isinstance(dispatch_state.get("trigger"), str) else None
    )
    source.last_crawl_started_at = started_at
    source.last_crawl_status = CRAWL_STATUS_RUNNING
    source.last_crawl_error = None
    source.crawl_state = _merge_crawl_state(
        _source_crawl_state(source),
        {
            "dispatch": {
                "run_token": run_token or dispatch_state.get("run_token"),
                "queued_at": dispatch_state.get("queued_at"),
                "trigger": trigger,
                "due_reason": dispatch_state.get("due_reason"),
                "attempt_no": attempt_no,
                "status": CRAWL_STATUS_RUNNING,
                "started_at": started_at.isoformat(),
            }
        },
    )
    job_run = _create_job_run(
        source,
        crawler_name=type(crawler).__name__,
        started_at=started_at,
        attempt_no=attempt_no,
        run_token=run_token or dispatch_state.get("run_token"),
        trigger=trigger,
    )
    sync_source_crawl_alerts(session, source, as_of=started_at)
    session.add(source)
    session.add(job_run)
    session.commit()

    batch: CrawlBatch | list | None = None
    items: list = []
    raw_content_ids: list[str] = []
    created_count = 0
    duplicate_count = 0

    try:
        batch = crawler.crawl(source)
        items = batch.items if isinstance(batch, CrawlBatch) else list(batch)

        for item in items:
            result = ingest_raw_content(
                session,
                source_id=source.id,
                url=item.url,
                raw_html=item.raw_html,
                collected_at=item.collected_at,
                title=item.title,
                published_at=item.published_at,
                metadata=item.metadata,
            )
            if result.created:
                created_count += 1
                raw_content_ids.append(str(result.raw_content.id))
            else:
                duplicate_count += 1

        finished_at = datetime.now(UTC)
        source.last_crawled_at = finished_at
        source.last_crawl_status = CRAWL_STATUS_SUCCEEDED
        source.last_crawl_error = None
        source.crawl_state = _merge_crawl_state(
            _source_crawl_state(source),
            {
                **(batch.crawl_state if isinstance(batch, CrawlBatch) else {}),
                "circuit_breaker": build_circuit_breaker_state_after_success(),
                "retry": build_retry_state_after_success(),
                "dispatch": {
                    "run_token": run_token or dispatch_state.get("run_token"),
                    "queued_at": dispatch_state.get("queued_at"),
                    "trigger": trigger,
                    "due_reason": dispatch_state.get("due_reason"),
                    "attempt_no": attempt_no,
                    "status": CRAWL_STATUS_SUCCEEDED,
                    "started_at": started_at.isoformat(),
                    "finished_at": finished_at.isoformat(),
                },
                "last_run": {
                    "status": CRAWL_STATUS_SUCCEEDED,
                    "trigger": trigger,
                    "run_token": run_token or dispatch_state.get("run_token"),
                    "attempt_no": attempt_no,
                    "queued_at": dispatch_state.get("queued_at"),
                    "started_at": started_at.isoformat(),
                    "finished_at": finished_at.isoformat(),
                    "fetched_count": len(items),
                    "created_count": created_count,
                    "duplicate_count": duplicate_count,
                },
            },
        )
        _finalize_job_run(
            job_run,
            status=JobStatus.SUCCEEDED,
            finished_at=finished_at,
            payload={
                "fetched_count": len(items),
                "created_count": created_count,
                "duplicate_count": duplicate_count,
                "raw_content_ids": raw_content_ids,
                "attempt_no": attempt_no,
            },
        )
        sync_source_crawl_alerts(session, source, as_of=finished_at)
        session.add(source)
        session.add(job_run)
        session.commit()

        return CrawlSourceResult(
            source_id=str(source.id),
            fetched_count=len(items),
            created_count=created_count,
            duplicate_count=duplicate_count,
            raw_content_ids=raw_content_ids,
            attempt_no=attempt_no,
        )
    except Exception as exc:
        session.rollback()
        source = get_source(session, source_id)
        if hasattr(session, "get"):
            job_run = session.get(JobRun, job_run.id) or job_run
        finished_at = datetime.now(UTC)
        source.last_crawl_status = CRAWL_STATUS_FAILED
        source.last_crawl_error = str(exc)[:1000]
        retry_state = build_retry_state_after_failure(
            source,
            finished_at=finished_at,
            error_message=source.last_crawl_error,
        )
        circuit_breaker_state = build_circuit_breaker_state_after_failure(
            source,
            finished_at=finished_at,
            consecutive_failures=int(retry_state["consecutive_failures"]),
        )
        source.crawl_state = _merge_crawl_state(
            _source_crawl_state(source),
            {
                **(batch.crawl_state if isinstance(batch, CrawlBatch) else {}),
                "circuit_breaker": circuit_breaker_state,
                "retry": retry_state,
                "dispatch": {
                    "run_token": run_token or dispatch_state.get("run_token"),
                    "queued_at": dispatch_state.get("queued_at"),
                    "trigger": trigger,
                    "due_reason": dispatch_state.get("due_reason"),
                    "attempt_no": attempt_no,
                    "status": CRAWL_STATUS_FAILED,
                    "started_at": started_at.isoformat(),
                    "finished_at": finished_at.isoformat(),
                },
                "last_run": {
                    "status": CRAWL_STATUS_FAILED,
                    "trigger": trigger,
                    "run_token": run_token or dispatch_state.get("run_token"),
                    "attempt_no": attempt_no,
                    "queued_at": dispatch_state.get("queued_at"),
                    "started_at": started_at.isoformat(),
                    "finished_at": finished_at.isoformat(),
                    "fetched_count": len(items),
                    "created_count": created_count,
                    "duplicate_count": duplicate_count,
                    "error": source.last_crawl_error,
                    "next_retry_at": retry_state["next_retry_at"],
                    "consecutive_failures": retry_state["consecutive_failures"],
                },
            },
        )
        _finalize_job_run(
            job_run,
            status=JobStatus.FAILED,
            finished_at=finished_at,
            error_message=source.last_crawl_error,
            payload={
                "fetched_count": len(items),
                "created_count": created_count,
                "duplicate_count": duplicate_count,
                "raw_content_ids": raw_content_ids,
                "error": source.last_crawl_error,
                "attempt_no": attempt_no,
                "next_retry_at": retry_state["next_retry_at"],
                "consecutive_failures": retry_state["consecutive_failures"],
            },
        )
        sync_source_crawl_alerts(session, source, as_of=finished_at)
        session.add(source)
        session.add(job_run)
        session.commit()
        raise
