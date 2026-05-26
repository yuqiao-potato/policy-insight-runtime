from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from policy_insight.domain.enums import ArticleState, EntityType, EventState, ReportType
from policy_insight.models.content import CleanedArticle, RawContent
from policy_insight.models.event import EventSource, PolicyEvent
from policy_insight.models.source import Source
from policy_insight.services.report_service import generate_report_snapshot
from policy_insight.services.state_transition_service import record_state_transition

DEFAULT_CLEANING_REPLAY_STATES = {
    ArticleState.RAW_QUEUED,
    ArticleState.CLEANING,
    ArticleState.ERROR,
}
DEFAULT_NORMALIZATION_REPLAY_STATES = {
    ArticleState.MATCHING,
}
DEFAULT_ANALYSIS_REPLAY_STATES = {
    EventState.PENDING_ANALYSIS,
    EventState.NEEDS_REANALYSIS,
    EventState.ANALYZING_T1,
    EventState.ANALYZING_T2,
    EventState.VALIDATING,
    EventState.VALIDATION_FAILED,
    EventState.ERROR,
}
DEFAULT_NOTIFICATION_REPLAY_STATES = {
    EventState.VALIDATED,
    EventState.NOTIFIED,
}
ANALYSIS_QUEUE_READY_STATES = {
    EventState.PENDING_ANALYSIS.value,
    EventState.NEEDS_REANALYSIS.value,
    EventState.ANALYZING_T1.value,
}
SOURCE_HARDENING_DEFAULT_STAGES = [
    "cleaning",
    "normalization",
    "analysis",
    "notification",
]


@dataclass(slots=True)
class PipelineReplayResult:
    stage: str
    matched_count: int
    queued_count: int
    updated_state_count: int
    queued_ids: list[UUID]
    updated_state_ids: list[UUID]
    skipped_count: int
    skipped_ids: list[str]
    dry_run: bool = False
    dispatched_count: int = 0
    preview_count: int = 0
    dispatched_ids: list[UUID] = field(default_factory=list)
    preview_items: list[PipelineReplayPreviewItem] = field(default_factory=list)
    preview_summary: PipelineReplayPreviewSummary = field(
        default_factory=lambda: PipelineReplayPreviewSummary(total_count=0)
    )
    queued_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class PipelineReplayPreviewItem:
    entity_type: str
    entity_id: UUID
    source_id: UUID | None = None
    current_state: str | None = None
    title: str | None = None
    url: str | None = None
    summary: str | None = None
    timestamp: datetime | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class PipelineReplayPreviewFacet:
    key: str
    count: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class PipelineReplayPreviewSummary:
    total_count: int
    by_entity_type: list[PipelineReplayPreviewFacet] = field(default_factory=list)
    by_source_id: list[PipelineReplayPreviewFacet] = field(default_factory=list)
    by_current_state: list[PipelineReplayPreviewFacet] = field(default_factory=list)
    by_country: list[PipelineReplayPreviewFacet] = field(default_factory=list)
    by_relevance_label: list[PipelineReplayPreviewFacet] = field(default_factory=list)
    by_impact_rating: list[PipelineReplayPreviewFacet] = field(default_factory=list)
    by_policy_type: list[PipelineReplayPreviewFacet] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class SourceHardeningReplayPlanResult:
    source_id: UUID
    source_name: str
    source_event_ids: list[UUID]
    source_event_preview_items: list[PipelineReplayPreviewItem]
    stages: list[PipelineReplayResult]
    source_event_preview_summary: PipelineReplayPreviewSummary = field(
        default_factory=lambda: PipelineReplayPreviewSummary(total_count=0)
    )
    executed_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def to_dict(self) -> dict[str, object]:
        return {
            "source_id": self.source_id,
            "source_name": self.source_name,
            "source_event_ids": list(self.source_event_ids),
            "source_event_preview_items": [
                item.to_dict() for item in self.source_event_preview_items
            ],
            "source_event_preview_summary": self.source_event_preview_summary.to_dict(),
            "source_event_count": len(self.source_event_ids),
            "stage_count": len(self.stages),
            "stages": [item.to_dict() for item in self.stages],
            "executed_at": self.executed_at,
        }


