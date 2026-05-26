from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar
from uuid import UUID

import sqlalchemy as sa
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from policy_insight.core.config import get_settings
from policy_insight.domain.enums import JobStatus
from policy_insight.domain.events import (
    SOURCE_CRAWL_ALERT_RESOLVED,
    SOURCE_CRAWL_ALERT_TRIGGERED,
)
from policy_insight.models.ops import JobRun, SourceAlertAcknowledgment, SourceAlertDelivery
from policy_insight.models.source import Source
from policy_insight.services.crawl_scheduler_service import (
    CRAWL_DUE_REASON_STUCK_RECOVERY,
    CRAWL_STATUS_FAILED,
    CRAWL_STATUS_QUEUED,
    CRAWL_STATUS_RUNNING,
    get_source_crawl_runtime,
)
from policy_insight.services.outbox_service import enqueue_outbox_event
from policy_insight.services.source_service import get_source, list_sources

ALERT_TYPE_CRAWL_FAILURE = "crawl_failure"
ALERT_TYPE_CRAWL_STUCK = "crawl_stuck"
ALERT_TYPE_CRAWL_CIRCUIT_OPEN = "crawl_circuit_open"
ALERT_SEVERITY_WARNING = "warning"
ALERT_SEVERITY_CRITICAL = "critical"
CRAWL_JOB_TYPE = "crawl_source"
ALERT_REASON_TRIGGERED = "triggered"
ALERT_REASON_ESCALATED = "escalated"
ALERT_REASON_RESOLVED = "resolved"

_ALERT_SEVERITY_RANK = {
    ALERT_SEVERITY_CRITICAL: 2,
    ALERT_SEVERITY_WARNING: 1,
}

T = TypeVar("T")


@dataclass(slots=True)
class SourceAlertDeliveryAudit:
    delivery_id: UUID
    outbox_event_id: UUID
    delivery_mode: str
    delivered: bool
    attempt_no: int
    target_count: int
    target_ids: list[str]
    response_refs: list[str]
    notification_reason: str | None
    error_message: str | None
    attempted_at: datetime
    delivered_at: datetime | None
    failure_category: str | None = None
    failure_code: str | None = None
    response_status: int | None = None
    response_details: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SourceAlertAcknowledgmentAudit:
    acknowledgment_id: UUID
    source_id: UUID
    alert_key: str
    triggered_at: datetime
    acknowledged_by: str
    note: str | None
    acknowledged_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SourceAlertDeliveryRecord:
    delivery_id: UUID
    outbox_event_id: UUID
    source_id: UUID
    source_name: str
    alert_key: str
    event_name: str
    triggered_at: datetime
    notification_reason: str | None
    delivery_mode: str
    delivered: bool
    attempt_no: int
    target_count: int
    target_ids: list[str]
    response_refs: list[str]
    error_message: str | None
    attempted_at: datetime
    delivered_at: datetime | None
    failure_category: str | None = None
    failure_code: str | None = None
    response_status: int | None = None
    response_details: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SourceAlertAcknowledgmentRecord:
    acknowledgment_id: UUID
    source_id: UUID
    source_name: str
    alert_key: str
    triggered_at: datetime
    acknowledged_by: str
    note: str | None
    acknowledged_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SourceAlertDeliverySummary:
    total_count: int
    delivered_count: int
    failed_count: int
    unique_source_count: int
    unique_alert_key_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SourceAlertAcknowledgmentSummary:
    total_count: int
    unique_source_count: int
    unique_alert_key_count: int
    unique_operator_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SourceAlertSourceSummary:
    source_id: UUID
    source_name: str
    delivery_count: int
    failed_delivery_count: int
    acknowledgment_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SourceAlertSeveritySummary:
    severity: str
    delivery_count: int
    failed_delivery_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SourceAlertDeliveryModeSummary:
    delivery_mode: str
    total_count: int
    delivered_count: int
    failed_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SourceAlertFailureCategorySummary:
    failure_category: str
    failed_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SourceAlertFailureCodeSummary:
    failure_code: str
    failure_category: str | None
    failed_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SourceAlertKeySummary:
    alert_key: str
    delivery_count: int
    failed_delivery_count: int
    acknowledgment_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SourceAlertOperatorSummary:
    acknowledged_by: str
    acknowledgment_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SourceAlertHistorySummary:
    lookback_hours: int
    window_start: datetime
    as_of: datetime
    delivery_summary: SourceAlertDeliverySummary
    acknowledgment_summary: SourceAlertAcknowledgmentSummary
    by_source: list[SourceAlertSourceSummary]
    by_severity: list[SourceAlertSeveritySummary]
    by_delivery_mode: list[SourceAlertDeliveryModeSummary]
    by_failure_category: list[SourceAlertFailureCategorySummary]
    by_failure_code: list[SourceAlertFailureCodeSummary]
    by_alert_key: list[SourceAlertKeySummary]
    by_operator: list[SourceAlertOperatorSummary]

    def to_dict(self) -> dict[str, Any]:
        return {
            "lookback_hours": self.lookback_hours,
            "window_start": self.window_start,
            "as_of": self.as_of,
            "delivery_summary": self.delivery_summary.to_dict(),
            "acknowledgment_summary": self.acknowledgment_summary.to_dict(),
            "by_source": [item.to_dict() for item in self.by_source],
            "by_severity": [item.to_dict() for item in self.by_severity],
            "by_delivery_mode": [item.to_dict() for item in self.by_delivery_mode],
            "by_failure_category": [item.to_dict() for item in self.by_failure_category],
            "by_failure_code": [item.to_dict() for item in self.by_failure_code],
            "by_alert_key": [item.to_dict() for item in self.by_alert_key],
            "by_operator": [item.to_dict() for item in self.by_operator],
        }


@dataclass(slots=True)
class SourceAlert:
    source_id: UUID
    source_name: str
    alert_key: str
    alert_type: str
    severity: str
    current_status: str | None
    consecutive_failures: int
    triggered_at: datetime
    last_seen_at: datetime
    next_retry_at: datetime | None
    message: str
    metadata: dict[str, Any]
    last_delivery: SourceAlertDeliveryAudit | None = None
    acknowledgment: SourceAlertAcknowledgmentAudit | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": str(self.source_id),
            "source_name": self.source_name,
            "alert_key": self.alert_key,
            "alert_type": self.alert_type,
            "severity": self.severity,
            "current_status": self.current_status,
            "consecutive_failures": self.consecutive_failures,
            "triggered_at": self.triggered_at.isoformat(),
            "last_seen_at": self.last_seen_at.isoformat(),
            "next_retry_at": (
                self.next_retry_at.isoformat() if self.next_retry_at is not None else None
            ),
            "message": self.message,
            "metadata": dict(self.metadata),
            "last_delivery": (
                self.last_delivery.to_dict() if self.last_delivery is not None else None
            ),
            "acknowledgment": (
                self.acknowledgment.to_dict() if self.acknowledgment is not None else None
            ),
        }


