from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from policy_runtime.app import cli
from policy_runtime.app.workers import runtime_celery, tasks
from policy_runtime.infrastructure.db.base import Base
from policy_runtime.infrastructure.db.models.notifications import (
    NotificationReceiptStateModel,
    NotificationSendModel,
)
from policy_runtime.runtime.notifications.service import NotificationRequest, NotificationService
from policy_runtime.runtime.operations import breaking_news


class FakeNotificationService:
    def __init__(self) -> None:
        self.requests: list[NotificationRequest] = []

    def send_notification(self, request: NotificationRequest):
        self.requests.append(request)
        return SimpleNamespace(notification_id="notif-1", group_message_id="msg-1", receipts=[])


def _session_factory(tmp_path: Path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'notifications.db'}", future=True)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            f"ATTACH DATABASE '{tmp_path / 'policy_insight.db'}' AS policy_insight"
        )
    Base.metadata.create_all(
        bind=engine,
        tables=[
            NotificationSendModel.__table__,
            NotificationReceiptStateModel.__table__,
        ],
    )
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, class_=Session)


def test_breaking_news_scan_sends_group_and_dm_targets(monkeypatch) -> None:
    captured = {}

    class FakeSubstrate:
        def list_recent_policy_events_by_countries(
            self,
            *,
            country_codes: list[str],
            limit: int,
        ) -> list[dict[str, str]]:
            captured["country_codes"] = country_codes
            captured["limit"] = limit
            return [
                {
                    "event_id": "evt-ng-1",
                    "country": "NG",
                    "title": "Nigeria introduces new gaming tax order",
                    "summary": "尼日利亚博彩监管发布新的税务和合规要求，运营商需要立即检查牌照与申报义务。",
                    "source_url": "https://example.com/ng/tax-order",
                    "source_name": "National Lottery Commission",
                    "published_at": "2026-05-24 10:00:00+00:00",
                }
            ]

    fake_service = FakeNotificationService()
    monkeypatch.setattr(breaking_news, "get_policy_substrate_adapter", lambda: FakeSubstrate(), raising=False)
    monkeypatch.setattr(breaking_news, "build_notification_service", lambda: fake_service, raising=False)
    monkeypatch.setattr(breaking_news, "_acquire_breaking_news_scan_lease", lambda settings: True, raising=False)
    monkeypatch.setattr(
        breaking_news,
        "RuntimeSettings",
        SimpleNamespace(
            from_env=lambda: SimpleNamespace(
                breaking_news_scan_interval_seconds=3600,
                breaking_news_lookback_hours=48,
                breaking_news_scan_limit=200,
                breaking_news_group_targets=["oc_group_a"],
                breaking_news_dm_targets=["ou_dm_1"],
                breaking_news_dm_target_type="user_id",
                notification_group_default_targets=[],
                notification_default_targets=[],
                daily_briefing_dispatch_receipt_target_id="",
                daily_briefing_dispatch_receipt_target_type="open_id",
            )
        ),
        raising=False,
    )

    result = breaking_news.scan_runtime_breaking_news(country_codes=["NG"])

    assert captured == {"country_codes": ["NG"], "limit": 200}
    assert result["scanned_count"] == 1
    assert result["candidate_count"] == 1
    assert result["sent_count"] == 1
    assert result["skipped_duplicate_count"] == 0
    assert result["failed_count"] == 0
    assert result["target_counts"] == {"group": 1, "dm": 1}
    assert result["preview_titles"] == ["Nigeria introduces new gaming tax order"]
    request = fake_service.requests[0]
    assert request.notification_key == "breaking-news"
    assert request.group_chat_id == "oc_group_a"
    assert [recipient.user_id for recipient in request.recipients] == ["ou_dm_1"]
    assert request.body.startswith("突发博彩政策动态")
    assert "核心事实" in request.body
    assert "原文链接" in request.body


