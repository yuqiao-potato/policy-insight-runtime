from policy_runtime.runtime.router.prompt import build_master_router_prompt


def test_build_master_router_prompt_includes_strict_schema_and_core_rules():
    prompt = build_master_router_prompt(
        query="尼日利亚最新有什么新闻",
        channel_type="group",
        is_followup=False,
        thread_id=None,
    )

    assert "Schema keys:" in prompt
    assert "Allowed decision_type:" in prompt
    assert "Allowed resolved_domain:" in prompt
    assert "Allowed answer_mode:" in prompt
    assert "Allowed boundary_candidate:" in prompt
    assert "Allowed time_scope:" in prompt
    assert "尼日利亚最新有什么新闻" in prompt
    assert "Return exactly one JSON object" in prompt


def test_build_master_router_prompt_includes_daily_briefing_dispatch_rules():
    prompt = build_master_router_prompt(
        query="发一下今日简报",
        channel_type="group",
        is_followup=False,
        thread_id=None,
    )

    assert "- daily_briefing_dispatch: send or push today's daily briefing now." in prompt
    assert "- evidence_answer: public-safe policy/news developments" in prompt
    assert "query=发一下今日简报" in prompt


def test_build_master_router_prompt_includes_thread_focus_context_for_followup():
    prompt = build_master_router_prompt(
        query="总结一下",
        channel_type="private",
        is_followup=True,
        thread_id="thread-summary-followup-1",
        thread_focus={
            "resolved_domain": "policy_event",
            "answer_mode": "briefing",
            "country_scope": ["NG"],
            "focus_terms": ["尼日利亚"],
            "time_scope": "recent",
            "focus_id": "evt-ng-1",
        },
    )

    assert "is_followup=true" in prompt
    assert "thread_focus_resolved_domain=policy_event" in prompt
    assert "thread_focus_answer_mode=briefing" in prompt
    assert "thread_focus_country_scope=NG" in prompt
    assert "thread_focus_focus_terms=尼日利亚" in prompt
    assert "thread_focus_time_scope=recent" in prompt
    assert "thread_focus_focus_id=evt-ng-1" in prompt


def test_build_master_router_prompt_mentions_policy_subtype():
    prompt = build_master_router_prompt(
        query="尼日利亚最近的博彩税务新闻",
        channel_type="private",
        is_followup=False,
        thread_id=None,
    )

    assert "policy_subtype" in prompt
    assert "tax" in prompt
    assert "license" in prompt
    assert "advertising_compliance" in prompt
    assert "governance_market" in prompt
    assert "other_policy" in prompt


def test_build_master_router_prompt_includes_semantic_goal_and_sensitivity_contract():
    prompt = build_master_router_prompt(
        query="现在你的政策数据存储在哪？",
        channel_type="private",
        is_followup=False,
        thread_id=None,
    )

    assert "user_goal" in prompt
    assert "sensitivity" in prompt
    assert "needs_clarification" in prompt
    assert "understand_system_data_storage" in prompt
    assert "public_safe" in prompt
    assert "restricted_secret" in prompt
    assert "Questions about where policy data is stored or how evidence/knowledge is used" in prompt
