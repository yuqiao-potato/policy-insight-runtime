from policy_runtime.runtime.conversation.service import (
    clear_conversation_focus_store,
    remember_conversation_focus,
    resolve_conversation_state,
)


def test_resolve_conversation_state_marks_followup_and_keeps_focus():
    state = resolve_conversation_state(
        {
            "reply_to_id": "msg-1",
            "focus_id": "focus-1",
            "ambiguity_score": "0.25",
        }
    )

    assert state == {
        "is_followup": True,
        "focus_id": "focus-1",
        "ambiguity_score": 0.25,
        "thread_focus": {},
        "context_used": False,
    }


def test_resolve_conversation_state_clears_focus_when_not_followup():
    state = resolve_conversation_state(
        {
            "focus_id": "focus-1",
            "ambiguity_score": 0.5,
        }
    )

    assert state == {
        "is_followup": False,
        "focus_id": None,
        "ambiguity_score": 0.5,
        "thread_focus": {},
        "context_used": False,
    }


def test_resolve_conversation_state_handles_invalid_ambiguity_score():
    state = resolve_conversation_state(
        {
            "reply_to_id": "msg-1",
            "focus_id": "focus-1",
            "ambiguity_score": "not-a-number",
        }
    )

    assert state == {
        "is_followup": True,
        "focus_id": "focus-1",
        "ambiguity_score": 0.0,
        "thread_focus": {},
        "context_used": False,
    }


def test_resolve_conversation_state_inherits_structured_focus_slots_for_followup():
    clear_conversation_focus_store()
    remember_conversation_focus(
        "thread-1",
        {
            "resolved_domain": "policy_event",
            "answer_mode": "briefing",
            "country_scope": ["TZ"],
            "focus_terms": ["坦桑尼亚", "博彩动态"],
            "focus_id": "evt-1",
        },
    )

    state = resolve_conversation_state(
        {
            "thread_id": "thread-1",
            "channel_type": "audit_multi_turn",
        }
    )

    assert state == {
        "is_followup": True,
        "focus_id": None,
        "ambiguity_score": 0.0,
        "thread_focus": {
            "resolved_domain": "policy_event",
            "answer_mode": "briefing",
            "country_scope": ["TZ"],
            "focus_terms": ["坦桑尼亚", "博彩动态"],
            "focus_id": "evt-1",
        },
        "context_used": True,
    }


def test_resolve_conversation_state_does_not_claim_context_when_thread_focus_missing():
    clear_conversation_focus_store()

    state = resolve_conversation_state(
        {
            "reply_to_id": "thread-missing",
            "channel_type": "audit_multi_turn",
        }
    )

    assert state == {
        "is_followup": True,
        "focus_id": None,
        "ambiguity_score": 0.0,
        "thread_focus": {},
        "context_used": False,
    }


def test_resolve_conversation_state_keeps_candidate_event_ids_for_followup():
    clear_conversation_focus_store()
    remember_conversation_focus(
        "thread-candidates-1",
        {
            "resolved_domain": "policy_event",
            "answer_mode": "briefing",
            "country_scope": ["TZ"],
            "focus_terms": ["坦桑尼亚", "博彩动态"],
            "focus_id": "evt-1",
            "candidate_event_ids": ["evt-1", "evt-2", "evt-3"],
            "candidate_position": 0,
        },
    )

    state = resolve_conversation_state(
        {
            "thread_id": "thread-candidates-1",
            "channel_type": "audit_multi_turn",
        }
    )

    assert state == {
        "is_followup": True,
        "focus_id": None,
        "ambiguity_score": 0.0,
        "thread_focus": {
            "resolved_domain": "policy_event",
            "answer_mode": "briefing",
            "country_scope": ["TZ"],
            "focus_terms": ["坦桑尼亚", "博彩动态"],
            "focus_id": "evt-1",
            "candidate_event_ids": ["evt-1", "evt-2", "evt-3"],
            "candidate_position": 0,
        },
        "context_used": True,
    }


def test_resolve_conversation_state_prefers_reply_focus_over_shared_thread_focus():
    clear_conversation_focus_store()
    remember_conversation_focus(
        "shared-private-thread",
        {
            "resolved_domain": "policy_event",
            "answer_mode": "briefing",
            "country_scope": ["NG"],
            "focus_terms": ["尼日利亚", "最新新闻"],
            "focus_id": "evt-ng-1",
        },
    )
    remember_conversation_focus(
        "msg-private-tz",
        {
            "resolved_domain": "policy_event",
            "answer_mode": "briefing",
            "country_scope": ["TZ"],
            "focus_terms": ["坦桑尼亚", "博彩动态"],
            "focus_id": "evt-tz-1",
        },
    )

    state = resolve_conversation_state(
        {
            "thread_id": "shared-private-thread",
            "reply_to_id": "msg-private-tz",
            "channel_type": "private",
        }
    )

    assert state == {
        "is_followup": True,
        "focus_id": "evt-tz-1",
        "ambiguity_score": 0.0,
        "thread_focus": {
            "resolved_domain": "policy_event",
            "answer_mode": "briefing",
            "country_scope": ["TZ"],
            "focus_terms": ["坦桑尼亚", "博彩动态"],
            "focus_id": "evt-tz-1",
        },
        "context_used": True,
    }


def test_resolve_conversation_state_falls_back_to_chat_focus_when_reply_focus_missing():
    clear_conversation_focus_store()
    remember_conversation_focus(
        "chat:oc_group_1",
        {
            "resolved_domain": "policy_event",
            "answer_mode": "briefing",
            "country_scope": ["TZ"],
            "focus_terms": ["坦桑尼亚", "博彩动态"],
            "focus_id": "evt-tz-market-entry",
        },
    )

    state = resolve_conversation_state(
        {
            "thread_id": "msg-bot-reply-missing",
            "reply_to_id": "msg-bot-reply-missing",
            "chat_focus_id": "chat:oc_group_1",
            "channel_type": "group",
        }
    )

    assert state == {
        "is_followup": True,
        "focus_id": "evt-tz-market-entry",
        "ambiguity_score": 0.0,
        "thread_focus": {
            "resolved_domain": "policy_event",
            "answer_mode": "briefing",
            "country_scope": ["TZ"],
            "focus_terms": ["坦桑尼亚", "博彩动态"],
            "focus_id": "evt-tz-market-entry",
        },
        "context_used": True,
    }
