from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from policy_runtime.domains.crawling.contracts import DueSource, RuntimeSourceRecord
from policy_runtime.domains.crawling.ingest import (
    CrawlItemPayload,
    IngestResult,
    ingest_crawl_item as persist_crawl_item,
)
from policy_runtime.domains.crawling.scheduler import list_due_sources
from policy_runtime.domains.crawling.source_repository import acquire_dispatch_lease
from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.infrastructure.crawlers import (
    BaseCrawler,
    CrawlBatch,
    CrawlItem,
    resolve_runtime_crawler as load_runtime_crawler,
)
from policy_runtime.infrastructure.db.models import RuntimeCrawlRunModel, RuntimeSourceModel
from policy_runtime.infrastructure.db.session import SessionLocal
from policy_runtime.app.workers.runtime_celery import create_runtime_celery_app

try:
    from policy_runtime.app.workers.tasks import crawl_source_task
except ImportError:  # pragma: no cover - resolved at runtime after task module loads
    crawl_source_task = None


def dispatch_runtime_due_crawls_native() -> dict[str, object]:
    now = _utc_now()
    ttl_seconds = RuntimeSettings.from_env().runtime_crawl_dispatch_lease_ttl_seconds
    source_lease_ttl_seconds = RuntimeSettings.from_env().runtime_crawl_source_lease_ttl_seconds
    expires_at = now + timedelta(seconds=ttl_seconds)
    source_expires_at = now + timedelta(seconds=source_lease_ttl_seconds)

    queued_source_ids: list[str] = []
    with SessionLocal() as session:
        acquired = acquire_dispatch_lease(
            session,
            lease_key="crawl-dispatch",
            owner="runtime-native-dispatch",
            expires_at=expires_at,
        )
        if not acquired:
            return {"queued_count": 0, "queued_source_ids": []}

        for due_source in load_due_runtime_sources(session, as_of=now):
            source_lease_key = f"crawl-source:{due_source.source_id}"
            source_acquired = acquire_dispatch_lease(
                session,
                lease_key=source_lease_key,
                owner="runtime-native-dispatch",
                expires_at=source_expires_at,
            )
            if not source_acquired:
                continue

            enqueue_runtime_crawl_source(due_source.source_id)
            queued_source_ids.append(due_source.source_id)

    return {
        "queued_count": len(queued_source_ids),
        "queued_source_ids": queued_source_ids,
    }


def crawl_runtime_source_now(source_id: str) -> dict[str, object]:
    with SessionLocal() as session:
        runtime_source = get_runtime_source(session, source_id)
        crawl_run_id = start_runtime_crawl_run(session, runtime_source)

    item_count = 0
    created_count = 0
    duplicate_count = 0
    rejected_count = 0
    try:
        crawler = resolve_runtime_crawler(runtime_source)
        crawl_batch = _coerce_crawl_batch(crawler.crawl(runtime_source))
        items = list(crawl_batch.items)
        item_count = len(items)

        with SessionLocal() as session:
            for item in items:
                result = ingest_crawl_item(session, crawl_run_id, item)
                if getattr(result, "rejected", False):
                    rejected_count += 1
                    continue
                if result.created:
                    created_count += 1
                else:
                    duplicate_count += 1

            finish_runtime_crawl_run(
                session,
                crawl_run_id,
                status="completed",
                item_count=item_count,
                created_count=created_count,
                duplicate_count=duplicate_count,
                payload=(
                    {
                        **dict(crawl_batch.crawl_state or {}),
                        "rejected": rejected_count,
                    }
                    if rejected_count > 0
                    else crawl_batch.crawl_state
                ),
                crawl_state=dict(crawl_batch.crawl_state or {}),
                error=None,
            )
    except Exception as exc:
        with SessionLocal() as session:
            if hasattr(session, "rollback"):
                session.rollback()
            finish_runtime_crawl_run(
                session,
                crawl_run_id,
                status="failed",
                item_count=item_count,
                created_count=created_count,
                duplicate_count=duplicate_count,
                payload={"rejected": rejected_count} if rejected_count > 0 else None,
                error=str(exc),
            )
        raise
    result = {
        "source_id": source_id,
        "run_id": crawl_run_id,
        "status": "completed",
        "item_count": item_count,
        "created_count": created_count,
        "duplicate_count": duplicate_count,
    }
    if rejected_count > 0:
        result["rejected_count"] = rejected_count
    return result


def load_due_runtime_sources(
    session: Session,
    *,
    as_of: datetime | None = None,
) -> list[DueSource]:
    models = session.scalars(select(RuntimeSourceModel)).all()
    return list_due_sources(
        [_to_runtime_source_record(model) for model in models],
        as_of=as_of or _utc_now(),
    )


