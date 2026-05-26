from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from policy_runtime.runtime.operations import service as operations_service
from policy_runtime.app.workers import tasks


def test_generate_runtime_latest_push_uses_runtime_owned_delivery(monkeypatch) -> None:
    calls: dict[str, object] = {}

    class FakeSubstrate:
        def list_recent_policy_events_by_countries(
            self,
            *,
            country_codes: list[str],
            limit: int,
        ) -> list[dict[str, str]]:
            calls["substrate"] = {
                "country_codes": country_codes,
                "limit": limit,
            }
            return [
                {
                    "event_id": "evt-tz-1",
                    "country": "TZ",
                    "title": "Tanzania licensing notice",
                    "summary": "坦桑尼亚发布新的牌照动态。",
                    "source_url": "https://example.com/tz/licensing",
                    "source_name": "Gaming Board of Tanzania",
                    "published_at": "2026-05-18 10:00:00+00:00",
                },
                {
                    "event_id": "evt-ng-1",
                    "country": "NG",
                    "title": "Nigeria tax update",
                    "summary": "尼日利亚更新博彩税务口径。",
                    "source_url": "https://example.com/ng/tax",
                    "source_name": "Lagos State Lotteries and Gaming Authority",
                    "published_at": "2026-05-18 09:00:00+00:00",
                },
            ]

    class FakeNotificationService:
        def send_notification(self, request):
            calls["notification_request"] = request
            return SimpleNamespace(
                notification_id="notif-runtime-1",
                group_message_id="msg-runtime-1",
                receipts=[],
            )

    monkeypatch.setattr(
        operations_service,
        "get_policy_substrate_adapter",
        lambda: FakeSubstrate(),
        raising=False,
    )
    monkeypatch.setattr(
        operations_service,
        "build_notification_service",
        lambda: FakeNotificationService(),
        raising=False,
    )

    result = operations_service.generate_runtime_latest_push(
        chat_id="oc_group_runtime",
        countries=["TZ", "NG"],
        scan_limit=120,
    )

    assert calls["substrate"] == {
        "country_codes": ["TZ", "NG"],
        "limit": 120,
    }
    request = calls["notification_request"]
    assert request.notification_key == "generated_latest_push"
    assert request.title == "每日简报"
    assert request.group_chat_id == "oc_group_runtime"
    assert request.recipients == []
    assert "Tanzania licensing notice" in request.body
    assert "Nigeria tax update" in request.body
    assert result["sent"] is True
    assert result["delivery_mode"] == "runtime_notification"
    assert result["chat_id"] == "oc_group_runtime"
    assert result["message_id"] == "msg-runtime-1"
    assert result["item_count"] == 2
    assert result["target_ids"] == ["oc_group_runtime"]
    assert len(result["items"]) == 2


def test_generate_runtime_latest_push_uses_default_group_targets(monkeypatch) -> None:
    calls: list[str] = []

    class FakeSubstrate:
        def list_recent_policy_events_by_countries(
            self,
            *,
            country_codes: list[str],
            limit: int,
        ) -> list[dict[str, str]]:
            return [
                {
                    "event_id": "evt-tz-1",
                    "country": "TZ",
                    "title": "Tanzania licensing notice",
                    "summary": "坦桑尼亚发布新的牌照动态。",
                    "source_url": "https://example.com/tz/licensing",
                    "source_name": "Gaming Board of Tanzania",
                    "published_at": "2026-05-18 10:00:00+00:00",
                }
            ]

    class FakeNotificationService:
        def send_notification(self, request):
            calls.append(request.group_chat_id)
            return SimpleNamespace(
                notification_id=f"notif-{len(calls)}",
                group_message_id=f"msg-{len(calls)}",
                receipts=[],
            )

    monkeypatch.setattr(
        operations_service,
        "RuntimeSettings",
        SimpleNamespace(
            from_env=lambda: SimpleNamespace(
                notification_group_default_targets=["oc_group_1", "oc_group_2"],
                notification_default_targets=["5bg6476c"],
            )
        ),
        raising=False,
    )
    monkeypatch.setattr(
        operations_service,
        "get_policy_substrate_adapter",
        lambda: FakeSubstrate(),
        raising=False,
    )
    monkeypatch.setattr(
        operations_service,
        "build_notification_service",
        lambda: FakeNotificationService(),
        raising=False,
    )

    result = operations_service.generate_runtime_latest_push(
        countries=["TZ"],
        scan_limit=20,
    )

    assert calls == ["oc_group_1", "oc_group_2"]
    assert result["target_ids"] == ["oc_group_1", "oc_group_2"]
    assert len(result["deliveries"]) == 2


