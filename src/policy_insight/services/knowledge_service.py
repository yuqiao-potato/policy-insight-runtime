from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from policy_insight.domain.enums import (
    CountryCode,
    EventState,
    ImpactRating,
    KnowledgeValueType,
    PolicyType,
)
from policy_insight.domain.events import KNOWLEDGE_BASE_UPDATE_REQUESTED
from policy_insight.models.event import KnowledgeBase, PolicyEvent
from policy_insight.services.bitable_sync_request_service import enqueue_bitable_sync_request
from policy_insight.services.outbox_service import enqueue_outbox_event

KNOWLEDGE_SYNC_READY_STATES = {
    EventState.VALIDATED.value,
    EventState.NOTIFIED.value,
    EventState.CONFIRMED.value,
}
DETECTED_VALUE_TOPICS = {
    PolicyType.TAX_CHANGE: {
        "percentage": "tax_rate",
        "currency": "tax_amount",
        "scaled_number": "tax_amount",
    },
    PolicyType.LICENSE_CHANGE: {
        "percentage": "license_rate",
        "currency": "license_amount",
        "scaled_number": "license_amount",
    },
}


@dataclass(slots=True)
class KnowledgeFact:
    country: CountryCode
    topic: str
    current_value: str
    value_type: KnowledgeValueType
    effective_date: date | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["country"] = self.country.value
        payload["value_type"] = self.value_type.value
        payload["effective_date"] = (
            self.effective_date.isoformat() if self.effective_date is not None else None
        )
        return payload


@dataclass(slots=True)
class KnowledgeSyncResult:
    event_id: str
    status: str
    fact_count: int
    created_count: int
    updated_count: int
    conflict_count: int
    knowledge_conflict: bool
    outbox_requested: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class KnowledgeConflictRecord:
    event_id: UUID
    countries: list[CountryCode]
    policy_type: PolicyType | None
    impact_rating: ImpactRating | None
    current_state: str | None
    summary_zh: str | None
    validation_status: str | None
    conflict_count: int
    conflict_topics: list[str]
    conflict_age_hours: float
    conflict_age_bucket: str
    created_at: datetime
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class KnowledgeConflictResolutionResult:
    event_id: str
    action: str
    operator: str
    resolved_count: int
    remaining_count: int
    resolved_topics: list[str]
    remaining_topics: list[str]
    knowledge_conflict: bool
    resolved_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class KnowledgeTopicSummary:
    topic: str
    count: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class KnowledgeActionSummary:
    action: str
    count: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class KnowledgeOperatorSummary:
    operator: str
    count: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class KnowledgeConflictSummary:
    unresolved_event_count: int
    unresolved_conflict_count: int
    resolved_event_count: int
    resolved_conflict_count: int
    unresolved_by_topic: list[KnowledgeTopicSummary]
    resolved_by_topic: list[KnowledgeTopicSummary]
    by_resolution_action: list[KnowledgeActionSummary]
    by_operator: list[KnowledgeOperatorSummary]

    def to_dict(self) -> dict[str, object]:
        return {
            "unresolved_event_count": self.unresolved_event_count,
            "unresolved_conflict_count": self.unresolved_conflict_count,
            "resolved_event_count": self.resolved_event_count,
            "resolved_conflict_count": self.resolved_conflict_count,
            "unresolved_by_topic": [item.to_dict() for item in self.unresolved_by_topic],
            "resolved_by_topic": [item.to_dict() for item in self.resolved_by_topic],
            "by_resolution_action": [item.to_dict() for item in self.by_resolution_action],
            "by_operator": [item.to_dict() for item in self.by_operator],
        }


@dataclass(slots=True)
class KnowledgeConflictTrendPoint:
    date: date
    opened_event_count: int
    opened_conflict_count: int
    resolved_event_count: int
    resolved_conflict_count: int
    backlog_event_count: int
    backlog_conflict_count: int

    def to_dict(self) -> dict[str, object]:
        payload = asdict(self)
        payload["date"] = self.date.isoformat()
        return payload


@dataclass(slots=True)
class KnowledgeConflictTrend:
    days: int
    start_date: date
    end_date: date
    points: list[KnowledgeConflictTrendPoint]

    def to_dict(self) -> dict[str, object]:
        return {
            "days": self.days,
            "start_date": self.start_date.isoformat(),
            "end_date": self.end_date.isoformat(),
            "points": [item.to_dict() for item in self.points],
        }


@dataclass(slots=True)
class KnowledgeConflictWorkbench:
    summary: KnowledgeConflictSummary
    hot_topics: list[KnowledgeTopicSummary]
    priority_items: list[KnowledgeConflictRecord]
    stale_items: list[KnowledgeConflictRecord]
    generated_at: datetime

    def to_dict(self) -> dict[str, object]:
        return {
            "summary": self.summary.to_dict(),
            "hot_topics": [item.to_dict() for item in self.hot_topics],
            "priority_items": [item.to_dict() for item in self.priority_items],
            "stale_items": [item.to_dict() for item in self.stale_items],
            "generated_at": self.generated_at,
        }


def _state_value(value: EventState | str | None) -> str | None:
    if value is None:
        return None
    return value.value if hasattr(value, "value") else str(value)


def _coerce_policy_type(value: PolicyType | str | None) -> PolicyType | None:
    if value is None:
        return None
    if isinstance(value, PolicyType):
        return value
    try:
        return PolicyType(value)
    except ValueError:
        return None