@dataclass(slots=True)
class SourceDashboardSummary:
    total_sources: int
    active_sources: int
    due_sources: int
    queued_sources: int
    running_sources: int
    failed_sources: int
    retrying_sources: int
    alerting_sources: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SourceProblemItem:
    source_id: UUID
    source_name: str
    country: str | None
    is_active: bool
    is_due: bool
    due_reason: str | None
    last_crawl_status: str | None
    last_crawled_at: datetime | None
    next_crawl_at: datetime | None
    next_retry_at: datetime | None
    consecutive_failures: int
    active_alert_count: int
    active_alert_keys: list[str]
    last_error: str | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class RecentCrawlRunItem:
    run_id: UUID
    source_id: UUID
    source_name: str
    status: str
    attempt_no: int
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SourceDashboard:
    summary: SourceDashboardSummary
    active_alerts: list[SourceAlert]
    problem_sources: list[SourceProblemItem]
    recent_runs: list[RecentCrawlRunItem]

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary.to_dict(),
            "active_alerts": [item.to_dict() for item in self.active_alerts],
            "problem_sources": [item.to_dict() for item in self.problem_sources],
            "recent_runs": [item.to_dict() for item in self.recent_runs],
        }


def _parse_iso_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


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


def _source_status(source: Source) -> str | None:
    value = getattr(source, "last_crawl_status", None)
    return value.value if hasattr(value, "value") else value


def _source_name(source: Source) -> str:
    return str(getattr(source, "name", "unknown"))


def _source_country(source: Source) -> str | None:
    country = getattr(source, "country", None)
    if country is None:
        return None
    return country.value if hasattr(country, "value") else str(country)


def _failure_alert_severity(consecutive_failures: int, threshold: int) -> str:
    if consecutive_failures >= threshold + 2:
        return ALERT_SEVERITY_CRITICAL
    return ALERT_SEVERITY_WARNING


def _alert_sort_value(alert: SourceAlert, sort_by: str) -> tuple[Any, ...]:
    if sort_by == "triggered_at":
        return (alert.triggered_at, alert.source_name.lower(), alert.alert_key)
    if sort_by == "source_name":
        return (alert.source_name.lower(), _severity_rank(alert.severity), alert.alert_key)
    if sort_by == "consecutive_failures":
        return (
            alert.consecutive_failures,
            _severity_rank(alert.severity),
            alert.source_name.lower(),
        )
    return (_severity_rank(alert.severity), alert.triggered_at, alert.source_name.lower())


def _sort_alerts(
    alerts: list[SourceAlert],
    *,
    sort_by: str,
    sort_order: str,
) -> list[SourceAlert]:
    normalized_sort_by = (
        sort_by
        if sort_by
        in {
            "severity",
            "source_name",
            "triggered_at",
            "consecutive_failures",
        }
        else "severity"
    )
    normalized_order = "asc" if sort_order == "asc" else "desc"
    return sorted(
        alerts,
        key=lambda alert: _alert_sort_value(alert, normalized_sort_by),
        reverse=normalized_order == "desc",
    )


def _paginate_items(items: list[T], *, limit: int | None, offset: int = 0) -> list[T]:
    paged = items[max(0, offset) :]
    if limit is None:
        return paged
    return paged[: max(1, limit)]


def build_source_alerts(
    source: Source,
    *,
    as_of: datetime | None = None,
) -> list[SourceAlert]:
    as_of = as_of or datetime.now(UTC)
    if not bool(source.is_active):
        return []

    settings = get_settings()
    runtime = get_source_crawl_runtime(source, as_of=as_of)
    threshold = max(1, int(settings.crawl_alert_failure_threshold))
    previous_alerts = _active_alerts_from_state(source)
    alerts: list[SourceAlert] = []
    status = _source_status(source)

    if runtime.consecutive_failures >= threshold:
        alert = SourceAlert(
            source_id=source.id,
            source_name=_source_name(source),
            alert_key=ALERT_TYPE_CRAWL_FAILURE,
            alert_type=ALERT_TYPE_CRAWL_FAILURE,
            severity=_failure_alert_severity(runtime.consecutive_failures, threshold),
            current_status=status,
            consecutive_failures=runtime.consecutive_failures,
            triggered_at=as_of,
            last_seen_at=as_of,
            next_retry_at=runtime.next_retry_at,
            message="Source crawl has failed repeatedly and needs operator attention.",
            metadata={
                "country": _source_country(source),
                "last_error": getattr(source, "last_crawl_error", None),
                "next_retry_at": (
                    runtime.next_retry_at.isoformat() if runtime.next_retry_at is not None else None
                ),
            },
        )
        previous_triggered_at = _parse_iso_datetime(
            previous_alerts.get(alert.alert_key, {}).get("triggered_at")
        )
        if previous_triggered_at is not None:
            alert.triggered_at = previous_triggered_at
        alerts.append(alert)

    if status in {CRAWL_STATUS_QUEUED, CRAWL_STATUS_RUNNING} and (
        runtime.due_reason == CRAWL_DUE_REASON_STUCK_RECOVERY
    ):
        alert = SourceAlert(
            source_id=source.id,
            source_name=_source_name(source),
            alert_key=ALERT_TYPE_CRAWL_STUCK,
            alert_type=ALERT_TYPE_CRAWL_STUCK,
            severity=ALERT_SEVERITY_CRITICAL,
            current_status=status,
            consecutive_failures=runtime.consecutive_failures,
            triggered_at=as_of,
            last_seen_at=as_of,
            next_retry_at=runtime.next_retry_at,
            message="Source crawl appears stuck beyond the configured timeout.",
            metadata={
                "country": _source_country(source),
                "last_crawl_started_at": (
                    source.last_crawl_started_at.isoformat()
                    if source.last_crawl_started_at is not None
                    else None
                ),
                "next_crawl_at": (
                    runtime.next_crawl_at.isoformat() if runtime.next_crawl_at is not None else None
                ),
            },
        )
        previous_triggered_at = _parse_iso_datetime(
            previous_alerts.get(alert.alert_key, {}).get("triggered_at")
        )
        if previous_triggered_at is not None:
            alert.triggered_at = previous_triggered_at
        alerts.append(alert)

    circuit_state = _source_crawl_state(source).get("circuit_breaker")
    if isinstance(circuit_state, dict) and circuit_state.get("state") == "open":
        reopen_at = _parse_iso_datetime(circuit_state.get("reopen_at"))
        alert = SourceAlert(
            source_id=source.id,
            source_name=_source_name(source),
            alert_key=ALERT_TYPE_CRAWL_CIRCUIT_OPEN,
            alert_type=ALERT_TYPE_CRAWL_CIRCUIT_OPEN,
            severity=ALERT_SEVERITY_CRITICAL,
            current_status=status,
            consecutive_failures=runtime.consecutive_failures,
            triggered_at=_parse_iso_datetime(circuit_state.get("opened_at")) or as_of,
            last_seen_at=as_of,
            next_retry_at=reopen_at,
            message="Source crawl circuit breaker is open; retries are temporarily suspended.",
            metadata={
                "country": _source_country(source),
                "last_error": getattr(source, "last_crawl_error", None),
                "reopen_at": reopen_at.isoformat() if reopen_at is not None else None,
            },
        )
        alerts.append(alert)

    return _sort_alerts(alerts, sort_by="severity", sort_order="desc")


def _active_alerts_from_state(source: Source) -> dict[str, dict[str, Any]]:
    crawl_state = _source_crawl_state(source)
    alerts_state = crawl_state.get("alerts")
    if not isinstance(alerts_state, dict):
        return {}

    active = alerts_state.get("active")
    if not isinstance(active, list):
        return {}

    keyed: dict[str, dict[str, Any]] = {}
    for item in active:
        if not isinstance(item, dict):
            continue
        key = item.get("alert_key")
        if isinstance(key, str) and key:
            keyed[key] = dict(item)
    return keyed


