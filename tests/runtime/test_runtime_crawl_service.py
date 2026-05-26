from __future__ import annotations

import json
from pathlib import Path
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from policy_runtime.domains.crawling.contracts import DueSource, RuntimeSourceRecord
from policy_runtime.domains.crawling import service as crawl_service
from policy_runtime.infrastructure.crawlers import CrawlBatch, CrawlItem
from policy_runtime.infrastructure.db.base import Base
from policy_runtime.infrastructure.db.models import (
    RuntimeArticleModel,
    RuntimeCrawlRunModel,
    RuntimeRawContentModel,
    RuntimeSourceModel,
)


def test_dispatch_runtime_due_crawls_native_enqueues_each_due_source(monkeypatch) -> None:
    queued: list[str] = []
    lease_calls: list[dict[str, object]] = []
    load_calls: list[dict[str, object]] = []
    fake_session = object()
    now = datetime(2026, 5, 18, 12, 0, tzinfo=UTC)

    class FakeSessionLocal:
        def __call__(self):
            return self

        def __enter__(self):
            return fake_session

        def __exit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(
        crawl_service,
        "load_due_runtime_sources",
        lambda session, *, as_of=None: load_calls.append({"session": session, "as_of": as_of}) or [
            DueSource(source_id="src-1", due_reason="never_crawled"),
            DueSource(source_id="src-2", due_reason="interval_elapsed"),
        ],
        raising=False,
    )
    monkeypatch.setattr(crawl_service, "SessionLocal", FakeSessionLocal(), raising=False)
    monkeypatch.setattr(crawl_service, "_utc_now", lambda: now, raising=False)
    monkeypatch.setattr(
        crawl_service,
        "RuntimeSettings",
        type(
            "FakeSettings",
            (),
            {
                "from_env": staticmethod(
                    lambda: type(
                        "S",
                        (),
                        {
                            "runtime_crawl_dispatch_lease_ttl_seconds": 90,
                            "runtime_crawl_source_lease_ttl_seconds": 90,
                        },
                    )()
                )
            },
        ),
        raising=False,
    )
    monkeypatch.setattr(
        crawl_service,
        "acquire_dispatch_lease",
        lambda session, *, lease_key, owner, expires_at: lease_calls.append(
            {
                "session": session,
                "lease_key": lease_key,
                "owner": owner,
                "expires_at": expires_at,
            }
        )
        or True,
        raising=False,
    )
    monkeypatch.setattr(
        crawl_service,
        "enqueue_runtime_crawl_source",
        lambda source_id: queued.append(source_id),
        raising=False,
    )
    result = crawl_service.dispatch_runtime_due_crawls_native()

    assert result == {"queued_count": 2, "queued_source_ids": ["src-1", "src-2"]}
    assert queued == ["src-1", "src-2"]
    assert lease_calls == [
        {
            "session": fake_session,
            "lease_key": "crawl-dispatch",
            "owner": "runtime-native-dispatch",
            "expires_at": now + timedelta(seconds=90),
        },
        {
            "session": fake_session,
            "lease_key": "crawl-source:src-1",
            "owner": "runtime-native-dispatch",
            "expires_at": now + timedelta(seconds=90),
        },
        {
            "session": fake_session,
            "lease_key": "crawl-source:src-2",
            "owner": "runtime-native-dispatch",
            "expires_at": now + timedelta(seconds=90),
        },
    ]
    assert load_calls == [{"session": fake_session, "as_of": now}]


def test_dispatch_runtime_due_crawls_native_short_circuits_when_lease_is_not_acquired(
    monkeypatch,
) -> None:
    queued: list[str] = []
    load_calls: list[object] = []
    fake_session = object()

    class FakeSessionLocal:
        def __call__(self):
            return self

        def __enter__(self):
            return fake_session

        def __exit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(crawl_service, "SessionLocal", FakeSessionLocal(), raising=False)
    monkeypatch.setattr(
        crawl_service,
        "acquire_dispatch_lease",
        lambda session, *, lease_key, owner, expires_at: False,
        raising=False,
    )
    monkeypatch.setattr(
        crawl_service,
        "load_due_runtime_sources",
        lambda session, *, as_of=None: load_calls.append((session, as_of)) or [],
        raising=False,
    )
    monkeypatch.setattr(
        crawl_service,
        "enqueue_runtime_crawl_source",
        lambda source_id: queued.append(source_id),
        raising=False,
    )

    result = crawl_service.dispatch_runtime_due_crawls_native()

    assert result == {"queued_count": 0, "queued_source_ids": []}
    assert queued == []
    assert load_calls == []


