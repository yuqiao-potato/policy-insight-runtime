from __future__ import annotations

import asyncio
import logging
import threading
import time
from types import SimpleNamespace

import pytest
from lark_oapi.ws.exception import ClientException

from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.infrastructure.lark.long_connection import (
    diagnostic_long_connection_status,
    _connect_client,
    _event_to_payload,
    _handle_card_action,
    _handle_message,
    _runtime_domain,
    _run_long_connection_client,
    run_lark_long_connection,
)


class DummyHeader:
    event_id = "evt-123"
    token = "verification-token"
    create_time = "1711111111"
    event_type = "im.message.receive_v1"
    tenant_key = "tenant-1"
    app_id = "cli_runtime"


class DummyUserId:
    open_id = "ou_user_1"
    user_id = "u_user_1"
    union_id = None


class DummyMentionId:
    open_id = "ou_bot_1"
    user_id = None
    union_id = None


class DummyMention:
    key = "@_user_1"
    id = DummyMentionId()
    name = "Policy Runtime"
    tenant_key = "tenant-1"


class DummySender:
    sender_id = DummyUserId()
    sender_type = "user"
    tenant_key = "tenant-1"


class DummyMessage:
    message_id = "om_msg_1"
    root_id = None
    parent_id = None
    create_time = 1711111111
    update_time = 1711111112
    chat_id = "oc_21ac71794b2d0f24a79b2110adcc533c"
    thread_id = None
    chat_type = "group"
    message_type = "text"
    content = '{"text":"<at user_id=\"bot\">Policy Runtime</at> 坦桑尼亚最近有哪些博彩监管政策变化？"}'
    mentions = [DummyMention()]
    user_agent = "desktop"


class DummyEvent:
    sender = DummySender()
    message = DummyMessage()


class DummyData:
    schema = "2.0"
    header = DummyHeader()
    event = DummyEvent()


def _wait_for_log_record(caplog, prefix: str, *, timeout: float = 1.0):
    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        for record in caplog.records:
            if record.getMessage().startswith(prefix):
                return record
        time.sleep(0.01)
    raise AssertionError(f"log record not found: {prefix}")


def test_event_to_payload_maps_long_connection_message() -> None:
    payload = _event_to_payload(DummyData())

    assert payload["schema"] == "2.0"
    assert payload["header"]["event_id"] == "evt-123"
    assert payload["event"]["sender"]["sender_id"]["open_id"] == "ou_user_1"
    assert payload["event"]["message"]["chat_id"] == "oc_21ac71794b2d0f24a79b2110adcc533c"
    assert payload["event"]["message"]["message_type"] == "text"
    assert payload["event"]["message"]["mentions"][0]["name"] == "Policy Runtime"


def test_event_to_payload_preserves_reply_fields_for_followup_binding() -> None:
    class ReplyMessage(DummyMessage):
        message_id = "om_reply_1"
        root_id = "om_bot_reply_1"
        parent_id = "om_bot_reply_1"
        thread_id = "omt_private_shared"
        chat_type = "p2p"

    class ReplyEvent(DummyEvent):
        message = ReplyMessage()

    class ReplyData(DummyData):
        event = ReplyEvent()

    payload = _event_to_payload(ReplyData())

    assert payload["event"]["message"]["message_id"] == "om_reply_1"
    assert payload["event"]["message"]["root_id"] == "om_bot_reply_1"
    assert payload["event"]["message"]["parent_id"] == "om_bot_reply_1"
    assert payload["event"]["message"]["thread_id"] == "omt_private_shared"
    assert payload["event"]["message"]["chat_type"] == "p2p"


def test_handle_message_delegates_to_shared_ingress_processor(monkeypatch) -> None:
    captured: list[dict[str, object]] = []

    monkeypatch.setattr(
        "policy_runtime.infrastructure.lark.long_connection.process_lark_event_payload",
        lambda payload, **kwargs: captured.append(payload) or {"accepted": True},
    )

    _handle_message(DummyData(), settings=RuntimeSettings())

    deadline = time.perf_counter() + 1
    while not captured and time.perf_counter() < deadline:
        time.sleep(0.01)
    assert captured[0]["event"]["message"]["message_id"] == "om_msg_1"