def test_breaking_news_scan_skips_duplicate_source_ref(monkeypatch, tmp_path: Path) -> None:
    session_factory = _session_factory(tmp_path)
    fake_service = FakeNotificationService()

    class FakeSubstrate:
        def list_recent_policy_events_by_countries(
            self,
            *,
            country_codes: list[str],
            limit: int,
        ) -> list[dict[str, str]]:
            return [
                {
                    "event_id": "evt-ng-1",
                    "country": "NG",
                    "title": "Nigeria introduces new gaming tax order",
                    "summary": "尼日利亚博彩监管发布新的税务和合规要求，运营商需要立即检查牌照与申报义务。",
                    "source_url": "https://example.com/ng/tax-order",
                    "source_name": "National Lottery Commission",
                    "published_at": "2026-05-24 10:00:00+00:00",
                }
            ]

    with session_factory() as session:
        session.add(
            NotificationSendModel(
                notification_id="notif-existing",
                notification_key="breaking-news",
                notification_type="manual",
                requires_receipt=True,
                importance_reason="matched:breaking-news",
                title="Existing",
                body="Existing",
                body_payload_json="{}",
                group_receive_id="oc_group_a",
                group_receive_id_type="chat_id",
                group_message_id="msg-existing",
                delivery_status="sent",
                receipt_status="pending",
                trace_id="",
                source_kind="worker",
                source_ref="runtime-breaking-news:evt-ng-1",
                last_error="",
            )
        )
        session.commit()

    monkeypatch.setattr(breaking_news, "SessionLocal", lambda: session_factory(), raising=False)
    monkeypatch.setattr(breaking_news, "get_policy_substrate_adapter", lambda: FakeSubstrate(), raising=False)
    monkeypatch.setattr(breaking_news, "build_notification_service", lambda: fake_service, raising=False)
    monkeypatch.setattr(breaking_news, "_acquire_breaking_news_scan_lease", lambda settings: True, raising=False)
    monkeypatch.setattr(
        breaking_news,
        "RuntimeSettings",
        SimpleNamespace(
            from_env=lambda: SimpleNamespace(
                breaking_news_scan_interval_seconds=3600,
                breaking_news_lookback_hours=48,
                breaking_news_scan_limit=200,
                breaking_news_group_targets=["oc_group_a"],
                breaking_news_dm_targets=[],
                breaking_news_dm_target_type="user_id",
                notification_group_default_targets=[],
                notification_default_targets=[],
                daily_briefing_dispatch_receipt_target_id="",
                daily_briefing_dispatch_receipt_target_type="open_id",
            )
        ),
        raising=False,
    )

    result = breaking_news.scan_runtime_breaking_news(country_codes=["NG"])

    assert result["scanned_count"] == 1
    assert result["candidate_count"] == 0
    assert result["sent_count"] == 0
    assert result["skipped_duplicate_count"] == 1
    assert fake_service.requests == []


def test_breaking_news_scan_retries_partial_failure_source_ref(monkeypatch, tmp_path: Path) -> None:
    session_factory = _session_factory(tmp_path)
    fake_service = FakeNotificationService()

    class FakeSubstrate:
        def list_recent_policy_events_by_countries(
            self,
            *,
            country_codes: list[str],
            limit: int,
        ) -> list[dict[str, str]]:
            return [
                {
                    "event_id": "evt-ng-1",
                    "country": "NG",
                    "title": "Nigeria introduces new gaming tax order",
                    "summary": "尼日利亚博彩监管发布新的税务和合规要求，运营商需要立即检查牌照与申报义务。",
                    "source_url": "https://example.com/ng/tax-order",
                    "source_name": "National Lottery Commission",
                    "published_at": "2026-05-24 10:00:00+00:00",
                }
            ]

    with session_factory() as session:
        session.add(
            NotificationSendModel(
                notification_id="notif-existing",
                notification_key="breaking-news",
                notification_type="manual",
                requires_receipt=True,
                importance_reason="matched:breaking-news",
                title="Existing",
                body="Existing",
                body_payload_json="{}",
                group_receive_id="oc_group_a",
                group_receive_id_type="chat_id",
                group_message_id="msg-existing",
                delivery_status="partial_failure",
                receipt_status="pending",
                trace_id="",
                source_kind="worker",
                source_ref="runtime-breaking-news:evt-ng-1",
                last_error="RuntimeError: dm send failed",
            )
        )
        session.commit()

    monkeypatch.setattr(breaking_news, "SessionLocal", lambda: session_factory(), raising=False)
    monkeypatch.setattr(breaking_news, "get_policy_substrate_adapter", lambda: FakeSubstrate(), raising=False)
    monkeypatch.setattr(breaking_news, "build_notification_service", lambda: fake_service, raising=False)
    monkeypatch.setattr(breaking_news, "_acquire_breaking_news_scan_lease", lambda settings: True, raising=False)
    monkeypatch.setattr(
        breaking_news,
        "RuntimeSettings",
        SimpleNamespace(
            from_env=lambda: SimpleNamespace(
                breaking_news_scan_interval_seconds=3600,
                breaking_news_lookback_hours=48,
                breaking_news_scan_limit=200,
                breaking_news_group_targets=["oc_group_a"],
                breaking_news_dm_targets=["ou_dm_1"],
                breaking_news_dm_target_type="open_id",
                notification_group_default_targets=[],
                notification_default_targets=[],
                daily_briefing_dispatch_receipt_target_id="",
                daily_briefing_dispatch_receipt_target_type="open_id",
            )
        ),
        raising=False,
    )

    result = breaking_news.scan_runtime_breaking_news(country_codes=["NG"])

    assert result["candidate_count"] == 1
    assert result["sent_count"] == 1
    assert result["skipped_duplicate_count"] == 0
    assert [request.group_chat_id for request in fake_service.requests] == ["oc_group_a"]