def _coerce_impact_rating(value: ImpactRating | str | None) -> ImpactRating | None:
    if value is None:
        return None
    if isinstance(value, ImpactRating):
        return value
    try:
        return ImpactRating(value)
    except ValueError:
        return None


def _coerce_country(value: CountryCode | str | None) -> CountryCode | None:
    if value is None:
        return None
    if isinstance(value, CountryCode):
        return value
    try:
        return CountryCode(value)
    except ValueError:
        return None


def _normalize_text(value: object) -> str | None:
    scalar = value.value if hasattr(value, "value") else value
    if not isinstance(scalar, str):
        return None
    normalized = " ".join(scalar.split())
    return normalized or None


def _coerce_value_type(value: KnowledgeValueType | str | None) -> KnowledgeValueType | None:
    if value is None:
        return None
    if isinstance(value, KnowledgeValueType):
        return value
    try:
        return KnowledgeValueType(value)
    except ValueError:
        return None


def _detect_value_topic(policy_type: PolicyType, value_type: str) -> str | None:
    configured = DETECTED_VALUE_TOPICS.get(policy_type, {})
    if value_type in configured:
        return configured[value_type]
    if value_type == "percentage":
        return f"{policy_type.value}_percentage"
    if value_type in {"currency", "scaled_number"}:
        return f"{policy_type.value}_amount"
    return None


def _append_fact(
    facts: list[KnowledgeFact],
    seen: set[tuple[str, str]],
    *,
    countries: list[CountryCode],
    topic: str,
    current_value: str | None,
    value_type: KnowledgeValueType,
    effective_date: date | None,
) -> None:
    normalized_value = _normalize_text(current_value)
    if normalized_value is None:
        return
    for country in countries:
        key = (country.value, topic)
        if key in seen:
            continue
        seen.add(key)
        facts.append(
            KnowledgeFact(
                country=country,
                topic=topic,
                current_value=normalized_value,
                value_type=value_type,
                effective_date=effective_date,
            )
        )


def derive_knowledge_facts(event: PolicyEvent) -> list[KnowledgeFact]:
    policy_type = _coerce_policy_type(event.policy_type)
    countries = [
        country
        for country in (_coerce_country(value) for value in list(event.countries or []))
        if country is not None
    ]
    if policy_type is None or not countries:
        return []

    facts: list[KnowledgeFact] = []
    seen: set[tuple[str, str]] = set()
    key_values = dict(event.key_values or {}) if isinstance(event.key_values, dict) else {}

    policy_status = _normalize_text(key_values.get("policy_status"))
    _append_fact(
        facts,
        seen,
        countries=countries,
        topic=f"{policy_type.value}.policy_status",
        current_value=policy_status,
        value_type=KnowledgeValueType.TEXT,
        effective_date=event.effective_date,
    )

    if event.effective_date is not None:
        _append_fact(
            facts,
            seen,
            countries=countries,
            topic=f"{policy_type.value}.effective_date",
            current_value=event.effective_date.isoformat(),
            value_type=KnowledgeValueType.DATE,
            effective_date=event.effective_date,
        )

    detected_values = key_values.get("detected_values")
    if isinstance(detected_values, list):
        for item in detected_values[:4]:
            if not isinstance(item, dict):
                continue
            raw_type = _normalize_text(item.get("type"))
            raw_value = _normalize_text(item.get("value"))
            if raw_type is None or raw_value is None:
                continue
            topic_suffix = _detect_value_topic(policy_type, raw_type)
            if topic_suffix is None:
                continue
            value_type = (
                KnowledgeValueType.PERCENTAGE
                if raw_type == "percentage"
                else (
                    KnowledgeValueType.CURRENCY
                    if raw_type in {"currency", "scaled_number"}
                    else KnowledgeValueType.TEXT
                )
            )
            _append_fact(
                facts,
                seen,
                countries=countries,
                topic=f"{policy_type.value}.{topic_suffix}",
                current_value=raw_value,
                value_type=value_type,
                effective_date=event.effective_date,
            )

    return facts


def _validation_status(event: PolicyEvent) -> str | None:
    if not isinstance(event.validation_result, dict):
        return None
    value = event.validation_result.get("status")
    return str(value).strip() if value is not None and str(value).strip() else None


def _knowledge_detail(event: PolicyEvent) -> dict[str, Any]:
    if isinstance(event.knowledge_conflict_detail, dict):
        return dict(event.knowledge_conflict_detail)
    return {}


def _knowledge_conflicts(event: PolicyEvent) -> list[dict[str, Any]]:
    detail = _knowledge_detail(event)
    conflicts = detail.get("conflicts")
    if not isinstance(conflicts, list):
        return []
    return [dict(item) for item in conflicts if isinstance(item, dict)]


def _resolved_knowledge_conflicts(event: PolicyEvent) -> list[dict[str, Any]]:
    detail = _knowledge_detail(event)
    conflicts = detail.get("resolved_conflicts")
    if not isinstance(conflicts, list):
        return []
    return [dict(item) for item in conflicts if isinstance(item, dict)]


def _knowledge_resolution_history(event: PolicyEvent) -> list[dict[str, Any]]:
    detail = _knowledge_detail(event)
    history = detail.get("resolution_history")
    if not isinstance(history, list):
        return []
    return [dict(item) for item in history if isinstance(item, dict)]


