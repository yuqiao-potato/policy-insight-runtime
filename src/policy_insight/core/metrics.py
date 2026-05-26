from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager

import sqlalchemy as sa
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)
from sqlalchemy.orm import Session

from policy_insight.domain.enums import ApprovalStatus, EventState
from policy_insight.models.event import PolicyEvent
from policy_insight.models.ops import ApprovalTask, OutboxEvent

METRICS_REGISTRY = CollectorRegistry(auto_describe=True)

HTTP_REQUESTS_TOTAL = Counter(
    "policy_insight_http_requests_total",
    "Total HTTP requests served by the API.",
    labelnames=("method", "path", "status"),
    registry=METRICS_REGISTRY,
)
HTTP_REQUEST_DURATION_SECONDS = Histogram(
    "policy_insight_http_request_duration_seconds",
    "HTTP request duration in seconds.",
    labelnames=("method", "path"),
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
    registry=METRICS_REGISTRY,
)
TASK_RUNS_TOTAL = Counter(
    "policy_insight_task_runs_total",
    "Total Celery task runs.",
    labelnames=("task_name", "status"),
    registry=METRICS_REGISTRY,
)
TASK_DURATION_SECONDS = Histogram(
    "policy_insight_task_duration_seconds",
    "Celery task duration in seconds.",
    labelnames=("task_name",),
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0),
    registry=METRICS_REGISTRY,
)
METRICS_REFRESH_FAILURES_TOTAL = Counter(
    "policy_insight_metrics_refresh_failures_total",
    "Total metrics refresh failures before scraping.",
    registry=METRICS_REGISTRY,
)
OUTBOX_EVENTS = Gauge(
    "policy_insight_outbox_events",
    "Current outbox events grouped by event name and status.",
    labelnames=("event_name", "status"),
    registry=METRICS_REGISTRY,
)
PENDING_APPROVAL_TASKS = Gauge(
    "policy_insight_pending_approval_tasks",
    "Current pending approval task count.",
    registry=METRICS_REGISTRY,
)
EVENTS_BY_STATE = Gauge(
    "policy_insight_events_by_state",
    "Current event count grouped by lifecycle state.",
    labelnames=("state",),
    registry=METRICS_REGISTRY,
)
REVIEW_QUEUE_EVENTS = Gauge(
    "policy_insight_review_queue_events",
    "Current event count waiting in the manual review queue.",
    registry=METRICS_REGISTRY,
)
LLM_PROVIDER_CALLS_TOTAL = Counter(
    "policy_insight_llm_provider_calls_total",
    "Total provider-level LLM calls grouped by call type, provider, role, and outcome.",
    labelnames=("call_type", "provider", "provider_role", "outcome"),
    registry=METRICS_REGISTRY,
)
LLM_PROVIDER_FALLBACK_TOTAL = Counter(
    "policy_insight_llm_provider_fallback_total",
    "Total LLM provider failovers from primary to fallback providers.",
    labelnames=("call_type", "from_provider", "to_provider"),
    registry=METRICS_REGISTRY,
)
LLM_PROVIDER_CIRCUIT_OPEN = Gauge(
    "policy_insight_llm_provider_circuit_open",
    "Whether the provider circuit breaker is currently open.",
    labelnames=("provider", "provider_role"),
    registry=METRICS_REGISTRY,
)
QA_REQUESTS_TOTAL = Counter(
    "policy_insight_qa_requests_total",
    "Total QA answer requests grouped by provider, retrieval mode, LLM usage, and status.",
    labelnames=("provider", "retrieval_mode", "used_llm", "status"),
    registry=METRICS_REGISTRY,
)
QA_REQUEST_DURATION_SECONDS = Histogram(
    "policy_insight_qa_request_duration_seconds",
    "QA answer request duration in seconds.",
    labelnames=("provider", "used_llm"),
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 20.0, 30.0),
    registry=METRICS_REGISTRY,
)
QA_CITATIONS_RETURNED = Histogram(
    "policy_insight_qa_citations_returned",
    "Number of citation groups returned by QA answers.",
    labelnames=("used_llm",),
    buckets=(1, 2, 3, 5, 8, 13, 21),
    registry=METRICS_REGISTRY,
)
APPROVAL_CARD_ACTIONS_TOTAL = Counter(
    "policy_insight_approval_card_actions_total",
    "Total Lark approval card actions grouped by outcome and decision.",
    labelnames=("outcome_status", "decision"),
    registry=METRICS_REGISTRY,
)
NORMALIZATION_COUNTRY_LOCK_ACQUIRE_TOTAL = Counter(
    "policy_insight_normalization_country_lock_acquire_total",
    "Total normalization country lock acquisition attempts grouped by country and outcome.",
    labelnames=("country", "outcome"),
    registry=METRICS_REGISTRY,
)
NORMALIZATION_COUNTRY_LOCK_HELD = Gauge(
    "policy_insight_normalization_country_lock_held",
    "Whether a normalization country lock is currently held.",
    labelnames=("country",),
    registry=METRICS_REGISTRY,
)

REVIEW_QUEUE_STATES = (
    EventState.VALIDATION_FAILED,
    EventState.NEEDS_REANALYSIS,
    EventState.ERROR,
)


def _metric_label(value: object) -> str:
    if hasattr(value, "value"):
        return str(value.value)
    return str(value)