def _build_alert_event_payload(
    source: Source,
    alert: SourceAlert,
    *,
    resolved_at: datetime | None = None,
    notification_reason: str | None = None,
    previous_severity: str | None = None,
) -> dict[str, Any]:
    payload = {
        "source_id": str(source.id),
        "source_name": _source_name(source),
        "alert_key": alert.alert_key,
        "alert_type": alert.alert_type,
        "severity": alert.severity,
        "current_status": alert.current_status,
        "consecutive_failures": alert.consecutive_failures,
        "triggered_at": alert.triggered_at.isoformat(),
        "last_seen_at": alert.last_seen_at.isoformat(),
        "next_retry_at": (
            alert.next_retry_at.isoformat() if alert.next_retry_at is not None else None
        ),
        "message": alert.message,
        "metadata": dict(alert.metadata),
    }
    if notification_reason is not None:
        payload["notification_reason"] = notification_reason
    if previous_severity is not None:
        payload["previous_severity"] = previous_severity
    if resolved_at is not None:
        payload["resolved_at"] = resolved_at.isoformat()
    return payload


def _severity_rank(value: str | None) -> int:
    if value is None:
        return 0
    return _ALERT_SEVERITY_RANK.get(value, 0)


def _matches_alert_filters(
    alert: SourceAlert,
    *,
    source_id: UUID | None = None,
    country: str | None = None,
    severity: str | None = None,
    alert_type: str | None = None,
) -> bool:
    if source_id is not None and alert.source_id != source_id:
        return False
    if country is not None and str(alert.metadata.get("country")) != country:
        return False
    if severity is not None and alert.severity != severity:
        return False
    if alert_type is not None and alert.alert_type != alert_type:
        return False
    return True


def _build_acknowledgment_audit(
    acknowledgment: SourceAlertAcknowledgment,
) -> SourceAlertAcknowledgmentAudit:
    return SourceAlertAcknowledgmentAudit(
        acknowledgment_id=acknowledgment.id,
        source_id=acknowledgment.source_id,
        alert_key=acknowledgment.alert_key,
        triggered_at=acknowledgment.triggered_at,
        acknowledged_by=acknowledgment.acknowledged_by,
        note=acknowledgment.note,
        acknowledged_at=acknowledgment.acknowledged_at,
    )


def _build_delivery_audit(delivery: SourceAlertDelivery) -> SourceAlertDeliveryAudit:
    return SourceAlertDeliveryAudit(
        delivery_id=delivery.id,
        outbox_event_id=delivery.outbox_event_id,
        delivery_mode=delivery.delivery_mode,
        delivered=bool(delivery.delivered),
        attempt_no=int(delivery.attempt_no or 1),
        target_count=int(delivery.target_count or 0),
        target_ids=[str(item) for item in list(delivery.target_ids or [])],
        response_refs=[str(item) for item in list(delivery.response_refs or [])],
        notification_reason=delivery.notification_reason,
        error_message=delivery.error_message,
        attempted_at=delivery.attempted_at,
        delivered_at=delivery.delivered_at,
        failure_category=delivery.failure_category,
        failure_code=delivery.failure_code,
        response_status=delivery.response_status,
        response_details=dict(delivery.response_details or {}),
    )


def _build_delivery_record(
    delivery: SourceAlertDelivery,
    *,
    source_name: str,
) -> SourceAlertDeliveryRecord:
    return SourceAlertDeliveryRecord(
        delivery_id=delivery.id,
        outbox_event_id=delivery.outbox_event_id,
        source_id=delivery.source_id,
        source_name=str(source_name),
        alert_key=delivery.alert_key,
        event_name=delivery.event_name,
        triggered_at=delivery.triggered_at,
        notification_reason=delivery.notification_reason,
        delivery_mode=delivery.delivery_mode,
        delivered=bool(delivery.delivered),
        attempt_no=int(delivery.attempt_no or 1),
        target_count=int(delivery.target_count or 0),
        target_ids=[str(item) for item in list(delivery.target_ids or [])],
        response_refs=[str(item) for item in list(delivery.response_refs or [])],
        error_message=delivery.error_message,
        attempted_at=delivery.attempted_at,
        delivered_at=delivery.delivered_at,
        failure_category=delivery.failure_category,
        failure_code=delivery.failure_code,
        response_status=delivery.response_status,
        response_details=dict(delivery.response_details or {}),
    )


def _build_acknowledgment_record(
    acknowledgment: SourceAlertAcknowledgment,
    *,
    source_name: str,
) -> SourceAlertAcknowledgmentRecord:
    return SourceAlertAcknowledgmentRecord(
        acknowledgment_id=acknowledgment.id,
        source_id=acknowledgment.source_id,
        source_name=str(source_name),
        alert_key=acknowledgment.alert_key,
        triggered_at=acknowledgment.triggered_at,
        acknowledged_by=acknowledgment.acknowledged_by,
        note=acknowledgment.note,
        acknowledged_at=acknowledgment.acknowledged_at,
    )


def _delivery_severity_expr():
    return sa.func.coalesce(SourceAlertDelivery.payload_snapshot["severity"].astext, "unknown")


def _apply_delivery_summary_filters(
    stmt,
    *,
    window_start: datetime,
    as_of: datetime,
    source_id: UUID | None = None,
    country: str | None = None,
    alert_key: str | None = None,
    delivered: bool | None = None,
    delivery_mode: str | None = None,
    notification_reason: str | None = None,
    failure_category: str | None = None,
    failure_code: str | None = None,
    severity: str | None = None,
):
    stmt = stmt.where(SourceAlertDelivery.attempted_at >= window_start).where(
        SourceAlertDelivery.attempted_at <= as_of
    )
    if source_id is not None:
        stmt = stmt.where(SourceAlertDelivery.source_id == source_id)
    if country is not None:
        stmt = stmt.where(Source.country == country)
    if alert_key is not None:
        stmt = stmt.where(SourceAlertDelivery.alert_key == alert_key)
    if delivered is not None:
        stmt = stmt.where(SourceAlertDelivery.delivered.is_(delivered))
    if delivery_mode is not None:
        stmt = stmt.where(SourceAlertDelivery.delivery_mode == delivery_mode)
    if notification_reason is not None:
        stmt = stmt.where(SourceAlertDelivery.notification_reason == notification_reason)
    if failure_category is not None:
        stmt = stmt.where(SourceAlertDelivery.failure_category == failure_category)
    if failure_code is not None:
        stmt = stmt.where(SourceAlertDelivery.failure_code == failure_code)
    if severity is not None:
        stmt = stmt.where(_delivery_severity_expr() == severity)
    return stmt