@dataclass(slots=True)
class ReportBackfillItemResult:
    report_id: UUID
    report_type: ReportType
    window_start: date
    window_end: date
    status: str
    generated_at: datetime

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class ReportBackfillResult:
    report_type: ReportType
    requested_window_count: int
    created_count: int
    updated_count: int
    reused_count: int
    failed_count: int
    items: list[ReportBackfillItemResult]
    failed_windows: list[str]
    executed_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def to_dict(self) -> dict[str, object]:
        return {
            "report_type": self.report_type,
            "requested_window_count": self.requested_window_count,
            "created_count": self.created_count,
            "updated_count": self.updated_count,
            "reused_count": self.reused_count,
            "failed_count": self.failed_count,
            "items": [item.to_dict() for item in self.items],
            "failed_windows": list(self.failed_windows),
            "executed_at": self.executed_at,
        }


def _article_state_value(value: ArticleState | str | None) -> str | None:
    if value is None:
        return None
    return value.value if hasattr(value, "value") else str(value)


def _event_state_value(value: EventState | str | None) -> str | None:
    if value is None:
        return None
    return value.value if hasattr(value, "value") else str(value)


def _enum_value(value) -> str | None:
    if value is None:
        return None
    return value.value if hasattr(value, "value") else str(value)


def _slice_preview_items(
    items: list[PipelineReplayPreviewItem],
    preview_limit: int,
) -> list[PipelineReplayPreviewItem]:
    if preview_limit <= 0:
        return []
    return items[:preview_limit]


def _normalize_preview_facet_key(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "value"):
        value = value.value
    if isinstance(value, str):
        key = value.strip()
        return key or None
    return str(value)


def _build_preview_facets(values: list[Any]) -> list[PipelineReplayPreviewFacet]:
    counts: Counter[str] = Counter()
    for value in values:
        key = _normalize_preview_facet_key(value)
        if key is None:
            continue
        counts[key] += 1
    return [
        PipelineReplayPreviewFacet(key=key, count=count)
        for key, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ]


def _build_raw_content_preview_summary(items: list[RawContent]) -> PipelineReplayPreviewSummary:
    return PipelineReplayPreviewSummary(
        total_count=len(items),
        by_entity_type=_build_preview_facets(["raw_content"] * len(items)),
        by_source_id=_build_preview_facets([item.source_id for item in items]),
    )


def _build_article_preview_summary(
    items: list[CleanedArticle],
) -> PipelineReplayPreviewSummary:
    return PipelineReplayPreviewSummary(
        total_count=len(items),
        by_entity_type=_build_preview_facets(["cleaned_article"] * len(items)),
        by_source_id=_build_preview_facets([item.source_id for item in items]),
        by_current_state=_build_preview_facets(
            [_article_state_value(item.current_state) for item in items]
        ),
        by_country=_build_preview_facets(
            [country for item in items for country in (item.countries or [])]
        ),
        by_relevance_label=_build_preview_facets(
            [_enum_value(item.relevance_label) for item in items]
        ),
        by_policy_type=_build_preview_facets([_enum_value(item.event_type_hint) for item in items]),
    )


def _build_event_preview_summary(items: list[PolicyEvent]) -> PipelineReplayPreviewSummary:
    return PipelineReplayPreviewSummary(
        total_count=len(items),
        by_entity_type=_build_preview_facets(["policy_event"] * len(items)),
        by_current_state=_build_preview_facets(
            [_event_state_value(item.current_state) for item in items]
        ),
        by_country=_build_preview_facets(
            [country for item in items for country in (item.countries or [])]
        ),
        by_impact_rating=_build_preview_facets([_enum_value(item.impact_rating) for item in items]),
        by_policy_type=_build_preview_facets([_enum_value(item.policy_type) for item in items]),
    )


def _build_raw_content_preview_items(
    items: list[RawContent],
    *,
    preview_limit: int,
) -> list[PipelineReplayPreviewItem]:
    previews = [
        PipelineReplayPreviewItem(
            entity_type="raw_content",
            entity_id=item.id,
            source_id=item.source_id,
            url=item.url,
            timestamp=item.collected_at,
            metadata={
                "canonical_url": item.canonical_url,
            },
        )
        for item in items
    ]
    return _slice_preview_items(previews, preview_limit)


