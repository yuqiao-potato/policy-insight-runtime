from __future__ import annotations

from pathlib import Path
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from policy_runtime.infrastructure.db.base import Base
from policy_runtime.infrastructure.db.models.notifications import (
    NotificationReceiptStateModel,
    NotificationSendModel,
)
from policy_runtime.runtime.notifications.receipt import apply_lark_notification_receipt_action
from policy_runtime.runtime.notifications.lifecycle import (
    expire_runtime_notifications,
    remind_runtime_notifications,
)
from policy_runtime.runtime.notifications.service import (
    NotificationRecipient,
    NotificationRequest,
    NotificationService,
)


class FakeLarkClient:
    def __init__(self) -> None:
        self.card_calls: list[dict] = []

    def send_card(self, receive_id: str, card: dict, receive_id_type: str = "chat_id") -> dict:
        self.card_calls.append(
            {
                "receive_id": receive_id,
                "card": card,
                "receive_id_type": receive_id_type,
            }
        )
        return {
            "message_id": f"msg-{len(self.card_calls)}",
            "request_id": f"req-{len(self.card_calls)}",
            "status_code": 200,
            "message": "ok",
        }


class FailAfterFirstSendLarkClient(FakeLarkClient):
    def send_card(self, receive_id: str, card: dict, receive_id_type: str = "chat_id") -> dict:
        if len(self.card_calls) >= 1:
            raise RuntimeError("dm send failed")
        return super().send_card(receive_id, card, receive_id_type=receive_id_type)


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


def test_notification_models_support_runtime_owned_delivery_and_receipt_fields(tmp_path: Path) -> None:
    session_factory = _session_factory(tmp_path)

    with session_factory() as session:
        send_row = NotificationSendModel(
            notification_id="notif-1",
            notification_key="ops_alert",
            notification_type="manual",
            requires_receipt=True,
            importance_reason="matched:ops_alert",
            title="Ops Alert",
            body="A critical runtime event happened.",
            body_payload_json="{}",
            group_receive_id="oc_group_123",
            group_receive_id_type="chat_id",
            group_message_id="msg-1",
            delivery_status="sent",
            receipt_status="pending",
            trace_id="trace-1",
            source_kind="api",
            source_ref="request-1",
            last_error="",
        )
        receipt_row = NotificationReceiptStateModel(
            notification_send_id="send-1",
            notification_id="notif-1",
            notification_key="ops_alert",
            user_id="ou_1",
            user_name="Ada",
            receive_id_type="open_id",
            message_id="msg-2",
            state="pending",
            receipt_at=None,
            remind_count=0,
            last_reminded_at=None,
            last_error="",
        )
        session.add(send_row)
        session.add(receipt_row)
        session.commit()

    with session_factory() as session:
        send_row = session.execute(select(NotificationSendModel)).scalar_one()
        receipt_row = session.execute(select(NotificationReceiptStateModel)).scalar_one()

    assert send_row.notification_type == "manual"
    assert send_row.requires_receipt is True
    assert send_row.importance_reason == "matched:ops_alert"
    assert send_row.body_payload_json == "{}"
    assert send_row.group_receive_id == "oc_group_123"
    assert send_row.group_receive_id_type == "chat_id"
    assert send_row.delivery_status == "sent"
    assert send_row.receipt_status == "pending"
    assert send_row.trace_id == "trace-1"
    assert send_row.source_kind == "api"
    assert send_row.source_ref == "request-1"
    assert send_row.last_error == ""
    assert receipt_row.receipt_at is None
    assert receipt_row.remind_count == 0
    assert receipt_row.last_reminded_at is None
    assert receipt_row.last_error == ""


