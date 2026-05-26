from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from policy_insight.models.event import PolicyEvent
from policy_insight.services.event_date_policy import event_display_datetime


@dataclass(slots=True)
class PolicyStatsFacet:
    key: str
    count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class PolicyStatsSnapshot:
    window_days: int
    as_of: datetime
    total_events: int
    by_country: list[PolicyStatsFacet]
    by_policy_type: list[PolicyStatsFacet]
    by_impact_rating: list[PolicyStatsFacet]
    by_state: list[PolicyStatsFacet]

    def to_dict(self) -> dict[str, Any]:
        return {
            "window_days": self.window_days,
            "as_of": self.as_of,
            "total_events": self.total_events,
            "by_country": [item.to_dict() for item in self.by_country],
            "by_policy_type": [item.to_dict() for item in self.by_policy_type],
            "by_impact_rating": [item.to_dict() for item in self.by_impact_rating],
            "by_state": [item.to_dict() for item in self.by_state],
        }


def _facet_rows(rows: list[tuple[object, int]]) -> list[PolicyStatsFacet]:
    payload: list[PolicyStatsFacet] = []
    for key, count in rows:
        if key is None:
            continue
        value = key.value if hasattr(key, "value") else str(key)
        payload.append(PolicyStatsFacet(key=str(value), count=int(count or 0)))
    return payload


def get_policy_stats_snapshot(
    session: Session,
    *,
    window_days: int = 30,
) -> PolicyStatsSnapshot:
    active_window_days = max(1, int(window_days))
    as_of = datetime.now(UTC)
    window_start = as_of - timedelta(days=active_window_days)
    base_stmt = sa.select(PolicyEvent).where(PolicyEvent.deleted_at.is_(None))
    raw_events = list(session.scalars(base_stmt).all())
    events = [
        event
        for event in raw_events
        if (event_display_datetime(event) or datetime.min.replace(tzinfo=UTC)) >= window_start
    ]
    by_country_counter: dict[str, int] = {}
    for event in events:
        for country in list(event.countries or []):
            country_code = country.value if hasattr(country, "value") else str(country)
            by_country_counter[country_code] = by_country_counter.get(country_code, 0) + 1
    by_policy_type_counter: dict[object, int] = {}
    by_impact_rating_counter: dict[object, int] = {}
    by_state_counter: dict[object, int] = {}
    for event in events:
        if event.policy_type is not None:
            by_policy_type_counter[event.policy_type] = (
                by_policy_type_counter.get(event.policy_type, 0) + 1
            )
        if event.impact_rating is not None:
            by_impact_rating_counter[event.impact_rating] = (
                by_impact_rating_counter.get(event.impact_rating, 0) + 1
            )
        if event.current_state is not None:
            by_state_counter[event.current_state] = by_state_counter.get(event.current_state, 0) + 1

    by_policy_type = sorted(
        by_policy_type_counter.items(),
        key=lambda item: (-item[1], str(getattr(item[0], "value", item[0]))),
    )
    by_impact_rating = sorted(
        by_impact_rating_counter.items(),
        key=lambda item: (-item[1], str(getattr(item[0], "value", item[0]))),
    )
    by_state = sorted(
        by_state_counter.items(),
        key=lambda item: (-item[1], str(getattr(item[0], "value", item[0]))),
    )

    by_country = [
        PolicyStatsFacet(key=country, count=count)
        for country, count in sorted(
            by_country_counter.items(), key=lambda item: (-item[1], item[0])
        )
    ]
    return PolicyStatsSnapshot(
        window_days=active_window_days,
        as_of=as_of,
        total_events=len(events),
        by_country=by_country,
        by_policy_type=_facet_rows(by_policy_type),
        by_impact_rating=_facet_rows(by_impact_rating),
        by_state=_facet_rows(by_state),
    )
