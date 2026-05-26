from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from policy_runtime.domains.crawling.contracts import RuntimeSourceRecord
from policy_runtime.domains.crawling import scheduler as crawl_scheduler
from policy_runtime.domains.crawling.scheduler import list_due_sources
from policy_runtime.domains.crawling.source_repository import (
    acquire_dispatch_lease,
    load_runtime_source_seed,
)
from policy_runtime.infrastructure.db.base import Base
from policy_runtime.infrastructure.db.models import RuntimeDispatchLeaseModel


def test_list_due_sources_marks_elapsed_interval_sources_due() -> None:
    due_sources = list_due_sources(
        [
            RuntimeSourceRecord(
                id="src-1",
                name="Source 1",
                crawl_interval_hours=3,
                last_crawled_at=datetime(2026, 5, 17, 0, 0, tzinfo=UTC),
                last_crawl_status="success",
            )
        ],
        as_of=datetime(2026, 5, 17, 7, 0, tzinfo=UTC),
    )

    assert [source.source_id for source in due_sources] == ["src-1"]
    assert due_sources[0].due_reason == "interval_elapsed"


def test_list_due_sources_marks_never_crawled_sources_due() -> None:
    due_sources = list_due_sources(
        [
            RuntimeSourceRecord(
                id="src-1",
                name="Source 1",
                last_crawled_at=None,
            )
        ],
        as_of=datetime(2026, 5, 17, 7, 0, tzinfo=UTC),
    )

    assert [source.source_id for source in due_sources] == ["src-1"]
    assert due_sources[0].due_reason == "never_crawled"


def test_list_due_sources_skips_inactive_sources() -> None:
    due_sources = list_due_sources(
        [
            RuntimeSourceRecord(
                id="src-1",
                name="Source 1",
                is_active=False,
            )
        ],
        as_of=datetime(2026, 5, 17, 7, 0, tzinfo=UTC),
    )

    assert due_sources == []


def test_list_due_sources_clamps_negative_interval_hours_to_zero() -> None:
    as_of = datetime(2026, 5, 17, 7, 0, tzinfo=UTC)

    due_sources = list_due_sources(
        [
            RuntimeSourceRecord(
                id="src-1",
                name="Source 1",
                crawl_interval_hours=-4,
                last_crawled_at=as_of,
            )
        ],
        as_of=as_of,
    )

    assert [source.source_id for source in due_sources] == ["src-1"]
    assert due_sources[0].due_reason == "interval_elapsed"


def test_list_due_sources_marks_stuck_running_source_due(monkeypatch) -> None:
    as_of = datetime(2026, 5, 17, 12, 0, tzinfo=UTC)
    monkeypatch.setattr(
        crawl_scheduler,
        "RuntimeSettings",
        type(
            "FakeSettings",
            (),
            {
                "from_env": staticmethod(
                    lambda: type("S", (), {"runtime_crawl_run_stale_after_seconds": 3600})()
                )
            },
        ),
        raising=False,
    )

    due_sources = crawl_scheduler.list_due_sources(
        [
            RuntimeSourceRecord(
                id="src-stuck",
                name="Source Stuck",
                last_crawl_started_at=datetime(2026, 5, 17, 10, 0, tzinfo=UTC),
                last_crawl_status="running",
            )
        ],
        as_of=as_of,
    )

    assert [source.source_id for source in due_sources] == ["src-stuck"]
    assert due_sources[0].due_reason == "stuck_recovery"


def test_list_due_sources_honors_retry_backoff_window() -> None:
    before_retry = datetime(2026, 5, 17, 12, 29, tzinfo=UTC)

    due_sources = list_due_sources(
        [
            RuntimeSourceRecord(
                id="src-retry",
                name="Source Retry",
                last_crawled_at=datetime(2026, 5, 17, 12, 0, tzinfo=UTC),
                last_crawl_status="failed",
                crawl_state={
                    "retry": {
                        "consecutive_failures": 1,
                        "next_retry_at": "2026-05-17T12:30:00+00:00",
                    }
                },
            )
        ],
        as_of=before_retry,
    )

    assert due_sources == []


