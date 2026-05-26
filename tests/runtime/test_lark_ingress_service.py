from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

import pytest

from policy_runtime.contracts.runtime import RuntimeResult
from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.infrastructure.lark.ingress import InMemoryDedupStore, message_dedup_store
from policy_runtime.infrastructure.lark import ingress_service
from policy_runtime.infrastructure.lark.ingress_service import process_lark_event_payload
from policy_runtime.runtime.conversation.service import (
    clear_conversation_focus_store,
    get_conversation_focus,
    remember_conversation_focus,
)
from policy_runtime.runtime.presentation.qa_card import build_qa_card_payload


class FakeLarkClient:
    def __init__(self) -> None:
        self.text_calls: list[dict[str, object]] = []
        self.card_calls: list[dict[str, object]] = []

    def send_text(self, receive_id: str, text: str, receive_id_type: str = "chat_id") -> dict[str, str]:
        self.text_calls.append(
            {
                "receive_id": receive_id,
                "text": text,
                "receive_id_type": receive_id_type,
            }
        )
        return {"message_id": "msg-text"}

    def send_card(
        self,
        receive_id: str,
        card: dict[str, object],
        receive_id_type: str = "chat_id",
    ) -> dict[str, str]:
        self.card_calls.append(
            {
                "receive_id": receive_id,
                "card": card,
                "receive_id_type": receive_id_type,
            }
        )
        return {"message_id": "msg-card"}


@pytest.fixture(autouse=True)
def _clear_shared_runtime_state(monkeypatch) -> None:
    isolated_dedup_store = InMemoryDedupStore(_entries={}, _lock=threading.Lock())
    monkeypatch.setattr(ingress_service, "message_dedup_store", isolated_dedup_store)
    message_dedup_store._entries.clear()
    clear_conversation_focus_store()


def _private_message_payload(
    *,
    message_id: str = "om_private_1",
    chat_id: str = "oc_private_1",
    thread_id: str | None = "omt_thread_1",
    parent_id: str | None = None,
    root_id: str | None = None,
    text: str = "坦桑尼亚最近有哪些博彩动态",
) -> dict[str, object]:
    message: dict[str, object] = {
        "message_id": message_id,
        "chat_id": chat_id,
        "chat_type": "p2p",
        "content": json.dumps({"text": text}, ensure_ascii=False),
    }
    if thread_id is not None:
        message["thread_id"] = thread_id
    if parent_id is not None:
        message["parent_id"] = parent_id
    if root_id is not None:
        message["root_id"] = root_id
    return {
        "header": {
            "event_type": "im.message.receive_v1",
            "token": "verification-token",
        },
        "event": {
            "message": message,
        },
    }


def _group_message_payload(
    *,
    message_id: str,
    chat_id: str = "oc_group_1",
    text: str = "群聊问题",
    parent_id: str | None = None,
    root_id: str | None = None,
    create_time: str | int | None = None,
) -> dict[str, object]:
    message: dict[str, object] = {
        "message_id": message_id,
        "chat_id": chat_id,
        "chat_type": "group",
        "mentions": [{"id": {"open_id": "ou_bot_open"}}],
        "content": json.dumps({"text": text}, ensure_ascii=False),
    }
    if parent_id is not None:
        message["parent_id"] = parent_id
    if root_id is not None:
        message["root_id"] = root_id
    if create_time is not None:
        message["create_time"] = create_time
    return {
        "header": {
            "event_type": "im.message.receive_v1",
            "token": "verification-token",
        },
        "event": {
            "sender": {"sender_type": "user", "sender_id": {"open_id": "ou_sender_1"}},
            "message": message,
        },
    }


def test_process_lark_event_payload_routes_private_message_and_sends_text_reply() -> None:
    calls: list[dict[str, object]] = []
    client = FakeLarkClient()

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
        return RuntimeResult(answer="answer: ok")

    result = process_lark_event_payload(
        _private_message_payload(),
        settings=RuntimeSettings(
            lark_verification_token="verification-token",
            lark_message_dedup_ttl_seconds=60,
        ),
        run_query_fn=fake_run_query,
        lark_client=client,
    )

    assert result == {"accepted": True}
    assert calls == [
        {
            "query": "坦桑尼亚最近有哪些博彩动态",
            "thread_id": "omt_thread_1",
            "channel_type": "private",
        }
    ]
    assert client.text_calls == [
        {
            "receive_id": "oc_private_1",
            "text": "answer: ok",
            "receive_id_type": "chat_id",
        }
    ]
    assert client.card_calls == []


def test_process_lark_event_payload_respects_lark_reply_gate() -> None:
    client = FakeLarkClient()

    def fake_run_query(*args, **kwargs) -> RuntimeResult:
        raise AssertionError("reply gate should skip routing")

    result = process_lark_event_payload(
        _private_message_payload(),
        settings=RuntimeSettings(
            lark_verification_token="verification-token",
            runtime_lark_reply_enabled=False,
        ),
        run_query_fn=fake_run_query,
        lark_client=client,
    )

    assert result == {"accepted": True, "ignored": True, "reason": "lark_reply_disabled"}
    assert client.text_calls == []
    assert client.card_calls == []