def test_enqueue_runtime_crawl_source_uses_crawl_source_task_delay(monkeypatch) -> None:
    calls: list[str] = []

    class FakeTask:
        def delay(self, source_id: str) -> None:
            calls.append(source_id)

    monkeypatch.setattr(crawl_service, "crawl_source_task", FakeTask(), raising=False)

    crawl_service.enqueue_runtime_crawl_source("src-9")

    assert calls == ["src-9"]


def test_enqueue_runtime_crawl_source_uses_runtime_celery_task_when_shared_task_is_unbound(
    monkeypatch,
) -> None:
    calls: list[str] = []

    class FakeSharedTask:
        def delay(self, source_id: str) -> None:
            raise RuntimeError("shared task is using wrong celery app")

    class FakeBoundTask:
        def delay(self, source_id: str) -> None:
            calls.append(source_id)

    class FakeCeleryApp:
        tasks = {
            "policy_runtime.runtime.operations.crawl_source": FakeBoundTask(),
        }

    monkeypatch.setattr(crawl_service, "crawl_source_task", FakeSharedTask(), raising=False)
    monkeypatch.setattr(
        crawl_service,
        "create_runtime_celery_app",
        lambda: FakeCeleryApp(),
        raising=False,
    )

    crawl_service.enqueue_runtime_crawl_source("src-bound")

    assert calls == ["src-bound"]