def _knowledge_fact_map(event: PolicyEvent) -> dict[tuple[str, str], dict[str, Any]]:
    detail = _knowledge_detail(event)
    facts = detail.get("facts")
    if not isinstance(facts, list):
        return {}
    mapping: dict[tuple[str, str], dict[str, Any]] = {}
    for item in facts:
        if not isinstance(item, dict):
            continue
        country = _normalize_text(item.get("country"))
        topic = _normalize_text(item.get("topic"))
        if country is None or topic is None:
            continue
        mapping[(country, topic)] = dict(item)
    return mapping


def _parse_iso_date(value: object) -> date | None:
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def _parse_iso_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = value.strip()
    if candidate.endswith("Z"):
        candidate = f"{candidate[:-1]}+00:00"
    try:
        return datetime.fromisoformat(candidate)
    except ValueError:
        return None


def _conflict_opened_at(event: PolicyEvent, *, as_of: datetime) -> datetime:
    detail = _knowledge_detail(event)
    return (
        _parse_iso_datetime(detail.get("first_conflict_at"))
        or _parse_iso_datetime(detail.get("checked_at"))
        or event.updated_at
        or event.created_at
        or as_of
    )


def _conflict_age_hours(event: PolicyEvent, *, as_of: datetime) -> float:
    opened_at = _conflict_opened_at(event, as_of=as_of)
    age_seconds = max((as_of - opened_at).total_seconds(), 0.0)
    return round(age_seconds / 3600, 1)


def _conflict_age_bucket(conflict_age_hours: float) -> str:
    if conflict_age_hours >= 72:
        return "over_72h"
    if conflict_age_hours >= 24:
        return "24h_to_72h"
    return "under_24h"


def _impact_rank(value: ImpactRating | str | None) -> int:
    rating = _coerce_impact_rating(value)
    if rating == ImpactRating.CRITICAL:
        return 4
    if rating == ImpactRating.HIGH:
        return 3
    if rating == ImpactRating.MEDIUM:
        return 2
    if rating == ImpactRating.LOW:
        return 1
    return 0


def _build_knowledge_conflict_record(
    event: PolicyEvent,
    *,
    conflicts: list[dict[str, Any]],
    as_of: datetime,
) -> KnowledgeConflictRecord:
    conflict_age_hours = _conflict_age_hours(event, as_of=as_of)
    return KnowledgeConflictRecord(
        event_id=event.id,
        countries=list(event.countries or []),
        policy_type=_coerce_policy_type(event.policy_type),
        impact_rating=_coerce_impact_rating(event.impact_rating),
        current_state=_state_value(event.current_state),
        summary_zh=event.summary_zh,
        validation_status=_validation_status(event),
        conflict_count=len(conflicts),
        conflict_topics=[
            str(value)
            for value in (_normalize_text(item.get("topic")) for item in conflicts)
            if value is not None
        ],
        conflict_age_hours=conflict_age_hours,
        conflict_age_bucket=_conflict_age_bucket(conflict_age_hours),
        created_at=event.created_at,
        updated_at=event.updated_at,
    )


def _collect_knowledge_conflict_records(
    session: Session,
    *,
    state: EventState | None = None,
    country: CountryCode | None = None,
    policy_type: PolicyType | None = None,
    topic: str | None = None,
    as_of: datetime | None = None,
) -> list[KnowledgeConflictRecord]:
    now = as_of or datetime.now(UTC)
    records: list[KnowledgeConflictRecord] = []
    for event in _list_conflict_candidate_events(session):
        if not _event_matches_conflict_filters(
            event,
            state=state,
            country=country,
            policy_type=policy_type,
            topic=topic,
        ):
            continue
        conflicts = _knowledge_conflicts(event)
        if not conflicts:
            continue
        records.append(_build_knowledge_conflict_record(event, conflicts=conflicts, as_of=now))
    return records


def _list_conflict_candidate_events(session: Session) -> list[PolicyEvent]:
    stmt = (
        sa.select(PolicyEvent)
        .where(PolicyEvent.deleted_at.is_(None))
        .where(PolicyEvent.knowledge_conflict.is_(True))
        .order_by(PolicyEvent.updated_at.desc(), PolicyEvent.created_at.desc())
    )
    return list(session.scalars(stmt).all())


def _list_summary_candidate_events(session: Session) -> list[PolicyEvent]:
    stmt = (
        sa.select(PolicyEvent)
        .where(PolicyEvent.deleted_at.is_(None))
        .order_by(PolicyEvent.updated_at.desc(), PolicyEvent.created_at.desc())
    )
    return list(session.scalars(stmt).all())


def _event_matches_conflict_filters(
    event: PolicyEvent,
    *,
    state: EventState | None,
    country: CountryCode | None,
    policy_type: PolicyType | None,
    topic: str | None,
) -> bool:
    if state is not None and _state_value(event.current_state) != state.value:
        return False
    if country is not None:
        countries = [
            item.value if hasattr(item, "value") else str(item) for item in event.countries or []
        ]
        if country.value not in countries:
            return False
    if policy_type is not None:
        event_policy_type = (
            event.policy_type.value if hasattr(event.policy_type, "value") else event.policy_type
        )
        if event_policy_type != policy_type.value:
            return False
    if topic is not None:
        conflict_topics = {
            normalized
            for normalized in (
                _normalize_text(item.get("topic")) for item in _knowledge_conflicts(event)
            )
            if normalized is not None
        }
        if topic not in conflict_topics:
            return False
    return True


