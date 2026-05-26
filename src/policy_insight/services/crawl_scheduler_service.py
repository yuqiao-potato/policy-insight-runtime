from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import sqlalchemy as sa
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from policy_insight.core.config import get_settings
from policy_insight.domain.enums import JobStatus
from policy_insight.models.ops import JobRun
from policy_insight.models.source import Source
from policy_insight.services.source_service import get_source, list_sources

CRAWL_STATUS_QUEUED = "queued"
CRAWL_STATUS_RUNNING = "running"
CRAWL_STATUS_SUCCEEDED = "succeeded"
CRAWL_STATUS_FAILED = "failed"
CRAWL_TRIGGER_MANUAL = "manual"
CRAWL_TRIGGER_SCHEDULED = "scheduled"
CRAWL_DUE_REASON_NEVER_CRAWLED = "never_crawled"
CRAWL_DUE_REASON_INTERVAL_ELAPSED = "interval_elapsed"
CRAWL_DUE_REASON_STUCK_RECOVERY = "stuck_recovery"
CRAWL_DUE_REASON_RETRY_BACKOFF = "retry_backoff_elapsed"
CRAWL_DUE_REASON_MANUAL = "manual"


@dataclass(slots=True)
class SourceCrawlRuntime:
    is_due: bool
    next_crawl_at: datetime | None
    due_reason: str | None
    consecutive_failures: int
    next_retry_at: datetime | None

    @property
    def attempt_no(self) -> int:
        return max(1, self.consecutive_failures + 1)


@dataclass(slots=True)
class CrawlQueueResult:
    source_id: str
    status: str
    queued_at: str
    run_token: str | None
    due_reason: str | None
    already_queued: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class CrawlDispatchResult:
    queued_source_ids: list[str]
    queued_count: int
    as_of: str
    queued_sources: list[CrawlQueueResult]

    def to_dict(self) -> dict[str, Any]:
        return {
            "queued_source_ids": self.queued_source_ids,
            "queued_count": self.queued_count,
            "as_of": self.as_of,
            "queued_sources": [item.to_dict() for item in self.queued_sources],
        }


def _source_reference_time(source: Source) -> datetime | None:
    return source.last_crawled_at or source.last_crawl_started_at or source.created_at


def _source_interval(source: Source) -> timedelta:
    interval_hours = int(source.crawl_interval_hours or 0)
    return timedelta(hours=max(interval_hours, 0))


def _source_crawl_state(source: Source) -> dict[str, Any]:
    if isinstance(source.crawl_state, dict):
        return dict(source.crawl_state)
    return {}