def test_list_due_sources_marks_retry_ready_sources_due() -> None:
    due_sources = list_due_sources(
        [
            RuntimeSourceRecord(
                id="src-retry",
                name="Source Retry",
                last_crawled_at=datetime(2026, 5, 17, 12, 0, tzinfo=UTC),
                last_crawl_status="failed",
                crawl_state={
                    "retry": {
                        "consecutive_failures": 1,
                        "next_retry_at": "2026-05-17T12:30:00+00:00",
                    }
                },
            )
        ],
        as_of=datetime(2026, 5, 17, 12, 31, tzinfo=UTC),
    )

    assert [source.source_id for source in due_sources] == ["src-retry"]
    assert due_sources[0].due_reason == "retry_backoff_elapsed"


def test_list_due_sources_honors_open_circuit_breaker_window() -> None:
    due_sources = list_due_sources(
        [
            RuntimeSourceRecord(
                id="src-circuit",
                name="Source Circuit",
                last_crawled_at=datetime(2026, 5, 17, 12, 0, tzinfo=UTC),
                last_crawl_status="failed",
                crawl_state={
                    "circuit_breaker": {
                        "state": "open",
                        "reopen_at": "2026-05-17T13:00:00+00:00",
                    }
                },
            )
        ],
        as_of=datetime(2026, 5, 17, 12, 45, tzinfo=UTC),
    )

    assert due_sources == []


def test_list_due_sources_marks_reopened_circuit_breaker_sources_due() -> None:
    due_sources = list_due_sources(
        [
            RuntimeSourceRecord(
                id="src-circuit",
                name="Source Circuit",
                last_crawled_at=datetime(2026, 5, 17, 12, 0, tzinfo=UTC),
                last_crawl_status="failed",
                crawl_state={
                    "circuit_breaker": {
                        "state": "open",
                        "reopen_at": "2026-05-17T13:00:00+00:00",
                    }
                },
            )
        ],
        as_of=datetime(2026, 5, 17, 13, 1, tzinfo=UTC),
    )

    assert [source.source_id for source in due_sources] == ["src-circuit"]
    assert due_sources[0].due_reason == "circuit_reopen"


def test_list_due_sources_keeps_retry_backoff_priority_over_circuit_reopen() -> None:
    due_sources = list_due_sources(
        [
            RuntimeSourceRecord(
                id="src-circuit-retry",
                name="Source Circuit Retry",
                last_crawled_at=datetime(2026, 5, 17, 12, 0, tzinfo=UTC),
                last_crawl_status="failed",
                crawl_state={
                    "circuit_breaker": {
                        "state": "open",
                        "reopen_at": "2026-05-17T13:00:00+00:00",
                    },
                    "retry": {
                        "consecutive_failures": 2,
                        "next_retry_at": "2026-05-17T13:30:00+00:00",
                    },
                },
            )
        ],
        as_of=datetime(2026, 5, 17, 13, 1, tzinfo=UTC),
    )

    assert due_sources == []


def test_runtime_source_record_round_trips_crawl_state_mapping() -> None:
    record = RuntimeSourceRecord(
        id="src-1",
        name="Example",
        crawl_state={"rss": {"feed_etag": "etag-1"}},
    )

    assert record.crawl_state["rss"]["feed_etag"] == "etag-1"


def test_load_runtime_source_seed_returns_source_dicts() -> None:
    records = load_runtime_source_seed()

    assert isinstance(records, list)
    assert records
    assert isinstance(records[0], dict)
    assert {"name", "base_url", "crawl_method"}.issubset(records[0])


def test_acquire_dispatch_lease_returns_false_when_unexpired_lease_exists(tmp_path: Path) -> None:
    session = _build_lease_session(tmp_path)
    expires_at = datetime.now(UTC) + timedelta(minutes=30)
    session.add(
        RuntimeDispatchLeaseModel(
            lease_key="crawl-dispatch",
            owner="worker-1",
            expires_at=expires_at,
        )
    )
    session.commit()

    acquired = acquire_dispatch_lease(
        session,
        lease_key="crawl-dispatch",
        owner="worker-2",
        expires_at=expires_at + timedelta(minutes=30),
    )

    assert acquired is False