def test_handle_message_logs_received_and_completed(monkeypatch, caplog) -> None:
    monkeypatch.setattr(
        "policy_runtime.infrastructure.lark.long_connection.process_lark_event_payload",
        lambda payload, **kwargs: {"accepted": True, "duplicate": False},
    )

    with caplog.at_level(logging.INFO):
        result = _handle_message(DummyData(), settings=RuntimeSettings())
        completed_record = _wait_for_log_record(caplog, "lark.long_connection.message_completed")

    assert result == {"accepted": True}
    received_record = _wait_for_log_record(caplog, "lark.long_connection.message_received")
    queued_record = _wait_for_log_record(caplog, "lark.long_connection.message_queued")
    assert received_record.message_id == "om_msg_1"
    assert received_record.chat_id == "oc_21ac71794b2d0f24a79b2110adcc533c"
    assert queued_record.message_id == "om_msg_1"
    assert queued_record.latency_ms >= 0
    assert completed_record.message_id == "om_msg_1"
    assert completed_record.accepted is True
    assert completed_record.duplicate is False
    assert completed_record.latency_ms >= 0
    assert (
        "message_id=om_msg_1"
        in next(
            record.getMessage()
            for record in caplog.records
            if "lark.long_connection.message_completed" in record.getMessage()
        )
    )
    assert (
        "duplicate=False"
        in next(
            record.getMessage()
            for record in caplog.records
            if "lark.long_connection.message_completed" in record.getMessage()
        )
    )


