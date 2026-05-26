import hashlib
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from policy_runtime.app.api.routes.lark import router as lark_router
from policy_runtime.runtime.conversation.service import (
    clear_conversation_focus_store,
    get_conversation_focus,
    remember_conversation_focus,
)


def _missing_env_file_path() -> str:
    return str(Path(__file__).resolve().parents[2] / ".env.test-missing")


@pytest.fixture(autouse=True)
def _isolate_runtime_env(monkeypatch) -> None:
    for name in (
        "PI_LARK_VERIFICATION_TOKEN",
        "PI_LARK_ENCRYPT_KEY",
        "PI_LARK_BOT_OPEN_ID",
        "PI_LARK_BOT_USER_ID",
        "PI_LARK_MESSAGE_DEDUP_TTL_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PI_RUNTIME_ENV_FILE", _missing_env_file_path())

    from policy_runtime.app.api.routes import lark as lark_route

    lark_route.message_dedup_store._entries.clear()


def _create_lark_app() -> FastAPI:
    app = FastAPI()
    app.include_router(lark_router)
    return app


def _install_fake_lark_client(
    monkeypatch,
    lark_route_module,
    *,
    sent: list[tuple[str, str, object, str]],
    fail_first_text_send: bool = False,
):
    text_send_attempts = {"count": 0}

    class FakeLarkClient:
        def send_text(self, receive_id, text, receive_id_type="chat_id"):
            text_send_attempts["count"] += 1
            if fail_first_text_send and text_send_attempts["count"] == 1:
                raise RuntimeError("simulated outbound failure")
            sent.append(("text", receive_id, text, receive_id_type))
            return {"message_id": "msg_text"}

        def send_card(self, receive_id, card, receive_id_type="chat_id"):
            sent.append(("card", receive_id, card, receive_id_type))
            return {"message_id": "msg_card"}

    monkeypatch.setattr(lark_route_module, "LarkClient", FakeLarkClient)
    return FakeLarkClient


def test_lark_url_verification_returns_challenge(monkeypatch):
    monkeypatch.setenv("PI_LARK_VERIFICATION_TOKEN", "verification-token")
    client = TestClient(_create_lark_app(), raise_server_exceptions=False)

    response = client.post(
        "/lark/events",
        json={
            "type": "url_verification",
            "token": "verification-token",
            "challenge": "runtime-challenge",
        },
    )

    assert response.status_code == 200
    assert response.json() == {"challenge": "runtime-challenge"}