def test_process_lark_event_payload_respects_group_and_private_reply_gates() -> None:
    client = FakeLarkClient()

    def fake_run_query(*args, **kwargs) -> RuntimeResult:
        raise AssertionError("channel gate should skip routing")

    group_result = process_lark_event_payload(
        _group_message_payload(message_id="om_group_gate_1"),
        settings=RuntimeSettings(
            lark_verification_token="verification-token",
            lark_bot_open_id="ou_bot_open",
            runtime_lark_group_reply_enabled=False,
        ),
        run_query_fn=fake_run_query,
        lark_client=client,
    )
    private_result = process_lark_event_payload(
        _private_message_payload(message_id="om_private_gate_1"),
        settings=RuntimeSettings(
            lark_verification_token="verification-token",
            runtime_lark_private_reply_enabled=False,
        ),
        run_query_fn=fake_run_query,
        lark_client=client,
    )

    assert group_result == {"accepted": True, "ignored": True, "reason": "lark_group_reply_disabled"}
    assert private_result == {"accepted": True, "ignored": True, "reason": "lark_private_reply_disabled"}
    assert client.text_calls == []
    assert client.card_calls == []


def test_process_lark_event_payload_injects_message_trace_into_qa_card() -> None:
    client = FakeLarkClient()

    def fake_run_query(
        query: str,
        *,
        thread_id: str | None = None,
        channel_type: str = "api",
    ) -> RuntimeResult:
        _ = query, thread_id, channel_type
        return RuntimeResult(
            answer="PotatoPotato\n监管机构问答需要先明确国家。",
            trace={
                "decision_type": "inventory_qa",
                "resolved_domain": "inventory",
                "answer_mode": None,
                "presentation_mode": "inventory",
            },
            card_payload=build_qa_card_payload(
                RuntimeResult(
                    answer="PotatoPotato\n监管机构问答需要先明确国家。",
                    trace={
                        "decision_type": "inventory_qa",
                        "resolved_domain": "inventory",
                        "answer_mode": None,
                        "presentation_mode": "inventory",
                    },
                ),
                channel_type="group",
                settings=RuntimeSettings(runtime_test_mode=True),
            ),
        )

    result = process_lark_event_payload(
        _group_message_payload(
            message_id="om_group_trace_1",
            text="监管机构有哪些",
        ),
        settings=RuntimeSettings(
            lark_verification_token="verification-token",
            lark_bot_open_id="ou_bot_open",
            runtime_test_mode=True,
        ),
        run_query_fn=fake_run_query,
        lark_client=client,
    )

    assert result == {"accepted": True}
    assert client.card_calls
    card = client.card_calls[0]["card"]
    assert card["elements"][-1]["content"] == (
        "trace: om_group_trace_1 | msg: om_group_trace_1 | route: inventory_qa | mode: inventory | duplicate=false"
    )
    assert not any("Potato" in element["content"] for element in card["elements"])


def test_process_lark_event_payload_strips_group_bot_mentions_before_routing() -> None:
    calls: list[dict[str, object]] = []
    client = FakeLarkClient()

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
        return RuntimeResult(answer="answer: ok")

    result = process_lark_event_payload(
        _group_message_payload(
            message_id="om_group_with_mention_1",
            text='<at user_id="bot">博彩新闻洞察</at> @_user_1 尼日利亚最近的新闻',
        ),
        settings=RuntimeSettings(
            lark_verification_token="verification-token",
            lark_message_dedup_ttl_seconds=60,
            lark_bot_open_id="ou_bot_open",
        ),
        run_query_fn=fake_run_query,
        lark_client=client,
    )

    assert result == {"accepted": True}
    assert calls == [
        {
            "query": "尼日利亚最近的新闻",
            "thread_id": "om_group_with_mention_1",
            "channel_type": "group",
        }
    ]


def test_process_lark_event_payload_strips_plain_group_bot_mention_name_before_routing() -> None:
    calls: list[str] = []
    client = FakeLarkClient()
    payload = _group_message_payload(
        message_id="om_group_with_plain_mention_1",
        text="@博彩新闻洞察 尼日利亚最近的新闻",
    )
    payload["event"]["message"]["mentions"] = [
        {
            "key": "@_user_1",
            "name": "博彩新闻洞察",
            "id": {"open_id": "ou_bot_open"},
        }
    ]

    result = process_lark_event_payload(
        payload,
        settings=RuntimeSettings(
            lark_verification_token="verification-token",
            lark_message_dedup_ttl_seconds=60,
            lark_bot_open_id="ou_bot_open",
        ),
        run_query_fn=lambda query, **_kwargs: calls.append(query) or RuntimeResult(answer="answer: ok"),
        lark_client=client,
    )

    assert result == {"accepted": True}
    assert calls == ["尼日利亚最近的新闻"]