def _build_article_preview_items(
    items: list[CleanedArticle],
    *,
    preview_limit: int,
) -> list[PipelineReplayPreviewItem]:
    previews = [
        PipelineReplayPreviewItem(
            entity_type="cleaned_article",
            entity_id=item.id,
            source_id=item.source_id,
            current_state=_article_state_value(item.current_state),
            title=item.title,
            summary=item.semantic_summary,
            timestamp=item.published_at or item.created_at,
            metadata={
                "relevance_label": _enum_value(item.relevance_label),
                "countries": [
                    _enum_value(country) or str(country) for country in (item.countries or [])
                ],
                "event_type_hint": _enum_value(item.event_type_hint),
            },
        )
        for item in items
    ]
    return _slice_preview_items(previews, preview_limit)


def _build_event_preview_items(
    items: list[PolicyEvent],
    *,
    preview_limit: int,
) -> list[PipelineReplayPreviewItem]:
    previews = [
        PipelineReplayPreviewItem(
            entity_type="policy_event",
            entity_id=item.id,
            current_state=_event_state_value(item.current_state),
            summary=item.summary_zh,
            timestamp=item.first_seen_at or item.created_at,
            metadata={
                "impact_rating": _enum_value(item.impact_rating),
                "policy_type": _enum_value(item.policy_type),
                "countries": [
                    _enum_value(country) or str(country) for country in (item.countries or [])
                ],
            },
        )
        for item in items
    ]
    return _slice_preview_items(previews, preview_limit)


def _apply_datetime_window(
    stmt,
    column,
    *,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
):
    if window_start is not None:
        stmt = stmt.where(column >= window_start)
    if window_end is not None:
        stmt = stmt.where(column <= window_end)
    return stmt


def _fetch_raw_contents_for_cleaning_replay(
    session: Session,
    *,
    raw_content_ids: list[UUID] | None = None,
    source_id: UUID | None = None,
    article_states: list[ArticleState] | None = None,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    limit: int = 50,
) -> list[RawContent]:
    stmt = sa.select(RawContent).outerjoin(
        CleanedArticle,
        CleanedArticle.raw_content_id == RawContent.id,
    )
    if raw_content_ids:
        stmt = stmt.where(RawContent.id.in_(raw_content_ids))
    else:
        effective_states = article_states or sorted(
            DEFAULT_CLEANING_REPLAY_STATES,
            key=lambda item: item.value,
        )
        stmt = stmt.where(
            sa.or_(
                CleanedArticle.id.is_(None),
                CleanedArticle.current_state.in_(effective_states),
            )
        )
    if source_id is not None:
        stmt = stmt.where(RawContent.source_id == source_id)
    stmt = _apply_datetime_window(
        stmt,
        RawContent.collected_at,
        window_start=window_start,
        window_end=window_end,
    )
    stmt = stmt.order_by(RawContent.collected_at.desc(), RawContent.created_at.desc()).limit(
        max(1, limit)
    )
    return list(session.scalars(stmt).all())


def _fetch_articles_for_normalization_replay(
    session: Session,
    *,
    article_ids: list[UUID] | None = None,
    source_id: UUID | None = None,
    states: list[ArticleState] | None = None,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    limit: int = 50,
) -> list[CleanedArticle]:
    stmt = sa.select(CleanedArticle).where(CleanedArticle.deleted_at.is_(None))
    if article_ids:
        stmt = stmt.where(CleanedArticle.id.in_(article_ids))
    else:
        effective_states = states or sorted(
            DEFAULT_NORMALIZATION_REPLAY_STATES,
            key=lambda item: item.value,
        )
        stmt = stmt.where(CleanedArticle.current_state.in_(effective_states))
    if source_id is not None:
        stmt = stmt.where(CleanedArticle.source_id == source_id)
    stmt = _apply_datetime_window(
        stmt,
        sa.func.coalesce(CleanedArticle.published_at, CleanedArticle.created_at),
        window_start=window_start,
        window_end=window_end,
    )
    stmt = stmt.order_by(CleanedArticle.updated_at.desc(), CleanedArticle.created_at.desc()).limit(
        max(1, limit)
    )
    return list(session.scalars(stmt).all())