def _apply_acknowledgment_summary_filters(
    stmt,
    *,
    window_start: datetime,
    as_of: datetime,
    source_id: UUID | None = None,
    country: str | None = None,
    alert_key: str | None = None,
    acknowledged_by: str | None = None,
):
    stmt = stmt.where(SourceAlertAcknowledgment.acknowledged_at >= window_start).where(
        SourceAlertAcknowledgment.acknowledged_at <= as_of
    )
    if source_id is not None:
        stmt = stmt.where(SourceAlertAcknowledgment.source_id == source_id)
    if country is not None:
        stmt = stmt.where(Source.country == country)
    if alert_key is not None:
        stmt = stmt.where(SourceAlertAcknowledgment.alert_key == alert_key)
    if acknowledged_by is not None:
        stmt = stmt.where(SourceAlertAcknowledgment.acknowledged_by == acknowledged_by)
    return stmt


def _attach_alert_audit(
    session: Session,
    alerts: list[SourceAlert],
) -> list[SourceAlert]:
    if not alerts or not hasattr(session, "scalars"):
        return alerts

    source_ids = {alert.source_id for alert in alerts}
    alert_keys = {alert.alert_key for alert in alerts}
    deliveries = list(
        session.scalars(
            sa.select(SourceAlertDelivery)
            .where(SourceAlertDelivery.source_id.in_(source_ids))
            .where(SourceAlertDelivery.alert_key.in_(alert_keys))
            .order_by(
                SourceAlertDelivery.attempted_at.desc(),
                SourceAlertDelivery.created_at.desc(),
            )
        ).all()
    )
    acknowledgments = list(
        session.scalars(
            sa.select(SourceAlertAcknowledgment)
            .where(SourceAlertAcknowledgment.source_id.in_(source_ids))
            .where(SourceAlertAcknowledgment.alert_key.in_(alert_keys))
            .order_by(
                SourceAlertAcknowledgment.acknowledged_at.desc(),
                SourceAlertAcknowledgment.updated_at.desc(),
            )
        ).all()
    )

    latest_delivery_by_key: dict[tuple[UUID, str, datetime], SourceAlertDelivery] = {}
    for delivery in deliveries:
        latest_delivery_by_key.setdefault(
            (delivery.source_id, delivery.alert_key, delivery.triggered_at),
            delivery,
        )

    latest_ack_by_key: dict[tuple[UUID, str, datetime], SourceAlertAcknowledgment] = {}
    for acknowledgment in acknowledgments:
        latest_ack_by_key.setdefault(
            (
                acknowledgment.source_id,
                acknowledgment.alert_key,
                acknowledgment.triggered_at,
            ),
            acknowledgment,
        )

    for alert in alerts:
        key = (alert.source_id, alert.alert_key, alert.triggered_at)
        if key in latest_delivery_by_key:
            alert.last_delivery = _build_delivery_audit(latest_delivery_by_key[key])
        if key in latest_ack_by_key:
            alert.acknowledgment = _build_acknowledgment_audit(latest_ack_by_key[key])
    return alerts


def sync_source_crawl_alerts(
    session: Session,
    source: Source,
    *,
    as_of: datetime | None = None,
) -> list[SourceAlert]:
    as_of = as_of or datetime.now(UTC)
    previous_alerts = _active_alerts_from_state(source)
    current_alerts = {alert.alert_key: alert for alert in build_source_alerts(source, as_of=as_of)}

    active_alerts: list[SourceAlert] = []
    for alert_key, alert in current_alerts.items():
        previous = previous_alerts.get(alert_key)
        previous_triggered_at = _parse_iso_datetime(
            previous.get("triggered_at") if isinstance(previous, dict) else None
        )
        if previous_triggered_at is not None:
            alert.triggered_at = previous_triggered_at
        if previous is None:
            enqueue_outbox_event(
                session,
                aggregate_type="source",
                aggregate_id=source.id,
                event_name=SOURCE_CRAWL_ALERT_TRIGGERED,
                payload=_build_alert_event_payload(
                    source,
                    alert,
                    notification_reason=ALERT_REASON_TRIGGERED,
                ),
                idempotency_key=(
                    "source_alert:"
                    f"{source.id}:{alert.alert_key}:{alert.triggered_at.isoformat()}:triggered"
                ),
            )
        elif _severity_rank(alert.severity) > _severity_rank(previous.get("severity")):
            enqueue_outbox_event(
                session,
                aggregate_type="source",
                aggregate_id=source.id,
                event_name=SOURCE_CRAWL_ALERT_TRIGGERED,
                payload=_build_alert_event_payload(
                    source,
                    alert,
                    notification_reason=ALERT_REASON_ESCALATED,
                    previous_severity=(
                        str(previous.get("severity"))
                        if previous.get("severity") is not None
                        else None
                    ),
                ),
                idempotency_key=(
                    "source_alert:"
                    f"{source.id}:{alert.alert_key}:{alert.triggered_at.isoformat()}:"
                    f"escalated:{alert.severity}"
                ),
            )
        active_alerts.append(alert)

    for alert_key, previous in previous_alerts.items():
        if alert_key in current_alerts:
            continue
        previous_triggered_at = _parse_iso_datetime(previous.get("triggered_at")) or as_of
        resolved_alert = SourceAlert(
            source_id=source.id,
            source_name=_source_name(source),
            alert_key=alert_key,
            alert_type=str(previous.get("alert_type") or alert_key),
            severity=str(previous.get("severity") or ALERT_SEVERITY_WARNING),
            current_status=(
                str(previous.get("current_status"))
                if previous.get("current_status") is not None
                else None
            ),
            consecutive_failures=int(previous.get("consecutive_failures") or 0),
            triggered_at=previous_triggered_at,
            last_seen_at=_parse_iso_datetime(previous.get("last_seen_at")) or previous_triggered_at,
            next_retry_at=_parse_iso_datetime(previous.get("next_retry_at")),
            message=str(previous.get("message") or "Source crawl alert resolved."),
            metadata=dict(previous.get("metadata") or {}),
        )
        enqueue_outbox_event(
            session,
            aggregate_type="source",
            aggregate_id=source.id,
            event_name=SOURCE_CRAWL_ALERT_RESOLVED,
            payload=_build_alert_event_payload(
                source,
                resolved_alert,
                resolved_at=as_of,
                notification_reason=ALERT_REASON_RESOLVED,
            ),
            idempotency_key=(
                "source_alert:"
                f"{source.id}:{alert_key}:{resolved_alert.triggered_at.isoformat()}:resolved"
            ),
        )

    source.crawl_state = _merge_crawl_state(
        _source_crawl_state(source),
        {
            "alerts": {
                "active": [item.to_dict() for item in active_alerts],
                "last_evaluated_at": as_of.isoformat(),
            }
        },
    )
    session.add(source)
    return active_alerts


def list_source_alerts(
    session: Session,
    *,
    as_of: datetime | None = None,
    source_id: UUID | None = None,
    country: str | None = None,
    severity: str | None = None,
    alert_type: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    sort_by: str = "severity",
    sort_order: str = "desc",
) -> list[SourceAlert]:
    as_of = as_of or datetime.now(UTC)
    alerts: list[SourceAlert] = []
    for source in list_sources(session, active_only=None):
        source_country = _source_country(source)
        if country is not None and source_country != country:
            continue
        for alert in build_source_alerts(source, as_of=as_of):
            alert.metadata.setdefault("country", source_country)
            if _matches_alert_filters(
                alert,
                source_id=source_id,
                country=country,
                severity=severity,
                alert_type=alert_type,
            ):
                alerts.append(alert)
    alerts = _sort_alerts(alerts, sort_by=sort_by, sort_order=sort_order)
    return _paginate_items(
        _attach_alert_audit(session, alerts),
        limit=limit,
        offset=offset,
    )