def list_knowledge_entries(
    session: Session,
    *,
    country: CountryCode | None = None,
    topic_prefix: str | None = None,
    value_type: KnowledgeValueType | None = None,
    confirmed: bool | None = None,
    limit: int = 20,
    offset: int = 0,
) -> list[KnowledgeBase]:
    stmt = sa.select(KnowledgeBase)
    if country is not None:
        stmt = stmt.where(KnowledgeBase.country == country)
    normalized_prefix = _normalize_text(topic_prefix)
    if normalized_prefix is not None:
        stmt = stmt.where(KnowledgeBase.topic.like(f"{normalized_prefix}%"))
    if value_type is not None:
        stmt = stmt.where(KnowledgeBase.value_type == value_type)
    if confirmed is not None:
        stmt = stmt.where(KnowledgeBase.is_confirmed.is_(confirmed))
    stmt = (
        stmt.order_by(
            KnowledgeBase.country.asc(),
            KnowledgeBase.topic.asc(),
            KnowledgeBase.updated_at.desc(),
        )
        .limit(max(1, limit))
        .offset(max(0, offset))
    )
    return list(session.scalars(stmt).all())


def count_knowledge_entries(
    session: Session,
    *,
    country: CountryCode | None = None,
    topic_prefix: str | None = None,
    value_type: KnowledgeValueType | None = None,
    confirmed: bool | None = None,
) -> int:
    stmt = sa.select(KnowledgeBase)
    if country is not None:
        stmt = stmt.where(KnowledgeBase.country == country)
    normalized_prefix = _normalize_text(topic_prefix)
    if normalized_prefix is not None:
        stmt = stmt.where(KnowledgeBase.topic.like(f"{normalized_prefix}%"))
    if value_type is not None:
        stmt = stmt.where(KnowledgeBase.value_type == value_type)
    if confirmed is not None:
        stmt = stmt.where(KnowledgeBase.is_confirmed.is_(confirmed))
    stmt = stmt.with_only_columns(sa.func.count(KnowledgeBase.id)).order_by(None)
    return int(session.scalar(stmt) or 0)


