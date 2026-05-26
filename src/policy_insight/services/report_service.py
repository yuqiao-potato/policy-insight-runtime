from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, is_dataclass
from datetime import UTC, date, datetime, timedelta
from datetime import time as dt_time
from decimal import Decimal
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from policy_insight.cli import (
    LatestNewsItem,
    build_daily_briefing_from_latest_items,
)
from policy_insight.core.config import get_settings
from policy_insight.domain.enums import EventState, ImpactRating, ReportType
from policy_insight.models.event import PolicyEvent
from policy_insight.models.ops import ReportSnapshot
from policy_insight.services.knowledge_service import (
    get_knowledge_conflict_summary,
    get_knowledge_conflict_trends,
)
from policy_insight.services.qa_service import get_qa_usage_summary
from policy_insight.services.source_diagnostics_service import (
    get_source_coverage_diagnostics,
)
from policy_insight.services.source_ops_service import get_source_dashboard

REVIEW_QUEUE_STATES = {
    EventState.NEEDS_REANALYSIS.value,
    EventState.VALIDATION_FAILED.value,
    EventState.ERROR.value,
}
HIGH_IMPACT_RATINGS = {
    ImpactRating.HIGH.value,
    ImpactRating.CRITICAL.value,
}
_EMPTY_PAYLOAD: dict[str, Any] = {}


@dataclass(slots=True)
class ReportSnapshotRecord:
    id: UUID
    report_type: str
    window_start: date
    window_end: date
    title: str
    headline: str | None
    summary: str | None
    payload: dict[str, Any]
    generation_trigger: str
    generated_at: datetime
    created_at: datetime
    updated_at: datetime

    def to_list_item_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "report_type": self.report_type,
            "window_start": self.window_start,
            "window_end": self.window_end,
            "title": self.title,
            "headline": self.headline,
            "summary": self.summary,
            "generation_trigger": self.generation_trigger,
            "generated_at": self.generated_at,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    def to_dict(self) -> dict[str, Any]:
        payload = self.to_list_item_dict()
        payload["payload"] = dict(self.payload)
        return payload


@dataclass(slots=True)
class ReportGenerationResult:
    status: str
    report: ReportSnapshotRecord

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "report": self.report.to_dict(),
        }


def _coerce_report_type(value: ReportType | str) -> ReportType:
    if isinstance(value, ReportType):
        return value
    return ReportType(str(value))


def _enum_value(value: object) -> str | None:
    if value is None:
        return None
    if hasattr(value, "value"):
        return str(value.value)
    return str(value)


def _normalize_text(value: object) -> str | None:
    if value is None:
        return None
    normalized = " ".join(str(value).split())
    return normalized or None