def _fetch_events_for_replay(
    session: Session,
    *,
    event_ids: list[UUID] | None = None,
    states: list[EventState] | None = None,
    default_states: set[EventState] | None = None,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    limit: int = 50,
) -> list[PolicyEvent]:
    stmt = sa.select(PolicyEvent).where(PolicyEvent.deleted_at.is_(None))
    if event_ids:
        stmt = stmt.where(PolicyEvent.id.in_(event_ids))
    else:
        effective_states = states or sorted(
            default_states or set(),
            key=lambda item: item.value,
        )
        if effective_states:
            stmt = stmt.where(PolicyEvent.current_state.in_(effective_states))
    stmt = _apply_datetime_window(
        stmt,
        sa.func.coalesce(PolicyEvent.first_seen_at, PolicyEvent.created_at),
        window_start=window_start,
        window_end=window_end,
    )
    stmt = stmt.order_by(PolicyEvent.updated_at.desc(), PolicyEvent.created_at.desc()).limit(
        max(1, limit)
    )
    return list(session.scalars(stmt).all())


def _empty_pipeline_replay_result(
    stage: str,
    *,
    queued_at: datetime,
) -> PipelineReplayResult:
    return PipelineReplayResult(
        stage=stage,
        matched_count=0,
        queued_count=0,
        updated_state_count=0,
        queued_ids=[],
        updated_state_ids=[],
        skipped_count=0,
        skipped_ids=[],
        preview_count=0,
        preview_items=[],
        queued_at=queued_at,
    )


def _fetch_source_event_ids_for_replay(
    session: Session,
    *,
    source_id: UUID,
    states: list[EventState] | None = None,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    limit: int = 50,
) -> list[UUID]:
    article_time_expr = sa.func.coalesce(CleanedArticle.published_at, CleanedArticle.created_at)
    event_time_expr = sa.func.coalesce(PolicyEvent.first_seen_at, PolicyEvent.created_at)
    latest_article_time = sa.func.max(article_time_expr).label("latest_article_time")
    latest_event_time = sa.func.max(event_time_expr).label("latest_event_time")
    stmt = (
        sa.select(PolicyEvent.id, latest_article_time, latest_event_time)
        .join(EventSource, EventSource.event_id == PolicyEvent.id)
        .join(CleanedArticle, CleanedArticle.id == EventSource.article_id)
        .where(PolicyEvent.deleted_at.is_(None))
        .where(CleanedArticle.deleted_at.is_(None))
        .where(CleanedArticle.source_id == source_id)
        .group_by(PolicyEvent.id)
    )
    if states:
        stmt = stmt.where(PolicyEvent.current_state.in_(states))
    stmt = _apply_datetime_window(
        stmt,
        article_time_expr,
        window_start=window_start,
        window_end=window_end,
    )
    stmt = stmt.order_by(
        latest_article_time.desc(),
        latest_event_time.desc(),
        PolicyEvent.id.desc(),
    )
    stmt = stmt.limit(max(1, limit))
    return [row[0] for row in session.execute(stmt).all()]


def replay_cleaning_pipeline(
    session: Session,
    *,
    raw_content_ids: list[UUID] | None = None,
    source_id: UUID | None = None,
    article_states: list[ArticleState] | None = None,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    limit: int = 50,
    preview_limit: int = 5,
    queued_at: datetime | None = None,
) -> PipelineReplayResult:
    replay_at = queued_at or datetime.now(UTC)
    items = _fetch_raw_contents_for_cleaning_replay(
        session,
        raw_content_ids=raw_content_ids,
        source_id=source_id,
        article_states=article_states,
        window_start=window_start,
        window_end=window_end,
        limit=limit,
    )
    queued_ids = [item.id for item in items]
    preview_items = _build_raw_content_preview_items(items, preview_limit=preview_limit)
    preview_summary = _build_raw_content_preview_summary(items)
    return PipelineReplayResult(
        stage="cleaning",
        matched_count=len(items),
        queued_count=len(queued_ids),
        updated_state_count=0,
        queued_ids=queued_ids,
        updated_state_ids=[],
        skipped_count=0,
        skipped_ids=[],
        preview_count=len(preview_items),
        preview_items=preview_items,
        preview_summary=preview_summary,
        queued_at=replay_at,
    )