def _merge_crawl_state(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    merged = dict(existing)
    for key, value in incoming.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    return merged


def _parse_iso_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _retry_state(source: Source) -> dict[str, Any]:
    crawl_state = _source_crawl_state(source)
    retry_state = crawl_state.get("retry")
    if isinstance(retry_state, dict):
        return dict(retry_state)
    return {}


def _consecutive_failures(source: Source) -> int:
    value = _retry_state(source).get("consecutive_failures", 0)
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _next_retry_at(source: Source) -> datetime | None:
    return _parse_iso_datetime(_retry_state(source).get("next_retry_at"))


def _circuit_breaker_state(source: Source) -> dict[str, Any]:
    crawl_state = _source_crawl_state(source)
    circuit_state = crawl_state.get("circuit_breaker")
    if isinstance(circuit_state, dict):
        return dict(circuit_state)
    return {}


def _circuit_reopen_at(source: Source) -> datetime | None:
    return _parse_iso_datetime(_circuit_breaker_state(source).get("reopen_at"))


def build_circuit_breaker_state_after_failure(
    source: Source,
    *,
    finished_at: datetime,
    consecutive_failures: int,
) -> dict[str, Any]:
    settings = get_settings()
    threshold = max(1, int(settings.crawl_circuit_breaker_failure_threshold))
    if consecutive_failures < threshold:
        return {
            "state": "closed",
            "opened_at": None,
            "reopen_at": None,
            "failure_threshold": threshold,
            "consecutive_failures": consecutive_failures,
        }
    cooldown_minutes = max(1, int(settings.crawl_circuit_breaker_cooldown_minutes))
    reopen_at = finished_at + timedelta(minutes=cooldown_minutes)
    opened_at = _parse_iso_datetime(_circuit_breaker_state(source).get("opened_at")) or finished_at
    return {
        "state": "open",
        "opened_at": opened_at.isoformat(),
        "reopen_at": reopen_at.isoformat(),
        "failure_threshold": threshold,
        "consecutive_failures": consecutive_failures,
    }


def build_circuit_breaker_state_after_success() -> dict[str, Any]:
    settings = get_settings()
    threshold = max(1, int(settings.crawl_circuit_breaker_failure_threshold))
    return {
        "state": "closed",
        "opened_at": None,
        "reopen_at": None,
        "failure_threshold": threshold,
        "consecutive_failures": 0,
    }


def build_retry_state_after_failure(
    source: Source,
    *,
    finished_at: datetime,
    error_message: str | None,
) -> dict[str, Any]:
    settings = get_settings()
    consecutive_failures = _consecutive_failures(source) + 1
    base_minutes = max(1, int(settings.crawl_failure_backoff_base_minutes))
    max_minutes = max(base_minutes, int(settings.crawl_failure_backoff_max_minutes))
    backoff_minutes = min(base_minutes * (2 ** (consecutive_failures - 1)), max_minutes)
    next_retry_at = finished_at + timedelta(minutes=backoff_minutes)
    return {
        "consecutive_failures": consecutive_failures,
        "last_failed_at": finished_at.isoformat(),
        "next_retry_at": next_retry_at.isoformat(),
        "last_error": error_message,
        "backoff_minutes": backoff_minutes,
    }


def build_retry_state_after_success() -> dict[str, Any]:
    return {
        "consecutive_failures": 0,
        "last_failed_at": None,
        "next_retry_at": None,
        "last_error": None,
        "backoff_minutes": 0,
    }


def get_source_crawl_runtime(
    source: Source,
    *,
    as_of: datetime | None = None,
    stuck_timeout: timedelta | None = None,
) -> SourceCrawlRuntime:
    as_of = as_of or datetime.now(UTC)
    settings = get_settings()
    stuck_timeout = stuck_timeout or timedelta(minutes=settings.crawl_stuck_timeout_minutes)
    consecutive_failures = _consecutive_failures(source)
    next_retry_at = _next_retry_at(source)

    if not bool(source.is_active):
        return SourceCrawlRuntime(
            is_due=False,
            next_crawl_at=None,
            due_reason=None,
            consecutive_failures=consecutive_failures,
            next_retry_at=next_retry_at,
        )

    if (
        source.last_crawl_status in {CRAWL_STATUS_QUEUED, CRAWL_STATUS_RUNNING}
        and source.last_crawl_started_at is not None
    ):
        next_crawl_at = source.last_crawl_started_at + stuck_timeout
        is_due = source.last_crawl_started_at <= as_of - stuck_timeout
        return SourceCrawlRuntime(
            is_due=is_due,
            next_crawl_at=next_crawl_at,
            due_reason=CRAWL_DUE_REASON_STUCK_RECOVERY if is_due else None,
            consecutive_failures=consecutive_failures,
            next_retry_at=next_retry_at,
        )

    if source.last_crawl_status == CRAWL_STATUS_FAILED and next_retry_at is not None:
        reopen_at = _circuit_reopen_at(source)
        if reopen_at is not None and reopen_at > as_of:
            return SourceCrawlRuntime(
                is_due=False,
                next_crawl_at=reopen_at,
                due_reason=None,
                consecutive_failures=consecutive_failures,
                next_retry_at=next_retry_at,
            )
        return SourceCrawlRuntime(
            is_due=next_retry_at <= as_of,
            next_crawl_at=next_retry_at,
            due_reason=CRAWL_DUE_REASON_RETRY_BACKOFF if next_retry_at <= as_of else None,
            consecutive_failures=consecutive_failures,
            next_retry_at=next_retry_at,
        )

    if source.last_crawled_at is None and source.last_crawl_started_at is None:
        return SourceCrawlRuntime(
            is_due=True,
            next_crawl_at=source.created_at,
            due_reason=CRAWL_DUE_REASON_NEVER_CRAWLED,
            consecutive_failures=consecutive_failures,
            next_retry_at=next_retry_at,
        )

    reference_time = _source_reference_time(source)
    next_crawl_at = (
        reference_time + _source_interval(source) if reference_time is not None else None
    )
    is_due = next_crawl_at is None or next_crawl_at <= as_of
    return SourceCrawlRuntime(
        is_due=is_due,
        next_crawl_at=next_crawl_at,
        due_reason=CRAWL_DUE_REASON_INTERVAL_ELAPSED if is_due else None,
        consecutive_failures=consecutive_failures,
        next_retry_at=next_retry_at,
    )


def is_source_due(
    source: Source,
    *,
    as_of: datetime | None = None,
    stuck_timeout: timedelta | None = None,
) -> bool:
    runtime = get_source_crawl_runtime(source, as_of=as_of, stuck_timeout=stuck_timeout)
    return runtime.is_due


def _queue_source(
    source: Source,
    *,
    queued_at: datetime,
    trigger: str,
    due_reason: str | None,
    runtime: SourceCrawlRuntime,
) -> CrawlQueueResult:
    run_token = str(uuid4())
    source.last_crawl_started_at = queued_at
    source.last_crawl_status = CRAWL_STATUS_QUEUED
    source.last_crawl_error = None
    source.crawl_state = _merge_crawl_state(
        _source_crawl_state(source),
        {
            "dispatch": {
                "run_token": run_token,
                "queued_at": queued_at.isoformat(),
                "trigger": trigger,
                "due_reason": due_reason,
                "attempt_no": runtime.attempt_no,
                "status": CRAWL_STATUS_QUEUED,
            }
        },
    )
    return CrawlQueueResult(
        source_id=str(source.id),
        status=CRAWL_STATUS_QUEUED,
        queued_at=queued_at.isoformat(),
        run_token=run_token,
        due_reason=due_reason,
        already_queued=False,
    )


def _list_open_running_job_runs(
    session: Session,
    *,
    source_id: UUID,
) -> list[JobRun]:
    if hasattr(session, "scalars"):
        stmt = sa.select(JobRun).where(
            JobRun.job_type == "crawl_source",
            JobRun.entity_type == "source",
            JobRun.entity_id == source_id,
            JobRun.status == JobStatus.RUNNING,
        )
        return list(session.scalars(stmt).all())
    job_runs = getattr(session, "job_runs", [])
    return [
        job_run
        for job_run in job_runs
        if isinstance(job_run, JobRun)
        and job_run.job_type == "crawl_source"
        and job_run.entity_type == "source"
        and job_run.entity_id == source_id
        and job_run.status == JobStatus.RUNNING
    ]


def _recover_stale_running_source(
    session: Session,
    source: Source,
    *,
    as_of: datetime,
) -> None:
    for job_run in _list_open_running_job_runs(session, source_id=source.id):
        existing_payload = job_run.payload if isinstance(job_run.payload, dict) else {}
        job_run.status = JobStatus.FAILED
        job_run.finished_at = as_of
        job_run.error_message = "stale_run_recovered"
        job_run.payload = {
            **existing_payload,
            "recovery_reason": "stale_running_recovery",
            "recovered_at": as_of.isoformat(),
        }
        session.add(job_run)

    source.last_crawl_status = CRAWL_STATUS_FAILED
    source.last_crawl_error = "stale_run_recovered"
    source.crawl_state = _merge_crawl_state(
        _source_crawl_state(source),
        {
            "last_run": {
                "status": CRAWL_STATUS_FAILED,
                "trigger": CRAWL_TRIGGER_SCHEDULED,
                "queued_at": None,
                "started_at": (
                    source.last_crawl_started_at.isoformat()
                    if source.last_crawl_started_at is not None
                    else None
                ),
                "finished_at": as_of.isoformat(),
                "error": "stale_run_recovered",
                "recovery_reason": "stale_running_recovery",
            }
        },
    )
    session.add(source)


def mark_source_crawl_queued(
    session: Session,
    source_id: UUID,
    *,
    queued_at: datetime | None = None,
) -> CrawlQueueResult:
    source = get_source(session, source_id)
    queued_at = queued_at or datetime.now(UTC)
    if not bool(source.is_active):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Inactive source cannot be queued for crawl",
        )
    runtime = get_source_crawl_runtime(source, as_of=queued_at)
    if (
        source.last_crawl_status in {CRAWL_STATUS_QUEUED, CRAWL_STATUS_RUNNING}
        and not runtime.is_due
    ):
        return CrawlQueueResult(
            source_id=str(source.id),
            status=str(source.last_crawl_status),
            queued_at=(
                source.last_crawl_started_at.isoformat()
                if source.last_crawl_started_at is not None
                else queued_at.isoformat()
            ),
            run_token=_source_crawl_state(source).get("dispatch", {}).get("run_token"),
            due_reason=runtime.due_reason,
            already_queued=True,
        )

    if runtime.due_reason == CRAWL_DUE_REASON_STUCK_RECOVERY:
        _recover_stale_running_source(session, source, as_of=queued_at)

    due_reason = runtime.due_reason if runtime.is_due else CRAWL_DUE_REASON_MANUAL
    result = _queue_source(
        source,
        queued_at=queued_at,
        trigger=CRAWL_TRIGGER_MANUAL,
        due_reason=due_reason,
        runtime=runtime,
    )
    session.add(source)
    session.commit()
    return result