def list_knowledge_conflict_events(
    session: Session,
    *,
    state: EventState | None = None,
    country: CountryCode | None = None,
    policy_type: PolicyType | None = None,
    topic: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> list[KnowledgeConflictRecord]:
    records = _collect_knowledge_conflict_records(
        session,
        state=state,
        country=country,
        policy_type=policy_type,
        topic=topic,
    )
    return records[offset : offset + limit]


def count_knowledge_conflict_events(
    session: Session,
    *,
    state: EventState | None = None,
    country: CountryCode | None = None,
    policy_type: PolicyType | None = None,
    topic: str | None = None,
) -> int:
    return len(
        _collect_knowledge_conflict_records(
            session,
            state=state,
            country=country,
            policy_type=policy_type,
            topic=topic,
        )
    )


def get_knowledge_conflict_workbench(
    session: Session,
    *,
    state: EventState | None = None,
    country: CountryCode | None = None,
    policy_type: PolicyType | None = None,
    topic: str | None = None,
    limit: int = 5,
    as_of: datetime | None = None,
) -> KnowledgeConflictWorkbench:
    now = as_of or datetime.now(UTC)
    items = _collect_knowledge_conflict_records(
        session,
        state=state,
        country=country,
        policy_type=policy_type,
        topic=topic,
        as_of=now,
    )
    summary = get_knowledge_conflict_summary(
        session,
        state=state,
        country=country,
        policy_type=policy_type,
    )
    effective_limit = max(1, limit)
    priority_items = sorted(
        items,
        key=lambda item: (
            -_impact_rank(item.impact_rating),
            -item.conflict_count,
            -item.conflict_age_hours,
            item.updated_at,
        ),
    )[:effective_limit]
    stale_items = sorted(
        items,
        key=lambda item: (
            -item.conflict_age_hours,
            -_impact_rank(item.impact_rating),
            -item.conflict_count,
            item.updated_at,
        ),
    )[:effective_limit]
    return KnowledgeConflictWorkbench(
        summary=summary,
        hot_topics=summary.unresolved_by_topic[:effective_limit],
        priority_items=priority_items,
        stale_items=stale_items,
        generated_at=now,
    )


def get_knowledge_conflict_summary(
    session: Session,
    *,
    state: EventState | None = None,
    country: CountryCode | None = None,
    policy_type: PolicyType | None = None,
) -> KnowledgeConflictSummary:
    unresolved_topic_counter: Counter[str] = Counter()
    resolved_topic_counter: Counter[str] = Counter()
    action_counter: Counter[str] = Counter()
    operator_counter: Counter[str] = Counter()
    unresolved_event_count = 0
    unresolved_conflict_count = 0
    resolved_event_count = 0
    resolved_conflict_count = 0

    for event in _list_summary_candidate_events(session):
        if not _event_matches_conflict_filters(
            event,
            state=state,
            country=country,
            policy_type=policy_type,
            topic=None,
        ):
            continue

        unresolved_conflicts = _knowledge_conflicts(event)
        resolved_conflicts = _resolved_knowledge_conflicts(event)
        resolution_history = _knowledge_resolution_history(event)
        if not unresolved_conflicts and not resolved_conflicts and not resolution_history:
            continue

        if unresolved_conflicts:
            unresolved_event_count += 1
            unresolved_conflict_count += len(unresolved_conflicts)
            unresolved_topic_counter.update(
                topic
                for topic in (_normalize_text(item.get("topic")) for item in unresolved_conflicts)
                if topic is not None
            )

        if resolved_conflicts:
            resolved_event_count += 1
            resolved_conflict_count += len(resolved_conflicts)
            resolved_topic_counter.update(
                topic
                for topic in (_normalize_text(item.get("topic")) for item in resolved_conflicts)
                if topic is not None
            )

        for entry in resolution_history:
            action = _normalize_text(entry.get("action"))
            operator = _normalize_text(entry.get("operator"))
            resolved_count = int(entry.get("resolved_count") or 0)
            weight = resolved_count if resolved_count > 0 else 1
            if action is not None:
                action_counter[action] += weight
            if operator is not None:
                operator_counter[operator] += weight

    return KnowledgeConflictSummary(
        unresolved_event_count=unresolved_event_count,
        unresolved_conflict_count=unresolved_conflict_count,
        resolved_event_count=resolved_event_count,
        resolved_conflict_count=resolved_conflict_count,
        unresolved_by_topic=[
            KnowledgeTopicSummary(topic=topic, count=count)
            for topic, count in sorted(
                unresolved_topic_counter.items(),
                key=lambda item: (-item[1], item[0]),
            )
        ],
        resolved_by_topic=[
            KnowledgeTopicSummary(topic=topic, count=count)
            for topic, count in sorted(
                resolved_topic_counter.items(),
                key=lambda item: (-item[1], item[0]),
            )
        ],
        by_resolution_action=[
            KnowledgeActionSummary(action=action, count=count)
            for action, count in sorted(
                action_counter.items(),
                key=lambda item: (-item[1], item[0]),
            )
        ],
        by_operator=[
            KnowledgeOperatorSummary(operator=operator, count=count)
            for operator, count in sorted(
                operator_counter.items(),
                key=lambda item: (-item[1], item[0]),
            )
        ],
    )


def _resolution_entry_count(entry: dict[str, Any]) -> int:
    resolved_count = int(entry.get("resolved_count") or 0)
    if resolved_count > 0:
        return resolved_count
    topics = entry.get("resolved_topics")
    if isinstance(topics, list):
        return len([item for item in topics if _normalize_text(item) is not None])
    return 0


def _conflict_opened_date(event: PolicyEvent) -> date:
    detail = _knowledge_detail(event)
    for key in ("first_conflict_at", "checked_at"):
        parsed = _parse_iso_datetime(detail.get(key))
        if parsed is not None:
            return parsed.astimezone(UTC).date()
    if event.updated_at is not None:
        return event.updated_at.astimezone(UTC).date()
    return event.created_at.astimezone(UTC).date()


def _total_conflicts_for_trend(event: PolicyEvent) -> int:
    total = len(_knowledge_conflicts(event)) + len(_resolved_knowledge_conflicts(event))
    if total > 0:
        return total
    return sum(_resolution_entry_count(entry) for entry in _knowledge_resolution_history(event))


def get_knowledge_conflict_trends(
    session: Session,
    *,
    days: int = 7,
    end_date: date | None = None,
    state: EventState | None = None,
    country: CountryCode | None = None,
    policy_type: PolicyType | None = None,
) -> KnowledgeConflictTrend:
    effective_days = max(1, days)
    effective_end_date = end_date or datetime.now(UTC).date()
    start_date = effective_end_date - timedelta(days=effective_days - 1)
    opened_event_counter: Counter[date] = Counter()
    opened_conflict_counter: Counter[date] = Counter()
    resolved_conflict_counter: Counter[date] = Counter()
    resolved_event_counter: dict[date, set[UUID]] = {}
    event_entries: list[tuple[date, int, list[tuple[date, int]]]] = []

    for event in _list_summary_candidate_events(session):
        if not _event_matches_conflict_filters(
            event,
            state=state,
            country=country,
            policy_type=policy_type,
            topic=None,
        ):
            continue

        total_conflicts = _total_conflicts_for_trend(event)
        if total_conflicts <= 0:
            continue

        opened_at = _conflict_opened_date(event)
        resolution_points: list[tuple[date, int]] = []
        for entry in _knowledge_resolution_history(event):
            resolved_at = _parse_iso_datetime(entry.get("resolved_at"))
            resolved_count = _resolution_entry_count(entry)
            if resolved_at is None or resolved_count <= 0:
                continue
            resolved_day = resolved_at.astimezone(UTC).date()
            resolution_points.append((resolved_day, resolved_count))
            if start_date <= resolved_day <= effective_end_date:
                resolved_conflict_counter[resolved_day] += resolved_count
                resolved_event_counter.setdefault(resolved_day, set()).add(event.id)

        if start_date <= opened_at <= effective_end_date:
            opened_event_counter[opened_at] += 1
            opened_conflict_counter[opened_at] += total_conflicts

        event_entries.append((opened_at, total_conflicts, resolution_points))

    points: list[KnowledgeConflictTrendPoint] = []
    for offset in range(effective_days):
        point_date = start_date + timedelta(days=offset)
        backlog_event_count = 0
        backlog_conflict_count = 0
        for opened_at, total_conflicts, resolution_points in event_entries:
            if opened_at > point_date:
                continue
            remaining = total_conflicts
            for resolved_day, resolved_count in resolution_points:
                if resolved_day <= point_date:
                    remaining -= resolved_count
            if remaining > 0:
                backlog_event_count += 1
                backlog_conflict_count += remaining

        points.append(
            KnowledgeConflictTrendPoint(
                date=point_date,
                opened_event_count=opened_event_counter.get(point_date, 0),
                opened_conflict_count=opened_conflict_counter.get(point_date, 0),
                resolved_event_count=len(resolved_event_counter.get(point_date, set())),
                resolved_conflict_count=resolved_conflict_counter.get(point_date, 0),
                backlog_event_count=backlog_event_count,
                backlog_conflict_count=backlog_conflict_count,
            )
        )

    return KnowledgeConflictTrend(
        days=effective_days,
        start_date=start_date,
        end_date=effective_end_date,
        points=points,
    )


def _find_knowledge_entry(
    session: Session,
    *,
    country: CountryCode,
    topic: str,
) -> KnowledgeBase | None:
    stmt = sa.select(KnowledgeBase).where(
        KnowledgeBase.country == country,
        KnowledgeBase.topic == topic,
    )
    return session.scalar(stmt)


def _create_knowledge_entry(
    session: Session,
    *,
    event: PolicyEvent,
    fact: KnowledgeFact,
) -> KnowledgeBase:
    row = KnowledgeBase(
        country=fact.country,
        topic=fact.topic,
        current_value=fact.current_value,
        value_type=fact.value_type,
        effective_date=fact.effective_date,
        source_event_id=event.id,
        is_confirmed=False,
        previous_value=None,
    )
    session.add(row)
    session.flush()
    return row


def _create_resolved_knowledge_entry(
    session: Session,
    *,
    event: PolicyEvent,
    country: CountryCode,
    topic: str,
    current_value: str,
    value_type: KnowledgeValueType,
    effective_date: date | None,
    source_event_id: UUID | None,
    operator: str,
    confirmed_at: datetime,
) -> KnowledgeBase:
    row = KnowledgeBase(
        country=country,
        topic=topic,
        current_value=current_value,
        value_type=value_type,
        effective_date=effective_date,
        source_event_id=source_event_id or event.id,
        is_confirmed=True,
        confirmed_by=operator,
        confirmed_at=confirmed_at,
        previous_value=None,
    )
    session.add(row)
    session.flush()
    return row


def _ensure_conflict_event(session: Session, event_id: UUID) -> PolicyEvent:
    event = session.get(PolicyEvent, event_id)
    if event is None or event.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")
    if not bool(event.knowledge_conflict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No unresolved knowledge conflicts for event",
        )
    if not _knowledge_conflicts(event):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No unresolved knowledge conflicts for event",
        )
    return event