def replay_article_normalization(
    session: Session,
    *,
    article_ids: list[UUID] | None = None,
    source_id: UUID | None = None,
    states: list[ArticleState] | None = None,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    limit: int = 50,
    reset_state_to_matching: bool = False,
    dry_run: bool = False,
    preview_limit: int = 5,
    queued_at: datetime | None = None,
    triggered_by: str = "ops_replay",
) -> PipelineReplayResult:
    replay_at = queued_at or datetime.now(UTC)
    articles = _fetch_articles_for_normalization_replay(
        session,
        article_ids=article_ids,
        source_id=source_id,
        states=states,
        window_start=window_start,
        window_end=window_end,
        limit=limit,
    )
    queued_ids: list[UUID] = []
    updated_state_ids: list[UUID] = []
    skipped_ids: list[str] = []
    preview_items = _build_article_preview_items(articles, preview_limit=preview_limit)
    preview_summary = _build_article_preview_summary(articles)

    for article in articles:
        current_state = _article_state_value(article.current_state) or "unknown"
        if current_state != ArticleState.MATCHING.value:
            if not reset_state_to_matching:
                skipped_ids.append(f"{article.id}:state={current_state}")
                continue
            updated_state_ids.append(article.id)
            if not dry_run:
                article.current_state = ArticleState.MATCHING
                article.updated_at = replay_at
                session.add(article)
                record_state_transition(
                    session,
                    entity_type=EntityType.ARTICLE,
                    entity_id=article.id,
                    from_state=current_state,
                    to_state=ArticleState.MATCHING.value,
                    triggered_by=triggered_by,
                    reason="Replay normalization requested",
                    metadata={"replay_stage": "normalization"},
                )
        queued_ids.append(article.id)

    if updated_state_ids and not dry_run:
        session.commit()

    return PipelineReplayResult(
        stage="normalization",
        matched_count=len(articles),
        queued_count=len(queued_ids),
        updated_state_count=len(updated_state_ids),
        queued_ids=queued_ids,
        updated_state_ids=updated_state_ids,
        skipped_count=len(skipped_ids),
        skipped_ids=skipped_ids,
        dry_run=dry_run,
        preview_count=len(preview_items),
        preview_items=preview_items,
        preview_summary=preview_summary,
        queued_at=replay_at,
    )


def replay_event_analysis(
    session: Session,
    *,
    event_ids: list[UUID] | None = None,
    states: list[EventState] | None = None,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    limit: int = 50,
    target_state: EventState = EventState.NEEDS_REANALYSIS,
    dry_run: bool = False,
    preview_limit: int = 5,
    queued_at: datetime | None = None,
    triggered_by: str = "ops_replay",
) -> PipelineReplayResult:
    replay_at = queued_at or datetime.now(UTC)
    events = _fetch_events_for_replay(
        session,
        event_ids=event_ids,
        states=states,
        default_states=DEFAULT_ANALYSIS_REPLAY_STATES,
        window_start=window_start,
        window_end=window_end,
        limit=limit,
    )
    queued_ids: list[UUID] = []
    updated_state_ids: list[UUID] = []
    skipped_ids: list[str] = []
    preview_items = _build_event_preview_items(events, preview_limit=preview_limit)
    preview_summary = _build_event_preview_summary(events)

    replayable_states = {item.value for item in DEFAULT_ANALYSIS_REPLAY_STATES}
    for event in events:
        current_state = _event_state_value(event.current_state) or "unknown"
        if current_state not in replayable_states:
            skipped_ids.append(f"{event.id}:state={current_state}")
            continue
        if current_state not in ANALYSIS_QUEUE_READY_STATES:
            updated_state_ids.append(event.id)
            if not dry_run:
                event.current_state = target_state
                event.updated_at = replay_at
                session.add(event)
                session.flush()
                record_state_transition(
                    session,
                    entity_type=EntityType.EVENT,
                    entity_id=event.id,
                    from_state=current_state,
                    to_state=target_state.value,
                    triggered_by=triggered_by,
                    reason="Replay analysis requested",
                    metadata={"replay_stage": "analysis"},
                )
        queued_ids.append(event.id)

    if updated_state_ids and not dry_run:
        session.commit()

    return PipelineReplayResult(
        stage="analysis",
        matched_count=len(events),
        queued_count=len(queued_ids),
        updated_state_count=len(updated_state_ids),
        queued_ids=queued_ids,
        updated_state_ids=updated_state_ids,
        skipped_count=len(skipped_ids),
        skipped_ids=skipped_ids,
        dry_run=dry_run,
        preview_count=len(preview_items),
        preview_items=preview_items,
        preview_summary=preview_summary,
        queued_at=replay_at,
    )