def test_process_lark_event_payload_ignores_stale_replayed_message_before_routing() -> None:
    calls: list[str] = []
    client = FakeLarkClient()
    stale_create_time_ms = int((time.time() - 3600) * 1000)

    result = process_lark_event_payload(
        _group_message_payload(
            message_id="om_group_stale_replay_1",
            text="尼日利亚最近的新闻",
            create_time=str(stale_create_time_ms),
        ),
        settings=RuntimeSettings(
            lark_verification_token="verification-token",
            lark_bot_open_id="ou_bot_open",
            lark_message_max_age_seconds=300,
        ),
        run_query_fn=lambda query, **_kwargs: calls.append(query) or RuntimeResult(answer="should not happen"),
        lark_client=client,
    )

    assert result == {"accepted": True, "ignored": True, "reason": "stale_message"}
    assert calls == []
    assert client.text_calls == []
    assert client.card_calls == []


def test_process_lark_event_payload_routes_recent_message_with_stale_guard_enabled() -> None:
    calls: list[str] = []
    client = FakeLarkClient()
    recent_create_time_ms = int(time.time() * 1000)

    result = process_lark_event_payload(
        _group_message_payload(
            message_id="om_group_recent_1",
            text="尼日利亚最近的新闻",
            create_time=recent_create_time_ms,
        ),
        settings=RuntimeSettings(
            lark_verification_token="verification-token",
            lark_bot_open_id="ou_bot_open",
            lark_message_max_age_seconds=300,
        ),
        run_query_fn=lambda query, **_kwargs: calls.append(query) or RuntimeResult(answer="answer: ok"),
        lark_client=client,
    )

    assert result == {"accepted": True}
    assert calls == ["尼日利亚最近的新闻"]
    assert client.text_calls == [
        {
            "receive_id": "oc_group_1",
            "text": "answer: ok",
            "receive_id_type": "chat_id",
        }
    ]


def test_process_lark_event_payload_sends_qa_card_for_private_capability_answer() -> None:
    client = FakeLarkClient()

    result = process_lark_event_payload(
        _private_message_payload(
            message_id="om_private_capability_1",
            chat_id="oc_private_capability_1",
            text="你能做什么",
        ),
        settings=RuntimeSettings(
            lark_verification_token="verification-token",
            lark_message_dedup_ttl_seconds=60,
        ),
        run_query_fn=lambda query, **kwargs: RuntimeResult(
            answer="当前支持重点国家的博彩动态简报。",
            card_payload={
                "header": {"title": {"tag": "plain_text", "content": "QA问答"}},
                "elements": [{"tag": "markdown", "content": "`Capability`"}],
            },
        ),
        lark_client=client,
    )

    assert result == {"accepted": True}
    assert client.text_calls == []
    assert client.card_calls == [
        {
            "receive_id": "oc_private_capability_1",
            "receive_id_type": "chat_id",
            "card": {
                "header": {"title": {"tag": "plain_text", "content": "QA问答"}},
                "elements": [{"tag": "markdown", "content": "`Capability`"}],
            },
        }
    ]


def test_process_lark_event_payload_redirects_dispatch_card_to_configured_private_target() -> None:
    client = FakeLarkClient()

    result = process_lark_event_payload(
        _group_message_payload(
            message_id="om_group_dispatch_1",
            chat_id="oc_group_dispatch_1",
            text="发一下今天的日报",
        ),
        settings=RuntimeSettings(
            lark_verification_token="verification-token",
            lark_message_dedup_ttl_seconds=60,
            lark_bot_open_id="ou_bot_open",
            daily_briefing_dispatch_receipt_target_id="ou_potato_receipt_owner",
            daily_briefing_dispatch_receipt_target_type="open_id",
        ),
        run_query_fn=lambda query, **kwargs: RuntimeResult(
            answer="已触发发送：今日简报已发送到 1 个默认群。",
            trace={"presentation_mode": "dispatch", "dispatch_status": "sent"},
            card_payload={
                "header": {"title": {"tag": "plain_text", "content": "QA问答"}},
                "elements": [{"tag": "markdown", "content": "`Dispatch` `每日简报`"}],
            },
        ),
        lark_client=client,
    )

    assert result == {"accepted": True}
    assert client.text_calls == []
    assert client.card_calls == [
        {
            "receive_id": "ou_potato_receipt_owner",
            "receive_id_type": "open_id",
            "card": {
                "header": {"title": {"tag": "plain_text", "content": "QA问答"}},
                "elements": [{"tag": "markdown", "content": "`Dispatch` `每日简报`"}],
            },
        }
    ]