def list_recent_crawl_runs(
    session: Session,
    *,
    limit: int = 20,
    offset: int = 0,
    source_id: UUID | None = None,
    status: JobStatus | str | None = None,
    country: str | None = None,
    sort_by: str = "created_at",
    sort_order: str = "desc",
) -> list[RecentCrawlRunItem]:
    sort_columns = {
        "created_at": JobRun.created_at,
        "started_at": JobRun.started_at,
        "finished_at": JobRun.finished_at,
        "attempt_no": JobRun.attempt_no,
        "status": JobRun.status,
        "source_name": sa.func.lower(Source.name),
    }
    sort_column = sort_columns.get(sort_by, JobRun.created_at)
    order_clause = (
        sa.nulls_last(sort_column.asc())
        if sort_order == "asc"
        else sa.nulls_last(sort_column.desc())
    )
    stmt = (
        sa.select(JobRun, Source.name)
        .join(Source, Source.id == JobRun.entity_id)
        .where(JobRun.job_type == CRAWL_JOB_TYPE)
        .where(JobRun.entity_type == "source")
        .order_by(order_clause, JobRun.created_at.desc())
        .offset(max(0, offset))
        .limit(max(1, limit))
    )
    if source_id is not None:
        stmt = stmt.where(JobRun.entity_id == source_id)
    if status is not None:
        job_status = status if isinstance(status, JobStatus) else JobStatus(str(status))
        stmt = stmt.where(JobRun.status == job_status)
    if country is not None:
        stmt = stmt.where(Source.country == country)

    rows = session.execute(stmt).all()
    return [
        RecentCrawlRunItem(
            run_id=job_run.id,
            source_id=job_run.entity_id,
            source_name=str(source_name),
            status=(
                job_run.status.value if hasattr(job_run.status, "value") else str(job_run.status)
            ),
            attempt_no=int(job_run.attempt_no or 1),
            error_message=job_run.error_message,
            created_at=job_run.created_at,
            started_at=job_run.started_at,
            finished_at=job_run.finished_at,
        )
        for job_run, source_name in rows
    ]


def _problem_source_sort_value(item: SourceProblemItem, sort_by: str) -> tuple[Any, ...]:
    if sort_by == "source_name":
        return (item.source_name.lower(), item.active_alert_count, item.consecutive_failures)
    if sort_by == "consecutive_failures":
        return (item.consecutive_failures, item.active_alert_count, int(item.is_due))
    if sort_by == "next_retry_at":
        return (
            item.next_retry_at or datetime.min.replace(tzinfo=UTC),
            item.consecutive_failures,
            item.source_name.lower(),
        )
    return (
        item.active_alert_count,
        item.consecutive_failures,
        int(item.is_due),
        item.source_name.lower(),
    )


def _sort_problem_sources(
    items: list[SourceProblemItem],
    *,
    sort_by: str,
    sort_order: str,
) -> list[SourceProblemItem]:
    normalized_sort_by = (
        sort_by
        if sort_by
        in {
            "risk",
            "source_name",
            "consecutive_failures",
            "next_retry_at",
        }
        else "risk"
    )
    normalized_order = "asc" if sort_order == "asc" else "desc"
    return sorted(
        items,
        key=lambda item: _problem_source_sort_value(item, normalized_sort_by),
        reverse=normalized_order == "desc",
    )


def acknowledge_source_alert(
    session: Session,
    source_id: UUID,
    *,
    alert_key: str,
    acknowledged_by: str,
    note: str | None = None,
    as_of: datetime | None = None,
) -> SourceAlertAcknowledgmentAudit:
    source = get_source(session, source_id)
    active_alert = next(
        (
            alert
            for alert in build_source_alerts(source, as_of=as_of)
            if alert.alert_key == alert_key
        ),
        None,
    )
    if active_alert is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Active source alert not found",
        )

    existing = session.scalar(
        sa.select(SourceAlertAcknowledgment)
        .where(SourceAlertAcknowledgment.source_id == source_id)
        .where(SourceAlertAcknowledgment.alert_key == alert_key)
        .where(SourceAlertAcknowledgment.triggered_at == active_alert.triggered_at)
    )

    acknowledged_at = as_of or datetime.now(UTC)
    if existing is None:
        acknowledgment = SourceAlertAcknowledgment(
            source_id=source_id,
            alert_key=alert_key,
            triggered_at=active_alert.triggered_at,
            acknowledged_by=acknowledged_by,
            note=note,
            acknowledged_at=acknowledged_at,
            updated_at=acknowledged_at,
        )
    else:
        acknowledgment = existing
        acknowledgment.acknowledged_by = acknowledged_by
        acknowledgment.note = note
        acknowledgment.acknowledged_at = acknowledged_at
        acknowledgment.updated_at = acknowledged_at
    session.add(acknowledgment)
    session.commit()
    return _build_acknowledgment_audit(acknowledgment)


def list_source_alert_delivery_records(
    session: Session,
    *,
    limit: int = 20,
    offset: int = 0,
    source_id: UUID | None = None,
    country: str | None = None,
    alert_key: str | None = None,
    delivered: bool | None = None,
    delivery_mode: str | None = None,
    notification_reason: str | None = None,
    event_name: str | None = None,
    failure_category: str | None = None,
    failure_code: str | None = None,
    sort_by: str = "attempted_at",
    sort_order: str = "desc",
) -> list[SourceAlertDeliveryRecord]:
    sort_columns = {
        "attempted_at": SourceAlertDelivery.attempted_at,
        "delivered_at": SourceAlertDelivery.delivered_at,
        "triggered_at": SourceAlertDelivery.triggered_at,
        "attempt_no": SourceAlertDelivery.attempt_no,
        "source_name": sa.func.lower(Source.name),
    }
    sort_column = sort_columns.get(sort_by, SourceAlertDelivery.attempted_at)
    order_clause = (
        sa.nulls_last(sort_column.asc())
        if sort_order == "asc"
        else sa.nulls_last(sort_column.desc())
    )
    stmt = (
        sa.select(SourceAlertDelivery, Source.name)
        .join(Source, Source.id == SourceAlertDelivery.source_id)
        .order_by(order_clause, SourceAlertDelivery.attempted_at.desc())
        .offset(max(0, offset))
        .limit(max(1, limit))
    )
    if source_id is not None:
        stmt = stmt.where(SourceAlertDelivery.source_id == source_id)
    if country is not None:
        stmt = stmt.where(Source.country == country)
    if alert_key is not None:
        stmt = stmt.where(SourceAlertDelivery.alert_key == alert_key)
    if delivered is not None:
        stmt = stmt.where(SourceAlertDelivery.delivered.is_(delivered))
    if delivery_mode is not None:
        stmt = stmt.where(SourceAlertDelivery.delivery_mode == delivery_mode)
    if notification_reason is not None:
        stmt = stmt.where(SourceAlertDelivery.notification_reason == notification_reason)
    if event_name is not None:
        stmt = stmt.where(SourceAlertDelivery.event_name == event_name)
    if failure_category is not None:
        stmt = stmt.where(SourceAlertDelivery.failure_category == failure_category)
    if failure_code is not None:
        stmt = stmt.where(SourceAlertDelivery.failure_code == failure_code)

    rows = session.execute(stmt).all()
    return [
        _build_delivery_record(delivery, source_name=source_name) for delivery, source_name in rows
    ]