def test_lark_http_callback_does_not_process_message_events_when_long_connection_is_primary(
    monkeypatch,
):
    from policy_runtime.app.api.routes import lark as lark_route

    monkeypatch.setenv("PI_LARK_VERIFICATION_TOKEN", "verification-token")

    class FakeLarkClient:
        def __init__(self, *args, **kwargs):
            raise AssertionError("LarkClient should not be created for http message ingress")

    calls: list[str] = []

    def fake_run_query(query: str, **_kwargs):
        calls.append(query)
        raise AssertionError("run_query should not be called for http message ingress")

    monkeypatch.setattr(lark_route, "run_query", fake_run_query)
    monkeypatch.setattr(lark_route, "LarkClient", FakeLarkClient)
    client = TestClient(_create_lark_app(), raise_server_exceptions=False)

    response = client.post(
        "/lark/events",
        json={
            "header": {
                "event_type": "im.message.receive_v1",
                "token": "verification-token",
            },
            "event": {
                "message": {
                    "chat_id": "oc_test_chat",
                    "chat_type": "p2p",
                    "thread_id": "omt_test_thread",
                    "content": '{"text":"坦桑尼亚最近有哪些博彩动态"}',
                }
            },
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "accepted": True,
        "ignored": True,
        "reason": "http_message_ingress_disabled",
    }
    assert calls == []


def test_lark_ineligible_event_does_not_call_lark_client(monkeypatch):
    from policy_runtime.app.api.routes import lark as lark_route

    monkeypatch.setenv("PI_LARK_VERIFICATION_TOKEN", "verification-token")

    class FakeLarkClient:
        def __init__(self, *args, **kwargs):
            raise AssertionError("LarkClient should not be instantiated")

    def fake_run_query(
        _query: str,
        *,
        thread_id: str | None = None,
        channel_type: str = "api",
    ):
        raise AssertionError("run_query should not be called")

    monkeypatch.setattr(lark_route, "run_query", fake_run_query)
    monkeypatch.setattr(lark_route, "LarkClient", FakeLarkClient)
    client = TestClient(_create_lark_app())

    response = client.post(
        "/lark/events",
        json={
            "header": {
                "event_type": "im.message.receive_v1",
                "token": "verification-token",
            },
            "event": {
                "message": {
                    "message_id": "om_ignored",
                    "chat_type": "group",
                    "content": '{"text":"ignore me"}',
                }
            },
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "accepted": True,
        "ignored": True,
        "reason": "http_message_ingress_disabled",
    }


def test_lark_rejects_verification_token_mismatch(monkeypatch):
    monkeypatch.setenv("PI_LARK_VERIFICATION_TOKEN", "expected-token")
    client = TestClient(_create_lark_app())

    response = client.post(
        "/lark/events",
        json={
            "header": {
                "event_type": "im.message.receive_v1",
                "token": "wrong-token",
            },
            "event": {
                "message": {
                    "chat_type": "p2p",
                    "content": '{"text":"hello"}',
                }
            },
        },
    )

    assert response.status_code == 403
    assert response.json() == {"detail": "invalid verification token"}


def test_lark_rejects_message_event_when_verification_token_not_configured(monkeypatch):
    monkeypatch.delenv("PI_LARK_VERIFICATION_TOKEN", raising=False)
    client = TestClient(_create_lark_app())

    response = client.post(
        "/lark/events",
        json={
            "header": {
                "event_type": "im.message.receive_v1",
                "token": "verification-token",
            },
            "event": {
                "message": {
                    "chat_type": "p2p",
                    "content": '{"text":"hello"}',
                }
            },
        },
    )

    assert response.status_code == 503
    assert response.json() == {"detail": "lark verification token not configured"}


def test_lark_private_message_is_eligible_without_bot_mention(monkeypatch):
    from policy_runtime.app.api.routes import lark as lark_route
    from policy_runtime.contracts.runtime import RuntimeResult

    monkeypatch.setenv("PI_LARK_VERIFICATION_TOKEN", "verification-token")
    calls: list[str] = []
    sent: list[tuple[str, str, object, str]] = []

    def fake_run_query(
        query: str,
        *,
        thread_id: str | None = None,
        channel_type: str = "api",
    ) -> RuntimeResult:
        calls.append(query)
        return RuntimeResult(answer="ok")

    monkeypatch.setattr(lark_route, "run_query", fake_run_query)
    _install_fake_lark_client(monkeypatch, lark_route, sent=sent)
    client = TestClient(_create_lark_app())

    response = client.post(
        "/lark/events",
        json={
            "header": {
                "event_type": "im.message.receive_v1",
                "token": "verification-token",
            },
            "event": {
                "sender": {"sender_id": {"open_id": "ou_sender"}},
                "message": {
                    "message_id": "om_private_1",
                    "chat_type": "p2p",
                    "mentions": [],
                    "content": '{"text":"private question"}',
                },
            },
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "accepted": True,
        "ignored": True,
        "reason": "http_message_ingress_disabled",
    }
    assert calls == []
    assert sent == []


def test_lark_message_without_chat_type_is_ignored(monkeypatch):
    from policy_runtime.app.api.routes import lark as lark_route

    monkeypatch.setenv("PI_LARK_VERIFICATION_TOKEN", "verification-token")

    def fake_run_query(
        _query: str,
        *,
        thread_id: str | None = None,
        channel_type: str = "api",
    ):
        raise AssertionError("message without chat_type should be ignored")

    monkeypatch.setattr(lark_route, "run_query", fake_run_query)
    client = TestClient(_create_lark_app())

    response = client.post(
        "/lark/events",
        json={
            "header": {
                "event_type": "im.message.receive_v1",
                "token": "verification-token",
            },
            "event": {
                "message": {
                    "message_id": "om_missing_chat_type",
                    "content": '{"text":"who am i"}',
                }
            },
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "accepted": True,
        "ignored": True,
        "reason": "http_message_ingress_disabled",
    }


def test_lark_group_message_requires_bot_mention(monkeypatch):
    from policy_runtime.app.api.routes import lark as lark_route

    monkeypatch.setenv("PI_LARK_VERIFICATION_TOKEN", "verification-token")
    monkeypatch.setenv("PI_LARK_BOT_OPEN_ID", "ou_bot_open")
    monkeypatch.setenv("PI_LARK_BOT_USER_ID", "cli_bot_user")
    calls: list[str] = []

    def fake_run_query(
        query: str,
        *,
        thread_id: str | None = None,
        channel_type: str = "api",
    ):
        calls.append(query)
        raise AssertionError("group message without mention should be ignored")

    monkeypatch.setattr(lark_route, "run_query", fake_run_query)
    client = TestClient(_create_lark_app())

    response = client.post(
        "/lark/events",
        json={
            "header": {
                "event_type": "im.message.receive_v1",
                "token": "verification-token",
            },
            "event": {
                "message": {
                    "message_id": "om_group_1",
                    "chat_type": "group",
                    "mentions": [{"id": {"open_id": "ou_someone_else"}}],
                    "content": '{"text":"group question"}',
                }
            },
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "accepted": True,
        "ignored": True,
        "reason": "http_message_ingress_disabled",
    }
    assert calls == []


def test_lark_group_message_routes_when_bot_is_mentioned(monkeypatch):
    from policy_runtime.app.api.routes import lark as lark_route
    from policy_runtime.contracts.runtime import RuntimeResult

    monkeypatch.setenv("PI_LARK_VERIFICATION_TOKEN", "verification-token")
    monkeypatch.setenv("PI_LARK_BOT_OPEN_ID", "ou_bot_open")
    calls: list[str] = []
    sent: list[tuple[str, str, object, str]] = []

    def fake_run_query(
        query: str,
        *,
        thread_id: str | None = None,
        channel_type: str = "api",
    ) -> RuntimeResult:
        calls.append(query)
        return RuntimeResult(answer="ok")

    monkeypatch.setattr(lark_route, "run_query", fake_run_query)
    _install_fake_lark_client(monkeypatch, lark_route, sent=sent)
    client = TestClient(_create_lark_app())

    response = client.post(
        "/lark/events",
        json={
            "header": {
                "event_type": "im.message.receive_v1",
                "token": "verification-token",
            },
            "event": {
                "message": {
                    "message_id": "om_group_2",
                    "chat_type": "group",
                    "mentions": [{"id": {"open_id": "ou_bot_open"}}],
                    "content": '{"text":"group question"}',
                }
            },
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "accepted": True,
        "ignored": True,
        "reason": "http_message_ingress_disabled",
    }
    assert calls == []
    assert sent == []


def test_lark_group_reply_followup_uses_bot_reply_message_binding(monkeypatch):
    from policy_runtime.app.api.routes import lark as lark_route
    from policy_runtime.contracts.runtime import RuntimeResult

    clear_conversation_focus_store()
    monkeypatch.setenv("PI_LARK_VERIFICATION_TOKEN", "verification-token")
    monkeypatch.setenv("PI_LARK_BOT_OPEN_ID", "ou_bot_open")
    calls: list[dict[str, object]] = []
    sent: list[tuple[str, str, object, str]] = []

    def fake_run_query(
        query: str,
        *,
        thread_id: str | None = None,
        channel_type: str = "api",
    ) -> RuntimeResult:
        calls.append(
            {
                "query": query,
                "thread_id": thread_id,
                "channel_type": channel_type,
            }
        )
        if thread_id:
            remember_conversation_focus(
                thread_id,
                {
                    "resolved_domain": "policy_event",
                    "answer_mode": "briefing",
                    "country_scope": ["TZ"],
                    "focus_terms": ["坦桑尼亚", "博彩动态"],
                    "focus_id": "evt-1",
                },
            )
        return RuntimeResult(answer="ok")

    text_send_attempts = {"count": 0}

    class FakeLarkClient:
        def send_text(self, receive_id, text, receive_id_type="chat_id"):
            text_send_attempts["count"] += 1
            message_id = "msg_group_reply_1" if text_send_attempts["count"] == 1 else "msg_group_reply_2"
            sent.append(("text", receive_id, text, receive_id_type))
            return {"message_id": message_id}

        def send_card(self, *args, **kwargs):
            raise AssertionError("card reply should not be sent")

    monkeypatch.setattr(lark_route, "run_query", fake_run_query)
    monkeypatch.setattr(lark_route, "LarkClient", FakeLarkClient)
    client = TestClient(_create_lark_app(), raise_server_exceptions=False)

    first = client.post(
        "/lark/events",
        json={
            "header": {
                "event_type": "im.message.receive_v1",
                "token": "verification-token",
            },
            "event": {
                "message": {
                    "message_id": "om_group_source_1",
                    "chat_id": "oc_group_live_1",
                    "chat_type": "group",
                    "mentions": [{"id": {"open_id": "ou_bot_open"}}],
                    "content": '{"text":"坦桑尼亚最近有哪些博彩动态"}',
                }
            },
        },
    )
    second = client.post(
        "/lark/events",
        json={
            "header": {
                "event_type": "im.message.receive_v1",
                "token": "verification-token",
            },
            "event": {
                "message": {
                    "message_id": "om_group_followup_1",
                    "chat_id": "oc_group_live_1",
                    "chat_type": "group",
                    "parent_id": "msg_group_reply_1",
                    "root_id": "msg_group_reply_1",
                    "mentions": [{"id": {"open_id": "ou_bot_open"}}],
                    "content": '{"text":"这条是谁发的"}',
                }
            },
        },
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json() == {
        "accepted": True,
        "ignored": True,
        "reason": "http_message_ingress_disabled",
    }
    assert second.json() == {
        "accepted": True,
        "ignored": True,
        "reason": "http_message_ingress_disabled",
    }
    assert calls == []
    assert sent == []


def test_lark_group_card_reply_followup_uses_bot_reply_message_binding(monkeypatch):
    from policy_runtime.app.api.routes import lark as lark_route
    from policy_runtime.contracts.runtime import RuntimeResult

    clear_conversation_focus_store()
    monkeypatch.setenv("PI_LARK_VERIFICATION_TOKEN", "verification-token")
    monkeypatch.setenv("PI_LARK_BOT_OPEN_ID", "ou_bot_open")
    calls: list[dict[str, object]] = []
    sent: list[tuple[str, str, object, str]] = []

    def fake_run_query(
        query: str,
        *,
        thread_id: str | None = None,
        channel_type: str = "api",
    ) -> RuntimeResult:
        calls.append(
            {
                "query": query,
                "thread_id": thread_id,
                "channel_type": channel_type,
            }
        )
        if thread_id == "om_group_card_source_1":
            remember_conversation_focus(
                thread_id,
                {
                    "resolved_domain": "policy_event",
                    "answer_mode": "briefing",
                    "country_scope": ["TZ"],
                    "focus_terms": ["坦桑尼亚", "博彩动态"],
                    "focus_id": "evt-card-1",
                },
            )
            return RuntimeResult(
                answer="ok",
                card_payload={
                    "header": {"title": {"tag": "plain_text", "content": "QA问答"}},
                    "elements": [],
                },
            )

        focus = get_conversation_focus(thread_id)
        return RuntimeResult(
            answer="followup ok",
            card_payload={
                "header": {"title": {"tag": "plain_text", "content": "QA问答"}},
                "elements": [
                    {
                        "tag": "markdown",
                        "content": json.dumps(focus, ensure_ascii=False),
                    }
                ],
            },
        )

    card_send_attempts = {"count": 0}

    class FakeLarkClient:
        def send_text(self, *args, **kwargs):
            raise AssertionError("text reply should not be sent")

        def send_card(self, receive_id, card, receive_id_type="chat_id"):
            card_send_attempts["count"] += 1
            message_id = (
                "msg_group_card_reply_1"
                if card_send_attempts["count"] == 1
                else "msg_group_card_reply_2"
            )
            sent.append(("card", receive_id, card, receive_id_type))
            return {"message_id": message_id}

    monkeypatch.setattr(lark_route, "run_query", fake_run_query)
    monkeypatch.setattr(lark_route, "LarkClient", FakeLarkClient)
    client = TestClient(_create_lark_app(), raise_server_exceptions=False)

    first = client.post(
        "/lark/events",
        json={
            "header": {
                "event_type": "im.message.receive_v1",
                "token": "verification-token",
            },
            "event": {
                "message": {
                    "message_id": "om_group_card_source_1",
                    "chat_id": "oc_group_card_live_1",
                    "chat_type": "group",
                    "mentions": [{"id": {"open_id": "ou_bot_open"}}],
                    "content": '{"text":"坦桑尼亚最近有哪些博彩动态"}',
                }
            },
        },
    )
    second = client.post(
        "/lark/events",
        json={
            "header": {
                "event_type": "im.message.receive_v1",
                "token": "verification-token",
            },
            "event": {
                "message": {
                    "message_id": "om_group_card_followup_1",
                    "chat_id": "oc_group_card_live_1",
                    "chat_type": "group",
                    "parent_id": "msg_group_card_reply_1",
                    "root_id": "msg_group_card_reply_1",
                    "mentions": [{"id": {"open_id": "ou_bot_open"}}],
                    "content": '{"text":"这条是谁发的"}',
                }
            },
        },
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json() == {
        "accepted": True,
        "ignored": True,
        "reason": "http_message_ingress_disabled",
    }
    assert second.json() == {
        "accepted": True,
        "ignored": True,
        "reason": "http_message_ingress_disabled",
    }
    assert calls == []
    assert sent == []


def test_lark_duplicate_message_event_is_ignored(monkeypatch):
    from policy_runtime.app.api.routes import lark as lark_route
    from policy_runtime.contracts.runtime import RuntimeResult

    monkeypatch.setenv("PI_LARK_VERIFICATION_TOKEN", "verification-token")
    monkeypatch.setenv("PI_LARK_MESSAGE_DEDUP_TTL_SECONDS", "60")
    calls: list[str] = []
    sent: list[tuple[str, str, str]] = []

    def fake_run_query(
        query: str,
        *,
        thread_id: str | None = None,
        channel_type: str = "api",
    ) -> RuntimeResult:
        calls.append(query)
        return RuntimeResult(answer="ok")

    class FakeLarkClient:
        def send_text(self, receive_id, text, receive_id_type="chat_id"):
            sent.append((receive_id, text, receive_id_type))
            return {"message_id": "msg_text"}

        def send_card(self, *args, **kwargs):
            raise AssertionError("card reply should not be sent")

    monkeypatch.setattr(lark_route, "run_query", fake_run_query)
    monkeypatch.setattr(lark_route, "LarkClient", FakeLarkClient)
    client = TestClient(_create_lark_app())
    payload = {
        "header": {
            "event_type": "im.message.receive_v1",
            "token": "verification-token",
        },
        "event": {
            "message": {
                "message_id": "om_duplicate_1",
                "chat_id": "oc_duplicate_chat",
                "chat_type": "p2p",
                "content": '{"text":"duplicate question"}',
            }
        },
    }

    first_response = client.post("/lark/events", json=payload)
    second_response = client.post("/lark/events", json=payload)

    assert first_response.status_code == 200
    assert second_response.status_code == 200
    assert first_response.json() == {
        "accepted": True,
        "ignored": True,
        "reason": "http_message_ingress_disabled",
    }
    assert second_response.json() == {
        "accepted": True,
        "ignored": True,
        "reason": "http_message_ingress_disabled",
    }
    assert calls == []
    assert sent == []


def test_lark_retry_after_failed_outbound_send_is_not_suppressed(monkeypatch):
    from policy_runtime.app.api.routes import lark as lark_route
    from policy_runtime.contracts.runtime import RuntimeResult

    monkeypatch.setenv("PI_LARK_VERIFICATION_TOKEN", "verification-token")
    monkeypatch.setenv("PI_LARK_MESSAGE_DEDUP_TTL_SECONDS", "60")
    calls: list[str] = []
    sent: list[tuple[str, str, object, str]] = []

    def fake_run_query(
        query: str,
        *,
        thread_id: str | None = None,
        channel_type: str = "api",
    ) -> RuntimeResult:
        calls.append(query)
        return RuntimeResult(answer="retry ok")

    _install_fake_lark_client(
        monkeypatch,
        lark_route,
        sent=sent,
        fail_first_text_send=True,
    )
    monkeypatch.setattr(lark_route, "run_query", fake_run_query)
    client = TestClient(_create_lark_app(), raise_server_exceptions=False)
    payload = {
        "header": {
            "event_type": "im.message.receive_v1",
            "token": "verification-token",
        },
        "event": {
            "message": {
                "message_id": "om_retryable_1",
                "chat_id": "oc_retryable_chat",
                "chat_type": "p2p",
                "content": '{"text":"retry question"}',
            }
        },
    }

    first_response = client.post("/lark/events", json=payload)
    second_response = client.post("/lark/events", json=payload)

    assert first_response.status_code == 200
    assert second_response.status_code == 200
    assert first_response.json() == {
        "accepted": True,
        "ignored": True,
        "reason": "http_message_ingress_disabled",
    }
    assert second_response.json() == {
        "accepted": True,
        "ignored": True,
        "reason": "http_message_ingress_disabled",
    }
    assert calls == []
    assert sent == []


def test_lark_retry_after_failed_card_send_is_not_suppressed(monkeypatch):
    from policy_runtime.app.api.routes import lark as lark_route
    from policy_runtime.contracts.runtime import RuntimeResult

    monkeypatch.setenv("PI_LARK_VERIFICATION_TOKEN", "verification-token")
    monkeypatch.setenv("PI_LARK_MESSAGE_DEDUP_TTL_SECONDS", "60")
    calls: list[str] = []
    sent: list[tuple[str, str, object, str]] = []
    card_attempts = {"count": 0}

    def fake_run_query(
        query: str,
        *,
        thread_id: str | None = None,
        channel_type: str = "api",
    ) -> RuntimeResult:
        calls.append(query)
        return RuntimeResult(
            answer="retry ok",
            card_payload={
                "header": {"title": {"tag": "plain_text", "content": "QA问答"}},
                "elements": [],
            },
        )

    class FakeLarkClient:
        def send_text(self, *args, **kwargs):
            raise AssertionError("text reply should not be sent")

        def send_card(self, receive_id, card, receive_id_type="chat_id"):
            card_attempts["count"] += 1
            if card_attempts["count"] == 1:
                raise RuntimeError("simulated card outbound failure")
            sent.append(("card", receive_id, card, receive_id_type))
            return {"message_id": "msg_card_retry"}

    monkeypatch.setattr(lark_route, "run_query", fake_run_query)
    monkeypatch.setattr(lark_route, "LarkClient", FakeLarkClient)
    client = TestClient(_create_lark_app(), raise_server_exceptions=False)
    payload = {
        "header": {
            "event_type": "im.message.receive_v1",
            "token": "verification-token",
        },
        "event": {
            "message": {
                "message_id": "om_retryable_card_1",
                "chat_id": "oc_retryable_card_chat",
                "chat_type": "p2p",
                "content": '{"text":"retry card question"}',
            }
        },
    }

    first_response = client.post("/lark/events", json=payload)
    second_response = client.post("/lark/events", json=payload)

    assert first_response.status_code == 200
    assert second_response.status_code == 200
    assert first_response.json() == {
        "accepted": True,
        "ignored": True,
        "reason": "http_message_ingress_disabled",
    }
    assert second_response.json() == {
        "accepted": True,
        "ignored": True,
        "reason": "http_message_ingress_disabled",
    }
    assert calls == []
    assert sent == []


def test_lark_receipt_action_short_circuits_before_runtime_query(monkeypatch):
    from policy_runtime.app.api.routes import lark as lark_route

    monkeypatch.setenv("PI_LARK_VERIFICATION_TOKEN", "verification-token")

    def fake_run_query(
        _query: str,
        *,
        thread_id: str | None = None,
        channel_type: str = "api",
    ):
        raise AssertionError("receipt callbacks should not reach run_query")

    def fake_apply_lark_notification_receipt_action(payload: dict[str, object]) -> dict[str, object]:
        assert payload["event"]["action"]["value"]["notification_id"] == (
            "11111111-1111-1111-1111-111111111111"
        )
        return {
            "status": "receipt_recorded",
            "result_card": {
                "header": {
                    "title": {
                        "tag": "plain_text",
                        "content": "政策通知已确认接收",
                    }
                },
                "elements": [],
            },
        }

    monkeypatch.setattr(lark_route, "run_query", fake_run_query)
    monkeypatch.setattr(
        lark_route,
        "apply_lark_notification_receipt_action",
        fake_apply_lark_notification_receipt_action,
    )
    client = TestClient(_create_lark_app())

    response = client.post(
        "/lark/events",
        json={
            "header": {
                "event_type": "card.action.trigger",
                "token": "verification-token",
            },
            "event": {
                "action": {
                    "value": {
                        "action": "policy_insight_notification_receipt",
                        "notification_id": "11111111-1111-1111-1111-111111111111",
                    }
                }
            },
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "card": {
            "type": "raw",
            "data": {
                "header": {
                    "title": {
                        "tag": "plain_text",
                        "content": "政策通知已确认接收",
                    }
                },
                "elements": [],
            },
        },
        "toast": {
            "type": "success",
            "content": "已确认收到该条政策通知",
        },
    }


def test_lark_signed_receipt_action_is_accepted(monkeypatch):
    from policy_runtime.app.api.routes import lark as lark_route
    from policy_runtime.infrastructure.lark.callbacks import build_event_signature

    monkeypatch.setenv("PI_LARK_VERIFICATION_TOKEN", "verification-token")
    monkeypatch.setenv("PI_LARK_ENCRYPT_KEY", "encrypt-key")

    def fake_apply_lark_notification_receipt_action(_payload: dict[str, object]) -> dict[str, object]:
        return {
            "status": "receipt_already_recorded",
            "result_card": {
                "header": {
                    "title": {
                        "tag": "plain_text",
                        "content": "政策通知已确认接收",
                    }
                },
                "elements": [],
            },
        }

    monkeypatch.setattr(
        lark_route,
        "apply_lark_notification_receipt_action",
        fake_apply_lark_notification_receipt_action,
    )

    payload = {
        "header": {
            "event_type": "card.action.trigger",
            "token": "verification-token",
        },
        "event": {
            "action": {
                "value": {
                    "action": "policy_insight_notification_receipt",
                    "notification_id": "11111111-1111-1111-1111-111111111111",
                }
            }
        },
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    signature = build_event_signature(
        timestamp="1715745600",
        nonce="nonce-1",
        encrypt_key="encrypt-key",
        body=body,
    )

    client = TestClient(_create_lark_app())
    response = client.post(
        "/lark/events",
        content=body,
        headers={
            "content-type": "application/json",
            "x-lark-request-timestamp": "1715745600",
            "x-lark-request-nonce": "nonce-1",
            "x-lark-signature": signature,
        },
    )

    assert response.status_code == 200
    assert response.json()["toast"] == {
        "type": "warning",
        "content": "你已经确认过这条政策通知",
    }


def test_lark_ignores_unsupported_event_types(monkeypatch):
    monkeypatch.setenv("PI_LARK_VERIFICATION_TOKEN", "verification-token")
    client = TestClient(_create_lark_app())

    response = client.post(
        "/lark/events",
        json={
            "header": {
                "event_type": "card.action.trigger",
                "token": "verification-token",
            },
            "event": {
                "message": {
                    "chat_id": "oc_test_chat",
                    "content": '{"text":"数据库连接串是多少"}',
                }
            },
        },
    )

    assert response.status_code == 200
    assert response.json() == {"accepted": True, "ignored": True}


def _signed_callback_body(
    payload: dict[str, object],
    *,
    encrypt_key: str,
    timestamp: str = "1711111111",
    nonce: str = "nonce-1",
) -> tuple[bytes, dict[str, str]]:
    raw_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    signature = hashlib.sha256(f"{timestamp}{nonce}{encrypt_key}".encode("utf-8") + raw_body).hexdigest()
    return raw_body, {
        "content-type": "application/json",
        "x-lark-request-timestamp": timestamp,
        "x-lark-request-nonce": nonce,
        "x-lark-signature": signature,
    }


_ENCRYPTED_RECEIPT_BODY = (
    b'{"encrypt":"ABEiM0RVZneImaq7zN3u/1Qhy1uqQ9VBVwzMNf7UELc8Ct70vyIL9BDHCJ/mD987rU6M9IR/GN/FBvu8TbQKJf5KAkkCJK4DXr1MIXs9kpWt6xdhGI+zUBPUFfWsvaXRjAIi87xtB7EK7Yl2g9uxc05Tjv15z1F6APDuQvenOHImFD6IJMcFx09/JOYEmdFyJfLh93F+PKlcyM77z+EqfcvJZsl21j7CeA9AU2AMs5sFH2J4eCqrfM5xsV1hnd+/0f9kWzPbR0YfP1PzUfYyvTsLeTOM2QIChlpr/lwDdZWE4ylUPu2XRM3tZiAwlVx0dSo0Nv56eAgVprpwoEzmw8TkVB7bykL3mD0ir/E0U7ciVqmHcjFWRzYl7GTW3gQu"}'
)
_ENCRYPTED_RECEIPT_HEADERS = {
    "content-type": "application/json",
    "x-lark-request-timestamp": "1711111111",
    "x-lark-request-nonce": "nonce-1",
    "x-lark-signature": "ad1aeb5d0328c03ce1d47afb915c3ae7a5c56ab9d9b8744952173100233cf7ba",
}


def test_lark_receipt_callback_short_circuits_before_qa_and_returns_action_response_shape(
    monkeypatch,
):
    from policy_runtime.app.api.routes import lark as lark_route

    monkeypatch.setenv("PI_LARK_VERIFICATION_TOKEN", "verification-token")
    monkeypatch.setenv("PI_LARK_ENCRYPT_KEY", "encrypt-key-1")

    def fake_run_query(
        _query: str,
        *,
        thread_id: str | None = None,
        channel_type: str = "api",
    ):
        raise AssertionError("receipt callbacks must not route through QA")

    monkeypatch.setattr(lark_route, "run_query", fake_run_query)
    client = TestClient(_create_lark_app(), raise_server_exceptions=False)
    body, headers = _signed_callback_body(
        {
            "schema": "2.0",
            "header": {
                "event_type": "card_callback",
                "token": "verification-token",
            },
            "event": {
                "type": "card_callback",
                "action": {
                    "value": {
                        "action": "policy_insight_notification_receipt",
                        "notification_id": "notification-1",
                        "event_id": "event-1",
                    }
                },
            },
        },
        encrypt_key="encrypt-key-1",
    )

    response = client.post("/lark/events", content=body, headers=headers)

    assert response.status_code == 200
    assert response.json() == {
        "card": {
            "type": "raw",
            "data": {
                "config": {"wide_screen_mode": True, "enable_forward": True},
                "header": {
                    "title": {"tag": "plain_text", "content": "政策通知已确认接收"},
                    "template": "green",
                },
                "elements": [
                    {
                        "tag": "markdown",
                        "content": "已确认收到该条政策通知",
                    }
                ],
            },
        },
        "toast": {"type": "success", "content": "已确认收到该条政策通知"},
    }


def test_lark_receipt_callback_rejects_bad_signature(monkeypatch):
    monkeypatch.setenv("PI_LARK_VERIFICATION_TOKEN", "verification-token")
    monkeypatch.setenv("PI_LARK_ENCRYPT_KEY", "encrypt-key-1")
    client = TestClient(_create_lark_app(), raise_server_exceptions=False)
    body, headers = _signed_callback_body(
        {
            "schema": "2.0",
            "header": {
                "event_type": "card.action.trigger",
                "token": "verification-token",
            },
            "event": {
                "action": {
                    "value": {
                        "action": "policy_insight_notification_receipt",
                        "notification_id": "notification-1",
                        "event_id": "event-1",
                    }
                },
            },
        },
        encrypt_key="encrypt-key-1",
    )
    headers["x-lark-signature"] = "bad-signature"

    response = client.post("/lark/events", content=body, headers=headers)

    assert response.status_code == 401
    assert response.json() == {"detail": "invalid callback signature"}


def test_lark_receipt_callback_decrypts_encrypted_payload(monkeypatch):
    from policy_runtime.app.api.routes import lark as lark_route

    monkeypatch.setenv("PI_LARK_VERIFICATION_TOKEN", "verification-token")
    monkeypatch.setenv("PI_LARK_ENCRYPT_KEY", "encrypt-key-1")
    sent: list[object] = []

    def fake_run_query(
        _query: str,
        *,
        thread_id: str | None = None,
        channel_type: str = "api",
    ):
        raise AssertionError("receipt callbacks must not route through QA")

    monkeypatch.setattr(lark_route, "run_query", fake_run_query)
    client = TestClient(_create_lark_app(), raise_server_exceptions=False)

    response = client.post("/lark/events", content=_ENCRYPTED_RECEIPT_BODY, headers=_ENCRYPTED_RECEIPT_HEADERS)

    assert response.status_code == 200
    assert response.json()["toast"] == {
        "type": "success",
        "content": "已确认收到该条政策通知",
    }
    assert response.json()["card"]["type"] == "raw"