def _target_conflict_keys(
    conflicts: list[dict[str, Any]],
    *,
    requested_topics: list[str],
) -> set[tuple[str, str]]:
    if not requested_topics:
        return {
            (str(item.get("country")), str(item.get("topic")))
            for item in conflicts
            if item.get("country") is not None and item.get("topic") is not None
        }
    normalized_topics = {_normalize_text(item) for item in requested_topics}
    return {
        (str(item.get("country")), str(item.get("topic")))
        for item in conflicts
        if item.get("country") is not None
        and item.get("topic") is not None
        and _normalize_text(item.get("topic")) in normalized_topics
    }


def _resolve_keep_existing(
    session: Session,
    *,
    event: PolicyEvent,
    conflict: dict[str, Any],
    fact_payload: dict[str, Any] | None,
    operator: str,
    resolved_at: datetime,
) -> None:
    country = _coerce_country(conflict.get("country"))
    topic = _normalize_text(conflict.get("topic"))
    if country is None or topic is None:
        return
    existing = _find_knowledge_entry(session, country=country, topic=topic)
    value_type = _coerce_value_type(
        (fact_payload or {}).get("value_type")
        or (existing.value_type.value if existing is not None else None)
    )
    if existing is None:
        fallback_value = _normalize_text(conflict.get("existing_value")) or _normalize_text(
            conflict.get("candidate_value")
        )
        if fallback_value is None or value_type is None:
            return
        _create_resolved_knowledge_entry(
            session,
            event=event,
            country=country,
            topic=topic,
            current_value=fallback_value,
            value_type=value_type,
            effective_date=_parse_iso_date(conflict.get("existing_effective_date"))
            or _parse_iso_date((fact_payload or {}).get("effective_date")),
            source_event_id=None,
            operator=operator,
            confirmed_at=resolved_at,
        )
        return

    existing.is_confirmed = True
    existing.confirmed_by = operator
    existing.confirmed_at = resolved_at
    session.add(existing)


