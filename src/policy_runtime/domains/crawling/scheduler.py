from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from policy_runtime.domains.crawling.contracts import DueSource, RuntimeSourceRecord
from policy_runtime.infrastructure.config import RuntimeSettings


def list_due_sources(
    sources: list[RuntimeSourceRecord],
    *,
    as_of: datetime,
) -> list[DueSource]:
    normalized_as_of = _coerce_datetime(as_of)
    stale_after_seconds = max(
        int(getattr(RuntimeSettings.from_env(), "runtime_crawl_run_stale_after_seconds", 3600) or 3600),
        0,
    )
    due_sources: list[DueSource] = []
    for source in sources:
        if not source.is_active:
            continue

        if _is_stuck_running(source, as_of=normalized_as_of, stale_after_seconds=stale_after_seconds):
            due_sources.append(DueSource(source_id=source.id, due_reason="stuck_recovery"))
            continue
        if str(source.last_crawl_status or "").strip().lower() == "running":
            continue

        retry_state = _state_namespace(source.crawl_state, "retry")
        next_retry_at = _parse_state_datetime(retry_state.get("next_retry_at"))
        retry_blocked = next_retry_at is not None and next_retry_at > normalized_as_of
        retry_ready = False
        if next_retry_at is not None and not retry_blocked:
            retry_ready = _int_value(retry_state.get("consecutive_failures")) > 0 or (
                str(source.last_crawl_status or "").strip().lower() == "failed"
            )

        circuit_breaker_state = _state_namespace(source.crawl_state, "circuit_breaker")
        circuit_state = str(circuit_breaker_state.get("state") or "").strip().lower()
        reopen_at = _parse_state_datetime(circuit_breaker_state.get("reopen_at"))
        if circuit_state == "open":
            if reopen_at is None or reopen_at > normalized_as_of:
                continue
            if retry_blocked:
                continue
            due_sources.append(DueSource(source_id=source.id, due_reason="circuit_reopen"))
            continue

        if retry_blocked:
            continue
        if retry_ready:
            due_sources.append(DueSource(source_id=source.id, due_reason="retry_backoff_elapsed"))
            continue

        last_crawled_at = _coerce_optional_datetime(source.last_crawled_at)
        if last_crawled_at is None:
            due_sources.append(DueSource(source_id=source.id, due_reason="never_crawled"))
            continue

        due_at = last_crawled_at + timedelta(hours=max(source.crawl_interval_hours, 0))
        if due_at <= normalized_as_of:
            due_sources.append(DueSource(source_id=source.id, due_reason="interval_elapsed"))

    return due_sources


def _is_stuck_running(
    source: RuntimeSourceRecord,
    *,
    as_of: datetime,
    stale_after_seconds: int,
) -> bool:
    if str(source.last_crawl_status or "").strip().lower() != "running":
        return False
    if stale_after_seconds <= 0:
        return False
    started_at = _coerce_optional_datetime(source.last_crawl_started_at)
    if started_at is None:
        return False
    return started_at + timedelta(seconds=stale_after_seconds) <= as_of


def _state_namespace(crawl_state: dict[str, Any], key: str) -> dict[str, Any]:
    value = crawl_state.get(key)
    if isinstance(value, dict):
        return value
    return {}


def _parse_state_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return _coerce_datetime(value)
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    try:
        return _coerce_datetime(datetime.fromisoformat(raw))
    except ValueError:
        return None


def _coerce_optional_datetime(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return _coerce_datetime(value)


def _coerce_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _int_value(value: object) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0