def list_source_alert_acknowledgment_records(
    session: Session,
    *,
    limit: int = 20,
    offset: int = 0,
    source_id: UUID | None = None,
    country: str | None = None,
    alert_key: str | None = None,
    acknowledged_by: str | None = None,
    sort_by: str = "acknowledged_at",
    sort_order: str = "desc",
) -> list[SourceAlertAcknowledgmentRecord]:
    sort_columns = {
        "acknowledged_at": SourceAlertAcknowledgment.acknowledged_at,
        "triggered_at": SourceAlertAcknowledgment.triggered_at,
        "source_name": sa.func.lower(Source.name),
    }
    sort_column = sort_columns.get(sort_by, SourceAlertAcknowledgment.acknowledged_at)
    order_clause = (
        sa.nulls_last(sort_column.asc())
        if sort_order == "asc"
        else sa.nulls_last(sort_column.desc())
    )
    stmt = (
        sa.select(SourceAlertAcknowledgment, Source.name)
        .join(Source, Source.id == SourceAlertAcknowledgment.source_id)
        .order_by(order_clause, SourceAlertAcknowledgment.acknowledged_at.desc())
        .offset(max(0, offset))
        .limit(max(1, limit))
    )
    if source_id is not None:
        stmt = stmt.where(SourceAlertAcknowledgment.source_id == source_id)
    if country is not None:
        stmt = stmt.where(Source.country == country)
    if alert_key is not None:
        stmt = stmt.where(SourceAlertAcknowledgment.alert_key == alert_key)
    if acknowledged_by is not None:
        stmt = stmt.where(SourceAlertAcknowledgment.acknowledged_by == acknowledged_by)

    rows = session.execute(stmt).all()
    return [
        _build_acknowledgment_record(acknowledgment, source_name=source_name)
        for acknowledgment, source_name in rows
    ]