def test_process_lark_event_payload_redirects_dispatch_text_to_configured_private_target() -> None:
    client = FakeLarkClient()

    result = process_lark_event_payload(
        _group_message_payload(
            message_id="om_group_dispatch_text_1",
            chat_id="oc_group_dispatch_text_1",
            text="发一下今天的日报",
        ),
        settings=RuntimeSettings(
            lark_verification_token="verification-token",
            lark_message_dedup_ttl_seconds=60,
            lark_bot_open_id="ou_bot_open",
            daily_briefing_dispatch_receipt_target_id="ou_potato_receipt_owner",
            daily_briefing_dispatch_receipt_target_type="open_id",
        ),
        run_query_fn=lambda query, **kwargs: RuntimeResult(
            answer="发送失败：当前未配置默认日报群，无法发送今日简报。",
            trace={"presentation_mode": "dispatch", "dispatch_status": "failed"},
        ),
        lark_client=client,
    )

    assert result == {"accepted": True}
    assert client.card_calls == []
    assert client.text_calls == [
        {
            "receive_id": "ou_potato_receipt_owner",
            "receive_id_type": "open_id",
            "text": "发送失败：当前未配置默认日报群，无法发送今日简报。",
        }
    ]


def test_process_lark_event_payload_uses_private_chat_id_when_thread_id_is_missing() -> None:
    calls: list[dict[str, object]] = []
    client = FakeLarkClient()
    payload = _private_message_payload(
        message_id="om_private_no_thread_1",
        chat_id="oc_private_no_thread_1",
    )
    payload["event"]["message"].pop("thread_id", None)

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
        return RuntimeResult(answer="answer: ok")

    result = process_lark_event_payload(
        payload,
        settings=RuntimeSettings(
            lark_verification_token="verification-token",
            lark_message_dedup_ttl_seconds=60,
        ),
        run_query_fn=fake_run_query,
        lark_client=client,
    )

    assert result == {"accepted": True}
    assert calls == [
        {
            "query": "坦桑尼亚最近有哪些博彩动态",
            "thread_id": "oc_private_no_thread_1",
            "channel_type": "private",
        }
    ]
    assert client.text_calls == [
        {
            "receive_id": "oc_private_no_thread_1",
            "text": "answer: ok",
            "receive_id_type": "chat_id",
        }
    ]


def test_process_lark_event_payload_ignores_app_sender() -> None:
    calls: list[str] = []
    payload = _private_message_payload(message_id="om_app_sender_1")
    payload["event"]["sender"] = {"sender_type": "app"}

    result = process_lark_event_payload(
        payload,
        settings=RuntimeSettings(
            lark_verification_token="verification-token",
            lark_message_dedup_ttl_seconds=60,
        ),
        run_query_fn=lambda query, **kwargs: calls.append(query) or RuntimeResult(answer="should not happen"),
        lark_client=FakeLarkClient(),
    )

    assert result == {"accepted": True, "ignored": True}
    assert calls == []


def test_process_lark_event_payload_ignores_non_text_message() -> None:
    calls: list[str] = []
    payload = _private_message_payload(message_id="om_image_message_1")
    payload["event"]["message"]["message_type"] = "image"
    payload["event"]["message"]["content"] = '{"image_key":"img-key"}'

    result = process_lark_event_payload(
        payload,
        settings=RuntimeSettings(
            lark_verification_token="verification-token",
            lark_message_dedup_ttl_seconds=60,
        ),
        run_query_fn=lambda query, **kwargs: calls.append(query) or RuntimeResult(answer="should not happen"),
        lark_client=FakeLarkClient(),
    )

    assert result == {"accepted": True, "ignored": True}
    assert calls == []


def test_process_lark_event_payload_binds_group_reply_followup_to_bot_response() -> None:
    clear_conversation_focus_store()
    calls: list[dict[str, object]] = []
    client = FakeLarkClient()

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
        return RuntimeResult(answer="answer: ok")

    settings = RuntimeSettings(
        lark_verification_token="verification-token",
        lark_message_dedup_ttl_seconds=60,
        lark_bot_open_id="ou_bot_open",
    )

    first = process_lark_event_payload(
        _group_message_payload(
            message_id="om_group_source_1",
            text="坦桑尼亚最近有哪些博彩动态",
        ),
        settings=settings,
        run_query_fn=fake_run_query,
        lark_client=client,
    )
    assert first == {"accepted": True}
    assert get_conversation_focus("msg-text") == {
        "resolved_domain": "policy_event",
        "answer_mode": "briefing",
        "country_scope": ["TZ"],
        "focus_terms": ["坦桑尼亚", "博彩动态"],
        "focus_id": "evt-1",
    }

    second = process_lark_event_payload(
        _group_message_payload(
            message_id="om_group_followup_1",
            text="这条是谁发的",
            parent_id="msg-text",
            root_id="msg-text",
        ),
        settings=settings,
        run_query_fn=fake_run_query,
        lark_client=client,
    )

    assert second == {"accepted": True}
    assert calls == [
        {
            "query": "坦桑尼亚最近有哪些博彩动态",
            "thread_id": "om_group_source_1",
            "channel_type": "group",
        },
        {
            "query": "这条是谁发的",
            "thread_id": "msg-text",
            "channel_type": "group",
        },
    ]