def enqueue_runtime_crawl_source(source_id: str) -> None:
    task = crawl_source_task
    if task is None:
        from policy_runtime.app.workers.tasks import crawl_source_task as imported_task

        task = imported_task
    try:
        task.delay(source_id)
        return
    except Exception:
        runtime_task = create_runtime_celery_app().tasks.get(
            "policy_runtime.runtime.operations.crawl_source"
        )
        if runtime_task is None:
            raise
        runtime_task.delay(source_id)


def get_runtime_source(session: Session, source_id: str) -> RuntimeSourceRecord:
    model = session.get(RuntimeSourceModel, source_id)
    if model is None:
        raise ValueError(f"unknown runtime source: {source_id}")
    return _to_runtime_source_record(model)


def resolve_runtime_crawler(runtime_source: RuntimeSourceRecord) -> BaseCrawler:
    return load_runtime_crawler(runtime_source)


def start_runtime_crawl_run(session: Session, runtime_source: RuntimeSourceRecord) -> str:
    model = session.get(RuntimeSourceModel, runtime_source.id)
    if model is None:
        raise ValueError(f"unknown runtime source: {runtime_source.id}")

    now = _utc_now()
    _recover_stale_running_crawl_runs(session, runtime_source.id, now=now)
    attempt_count = session.scalar(
        select(func.count(RuntimeCrawlRunModel.id)).where(RuntimeCrawlRunModel.source_id == runtime_source.id)
    )
    crawl_run = RuntimeCrawlRunModel(
        source_id=runtime_source.id,
        run_token=str(uuid4()),
        trigger="manual",
        status="running",
        attempt_no=int(attempt_count or 0) + 1,
        started_at=now,
    )
    session.add(crawl_run)
    model.last_crawl_started_at = now
    model.last_crawl_status = "running"
    model.last_crawl_error = ""
    model.updated_at = now
    session.commit()
    return crawl_run.id


def _recover_stale_running_crawl_runs(
    session: Session,
    source_id: str,
    *,
    now: datetime,
) -> None:
    stale_after_seconds = max(
        int(getattr(RuntimeSettings.from_env(), "runtime_crawl_run_stale_after_seconds", 3600) or 3600),
        0,
    )
    if stale_after_seconds <= 0:
        return

    stale_before = now - timedelta(seconds=stale_after_seconds)
    stale_runs = session.scalars(
        select(RuntimeCrawlRunModel)
        .where(RuntimeCrawlRunModel.source_id == source_id)
        .where(RuntimeCrawlRunModel.status == "running")
        .where(RuntimeCrawlRunModel.started_at <= stale_before)
    ).all()
    if not stale_runs:
        return

    source = session.get(RuntimeSourceModel, source_id)
    for crawl_run in stale_runs:
        crawl_run.status = "failed"
        crawl_run.finished_at = now
        crawl_run.error_message = "stale_running_recovered"
        crawl_run.payload_json = json.dumps(
            {
                "recovered": True,
                "recovery_reason": "stale_running_recovered",
            },
            ensure_ascii=True,
            sort_keys=True,
        )
        if source is None:
            continue
        source.last_crawled_at = now
        source.last_crawl_status = "failed"
        source.last_crawl_error = "stale_running_recovered"
        source.crawl_state_json = json.dumps(
            _build_source_crawl_state(
                existing_state=_load_crawl_config(source.crawl_state_json),
                crawler_state=None,
                crawl_run=crawl_run,
                status="failed",
                item_count=0,
                now=now,
                error="stale_running_recovered",
            ),
            ensure_ascii=True,
            sort_keys=True,
            default=str,
        )
        source.updated_at = now


def ingest_crawl_item(session: Session, run_id: str, item: object) -> IngestResult:
    crawl_run = session.get(RuntimeCrawlRunModel, run_id)
    if crawl_run is None:
        raise ValueError(f"unknown runtime crawl run: {run_id}")
    return persist_crawl_item(
        session=session,
        source_id=crawl_run.source_id,
        crawl_run_id=run_id,
        item=_coerce_crawl_item_payload(item),
    )