def test_breaking_news_scan_retries_missing_dm_for_existing_group_send(
    monkeypatch,
    tmp_path: Path,
) -> None:
    session_factory = _session_factory(tmp_path)
    fake_service = FakeNotificationService()

    class FakeSubstrate:
        def list_recent_policy_events_by_countries(
            self,
            *,
            country_codes: list[str],
            limit: int,
        ) -> list[dict[str, str]]:
            return [
                {
                    "event_id": "evt-ng-1",
                    "country": "NG",
                    "title": "Nigeria introduces new gaming tax order",
                    "summary": "尼日利亚博彩监管发布新的税务和合规要求，运营商需要立即检查牌照与申报义务。",
                    "source_url": "https://example.com/ng/tax-order",
                    "source_name": "National Lottery Commission",
                    "published_at": "2026-05-24 10:00:00+00:00",
                }
            ]

    with session_factory() as session:
        session.add(
            NotificationSendModel(
                notification_id="notif-existing",
                notification_key="breaking-news",
                notification_type="manual",
                requires_receipt=True,
                importance_reason="matched:breaking-news",
                title="Existing",
                body="Existing",
                body_payload_json="{}",
                group_receive_id="oc_group_a",
                group_receive_id_type="chat_id",
                group_message_id="msg-existing",
                delivery_status="sent",
                receipt_status="not_required",
                trace_id="",
                source_kind="worker",
                source_ref="runtime-breaking-news:evt-ng-1",
                last_error="",
            )
        )
        session.commit()

    monkeypatch.setattr(breaking_news, "SessionLocal", lambda: session_factory(), raising=False)
    monkeypatch.setattr(breaking_news, "get_policy_substrate_adapter", lambda: FakeSubstrate(), raising=False)
    monkeypatch.setattr(breaking_news, "build_notification_service", lambda: fake_service, raising=False)
    monkeypatch.setattr(breaking_news, "_acquire_breaking_news_scan_lease", lambda settings: True, raising=False)
    monkeypatch.setattr(
        breaking_news,
        "RuntimeSettings",
        SimpleNamespace(
            from_env=lambda: SimpleNamespace(
                breaking_news_scan_interval_seconds=3600,
                breaking_news_lookback_hours=48,
                breaking_news_scan_limit=200,
                breaking_news_group_targets=["oc_group_a"],
                breaking_news_dm_targets=["ou_dm_1"],
                breaking_news_dm_target_type="open_id",
                notification_group_default_targets=[],
                notification_default_targets=[],
                daily_briefing_dispatch_receipt_target_id="",
                daily_briefing_dispatch_receipt_target_type="open_id",
            )
        ),
        raising=False,
    )

    result = breaking_news.scan_runtime_breaking_news(country_codes=["NG"])

    assert result["candidate_count"] == 1
    assert result["sent_count"] == 1
    assert [request.group_chat_id for request in fake_service.requests] == ["oc_group_a"]
    assert [recipient.user_id for recipient in fake_service.requests[0].recipients] == ["ou_dm_1"]


