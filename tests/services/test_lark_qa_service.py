from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from policy_insight.domain.enums import CountryCode, SourceTier
from policy_insight.services import lark_qa_service
from policy_insight.services.lark_qa_service import (
    _resolve_lark_query,
    build_answer_card,
    build_news_list_card,
    process_lark_question_message,
)


def _citation(index: int) -> SimpleNamespace:
    return SimpleNamespace(
        title=f"News {index} Nigeria gaming regulator update",
        url=f"https://example.com/{index}",
        source_name="Nigeria Gaming News",
        source_tier=SourceTier.T2,
        published_at=datetime(2026, 5, min(index, 28), tzinfo=timezone.utc),
        snippet=f"尼日利亚博彩监管机构发布第 {index} 条监管 update。",
    )


def _event(index: int) -> SimpleNamespace:
    return SimpleNamespace(
        event_id=f"evt-{index}",
        countries=[CountryCode.NG],
        policy_type=None,
        impact_rating=None,
        current_state=None,
        effective_date=None,
        summary_zh=f"尼日利亚博彩监管机构发布第 {index} 条监管动态。",
        summary_en=None,
        issuing_body="Nigeria Gaming News",
        source_count=1,
        knowledge_conflict=False,
        article_citations=[_citation(index)],
    )


def _qa_result(count: int) -> SimpleNamespace:
    return SimpleNamespace(
        query="尼日利亚最近的10条新闻",
        answer="ignored",
        citations=[_event(index) for index in range(1, count + 1)],
        time_scope=None,
    )


def _joined_markdown(card: dict) -> str:
    return "\n".join(
        element["content"]
        for element in card["elements"]
        if isinstance(element, dict) and element.get("tag") == "markdown"
    )


def test_resolve_lark_query_flags_explicit_news_list():
    resolved_query, answer_limit, presentation_mode = _resolve_lark_query(
        "尼日利亚最近的10条新闻",
        [CountryCode.NG],
    )

    assert resolved_query == "尼日利亚最近的10条新闻"
    assert answer_limit == 10
    assert presentation_mode == "news_list"


def test_resolve_lark_query_keeps_generic_recent_news_as_briefing():
    resolved_query, answer_limit, presentation_mode = _resolve_lark_query(
        "尼日利亚最近有哪些博彩新闻",
        [CountryCode.NG],
    )

    assert resolved_query == "尼日利亚最近有哪些博彩新闻"
    assert answer_limit == 3
    assert presentation_mode == "briefing"


def test_build_news_list_card_renders_many_items_without_business_brief():
    card = build_news_list_card(
        question="尼日利亚最近的10条新闻",
        result=_qa_result(10),
        requested_countries=[CountryCode.NG],
        list_limit=10,
    )

    joined = _joined_markdown(card)
    assert "最近 10 条新闻" in joined
    assert "业务总结与洞察" not in joined
    assert "News 1" in joined
    assert "News 10" in joined


def test_generic_answer_card_still_uses_business_briefing_layout():
    card = build_answer_card(
        question="尼日利亚最近有哪些博彩新闻",
        result=_qa_result(5),
        requested_countries=[CountryCode.NG],
    )

    joined = _joined_markdown(card)
    assert "业务总结与洞察" in joined
    assert "最近 10 条新闻" not in joined


def test_process_lark_question_message_overrides_agent_card_for_explicit_news_list(monkeypatch):
    sent_cards: list[dict] = []
    captured_agent_call: dict[str, object] = {}

    class FakeSession:
        def close(self) -> None:
            return None

    class FakeLarkClient:
        def send_card(self, *, receive_id: str, receive_id_type: str, card: dict) -> dict[str, str]:
            sent_cards.append(
                {
                    "receive_id": receive_id,
                    "receive_id_type": receive_id_type,
                    "card": card,
                }
            )
            return {"message_id": "om_reply_news_list"}

    def fake_run_agent_query(
        session,
        *,
        query,
        countries,
        channel,
        retrieval_limit_override,
        details_context,
    ):
        captured_agent_call.update(
            {
                "query": query,
                "countries": countries,
                "channel": channel,
                "retrieval_limit_override": retrieval_limit_override,
                "details_context": details_context,
            }
        )
        return SimpleNamespace(
            selected_skill="latest_news",
            reasoning="runtime_domain=policy_event_qa",
            qa_result=SimpleNamespace(
                **_qa_result(10).__dict__,
                provider="heuristic",
                retrieval_mode="heuristic",
            ),
            card_payload={
                "header": {"title": {"tag": "plain_text", "content": "旧简报卡"}},
                "elements": [{"tag": "markdown", "content": "**业务总结与洞察**\n旧内容"}],
            },
            plan={"card_mode": "lark_answer_card"},
            trace={},
        )

    monkeypatch.setattr(lark_qa_service, "_claim_message_processing", lambda _message: True)
    monkeypatch.setattr(
        lark_qa_service,
        "_translate_summary_to_zh",
        lambda text, **_kwargs: text,
    )
    monkeypatch.setattr(lark_qa_service, "SessionLocal", lambda: FakeSession())
    monkeypatch.setattr(lark_qa_service, "_followup_event_ids", lambda _session, *, message: [])
    monkeypatch.setattr(
        lark_qa_service,
        "attach_lark_reply_context_to_latest_qa_trace",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(lark_qa_service, "run_agent_query", fake_run_agent_query)
    monkeypatch.setattr(lark_qa_service, "LarkClient", FakeLarkClient)

    result = process_lark_question_message(
        {
            "header": {"event_type": "im.message.receive_v1", "event_id": "evt-1"},
            "event": {
                "sender": {"sender_type": "user", "sender_id": {"open_id": "ou-user"}},
                "message": {
                    "message_id": "om_question_news_list",
                    "chat_id": "oc_group",
                    "chat_type": "group",
                    "message_type": "text",
                    "mentions": [
                        {
                            "id": {"open_id": "ou-bot"},
                            "key": "@_user_1",
                            "name": "博彩新闻洞察",
                        }
                    ],
                    "content": '{"text":"@_user_1 尼日利亚最近的10条新闻"}',
                },
            },
        }
    )

    assert result["status"] == "answered"
    assert captured_agent_call["query"] == "尼日利亚最近的10条新闻"
    assert captured_agent_call["countries"] == [CountryCode.NG]
    assert captured_agent_call["retrieval_limit_override"] == 10
    assert len(sent_cards) == 1
    joined = _joined_markdown(sent_cards[0]["card"])
    assert "最近 10 条新闻" in joined
    assert "News 10" in joined
    assert "业务总结与洞察" not in joined