def replay_event_notifications(
    session: Session,
    *,
    event_ids: list[UUID] | None = None,
    states: list[EventState] | None = None,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    limit: int = 50,
    preview_limit: int = 5,
    queued_at: datetime | None = None,
) -> PipelineReplayResult:
    replay_at = queued_at or datetime.now(UTC)
    events = _fetch_events_for_replay(
        session,
        event_ids=event_ids,
        states=states,
        default_states=DEFAULT_NOTIFICATION_REPLAY_STATES,
        window_start=window_start,
        window_end=window_end,
        limit=limit,
    )
    queued_ids: list[UUID] = []
    skipped_ids: list[str] = []
    replayable_states = {item.value for item in DEFAULT_NOTIFICATION_REPLAY_STATES}
    preview_items = _build_event_preview_items(events, preview_limit=preview_limit)
    preview_summary = _build_event_preview_summary(events)

    for event in events:
        current_state = _event_state_value(event.current_state) or "unknown"
        if current_state not in replayable_states:
            skipped_ids.append(f"{event.id}:state={current_state}")
            continue
        queued_ids.append(event.id)

    return PipelineReplayResult(
        stage="notification",
        matched_count=len(events),
        queued_count=len(queued_ids),
        updated_state_count=0,
        queued_ids=queued_ids,
        updated_state_ids=[],
        skipped_count=len(skipped_ids),
        skipped_ids=skipped_ids,
        preview_count=len(preview_items),
        preview_items=preview_items,
        preview_summary=preview_summary,
        queued_at=replay_at,
    )


def build_source_hardening_replay_plan(
    session: Session,
    *,
    source_id: UUID,
    stages: list[str] | None = None,
    article_states: list[ArticleState] | None = None,
    normalization_states: list[ArticleState] | None = None,
    analysis_states: list[EventState] | None = None,
    notification_states: list[EventState] | None = None,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    limit_per_stage: int = 50,
    reset_state_to_matching: bool = False,
    analysis_target_state: EventState = EventState.NEEDS_REANALYSIS,
    dry_run: bool = False,
    preview_limit: int = 5,
    queued_at: datetime | None = None,
) -> SourceHardeningReplayPlanResult:
    replay_at = queued_at or datetime.now(UTC)
    source = session.get(Source, source_id)
    if source is None:
        raise ValueError(f"Source not found: {source_id}")

    requested_stages = stages or list(SOURCE_HARDENING_DEFAULT_STAGES)
    normalized_stages = [
        stage for stage in SOURCE_HARDENING_DEFAULT_STAGES if stage in requested_stages
    ]

    related_event_ids = _fetch_source_event_ids_for_replay(
        session,
        source_id=source_id,
        window_start=window_start,
        window_end=window_end,
        limit=limit_per_stage,
    )
    source_events = (
        _fetch_events_for_replay(
            session,
            event_ids=related_event_ids,
            limit=max(1, len(related_event_ids)),
        )
        if related_event_ids
        else []
    )
    source_event_preview_items = _build_event_preview_items(
        source_events,
        preview_limit=preview_limit,
    )
    source_event_preview_summary = _build_event_preview_summary(source_events)

    results: list[PipelineReplayResult] = []
    for stage in normalized_stages:
        if stage == "cleaning":
            results.append(
                replay_cleaning_pipeline(
                    session,
                    source_id=source_id,
                    article_states=article_states,
                    window_start=window_start,
                    window_end=window_end,
                    limit=limit_per_stage,
                    preview_limit=preview_limit,
                    queued_at=replay_at,
                )
            )
            continue
        if stage == "normalization":
            results.append(
                replay_article_normalization(
                    session,
                    source_id=source_id,
                    states=normalization_states,
                    window_start=window_start,
                    window_end=window_end,
                    limit=limit_per_stage,
                    reset_state_to_matching=reset_state_to_matching,
                    dry_run=dry_run,
                    preview_limit=preview_limit,
                    queued_at=replay_at,
                    triggered_by="ops_source_hardening",
                )
            )
            continue

        stage_states = analysis_states if stage == "analysis" else notification_states
        stage_event_ids = _fetch_source_event_ids_for_replay(
            session,
            source_id=source_id,
            states=stage_states,
            window_start=window_start,
            window_end=window_end,
            limit=limit_per_stage,
        )
        if not stage_event_ids:
            results.append(_empty_pipeline_replay_result(stage, queued_at=replay_at))
            continue
        if stage == "analysis":
            results.append(
                replay_event_analysis(
                    session,
                    event_ids=stage_event_ids,
                    window_start=window_start,
                    window_end=window_end,
                    limit=limit_per_stage,
                    target_state=analysis_target_state,
                    dry_run=dry_run,
                    preview_limit=preview_limit,
                    queued_at=replay_at,
                    triggered_by="ops_source_hardening",
                )
            )
            continue
        results.append(
            replay_event_notifications(
                session,
                event_ids=stage_event_ids,
                window_start=window_start,
                window_end=window_end,
                limit=limit_per_stage,
                preview_limit=preview_limit,
                queued_at=replay_at,
            )
        )

    return SourceHardeningReplayPlanResult(
        source_id=source.id,
        source_name=source.name,
        source_event_ids=related_event_ids,
        source_event_preview_items=source_event_preview_items,
        source_event_preview_summary=source_event_preview_summary,
        stages=results,
        executed_at=replay_at,
    )