def finish_runtime_crawl_run(
    session: Session,
    run_id: str,
    *,
    status: str,
    item_count: int,
    created_count: int = 0,
    duplicate_count: int = 0,
    payload: dict[str, object] | None = None,
    crawl_state: dict[str, object] | None = None,
    error: str | None = None,
) -> None:
    crawl_run = session.get(RuntimeCrawlRunModel, run_id)
    if crawl_run is None:
        return

    now = _utc_now()
    payload_to_store = payload or {
        "fetched": max(item_count, 0),
        "created": max(created_count, 0),
        "duplicate": max(duplicate_count, 0),
    }
    crawl_run.status = status
    crawl_run.finished_at = now
    crawl_run.fetched_count = max(item_count, 0)
    crawl_run.created_count = max(created_count, 0)
    crawl_run.duplicate_count = max(duplicate_count, 0)
    crawl_run.error_message = error or ""
    crawl_run.payload_json = json.dumps(payload_to_store, ensure_ascii=True, sort_keys=True, default=str)

    source = session.get(RuntimeSourceModel, crawl_run.source_id)
    if source is not None:
        source.last_crawled_at = now
        source.last_crawl_status = status
        source.last_crawl_error = error or ""
        if source.last_crawl_started_at is None:
            source.last_crawl_started_at = crawl_run.started_at
        merged_crawl_state = _build_source_crawl_state(
            existing_state=_load_crawl_config(source.crawl_state_json),
            crawler_state=crawl_state,
            crawl_run=crawl_run,
            status=status,
            item_count=max(item_count, 0),
            now=now,
            error=error,
        )
        source.crawl_state_json = json.dumps(
            merged_crawl_state,
            ensure_ascii=True,
            sort_keys=True,
            default=str,
        )
        source.updated_at = now

    session.commit()


def _to_runtime_source_record(model: RuntimeSourceModel) -> RuntimeSourceRecord:
    return RuntimeSourceRecord(
        id=model.id,
        name=model.name,
        base_url=model.base_url,
        country=model.country,
        source_tier=model.source_tier,
        crawl_method=model.crawl_method,
        crawl_interval_hours=model.crawl_interval_hours,
        crawl_config=_load_crawl_config(model.crawl_config_json),
        crawl_state=_load_crawl_config(model.crawl_state_json),
        is_active=model.is_active,
        last_crawl_started_at=model.last_crawl_started_at,
        last_crawled_at=model.last_crawled_at,
        last_crawl_status=model.last_crawl_status,
        last_crawl_error=model.last_crawl_error,
    )


def _load_crawl_config(raw_value: str) -> dict[str, object]:
    try:
        loaded = json.loads(raw_value or "{}")
    except json.JSONDecodeError:
        return {}
    if isinstance(loaded, dict):
        return loaded
    return {}


def _build_source_crawl_state(
    *,
    existing_state: dict[str, object],
    crawler_state: dict[str, object] | None,
    crawl_run: RuntimeCrawlRunModel,
    status: str,
    item_count: int,
    now: datetime,
    error: str | None,
) -> dict[str, object]:
    merged_state = _merge_state_dicts(existing_state, crawler_state or {})

    started_at = _coerce_datetime(crawl_run.started_at)
    normalized_now = _coerce_datetime(now)
    normalized_status = str(status or "").strip().lower()
    error_message = error or ""
    prior_retry = _state_mapping(merged_state, "retry")
    prior_circuit = _state_mapping(merged_state, "circuit_breaker")

    merged_state["retry"] = _build_retry_state(
        previous=prior_retry,
        status=normalized_status,
        finished_at=normalized_now,
        error=error_message,
    )
    merged_state["circuit_breaker"] = _build_circuit_breaker_state(
        previous=prior_circuit,
        status=normalized_status,
        finished_at=normalized_now,
        error=error_message,
    )
    merged_state["dispatch"] = {
        "last_dispatched_at": started_at.isoformat(),
        "last_finished_at": normalized_now.isoformat(),
        "last_run_id": crawl_run.id,
        "last_run_status": normalized_status,
    }
    merged_state["last_run"] = {
        "attempt_no": int(crawl_run.attempt_no or 0),
        "error": error_message,
        "finished_at": normalized_now.isoformat(),
        "item_count": max(item_count, 0),
        "started_at": started_at.isoformat(),
        "status": normalized_status,
    }
    return merged_state


def _merge_state_dicts(
    existing: dict[str, object],
    incoming: dict[str, object],
) -> dict[str, object]:
    merged: dict[str, object] = dict(existing)
    for key, value in incoming.items():
        current = merged.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            merged[key] = _merge_state_dicts(current, value)
            continue
        merged[key] = value
    return merged