def test_breaking_news_scan_skips_when_existing_send_has_dm_receipt_state(
    monkeypatch,
    tmp_path: Path,
) -> None:
    session_factory = _session_factory(tmp_path)
    fake_service = FakeNotificationService()

    class FakeSubstrate:
        def list_recent_policy_events_by_countries(
            self,
            *,
            country_codes: list[str],
            limit: int,
        ) -> list[dict[str, str]]:
            return [
                {
                    "event_id": "evt-ng-1",
                    "country": "NG",
                    "title": "Nigeria introduces new gaming tax order",
                    "summary": "尼日利亚博彩监管发布新的税务和合规要求，运营商需要立即检查牌照与申报义务。",
                    "source_url": "https://example.com/ng/tax-order",
                    "source_name": "National Lottery Commission",
                    "published_at": "2026-05-24 10:00:00+00:00",
                }
            ]

    with session_factory() as session:
        send = NotificationSendModel(
            notification_id="notif-existing",
            notification_key="breaking-news",
            notification_type="manual",
            requires_receipt=True,
            importance_reason="matched:breaking-news",
            title="Existing",
            body="Existing",
            body_payload_json="{}",
            group_receive_id="oc_group_a",
            group_receive_id_type="chat_id",
            group_message_id="msg-existing",
            delivery_status="sent",
            receipt_status="pending",
            trace_id="",
            source_kind="worker",
            source_ref="runtime-breaking-news:evt-ng-1",
            last_error="",
        )
        session.add(send)
        session.flush()
        session.add(
            NotificationReceiptStateModel(
                notification_send_id=send.id,
                notification_id="notif-existing",
                notification_key="breaking-news",
                user_id="ou_dm_1",
                user_name="PotatoPotato",
                receive_id_type="open_id",
                message_id="msg-dm-existing",
                state="pending",
                receipt_at=None,
                remind_count=0,
                last_reminded_at=None,
                last_error="",
            )
        )
        session.commit()

    monkeypatch.setattr(breaking_news, "SessionLocal", lambda: session_factory(), raising=False)
    monkeypatch.setattr(breaking_news, "get_policy_substrate_adapter", lambda: FakeSubstrate(), raising=False)
    monkeypatch.setattr(breaking_news, "build_notification_service", lambda: fake_service, raising=False)
    monkeypatch.setattr(breaking_news, "_acquire_breaking_news_scan_lease", lambda settings: True, raising=False)
    monkeypatch.setattr(
        breaking_news,
        "RuntimeSettings",
        SimpleNamespace(
            from_env=lambda: SimpleNamespace(
                breaking_news_scan_interval_seconds=3600,
                breaking_news_lookback_hours=48,
                breaking_news_scan_limit=200,
                breaking_news_group_targets=["oc_group_a"],
                breaking_news_dm_targets=["ou_dm_1"],
                breaking_news_dm_target_type="open_id",
                notification_group_default_targets=[],
                notification_default_targets=[],
                daily_briefing_dispatch_receipt_target_id="",
                daily_briefing_dispatch_receipt_target_type="open_id",
            )
        ),
        raising=False,
    )

    result = breaking_news.scan_runtime_breaking_news(country_codes=["NG"])

    assert result["candidate_count"] == 0
    assert result["sent_count"] == 0
    assert result["skipped_duplicate_count"] == 1
    assert fake_service.requests == []


def test_breaking_news_scan_falls_back_to_daily_receipt_target_for_dm(monkeypatch) -> None:
    fake_service = FakeNotificationService()

    class FakeSubstrate:
        def list_recent_policy_events_by_countries(
            self,
            *,
            country_codes: list[str],
            limit: int,
        ) -> list[dict[str, str]]:
            return [
                {
                    "event_id": "evt-ng-2",
                    "country": "NG",
                    "title": "Nigeria enforces new gambling licensing rule",
                    "summary": "尼日利亚博彩监管强化牌照执法与合规检查。",
                    "source_url": "https://example.com/ng/licensing-rule",
                    "source_name": "National Lottery Commission",
                    "published_at": "2026-05-24 10:00:00+00:00",
                }
            ]

    monkeypatch.setattr(breaking_news, "get_policy_substrate_adapter", lambda: FakeSubstrate(), raising=False)
    monkeypatch.setattr(breaking_news, "build_notification_service", lambda: fake_service, raising=False)
    monkeypatch.setattr(breaking_news, "_acquire_breaking_news_scan_lease", lambda settings: True, raising=False)
    monkeypatch.setattr(
        breaking_news,
        "RuntimeSettings",
        SimpleNamespace(
            from_env=lambda: SimpleNamespace(
                breaking_news_scan_interval_seconds=3600,
                breaking_news_lookback_hours=48,
                breaking_news_scan_limit=200,
                breaking_news_group_targets=["oc_group_a"],
                breaking_news_dm_targets=[],
                breaking_news_dm_target_type="user_id",
                notification_group_default_targets=[],
                notification_default_targets=[],
                daily_briefing_dispatch_receipt_target_id="ou_dispatch_owner",
                daily_briefing_dispatch_receipt_target_type="open_id",
            )
        ),
        raising=False,
    )

    result = breaking_news.scan_runtime_breaking_news(country_codes=["NG"])

    assert result["target_counts"] == {"group": 1, "dm": 1}
    assert [recipient.user_id for recipient in fake_service.requests[0].recipients] == [
        "ou_dispatch_owner"
    ]
    assert fake_service.requests[0].recipients[0].receive_id_type == "open_id"