def record_http_request(
    *,
    method: str,
    path: str,
    status_code: int,
    duration_seconds: float,
) -> None:
    status = str(status_code)
    HTTP_REQUESTS_TOTAL.labels(
        method=method.upper(),
        path=path,
        status=status,
    ).inc()
    HTTP_REQUEST_DURATION_SECONDS.labels(
        method=method.upper(),
        path=path,
    ).observe(max(duration_seconds, 0.0))


@contextmanager
def track_task_metrics(task_name: str) -> Iterator[None]:
    started_at = time.perf_counter()
    status = "success"
    try:
        yield
    except Exception:
        status = "error"
        raise
    finally:
        duration_seconds = time.perf_counter() - started_at
        TASK_RUNS_TOTAL.labels(task_name=task_name, status=status).inc()
        TASK_DURATION_SECONDS.labels(task_name=task_name).observe(max(duration_seconds, 0.0))


def record_metrics_refresh_failure() -> None:
    METRICS_REFRESH_FAILURES_TOTAL.inc()


def record_llm_provider_call(
    *,
    call_type: str,
    provider: str,
    provider_role: str,
    outcome: str,
) -> None:
    LLM_PROVIDER_CALLS_TOTAL.labels(
        call_type=call_type,
        provider=provider,
        provider_role=provider_role,
        outcome=outcome,
    ).inc()


def record_llm_provider_fallback(
    *,
    call_type: str,
    from_provider: str,
    to_provider: str,
) -> None:
    LLM_PROVIDER_FALLBACK_TOTAL.labels(
        call_type=call_type,
        from_provider=from_provider,
        to_provider=to_provider,
    ).inc()


def set_llm_provider_circuit_open(
    *,
    provider: str,
    provider_role: str,
    is_open: bool,
) -> None:
    LLM_PROVIDER_CIRCUIT_OPEN.labels(
        provider=provider,
        provider_role=provider_role,
    ).set(1 if is_open else 0)


def record_qa_request(
    *,
    provider: str,
    retrieval_mode: str,
    used_llm: bool,
    status: str,
    duration_seconds: float,
    citation_count: int,
) -> None:
    used_llm_label = "true" if used_llm else "false"
    QA_REQUESTS_TOTAL.labels(
        provider=provider,
        retrieval_mode=retrieval_mode,
        used_llm=used_llm_label,
        status=status,
    ).inc()
    QA_REQUEST_DURATION_SECONDS.labels(
        provider=provider,
        used_llm=used_llm_label,
    ).observe(max(duration_seconds, 0.0))
    QA_CITATIONS_RETURNED.labels(used_llm=used_llm_label).observe(max(citation_count, 0))


def record_approval_card_action(*, outcome_status: str, decision: str | None = None) -> None:
    normalized_outcome = str(outcome_status or "unknown")
    normalized_decision = str(decision or "unknown")
    APPROVAL_CARD_ACTIONS_TOTAL.labels(
        outcome_status=normalized_outcome,
        decision=normalized_decision,
    ).inc()


def record_normalization_country_lock_acquire(*, country: str, outcome: str) -> None:
    NORMALIZATION_COUNTRY_LOCK_ACQUIRE_TOTAL.labels(country=country, outcome=outcome).inc()


def set_normalization_country_lock_held(*, country: str, is_held: bool) -> None:
    NORMALIZATION_COUNTRY_LOCK_HELD.labels(country=country).set(1 if is_held else 0)


def refresh_operational_metrics(session: Session) -> None:
    OUTBOX_EVENTS.clear()
    rows = session.execute(
        sa.select(
            OutboxEvent.event_name,
            OutboxEvent.status,
            sa.func.count().label("event_count"),
        ).group_by(OutboxEvent.event_name, OutboxEvent.status)
    ).all()
    for event_name, status, event_count in rows:
        OUTBOX_EVENTS.labels(
            event_name=str(event_name),
            status=_metric_label(status),
        ).set(int(event_count or 0))

    EVENTS_BY_STATE.clear()
    state_rows = session.execute(
        sa.select(
            PolicyEvent.current_state,
            sa.func.count().label("event_count"),
        )
        .where(PolicyEvent.deleted_at.is_(None))
        .group_by(PolicyEvent.current_state)
    ).all()
    for current_state, event_count in state_rows:
        EVENTS_BY_STATE.labels(state=_metric_label(current_state)).set(int(event_count or 0))

    pending_count = session.scalar(
        sa.select(sa.func.count())
        .select_from(ApprovalTask)
        .where(ApprovalTask.status == ApprovalStatus.PENDING)
    )
    PENDING_APPROVAL_TASKS.set(int(pending_count or 0))

    review_queue_count = session.scalar(
        sa.select(sa.func.count())
        .select_from(PolicyEvent)
        .where(PolicyEvent.deleted_at.is_(None))
        .where(
            sa.or_(
                PolicyEvent.current_state.in_(list(REVIEW_QUEUE_STATES)),
                PolicyEvent.knowledge_conflict.is_(True),
            )
        )
    )
    REVIEW_QUEUE_EVENTS.set(int(review_queue_count or 0))


def render_metrics() -> bytes:
    return generate_latest(METRICS_REGISTRY)


__all__ = [
    "CONTENT_TYPE_LATEST",
    "record_http_request",
    "record_approval_card_action",
    "record_normalization_country_lock_acquire",
    "record_qa_request",
    "record_llm_provider_call",
    "record_llm_provider_fallback",
    "record_metrics_refresh_failure",
    "refresh_operational_metrics",
    "render_metrics",
    "set_normalization_country_lock_held",
    "set_llm_provider_circuit_open",
    "track_task_metrics",
]