def test_process_lark_event_payload_prefers_private_reply_binding_over_shared_thread_id() -> None:
    clear_conversation_focus_store()
    calls: list[dict[str, object]] = []

    class SequencedLarkClient(FakeLarkClient):
        def __init__(self) -> None:
            super().__init__()
            self._message_ids = iter(
                [
                    "msg-private-tz",
                    "msg-private-ng",
                    "msg-private-followup",
                ]
            )

        def send_text(
            self,
            receive_id: str,
            text: str,
            receive_id_type: str = "chat_id",
        ) -> dict[str, str]:
            self.text_calls.append(
                {
                    "receive_id": receive_id,
                    "text": text,
                    "receive_id_type": receive_id_type,
                }
            )
            return {"message_id": next(self._message_ids)}

    client = SequencedLarkClient()

    def fake_run_query(
        query: str,
        *,
        thread_id: str | None = None,
        reply_to_id: str | None = None,
        channel_type: str = "api",
    ) -> RuntimeResult:
        calls.append(
            {
                "query": query,
                "thread_id": thread_id,
                "reply_to_id": reply_to_id,
                "channel_type": channel_type,
            }
        )
        if thread_id == "omt_private_shared":
            if "坦桑尼亚" in query:
                remember_conversation_focus(
                    thread_id,
                    {
                        "resolved_domain": "policy_event",
                        "answer_mode": "briefing",
                        "country_scope": ["TZ"],
                        "focus_terms": ["坦桑尼亚", "博彩动态"],
                        "focus_id": "evt-tz-1",
                    },
                )
                return RuntimeResult(answer="tanzania answer")
            remember_conversation_focus(
                thread_id,
                {
                    "resolved_domain": "policy_event",
                    "answer_mode": "briefing",
                    "country_scope": ["NG"],
                    "focus_terms": ["尼日利亚", "最新新闻"],
                    "focus_id": "evt-ng-1",
                },
            )
            return RuntimeResult(answer="nigeria answer")

        focus = get_conversation_focus(thread_id)
        return RuntimeResult(answer=json.dumps(focus, ensure_ascii=False))

    settings = RuntimeSettings(
        lark_verification_token="verification-token",
        lark_message_dedup_ttl_seconds=60,
    )

    first = process_lark_event_payload(
        _private_message_payload(
            message_id="om_private_tz_1",
            chat_id="oc_private_live_1",
            thread_id="omt_private_shared",
            text="坦桑尼亚最近有哪些博彩动态",
        ),
        settings=settings,
        run_query_fn=fake_run_query,
        lark_client=client,
    )
    second = process_lark_event_payload(
        _private_message_payload(
            message_id="om_private_ng_1",
            chat_id="oc_private_live_1",
            thread_id="omt_private_shared",
            text="尼日利亚最近有什么新闻",
        ),
        settings=settings,
        run_query_fn=fake_run_query,
        lark_client=client,
    )
    third = process_lark_event_payload(
        _private_message_payload(
            message_id="om_private_followup_1",
            chat_id="oc_private_live_1",
            thread_id="omt_private_shared",
            parent_id="msg-private-tz",
            root_id="msg-private-tz",
            text="根据这条动态，可以归纳出什么知识结论",
        ),
        settings=settings,
        run_query_fn=fake_run_query,
        lark_client=client,
    )

    assert first == {"accepted": True}
    assert second == {"accepted": True}
    assert third == {"accepted": True}
    assert calls == [
        {
            "query": "坦桑尼亚最近有哪些博彩动态",
            "thread_id": "omt_private_shared",
            "reply_to_id": None,
            "channel_type": "private",
        },
        {
            "query": "尼日利亚最近有什么新闻",
            "thread_id": "omt_private_shared",
            "reply_to_id": None,
            "channel_type": "private",
        },
        {
            "query": "根据这条动态，可以归纳出什么知识结论",
            "thread_id": "omt_private_shared",
            "reply_to_id": "msg-private-tz",
            "channel_type": "private",
        },
    ]