def test_breaking_news_scan_sends_dm_once_when_multiple_groups_configured(monkeypatch) -> None:
    fake_service = FakeNotificationService()

    class FakeSubstrate:
        def list_recent_policy_events_by_countries(
            self,
            *,
            country_codes: list[str],
            limit: int,
        ) -> list[dict[str, str]]:
            return [
                {
                    "event_id": "evt-ng-3",
                    "country": "NG",
                    "title": "Nigeria announces new gaming advertising compliance rule",
                    "summary": "尼日利亚博彩监管发布广告合规与执法要求，运营商需要检查投放审批流程。",
                    "source_url": "https://example.com/ng/ad-compliance",
                    "source_name": "Advertising Regulatory Council",
                    "published_at": "2026-05-24 10:00:00+00:00",
                }
            ]

    monkeypatch.setattr(breaking_news, "get_policy_substrate_adapter", lambda: FakeSubstrate(), raising=False)
    monkeypatch.setattr(breaking_news, "build_notification_service", lambda: fake_service, raising=False)
    monkeypatch.setattr(breaking_news, "_acquire_breaking_news_scan_lease", lambda settings: True, raising=False)
    monkeypatch.setattr(
        breaking_news,
        "RuntimeSettings",
        SimpleNamespace(
            from_env=lambda: SimpleNamespace(
                breaking_news_scan_interval_seconds=3600,
                breaking_news_lookback_hours=48,
                breaking_news_scan_limit=200,
                breaking_news_group_targets=["oc_group_a", "oc_group_b"],
                breaking_news_dm_targets=["ou_dm_1"],
                breaking_news_dm_target_type="open_id",
                notification_group_default_targets=[],
                notification_default_targets=[],
                daily_briefing_dispatch_receipt_target_id="",
                daily_briefing_dispatch_receipt_target_type="open_id",
            )
        ),
        raising=False,
    )

    result = breaking_news.scan_runtime_breaking_news(country_codes=["NG"])

    assert result["sent_count"] == 2
    assert [request.group_chat_id for request in fake_service.requests] == ["oc_group_a", "oc_group_b"]
    assert [[recipient.user_id for recipient in request.recipients] for request in fake_service.requests] == [
        ["ou_dm_1"],
        [],
    ]


def test_breaking_news_scan_infers_open_id_for_ou_dm_target(monkeypatch) -> None:
    fake_service = FakeNotificationService()

    class FakeSubstrate:
        def list_recent_policy_events_by_countries(
            self,
            *,
            country_codes: list[str],
            limit: int,
        ) -> list[dict[str, str]]:
            return [
                {
                    "event_id": "evt-ng-4",
                    "country": "NG",
                    "title": "Nigeria enforces new gambling licensing compliance rule",
                    "summary": "尼日利亚博彩监管强化牌照合规与执法检查。",
                    "source_url": "https://example.com/ng/licensing-compliance",
                    "source_name": "National Lottery Commission",
                    "published_at": "2026-05-24 10:00:00+00:00",
                }
            ]

    monkeypatch.setattr(breaking_news, "get_policy_substrate_adapter", lambda: FakeSubstrate(), raising=False)
    monkeypatch.setattr(breaking_news, "build_notification_service", lambda: fake_service, raising=False)
    monkeypatch.setattr(breaking_news, "_acquire_breaking_news_scan_lease", lambda settings: True, raising=False)
    monkeypatch.setattr(
        breaking_news,
        "RuntimeSettings",
        SimpleNamespace(
            from_env=lambda: SimpleNamespace(
                breaking_news_scan_interval_seconds=3600,
                breaking_news_lookback_hours=48,
                breaking_news_scan_limit=200,
                breaking_news_group_targets=["oc_group_a"],
                breaking_news_dm_targets=["ou_dm_1"],
                breaking_news_dm_target_type="user_id",
                notification_group_default_targets=[],
                notification_default_targets=[],
                daily_briefing_dispatch_receipt_target_id="",
                daily_briefing_dispatch_receipt_target_type="open_id",
            )
        ),
        raising=False,
    )

    result = breaking_news.scan_runtime_breaking_news(country_codes=["NG"])

    assert result["target_counts"] == {"group": 1, "dm": 1}
    assert fake_service.requests[0].recipients[0].receive_id_type == "open_id"