def test_handle_message_logs_background_failure_without_reraising(monkeypatch, caplog) -> None:
    def _raise(_payload, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(
        "policy_runtime.infrastructure.lark.long_connection.process_lark_event_payload",
        _raise,
    )

    with caplog.at_level(logging.INFO):
        result = _handle_message(DummyData(), settings=RuntimeSettings())
        failed_record = _wait_for_log_record(caplog, "lark.long_connection.message_failed")

    assert result == {"accepted": True}
    received_record = _wait_for_log_record(caplog, "lark.long_connection.message_received")
    assert received_record.message_id == "om_msg_1"
    assert failed_record.message_id == "om_msg_1"
    assert failed_record.chat_id == "oc_21ac71794b2d0f24a79b2110adcc533c"
    assert failed_record.error == "boom"
    assert failed_record.latency_ms >= 0


def test_handle_message_queues_processing_without_blocking_event_loop(monkeypatch) -> None:
    started = threading.Event()
    release = threading.Event()
    calls: list[str] = []

    def _slow_process(payload, **kwargs):
        calls.append(payload["event"]["message"]["message_id"])
        started.set()
        release.wait(timeout=1)
        return {"accepted": True}

    monkeypatch.setattr(
        "policy_runtime.infrastructure.lark.long_connection.process_lark_event_payload",
        _slow_process,
    )

    start = time.perf_counter()
    result = _handle_message(DummyData(), settings=RuntimeSettings())
    elapsed_ms = int((time.perf_counter() - start) * 1000)

    assert result == {"accepted": True}
    assert elapsed_ms < 200
    assert started.wait(timeout=1)
    release.set()
    assert calls == ["om_msg_1"]


def test_handle_card_action_returns_shared_response(monkeypatch) -> None:
    class DummyCardHeader:
        event_id = "evt-card-1"
        token = "verification-token"
        create_time = "1711111111"
        event_type = "card.action.trigger"
        tenant_key = "tenant-1"
        app_id = "cli_runtime"

    class DummyOperator:
        tenant_key = "tenant-1"
        user_id = "u_123"
        open_id = "ou_123"
        union_id = None

    class DummyAction:
        value = {
            "action": "policy_insight_notification_receipt",
            "notification_id": "notif-1",
            "user_open_id": "ou_123",
        }
        tag = "button"
        option = None
        timezone = None
        name = None
        form_value = None
        input_value = None
        options = None
        checked = None

    class DummyContext:
        url = None
        preview_token = None
        open_message_id = "om_card_1"
        open_chat_id = "oc_group_1"

    class DummyCardEvent:
        operator = DummyOperator()
        token = "event-token"
        action = DummyAction()
        host = None
        delivery_type = None
        context = DummyContext()

    class DummyCardData:
        schema = "2.0"
        header = DummyCardHeader()
        event = DummyCardEvent()

    monkeypatch.setattr(
        "policy_runtime.infrastructure.lark.long_connection.process_lark_event_payload",
        lambda payload, **kwargs: {"toast": {"type": "success", "content": "ok"}, "payload": payload},
    )

    result = _handle_card_action(DummyCardData(), settings=RuntimeSettings())

    assert result["toast"]["type"] == "success"
    assert result["payload"]["event"]["action"]["value"]["notification_id"] == "notif-1"


class DummyClient:
    def __init__(self) -> None:
        self.connected = False
        self.disconnected = False
        self.ping_started = asyncio.Event()
        self.receive_started = asyncio.Event()
        self._conn = None
        self._conn_url = ""
        self._conn_id = ""
        self._service_id = ""

    async def _ping_loop(self) -> None:
        self.ping_started.set()
        await asyncio.Future()

    async def _receive_message_loop(self) -> None:
        self.receive_started.set()
        await asyncio.Future()

    async def _disconnect(self) -> None:
        self.disconnected = True


def test_connect_client_uses_public_dns_override_when_local_resolution_mismatches(
    monkeypatch,
) -> None:
    client = DummyClient()
    client._get_conn_url = lambda: (
        "wss://msg-frontier-sg.larksuite.com/ws/v2?device_id=device-1&service_id=service-1"
    )
    connect_calls: list[dict[str, object]] = []

    async def _run() -> None:
        async def _fake_connect(conn_url: str, *, target_ip: str | None = None) -> object:
            connect_calls.append({"conn_url": conn_url, "target_ip": target_ip})
            if target_ip is None:
                raise ConnectionResetError()
            return SimpleNamespace()

        monkeypatch.setattr(
            "policy_runtime.infrastructure.lark.long_connection._open_websocket_connection",
            _fake_connect,
        )
        monkeypatch.setattr(
            "policy_runtime.infrastructure.lark.long_connection._resolve_socket_addresses",
            lambda _host: ["28.0.0.22"],
        )
        monkeypatch.setattr(
            "policy_runtime.infrastructure.lark.long_connection._resolve_public_dns",
            lambda _host: ["23.58.144.139"],
        )

        payload = await _connect_client(client)
        assert payload["resolution_mode"] == "public_dns_override"
        assert payload["target_ip"] == "23.58.144.139"

    asyncio.run(_run())

    assert connect_calls == [
        {
            "conn_url": (
                "wss://msg-frontier-sg.larksuite.com/ws/v2?device_id=device-1&service_id=service-1"
            ),
            "target_ip": None,
        },
        {
            "conn_url": (
                "wss://msg-frontier-sg.larksuite.com/ws/v2?device_id=device-1&service_id=service-1"
            ),
            "target_ip": "23.58.144.139",
        },
    ]
    assert client._conn is not None
    assert client._conn_id == "device-1"
    assert client._service_id == "service-1"


def test_connect_client_falls_back_to_feishu_domain_on_incorrect_domain_name(
    monkeypatch,
) -> None:
    client = DummyClient()
    client._domain = "https://open.larksuite.com"

    def _get_conn_url() -> str:
        if client._domain == "https://open.larksuite.com":
            raise ClientException(1000040351, "Incorrect domain name")
        return "wss://msg-frontier-sg.feishu.cn/ws/v2?device_id=device-1&service_id=service-1"

    client._get_conn_url = _get_conn_url
    connect_calls: list[dict[str, object]] = []

    async def _run() -> None:
        async def _fake_connect(conn_url: str, *, target_ip: str | None = None) -> object:
            connect_calls.append({"conn_url": conn_url, "target_ip": target_ip})
            return SimpleNamespace()

        monkeypatch.setattr(
            "policy_runtime.infrastructure.lark.long_connection._open_websocket_connection",
            _fake_connect,
        )

        payload = await _connect_client(client)
        assert payload["resolution_mode"] == "direct"
        assert payload["target_ip"] is None

    asyncio.run(_run())

    assert client._domain == "https://open.feishu.cn"
    assert connect_calls == [
        {
            "conn_url": (
                "wss://msg-frontier-sg.feishu.cn/ws/v2?device_id=device-1&service_id=service-1"
            ),
            "target_ip": None,
        },
    ]
    assert client._conn is not None
    assert client._conn_id == "device-1"
    assert client._service_id == "service-1"


def test_run_long_connection_client_connects_and_disconnects_on_cancel(monkeypatch) -> None:
    client = DummyClient()

    async def _run() -> None:
        async def _fake_connect(_client: DummyClient) -> dict[str, object]:
            _client.connected = True
            return {
                "host": "msg-frontier-sg.larksuite.com",
                "conn_id": "device-1",
                "service_id": "service-1",
                "resolution_mode": "direct",
                "target_ip": None,
                "local_ips": ["23.58.144.139"],
            }

        monkeypatch.setattr(
            "policy_runtime.infrastructure.lark.long_connection._connect_client",
            _fake_connect,
        )

        task = asyncio.create_task(_run_long_connection_client(client))
        await asyncio.wait_for(client.receive_started.wait(), timeout=5)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(_run())

    assert client.connected is True
    assert client.disconnected is True


def test_runtime_domain_uses_configured_larksuite_value() -> None:
    settings = RuntimeSettings(lark_domain="https://open.larksuite.com")

    assert _runtime_domain(settings) == "https://open.larksuite.com"


def test_run_lark_long_connection_passes_configured_domain_into_sdk_client(monkeypatch) -> None:
    captured: dict[str, object] = {}

    monkeypatch.setattr(
        "policy_runtime.infrastructure.lark.long_connection.RuntimeSettings.from_env",
        lambda: RuntimeSettings(
            lark_app_id="cli_runtime",
            lark_app_secret="secret_runtime",
            lark_domain="https://open.larksuite.com",
            lark_verification_token="verification-token",
            lark_encrypt_key="encrypt-key",
        ),
    )
    monkeypatch.setattr(
        "policy_runtime.infrastructure.lark.long_connection._acquire_single_instance_lock",
        lambda: object(),
    )
    monkeypatch.setattr(
        "policy_runtime.infrastructure.lark.long_connection._release_single_instance_lock",
        lambda _handle: None,
    )

    class FakeBuilder:
        def register_p2_im_message_receive_v1(self, _handler):
            return self

        def register_p2_card_action_trigger(self, _handler):
            return self

        def build(self):
            return "event-handler"

    class FakeDispatcherHandler:
        @staticmethod
        def builder(_encrypt_key, _verification_token, _log_level):
            return FakeBuilder()

    class FakeClient:
        def __init__(self, app_id, app_secret, *, log_level, event_handler, auto_reconnect, domain):
            captured["app_id"] = app_id
            captured["app_secret"] = app_secret
            captured["log_level"] = log_level
            captured["event_handler"] = event_handler
            captured["auto_reconnect"] = auto_reconnect
            captured["domain"] = domain

    class FakeWsModule:
        class client:
            loop = None

        Client = FakeClient

    class FakeLarkModule:
        EventDispatcherHandler = FakeDispatcherHandler
        LogLevel = SimpleNamespace(INFO="INFO")
        ws = FakeWsModule

    monkeypatch.setitem(__import__("sys").modules, "lark_oapi", FakeLarkModule())
    monkeypatch.setitem(__import__("sys").modules, "lark_oapi.ws", FakeWsModule())
    monkeypatch.setattr(
        "policy_runtime.infrastructure.lark.long_connection._run_long_connection_client",
        lambda _client: asyncio.sleep(0),
    )

    from policy_runtime.infrastructure import lark as _unused  # noqa: F401

    run_lark_long_connection()

    assert captured["domain"] == "https://open.larksuite.com"


def test_long_connection_diagnostics_reflect_runtime_config() -> None:
    status = diagnostic_long_connection_status(
        RuntimeSettings(
            lark_app_id="cli_runtime",
            lark_app_secret="secret_runtime",
            lark_domain="https://open.larksuite.com",
            lark_verification_token="verification-token",
            lark_encrypt_key="encrypt-key",
        )
    )

    assert status["enabled"] is True
    assert status["configured"] is True
    assert status["domain"] == "https://open.larksuite.com"
    assert status["lock_path"].endswith("policy_insight_runtime_lark_long.lock")