def _build_retry_state(
    *,
    previous: dict[str, object],
    status: str,
    finished_at: datetime,
    error: str,
) -> dict[str, object]:
    if status == "completed":
        return {
            "consecutive_failures": 0,
            "last_failure_at": None,
            "last_failure_error": "",
            "next_retry_at": None,
        }

    if status != "failed":
        return {
            "consecutive_failures": _int_value(previous.get("consecutive_failures")),
            "last_failure_at": previous.get("last_failure_at"),
            "last_failure_error": str(previous.get("last_failure_error") or ""),
            "next_retry_at": previous.get("next_retry_at"),
        }

    consecutive_failures = _int_value(previous.get("consecutive_failures")) + 1
    next_retry_at = finished_at + timedelta(
        seconds=_retry_delay_seconds(RuntimeSettings.from_env(), consecutive_failures)
    )
    return {
        "consecutive_failures": consecutive_failures,
        "last_failure_at": finished_at.isoformat(),
        "last_failure_error": error,
        "next_retry_at": next_retry_at.isoformat(),
    }


def _build_circuit_breaker_state(
    *,
    previous: dict[str, object],
    status: str,
    finished_at: datetime,
    error: str,
) -> dict[str, object]:
    if status == "completed":
        return {
            "consecutive_failures": 0,
            "last_failure_at": None,
            "last_failure_error": "",
            "state": "closed",
        }

    if status != "failed":
        return {
            "consecutive_failures": _int_value(previous.get("consecutive_failures")),
            "last_failure_at": previous.get("last_failure_at"),
            "last_failure_error": str(previous.get("last_failure_error") or ""),
            "state": str(previous.get("state") or "closed"),
        }

    settings = RuntimeSettings.from_env()
    consecutive_failures = _int_value(previous.get("consecutive_failures")) + 1
    threshold = max(
        int(getattr(settings, "runtime_crawl_circuit_breaker_failure_threshold", 3) or 3),
        1,
    )
    reopen_delay_seconds = max(
        int(getattr(settings, "runtime_crawl_circuit_breaker_reopen_seconds", 1800) or 1800),
        0,
    )
    state: dict[str, object] = {
        "consecutive_failures": consecutive_failures,
        "last_failure_at": finished_at.isoformat(),
        "last_failure_error": error,
        "state": "open" if consecutive_failures >= threshold else "closed",
    }
    if consecutive_failures >= threshold and reopen_delay_seconds > 0:
        state["reopen_at"] = (finished_at + timedelta(seconds=reopen_delay_seconds)).isoformat()
    return state


def _state_mapping(state: dict[str, object], key: str) -> dict[str, object]:
    value = state.get(key)
    if isinstance(value, dict):
        return value
    return {}


def _retry_delay_seconds(settings: RuntimeSettings, consecutive_failures: int) -> int:
    base_seconds = max(int(getattr(settings, "runtime_crawl_failure_retry_backoff_seconds", 1800) or 1800), 0)
    max_seconds = max(
        int(getattr(settings, "runtime_crawl_failure_retry_max_backoff_seconds", base_seconds) or base_seconds),
        base_seconds,
    )
    if consecutive_failures <= 0 or base_seconds <= 0:
        return 0
    return min(base_seconds * (2 ** (consecutive_failures - 1)), max_seconds)


def _coerce_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _int_value(value: object) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _utc_now():
    return datetime.now(UTC)


def _coerce_crawl_batch(crawl_result: object) -> CrawlBatch:
    if isinstance(crawl_result, CrawlBatch):
        return crawl_result
    if isinstance(crawl_result, list):
        return CrawlBatch(items=list(crawl_result))
    raise TypeError(f"unsupported crawl result type: {type(crawl_result).__name__}")


def _coerce_crawl_item_payload(item: object) -> CrawlItemPayload:
    if isinstance(item, CrawlItemPayload):
        return item
    if isinstance(item, CrawlItem):
        return CrawlItemPayload(
            url=item.url,
            raw_html=item.raw_html,
            canonical_url=item.canonical_url,
            title=item.title,
            published_at=item.published_at,
            collected_at=item.collected_at,
            crawl_metadata=dict(item.crawl_metadata),
        )
    if isinstance(item, dict):
        return CrawlItemPayload(
            url=_coerce_string(item.get("url")),
            raw_html=_coerce_string(item.get("raw_html")),
            canonical_url=_coerce_optional_string(item.get("canonical_url")),
            title=_coerce_string(item.get("title")),
            published_at=item.get("published_at") if isinstance(item.get("published_at"), datetime) else None,
            collected_at=item.get("collected_at") if isinstance(item.get("collected_at"), datetime) else None,
            crawl_metadata=_coerce_metadata(item.get("crawl_metadata")),
        )
    raise TypeError(f"unsupported crawl item type: {type(item).__name__}")


def _coerce_string(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _coerce_optional_string(value: object) -> str | None:
    if isinstance(value, str):
        return value.strip()
    return None


def _coerce_metadata(value: object) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    return {}