def _serialize_json(value: Any) -> Any:
    if is_dataclass(value):
        return _serialize_json(asdict(value))
    if isinstance(value, dict):
        return {str(key): _serialize_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_serialize_json(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Decimal):
        return float(value)
    if hasattr(value, "value"):
        return _serialize_json(value.value)
    return value


def _resolve_report_window(
    report_type: ReportType,
    *,
    window_end: date | None = None,
    as_of: datetime | None = None,
) -> tuple[date, date]:
    if window_end is not None:
        effective_end = window_end
    else:
        today = (as_of or datetime.now(UTC)).date()
        if report_type is ReportType.DAILY:
            effective_end = today - timedelta(days=1)
        else:
            effective_end = today - timedelta(days=today.weekday() + 1)

    if report_type is ReportType.DAILY:
        return effective_end, effective_end
    return effective_end - timedelta(days=6), effective_end


def _window_datetimes(window_start: date, window_end: date) -> tuple[datetime, datetime]:
    start_dt = datetime.combine(window_start, dt_time.min, tzinfo=UTC)
    end_dt = datetime.combine(window_end + timedelta(days=1), dt_time.min, tzinfo=UTC)
    return start_dt, end_dt


def _event_seen_at(event: PolicyEvent) -> datetime:
    return event.first_seen_at or event.created_at or event.updated_at or datetime.now(UTC)


def _event_country_values(event: PolicyEvent) -> list[str]:
    return [
        value
        for value in (_enum_value(item) for item in list(event.countries or []))
        if value is not None
    ]


def _impact_rank(value: object) -> int:
    impact_value = _enum_value(value)
    if impact_value == ImpactRating.CRITICAL.value:
        return 4
    if impact_value == ImpactRating.HIGH.value:
        return 3
    if impact_value == ImpactRating.MEDIUM.value:
        return 2
    if impact_value == ImpactRating.LOW.value:
        return 1
    return 0


def _sorted_breakdown(counter: Counter[str]) -> list[dict[str, Any]]:
    return [
        {"label": label, "count": count}
        for label, count in sorted(counter.items(), key=lambda item: (-item[1], item[0]))
    ]


def _build_timeline(
    events: list[PolicyEvent],
    *,
    window_start: date,
    window_end: date,
) -> list[dict[str, Any]]:
    points: dict[date, dict[str, int]] = {
        window_start + timedelta(days=offset): {
            "event_count": 0,
            "high_impact_count": 0,
            "conflict_count": 0,
        }
        for offset in range((window_end - window_start).days + 1)
    }

    for event in events:
        bucket_date = _event_seen_at(event).astimezone(UTC).date()
        if bucket_date not in points:
            continue
        bucket = points[bucket_date]
        bucket["event_count"] += 1
        if _enum_value(event.impact_rating) in HIGH_IMPACT_RATINGS:
            bucket["high_impact_count"] += 1
        if bool(event.knowledge_conflict):
            bucket["conflict_count"] += 1

    return [
        {
            "date": point_date,
            **points[point_date],
        }
        for point_date in sorted(points)
    ]


def _build_top_events(events: list[PolicyEvent], *, limit: int) -> list[dict[str, Any]]:
    ranked = sorted(
        events,
        key=lambda event: (
            _impact_rank(event.impact_rating),
            _event_seen_at(event),
            int(getattr(event, "source_count", 0) or 0),
        ),
        reverse=True,
    )
    items: list[dict[str, Any]] = []
    for event in ranked[: max(1, limit)]:
        items.append(
            {
                "event_id": event.id,
                "countries": _event_country_values(event),
                "policy_type": _enum_value(event.policy_type),
                "impact_rating": _enum_value(event.impact_rating),
                "current_state": _enum_value(event.current_state),
                "summary_zh": event.summary_zh,
                "summary_en": event.summary_en,
                "issuing_body": event.issuing_body,
                "effective_date": event.effective_date,
                "source_count": int(getattr(event, "source_count", 0) or 0),
                "knowledge_conflict": bool(event.knowledge_conflict),
                "updated_at": event.updated_at,
            }
        )
    return items


def _report_latest_item(event: PolicyEvent, *, country: str) -> LatestNewsItem:
    impact_value = _enum_value(event.impact_rating)
    policy_value = _enum_value(event.policy_type)
    return LatestNewsItem(
        country=country,
        country_label=country,
        title=_normalize_text(event.summary_zh) or _normalize_text(event.summary_en),
        summary=_normalize_text(event.summary_zh) or _normalize_text(event.summary_en),
        source_name=_normalize_text(event.issuing_body),
        source_url=None,
        published_at=_event_seen_at(event).astimezone(UTC).strftime("%Y-%m-%d"),
        event_id=str(event.id),
        policy_type=policy_value,
        policy_type_label=policy_value,
        impact_rating=impact_value,
        impact_rating_label=impact_value,
        status=_enum_value(event.current_state),
    )


def build_report_daily_briefing(
    session: Session,
    events: list[PolicyEvent],
    *,
    country_counter: Counter[str],
) -> Any:
    items: list[LatestNewsItem] = []
    for event in events:
        for country in _event_country_values(event):
            items.append(_report_latest_item(event, country=country))
    diagnostics = get_source_coverage_diagnostics(session)
    coverage_rows = [
        row for row in diagnostics.countries if str(row.country).upper() in set(country_counter)
    ]
    return build_daily_briefing_from_latest_items(
        items=items,
        coverage_rows=coverage_rows,
        settings=get_settings(),
    )


def _list_report_events(
    session: Session,
    *,
    window_start: date,
    window_end: date,
) -> list[PolicyEvent]:
    start_dt, end_dt = _window_datetimes(window_start, window_end)
    seen_at = sa.func.coalesce(PolicyEvent.first_seen_at, PolicyEvent.created_at)
    stmt = (
        sa.select(PolicyEvent)
        .where(PolicyEvent.deleted_at.is_(None))
        .where(seen_at >= start_dt)
        .where(seen_at < end_dt)
        .order_by(PolicyEvent.updated_at.desc(), PolicyEvent.created_at.desc())
    )
    return list(session.scalars(stmt).all())


def _find_existing_snapshot(
    session: Session,
    *,
    report_type: ReportType,
    window_start: date,
    window_end: date,
) -> ReportSnapshot | None:
    stmt = (
        sa.select(ReportSnapshot)
        .where(ReportSnapshot.report_type == report_type.value)
        .where(ReportSnapshot.window_start == window_start)
        .where(ReportSnapshot.window_end == window_end)
        .limit(1)
    )
    return session.scalar(stmt)


def _report_title(report_type: ReportType, *, window_start: date, window_end: date) -> str:
    if report_type is ReportType.DAILY:
        return f"Policy Insight Daily Report | {window_end.isoformat()}"
    return f"Policy Insight Weekly Report | {window_start.isoformat()} to {window_end.isoformat()}"


def _build_key_points(
    *,
    event_count: int,
    high_impact_count: int,
    review_queue_count: int,
    knowledge_backlog_events: int,
    source_alerting_count: int,
    qa_total_requests: int,
    qa_fallback_requests: int,
) -> list[str]:
    points = [(f"窗口内纳入 {event_count} 条事件，其中 {high_impact_count} 条为 high/critical。")]
    if review_queue_count > 0:
        points.append(f"当前仍有 {review_queue_count} 条事件处于人工关注队列。")
    if knowledge_backlog_events > 0:
        points.append(f"知识冲突待处理事件 {knowledge_backlog_events} 条。")
    if source_alerting_count > 0:
        points.append(f"source 告警态来源 {source_alerting_count} 个。")
    if qa_total_requests > 0:
        points.append(f"QA 本周期请求 {qa_total_requests} 次，fallback {qa_fallback_requests} 次。")
    return points


def _snapshot_to_record(snapshot: ReportSnapshot) -> ReportSnapshotRecord:
    return ReportSnapshotRecord(
        id=snapshot.id,
        report_type=str(snapshot.report_type),
        window_start=snapshot.window_start,
        window_end=snapshot.window_end,
        title=snapshot.title,
        headline=snapshot.headline,
        summary=snapshot.summary,
        payload=dict(snapshot.payload or _EMPTY_PAYLOAD),
        generation_trigger=str(snapshot.generation_trigger),
        generated_at=snapshot.generated_at,
        created_at=snapshot.created_at,
        updated_at=snapshot.updated_at,
    )


def list_report_snapshots(
    session: Session,
    *,
    report_type: ReportType | str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> list[ReportSnapshotRecord]:
    stmt = sa.select(ReportSnapshot)
    if report_type is not None:
        stmt = stmt.where(ReportSnapshot.report_type == _coerce_report_type(report_type).value)
    stmt = (
        stmt.order_by(ReportSnapshot.generated_at.desc(), ReportSnapshot.created_at.desc())
        .limit(max(1, limit))
        .offset(max(0, offset))
    )
    return [_snapshot_to_record(item) for item in session.scalars(stmt).all()]


def count_report_snapshots(
    session: Session,
    *,
    report_type: ReportType | str | None = None,
) -> int:
    stmt = sa.select(ReportSnapshot)
    if report_type is not None:
        stmt = stmt.where(ReportSnapshot.report_type == _coerce_report_type(report_type).value)
    stmt = stmt.with_only_columns(sa.func.count(ReportSnapshot.id)).order_by(None)
    return int(session.scalar(stmt) or 0)


def get_report_snapshot(
    session: Session,
    report_id: UUID,
) -> ReportSnapshotRecord:
    snapshot = session.get(ReportSnapshot, report_id)
    if snapshot is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Report snapshot not found",
        )
    return _snapshot_to_record(snapshot)


def get_latest_report_snapshot(
    session: Session,
    *,
    report_type: ReportType | str = ReportType.DAILY,
) -> ReportSnapshotRecord:
    stmt = (
        sa.select(ReportSnapshot)
        .where(ReportSnapshot.report_type == _coerce_report_type(report_type).value)
        .order_by(ReportSnapshot.generated_at.desc(), ReportSnapshot.created_at.desc())
        .limit(1)
    )
    snapshot = session.scalar(stmt)
    if snapshot is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Report snapshot not found",
        )
    return _snapshot_to_record(snapshot)


