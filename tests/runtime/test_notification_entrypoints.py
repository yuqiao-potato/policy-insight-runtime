from __future__ import annotations

import json

from policy_runtime.app.workers import tasks
from policy_runtime.runtime.notifications.service import NotificationRequest


def test_register_tasks_exposes_runtime_notification_send_task() -> None:
    registered = tasks.register_tasks()

    assert tasks.send_runtime_notification in registered
    assert tasks.remind_runtime_notifications in registered
    assert tasks.expire_runtime_notifications in registered
    assert tasks.run_runtime_latest_push in registered
    assert tasks.run_runtime_generated_latest_push in registered
    assert tasks.run_runtime_crawl_dispatch in registered
    assert tasks.run_runtime_knowledge_rebuild in registered
    assert tasks.run_runtime_notification_replay in registered
    assert tasks.run_runtime_ops_diagnostics in registered


def test_cli_run_notification_returns_service_result(monkeypatch, capsys) -> None:
    from policy_runtime.app import cli

    calls: list[dict] = []

    class FakeService:
        def send_notification(self, request):
            calls.append(
                {
                    "notification_key": request.notification_key,
                    "group_chat_id": request.group_chat_id,
                    "recipient_ids": [recipient.user_id for recipient in request.recipients],
                }
            )

            class Result:
                group_message_id = "msg-1"
                receipts = []

            return Result()

    monkeypatch.setattr(cli, "build_notification_service", lambda: FakeService())

    exit_code = cli.main(
        [
            "send-notification",
            "--notification-key",
            "daily-briefing",
            "--title",
            "Daily Briefing",
            "--body",
            "Three policy updates are ready.",
            "--group-chat-id",
            "oc_group_123",
            "--recipient-user-id",
            "ou_1",
            "--recipient-user-id",
            "ou_2",
            "--recipient-receive-id-type",
            "open_id",
            "--recipient-receive-id-type",
            "open_id",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    assert calls == [
        {
            "notification_key": "daily-briefing",
            "group_chat_id": "oc_group_123",
            "recipient_ids": ["ou_1", "ou_2"],
        }
    ]
    assert "msg-1" in captured.out


def test_cli_lark_long_invokes_long_connection_entrypoint(monkeypatch) -> None:
    from policy_runtime.app import cli

    calls: list[str] = []

    monkeypatch.setattr(cli, "run_lark_long_connection", lambda: calls.append("started") or 0)

    exit_code = cli.main(["lark-long"])

    assert exit_code == 0
    assert calls == ["started"]


def test_cli_serve_invokes_runtime_server(monkeypatch) -> None:
    from policy_runtime.app import cli

    calls: list[dict] = []

    monkeypatch.setattr(
        cli,
        "run_runtime_server",
        lambda host, port: calls.append({"host": host, "port": port}) or 0,
    )

    exit_code = cli.main(["serve", "--host", "0.0.0.0", "--port", "9000"])

    assert exit_code == 0
    assert calls == [{"host": "0.0.0.0", "port": 9000}]


def test_cli_worker_invokes_runtime_worker(monkeypatch, capsys) -> None:
    from policy_runtime.app import cli

    calls: list[str] = []

    monkeypatch.setattr(
        cli,
        "launch_runtime_worker",
        lambda: calls.append("worker") or 0,
    )

    exit_code = cli.main(["worker"])

    assert exit_code == 0
    assert calls == ["worker"]


def test_cli_beat_invokes_runtime_beat(monkeypatch, capsys) -> None:
    from policy_runtime.app import cli

    calls: list[str] = []

    monkeypatch.setattr(
        cli,
        "launch_runtime_beat",
        lambda: calls.append("beat") or 0,
    )

    exit_code = cli.main(["beat"])

    assert exit_code == 0
    assert calls == ["beat"]


def test_cli_latest_push_requires_explicit_runtime_inputs(monkeypatch, capsys) -> None:
    from policy_runtime.app import cli

    calls: list[dict] = []

    monkeypatch.setattr(
        cli,
        "run_runtime_latest_push",
        lambda *, notification_key, title, body, group_chat_id, recipient_user_ids, recipient_receive_id_types:
        calls.append(
            {
                "notification_key": notification_key,
                "title": title,
                "body": body,
                "group_chat_id": group_chat_id,
                "recipient_user_ids": recipient_user_ids,
                "recipient_receive_id_types": recipient_receive_id_types,
            }
        )
        or {"ok": True, "notification_id": "notif-1", "group_message_id": "msg-1"},
    )

    exit_code = cli.main(
        [
            "latest-push",
            "--notification-key",
            "latest-policy",
            "--title",
            "Latest Policy Push",
            "--body",
            "Two new regulatory updates are ready.",
            "--group-chat-id",
            "oc_group_runtime",
            "--recipient-user-id",
            "ou_1",
            "--recipient-receive-id-type",
            "open_id",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    assert calls == [
        {
            "notification_key": "latest-policy",
            "title": "Latest Policy Push",
            "body": "Two new regulatory updates are ready.",
            "group_chat_id": "oc_group_runtime",
            "recipient_user_ids": ["ou_1"],
            "recipient_receive_id_types": ["open_id"],
        }
    ]
    assert "notif-1" in captured.out


def test_cli_generated_latest_push_invokes_runtime_owned_operation(monkeypatch, capsys) -> None:
    from policy_runtime.app import cli

    calls: list[dict[str, object]] = []

    monkeypatch.setattr(
        cli,
        "run_runtime_generated_latest_push",
        lambda *, chat_id, countries, scan_limit: calls.append(
            {
                "chat_id": chat_id,
                "countries": countries,
                "scan_limit": scan_limit,
            }
        )
        or {
            "sent": True,
            "delivery_mode": "runtime_notification",
            "chat_id": chat_id,
            "item_count": 2,
            "message_id": "msg-runtime-1",
        },
        raising=False,
    )

    exit_code = cli.main(
        [
            "generate-latest-push",
            "--chat-id",
            "oc_group_runtime",
            "--country",
            "TZ",
            "--country",
            "NG",
            "--scan-limit",
            "80",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    assert calls == [
        {
            "chat_id": "oc_group_runtime",
            "countries": ["TZ", "NG"],
            "scan_limit": 80,
        }
    ]
    assert "runtime_notification" in captured.out
    assert "msg-runtime-1" in captured.out


def test_cli_prod_init_check_empty_emits_json(monkeypatch, capsys) -> None:
    from policy_runtime.app import cli

    calls: list[dict[str, object]] = []

    monkeypatch.setattr(
        cli,
        "check_target_database_is_empty",
        lambda database_url, required_schemas, required_tables: calls.append(
            {
                "database_url": database_url,
                "required_schemas": required_schemas,
                "required_tables": required_tables,
            }
        )
        or {
            "ok": True,
            "found_schemas": [],
            "found_tables": [],
        },
    )

    exit_code = cli.main(
        [
            "prod-init-check-empty",
            "--database-url",
            "postgresql://localhost/policy_insight",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    assert calls == [
        {
            "database_url": "postgresql://localhost/policy_insight",
            "required_schemas": ["policy_insight", "policy_runtime"],
            "required_tables": [
                ("public", "notification_sends"),
                ("public", "notification_receipt_states"),
                ("policy_insight", "notification_sends"),
                ("policy_insight", "notification_receipt_states"),
                ("public", "alembic_version"),
            ],
        }
    ]
    assert json.loads(captured.out) == {
        "ok": True,
        "found_schemas": [],
        "found_tables": [],
    }


def test_cli_prod_init_check_empty_returns_nonzero_when_database_not_empty(
    monkeypatch, capsys
) -> None:
    from policy_runtime.app import cli

    calls: list[dict[str, object]] = []

    monkeypatch.setattr(
        cli,
        "check_target_database_is_empty",
        lambda database_url, required_schemas, required_tables: calls.append(
            {
                "database_url": database_url,
                "required_schemas": required_schemas,
                "required_tables": required_tables,
            }
        )
        or {
            "ok": False,
            "found_schemas": ["policy_runtime"],
            "found_tables": [["public", "notification_sends"]],
        },
    )

    exit_code = cli.main(
        [
            "prod-init-check-empty",
            "--database-url",
            "postgresql://localhost/policy_insight",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert calls == [
        {
            "database_url": "postgresql://localhost/policy_insight",
            "required_schemas": ["policy_insight", "policy_runtime"],
            "required_tables": [
                ("public", "notification_sends"),
                ("public", "notification_receipt_states"),
                ("policy_insight", "notification_sends"),
                ("policy_insight", "notification_receipt_states"),
                ("public", "alembic_version"),
            ],
        }
    ]
    assert json.loads(captured.out) == {
        "ok": False,
        "found_schemas": ["policy_runtime"],
        "found_tables": [["public", "notification_sends"]],
    }


def test_cli_prod_init_verify_emits_post_restore_stats(monkeypatch, capsys) -> None:
    from policy_runtime.app import cli

    calls: list[str] = []
    expected_payload = {
        "alembic_version": "20260522_01_notification_schema_bridge",
        "policy_events_count": 12,
        "knowledge_base_count": 4,
        "runtime_sources_count": 7,
        "runtime_articles_count": 21,
        "latest_runtime_articles": [],
    }

    monkeypatch.setattr(
        cli,
        "collect_post_restore_stats",
        lambda database_url: calls.append(database_url) or expected_payload,
    )

    exit_code = cli.main(
        [
            "prod-init-verify",
            "--database-url",
            "postgresql://localhost/policy_insight",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    assert calls == ["postgresql://localhost/policy_insight"]
    assert json.loads(captured.out) == expected_payload


def test_cli_ops_diagnostics_invokes_runtime_diagnostics(monkeypatch, capsys) -> None:
    from policy_runtime.app import cli

    monkeypatch.setattr(
        cli,
        "run_runtime_ops_diagnostics",
        lambda: {
            "ok": True,
            "status": {
                "runtime_ok": True,
                "database_ready": True,
                "lark_configured": False,
                "router_llm_configured": False,
                "scheduler_observable": True,
                "supported_ingress": ["lark-long"],
            },
        },
    )

    exit_code = cli.main(["ops-diagnostics"])

    captured = capsys.readouterr()
    assert exit_code == 0
    payload = json.loads(captured.out)
    assert payload["status"]["scheduler_observable"] is True
    assert payload["status"]["supported_ingress"] == ["lark-long"]


def test_cli_lark_diagnose_filters_logs_by_message_id(monkeypatch, capsys) -> None:
    from policy_runtime.app import cli

    calls: list[dict[str, object]] = []

    monkeypatch.setattr(
        cli,
        "diagnose_lark_runtime",
        lambda **kwargs: calls.append(kwargs)
        or {"ok": True, "match_count": 1, "matches": [{"line": "message_id=om_1"}]},
    )

    exit_code = cli.main(["lark-diagnose", "--message-id", "om_1", "--max-lines", "20"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert calls == [{"message_id": "om_1", "chat_id": "", "max_lines": 20}]
    assert json.loads(captured.out)["match_count"] == 1


def test_scheduled_ops_diagnostics_sends_daily_receipt_to_configured_owner(monkeypatch) -> None:
    calls: list[dict[str, object]] = []

    class FakeSettings:
        daily_briefing_dispatch_receipt_target_id = "ou_potato"
        daily_briefing_dispatch_receipt_target_type = "open_id"

    class FakeClient:
        def __init__(self, *, settings):
            calls.append({"settings": settings})

        def send_text(self, receive_id, text, receive_id_type="chat_id"):
            calls.append(
                {
                    "receive_id": receive_id,
                    "text": text,
                    "receive_id_type": receive_id_type,
                }
            )
            return {"message_id": "msg-health-1"}

    monkeypatch.setattr(
        tasks,
        "RuntimeSettings",
        type("SettingsFactory", (), {"from_env": staticmethod(lambda: FakeSettings())}),
    )
    monkeypatch.setattr(
        tasks,
        "run_runtime_ops_diagnostics",
        lambda: {
            "ok": True,
            "status": {
                "runtime_ok": True,
                "database_ready": True,
                "lark_configured": True,
                "router_llm_configured": True,
                "scheduler_observable": True,
                "supported_ingress": ["lark-long"],
                "lark_long_enabled": True,
                "lark_long_configured": True,
            },
        },
    )
    monkeypatch.setattr(tasks, "LarkClient", FakeClient)

    result = tasks.run_runtime_daily_ops_diagnostics()

    assert result["ok"] is True
    assert result["sent"] is True
    assert result["message_id"] == "msg-health-1"
    assert calls[1]["receive_id"] == "ou_potato"
    assert calls[1]["receive_id_type"] == "open_id"
    assert "每日自检" in calls[1]["text"]
    assert "runtime_ok: true" in calls[1]["text"]


def test_scheduled_ops_diagnostics_reports_missing_receipt_target(monkeypatch) -> None:
    class FakeSettings:
        daily_briefing_dispatch_receipt_target_id = ""
        daily_briefing_dispatch_receipt_target_type = "open_id"

    monkeypatch.setattr(
        tasks,
        "RuntimeSettings",
        type("SettingsFactory", (), {"from_env": staticmethod(lambda: FakeSettings())}),
    )

    result = tasks.run_runtime_daily_ops_diagnostics()

    assert result == {
        "ok": False,
        "sent": False,
        "reason": "daily diagnostics receipt target is not configured",
    }


def test_scheduled_ops_diagnostics_sends_failure_receipt_when_check_raises(monkeypatch) -> None:
    calls: list[dict[str, object]] = []

    class FakeSettings:
        daily_briefing_dispatch_receipt_target_id = "ou_potato"
        daily_briefing_dispatch_receipt_target_type = "open_id"

    class FakeClient:
        def __init__(self, *, settings):
            calls.append({"settings": settings})

        def send_text(self, receive_id, text, receive_id_type="chat_id"):
            calls.append(
                {
                    "receive_id": receive_id,
                    "text": text,
                    "receive_id_type": receive_id_type,
                }
            )
            return {"message_id": "msg-health-error"}

    def raise_diagnostics_error():
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(
        tasks,
        "RuntimeSettings",
        type("SettingsFactory", (), {"from_env": staticmethod(lambda: FakeSettings())}),
    )
    monkeypatch.setattr(tasks, "run_runtime_ops_diagnostics", raise_diagnostics_error)
    monkeypatch.setattr(tasks, "LarkClient", FakeClient)

    result = tasks.run_runtime_daily_ops_diagnostics()

    assert result["ok"] is False
    assert result["sent"] is True
    assert result["message_id"] == "msg-health-error"
    assert calls[1]["receive_id"] == "ou_potato"
    assert calls[1]["receive_id_type"] == "open_id"
    assert "每日自检" in calls[1]["text"]
    assert "异常" in calls[1]["text"]


def test_cli_crawl_dispatch_invokes_runtime_operation(monkeypatch, capsys) -> None:
    from policy_runtime.app import cli

    calls: list[str] = []

    monkeypatch.setattr(
        cli,
        "run_runtime_crawl_dispatch",
        lambda: calls.append("dispatch") or {"queued_count": 2, "queued_source_ids": ["src-1", "src-2"]},
        raising=False,
    )

    exit_code = cli.main(["crawl-dispatch"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert calls == ["dispatch"]
    assert "queued_count" in captured.out


def test_cli_crawl_source_invokes_runtime_operation(monkeypatch, capsys) -> None:
    from policy_runtime.app import cli

    calls: list[str] = []

    monkeypatch.setattr(
        cli,
        "run_runtime_crawl_source",
        lambda *, source_id: calls.append(source_id)
        or {"source_id": source_id, "status": "completed", "item_count": 3},
        raising=False,
    )

    exit_code = cli.main(["crawl-source", "--source-id", "src-77"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert calls == ["src-77"]
    assert "src-77" in captured.out
    assert "item_count" in captured.out


def test_cli_knowledge_rebuild_invokes_runtime_operation(monkeypatch, capsys) -> None:
    from policy_runtime.app import cli

    calls: list[dict[str, object]] = []

    monkeypatch.setattr(
        cli,
        "run_runtime_knowledge_rebuild",
        lambda *, event_ids, states, limit: calls.append(
            {"event_ids": event_ids, "states": states, "limit": limit}
        )
        or {"matched_count": 2, "processed_count": 2},
        raising=False,
    )

    exit_code = cli.main(
        [
            "knowledge-rebuild",
            "--event-id",
            "evt-1",
            "--event-id",
            "evt-2",
            "--state",
            "validated",
            "--limit",
            "20",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    assert calls == [{"event_ids": ["evt-1", "evt-2"], "states": ["validated"], "limit": 20}]
    assert "matched_count" in captured.out


def test_cli_notification_replay_invokes_runtime_operation(monkeypatch, capsys) -> None:
    from policy_runtime.app import cli

    calls: list[dict[str, object]] = []

    monkeypatch.setattr(
        cli,
        "run_runtime_notification_replay",
        lambda *, event_ids, states, limit, preview_limit: calls.append(
            {
                "event_ids": event_ids,
                "states": states,
                "limit": limit,
                "preview_limit": preview_limit,
            }
        )
        or {"stage": "notification", "queued_count": 1},
        raising=False,
    )

    exit_code = cli.main(
        [
            "notification-replay",
            "--event-id",
            "evt-9",
            "--state",
            "ready_for_notification",
            "--limit",
            "9",
            "--preview-limit",
            "2",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    assert calls == [
        {
            "event_ids": ["evt-9"],
            "states": ["ready_for_notification"],
            "limit": 9,
            "preview_limit": 2,
        }
    ]
    assert "queued_count" in captured.out


def test_cli_remind_notifications_invokes_runtime_lifecycle(monkeypatch, capsys) -> None:
    from policy_runtime.app import cli

    calls: list[str] = []

    monkeypatch.setattr(
        cli,
        "remind_runtime_notifications",
        lambda: calls.append("remind") or {"ok": True, "reminded": 2},
    )

    exit_code = cli.main(["remind-notifications"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert calls == ["remind"]
    assert "2" in captured.out


def test_cli_expire_notifications_invokes_runtime_lifecycle(monkeypatch, capsys) -> None:
    from policy_runtime.app import cli

    calls: list[str] = []

    monkeypatch.setattr(
        cli,
        "expire_runtime_notifications",
        lambda: calls.append("expire") or {"ok": True, "expired": 1},
    )

    exit_code = cli.main(["expire-notifications"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert calls == ["expire"]
    assert "1" in captured.out


def test_cli_module_supports_direct_python_module_execution() -> None:
    from policy_runtime.app import cli

    assert callable(cli.main)
    assert cli.__name__ == "policy_runtime.app.cli"


def test_send_runtime_notification_builds_request_and_returns_service_result(monkeypatch) -> None:
    captured_request: NotificationRequest | None = None

    class FakeService:
        def send_notification(self, request: NotificationRequest):
            nonlocal captured_request
            captured_request = request
            return {
                "notification_id": "notif-1",
                "group_message_id": "msg-1",
                "receipts": [],
            }

    monkeypatch.setattr(tasks, "build_notification_service", lambda: FakeService())

    result = tasks.send_runtime_notification(
        notification_key="daily-briefing",
        title="Daily Briefing",
        body="Three policy updates are ready.",
        group_chat_id="oc_group_123",
    )

    assert result == {
        "notification_id": "notif-1",
        "group_message_id": "msg-1",
        "receipts": [],
    }
    assert isinstance(captured_request, NotificationRequest)
    assert captured_request.notification_key == "daily-briefing"
    assert captured_request.title == "Daily Briefing"
    assert captured_request.body == "Three policy updates are ready."
    assert captured_request.group_chat_id == "oc_group_123"
    assert captured_request.recipients == []


def test_send_runtime_notification_requires_explicit_runtime_inputs(monkeypatch) -> None:
    captured_request: NotificationRequest | None = None

    class FakeService:
        def send_notification(self, request: NotificationRequest):
            nonlocal captured_request
            captured_request = request
            return {"notification_id": "notif-1", "group_message_id": "msg-1", "receipts": []}

    monkeypatch.setattr(tasks, "build_notification_service", lambda: FakeService())

    result = tasks.send_runtime_notification(
        notification_key="latest-policy",
        title="Latest Policy Push",
        body="Two new regulatory updates are ready.",
        group_chat_id="oc_group_runtime",
        recipient_user_ids=["ou_1", "ou_2"],
        recipient_receive_id_types=["open_id", "user_id"],
    )

    assert result == {"notification_id": "notif-1", "group_message_id": "msg-1", "receipts": []}
    assert isinstance(captured_request, NotificationRequest)
    assert captured_request.notification_key == "latest-policy"
    assert captured_request.title == "Latest Policy Push"
    assert captured_request.body == "Two new regulatory updates are ready."
    assert captured_request.group_chat_id == "oc_group_runtime"
    assert [recipient.user_id for recipient in captured_request.recipients] == ["ou_1", "ou_2"]
    assert [recipient.receive_id_type for recipient in captured_request.recipients] == [
        "open_id",
        "user_id",
    ]


def test_send_runtime_notification_rejects_missing_runtime_inputs() -> None:
    try:
        tasks.send_runtime_notification()
    except ValueError as exc:
        assert "notification_key" in str(exc)
    else:  # pragma: no cover - explicit guard for failure mode
        raise AssertionError("expected send_runtime_notification to require explicit inputs")


def test_remind_runtime_notification_task_delegates_to_lifecycle(monkeypatch) -> None:
    calls: list[str] = []

    monkeypatch.setattr(
        tasks,
        "remind_notifications",
        lambda: calls.append("remind") or {"ok": True, "reminded": 3},
    )

    result = tasks.remind_runtime_notifications()

    assert result == {"ok": True, "reminded": 3}
    assert calls == ["remind"]


def test_expire_runtime_notification_task_delegates_to_lifecycle(monkeypatch) -> None:
    calls: list[str] = []

    monkeypatch.setattr(
        tasks,
        "expire_notifications",
        lambda: calls.append("expire") or {"ok": True, "expired": 2},
    )

    result = tasks.expire_runtime_notifications()

    assert result == {"ok": True, "expired": 2}
    assert calls == ["expire"]


def test_runtime_latest_push_task_uses_notification_send_path(monkeypatch) -> None:
    calls: list[dict] = []

    monkeypatch.setattr(
        tasks,
        "send_runtime_notification",
        lambda **kwargs: calls.append(kwargs) or {"notification_id": "notif-2", "group_message_id": "msg-2", "receipts": []},
    )

    result = tasks.run_runtime_latest_push(
        notification_key="latest-policy",
        title="Latest Policy Push",
        body="Two new regulatory updates are ready.",
        group_chat_id="oc_group_runtime",
        recipient_user_ids=["ou_1"],
        recipient_receive_id_types=["open_id"],
    )

    assert result == {"notification_id": "notif-2", "group_message_id": "msg-2", "receipts": []}
    assert calls == [
        {
            "notification_key": "latest-policy",
            "title": "Latest Policy Push",
            "body": "Two new regulatory updates are ready.",
            "group_chat_id": "oc_group_runtime",
            "recipient_user_ids": ["ou_1"],
            "recipient_receive_id_types": ["open_id"],
            "source_kind": "latest_push",
            "notification_type": "latest_push",
        }
    ]


def test_runtime_scheduled_push_gate_skips_latest_breaking_and_diagnostics(monkeypatch) -> None:
    class FakeSettings:
        runtime_scheduled_push_enabled = False

    monkeypatch.setattr(
        tasks,
        "RuntimeSettings",
        type("SettingsFactory", (), {"from_env": staticmethod(lambda: FakeSettings())}),
    )

    assert tasks.run_runtime_generated_latest_push(chat_id="oc_group") == {
        "ok": True,
        "sent": False,
        "skipped": True,
        "reason": "runtime_scheduled_push_disabled",
        "operation": "generated_latest_push",
    }
    assert tasks.run_runtime_breaking_news_scan(country_codes=["NG"]) == {
        "ok": True,
        "sent": False,
        "skipped": True,
        "reason": "runtime_scheduled_push_disabled",
        "operation": "breaking_news_scan",
    }
    assert tasks.run_runtime_daily_ops_diagnostics() == {
        "ok": True,
        "sent": False,
        "skipped": True,
        "reason": "runtime_scheduled_push_disabled",
        "operation": "daily_ops_diagnostics",
    }


def test_runtime_scheduled_push_gate_skips_receipt_reminders(monkeypatch) -> None:
    class FakeSettings:
        runtime_scheduled_push_enabled = False

    monkeypatch.setattr(
        tasks,
        "RuntimeSettings",
        type("SettingsFactory", (), {"from_env": staticmethod(lambda: FakeSettings())}),
    )

    assert tasks.remind_runtime_notifications() == {
        "ok": True,
        "sent": False,
        "skipped": True,
        "reason": "runtime_scheduled_push_disabled",
        "operation": "remind_notifications",
    }


def test_runtime_ops_diagnostics_reports_public_safe_runtime_surfaces(monkeypatch) -> None:
    monkeypatch.setattr(
        tasks,
        "summarize_public_runtime_status",
        lambda: {
            "runtime_ok": True,
            "database_ready": True,
            "lark_configured": True,
            "router_llm_configured": False,
            "scheduler_observable": True,
        },
    )
    monkeypatch.setattr(
        tasks,
        "diagnostic_long_connection_status",
        lambda: {
            "enabled": True,
            "configured": True,
            "domain": "https://open.larksuite.com",
            "lock_path": "/tmp/policy_insight_runtime_lark_long.lock",
        },
    )

    result = tasks.run_runtime_ops_diagnostics()

    assert result == {
        "ok": True,
        "status": {
            "runtime_ok": True,
            "database_ready": True,
            "lark_configured": True,
            "router_llm_configured": False,
            "scheduler_observable": True,
            "supported_ingress": ["lark-long"],
            "lark_long_enabled": True,
            "lark_long_configured": True,
        },
    }


def test_runtime_worker_reports_registered_tasks() -> None:
    result = tasks.run_runtime_worker()

    assert result["ok"] is True
    assert result["registered"] >= 9


def test_runtime_beat_reports_scheduled_runtime_jobs() -> None:
    result = tasks.run_runtime_beat()

    assert result == {
        "ok": True,
        "scheduled": [
            "run_runtime_crawl_dispatch",
            "remind_runtime_notifications",
            "expire_runtime_notifications",
            "run_runtime_generated_latest_push",
            "run_runtime_breaking_news_scan",
            "run_runtime_daily_ops_diagnostics",
        ],
    }


def test_runtime_worker_launcher_invokes_celery_worker_main(monkeypatch) -> None:
    from policy_runtime.app import cli

    captured: list[list[str]] = []

    class FakeCeleryApp:
        def worker_main(self, argv: list[str]) -> None:
            captured.append(argv)

    monkeypatch.setattr(cli, "create_runtime_celery_app", lambda: FakeCeleryApp())

    exit_code = cli.launch_runtime_worker()

    assert exit_code == 0
    assert captured == [["worker", "--loglevel=INFO"]]


def test_runtime_beat_launcher_invokes_celery_start(monkeypatch) -> None:
    from policy_runtime.app import cli

    captured: list[list[str]] = []

    class FakeCeleryApp:
        def start(self, argv: list[str]) -> None:
            captured.append(argv)

    monkeypatch.setattr(cli, "create_runtime_celery_app", lambda: FakeCeleryApp())

    exit_code = cli.launch_runtime_beat()

    assert exit_code == 0
    assert captured == [["beat", "--loglevel=INFO"]]