def test_process_lark_event_payload_binds_private_card_followup_to_bot_reply_message_id() -> None:
    clear_conversation_focus_store()
    calls: list[dict[str, object]] = []

    class SequencedCardLarkClient(FakeLarkClient):
        def __init__(self) -> None:
            super().__init__()
            self._card_message_ids = iter(
                [
                    "msg-card-tz",
                    "msg-card-ng",
                    "msg-card-followup",
                ]
            )

        def send_card(
            self,
            receive_id: str,
            card: dict[str, object],
            receive_id_type: str = "chat_id",
        ) -> dict[str, str]:
            self.card_calls.append(
                {
                    "receive_id": receive_id,
                    "card": card,
                    "receive_id_type": receive_id_type,
                }
            )
            return {"message_id": next(self._card_message_ids)}

    client = SequencedCardLarkClient()

    def fake_run_query(
        query: str,
        *,
        thread_id: str | None = None,
        reply_to_id: str | None = None,
        channel_type: str = "api",
    ) -> RuntimeResult:
        calls.append(
            {
                "query": query,
                "thread_id": thread_id,
                "reply_to_id": reply_to_id,
                "channel_type": channel_type,
            }
        )
        if thread_id == "omt_private_cards":
            if "坦桑尼亚" in query:
                remember_conversation_focus(
                    thread_id,
                    {
                        "resolved_domain": "policy_event",
                        "answer_mode": "briefing",
                        "country_scope": ["TZ"],
                        "focus_terms": ["坦桑尼亚", "博彩动态"],
                        "focus_id": "evt-tz-card",
                    },
                )
                return RuntimeResult(
                    answer="tanzania card answer",
                    card_payload={"elements": [{"tag": "markdown", "content": "tz"}]},
                )
            remember_conversation_focus(
                thread_id,
                {
                    "resolved_domain": "policy_event",
                    "answer_mode": "briefing",
                    "country_scope": ["NG"],
                    "focus_terms": ["尼日利亚", "最新新闻"],
                    "focus_id": "evt-ng-card",
                },
            )
            return RuntimeResult(
                answer="nigeria card answer",
                card_payload={"elements": [{"tag": "markdown", "content": "ng"}]},
            )

        focus = get_conversation_focus(thread_id)
        return RuntimeResult(
            answer=json.dumps(focus, ensure_ascii=False),
            card_payload={"elements": [{"tag": "markdown", "content": "followup"}]},
        )

    settings = RuntimeSettings(
        lark_verification_token="verification-token",
        lark_message_dedup_ttl_seconds=60,
    )

    first = process_lark_event_payload(
        _private_message_payload(
            message_id="om_private_card_tz_1",
            chat_id="oc_private_cards_1",
            thread_id="omt_private_cards",
            text="坦桑尼亚最近有哪些博彩动态",
        ),
        settings=settings,
        run_query_fn=fake_run_query,
        lark_client=client,
    )
    second = process_lark_event_payload(
        _private_message_payload(
            message_id="om_private_card_ng_1",
            chat_id="oc_private_cards_1",
            thread_id="omt_private_cards",
            text="尼日利亚最近有什么新闻",
        ),
        settings=settings,
        run_query_fn=fake_run_query,
        lark_client=client,
    )
    third = process_lark_event_payload(
        _private_message_payload(
            message_id="om_private_card_followup_1",
            chat_id="oc_private_cards_1",
            thread_id="omt_private_cards",
            parent_id="msg-card-tz",
            root_id="msg-card-tz",
            text="根据这条卡片，归纳核心知识结论",
        ),
        settings=settings,
        run_query_fn=fake_run_query,
        lark_client=client,
    )

    assert first == {"accepted": True}
    assert second == {"accepted": True}
    assert third == {"accepted": True}
    assert calls == [
        {
            "query": "坦桑尼亚最近有哪些博彩动态",
            "thread_id": "omt_private_cards",
            "reply_to_id": None,
            "channel_type": "private",
        },
        {
            "query": "尼日利亚最近有什么新闻",
            "thread_id": "omt_private_cards",
            "reply_to_id": None,
            "channel_type": "private",
        },
        {
            "query": "根据这条卡片，归纳核心知识结论",
            "thread_id": "omt_private_cards",
            "reply_to_id": "msg-card-tz",
            "channel_type": "private",
        },
    ]
    assert get_conversation_focus("msg-card-tz") == {
        "resolved_domain": "policy_event",
        "answer_mode": "briefing",
        "country_scope": ["TZ"],
        "focus_terms": ["坦桑尼亚", "博彩动态"],
        "focus_id": "evt-tz-card",
    }


def test_process_lark_event_payload_releases_dedup_when_send_card_fails_and_allows_retry() -> None:
    calls: list[dict[str, object]] = []

    class FlakyCardLarkClient(FakeLarkClient):
        def __init__(self) -> None:
            super().__init__()
            self._attempts = 0

        def send_card(
            self,
            receive_id: str,
            card: dict[str, object],
            receive_id_type: str = "chat_id",
        ) -> dict[str, str]:
            self.card_calls.append(
                {
                    "receive_id": receive_id,
                    "card": card,
                    "receive_id_type": receive_id_type,
                }
            )
            self._attempts += 1
            if self._attempts == 1:
                raise RuntimeError("send card failed")
            return {"message_id": "msg-card-retry"}

    client = FlakyCardLarkClient()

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
        remember_conversation_focus(
            str(thread_id),
            {
                "resolved_domain": "policy_event",
                "answer_mode": "briefing",
                "country_scope": ["TZ"],
                "focus_terms": ["坦桑尼亚", "博彩动态"],
                "focus_id": "evt-retry-1",
            },
        )
        return RuntimeResult(
            answer="card answer",
            card_payload={"elements": [{"tag": "markdown", "content": "retry"}]},
        )

    settings = RuntimeSettings(
        lark_verification_token="verification-token",
        lark_message_dedup_ttl_seconds=60,
    )
    payload = _private_message_payload(
        message_id="om_private_card_retry_1",
        chat_id="oc_private_retry_1",
        thread_id="omt_private_retry_1",
        text="坦桑尼亚最近有哪些博彩动态",
    )

    with pytest.raises(RuntimeError, match="send card failed"):
        process_lark_event_payload(
            payload,
            settings=settings,
            run_query_fn=fake_run_query,
            lark_client=client,
        )

    retry = process_lark_event_payload(
        payload,
        settings=settings,
        run_query_fn=fake_run_query,
        lark_client=client,
    )

    assert retry == {"accepted": True}
    assert calls == [
        {
            "query": "坦桑尼亚最近有哪些博彩动态",
            "thread_id": "omt_private_retry_1",
            "channel_type": "private",
        },
        {
            "query": "坦桑尼亚最近有哪些博彩动态",
            "thread_id": "omt_private_retry_1",
            "channel_type": "private",
        },
    ]
    assert len(client.card_calls) == 2
    assert get_conversation_focus("msg-card-retry") == {
        "resolved_domain": "policy_event",
        "answer_mode": "briefing",
        "country_scope": ["TZ"],
        "focus_terms": ["坦桑尼亚", "博彩动态"],
        "focus_id": "evt-retry-1",
    }