def generate_report_snapshot(
    session: Session,
    *,
    report_type: ReportType | str,
    window_end: date | None = None,
    force: bool = False,
    generation_trigger: str = "manual",
) -> ReportGenerationResult:
    effective_report_type = _coerce_report_type(report_type)
    generated_at = datetime.now(UTC)
    window_start, effective_window_end = _resolve_report_window(
        effective_report_type,
        window_end=window_end,
        as_of=generated_at,
    )
    existing = _find_existing_snapshot(
        session,
        report_type=effective_report_type,
        window_start=window_start,
        window_end=effective_window_end,
    )
    if existing is not None and not force:
        return ReportGenerationResult(
            status="reused",
            report=_snapshot_to_record(existing),
        )

    events = _list_report_events(
        session,
        window_start=window_start,
        window_end=effective_window_end,
    )
    title, headline, summary, payload = _compose_report_content(
        session,
        events,
        report_type=effective_report_type,
        window_start=window_start,
        window_end=effective_window_end,
        generated_at=generated_at,
    )

    if existing is None:
        snapshot = ReportSnapshot(
            report_type=effective_report_type.value,
            window_start=window_start,
            window_end=effective_window_end,
            title=title,
            headline=headline,
            summary=summary,
            payload=payload,
            generation_trigger=generation_trigger,
            generated_at=generated_at,
            created_at=generated_at,
            updated_at=generated_at,
        )
        session.add(snapshot)
        status_value = "created"
    else:
        existing.title = title
        existing.headline = headline
        existing.summary = summary
        existing.payload = payload
        existing.generation_trigger = generation_trigger
        existing.generated_at = generated_at
        existing.updated_at = generated_at
        snapshot = existing
        status_value = "updated"

    session.commit()
    return ReportGenerationResult(
        status=status_value,
        report=_snapshot_to_record(snapshot),
    )