def test_acquire_dispatch_lease_writes_row_when_lease_missing(tmp_path: Path) -> None:
    session = _build_lease_session(tmp_path)
    expires_at = datetime.now(UTC) + timedelta(minutes=30)

    acquired = acquire_dispatch_lease(
        session,
        lease_key="crawl-dispatch",
        owner="worker-1",
        expires_at=expires_at,
    )

    stored = session.get(RuntimeDispatchLeaseModel, "crawl-dispatch")

    assert acquired is True
    assert stored is not None
    assert stored.owner == "worker-1"
    assert stored.expires_at == expires_at.replace(tzinfo=None)


def test_acquire_dispatch_lease_replaces_expired_lease(tmp_path: Path) -> None:
    session = _build_lease_session(tmp_path)
    original_acquired_at = datetime.now(UTC) - timedelta(hours=1)
    session.add(
        RuntimeDispatchLeaseModel(
            lease_key="crawl-dispatch",
            owner="worker-1",
            acquired_at=original_acquired_at,
            expires_at=datetime.now(UTC) - timedelta(minutes=30),
        )
    )
    session.commit()

    acquired = acquire_dispatch_lease(
        session,
        lease_key="crawl-dispatch",
        owner="worker-2",
        expires_at=datetime.now(UTC) + timedelta(minutes=30),
    )

    stored = session.get(RuntimeDispatchLeaseModel, "crawl-dispatch")

    assert acquired is True
    assert stored is not None
    assert stored.owner == "worker-2"
    assert stored.acquired_at > original_acquired_at.replace(tzinfo=None)


def test_acquire_dispatch_lease_returns_false_when_insert_race_hits_integrity_error() -> None:
    session = _IntegrityRaceSession()

    acquired = acquire_dispatch_lease(
        session,
        lease_key="crawl-dispatch",
        owner="worker-1",
        expires_at=datetime.now(UTC) + timedelta(minutes=30),
    )

    assert acquired is False
    assert session.rollback_called is True
    assert session.commit_called is True


def test_acquire_dispatch_lease_replaces_expired_lease_only_after_expiry(tmp_path: Path) -> None:
    session = _build_lease_session(tmp_path)
    now = datetime.now(UTC)
    session.add(
        RuntimeDispatchLeaseModel(
            lease_key="crawl-source:src-1",
            owner="worker-1",
            acquired_at=now - timedelta(minutes=20),
            expires_at=now + timedelta(minutes=10),
        )
    )
    session.commit()

    acquired = acquire_dispatch_lease(
        session,
        lease_key="crawl-source:src-1",
        owner="worker-2",
        expires_at=now + timedelta(minutes=30),
    )

    assert acquired is False
    stored = session.get(RuntimeDispatchLeaseModel, "crawl-source:src-1")
    assert stored is not None
    assert stored.owner == "worker-1"


def _build_lease_session(tmp_path: Path) -> Session:
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'lease.db'}", future=True)
    with engine.begin() as connection:
        connection.exec_driver_sql(f"ATTACH DATABASE '{tmp_path / 'policy_runtime.db'}' AS policy_runtime")
    Base.metadata.create_all(engine, tables=[RuntimeDispatchLeaseModel.__table__])
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, class_=Session)
    return session_factory()


class _IntegrityRaceSession:
    def __init__(self) -> None:
        self.rollback_called = False
        self.commit_called = False

    def execute(self, *args, **kwargs):  # pragma: no cover - exercised via acquire_dispatch_lease
        class _Result:
            rowcount = 0

        return _Result()

    def add(self, _row: object) -> None:
        pass

    def commit(self) -> None:
        self.commit_called = True
        raise IntegrityError("insert", {}, Exception("duplicate key"))

    def rollback(self) -> None:
        self.rollback_called = True