def test_breaking_news_scan_skips_when_scan_lease_is_held(monkeypatch) -> None:
    class FakeSubstrate:
        def list_recent_policy_events_by_countries(
            self,
            *,
            country_codes: list[str],
            limit: int,
        ) -> list[dict[str, str]]:
            raise AssertionError("scan should not query events when lease is held")

    monkeypatch.setattr(breaking_news, "get_policy_substrate_adapter", lambda: FakeSubstrate(), raising=False)
    monkeypatch.setattr(breaking_news, "_acquire_breaking_news_scan_lease", lambda settings: False, raising=False)
    monkeypatch.setattr(
        breaking_news,
        "RuntimeSettings",
        SimpleNamespace(
            from_env=lambda: SimpleNamespace(
                breaking_news_scan_interval_seconds=3600,
                breaking_news_lookback_hours=48,
                breaking_news_scan_limit=200,
                breaking_news_group_targets=["oc_group_a"],
                breaking_news_dm_targets=["ou_dm_1"],
                breaking_news_dm_target_type="open_id",
                notification_group_default_targets=[],
                notification_default_targets=[],
                daily_briefing_dispatch_receipt_target_id="",
                daily_briefing_dispatch_receipt_target_type="open_id",
            )
        ),
        raising=False,
    )

    result = breaking_news.scan_runtime_breaking_news(country_codes=["NG"])

    assert result == {
        "scanned_count": 0,
        "candidate_count": 0,
        "sent_count": 0,
        "skipped_duplicate_count": 0,
        "failed_count": 0,
        "skipped_reason": "scan lease is held by another worker",
        "target_counts": {"group": 0, "dm": 0},
        "preview_titles": [],
    }


def test_runtime_celery_schedule_includes_breaking_news_scan(monkeypatch) -> None:
    settings = SimpleNamespace(redis_url="redis://example.com:6379/0", breaking_news_scan_interval_seconds=1800)
    monkeypatch.setattr(runtime_celery, "RuntimeSettings", SimpleNamespace(from_env=lambda: settings), raising=False)
    monkeypatch.setattr(runtime_celery, "bootstrap_runtime_crawling", lambda settings=None: {"ok": True}, raising=False)

    app = runtime_celery.create_runtime_celery_app(settings=settings)

    assert "runtime-breaking-news-scan" in app.conf.beat_schedule
    assert app.conf.beat_schedule["runtime-breaking-news-scan"]["task"] == "policy_runtime.runtime.operations.breaking_news_scan"


def test_runtime_task_registration_includes_breaking_news_scan(monkeypatch) -> None:
    registered = tasks.register_tasks()

    assert tasks.run_runtime_breaking_news_scan in registered


def test_cli_breaking_news_scan_invokes_runtime_operation(monkeypatch, capsys) -> None:
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(
        cli,
        "run_runtime_breaking_news_scan",
        lambda *, country_codes, scan_limit: calls.append(
            {"country_codes": country_codes, "scan_limit": scan_limit}
        )
        or {"scanned_count": 1},
        raising=False,
    )

    exit_code = cli.main(["breaking-news-scan", "--country", "NG", "--scan-limit", "12"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert calls == [{"country_codes": ["NG"], "scan_limit": 12}]
    assert "scanned_count" in captured.out


def test_notification_service_treats_breaking_news_as_important_by_default(tmp_path: Path) -> None:
    session_factory = _session_factory(tmp_path)
    client = SimpleNamespace(send_card=lambda *args, **kwargs: {"message_id": "msg-1"})
    service = NotificationService(session_factory=session_factory, lark_client=client)

    result = service.send_notification(
        NotificationRequest(
            notification_key="breaking-news",
            title="突发监管动态",
            body="突发博彩政策动态\n\n核心事实\n- 示例",
            group_chat_id="oc_group_a",
            recipients=[],
        )
    )

    assert result.group_message_id == "msg-1"