def test_crawl_runtime_source_now_runs_minimal_runtime_flow(monkeypatch) -> None:
    started: list[RuntimeSourceRecord] = []
    ingested: list[tuple[str, dict[str, object]]] = []
    finished: list[dict[str, object]] = []

    source = RuntimeSourceRecord(
        id="src-1",
        name="Example Source",
        base_url="https://example.com",
    )

    class FakeCrawler:
        def crawl(self, runtime_source: RuntimeSourceRecord) -> list[dict[str, object]]:
            assert runtime_source is source
            return [{"external_id": "item-1"}, {"external_id": "item-2"}]

    class FakeSessionLocal:
        def __call__(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def rollback(self) -> None:
            return None

    monkeypatch.setattr(crawl_service, "SessionLocal", FakeSessionLocal(), raising=False)
    monkeypatch.setattr(
        crawl_service,
        "get_runtime_source",
        lambda session, source_id: source,
        raising=False,
    )
    monkeypatch.setattr(
        crawl_service,
        "resolve_runtime_crawler",
        lambda runtime_source: FakeCrawler(),
        raising=False,
    )
    monkeypatch.setattr(
        crawl_service,
        "start_runtime_crawl_run",
        lambda session, runtime_source: started.append(runtime_source) or "run-1",
        raising=False,
    )
    monkeypatch.setattr(
        crawl_service,
        "ingest_crawl_item",
        lambda session, run_id, item: ingested.append((run_id, item))
        or type("FakeIngestResult", (), {"created": True})(),
        raising=False,
    )
    monkeypatch.setattr(
        crawl_service,
        "finish_runtime_crawl_run",
        lambda session,
        run_id,
        *,
        status,
        item_count,
        created_count=0,
        duplicate_count=0,
        payload=None,
        crawl_state=None,
        error=None: finished.append(
            {
                "run_id": run_id,
                "status": status,
                "item_count": item_count,
                "created_count": created_count,
                "duplicate_count": duplicate_count,
                "payload": payload,
                "crawl_state": crawl_state,
                "error": error,
            }
        ),
        raising=False,
    )

    result = crawl_service.crawl_runtime_source_now("src-1")

    assert result == {
        "source_id": "src-1",
        "run_id": "run-1",
        "status": "completed",
        "item_count": 2,
        "created_count": 2,
        "duplicate_count": 0,
    }
    assert started == [source]
    assert ingested == [
        ("run-1", {"external_id": "item-1"}),
        ("run-1", {"external_id": "item-2"}),
    ]
    assert finished == [
        {
            "run_id": "run-1",
            "status": "completed",
            "item_count": 2,
            "created_count": 2,
            "duplicate_count": 0,
            "payload": {},
            "crawl_state": {},
            "error": None,
        }
    ]


def test_crawl_runtime_source_now_marks_failure_before_reraising(monkeypatch) -> None:
    finished: list[dict[str, object]] = []

    source = RuntimeSourceRecord(
        id="src-2",
        name="Broken Source",
        base_url="https://broken.example.com",
    )

    class FakeCrawler:
        def crawl(self, runtime_source: RuntimeSourceRecord) -> list[dict[str, object]]:
            raise RuntimeError("boom")

    class FakeSessionLocal:
        def __call__(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def rollback(self) -> None:
            return None

    monkeypatch.setattr(crawl_service, "SessionLocal", FakeSessionLocal(), raising=False)
    monkeypatch.setattr(
        crawl_service,
        "get_runtime_source",
        lambda session, source_id: source,
        raising=False,
    )
    monkeypatch.setattr(
        crawl_service,
        "start_runtime_crawl_run",
        lambda session, runtime_source: "run-failed",
        raising=False,
    )
    monkeypatch.setattr(
        crawl_service,
        "resolve_runtime_crawler",
        lambda runtime_source: FakeCrawler(),
        raising=False,
    )
    monkeypatch.setattr(
        crawl_service,
        "finish_runtime_crawl_run",
        lambda session,
        run_id,
        *,
        status,
        item_count,
        created_count=0,
        duplicate_count=0,
        payload=None,
        error=None: finished.append(
            {
                "run_id": run_id,
                "status": status,
                "item_count": item_count,
                "created_count": created_count,
                "duplicate_count": duplicate_count,
                "payload": payload,
                "error": error,
            }
        ),
        raising=False,
    )

    try:
        crawl_service.crawl_runtime_source_now("src-2")
        assert False, "expected crawl_runtime_source_now to re-raise crawler errors"
    except RuntimeError as exc:
        assert str(exc) == "boom"

    assert finished == [
        {
            "run_id": "run-failed",
            "status": "failed",
            "item_count": 0,
            "created_count": 0,
            "duplicate_count": 0,
            "payload": None,
            "error": "boom",
        }
    ]


def test_crawl_runtime_source_now_closes_start_session_before_remote_crawl(monkeypatch) -> None:
    entered: list[str] = []
    exited: list[str] = []
    started_with: list[object] = []
    finished: list[dict[str, object]] = []

    source = RuntimeSourceRecord(
        id="src-session",
        name="Session Source",
        base_url="https://example.com",
    )

    class FakeSession:
        def __init__(self, label: str) -> None:
            self.label = label

        def __enter__(self):
            entered.append(self.label)
            return self

        def __exit__(self, exc_type, exc, tb):
            exited.append(self.label)
            return False

        def rollback(self) -> None:
            return None

    class FakeSessionLocal:
        def __init__(self) -> None:
            self.calls = 0

        def __call__(self):
            self.calls += 1
            return FakeSession(f"session-{self.calls}")

    class FakeCrawler:
        def crawl(self, runtime_source: RuntimeSourceRecord) -> CrawlBatch:
            assert runtime_source is source
            assert exited == ["session-1"]
            return CrawlBatch(items=[])

    monkeypatch.setattr(crawl_service, "SessionLocal", FakeSessionLocal(), raising=False)
    monkeypatch.setattr(
        crawl_service,
        "get_runtime_source",
        lambda session, source_id: source,
        raising=False,
    )
    monkeypatch.setattr(
        crawl_service,
        "start_runtime_crawl_run",
        lambda session, runtime_source: started_with.append(session) or "run-session",
        raising=False,
    )
    monkeypatch.setattr(
        crawl_service,
        "resolve_runtime_crawler",
        lambda runtime_source: FakeCrawler(),
        raising=False,
    )
    monkeypatch.setattr(
        crawl_service,
        "finish_runtime_crawl_run",
        lambda session,
        run_id,
        *,
        status,
        item_count,
        created_count=0,
        duplicate_count=0,
        payload=None,
        crawl_state=None,
        error=None: finished.append(
            {
                "session": session,
                "run_id": run_id,
                "status": status,
                "item_count": item_count,
                "created_count": created_count,
                "duplicate_count": duplicate_count,
                "payload": payload,
                "crawl_state": crawl_state,
                "error": error,
            }
        ),
        raising=False,
    )

    result = crawl_service.crawl_runtime_source_now("src-session")

    assert result["run_id"] == "run-session"
    assert entered == ["session-1", "session-2"]
    assert exited == ["session-1", "session-2"]
    assert started_with and getattr(started_with[0], "label", "") == "session-1"
    assert finished and getattr(finished[0]["session"], "label", "") == "session-2"


def test_crawl_runtime_source_now_persists_run_counts_and_source_status(
    tmp_path: Path,
    monkeypatch,
) -> None:
    session_factory = _build_crawl_service_session(tmp_path)
    with session_factory() as seed_session:
        source = _create_runtime_source(seed_session)
        source_id = source.id

    class FakeCrawler:
        def crawl(self, runtime_source: RuntimeSourceRecord) -> CrawlBatch:
            assert runtime_source.id == source_id
            return CrawlBatch(
                items=[
                    CrawlItem(
                        url="https://example.com/articles/policy-update?ref=one",
                        canonical_url="https://example.com/articles/policy-update",
                        title="Policy Update",
                        raw_html="<html><body><p>First body.</p></body></html>",
                        published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
                    ),
                    CrawlItem(
                        url="https://example.com/articles/policy-update?ref=two",
                        canonical_url="https://example.com/articles/policy-update",
                        title="Policy Update Duplicate",
                        raw_html="<html><body><p>First body.</p></body></html>",
                        published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
                    ),
                ],
                crawl_state={"source_url": "https://example.com/feed"},
            )

    monkeypatch.setattr(crawl_service, "SessionLocal", session_factory, raising=False)
    monkeypatch.setattr(
        crawl_service,
        "resolve_runtime_crawler",
        lambda runtime_source: FakeCrawler(),
        raising=False,
    )

    result = crawl_service.crawl_runtime_source_now(source_id)

    with session_factory() as verify_session:
        crawl_run = verify_session.scalar(
            select(RuntimeCrawlRunModel)
            .where(RuntimeCrawlRunModel.id == result["run_id"])
            .limit(1)
        )
        source = verify_session.get(RuntimeSourceModel, source_id)
        raw_rows = verify_session.scalars(select(RuntimeRawContentModel)).all()
        article_rows = verify_session.scalars(select(RuntimeArticleModel)).all()

    assert result == {
        "source_id": source_id,
        "run_id": result["run_id"],
        "status": "completed",
        "item_count": 2,
        "created_count": 1,
        "duplicate_count": 1,
    }
    assert crawl_run is not None
    assert crawl_run.status == "completed"
    assert crawl_run.fetched_count == 2
    assert crawl_run.created_count == 1
    assert crawl_run.duplicate_count == 1
    assert crawl_run.error_message == ""
    assert crawl_run.started_at is not None
    assert crawl_run.finished_at is not None
    assert source is not None
    assert source.last_crawl_status == "completed"
    assert source.last_crawl_error == ""
    assert source.last_crawl_started_at is not None
    assert source.last_crawled_at is not None
    assert len(raw_rows) == 1
    assert len(article_rows) == 1
    assert crawl_run.payload_json == '{"source_url": "https://example.com/feed"}'
    assert article_rows[0].is_relevant is True
    assert article_rows[0].relevance_label == "relevant"
    assert article_rows[0].normalization_metadata_json == (
        '{"relevance": {"diagnostics": {"matched_blocked_terms": [], '
        '"matched_required_terms": [], "reason_codes": ["relevant"], '
        '"time_semantics": "published_at_present"}, "is_relevant": true, '
        '"relevance_label": "relevant"}}'
    )


def test_crawl_runtime_source_now_persists_failed_run_and_source_error(
    tmp_path: Path,
    monkeypatch,
) -> None:
    session_factory = _build_crawl_service_session(tmp_path)
    with session_factory() as seed_session:
        source_id = _create_runtime_source(seed_session).id

    class FakeCrawler:
        def crawl(self, runtime_source: RuntimeSourceRecord) -> CrawlBatch:
            raise RuntimeError("boom")

    monkeypatch.setattr(crawl_service, "SessionLocal", session_factory, raising=False)
    monkeypatch.setattr(
        crawl_service,
        "resolve_runtime_crawler",
        lambda runtime_source: FakeCrawler(),
        raising=False,
    )

    with pytest.raises(RuntimeError, match="boom"):
        crawl_service.crawl_runtime_source_now(source_id)

    with session_factory() as verify_session:
        crawl_run = verify_session.scalar(
            select(RuntimeCrawlRunModel)
            .where(RuntimeCrawlRunModel.source_id == source_id)
            .limit(1)
        )
        source = verify_session.get(RuntimeSourceModel, source_id)

    assert crawl_run is not None
    assert crawl_run.status == "failed"
    assert crawl_run.fetched_count == 0
    assert crawl_run.created_count == 0
    assert crawl_run.duplicate_count == 0
    assert crawl_run.error_message == "boom"
    assert crawl_run.finished_at is not None
    assert source is not None
    assert source.last_crawl_status == "failed"
    assert source.last_crawl_error == "boom"
    assert source.last_crawl_started_at is not None
    assert source.last_crawled_at is not None
    assert json.loads(source.crawl_state_json) == {
        "circuit_breaker": {
            "consecutive_failures": 1,
            "last_failure_at": _iso_utc(source.last_crawled_at),
            "last_failure_error": "boom",
            "state": "closed",
        },
        "dispatch": {
            "last_dispatched_at": _iso_utc(source.last_crawl_started_at),
            "last_finished_at": _iso_utc(source.last_crawled_at),
            "last_run_id": crawl_run.id,
            "last_run_status": "failed",
        },
        "last_run": {
            "attempt_no": 1,
            "error": "boom",
            "finished_at": _iso_utc(source.last_crawled_at),
            "item_count": 0,
            "started_at": _iso_utc(source.last_crawl_started_at),
            "status": "failed",
        },
        "retry": {
            "consecutive_failures": 1,
            "last_failure_at": _iso_utc(source.last_crawled_at),
            "last_failure_error": "boom",
            "next_retry_at": _iso_utc(source.last_crawled_at + timedelta(minutes=30)),
        },
    }


def test_crawl_runtime_source_now_counts_rejected_items_without_materializing_articles(
    tmp_path: Path,
    monkeypatch,
) -> None:
    session_factory = _build_crawl_service_session(tmp_path)
    with session_factory() as seed_session:
        source = RuntimeSourceModel(
            name="Industry Media",
            base_url="https://example.com",
            country="US",
            source_tier="official",
            crawl_method="rss",
            crawl_config_json='{"source_semantic_class":"signal_only"}',
        )
        seed_session.add(source)
        seed_session.commit()
        source_id = source.id

    class FakeCrawler:
        def crawl(self, runtime_source: RuntimeSourceRecord) -> CrawlBatch:
            assert runtime_source.id == source_id
            return CrawlBatch(
                items=[
                    CrawlItem(
                        url="https://example.com/articles/signal-item",
                        canonical_url="https://example.com/articles/signal-item",
                        title="Industry conference roundup",
                        raw_html="<html><body><p>Conference update.</p></body></html>",
                        published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
                    )
                ],
                crawl_state={"source_url": "https://example.com/feed"},
            )

    monkeypatch.setattr(crawl_service, "SessionLocal", session_factory, raising=False)
    monkeypatch.setattr(
        crawl_service,
        "resolve_runtime_crawler",
        lambda runtime_source: FakeCrawler(),
        raising=False,
    )

    result = crawl_service.crawl_runtime_source_now(source_id)

    with session_factory() as verify_session:
        crawl_run = verify_session.scalar(
            select(RuntimeCrawlRunModel)
            .where(RuntimeCrawlRunModel.id == result["run_id"])
            .limit(1)
        )
        raw_rows = verify_session.scalars(select(RuntimeRawContentModel)).all()
        article_rows = verify_session.scalars(select(RuntimeArticleModel)).all()

    assert result == {
        "source_id": source_id,
        "run_id": result["run_id"],
        "status": "completed",
        "item_count": 1,
        "created_count": 0,
        "duplicate_count": 0,
        "rejected_count": 1,
    }
    assert crawl_run is not None
    assert crawl_run.status == "completed"
    assert crawl_run.fetched_count == 1
    assert crawl_run.created_count == 0
    assert crawl_run.duplicate_count == 0
    assert crawl_run.payload_json == '{"rejected": 1, "source_url": "https://example.com/feed"}'
    assert len(raw_rows) == 1
    assert article_rows == []


def test_finish_runtime_crawl_run_persists_payload_and_counts(tmp_path: Path) -> None:
    session_factory = _build_crawl_service_session(tmp_path)
    with session_factory() as session:
        source = _create_runtime_source(session)
        crawl_run = RuntimeCrawlRunModel(
            source_id=source.id,
            run_token="run-token",
            trigger="manual",
            status="running",
            payload_json="{}",
        )
        session.add(crawl_run)
        session.commit()
        run_id = crawl_run.id

    with session_factory() as session:
        crawl_service.finish_runtime_crawl_run(
            session,
            run_id,
            status="completed",
            item_count=3,
            created_count=2,
            duplicate_count=1,
            payload={
                "fetched": 3,
                "created": 2,
                "duplicate": 1,
                "relevance": {"relevant": 2, "non_relevant": 1},
            },
            error=None,
        )

    with session_factory() as session:
        crawl_run = session.get(RuntimeCrawlRunModel, run_id)

    assert crawl_run is not None
    assert crawl_run.fetched_count == 3
    assert crawl_run.created_count == 2
    assert crawl_run.duplicate_count == 1
    assert crawl_run.payload_json == (
        '{"created": 2, "duplicate": 1, "fetched": 3, '
        '"relevance": {"non_relevant": 1, "relevant": 2}}'
    )


def test_finish_runtime_crawl_run_persists_source_crawl_state_json(tmp_path: Path) -> None:
    session_factory = _build_crawl_service_session(tmp_path)
    with session_factory() as session:
        source = _create_runtime_source(session)
        crawl_run = RuntimeCrawlRunModel(
            source_id=source.id,
            run_token="run-token",
            trigger="manual",
            status="running",
            payload_json="{}",
        )
        session.add(crawl_run)
        session.commit()
        run_id = crawl_run.id
        source_id = source.id

    with session_factory() as session:
        crawl_service.finish_runtime_crawl_run(
            session,
            run_id,
            status="completed",
            item_count=1,
            payload={"fetched": 1},
            crawl_state={"rss": {"feed_etag": "etag-1"}},
            error=None,
        )

    with session_factory() as session:
        source = session.get(RuntimeSourceModel, source_id)

    assert source is not None
    state = json.loads(source.crawl_state_json)
    assert state["rss"] == {"feed_etag": "etag-1"}
    assert state["retry"] == {
        "consecutive_failures": 0,
        "last_failure_at": None,
        "last_failure_error": "",
        "next_retry_at": None,
    }
    assert state["circuit_breaker"] == {
        "consecutive_failures": 0,
        "last_failure_at": None,
        "last_failure_error": "",
        "state": "closed",
    }
    assert state["dispatch"]["last_run_status"] == "completed"
    assert state["last_run"]["status"] == "completed"


def test_finish_runtime_crawl_run_merges_crawler_namespace_state_without_dropping_existing_fields(
    tmp_path: Path,
) -> None:
    session_factory = _build_crawl_service_session(tmp_path)
    with session_factory() as session:
        source = _create_runtime_source(session)
        source.crawl_state_json = json.dumps(
            {
                "rss": {
                    "feed_etag": "etag-1",
                    "feed_modified": "Wed, 15 May 2026 08:00:00 GMT",
                    "recent_urls": ["https://example.com/articles/1"],
                }
            },
            ensure_ascii=True,
            sort_keys=True,
        )
        crawl_run = RuntimeCrawlRunModel(
            source_id=source.id,
            run_token="run-token",
            trigger="manual",
            status="running",
            payload_json="{}",
        )
        session.add(crawl_run)
        session.commit()
        run_id = crawl_run.id
        source_id = source.id

    with session_factory() as session:
        crawl_service.finish_runtime_crawl_run(
            session,
            run_id,
            status="completed",
            item_count=1,
            payload={"fetched": 1},
            crawl_state={"rss": {"feed_etag": "etag-2"}},
            error=None,
        )

    with session_factory() as session:
        source = session.get(RuntimeSourceModel, source_id)

    assert source is not None
    state = json.loads(source.crawl_state_json)
    assert state["rss"] == {
        "feed_etag": "etag-2",
        "feed_modified": "Wed, 15 May 2026 08:00:00 GMT",
        "recent_urls": ["https://example.com/articles/1"],
    }


def test_get_runtime_source_reads_persisted_crawl_state_json(tmp_path: Path) -> None:
    session_factory = _build_crawl_service_session(tmp_path)
    with session_factory() as session:
        source = RuntimeSourceModel(
            name="Example Source",
            base_url="https://example.com",
            country="US",
            source_tier="official",
            crawl_method="rss",
            crawl_state_json='{"rss":{"feed_etag":"etag-1"}}',
        )
        session.add(source)
        session.commit()
        source_id = source.id

    with session_factory() as session:
        runtime_source = crawl_service.get_runtime_source(session, source_id)

    assert runtime_source.crawl_state == {"rss": {"feed_etag": "etag-1"}}


def test_start_runtime_crawl_run_marks_stale_running_runs_failed_before_new_run(
    tmp_path: Path,
    monkeypatch,
) -> None:
    session_factory = _build_crawl_service_session(tmp_path)
    stale_started_at = datetime(2026, 5, 18, 8, 0, tzinfo=UTC)
    now = datetime(2026, 5, 18, 12, 0, tzinfo=UTC)

    with session_factory() as session:
        source = _create_runtime_source(session)
        stale_run = RuntimeCrawlRunModel(
            source_id=source.id,
            run_token="stale-run-token",
            trigger="manual",
            status="running",
            attempt_no=1,
            started_at=stale_started_at,
        )
        session.add(stale_run)
        source.last_crawl_started_at = stale_started_at
        source.last_crawl_status = "running"
        session.commit()
        source_id = source.id
        stale_run_id = stale_run.id

    monkeypatch.setattr(crawl_service, "_utc_now", lambda: now, raising=False)
    monkeypatch.setattr(
        crawl_service,
        "RuntimeSettings",
        type(
            "FakeSettings",
            (),
            {
                "from_env": staticmethod(
                    lambda: type(
                        "S",
                        (),
                        {
                            "runtime_crawl_dispatch_lease_ttl_seconds": 900,
                            "runtime_crawl_source_lease_ttl_seconds": 900,
                            "runtime_crawl_run_stale_after_seconds": 3600,
                        },
                    )()
                )
            },
        ),
        raising=False,
    )

    with session_factory() as session:
        runtime_source = crawl_service.get_runtime_source(session, source_id)
        new_run_id = crawl_service.start_runtime_crawl_run(session, runtime_source)

    with session_factory() as session:
        stale_run = session.get(RuntimeCrawlRunModel, stale_run_id)
        new_run = session.get(RuntimeCrawlRunModel, new_run_id)
        source = session.get(RuntimeSourceModel, source_id)

    assert stale_run is not None
    assert stale_run.status == "failed"
    assert stale_run.finished_at == now.replace(tzinfo=None)
    assert stale_run.error_message == "stale_running_recovered"
    assert stale_run.payload_json == '{"recovered": true, "recovery_reason": "stale_running_recovered"}'
    assert new_run is not None
    assert new_run.status == "running"
    assert new_run.attempt_no == 2
    assert source is not None
    assert source.last_crawl_status == "running"
    assert source.last_crawl_error == ""
    assert source.last_crawl_started_at == now.replace(tzinfo=None)
    assert json.loads(source.crawl_state_json) == {
        "circuit_breaker": {
            "consecutive_failures": 1,
            "last_failure_at": now.isoformat(),
            "last_failure_error": "stale_running_recovered",
            "state": "closed",
        },
        "dispatch": {
            "last_dispatched_at": stale_started_at.isoformat(),
            "last_finished_at": now.isoformat(),
            "last_run_id": stale_run_id,
            "last_run_status": "failed",
        },
        "last_run": {
            "attempt_no": 1,
            "error": "stale_running_recovered",
            "finished_at": now.isoformat(),
            "item_count": 0,
            "started_at": stale_started_at.isoformat(),
            "status": "failed",
        },
        "retry": {
            "consecutive_failures": 1,
            "last_failure_at": now.isoformat(),
            "last_failure_error": "stale_running_recovered",
            "next_retry_at": (now + timedelta(minutes=30)).isoformat(),
        },
    }


def test_finish_runtime_crawl_run_resets_retry_state_after_success(tmp_path: Path) -> None:
    session_factory = _build_crawl_service_session(tmp_path)
    with session_factory() as session:
        source = _create_runtime_source(session)
        source.crawl_state_json = json.dumps(
            {
                "retry": {
                    "consecutive_failures": 2,
                    "next_retry_at": "2026-05-18T12:30:00+00:00",
                },
                "circuit_breaker": {
                    "state": "open",
                    "consecutive_failures": 2,
                    "reopen_at": "2026-05-18T13:00:00+00:00",
                },
            },
            ensure_ascii=True,
            sort_keys=True,
        )
        crawl_run = RuntimeCrawlRunModel(
            source_id=source.id,
            run_token="run-token",
            trigger="manual",
            status="running",
            payload_json="{}",
        )
        session.add(crawl_run)
        session.commit()
        run_id = crawl_run.id
        source_id = source.id

    with session_factory() as session:
        crawl_service.finish_runtime_crawl_run(
            session,
            run_id,
            status="completed",
            item_count=3,
            created_count=2,
            duplicate_count=1,
            payload={"fetched": 3},
            error=None,
        )

    with session_factory() as session:
        source = session.get(RuntimeSourceModel, source_id)
        crawl_run = session.get(RuntimeCrawlRunModel, run_id)

    assert source is not None
    assert crawl_run is not None
    assert json.loads(source.crawl_state_json) == {
        "circuit_breaker": {
            "consecutive_failures": 0,
            "last_failure_at": None,
            "last_failure_error": "",
            "state": "closed",
        },
        "dispatch": {
            "last_dispatched_at": crawl_run.started_at.replace(tzinfo=UTC).isoformat(),
            "last_finished_at": _iso_utc(source.last_crawled_at),
            "last_run_id": run_id,
            "last_run_status": "completed",
        },
        "last_run": {
            "attempt_no": 1,
            "error": "",
            "finished_at": _iso_utc(source.last_crawled_at),
            "item_count": 3,
            "started_at": crawl_run.started_at.replace(tzinfo=UTC).isoformat(),
            "status": "completed",
        },
        "retry": {
            "consecutive_failures": 0,
            "last_failure_at": None,
            "last_failure_error": "",
            "next_retry_at": None,
        },
    }


def _build_crawl_service_session(tmp_path: Path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'crawl_service.db'}", future=True)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            f"ATTACH DATABASE '{tmp_path / 'policy_runtime.db'}' AS policy_runtime"
        )
    Base.metadata.create_all(
        engine,
        tables=[
            RuntimeSourceModel.__table__,
            RuntimeCrawlRunModel.__table__,
            RuntimeRawContentModel.__table__,
            RuntimeArticleModel.__table__,
        ],
    )
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, class_=Session)


def _create_runtime_source(session: Session) -> RuntimeSourceModel:
    source = RuntimeSourceModel(
        name="Example Source",
        base_url="https://example.com",
        country="US",
        source_tier="official",
        crawl_method="rss",
    )
    session.add(source)
    session.commit()
    return source


def _iso_utc(value: datetime) -> str:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC).isoformat()
    return value.astimezone(UTC).isoformat()