def test_process_lark_event_payload_passes_chat_focus_for_group_market_entry_followup() -> None:
    clear_conversation_focus_store()
    calls: list[dict[str, object]] = []

    class SequencedCardClient(FakeLarkClient):
        def __init__(self) -> None:
            super().__init__()
            self._message_ids = iter(["msg-card-tz", "msg-card-followup"])

        def send_card(
            self,
            receive_id: str,
            card: dict[str, object],
            receive_id_type: str = "chat_id",
        ) -> dict[str, str]:
            self.card_calls.append(
                {
                    "receive_id": receive_id,
                    "card": card,
                    "receive_id_type": receive_id_type,
                }
            )
            return {"message_id": next(self._message_ids)}

    client = SequencedCardClient()

    def fake_run_query(
        query: str,
        *,
        thread_id: str | None = None,
        reply_to_id: str | None = None,
        chat_focus_id: str | None = None,
        channel_type: str = "api",
    ) -> RuntimeResult:
        calls.append(
            {
                "query": query,
                "thread_id": thread_id,
                "reply_to_id": reply_to_id,
                "chat_focus_id": chat_focus_id,
                "channel_type": channel_type,
            }
        )
        if query.startswith("坦桑尼亚"):
            remember_conversation_focus(
                str(thread_id),
                {
                    "resolved_domain": "policy_event",
                    "answer_mode": "briefing",
                    "country_scope": ["TZ"],
                    "focus_terms": ["坦桑尼亚", "博彩动态"],
                    "focus_id": "evt-tz-market-entry",
                },
            )
            return RuntimeResult(
                answer="tanzania answer",
                card_payload={"elements": [{"tag": "markdown", "content": "tz"}]},
            )

        focus = get_conversation_focus(chat_focus_id)
        assert focus["focus_id"] == "evt-tz-market-entry"
        return RuntimeResult(
            answer="进入当地市场要关注牌照暂停是否解除。",
            card_payload={"elements": [{"tag": "markdown", "content": "followup"}]},
        )

    settings = RuntimeSettings(
        lark_verification_token="verification-token",
        lark_message_dedup_ttl_seconds=60,
        lark_bot_open_id="ou_bot_open",
    )

    first = process_lark_event_payload(
        _group_message_payload(
            message_id="om_group_market_entry_source_1",
            chat_id="oc_group_market_entry_1",
            text="坦桑尼亚老虎机牌照暂停最新博彩动态",
        ),
        settings=settings,
        run_query_fn=fake_run_query,
        lark_client=client,
    )
    second = process_lark_event_payload(
        _group_message_payload(
            message_id="om_group_market_entry_followup_1",
            chat_id="oc_group_market_entry_1",
            text="如果我是准备进入当地市场的人，要关注什么牌照暂停信号",
            parent_id="msg-card-tz-missing-or-normalized-differently",
            root_id="msg-card-tz-missing-or-normalized-differently",
        ),
        settings=settings,
        run_query_fn=fake_run_query,
        lark_client=client,
    )

    assert first == {"accepted": True}
    assert second == {"accepted": True}
    assert calls[-1] == {
        "query": "如果我是准备进入当地市场的人，要关注什么牌照暂停信号",
        "thread_id": "msg-card-tz-missing-or-normalized-differently",
        "reply_to_id": "msg-card-tz-missing-or-normalized-differently",
        "chat_focus_id": "chat:oc_group_market_entry_1",
        "channel_type": "group",
    }
    assert get_conversation_focus("chat:oc_group_market_entry_1") == {
        "resolved_domain": "policy_event",
        "answer_mode": "briefing",
        "country_scope": ["TZ"],
        "focus_terms": ["坦桑尼亚", "博彩动态"],
        "focus_id": "evt-tz-market-entry",
    }