def get_source_alert_history_summary(
    session: Session,
    *,
    lookback_hours: int = 24,
    top_n: int = 10,
    as_of: datetime | None = None,
    source_id: UUID | None = None,
    country: str | None = None,
    alert_key: str | None = None,
    delivered: bool | None = None,
    delivery_mode: str | None = None,
    notification_reason: str | None = None,
    failure_category: str | None = None,
    failure_code: str | None = None,
    severity: str | None = None,
    acknowledged_by: str | None = None,
) -> SourceAlertHistorySummary:
    as_of = as_of or datetime.now(UTC)
    window_start = as_of - timedelta(hours=max(1, lookback_hours))
    top_n = max(1, top_n)

    delivery_total_stmt = _apply_delivery_summary_filters(
        sa.select(
            sa.func.count(SourceAlertDelivery.id),
            sa.func.sum(sa.case((SourceAlertDelivery.delivered.is_(True), 1), else_=0)),
            sa.func.sum(sa.case((SourceAlertDelivery.delivered.is_(False), 1), else_=0)),
            sa.func.count(sa.distinct(SourceAlertDelivery.source_id)),
            sa.func.count(sa.distinct(SourceAlertDelivery.alert_key)),
        )
        .select_from(SourceAlertDelivery)
        .join(Source, Source.id == SourceAlertDelivery.source_id),
        window_start=window_start,
        as_of=as_of,
        source_id=source_id,
        country=country,
        alert_key=alert_key,
        delivered=delivered,
        delivery_mode=delivery_mode,
        notification_reason=notification_reason,
        failure_category=failure_category,
        failure_code=failure_code,
        severity=severity,
    )
    delivery_total_row = session.execute(delivery_total_stmt).one()

    acknowledgment_total_stmt = _apply_acknowledgment_summary_filters(
        sa.select(
            sa.func.count(SourceAlertAcknowledgment.id),
            sa.func.count(sa.distinct(SourceAlertAcknowledgment.source_id)),
            sa.func.count(sa.distinct(SourceAlertAcknowledgment.alert_key)),
            sa.func.count(sa.distinct(SourceAlertAcknowledgment.acknowledged_by)),
        )
        .select_from(SourceAlertAcknowledgment)
        .join(Source, Source.id == SourceAlertAcknowledgment.source_id),
        window_start=window_start,
        as_of=as_of,
        source_id=source_id,
        country=country,
        alert_key=alert_key,
        acknowledged_by=acknowledged_by,
    )
    acknowledgment_total_row = session.execute(acknowledgment_total_stmt).one()

    delivery_source_stmt = _apply_delivery_summary_filters(
        sa.select(
            SourceAlertDelivery.source_id,
            Source.name,
            sa.func.count(SourceAlertDelivery.id),
            sa.func.sum(sa.case((SourceAlertDelivery.delivered.is_(False), 1), else_=0)),
        )
        .select_from(SourceAlertDelivery)
        .join(Source, Source.id == SourceAlertDelivery.source_id)
        .group_by(SourceAlertDelivery.source_id, Source.name),
        window_start=window_start,
        as_of=as_of,
        source_id=source_id,
        country=country,
        alert_key=alert_key,
        delivered=delivered,
        delivery_mode=delivery_mode,
        notification_reason=notification_reason,
        failure_category=failure_category,
        failure_code=failure_code,
        severity=severity,
    )
    delivery_source_rows = session.execute(delivery_source_stmt).all()

    acknowledgment_source_stmt = _apply_acknowledgment_summary_filters(
        sa.select(
            SourceAlertAcknowledgment.source_id,
            Source.name,
            sa.func.count(SourceAlertAcknowledgment.id),
        )
        .select_from(SourceAlertAcknowledgment)
        .join(Source, Source.id == SourceAlertAcknowledgment.source_id)
        .group_by(SourceAlertAcknowledgment.source_id, Source.name),
        window_start=window_start,
        as_of=as_of,
        source_id=source_id,
        country=country,
        alert_key=alert_key,
        acknowledged_by=acknowledged_by,
    )
    acknowledgment_source_rows = session.execute(acknowledgment_source_stmt).all()

    severity_stmt = _apply_delivery_summary_filters(
        sa.select(
            _delivery_severity_expr().label("severity"),
            sa.func.count(SourceAlertDelivery.id),
            sa.func.sum(sa.case((SourceAlertDelivery.delivered.is_(False), 1), else_=0)),
        )
        .select_from(SourceAlertDelivery)
        .join(Source, Source.id == SourceAlertDelivery.source_id)
        .group_by(_delivery_severity_expr()),
        window_start=window_start,
        as_of=as_of,
        source_id=source_id,
        country=country,
        alert_key=alert_key,
        delivered=delivered,
        delivery_mode=delivery_mode,
        notification_reason=notification_reason,
        failure_category=failure_category,
        failure_code=failure_code,
        severity=severity,
    )
    severity_rows = session.execute(severity_stmt).all()

    delivery_mode_stmt = _apply_delivery_summary_filters(
        sa.select(
            SourceAlertDelivery.delivery_mode,
            sa.func.count(SourceAlertDelivery.id),
            sa.func.sum(sa.case((SourceAlertDelivery.delivered.is_(True), 1), else_=0)),
            sa.func.sum(sa.case((SourceAlertDelivery.delivered.is_(False), 1), else_=0)),
        )
        .select_from(SourceAlertDelivery)
        .join(Source, Source.id == SourceAlertDelivery.source_id)
        .group_by(SourceAlertDelivery.delivery_mode),
        window_start=window_start,
        as_of=as_of,
        source_id=source_id,
        country=country,
        alert_key=alert_key,
        delivered=delivered,
        delivery_mode=delivery_mode,
        notification_reason=notification_reason,
        failure_category=failure_category,
        failure_code=failure_code,
        severity=severity,
    )
    delivery_mode_rows = session.execute(delivery_mode_stmt).all()

    failure_category_stmt = _apply_delivery_summary_filters(
        sa.select(
            SourceAlertDelivery.failure_category,
            sa.func.count(SourceAlertDelivery.id),
        )
        .select_from(SourceAlertDelivery)
        .join(Source, Source.id == SourceAlertDelivery.source_id)
        .where(SourceAlertDelivery.failure_category.is_not(None))
        .group_by(SourceAlertDelivery.failure_category),
        window_start=window_start,
        as_of=as_of,
        source_id=source_id,
        country=country,
        alert_key=alert_key,
        delivered=delivered,
        delivery_mode=delivery_mode,
        notification_reason=notification_reason,
        failure_category=failure_category,
        failure_code=failure_code,
        severity=severity,
    )
    failure_category_rows = session.execute(failure_category_stmt).all()

    failure_code_stmt = _apply_delivery_summary_filters(
        sa.select(
            SourceAlertDelivery.failure_code,
            SourceAlertDelivery.failure_category,
            sa.func.count(SourceAlertDelivery.id),
        )
        .select_from(SourceAlertDelivery)
        .join(Source, Source.id == SourceAlertDelivery.source_id)
        .where(SourceAlertDelivery.failure_code.is_not(None))
        .group_by(SourceAlertDelivery.failure_code, SourceAlertDelivery.failure_category),
        window_start=window_start,
        as_of=as_of,
        source_id=source_id,
        country=country,
        alert_key=alert_key,
        delivered=delivered,
        delivery_mode=delivery_mode,
        notification_reason=notification_reason,
        failure_category=failure_category,
        failure_code=failure_code,
        severity=severity,
    )
    failure_code_rows = session.execute(failure_code_stmt).all()

    delivery_alert_key_stmt = _apply_delivery_summary_filters(
        sa.select(
            SourceAlertDelivery.alert_key,
            sa.func.count(SourceAlertDelivery.id),
            sa.func.sum(sa.case((SourceAlertDelivery.delivered.is_(False), 1), else_=0)),
        )
        .select_from(SourceAlertDelivery)
        .join(Source, Source.id == SourceAlertDelivery.source_id)
        .group_by(SourceAlertDelivery.alert_key),
        window_start=window_start,
        as_of=as_of,
        source_id=source_id,
        country=country,
        alert_key=alert_key,
        delivered=delivered,
        delivery_mode=delivery_mode,
        notification_reason=notification_reason,
        failure_category=failure_category,
        failure_code=failure_code,
        severity=severity,
    )
    delivery_alert_key_rows = session.execute(delivery_alert_key_stmt).all()

    acknowledgment_alert_key_stmt = _apply_acknowledgment_summary_filters(
        sa.select(
            SourceAlertAcknowledgment.alert_key,
            sa.func.count(SourceAlertAcknowledgment.id),
        )
        .select_from(SourceAlertAcknowledgment)
        .join(Source, Source.id == SourceAlertAcknowledgment.source_id)
        .group_by(SourceAlertAcknowledgment.alert_key),
        window_start=window_start,
        as_of=as_of,
        source_id=source_id,
        country=country,
        alert_key=alert_key,
        acknowledged_by=acknowledged_by,
    )
    acknowledgment_alert_key_rows = session.execute(acknowledgment_alert_key_stmt).all()

    operator_stmt = _apply_acknowledgment_summary_filters(
        sa.select(
            SourceAlertAcknowledgment.acknowledged_by,
            sa.func.count(SourceAlertAcknowledgment.id),
        )
        .select_from(SourceAlertAcknowledgment)
        .join(Source, Source.id == SourceAlertAcknowledgment.source_id)
        .group_by(SourceAlertAcknowledgment.acknowledged_by),
        window_start=window_start,
        as_of=as_of,
        source_id=source_id,
        country=country,
        alert_key=alert_key,
        acknowledged_by=acknowledged_by,
    )
    operator_rows = session.execute(operator_stmt).all()

    source_map: dict[UUID, SourceAlertSourceSummary] = {}
    for row_source_id, source_name, delivery_count, failed_delivery_count in delivery_source_rows:
        source_map[row_source_id] = SourceAlertSourceSummary(
            source_id=row_source_id,
            source_name=str(source_name),
            delivery_count=int(delivery_count or 0),
            failed_delivery_count=int(failed_delivery_count or 0),
            acknowledgment_count=0,
        )
    for row_source_id, source_name, acknowledgment_count in acknowledgment_source_rows:
        existing = source_map.get(row_source_id)
        if existing is None:
            source_map[row_source_id] = SourceAlertSourceSummary(
                source_id=row_source_id,
                source_name=str(source_name),
                delivery_count=0,
                failed_delivery_count=0,
                acknowledgment_count=int(acknowledgment_count or 0),
            )
        else:
            existing.acknowledgment_count = int(acknowledgment_count or 0)

    alert_key_map: dict[str, SourceAlertKeySummary] = {}
    for row_alert_key, delivery_count, failed_delivery_count in delivery_alert_key_rows:
        alert_key_map[str(row_alert_key)] = SourceAlertKeySummary(
            alert_key=str(row_alert_key),
            delivery_count=int(delivery_count or 0),
            failed_delivery_count=int(failed_delivery_count or 0),
            acknowledgment_count=0,
        )
    for row_alert_key, acknowledgment_count in acknowledgment_alert_key_rows:
        normalized_alert_key = str(row_alert_key)
        existing = alert_key_map.get(normalized_alert_key)
        if existing is None:
            alert_key_map[normalized_alert_key] = SourceAlertKeySummary(
                alert_key=normalized_alert_key,
                delivery_count=0,
                failed_delivery_count=0,
                acknowledgment_count=int(acknowledgment_count or 0),
            )
        else:
            existing.acknowledgment_count = int(acknowledgment_count or 0)

    by_source = sorted(
        source_map.values(),
        key=lambda item: (
            -(item.delivery_count + item.acknowledgment_count),
            -item.failed_delivery_count,
            item.source_name.lower(),
        ),
    )[:top_n]
    by_severity = sorted(
        (
            SourceAlertSeveritySummary(
                severity=str(row_severity or "unknown"),
                delivery_count=int(delivery_count or 0),
                failed_delivery_count=int(failed_delivery_count or 0),
            )
            for row_severity, delivery_count, failed_delivery_count in severity_rows
        ),
        key=lambda item: (-item.delivery_count, -item.failed_delivery_count, item.severity),
    )[:top_n]
    by_delivery_mode = sorted(
        (
            SourceAlertDeliveryModeSummary(
                delivery_mode=str(row_delivery_mode),
                total_count=int(total_count or 0),
                delivered_count=int(delivered_count or 0),
                failed_count=int(failed_count or 0),
            )
            for row_delivery_mode, total_count, delivered_count, failed_count in delivery_mode_rows
        ),
        key=lambda item: (-item.total_count, -item.failed_count, item.delivery_mode),
    )[:top_n]
    by_failure_category = sorted(
        (
            SourceAlertFailureCategorySummary(
                failure_category=str(row_failure_category),
                failed_count=int(failed_count or 0),
            )
            for row_failure_category, failed_count in failure_category_rows
        ),
        key=lambda item: (-item.failed_count, item.failure_category),
    )[:top_n]
    by_failure_code = sorted(
        (
            SourceAlertFailureCodeSummary(
                failure_code=str(row_failure_code),
                failure_category=(
                    str(row_failure_category) if row_failure_category is not None else None
                ),
                failed_count=int(failed_count or 0),
            )
            for row_failure_code, row_failure_category, failed_count in failure_code_rows
        ),
        key=lambda item: (-item.failed_count, item.failure_category or "", item.failure_code),
    )[:top_n]
    by_alert_key = sorted(
        alert_key_map.values(),
        key=lambda item: (
            -(item.delivery_count + item.acknowledgment_count),
            -item.failed_delivery_count,
            item.alert_key,
        ),
    )[:top_n]
    by_operator = sorted(
        (
            SourceAlertOperatorSummary(
                acknowledged_by=str(row_acknowledged_by),
                acknowledgment_count=int(acknowledgment_count or 0),
            )
            for row_acknowledged_by, acknowledgment_count in operator_rows
        ),
        key=lambda item: (-item.acknowledgment_count, item.acknowledged_by),
    )[:top_n]

    return SourceAlertHistorySummary(
        lookback_hours=max(1, lookback_hours),
        window_start=window_start,
        as_of=as_of,
        delivery_summary=SourceAlertDeliverySummary(
            total_count=int(delivery_total_row[0] or 0),
            delivered_count=int(delivery_total_row[1] or 0),
            failed_count=int(delivery_total_row[2] or 0),
            unique_source_count=int(delivery_total_row[3] or 0),
            unique_alert_key_count=int(delivery_total_row[4] or 0),
        ),
        acknowledgment_summary=SourceAlertAcknowledgmentSummary(
            total_count=int(acknowledgment_total_row[0] or 0),
            unique_source_count=int(acknowledgment_total_row[1] or 0),
            unique_alert_key_count=int(acknowledgment_total_row[2] or 0),
            unique_operator_count=int(acknowledgment_total_row[3] or 0),
        ),
        by_source=by_source,
        by_severity=by_severity,
        by_delivery_mode=by_delivery_mode,
        by_failure_category=by_failure_category,
        by_failure_code=by_failure_code,
        by_alert_key=by_alert_key,
        by_operator=by_operator,
    )