def _resolve_apply_candidate(
    session: Session,
    *,
    event: PolicyEvent,
    conflict: dict[str, Any],
    fact_payload: dict[str, Any] | None,
    operator: str,
    resolved_at: datetime,
) -> None:
    country = _coerce_country(conflict.get("country"))
    topic = _normalize_text(conflict.get("topic"))
    if country is None or topic is None:
        return
    candidate_value = _normalize_text(conflict.get("candidate_value"))
    value_type = _coerce_value_type((fact_payload or {}).get("value_type"))
    if candidate_value is None or value_type is None:
        return

    existing = _find_knowledge_entry(session, country=country, topic=topic)
    if existing is None:
        _create_resolved_knowledge_entry(
            session,
            event=event,
            country=country,
            topic=topic,
            current_value=candidate_value,
            value_type=value_type,
            effective_date=_parse_iso_date((fact_payload or {}).get("effective_date")),
            source_event_id=event.id,
            operator=operator,
            confirmed_at=resolved_at,
        )
        return

    if _normalize_text(existing.current_value) != candidate_value:
        existing.previous_value = existing.current_value
        existing.current_value = candidate_value
    existing.value_type = value_type
    existing.effective_date = _parse_iso_date((fact_payload or {}).get("effective_date"))
    existing.source_event_id = event.id
    existing.is_confirmed = True
    existing.confirmed_by = operator
    existing.confirmed_at = resolved_at
    session.add(existing)


def sync_event_knowledge(session: Session, event_id: UUID) -> KnowledgeSyncResult:
    event = session.get(PolicyEvent, event_id)
    if event is None:
        raise ValueError(f"Policy event not found: {event_id}")

    current_state = _state_value(event.current_state)
    if current_state not in KNOWLEDGE_SYNC_READY_STATES:
        return KnowledgeSyncResult(
            event_id=str(event.id),
            status="skipped",
            fact_count=0,
            created_count=0,
            updated_count=0,
            conflict_count=0,
            knowledge_conflict=bool(event.knowledge_conflict),
            outbox_requested=False,
        )

    facts = derive_knowledge_facts(event)
    created_topics: list[str] = []
    updated_topics: list[str] = []
    conflicts: list[dict[str, Any]] = []
    existing_detail = _knowledge_detail(event)

    for fact in facts:
        existing = _find_knowledge_entry(session, country=fact.country, topic=fact.topic)
        if existing is None:
            _create_knowledge_entry(session, event=event, fact=fact)
            created_topics.append(f"{fact.country.value}:{fact.topic}")
            continue

        existing_value = _normalize_text(existing.current_value)
        if existing_value == fact.current_value and existing.value_type == fact.value_type:
            changed = False
            if existing.source_event_id is None:
                existing.source_event_id = event.id
                changed = True
            if existing.effective_date is None and fact.effective_date is not None:
                existing.effective_date = fact.effective_date
                changed = True
            if changed:
                session.add(existing)
                updated_topics.append(f"{fact.country.value}:{fact.topic}")
            continue

        conflicts.append(
            {
                "country": fact.country.value,
                "topic": fact.topic,
                "existing_value": existing.current_value,
                "candidate_value": fact.current_value,
                "existing_effective_date": (
                    existing.effective_date.isoformat()
                    if existing.effective_date is not None
                    else None
                ),
                "candidate_effective_date": (
                    fact.effective_date.isoformat() if fact.effective_date is not None else None
                ),
                "existing_source_event_id": (
                    str(existing.source_event_id) if existing.source_event_id is not None else None
                ),
            }
        )

    checked_at = datetime.now(UTC)
    first_conflict_at = _normalize_text(existing_detail.get("first_conflict_at"))
    if conflicts and not first_conflict_at:
        first_conflict_at = checked_at.isoformat()

    detail: dict[str, Any] = {
        "checked_at": checked_at.isoformat(),
        "facts": [fact.to_dict() for fact in facts],
        "created_topics": created_topics,
        "updated_topics": updated_topics,
        "conflicts": conflicts,
    }
    historical_resolved = existing_detail.get("resolved_conflicts")
    if isinstance(historical_resolved, list) and historical_resolved:
        detail["resolved_conflicts"] = historical_resolved[-50:]
    resolution_history = existing_detail.get("resolution_history")
    if isinstance(resolution_history, list) and resolution_history:
        detail["resolution_history"] = resolution_history[-20:]
    if first_conflict_at:
        detail["first_conflict_at"] = first_conflict_at

    event.knowledge_conflict = bool(conflicts)
    event.knowledge_conflict_detail = detail
    session.add(event)
    session.flush()

    outbox_requested = bool(created_topics or updated_topics or conflicts)
    if outbox_requested:
        enqueue_outbox_event(
            session,
            aggregate_type="policy_event",
            aggregate_id=event.id,
            event_name=KNOWLEDGE_BASE_UPDATE_REQUESTED,
            payload={
                "event_id": str(event.id),
                "created_topics": created_topics,
                "updated_topics": updated_topics,
                "conflict_count": len(conflicts),
                "knowledge_conflict": bool(conflicts),
            },
            idempotency_key=(
                f"policy_event:{event.id}:{KNOWLEDGE_BASE_UPDATE_REQUESTED}:{event.revision_no}"
            ),
        )

    session.commit()
    return KnowledgeSyncResult(
        event_id=str(event.id),
        status="synced" if facts else "no_facts",
        fact_count=len(facts),
        created_count=len(created_topics),
        updated_count=len(updated_topics),
        conflict_count=len(conflicts),
        knowledge_conflict=bool(conflicts),
        outbox_requested=outbox_requested,
    )