def _compose_report_content(
    session: Session,
    events: list[PolicyEvent],
    *,
    report_type: ReportType,
    window_start: date,
    window_end: date,
    generated_at: datetime,
) -> tuple[str, str | None, str | None, dict[str, Any]]:
    settings = get_settings()
    highlight_limit = max(1, settings.report_event_highlight_limit)
    source_limit = max(1, settings.report_problem_source_limit)

    country_counter: Counter[str] = Counter()
    policy_type_counter: Counter[str] = Counter()
    impact_counter: Counter[str] = Counter()
    state_counter: Counter[str] = Counter()
    issuing_body_counter: Counter[str] = Counter()

    high_impact_count = 0
    review_queue_count = 0
    conflict_event_count = 0

    for event in events:
        country_counter.update(_event_country_values(event))

        policy_type = _enum_value(event.policy_type) or "unknown"
        impact_rating = _enum_value(event.impact_rating) or "unknown"
        current_state = _enum_value(event.current_state) or "unknown"
        issuing_body = _normalize_text(event.issuing_body) or "unknown"

        policy_type_counter[policy_type] += 1
        impact_counter[impact_rating] += 1
        state_counter[current_state] += 1
        issuing_body_counter[issuing_body] += 1

        if impact_rating in HIGH_IMPACT_RATINGS:
            high_impact_count += 1
        if current_state in REVIEW_QUEUE_STATES or bool(event.knowledge_conflict):
            review_queue_count += 1
        if bool(event.knowledge_conflict):
            conflict_event_count += 1

    knowledge_summary = get_knowledge_conflict_summary(session)
    knowledge_trends = get_knowledge_conflict_trends(
        session,
        days=(window_end - window_start).days + 1,
        end_date=window_end,
    )
    qa_summary = get_qa_usage_summary(
        session,
        days=(window_end - window_start).days + 1,
        end_date=window_end,
    )
    _, window_end_dt = _window_datetimes(window_start, window_end)
    source_as_of = min(generated_at, window_end_dt - timedelta(seconds=1))
    source_dashboard = get_source_dashboard(
        session,
        as_of=source_as_of,
        active_alert_limit=source_limit,
        recent_runs_limit=source_limit,
        problem_source_limit=source_limit,
    )
    daily_briefing = build_report_daily_briefing(
        session,
        events,
        country_counter=country_counter,
    )

    event_count = len(events)
    title = _report_title(report_type, window_start=window_start, window_end=window_end)
    headline = daily_briefing.overview
    summary = (
        f"窗口内新增 {event_count} 条有效事件，"
        f"覆盖 {len(country_counter)} 个国家、{len(policy_type_counter)} 类政策主题；"
        f"{daily_briefing.overview}"
    )

    key_points = _build_key_points(
        event_count=event_count,
        high_impact_count=high_impact_count,
        review_queue_count=review_queue_count,
        knowledge_backlog_events=knowledge_summary.unresolved_event_count,
        source_alerting_count=source_dashboard.summary.alerting_sources,
        qa_total_requests=qa_summary.total_requests,
        qa_fallback_requests=(
            qa_summary.retrieval_fallback_requests + qa_summary.answer_fallback_requests
        ),
    )

    top_events = _build_top_events(events, limit=highlight_limit)
    timeline = _build_timeline(
        events,
        window_start=window_start,
        window_end=window_end,
    )
    payload = {
        "window": {
            "report_type": report_type.value,
            "window_start": window_start,
            "window_end": window_end,
            "generated_at": generated_at,
        },
        "daily_briefing": daily_briefing.to_dict(),
        "overview": {
            "event_count": event_count,
            "high_impact_count": high_impact_count,
            "conflict_event_count": conflict_event_count,
            "review_queue_count": review_queue_count,
            "country_coverage_count": len(country_counter),
            "policy_type_coverage_count": len(policy_type_counter),
            "qa_total_requests": qa_summary.total_requests,
            "qa_fallback_requests": (
                qa_summary.retrieval_fallback_requests + qa_summary.answer_fallback_requests
            ),
            "source_alerting_count": source_dashboard.summary.alerting_sources,
        },
        "key_points": key_points,
        "distributions": {
            "by_country": _sorted_breakdown(country_counter),
            "by_policy_type": _sorted_breakdown(policy_type_counter),
            "by_impact_rating": _sorted_breakdown(impact_counter),
            "by_state": _sorted_breakdown(state_counter),
            "by_issuing_body": _sorted_breakdown(issuing_body_counter)[:highlight_limit],
        },
        "top_events": top_events,
        "timeline": timeline,
        "knowledge": {
            "summary": knowledge_summary.to_dict(),
            "trends": knowledge_trends.to_dict(),
        },
        "qa": qa_summary.to_dict(),
        "sources": source_dashboard.to_dict(),
    }
    payload = _serialize_json(payload)
    return title, headline, summary, payload


__all__ = [
    "ReportGenerationResult",
    "ReportSnapshotRecord",
    "count_report_snapshots",
    "generate_report_snapshot",
    "get_latest_report_snapshot",
    "get_report_snapshot",
    "list_report_snapshots",
]