def get_source_dashboard(
    session: Session,
    *,
    as_of: datetime | None = None,
    active_alert_limit: int | None = None,
    active_alert_offset: int = 0,
    active_alert_sort_by: str = "severity",
    active_alert_sort_order: str = "desc",
    recent_runs_limit: int = 10,
    recent_runs_offset: int = 0,
    recent_runs_sort_by: str = "created_at",
    recent_runs_sort_order: str = "desc",
    problem_source_limit: int = 10,
    problem_source_offset: int = 0,
    problem_source_sort_by: str = "risk",
    problem_source_sort_order: str = "desc",
    country: str | None = None,
    crawl_status: str | None = None,
    due_only: bool | None = None,
    alert_type: str | None = None,
    severity: str | None = None,
    run_status: JobStatus | str | None = None,
) -> SourceDashboard:
    as_of = as_of or datetime.now(UTC)
    sources = list_sources(session, active_only=None)
    if country is not None:
        sources = [source for source in sources if _source_country(source) == country]
    all_active_alerts = list_source_alerts(
        session,
        as_of=as_of,
        country=country,
        severity=severity,
        alert_type=alert_type,
        sort_by=active_alert_sort_by,
        sort_order=active_alert_sort_order,
    )
    alert_map: dict[UUID, list[SourceAlert]] = {}
    for alert in all_active_alerts:
        alert_map.setdefault(alert.source_id, []).append(alert)

    problem_sources: list[SourceProblemItem] = []
    due_sources = 0
    queued_sources = 0
    running_sources = 0
    failed_sources = 0
    retrying_sources = 0

    for source in sources:
        runtime = get_source_crawl_runtime(source, as_of=as_of)
        status = _source_status(source)
        source_alerts = alert_map.get(source.id, [])

        if bool(source.is_active) and runtime.is_due:
            due_sources += 1
        if status == CRAWL_STATUS_QUEUED:
            queued_sources += 1
        if status == CRAWL_STATUS_RUNNING:
            running_sources += 1
        if status == CRAWL_STATUS_FAILED:
            failed_sources += 1
        if runtime.consecutive_failures > 0 and runtime.next_retry_at is not None:
            retrying_sources += 1

        if crawl_status is not None and status != crawl_status:
            continue
        if due_only is True and not runtime.is_due:
            continue
        if due_only is False and runtime.is_due:
            continue
        if alert_type is not None and not any(
            item.alert_type == alert_type for item in source_alerts
        ):
            continue
        if severity is not None and not any(item.severity == severity for item in source_alerts):
            continue

        if (
            source_alerts
            or runtime.consecutive_failures > 0
            or runtime.is_due
            or status in {CRAWL_STATUS_QUEUED, CRAWL_STATUS_RUNNING, CRAWL_STATUS_FAILED}
        ):
            problem_sources.append(
                SourceProblemItem(
                    source_id=source.id,
                    source_name=_source_name(source),
                    country=_source_country(source),
                    is_active=bool(source.is_active),
                    is_due=runtime.is_due,
                    due_reason=runtime.due_reason,
                    last_crawl_status=status,
                    last_crawled_at=source.last_crawled_at,
                    next_crawl_at=runtime.next_crawl_at,
                    next_retry_at=runtime.next_retry_at,
                    consecutive_failures=runtime.consecutive_failures,
                    active_alert_count=len(source_alerts),
                    active_alert_keys=[item.alert_key for item in source_alerts],
                    last_error=getattr(source, "last_crawl_error", None),
                )
            )

    problem_sources = _sort_problem_sources(
        problem_sources,
        sort_by=problem_source_sort_by,
        sort_order=problem_source_sort_order,
    )

    summary = SourceDashboardSummary(
        total_sources=len(sources),
        active_sources=sum(1 for source in sources if bool(source.is_active)),
        due_sources=due_sources,
        queued_sources=queued_sources,
        running_sources=running_sources,
        failed_sources=failed_sources,
        retrying_sources=retrying_sources,
        alerting_sources=len(alert_map),
    )
    recent_runs = list_recent_crawl_runs(
        session,
        limit=recent_runs_limit,
        offset=recent_runs_offset,
        status=run_status,
        country=country,
        sort_by=recent_runs_sort_by,
        sort_order=recent_runs_sort_order,
    )
    return SourceDashboard(
        summary=summary,
        active_alerts=_paginate_items(
            all_active_alerts,
            limit=active_alert_limit,
            offset=active_alert_offset,
        ),
        problem_sources=_paginate_items(
            problem_sources,
            limit=problem_source_limit,
            offset=problem_source_offset,
        ),
        recent_runs=recent_runs,
    )