def resolve_knowledge_conflicts(
    session: Session,
    event_id: UUID,
    *,
    action: str,
    operator: str,
    comment: str | None = None,
    topics: list[str] | None = None,
) -> KnowledgeConflictResolutionResult:
    event = _ensure_conflict_event(session, event_id)
    conflicts = _knowledge_conflicts(event)
    target_keys = _target_conflict_keys(conflicts, requested_topics=list(topics or []))
    if not target_keys:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No matching conflict topics found",
        )

    resolved_at = datetime.now(UTC)
    fact_map = _knowledge_fact_map(event)
    remaining_conflicts: list[dict[str, Any]] = []
    resolved_conflicts: list[dict[str, Any]] = []
    resolved_topics: list[str] = []

    for conflict in conflicts:
        country_name = _normalize_text(conflict.get("country"))
        topic = _normalize_text(conflict.get("topic"))
        if country_name is None or topic is None:
            remaining_conflicts.append(dict(conflict))
            continue

        key = (country_name, topic)
        if key not in target_keys:
            remaining_conflicts.append(dict(conflict))
            continue

        fact_payload = fact_map.get(key)
        if action == "keep_existing":
            _resolve_keep_existing(
                session,
                event=event,
                conflict=conflict,
                fact_payload=fact_payload,
                operator=operator,
                resolved_at=resolved_at,
            )
        else:
            _resolve_apply_candidate(
                session,
                event=event,
                conflict=conflict,
                fact_payload=fact_payload,
                operator=operator,
                resolved_at=resolved_at,
            )
        resolved_topics.append(topic)
        resolved_conflicts.append(
            {
                **dict(conflict),
                "resolution_action": action,
                "resolved_by": operator,
                "resolved_at": resolved_at.isoformat(),
                "comment": comment,
            }
        )

    detail = _knowledge_detail(event)
    historical_resolved = detail.get("resolved_conflicts")
    if not isinstance(historical_resolved, list):
        historical_resolved = []
    resolution_history = detail.get("resolution_history")
    if not isinstance(resolution_history, list):
        resolution_history = []
    first_conflict_at = _normalize_text(detail.get("first_conflict_at"))
    if not first_conflict_at:
        first_conflict_at = _normalize_text(detail.get("checked_at")) or resolved_at.isoformat()

    remaining_topics = [
        str(value)
        for value in (_normalize_text(item.get("topic")) for item in remaining_conflicts)
        if value is not None
    ]
    resolution_entry = {
        "action": action,
        "operator": operator,
        "comment": comment,
        "resolved_at": resolved_at.isoformat(),
        "resolved_count": len(resolved_topics),
        "remaining_count": len(remaining_conflicts),
        "resolved_topics": list(resolved_topics),
        "remaining_topics": list(remaining_topics),
    }

    detail["conflicts"] = remaining_conflicts
    detail["resolved_conflicts"] = [*historical_resolved, *resolved_conflicts][-50:]
    detail["resolution_history"] = [*resolution_history, resolution_entry][-20:]
    detail["last_resolution"] = resolution_entry
    detail["checked_at"] = resolved_at.isoformat()
    detail["first_conflict_at"] = first_conflict_at
    event.knowledge_conflict = bool(remaining_conflicts)
    event.knowledge_conflict_detail = detail
    session.add(event)
    session.flush()

    enqueue_outbox_event(
        session,
        aggregate_type="policy_event",
        aggregate_id=event.id,
        event_name=KNOWLEDGE_BASE_UPDATE_REQUESTED,
        payload={
            "event_id": str(event.id),
            "resolution_action": action,
            "resolved_count": len(resolved_topics),
            "remaining_count": len(remaining_conflicts),
            "knowledge_conflict": bool(remaining_conflicts),
            "resolved_topics": list(resolved_topics),
            "remaining_topics": list(remaining_topics),
        },
        idempotency_key=(
            f"policy_event:{event.id}:{KNOWLEDGE_BASE_UPDATE_REQUESTED}:"
            f"resolve:{event.revision_no}:{len(detail['resolution_history'])}"
        ),
    )
    enqueue_bitable_sync_request(
        session,
        event_id=event.id,
        trigger_event_name=KNOWLEDGE_BASE_UPDATE_REQUESTED,
        trigger_idempotency_suffix=(
            f"resolve:{event.revision_no}:{len(detail['resolution_history'])}"
        ),
        payload={
            "resolution_action": action,
            "resolved_count": len(resolved_topics),
            "remaining_count": len(remaining_conflicts),
        },
    )

    session.commit()
    return KnowledgeConflictResolutionResult(
        event_id=str(event.id),
        action=action,
        operator=operator,
        resolved_count=len(resolved_topics),
        remaining_count=len(remaining_conflicts),
        resolved_topics=resolved_topics,
        remaining_topics=remaining_topics,
        knowledge_conflict=bool(remaining_conflicts),
        resolved_at=resolved_at,
    )


__all__ = [
    "KnowledgeActionSummary",
    "KnowledgeConflictRecord",
    "KnowledgeConflictResolutionResult",
    "KnowledgeConflictSummary",
    "KnowledgeConflictTrend",
    "KnowledgeConflictTrendPoint",
    "KnowledgeConflictWorkbench",
    "KnowledgeFact",
    "KnowledgeOperatorSummary",
    "KnowledgeSyncResult",
    "KnowledgeTopicSummary",
    "count_knowledge_conflict_events",
    "count_knowledge_entries",
    "derive_knowledge_facts",
    "get_knowledge_conflict_summary",
    "get_knowledge_conflict_trends",
    "get_knowledge_conflict_workbench",
    "list_knowledge_conflict_events",
    "list_knowledge_entries",
    "resolve_knowledge_conflicts",
    "sync_event_knowledge",
]