def test_process_lark_event_payload_returns_duplicate_before_routing() -> None:
    calls: list[str] = []

    def fake_run_query(
        query: str,
        *,
        thread_id: str | None = None,
        channel_type: str = "api",
    ) -> RuntimeResult:
        calls.append(query)
        return RuntimeResult(answer="should not happen")

    dedup_store = SimpleNamespace(claim=lambda key, ttl_seconds: True, release=lambda key: None)
    result = process_lark_event_payload(
        _private_message_payload(message_id="om_dup_1"),
        settings=RuntimeSettings(
            lark_verification_token="verification-token",
            lark_message_dedup_ttl_seconds=60,
        ),
        run_query_fn=fake_run_query,
        lark_client=FakeLarkClient(),
        dedup_store=dedup_store,
    )

    assert result == {"accepted": True, "duplicate": True}
    assert calls == []


def test_process_lark_event_payload_deduplicates_same_message_fingerprint() -> None:
    calls: list[str] = []
    client = FakeLarkClient()
    settings = RuntimeSettings(
        lark_verification_token="verification-token",
        lark_message_dedup_ttl_seconds=60,
        lark_bot_open_id="ou_bot_open",
    )
    first_payload = _group_message_payload(
        message_id="om_group_fingerprint_1",
        chat_id="oc_group_fingerprint_1",
        text="@博彩新闻洞察 这条和税务有关还是牌照有关",
        parent_id="om_bot_answer_1",
        root_id="om_bot_answer_1",
        create_time="1780000000000",
    )
    second_payload = _group_message_payload(
        message_id="om_group_fingerprint_2",
        chat_id="oc_group_fingerprint_1",
        text='<at user_id="bot">博彩新闻洞察</at> 这条和税务有关还是牌照有关',
        parent_id="om_bot_answer_1",
        root_id="om_bot_answer_1",
        create_time="1780000000000",
    )
    for payload in (first_payload, second_payload):
        payload["event"]["message"]["mentions"] = [
            {
                "key": "@_bot_1",
                "name": "博彩新闻洞察",
                "id": {"open_id": "ou_bot_open"},
            }
        ]

    first = process_lark_event_payload(
        first_payload,
        settings=settings,
        run_query_fn=lambda query, **_kwargs: calls.append(query) or RuntimeResult(answer="answer: ok"),
        lark_client=client,
    )
    second = process_lark_event_payload(
        second_payload,
        settings=settings,
        run_query_fn=lambda query, **_kwargs: calls.append(query) or RuntimeResult(answer="answer: ok"),
        lark_client=client,
    )

    assert first == {"accepted": True}
    assert second == {"accepted": True, "duplicate": True}
    assert calls == ["这条和税务有关还是牌照有关"]
    assert len(client.text_calls) == 1


def test_process_lark_event_payload_short_circuits_receipt_action() -> None:
    calls: list[str] = []

    def fake_run_query(
        query: str,
        *,
        thread_id: str | None = None,
        channel_type: str = "api",
    ) -> RuntimeResult:
        calls.append(query)
        return RuntimeResult(answer="should not happen")

    receipt_payload = {
        "header": {
            "event_type": "card.action.trigger",
            "token": "verification-token",
        },
        "event": {
            "action": {
                "value": {
                    "action": "policy_insight_notification_receipt",
                    "notification_id": "notif-1",
                    "user_open_id": "ou_1",
                }
            }
        },
    }

    result = process_lark_event_payload(
        receipt_payload,
        settings=RuntimeSettings(lark_verification_token="verification-token"),
        run_query_fn=fake_run_query,
        lark_client=FakeLarkClient(),
        apply_receipt_action_fn=lambda payload: {"status": "receipt_recorded", "payload": payload},
        build_receipt_response_fn=lambda outcome: {"toast": {"type": "success"}, "echo": outcome["status"]},
    )

    assert result == {"toast": {"type": "success"}, "echo": "receipt_recorded"}
    assert calls == []


def test_process_lark_event_payload_releases_dedup_when_outbound_send_fails() -> None:
    released: list[str] = []

    class FailingLarkClient(FakeLarkClient):
        def send_text(self, receive_id: str, text: str, receive_id_type: str = "chat_id") -> dict[str, str]:
            raise RuntimeError("simulated outbound failure")

    dedup_store = SimpleNamespace(
        claim=lambda key, ttl_seconds: False,
        release=lambda key: released.append(key),
    )

    with pytest.raises(RuntimeError, match="simulated outbound failure"):
        process_lark_event_payload(
            _private_message_payload(message_id="om_release_1"),
            settings=RuntimeSettings(
                lark_verification_token="verification-token",
                lark_message_dedup_ttl_seconds=60,
            ),
            run_query_fn=lambda query, **kwargs: RuntimeResult(answer=f"answer: {query}"),
            lark_client=FailingLarkClient(),
            dedup_store=dedup_store,
        )

    assert released == ["om_release_1"]
