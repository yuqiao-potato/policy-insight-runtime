from __future__ import annotations

from datetime import UTC, date, datetime

from policy_insight.models.event import PolicyEvent


def _coerce_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
    return None


def event_primary_source_published_at(event: PolicyEvent) -> datetime | None:
    key_values = event.key_values if isinstance(event.key_values, dict) else {}
    primary_sources = key_values.get("primary_sources")
    if not isinstance(primary_sources, list):
        return None
    for item in primary_sources:
        if not isinstance(item, dict):
            continue
        published_at = _coerce_datetime(item.get("published_at"))
        if published_at is not None:
            return published_at
    return None


def event_uses_formal_effective_date(event: PolicyEvent) -> bool:
    key_values = event.key_values if isinstance(event.key_values, dict) else {}
    return key_values.get("formal_measure_announced") is not False


def event_normalized_effective_date(event: PolicyEvent) -> date | None:
    effective_date = getattr(event, "effective_date", None)
    if not event_uses_formal_effective_date(event):
        return None
    return effective_date if isinstance(effective_date, date) else None


def event_display_datetime(
    event: PolicyEvent,
    *,
    source_published_at: datetime | None = None,
) -> datetime | None:
    effective_date = event_normalized_effective_date(event)
    if effective_date is not None:
        return datetime(
            effective_date.year,
            effective_date.month,
            effective_date.day,
            tzinfo=UTC,
        )

    source_dt = source_published_at or event_primary_source_published_at(event)
    if source_dt is not None:
        return source_dt if source_dt.tzinfo is not None else source_dt.replace(tzinfo=UTC)

    first_seen_at = getattr(event, "first_seen_at", None)
    if isinstance(first_seen_at, datetime):
        if first_seen_at.tzinfo is not None:
            return first_seen_at
        return first_seen_at.replace(tzinfo=UTC)

    created_at = getattr(event, "created_at", None)
    if isinstance(created_at, datetime):
        return created_at if created_at.tzinfo is not None else created_at.replace(tzinfo=UTC)

    return None


def event_display_date(
    event: PolicyEvent,
    *,
    source_published_at: datetime | None = None,
) -> date | None:
    display_dt = event_display_datetime(event, source_published_at=source_published_at)
    return display_dt.date() if display_dt is not None else None