def test_send_notification_persists_group_send_and_receipt_states(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("PI_NOTIFICATION_IMPORTANT_NOTIFICATION_KEYS", "daily-briefing")
    session_factory = _session_factory(tmp_path)
    client = FakeLarkClient()
    service = NotificationService(session_factory=session_factory, lark_client=client)

    result = service.send_notification(
        NotificationRequest(
            notification_key="daily-briefing",
            title="Daily Briefing",
            body="Three policy updates are ready.",
            group_chat_id="oc_group_123",
            recipients=[
                NotificationRecipient(user_id="ou_1", receive_id_type="open_id", user_name="Ada"),
                NotificationRecipient(user_id="ou_2", receive_id_type="open_id", user_name="Lin"),
            ],
        )
    )

    assert result.group_message_id == "msg-1"
    assert [receipt.user_open_id for receipt in result.receipts] == ["ou_1", "ou_2"]
    assert [receipt.message_id for receipt in result.receipts] == ["msg-2", "msg-3"]
    assert client.card_calls[0]["receive_id"] == "oc_group_123"
    assert client.card_calls[0]["receive_id_type"] == "chat_id"
    assert client.card_calls[0]["card"]["config"]["wide_screen_mode"] is True
    assert "action" not in str(client.card_calls[0]["card"]).casefold()

    first_dm_card = client.card_calls[1]
    assert first_dm_card["receive_id"] == "ou_1"
    assert first_dm_card["receive_id_type"] == "open_id"
    action = first_dm_card["card"]["elements"][-1]["actions"][0]
    assert action["tag"] == "button"
    assert action["value"] == {
        "action": "policy_insight_notification_receipt",
        "notification_id": result.notification_id,
        "notification_key": "daily-briefing",
        "user_open_id": "ou_1",
    }

    with session_factory() as session:
        sends = session.execute(select(NotificationSendModel)).scalars().all()
        receipts = session.execute(select(NotificationReceiptStateModel)).scalars().all()

    assert len(sends) == 1
    assert sends[0].notification_key == "daily-briefing"
    assert sends[0].group_chat_id == "oc_group_123"
    assert sends[0].group_message_id == "msg-1"
    assert len(receipts) == 2
    assert {receipt.user_id for receipt in receipts} == {"ou_1", "ou_2"}
    assert {receipt.state for receipt in receipts} == {"pending"}


def test_send_notification_uses_distinct_group_and_dm_breaking_card_variants(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("PI_NOTIFICATION_IMPORTANT_NOTIFICATION_KEYS", "breaking-news")
    monkeypatch.setenv("PI_NOTIFICATION_RECEIPT_REMIND_INTERVAL_HOURS", "24")
    monkeypatch.setenv("PI_NOTIFICATION_RECEIPT_TTL_HOURS", "72")
    session_factory = _session_factory(tmp_path)
    client = FakeLarkClient()
    service = NotificationService(session_factory=session_factory, lark_client=client)

    service.send_notification(
        NotificationRequest(
            notification_key="breaking-news",
            title="突发监管动态",
            body=(
                "突发判断\n"
                "坦桑尼亚暂停新 slot / route licence 发放，进入窗口短期收紧。\n\n"
                "核心事实\n"
                "Gaming Board of Tanzania 发布通知，暂停新的 slot machine / route operation licences。\n\n"
                "业务含义\n"
                "短期内新增扩张窗口收紧，需要升级关注。\n\n"
                "当前风险 / 待确认\n"
                "- 暂停范围是否覆盖全部 route variants 仍待确认。\n\n"
                "下一步关注\n"
                "- 跟踪官方 FAQ、执行细则和恢复条件。\n\n"
                "原文链接\n"
                "- [监管原文](https://example.com/tz-breaking)"
            ),
            group_chat_id="oc_group_123",
            recipients=[NotificationRecipient(user_id="ou_1", receive_id_type="open_id", user_name="Ada")],
        )
    )

    group_card = client.card_calls[0]["card"]
    dm_card = client.card_calls[1]["card"]

    assert group_card["header"]["template"] == "red"
    assert group_card["elements"][0]["content"] == "`群聊广播` `高优先级` `无需确认`"
    assert not any(element.get("tag") == "action" for element in group_card["elements"])

    assert dm_card["header"]["template"] == "blue"
    assert dm_card["elements"][0]["content"] == "`重要通知` `私聊确认` `需签收`"
    assert any(
        "**你为什么收到**" in element["content"]
        for element in dm_card["elements"]
        if element["tag"] == "markdown"
    )
    assert any(
        "**需确认的动作**" in element["content"]
        for element in dm_card["elements"]
        if element["tag"] == "markdown"
    )
    assert any(
        "**提醒节奏**" in element["content"]
        for element in dm_card["elements"]
        if element["tag"] == "markdown"
    )
    assert dm_card["elements"][-1]["tag"] == "action"


def test_non_important_notification_skips_dm_receipts(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("PI_NOTIFICATION_IMPORTANT_NOTIFICATION_KEYS", "ops_alert")
    session_factory = _session_factory(tmp_path)
    client = FakeLarkClient()
    service = NotificationService(session_factory=session_factory, lark_client=client)

    result = service.send_notification(
        NotificationRequest(
            notification_key="daily-briefing",
            title="Daily Briefing",
            body="Three policy updates are ready.",
            group_chat_id="oc_group_123",
            recipients=[NotificationRecipient(user_id="ou_1", receive_id_type="open_id")],
        )
    )

    assert result.receipts == []
    with session_factory() as session:
        send_row = session.execute(select(NotificationSendModel)).scalar_one()
        receipts = session.execute(select(NotificationReceiptStateModel)).scalars().all()

    assert send_row.requires_receipt is False
    assert send_row.receipt_status == "not_required"
    assert receipts == []


def test_classify_notification_targets_distinguishes_group_and_dm() -> None:
    assert NotificationService.classify_target("oc_group_123") == ("chat_id", "group")
    assert NotificationService.classify_target("ou_123") == ("open_id", "dm")


def test_send_notification_without_recipients_skips_dm_receipts(tmp_path: Path) -> None:
    session_factory = _session_factory(tmp_path)
    client = FakeLarkClient()
    service = NotificationService(session_factory=session_factory, lark_client=client)

    result = service.send_notification(
        NotificationRequest(
            notification_key="daily-briefing",
            title="Daily Briefing",
            body="Three policy updates are ready.",
            group_chat_id="oc_group_123",
            recipients=[],
        )
    )

    assert result.group_message_id == "msg-1"
    assert result.receipts == []
    assert len(client.card_calls) == 1

    with session_factory() as session:
        receipts = session.execute(select(NotificationReceiptStateModel)).scalars().all()

    assert receipts == []


def test_send_notification_failure_keeps_row_state_visible_old_case(tmp_path: Path) -> None:
    session_factory = _session_factory(tmp_path)
    client = FailAfterFirstSendLarkClient()
    service = NotificationService(session_factory=session_factory, lark_client=client)

    result = service.send_notification(
        NotificationRequest(
            notification_key="daily-briefing",
            title="Daily Briefing",
            body="Three policy updates are ready.",
            group_chat_id="oc_group_123",
            recipients=[
                NotificationRecipient(user_id="ou_1", receive_id_type="open_id", user_name="Ada"),
            ],
        )
    )

    assert result.receipts == []

    with session_factory() as session:
        sends = session.execute(select(NotificationSendModel)).scalars().all()
        receipts = session.execute(select(NotificationReceiptStateModel)).scalars().all()

    assert len(sends) == 1
    assert sends[0].group_message_id == "msg-1"
    assert sends[0].receipt_status == "not_required"
    assert receipts == []


def test_important_notification_failure_persists_specific_error(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("PI_NOTIFICATION_IMPORTANT_NOTIFICATION_KEYS", "daily-briefing")
    session_factory = _session_factory(tmp_path)
    client = FailAfterFirstSendLarkClient()
    service = NotificationService(session_factory=session_factory, lark_client=client)

    with pytest.raises(RuntimeError):
        service.send_notification(
            NotificationRequest(
                notification_key="daily-briefing",
                title="Daily Briefing",
                body="Three policy updates are ready.",
                group_chat_id="oc_group_123",
                recipients=[
                    NotificationRecipient(user_id="ou_1", receive_id_type="open_id", user_name="Ada"),
                ],
            )
        )

    with session_factory() as session:
        send_row = session.execute(select(NotificationSendModel)).scalar_one()
        receipt = session.execute(select(NotificationReceiptStateModel)).scalar_one()

    assert send_row.group_message_id == "msg-1"
    assert send_row.delivery_status == "partial_failure"
    assert "RuntimeError: dm send failed" in send_row.last_error
    assert receipt.state == "send_failed"


def test_breaking_news_requires_receipt_by_default_without_env_key(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("PI_NOTIFICATION_IMPORTANT_NOTIFICATION_KEYS", "")
    session_factory = _session_factory(tmp_path)
    client = FakeLarkClient()
    service = NotificationService(session_factory=session_factory, lark_client=client)

    result = service.send_notification(
        NotificationRequest(
            notification_key="breaking-news",
            title="突发监管动态",
            body="突发博彩政策动态\n\n核心事实\n- 示例",
            group_chat_id="oc_group_123",
            recipients=[NotificationRecipient(user_id="ou_1", receive_id_type="open_id")],
        )
    )

    assert result.receipts
    with session_factory() as session:
        send_row = session.execute(select(NotificationSendModel)).scalar_one()
        receipt = session.execute(select(NotificationReceiptStateModel)).scalar_one()

    assert send_row.requires_receipt is True
    assert send_row.receipt_status == "pending"
    assert send_row.importance_reason == "matched:breaking-news"
    assert receipt.user_id == "ou_1"


def test_receipt_callback_marks_receipt_received_and_acknowledges_send(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("PI_NOTIFICATION_IMPORTANT_NOTIFICATION_KEYS", "daily-briefing")
    session_factory = _session_factory(tmp_path)
    client = FakeLarkClient()
    service = NotificationService(session_factory=session_factory, lark_client=client)

    result = service.send_notification(
        NotificationRequest(
            notification_key="daily-briefing",
            title="Daily Briefing",
            body="Three policy updates are ready.",
            group_chat_id="oc_group_123",
            recipients=[NotificationRecipient(user_id="ou_1", receive_id_type="open_id", user_name="Ada")],
        )
    )

    monkeypatch.setattr("policy_runtime.runtime.notifications.receipt.SessionLocal", session_factory)
    payload = {
        "header": {
            "event_type": "card.action.trigger",
            "token": "verification-token",
        },
        "event": {
            "action": {
                "value": {
                    "action": "policy_insight_notification_receipt",
                    "notification_id": result.notification_id,
                    "notification_key": "daily-briefing",
                    "user_open_id": "ou_1",
                }
            }
        },
    }

    outcome = apply_lark_notification_receipt_action(payload)
    assert outcome["status"] == "receipt_recorded"

    with session_factory() as session:
        receipt = session.execute(select(NotificationReceiptStateModel)).scalar_one()
        send_row = session.execute(select(NotificationSendModel)).scalar_one()

    assert receipt.state == "received"
    assert send_row.status == "acknowledged"


def test_remind_runtime_notifications_resends_dm_after_interval_and_tracks_progress(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("PI_NOTIFICATION_IMPORTANT_NOTIFICATION_KEYS", "daily-briefing")
    monkeypatch.setenv("PI_NOTIFICATION_RECEIPT_REMIND_INTERVAL_HOURS", "24")
    session_factory = _session_factory(tmp_path)
    client = FakeLarkClient()
    service = NotificationService(session_factory=session_factory, lark_client=client)

    send_result = service.send_notification(
        NotificationRequest(
            notification_key="daily-briefing",
            title="Daily Briefing",
            body="Three policy updates are ready.",
            group_chat_id="oc_group_123",
            recipients=[NotificationRecipient(user_id="ou_1", receive_id_type="open_id", user_name="Ada")],
        )
    )

    with session_factory() as session:
        receipt = session.execute(select(NotificationReceiptStateModel)).scalar_one()
        first_due_at = receipt.created_at + timedelta(hours=24)
        second_due_at = receipt.created_at + timedelta(hours=48)

    early_result = remind_runtime_notifications(
        session_factory=session_factory,
        lark_client=client,
        now=first_due_at - timedelta(minutes=1),
    )
    assert early_result["reminded"] == 0
    assert len(client.card_calls) == 2

    first_result = remind_runtime_notifications(
        session_factory=session_factory,
        lark_client=client,
        now=first_due_at + timedelta(minutes=1),
    )
    assert first_result["reminded"] == 1
    assert len(client.card_calls) == 3
    assert client.card_calls[-1]["receive_id"] == "ou_1"
    assert client.card_calls[-1]["receive_id_type"] == "open_id"
    reminder_action = client.card_calls[-1]["card"]["elements"][-1]["actions"][0]
    assert reminder_action["tag"] == "button"
    assert reminder_action["value"] == {
        "action": "policy_insight_notification_receipt",
        "notification_id": send_result.notification_id,
        "notification_key": "daily-briefing",
        "user_open_id": "ou_1",
    }

    too_soon_result = remind_runtime_notifications(
        session_factory=session_factory,
        lark_client=client,
        now=second_due_at - timedelta(minutes=1),
    )
    assert too_soon_result["reminded"] == 0
    assert len(client.card_calls) == 3

    second_result = remind_runtime_notifications(
        session_factory=session_factory,
        lark_client=client,
        now=second_due_at + timedelta(minutes=1),
    )
    assert second_result["reminded"] == 1
    assert len(client.card_calls) == 4

    with session_factory() as session:
        receipt = session.execute(select(NotificationReceiptStateModel)).scalar_one()
        send_row = session.execute(select(NotificationSendModel)).scalar_one()

    assert receipt.state == "reminded"
    assert receipt.remind_count == 2
    assert receipt.last_reminded_at is not None
    assert send_row.receipt_status == "in_progress"


def test_remind_runtime_notifications_preserves_breaking_dm_variant(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("PI_NOTIFICATION_IMPORTANT_NOTIFICATION_KEYS", "breaking-news")
    monkeypatch.setenv("PI_NOTIFICATION_RECEIPT_REMIND_INTERVAL_HOURS", "24")
    monkeypatch.setenv("PI_NOTIFICATION_RECEIPT_TTL_HOURS", "72")
    session_factory = _session_factory(tmp_path)
    client = FakeLarkClient()
    service = NotificationService(session_factory=session_factory, lark_client=client)

    service.send_notification(
        NotificationRequest(
            notification_key="breaking-news",
            title="突发监管动态",
            body=(
                "突发判断\n"
                "坦桑尼亚暂停新 slot / route licence 发放，进入窗口短期收紧。\n\n"
                "核心事实\n"
                "Gaming Board of Tanzania 发布通知，暂停新的 slot machine / route operation licences。\n\n"
                "业务含义\n"
                "短期内新增扩张窗口收紧，需要升级关注。\n\n"
                "当前风险 / 待确认\n"
                "- 暂停范围是否覆盖全部 route variants 仍待确认。\n\n"
                "下一步关注\n"
                "- 跟踪官方 FAQ、执行细则和恢复条件。\n\n"
                "原文链接\n"
                "- [监管原文](https://example.com/tz-breaking)"
            ),
            group_chat_id="oc_group_123",
            recipients=[NotificationRecipient(user_id="ou_1", receive_id_type="open_id", user_name="Ada")],
        )
    )

    with session_factory() as session:
        receipt = session.execute(select(NotificationReceiptStateModel)).scalar_one()
        remind_due_at = receipt.created_at + timedelta(hours=24)

    result = remind_runtime_notifications(
        session_factory=session_factory,
        lark_client=client,
        now=remind_due_at + timedelta(minutes=1),
    )

    assert result["reminded"] == 1
    reminder_card = client.card_calls[-1]["card"]
    assert reminder_card["header"]["template"] == "blue"
    assert reminder_card["elements"][0]["content"] == "`重要通知` `私聊确认` `需签收`"
    assert any(
        "请确认收到这条重要政策通知。该消息为自动提醒。"
        in element["content"]
        for element in reminder_card["elements"]
        if element["tag"] == "markdown"
    )
    assert any(
        "**提醒节奏**" in element["content"]
        for element in reminder_card["elements"]
        if element["tag"] == "markdown"
    )
    assert reminder_card["elements"][-1]["tag"] == "action"


def test_remind_runtime_notifications_skips_receipts_past_ttl(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("PI_NOTIFICATION_IMPORTANT_NOTIFICATION_KEYS", "daily-briefing")
    monkeypatch.setenv("PI_NOTIFICATION_RECEIPT_REMIND_INTERVAL_HOURS", "24")
    monkeypatch.setenv("PI_NOTIFICATION_RECEIPT_TTL_HOURS", "72")
    session_factory = _session_factory(tmp_path)
    client = FakeLarkClient()
    service = NotificationService(session_factory=session_factory, lark_client=client)

    service.send_notification(
        NotificationRequest(
            notification_key="daily-briefing",
            title="Daily Briefing",
            body="Three policy updates are ready.",
            group_chat_id="oc_group_123",
            recipients=[NotificationRecipient(user_id="ou_1", receive_id_type="open_id", user_name="Ada")],
        )
    )

    with session_factory() as session:
        receipt = session.execute(select(NotificationReceiptStateModel)).scalar_one()
        ttl_deadline = receipt.created_at + timedelta(hours=72)

    result = remind_runtime_notifications(
        session_factory=session_factory,
        lark_client=client,
        now=ttl_deadline + timedelta(minutes=1),
    )

    assert result["reminded"] == 0
    assert len(client.card_calls) == 2

    with session_factory() as session:
        receipt = session.execute(select(NotificationReceiptStateModel)).scalar_one()
        send_row = session.execute(select(NotificationSendModel)).scalar_one()

    assert receipt.state == "pending"
    assert receipt.remind_count == 0
    assert receipt.last_reminded_at is None
    assert send_row.receipt_status == "pending"


def test_expire_runtime_notifications_marks_overdue_receipts(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("PI_NOTIFICATION_IMPORTANT_NOTIFICATION_KEYS", "daily-briefing")
    monkeypatch.setenv("PI_NOTIFICATION_RECEIPT_TTL_HOURS", "72")
    session_factory = _session_factory(tmp_path)
    client = FakeLarkClient()
    service = NotificationService(session_factory=session_factory, lark_client=client)

    service.send_notification(
        NotificationRequest(
            notification_key="daily-briefing",
            title="Daily Briefing",
            body="Three policy updates are ready.",
            group_chat_id="oc_group_123",
            recipients=[NotificationRecipient(user_id="ou_1", receive_id_type="open_id", user_name="Ada")],
        )
    )

    with session_factory() as session:
        receipt = session.execute(select(NotificationReceiptStateModel)).scalar_one()
        receipt.created_at = datetime.now(UTC) - timedelta(hours=73)
        session.commit()

    result = expire_runtime_notifications(session_factory=session_factory)
    assert result["expired"] == 1

    with session_factory() as session:
        receipt = session.execute(select(NotificationReceiptStateModel)).scalar_one()
        send_row = session.execute(select(NotificationSendModel)).scalar_one()

    assert receipt.state == "expired"
    assert receipt.last_error == "ttl_expired"
    assert send_row.receipt_status == "partial_failure"