def schedule_due_crawls(
    session: Session,
    *,
    as_of: datetime | None = None,
    limit: int | None = None,
) -> CrawlDispatchResult:
    settings = get_settings()
    as_of = as_of or datetime.now(UTC)
    limit = limit or settings.crawl_schedule_batch_size
    active_sources = list_sources(session, active_only=True)
    due_sources: list[tuple[Source, SourceCrawlRuntime]] = []
    for source in active_sources:
        runtime = get_source_crawl_runtime(source, as_of=as_of)
        if runtime.is_due:
            due_sources.append((source, runtime))
    due_sources.sort(
        key=lambda item: (
            item[1].next_crawl_at or datetime.min.replace(tzinfo=UTC),
            str(item[0].name).lower(),
        )
    )
    selected_sources = due_sources[:limit]
    queued_source_ids: list[str] = []
    queued_sources: list[CrawlQueueResult] = []
    for source, runtime in selected_sources:
        if runtime.due_reason == CRAWL_DUE_REASON_STUCK_RECOVERY:
            _recover_stale_running_source(session, source, as_of=as_of)
        result = _queue_source(
            source,
            queued_at=as_of,
            trigger=CRAWL_TRIGGER_SCHEDULED,
            due_reason=runtime.due_reason,
            runtime=runtime,
        )
        session.add(source)
        queued_source_ids.append(result.source_id)
        queued_sources.append(result)
    if selected_sources:
        session.commit()

    return CrawlDispatchResult(
        queued_source_ids=queued_source_ids,
        queued_count=len(queued_source_ids),
        as_of=as_of.isoformat(),
        queued_sources=queued_sources,
    )