def _iter_report_window_ends(
    report_type: ReportType,
    *,
    start_date: date,
    end_date: date,
) -> list[date]:
    if report_type == ReportType.DAILY:
        return [
            start_date + timedelta(days=offset)
            for offset in range((end_date - start_date).days + 1)
        ]

    days_until_sunday = (6 - start_date.weekday()) % 7
    current = start_date + timedelta(days=days_until_sunday)
    window_ends: list[date] = []
    while current <= end_date:
        window_ends.append(current)
        current += timedelta(days=7)
    return window_ends


def backfill_report_snapshots(
    session: Session,
    *,
    report_type: ReportType,
    start_date: date,
    end_date: date,
    force: bool = False,
    generation_trigger: str | None = None,
) -> ReportBackfillResult:
    window_ends = _iter_report_window_ends(
        report_type,
        start_date=start_date,
        end_date=end_date,
    )
    trigger = generation_trigger or f"ops.backfill.{report_type.value}"
    items: list[ReportBackfillItemResult] = []
    failed_windows: list[str] = []
    created_count = 0
    updated_count = 0
    reused_count = 0

    for window_end in window_ends:
        try:
            result = generate_report_snapshot(
                session,
                report_type=report_type,
                window_end=window_end,
                force=force,
                generation_trigger=trigger,
            )
        except Exception as exc:  # pragma: no cover
            rollback = getattr(session, "rollback", None)
            if callable(rollback):
                rollback()
            failed_windows.append(f"{window_end.isoformat()}:{exc}")
            continue

        if result.status == "created":
            created_count += 1
        elif result.status == "updated":
            updated_count += 1
        else:
            reused_count += 1
        items.append(
            ReportBackfillItemResult(
                report_id=result.report.id,
                report_type=report_type,
                window_start=result.report.window_start,
                window_end=result.report.window_end,
                status=result.status,
                generated_at=result.report.generated_at,
            )
        )

    return ReportBackfillResult(
        report_type=report_type,
        requested_window_count=len(window_ends),
        created_count=created_count,
        updated_count=updated_count,
        reused_count=reused_count,
        failed_count=len(failed_windows),
        items=items,
        failed_windows=failed_windows,
        executed_at=datetime.now(UTC),
    )


__all__ = [
    "PipelineReplayResult",
    "ReportBackfillItemResult",
    "ReportBackfillResult",
    "SourceHardeningReplayPlanResult",
    "backfill_report_snapshots",
    "build_source_hardening_replay_plan",
    "replay_article_normalization",
    "replay_cleaning_pipeline",
    "replay_event_analysis",
    "replay_event_notifications",
]