def test_generate_runtime_latest_push_uses_watch_items_when_no_recent_news(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class FakeSubstrate:
        def list_recent_policy_events_by_countries(
            self,
            *,
            country_codes: list[str],
            limit: int,
        ) -> list[dict[str, str]]:
            return [
                {
                    "event_id": "evt-tz-1",
                    "country": "TZ",
                    "title": "Tanzania licensing pause remains in effect",
                    "summary": "坦桑尼亚继续执行新的牌照暂停要求，市场进入节奏仍需观察。",
                    "source_url": "https://example.com/tz/licensing-pause",
                    "source_name": "Gaming Board of Tanzania",
                    "published_at": "2026-05-18 10:00:00+00:00",
                },
                {
                    "event_id": "evt-ng-1",
                    "country": "NG",
                    "title": "Nigeria central gaming bill still pending",
                    "summary": "尼日利亚中央博彩法案暂无新增动作，但仍影响后续税务与监管框架判断。",
                    "source_url": "https://example.com/ng/bill",
                    "source_name": "Gaming Authority Watch",
                    "published_at": "2026-05-12 09:00:00+00:00",
                },
            ]

    class FakeNotificationService:
        def send_notification(self, request):
            captured["body"] = request.body
            return SimpleNamespace(
                notification_id="notif-runtime-quiet-1",
                group_message_id="msg-runtime-quiet-1",
                receipts=[],
            )

    monkeypatch.setattr(
        operations_service,
        "_latest_push_now",
        lambda: datetime(2026, 5, 20, 12, 0, tzinfo=UTC),
        raising=False,
    )
    monkeypatch.setattr(
        operations_service,
        "get_policy_substrate_adapter",
        lambda: FakeSubstrate(),
        raising=False,
    )
    monkeypatch.setattr(
        operations_service,
        "build_notification_service",
        lambda: FakeNotificationService(),
        raising=False,
    )

    result = operations_service.generate_runtime_latest_push(
        chat_id="oc_group_runtime",
        countries=["TZ", "NG"],
        scan_limit=20,
    )

    body = str(captured["body"])
    assert result["sent"] is True
    assert result["item_count"] == 2
    assert "今日判断" in body
    assert "过去24小时未发现高信号新增政策、监管或市场事件" in body
    assert "仍需关注" in body
    assert "Tanzania licensing pause remains in effect" in body
    assert "Nigeria central gaming bill still pending" in body
    assert "数据异常" not in body


def test_generate_runtime_latest_push_cleans_raw_event_summary_copy(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class FakeSubstrate:
        def list_recent_policy_events_by_countries(
            self,
            *,
            country_codes: list[str],
            limit: int,
        ) -> list[dict[str, str]]:
            return [
                {
                    "event_id": "evt-tz-1",
                    "country": "TZ",
                    "title": "GBT | Suspension on Issuance of New Slot Machine/Route Operation Licenses",
                    "summary": (
                        "坦桑尼亚 博彩政策事件：综合 1 个来源判断，此事件属于牌照调整；"
                        "主要发布/牵头机构为 The Gaming Board；Tier-1 影响评级为严重；"
                        "关键词包括 gaming, regulatory, license, suspension."
                    ),
                    "source_url": "https://example.com/tz/license-suspension",
                    "source_name": "Gaming Board of Tanzania",
                    "published_at": "2026-05-18 10:00:00+00:00",
                }
            ]

    class FakeNotificationService:
        def send_notification(self, request):
            captured["body"] = request.body
            return SimpleNamespace(
                notification_id="notif-runtime-clean-1",
                group_message_id="msg-runtime-clean-1",
                receipts=[],
            )

    monkeypatch.setattr(
        operations_service,
        "_latest_push_now",
        lambda: datetime(2026, 5, 20, 12, 0, tzinfo=UTC),
        raising=False,
    )
    monkeypatch.setattr(
        operations_service,
        "get_policy_substrate_adapter",
        lambda: FakeSubstrate(),
        raising=False,
    )
    monkeypatch.setattr(
        operations_service,
        "build_notification_service",
        lambda: FakeNotificationService(),
        raising=False,
    )

    result = operations_service.generate_runtime_latest_push(
        chat_id="oc_group_runtime",
        countries=["TZ"],
        scan_limit=20,
    )

    body = str(captured["body"])
    assert result["item_count"] == 1
    assert "博彩政策事件：综合 1 个来源判断" not in body
    assert "关键词包括" not in body
    assert "牌照调整" in body
    assert "主要机构为 The Gaming Board" in body


def test_generate_runtime_latest_push_flags_data_anomaly_when_no_items(monkeypatch) -> None:
    calls: list[str] = []
    captured: dict[str, object] = {}

    class FakeSubstrate:
        def list_recent_policy_events_by_countries(
            self,
            *,
            country_codes: list[str],
            limit: int,
        ) -> list[dict[str, str]]:
            return []

    class FakeNotificationService:
        def send_notification(self, request):
            calls.append(request.group_chat_id)
            captured["body"] = request.body
            return SimpleNamespace(
                notification_id="notif-runtime-1",
                group_message_id="msg-runtime-1",
                receipts=[],
            )

    monkeypatch.setattr(
        operations_service,
        "_latest_push_now",
        lambda: datetime(2026, 5, 20, 12, 0, tzinfo=UTC),
        raising=False,
    )
    monkeypatch.setattr(
        operations_service,
        "get_policy_substrate_adapter",
        lambda: FakeSubstrate(),
        raising=False,
    )
    monkeypatch.setattr(
        operations_service,
        "build_notification_service",
        lambda: FakeNotificationService(),
        raising=False,
    )

    result = operations_service.generate_runtime_latest_push(
        chat_id="oc_group_runtime",
        countries=["TZ"],
        scan_limit=10,
    )

    body = str(captured["body"])
    assert calls == ["oc_group_runtime"]
    assert result["sent"] is True
    assert result["item_count"] == 0
    assert result["message_id"] == "msg-runtime-1"
    assert len(result["deliveries"]) == 1
    assert result["target_ids"] == ["oc_group_runtime"]
    assert "数据异常" in body
    assert "不代表昨日无新增" in body


def test_generate_runtime_latest_push_deduplicates_and_filters_low_signal_items(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class FakeSubstrate:
        def list_recent_policy_events_by_countries(
            self,
            *,
            country_codes: list[str],
            limit: int,
        ) -> list[dict[str, str]]:
            return [
                {
                    "event_id": "evt-tz-1",
                    "country": "TZ",
                    "title": "GBT | Suspension on Issuance of New Slot Machine/Route Operation Licenses",
                    "summary": "坦桑尼亚博彩委员会宣布暂停发放新的老虎机线路牌照。",
                    "source_url": "https://example.com/tz/license-suspension",
                    "source_name": "Gaming Board of Tanzania",
                    "published_at": "2026-04-10 00:00:00+00",
                },
                {
                    "event_id": "evt-tz-2",
                    "country": "TZ",
                    "title": "GBT | Suspension on Issuance of New Slot Machine/Route Operation Licenses",
                    "summary": "坦桑尼亚 博彩政策事件：综合 1 个来源判断，此事件属于牌照调整。",
                    "source_url": "https://example.com/tz/license-suspension",
                    "source_name": "Gaming Board of Tanzania",
                    "published_at": "2026-04-10 00:00:00+00",
                },
                {
                    "event_id": "evt-tz-3",
                    "country": "TZ",
                    "title": "GBT | Women of the Gaming Board of Tanzania Join the Commemoration of International Women’s Day",
                    "summary": "坦桑尼亚博彩委员会发布妇女节活动新闻，未涉及博彩监管政策、执法或合规要求变更。",
                    "source_url": "https://example.com/tz/women-day",
                    "source_name": "Gaming Board of Tanzania",
                    "published_at": "2026-03-12 00:00:00+00",
                },
                {
                    "event_id": "evt-tz-4",
                    "country": "TZ",
                    "title": "Gaming Board Of Tanzania",
                    "summary": "坦桑尼亚博彩委员会强调行业监管表态，未见明确新规、税率或执法处罚细节。",
                    "source_url": "https://example.com/tz/overview",
                    "source_name": "Gaming Board of Tanzania",
                    "published_at": "2026-04-23 00:00:00+00",
                },
                {
                    "event_id": "evt-tz-5",
                    "country": "TZ",
                    "title": "GBT | New Compliance Directive",
                    "summary": "坦桑尼亚博彩委员会发布新的运营合规指引，要求运营商完成额外检查。",
                    "source_url": "https://example.com/tz/compliance-directive",
                    "source_name": "Gaming Board of Tanzania",
                    "published_at": "2026-04-20 00:00:00+00",
                },
            ]

    class FakeNotificationService:
        def send_notification(self, request):
            captured["body"] = request.body
            return SimpleNamespace(
                notification_id="notif-runtime-1",
                group_message_id="msg-runtime-1",
                receipts=[],
            )

    monkeypatch.setattr(
        operations_service,
        "get_policy_substrate_adapter",
        lambda: FakeSubstrate(),
        raising=False,
    )
    monkeypatch.setattr(
        operations_service,
        "build_notification_service",
        lambda: FakeNotificationService(),
        raising=False,
    )

    result = operations_service.generate_runtime_latest_push(
        chat_id="oc_group_runtime",
        countries=["TZ"],
        scan_limit=20,
    )

    assert result["item_count"] == 2
    titles = [item["title"] for item in result["items"]]
    assert titles == [
        "GBT | Suspension on Issuance of New Slot Machine/Route Operation Licenses",
        "GBT | New Compliance Directive",
    ]
    body = str(captured["body"])
    assert "Women of the Gaming Board of Tanzania" not in body
    assert "未见明确新规" not in body


def test_generate_runtime_latest_push_filters_reference_inventory_and_signal_only_sources(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class FakeSubstrate:
        def list_recent_policy_events_by_countries(
            self,
            *,
            country_codes: list[str],
            limit: int,
        ) -> list[dict[str, str]]:
            return [
                {
                    "event_id": "evt-ref-1",
                    "country": "TZ",
                    "title": "Reference entry",
                    "summary": "A reference inventory row.",
                    "source_url": "https://example.com/reference",
                    "source_name": "Policy Directory",
                    "source_semantic_class": "reference_inventory",
                    "published_at": "2026-05-18 08:00:00+00:00",
                },
                {
                    "event_id": "evt-signal-1",
                    "country": "TZ",
                    "title": "Signal mention",
                    "summary": "A signal-only news mention.",
                    "source_url": "https://example.com/newsletter",
                    "source_name": "Industry Signal Weekly",
                    "source_semantic_class": "signal_only",
                    "published_at": "2026-05-18 09:00:00+00:00",
                },
                {
                    "event_id": "evt-news-1",
                    "country": "TZ",
                    "title": "Regulatory notice",
                    "summary": "坦桑尼亚发布新的牌照通知。",
                    "source_url": "https://example.com/tz/notice",
                    "source_name": "Gaming Board of Tanzania",
                    "source_semantic_class": "event_news",
                    "published_at": "2026-05-18 10:00:00+00:00",
                },
            ]

    class FakeNotificationService:
        def send_notification(self, request):
            captured["body"] = request.body
            return SimpleNamespace(
                notification_id="notif-runtime-1",
                group_message_id="msg-runtime-1",
                receipts=[],
            )

    monkeypatch.setattr(
        operations_service,
        "get_policy_substrate_adapter",
        lambda: FakeSubstrate(),
        raising=False,
    )
    monkeypatch.setattr(
        operations_service,
        "build_notification_service",
        lambda: FakeNotificationService(),
        raising=False,
    )

    result = operations_service.generate_runtime_latest_push(
        chat_id="oc_group_runtime",
        countries=["TZ"],
        scan_limit=20,
    )

    assert result["item_count"] == 1
    assert result["items"][0]["event_id"] == "evt-news-1"
    body = str(captured["body"])
    assert "Reference entry" not in body
    assert "Signal mention" not in body


def test_dispatch_runtime_due_crawls_uses_runtime_native_service(monkeypatch) -> None:
    calls: list[str] = []

    monkeypatch.setattr(
        operations_service,
        "dispatch_runtime_due_crawls_native",
        lambda: calls.append("dispatch") or {"queued_count": 3, "queued_source_ids": ["src-1", "src-2", "src-3"]},
        raising=False,
    )

    result = operations_service.dispatch_runtime_due_crawls()

    assert result == {"queued_count": 3, "queued_source_ids": ["src-1", "src-2", "src-3"]}
    assert calls == ["dispatch"]


def test_rebuild_runtime_knowledge_delegates_to_legacy_operations_adapter(monkeypatch) -> None:
    calls: list[dict[str, object]] = []

    class FakeAdapter:
        def rebuild_knowledge(
            self,
            *,
            event_ids: list[str] | None = None,
            states: list[str] | None = None,
            limit: int = 100,
        ) -> dict[str, object]:
            calls.append(
                {
                    "event_ids": event_ids,
                    "states": states,
                    "limit": limit,
                }
            )
            return {"matched_count": 2, "processed_count": 2, "synced_count": 1}

    monkeypatch.setattr(
        operations_service,
        "get_legacy_operations_adapter",
        lambda: FakeAdapter(),
        raising=False,
    )

    result = operations_service.rebuild_runtime_knowledge(
        event_ids=["evt-1", "evt-2"],
        states=["validated", "confirmed"],
        limit=25,
    )

    assert result == {"matched_count": 2, "processed_count": 2, "synced_count": 1}
    assert calls == [
        {
            "event_ids": ["evt-1", "evt-2"],
            "states": ["validated", "confirmed"],
            "limit": 25,
        }
    ]


def test_replay_runtime_notifications_delegates_to_legacy_operations_adapter(monkeypatch) -> None:
    calls: list[dict[str, object]] = []

    class FakeAdapter:
        def replay_notifications(
            self,
            *,
            event_ids: list[str] | None = None,
            states: list[str] | None = None,
            limit: int = 50,
            preview_limit: int = 5,
        ) -> dict[str, object]:
            calls.append(
                {
                    "event_ids": event_ids,
                    "states": states,
                    "limit": limit,
                    "preview_limit": preview_limit,
                }
            )
            return {"stage": "notification", "queued_count": 2, "queued_ids": ["evt-1", "evt-2"]}

    monkeypatch.setattr(
        operations_service,
        "get_legacy_operations_adapter",
        lambda: FakeAdapter(),
        raising=False,
    )

    result = operations_service.replay_runtime_notifications(
        event_ids=["evt-1", "evt-2"],
        states=["ready_for_notification"],
        limit=10,
        preview_limit=3,
    )

    assert result == {"stage": "notification", "queued_count": 2, "queued_ids": ["evt-1", "evt-2"]}
    assert calls == [
        {
            "event_ids": ["evt-1", "evt-2"],
            "states": ["ready_for_notification"],
            "limit": 10,
            "preview_limit": 3,
        }
    ]


def test_runtime_operation_task_wrappers_delegate_to_operations_service(monkeypatch) -> None:
    latest_calls: list[dict[str, object]] = []
    dispatch_calls: list[str] = []
    source_calls: list[str] = []
    rebuild_calls: list[dict[str, object]] = []
    replay_calls: list[dict[str, object]] = []
    breaking_calls: list[dict[str, object]] = []

    monkeypatch.setattr(
        tasks,
        "generate_runtime_latest_push",
        lambda *, chat_id=None, countries=None, scan_limit=500: latest_calls.append(
            {"chat_id": chat_id, "countries": countries, "scan_limit": scan_limit}
        )
        or {"sent": True},
        raising=False,
    )
    monkeypatch.setattr(
        tasks,
        "dispatch_runtime_due_crawls",
        lambda: dispatch_calls.append("dispatch") or {"queued_count": 1},
        raising=False,
    )
    monkeypatch.setattr(
        tasks,
        "crawl_runtime_source_now",
        lambda source_id: source_calls.append(source_id) or {"source_id": source_id, "status": "completed"},
        raising=False,
    )
    monkeypatch.setattr(
        tasks,
        "rebuild_runtime_knowledge",
        lambda *, event_ids=None, states=None, limit=100: rebuild_calls.append(
            {"event_ids": event_ids, "states": states, "limit": limit}
        )
        or {"matched_count": 1},
        raising=False,
    )
    monkeypatch.setattr(
        tasks,
        "replay_runtime_notifications",
        lambda *, event_ids=None, states=None, limit=50, preview_limit=5: replay_calls.append(
            {
                "event_ids": event_ids,
                "states": states,
                "limit": limit,
                "preview_limit": preview_limit,
            }
        )
        or {"queued_count": 1},
        raising=False,
    )
    monkeypatch.setattr(
        tasks,
        "run_runtime_breaking_news_scan",
        lambda *, country_codes=None, scan_limit=None: breaking_calls.append(
            {"country_codes": country_codes, "scan_limit": scan_limit}
        )
        or {"scanned_count": 1},
        raising=False,
    )

    assert tasks.run_runtime_generated_latest_push(chat_id="oc_group_runtime", countries=["TZ"]) == {
        "sent": True
    }
    assert tasks.run_runtime_crawl_dispatch() == {"queued_count": 1}
    assert tasks.run_runtime_crawl_source(source_id="src-7") == {
        "source_id": "src-7",
        "status": "completed",
    }
    assert tasks.run_runtime_knowledge_rebuild(event_ids=["evt-1"], states=["validated"], limit=12) == {
        "matched_count": 1
    }
    assert tasks.run_runtime_notification_replay(
        event_ids=["evt-2"],
        states=["ready_for_notification"],
        limit=8,
        preview_limit=2,
    ) == {"queued_count": 1}
    assert tasks.run_runtime_breaking_news_scan(country_codes=["NG"], scan_limit=9) == {
        "scanned_count": 1
    }

    assert latest_calls == [{"chat_id": "oc_group_runtime", "countries": ["TZ"], "scan_limit": 500}]
    assert dispatch_calls == ["dispatch"]
    assert source_calls == ["src-7"]
    assert rebuild_calls == [{"event_ids": ["evt-1"], "states": ["validated"], "limit": 12}]
    assert replay_calls == [
        {
            "event_ids": ["evt-2"],
            "states": ["ready_for_notification"],
            "limit": 8,
            "preview_limit": 2,
        }
    ]
    assert breaking_calls == [{"country_codes": ["NG"], "scan_limit": 9}]


def test_crawl_source_task_delegates_to_runtime_crawl_source_runner(monkeypatch) -> None:
    calls: list[str] = []

    monkeypatch.setattr(
        tasks,
        "run_runtime_crawl_source",
        lambda *, source_id: calls.append(source_id) or {"source_id": source_id, "status": "completed"},
        raising=False,
    )

    result = tasks.crawl_source_task("src-8")

    assert result == {"source_id": "src-8", "status": "completed"}
    assert calls == ["src-8"]
