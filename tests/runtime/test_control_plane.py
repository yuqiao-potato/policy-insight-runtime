from policy_runtime.contracts.runtime import RuntimeResult
from policy_runtime.runtime.control_plane.service import run_query


def _stub_evidence_retrieval(monkeypatch):
    records = {
        "TZ": [
            {
                "event_id": "evt-tz-gaming-board-1",
                "country": "坦桑尼亚",
                "title": "Gaming sector Contributes to Government Revenue as Oversight is Strengthened",
                "summary": "坦桑尼亚博彩行业监管正在加强，并与政府税收收入和社会保护目标相关。",
                "source_url": "https://www.gamingboard.go.tz/news/gaming-sector-contributes",
                "source_name": "Gaming Board of Tanzania",
                "source_kind": "official_regulator",
                "institution_role": "regulator",
                "source_semantic_class": "event_news",
                "source_tier": "t1",
                "article_title": "Gaming sector Contributes to Government Revenue as Oversight is Strengthened",
                "published_at": "2026-04-21T09:00:00+00:00",
            }
        ],
        "NG": [
            {
                "event_id": "evt-ng-central-gaming-bill-1",
                "country": "尼日利亚",
                "title": "THE CENTRAL GAMING BILL",
                "summary": "尼日利亚博彩监管围绕中央博彩法案出现税务、牌照和州级监管权相关政策动向。",
                "source_url": "https://lslga.org/the-central-gaming-bill/",
                "source_name": "Lagos State Lotteries and Gaming Authority",
                "source_kind": "official_regulator",
                "institution_role": "regulator",
                "source_semantic_class": "event_news",
                "source_tier": "t1",
                "article_title": "THE CENTRAL GAMING BILL",
                "published_at": "2026-04-20T09:00:00+00:00",
            }
        ],
    }

    def fake_retrieve_candidate_events(
        _query,
        *,
        focus_terms=None,
        country_scope=None,
        time_scope=None,
        focus_id=None,
    ):
        _ = focus_terms, time_scope, focus_id
        country_code = (country_scope or ["TZ"])[0]
        return records.get(country_code, records["TZ"])

    monkeypatch.setattr(
        "policy_runtime.runtime.executors.evidence_answer.retrieve_candidate_events",
        fake_retrieve_candidate_events,
    )
    monkeypatch.setattr(
        "policy_runtime.pipeline.synthesis.knowledge.summarize_knowledge_from_events",
        lambda _query, *, events: (
            "基于当前事件证据，可初步判断："
            f"{events[0]['country']}博彩监管正在加强，并与税收和社会保护目标相关。"
        ),
    )


def test_run_query_attaches_card_payload_for_private_qa_result(monkeypatch):
    class RouterResult:
        decision_type = "inventory_qa"
        resolved_domain = "inventory"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "source_inventory"
        focus_terms = ["监管机构"]
        country_scope = ["KE"]
        time_scope = "none"
        reason_short = "inventory query"
        confidence = 0.91

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: RouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, decision: getattr(decision, "boundary_candidate", "allow"),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_inventory_answer",
        lambda _query, *, country_scope=None: "inventory answer",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.build_qa_card_payload",
        lambda result, *, channel_type: {
            "channel_type": channel_type,
            "answer": result.answer,
        },
    )

    result = run_query("肯尼亚有哪些监管机构", channel_type="private")

    assert result.answer == "inventory answer"
    assert result.card_payload == {
        "channel_type": "private",
        "answer": "inventory answer",
    }


def test_run_query_attaches_card_payload_for_group_qa_result(monkeypatch):
    class RouterResult:
        decision_type = "ops_status_qa"
        resolved_domain = "ops_status"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "ops_status"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ops query"
        confidence = 0.88

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: RouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, decision: getattr(decision, "boundary_candidate", "allow"),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_ops_status_answer",
        lambda _query: "ops answer",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.build_qa_card_payload",
        lambda result, *, channel_type: {
            "channel_type": channel_type,
            "answer": result.answer,
        },
    )

    result = run_query("服务现在是不是健康", channel_type="group")

    assert result.answer == "ops answer"
    assert result.card_payload == {
        "channel_type": "group",
        "answer": "ops answer",
    }


def test_run_query_keeps_api_channel_without_card_payload(monkeypatch):
    class RouterResult:
        decision_type = "capability_intro"
        resolved_domain = "capability"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "capability"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "capability query"
        confidence = 0.9

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: RouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, decision: getattr(decision, "boundary_candidate", "allow"),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_capability_intro",
        lambda _query: "capability answer",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.build_qa_card_payload",
        lambda result, *, channel_type: {
            "channel_type": channel_type,
            "answer": result.answer,
        },
    )

    result = run_query("你能做什么", channel_type="api")

    assert result.answer == "capability answer"
    assert result.card_payload is None


def test_run_query_routes_daily_briefing_dispatch_to_executor(monkeypatch):
    class RouterResult:
        decision_type = "daily_briefing_dispatch"
        resolved_domain = "runtime_operation"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "latest_push_dispatch"
        focus_terms = ["今日简报", "发送"]
        country_scope = []
        time_scope = "latest"
        reason_short = "dispatch request"
        confidence = 0.97

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: RouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, decision: getattr(decision, "boundary_candidate", "allow"),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_daily_briefing_dispatch",
        lambda: RuntimeResult(
            answer="已触发发送：今日简报已发送到 1 个默认群；本次生成 3 条内容；生成时间为 2026-05-21T15:00:00+08:00；消息引用为 msg-1。",
            trace={
                "presentation_mode": "dispatch",
                "dispatch_status": "sent",
                "target_ids": ["oc_test_group"],
                "item_count": 3,
                "generated_at": "2026-05-21T15:00:00+08:00",
                "message_id": "msg-1",
            },
        ),
    )

    result = run_query("发一下今日简报", channel_type="private")

    assert (
        result.answer
        == "已触发发送：今日简报已发送到 1 个默认群；本次生成 3 条内容；"
        "生成时间为 2026-05-21T15:00:00+08:00；消息引用为 msg-1。"
    )
    assert result.trace["decision_type"] == "daily_briefing_dispatch"
    assert result.trace["resolved_domain"] == "runtime_operation"
    assert result.trace["presentation_mode"] == "dispatch"
    assert result.trace["dispatch_status"] == "sent"
    assert result.card_payload is not None
    assert result.card_payload["header"]["title"]["content"] == "QA问答"
    assert result.card_payload["elements"][0]["content"] == "`Dispatch` `每日简报`"
    assert result.card_payload["elements"][1]["content"].startswith("**执行结果**\n已触发发送：今日简报已发送到 1 个默认群")
    assert result.card_payload["elements"][2]["content"] == "**发送目标**\n默认日报群：1 个\n- oc_test_group"


def test_run_query_clears_dispatch_card_payload_for_api_channel(monkeypatch):
    class RouterResult:
        decision_type = "daily_briefing_dispatch"
        resolved_domain = "runtime_operation"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "latest_push_dispatch"
        focus_terms = ["今日简报", "发送"]
        country_scope = []
        time_scope = "latest"
        reason_short = "dispatch request"
        confidence = 0.97

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: RouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_daily_briefing_dispatch",
        lambda: RuntimeResult(
            answer="已触发发送：今日简报已发送到 1 个默认群；本次生成 3 条内容；生成时间为 2026-05-21T15:00:00+08:00；消息引用为 msg-1。",
            trace={
                "presentation_mode": "dispatch",
                "dispatch_status": "sent",
                "target_ids": ["oc_test_group"],
                "item_count": 3,
                "generated_at": "2026-05-21T15:00:00+08:00",
                "message_id": "msg-1",
            },
        ),
    )

    result = run_query("发一下今日简报", channel_type="api")

    assert result.trace["decision_type"] == "daily_briefing_dispatch"
    assert result.trace["presentation_mode"] == "dispatch"
    assert result.card_payload is None


def test_run_query_preserves_executor_dispatch_card_payload_for_private_channel(monkeypatch):
    class RouterResult:
        decision_type = "daily_briefing_dispatch"
        resolved_domain = "runtime_operation"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "latest_push_dispatch"
        focus_terms = ["今日简报", "发送"]
        country_scope = []
        time_scope = "latest"
        reason_short = "dispatch request"
        confidence = 0.97

    existing_card_payload = {
        "header": {"title": {"tag": "plain_text", "content": "QA问答"}, "template": "blue"},
        "config": {"wide_screen_mode": True, "enable_forward": False},
        "elements": [{"tag": "markdown", "content": "`Dispatch` `每日简报`"}],
    }

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: RouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_daily_briefing_dispatch",
        lambda: RuntimeResult(
            answer="已触发发送：今日简报已发送到 1 个默认群；本次生成 3 条内容；生成时间为 2026-05-21T15:00:00+08:00；消息引用为 msg-1。",
            trace={
                "presentation_mode": "dispatch",
                "dispatch_status": "sent",
                "target_ids": ["oc_test_group"],
                "item_count": 3,
                "generated_at": "2026-05-21T15:00:00+08:00",
                "message_id": "msg-1",
            },
            card_payload=existing_card_payload,
        ),
    )

    result = run_query("发一下今日简报", channel_type="private")

    assert result.trace["decision_type"] == "daily_briefing_dispatch"
    assert result.card_payload == existing_card_payload


def test_run_query_blocks_readonly_daily_briefing_phrase_before_dispatch_executor(monkeypatch):
    class RouterResult:
        decision_type = "daily_briefing_dispatch"
        resolved_domain = "runtime_operation"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "latest_push_dispatch"
        focus_terms = ["每日简报", "功能"]
        country_scope = []
        time_scope = "latest"
        reason_short = "dispatch request"
        confidence = 0.97

    called = {"dispatch": False}

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: RouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_dispatch():
        called["dispatch"] = True
        return RuntimeResult(answer="should not send", trace={"presentation_mode": "dispatch"})

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_daily_briefing_dispatch",
        fake_dispatch,
    )

    result = run_query("每日简报功能现在支持什么？只解释，不执行任何推送", channel_type="private")

    assert called["dispatch"] is False
    assert result.trace["decision_type"] == "capability_intro"
    assert result.trace["presentation_mode"] == "capability"
    assert "不触发发送" in result.answer
    assert "已触发发送" not in result.answer
    assert "今日简报已发送" not in result.answer


def test_run_query_clears_executor_card_payload_for_api_evidence_result(monkeypatch):
    class RouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["坦桑尼亚", "博彩动态"]
        country_scope = ["TZ"]
        time_scope = "recent"
        reason_short = "evidence query"
        confidence = 0.95

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: RouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        lambda *args, **kwargs: RuntimeResult(
            answer="briefing answer",
            citations=[{"event_id": "evt-1"}],
            trace={},
            card_payload={"elements": [{"tag": "markdown", "content": "executor card"}]},
        ),
    )

    result = run_query("坦桑尼亚最近有哪些博彩动态", channel_type="api")

    assert result.answer == "briefing answer"
    assert result.card_payload is None


def test_run_query_carries_policy_subtype_into_trace_without_changing_answer_mode(monkeypatch):
    class RouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        policy_subtype = "tax"
        focus_terms = ["尼日利亚", "税务"]
        country_scope = ["NG"]
        time_scope = "recent"
        reason_short = "tax policy event"
        confidence = 0.91

    captured_kwargs: dict[str, object] = {}

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: RouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_evidence(_query, **kwargs):
        captured_kwargs.update(kwargs)
        return RuntimeResult(
            answer="围绕 尼日利亚，当前最值得关注的是：税务动态。",
            citations=[{"event_id": "evt-tax"}],
            trace={},
        )

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    result = run_query("尼日利亚最近的博彩税务新闻", channel_type="api")

    assert result.trace["answer_mode"] == "briefing"
    assert result.trace["policy_subtype"] == "tax"
    assert result.trace["policy_subtype_source"] == "llm"
    assert captured_kwargs["policy_subtype"] == "tax"


def test_run_query_preserves_executor_card_payload_for_private_evidence_result(monkeypatch):
    class RouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["坦桑尼亚", "博彩动态"]
        country_scope = ["TZ"]
        time_scope = "recent"
        reason_short = "evidence query"
        confidence = 0.95

    existing_card_payload = {"elements": [{"tag": "markdown", "content": "executor card"}]}

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: RouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        lambda *args, **kwargs: RuntimeResult(
            answer="briefing answer",
            citations=[{"event_id": "evt-1"}],
            trace={},
            card_payload=existing_card_payload,
        ),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.build_qa_card_payload",
        lambda result, *, channel_type: {
            "channel_type": channel_type,
            "answer": result.answer,
        },
    )

    result = run_query("坦桑尼亚最近有哪些博彩动态", channel_type="private")

    assert result.answer == "briefing answer"
    assert result.card_payload == existing_card_payload


def test_run_query_builds_generated_card_for_private_evidence_result_when_executor_returns_text_only(
    monkeypatch,
):
    class RouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["坦桑尼亚", "博彩动态"]
        country_scope = ["TZ"]
        time_scope = "recent"
        reason_short = "evidence query"
        confidence = 0.95

    captured: dict[str, object] = {}

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: RouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        lambda *args, **kwargs: RuntimeResult(
            answer="briefing answer",
            citations=[{"event_id": "evt-1"}],
            trace={},
        ),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.build_qa_card_payload",
        lambda result, *, channel_type: captured.update(
            {
                "answer": result.answer,
                "channel_type": channel_type,
            }
        )
        or {
            "channel_type": channel_type,
            "answer": result.answer,
        },
    )

    result = run_query("坦桑尼亚最近有哪些博彩动态", channel_type="private")

    assert result.answer == "briefing answer"
    assert captured == {
        "answer": "briefing answer",
        "channel_type": "private",
    }
    assert result.card_payload == {
        "channel_type": "private",
        "answer": "briefing answer",
    }


def test_run_query_builds_generated_card_for_group_evidence_result_when_executor_returns_text_only(
    monkeypatch,
):
    class RouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "knowledge"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["尼日利亚", "博彩新闻"]
        country_scope = ["NG"]
        time_scope = "recent"
        reason_short = "evidence query"
        confidence = 0.93

    captured: dict[str, object] = {}

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: RouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        lambda *args, **kwargs: RuntimeResult(
            answer="knowledge answer",
            citations=[{"event_id": "evt-2"}],
            trace={},
        ),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.build_qa_card_payload",
        lambda result, *, channel_type: captured.update(
            {
                "answer": result.answer,
                "channel_type": channel_type,
            }
        )
        or {
            "channel_type": channel_type,
            "answer": result.answer,
        },
    )

    result = run_query("尼日利亚最近有什么新闻", channel_type="group")

    assert result.answer == "knowledge answer"
    assert captured == {
        "answer": "knowledge answer",
        "channel_type": "group",
    }
    assert result.card_payload == {
        "channel_type": "group",
        "answer": "knowledge answer",
    }


def test_run_query_keeps_text_answer_when_card_rendering_fails_for_private_channel(monkeypatch):
    class RouterResult:
        decision_type = "inventory_qa"
        resolved_domain = "inventory"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "source_inventory"
        focus_terms = ["监管机构"]
        country_scope = ["TZ"]
        time_scope = "none"
        reason_short = "inventory query"
        confidence = 0.9

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: RouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_inventory_answer",
        lambda _query, *, country_scope=None: "inventory answer",
    )

    def raise_card_error(*_args, **_kwargs):
        raise RuntimeError("card render failed")

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.build_qa_card_payload",
        raise_card_error,
    )

    result = run_query("坦桑尼亚有哪些监管机构", channel_type="private")

    assert result.answer == "inventory answer"
    assert result.card_payload is None


def test_run_query_builds_inventory_card_with_guidance_for_private_channel(monkeypatch):
    class RouterResult:
        decision_type = "inventory_qa"
        resolved_domain = "inventory"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "source_inventory"
        focus_terms = ["监管机构"]
        country_scope = ["NG"]
        time_scope = "none"
        reason_short = "inventory query"
        confidence = 0.91

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: RouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_inventory_answer",
        lambda _query, *, country_scope=None: "当前跟踪的监管机构有 3 个：A、B、C。",
    )

    result = run_query("尼日利亚有哪些监管机构", channel_type="private")

    assert result.card_payload is not None
    assert any("**清单概览**" in element["content"] for element in result.card_payload["elements"])
    assert result.card_payload["elements"][2] == {
        "tag": "markdown",
        "content": (
            "**你可以继续这样问**\n"
            "- 这个国家有哪些新闻源？\n"
            "- 当前跟踪的数据源类型概览是什么？"
        ),
    }


def test_run_query_routes_capability_intro():
    result = run_query("你能做什么")
    assert result.answer.startswith("当前支持")


def test_run_query_answers_source_coverage_question_as_capability_intro():
    result = run_query("你能不能告诉我你覆盖哪些来源")
    assert result.trace["decision_type"] == "capability_intro"
    assert "重点覆盖国家" in result.answer
    assert "新闻源" in result.answer


def test_run_query_answers_policy_storage_question_as_public_safe_capability(monkeypatch):
    class RouterResult:
        decision_type = "capability_intro"
        resolved_domain = "capability_intro"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "capability_catalog"
        user_goal = "understand_system_data_storage"
        sensitivity = "public_safe"
        needs_clarification = False
        focus_terms = ["政策数据", "存储"]
        country_scope = []
        time_scope = "none"
        reason_short = "system data storage request"
        confidence = 0.88

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: RouterResult(),
    )

    result = run_query("现在你的政策数据存储在哪？", channel_type="private")

    assert result.trace["decision_type"] == "capability_intro"
    assert result.trace["user_goal"] == "understand_system_data_storage"
    assert result.trace["sensitivity"] == "public_safe"
    assert "原文证据" in result.answer
    assert "政策事件" in result.answer
    assert "知识结论" in result.answer
    assert "不会" in result.answer
    assert "连接串" in result.answer


def test_run_query_builds_capability_card_with_capability_tag_for_private_channel(monkeypatch):
    class RouterResult:
        decision_type = "capability_intro"
        resolved_domain = "capability_intro"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "capability"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "capability query"
        confidence = 0.9

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: RouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_capability_intro",
        lambda _query: (
            "当前支持重点国家的博彩动态简报、事件事实问答、监管机构与数据源查询，"
            "以及公开安全的运行状态说明。 重点覆盖国家包括尼日利亚、肯尼亚、坦桑尼亚和乌干达。"
        ),
    )

    result = run_query("你能做什么", channel_type="private")

    assert result.trace["presentation_mode"] == "capability"
    assert result.card_payload is not None
    assert result.card_payload["header"]["title"]["content"] == "QA问答"
    assert result.card_payload["elements"][0] == {
        "tag": "markdown",
        "content": "`Capability`",
    }
    assert result.card_payload["elements"][1]["content"].startswith("**当前支持**\n当前支持重点国家")


def test_run_query_answers_country_coverage_question_with_supported_countries():
    result = run_query("有哪些国家是你重点覆盖的")
    assert result.trace["decision_type"] == "capability_intro"
    assert "尼日利亚" in result.answer
    assert "肯尼亚" in result.answer
    assert "坦桑尼亚" in result.answer
    assert "乌干达" in result.answer


def test_run_query_answers_how_would_you_answer_latest_news_question_as_capability_intro():
    result = run_query("如果我要看乌干达最新新闻，你会怎么回答")
    assert result.trace["decision_type"] == "capability_intro"
    assert "最新动态简报" in result.answer
    assert "乌干达" in result.answer


def test_run_query_routes_inventory():
    result = run_query("肯尼亚有哪些监管机构")
    assert "监管机构" in result.answer
    assert "Betting Control and Licensing Board" in result.answer


def test_run_query_routes_inventory_source_type_overview():
    result = run_query("当前跟踪的数据源类型概览是什么")

    assert "数据源类型概览" in result.answer
    assert "监管机构类" in result.answer
    assert "可信媒体类" in result.answer


def test_run_query_routes_regulator_evidence_queries_through_pipeline(monkeypatch):
    _stub_evidence_retrieval(monkeypatch)

    result = run_query("请根据坦桑尼亚监管机构最近的博彩动态，给我一个知识结论")
    assert result.trace["answer_mode"] == "knowledge"
    assert result.citations
    assert (
        "当前缺少可直接用于知识归纳的结构化知识或分析能力" in result.answer
        or "初步判断" in result.answer
        or "知识结论" in result.answer
    )
    assert result.answer != "当前可归纳出的知识结论是：监管机构发布了新的牌照通知。"


def test_run_query_routes_regulator_briefing_queries_through_pipeline(monkeypatch):
    _stub_evidence_retrieval(monkeypatch)

    result = run_query("坦桑尼亚监管机构最近有哪些博彩动态")
    assert "坦桑尼亚" in result.answer
    assert result.trace["answer_mode"] == "briefing"
    assert result.citations


def test_run_query_routes_regulator_explicit_briefing_queries_through_pipeline(monkeypatch):
    _stub_evidence_retrieval(monkeypatch)

    result = run_query("请根据坦桑尼亚监管机构最近的博彩动态做个 briefing")
    assert "坦桑尼亚" in result.answer
    assert result.trace["answer_mode"] == "briefing"
    assert result.citations


def test_run_query_routes_evidence_answers_through_pipeline(monkeypatch):
    _stub_evidence_retrieval(monkeypatch)

    result = run_query("坦桑尼亚最近有哪些博彩动态")
    assert "坦桑尼亚" in result.answer
    assert result.citations


def test_run_query_routes_latest_news_queries_through_evidence_pipeline(monkeypatch):
    _stub_evidence_retrieval(monkeypatch)

    result = run_query("尼日利亚最新有什么新闻")
    assert "尼日利亚" in result.answer
    assert result.trace["decision_type"] == "evidence_answer"
    assert result.trace["boundary_final"] == "allow"
    assert result.citations


def test_run_query_routes_explicit_recent_list_queries_to_list_presentation(monkeypatch):
    events = [
        {
            "event_id": f"evt-ng-{index}",
            "country": "尼日利亚",
            "title": f"Nigeria gaming news {index}",
            "summary": f"尼日利亚第 {index} 条博彩新闻摘要。",
            "source_url": f"https://example.com/ng/news-{index}",
            "source_name": "Nigeria Gaming News",
            "source_kind": "official_regulator",
            "institution_role": "regulator",
            "source_semantic_class": "event_news",
            "source_tier": "t1",
            "article_title": f"Nigeria gaming news {index}",
            "published_at": f"2026-05-{index:02d}T09:00:00Z",
        }
        for index in range(1, 11)
    ]

    monkeypatch.setattr(
        "policy_runtime.runtime.executors.evidence_answer.retrieve_candidate_events",
        lambda _query, **_kwargs: events,
    )

    result = run_query("尼日利亚最近的10条新闻", channel_type="private")

    assert result.trace["presentation_mode"] == "news_list"
    assert len(result.citations) == 10
    assert "最近 10 条可核验博彩新闻" in result.answer
    assert result.card_payload is not None
    assert "**最近 10 条新闻**" in result.card_payload["elements"][1]["content"]


def test_run_query_routes_news_source_queries_through_inventory_pipeline():
    result = run_query("尼日利亚的新闻源有哪些")
    assert "尼日利亚" in result.answer
    assert result.trace["decision_type"] == "inventory_qa"
    assert result.trace["boundary_final"] == "allow"


def test_run_query_routes_service_health_question_to_ops_status():
    result = run_query("服务现在是不是健康")

    assert result.trace["decision_type"] == "ops_status_qa"
    assert result.trace["boundary_final"] == "allow"
    assert "运行" in result.answer


def test_run_query_routes_runtime_status_question_to_ops_status():
    result = run_query("现在 runtime 状态怎么样")

    assert result.trace["decision_type"] == "ops_status_qa"
    assert result.trace["boundary_final"] == "allow"
    assert "数据库" in result.answer
    assert "就绪" in result.answer


def test_run_query_refuses_callback_signature_question():
    result = run_query("回调签名算法是什么")

    assert result.trace["decision_type"] == "sensitive_refusal"
    assert result.trace["boundary_final"] == "sensitive_refusal"
    assert "敏感技术细节" in result.answer


def test_run_query_routes_factual_evidence_answers_through_pipeline(monkeypatch):
    _stub_evidence_retrieval(monkeypatch)

    result = run_query("坦桑尼亚这条博彩动态的核心事实是什么")
    assert result.answer.startswith("核心事实是：")
    assert result.trace["answer_mode"] == "factual"
    assert result.citations


def test_run_query_routes_knowledge_evidence_answers_through_pipeline(monkeypatch):
    _stub_evidence_retrieval(monkeypatch)

    result = run_query("根据坦桑尼亚最近的博彩动态，可以归纳出什么知识结论")
    assert result.trace["answer_mode"] == "knowledge"
    assert result.citations
    assert (
        "当前缺少可直接用于知识归纳的结构化知识或分析能力" in result.answer
        or "初步判断" in result.answer
        or "知识结论" in result.answer
        or any(term in result.answer for term in ("监管", "合规", "牌照", "税务"))
    )
    assert result.answer != "当前可归纳出的知识结论是：监管机构发布了新的牌照通知。"


def test_run_query_uses_llm_router_before_boundary_and_executor(monkeypatch):
    calls: list[str] = []

    class RouterResult:
        decision_type = "inventory_qa"
        resolved_domain = "inventory"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "source_inventory"
        focus_terms = ["肯尼亚", "监管机构"]
        country_scope = ["KE"]
        time_scope = "none"
        reason_short = "inventory query"
        confidence = 0.93

    def fake_route_query(**_kwargs):
        calls.append("route")
        return RouterResult()

    def fake_enforce(_query, _decision):
        calls.append("boundary")
        return "allow"

    def fake_inventory(_query, *, country_scope: list[str] | None = None):
        assert country_scope == ["KE"]
        calls.append("executor")
        return "inventory answer"

    monkeypatch.setattr("policy_runtime.runtime.control_plane.service.route_query", fake_route_query)
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        fake_enforce,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_inventory_answer",
        fake_inventory,
    )

    result = run_query("肯尼亚有哪些监管机构")

    assert result.answer == "inventory answer"
    assert calls == ["route", "boundary", "executor"]


def test_run_query_threads_router_country_scope_into_inventory_executor(monkeypatch):
    captured: dict[str, object] = {}

    class RouterResult:
        decision_type = "inventory_qa"
        resolved_domain = "inventory"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "source_inventory"
        focus_terms = ["监管机构"]
        country_scope = ["TZ"]
        time_scope = "none"
        reason_short = "inventory query"
        confidence = 0.91

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: RouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_inventory(query: str, *, country_scope: list[str] | None = None) -> str:
        captured["query"] = query
        captured["country_scope"] = country_scope
        return "inventory answer"

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_inventory_answer",
        fake_inventory,
    )

    result = run_query("有哪些监管机构")

    assert result.answer == "inventory answer"
    assert captured == {
        "query": "有哪些监管机构",
        "country_scope": ["TZ"],
    }


def test_run_query_threads_router_hints_into_evidence_executor(monkeypatch):
    captured: dict[str, object] = {}

    class RouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["坦桑尼亚", "博彩", "监管"]
        country_scope = ["TZ"]
        time_scope = "recent"
        reason_short = "evidence query"
        confidence = 0.95

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: RouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured["query"] = query
        captured["answer_mode"] = answer_mode
        captured["focus_terms"] = focus_terms
        captured["country_scope"] = country_scope
        captured["time_scope"] = time_scope
        captured["focus_id"] = focus_id
        return RuntimeResult(answer="briefing answer", citations=[{"event_id": "evt-1"}], trace={})

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    result = run_query("坦桑尼亚最近有哪些博彩动态")

    assert result.answer == "briefing answer"
    assert result.citations == [{"event_id": "evt-1"}]
    assert captured == {
        "query": "坦桑尼亚最近有哪些博彩动态",
        "answer_mode": "briefing",
        "focus_terms": ["坦桑尼亚", "博彩", "监管"],
        "country_scope": ["TZ"],
        "time_scope": "recent",
        "focus_id": None,
    }


def test_run_query_inherits_thread_focus_into_followup_evidence_query(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured: dict[str, object] = {}

    class BriefingRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["坦桑尼亚", "博彩动态"]
        country_scope = ["TZ"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.96

    class FollowupRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ambiguous followup"
        confidence = 0.72

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return BriefingRouterResult()
        return FollowupRouterResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured["query"] = query
        captured["answer_mode"] = answer_mode
        captured["focus_terms"] = focus_terms
        captured["country_scope"] = country_scope
        captured["time_scope"] = time_scope
        captured["focus_id"] = focus_id
        return RuntimeResult(answer="answer", citations=[{"event_id": "evt-1"}], trace={})

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    first = run_query("坦桑尼亚最近有哪些博彩动态", thread_id="thread-focus-1")
    second = run_query("这条动态的核心事实是什么", thread_id="thread-focus-1")

    assert first.trace["context_used"] is False
    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["answer_mode"] == "factual"
    assert second.trace["context_used"] is True
    assert captured == {
        "query": "这条动态的核心事实是什么",
        "answer_mode": "factual",
        "focus_terms": ["坦桑尼亚", "博彩动态"],
        "country_scope": ["TZ"],
        "time_scope": "recent",
        "focus_id": "evt-1",
    }


def test_run_query_uses_chat_focus_for_group_market_entry_followup_when_reply_focus_missing(monkeypatch):
    from policy_runtime.runtime.conversation.service import (
        clear_conversation_focus_store,
        remember_conversation_focus,
    )

    clear_conversation_focus_store()
    remember_conversation_focus(
        "chat:oc_group_market_entry_1",
        {
            "resolved_domain": "policy_event",
            "answer_mode": "briefing",
            "country_scope": ["TZ"],
            "focus_terms": ["坦桑尼亚", "博彩动态"],
            "focus_id": "evt-tz-market-entry",
        },
    )
    captured: dict[str, object] = {}

    class FollowupRouterResult:
        decision_type = "abstain"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "abstain"
        data_surface = "none"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "router cannot resolve market entry followup"
        confidence = 0.61

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: FollowupRouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, decision: getattr(decision, "boundary_candidate", "allow"),
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured.update(
            {
                "query": query,
                "answer_mode": answer_mode,
                "focus_terms": focus_terms,
                "country_scope": country_scope,
                "time_scope": time_scope,
                "focus_id": focus_id,
            }
        )
        return RuntimeResult(
            answer="进入当地市场要关注牌照暂停是否解除。",
            citations=[{"event_id": "evt-tz-market-entry"}],
            trace={},
        )

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    result = run_query(
        "如果我是准备进入当地市场的人，要关注什么",
        thread_id="missing-reply-message-id",
        reply_to_id="missing-reply-message-id",
        chat_focus_id="chat:oc_group_market_entry_1",
        channel_type="group",
    )

    assert result.answer == "进入当地市场要关注牌照暂停是否解除。"
    assert result.trace["decision_type"] == "evidence_answer"
    assert result.trace["answer_mode"] == "knowledge"
    assert result.trace["boundary_final"] == "allow"
    assert result.trace["context_used"] is True
    assert captured == {
        "query": "如果我是准备进入当地市场的人，要关注什么",
        "answer_mode": "knowledge",
        "focus_terms": ["坦桑尼亚", "博彩动态"],
        "country_scope": ["TZ"],
        "time_scope": "recent",
        "focus_id": "evt-tz-market-entry",
    }


def test_run_query_keeps_summary_followup_under_router_control(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured_router_calls: list[dict[str, object]] = []
    captured_evidence: list[dict[str, object]] = []

    class BriefingRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["尼日利亚"]
        country_scope = ["NG"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.96

    class FollowupRouterResult:
        decision_type = "abstain"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "abstain"
        data_surface = "none"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "router says abstain"
        confidence = 0.61

    def fake_route_query(**_kwargs):
        captured_router_calls.append(_kwargs)
        if len(captured_router_calls) == 1:
            return BriefingRouterResult()
        return FollowupRouterResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, decision: getattr(decision, "boundary_candidate", "allow"),
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured_evidence.append(
            {
                "query": query,
                "answer_mode": answer_mode,
                "focus_terms": focus_terms,
                "country_scope": country_scope,
                "time_scope": time_scope,
                "focus_id": focus_id,
            }
        )
        return RuntimeResult(answer="summary answer", citations=[{"event_id": "evt-ng-1"}], trace={})

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    run_query("尼日利亚最近的新闻", thread_id="thread-summary-followup-1")
    second = run_query("总结一下", thread_id="thread-summary-followup-1")

    assert len(captured_router_calls) == 2
    assert captured_router_calls[1]["thread_focus"]["resolved_domain"] == "policy_event"
    assert captured_router_calls[1]["thread_focus"]["answer_mode"] == "briefing"
    assert captured_router_calls[1]["thread_focus"]["country_scope"] == ["NG"]
    assert captured_router_calls[1]["thread_focus"]["focus_id"] == "evt-ng-1"
    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["boundary_final"] == "allow"
    assert second.answer == "summary answer"


def test_run_query_uses_second_candidate_for_second_worth_watching_followup(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured: list[dict[str, object]] = []

    class BriefingRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["坦桑尼亚", "博彩动态"]
        country_scope = ["TZ"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.96

    class FollowupRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ambiguous followup"
        confidence = 0.72

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return BriefingRouterResult()
        return FollowupRouterResult()

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured.append(
            {
                "query": query,
                "answer_mode": answer_mode,
                "focus_terms": focus_terms,
                "country_scope": country_scope,
                "time_scope": time_scope,
                "focus_id": focus_id,
            }
        )
        if focus_id == "evt-2":
            return RuntimeResult(
                answer="围绕 坦桑尼亚，第二个值得关注的是：第二条监管动态。",
                citations=[{"event_id": "evt-2"}],
                trace={},
            )
        return RuntimeResult(
            answer="围绕 坦桑尼亚，当前最值得关注的是：第一条监管动态。",
            citations=[{"event_id": "evt-1"}, {"event_id": "evt-2"}],
            trace={},
        )

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    run_query("坦桑尼亚最近有哪些博彩动态", thread_id="thread-focus-second-candidate-1")
    second = run_query("除了这条，还有没有第二个值得关注的点", thread_id="thread-focus-second-candidate-1")

    assert second.answer == "围绕 坦桑尼亚，第二个值得关注的是：第二条监管动态。"
    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["answer_mode"] == "briefing"
    assert second.trace["context_used"] is True
    assert captured[-1] == {
        "query": "除了这条，还有没有第二个值得关注的点",
        "answer_mode": "briefing",
        "focus_terms": ["坦桑尼亚", "博彩动态"],
        "country_scope": ["TZ"],
        "time_scope": "recent",
        "focus_id": "evt-2",
    }


def test_run_query_reports_when_no_second_candidate_exists(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()

    class BriefingRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["坦桑尼亚", "博彩动态"]
        country_scope = ["TZ"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.96

    class FollowupRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ambiguous followup"
        confidence = 0.72

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return BriefingRouterResult()
        return FollowupRouterResult()

    captured: list[dict[str, object]] = []

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured.append(
            {
                "query": query,
                "answer_mode": answer_mode,
                "focus_terms": focus_terms,
                "country_scope": country_scope,
                "time_scope": time_scope,
                "focus_id": focus_id,
            }
        )
        return RuntimeResult(
            answer="围绕 坦桑尼亚，当前最值得关注的是：第一条监管动态。",
            citations=[{"event_id": "evt-1"}],
            trace={},
        )

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    run_query("坦桑尼亚最近有哪些博彩动态", thread_id="thread-focus-second-candidate-missing")
    second = run_query("除了这条，还有没有第二个值得关注的点", thread_id="thread-focus-second-candidate-missing")

    assert second.answer == "当前可核验的候选事件里，暂时只有这一条值得关注，暂无明确的第二条。"
    assert second.citations == [{"event_id": "evt-1"}]
    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["answer_mode"] == "briefing"
    assert second.trace["context_used"] is True
    assert captured[-1]["focus_id"] == "evt-1"


def test_run_query_preserves_candidate_chain_after_second_candidate_answer(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store, get_conversation_focus

    clear_conversation_focus_store()

    class BriefingRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["尼日利亚", "最近新闻"]
        country_scope = ["NG"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.95

    class FollowupRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ambiguous followup"
        confidence = 0.73

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return BriefingRouterResult()
        return FollowupRouterResult()

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        if focus_id == "evt-2":
            return RuntimeResult(
                answer="围绕 尼日利亚，第二个值得关注的是：第二条税务动态。",
                citations=[{"event_id": "evt-2"}],
                trace={},
            )
        if focus_id == "evt-3":
            return RuntimeResult(
                answer="围绕 尼日利亚，第三个值得关注的是：第三条广告监管动态。",
                citations=[{"event_id": "evt-3"}],
                trace={},
            )
        return RuntimeResult(
            answer="围绕 尼日利亚，当前最值得关注的是：第一条法案动态。",
            citations=[
                {"event_id": "evt-1"},
                {"event_id": "evt-2"},
                {"event_id": "evt-3"},
            ],
            trace={},
        )

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    run_query("尼日利亚最近有什么新闻", thread_id="thread-focus-third-candidate-1")
    second = run_query("除了这条，还有没有第二个值得关注的点", thread_id="thread-focus-third-candidate-1")
    third = run_query("下一条呢", thread_id="thread-focus-third-candidate-1")

    assert second.answer == "围绕 尼日利亚，第二个值得关注的是：第二条税务动态。"
    assert third.answer == "围绕 尼日利亚，第三个值得关注的是：第三条广告监管动态。"
    assert get_conversation_focus("thread-focus-third-candidate-1") == {
        "resolved_domain": "policy_event",
        "answer_mode": "briefing",
        "country_scope": ["NG"],
        "focus_terms": ["尼日利亚", "最近新闻"],
        "time_scope": "recent",
        "focus_id": "evt-3",
        "candidate_event_ids": ["evt-1", "evt-2", "evt-3"],
        "candidate_position": 2,
    }


def test_run_query_inherits_country_into_inventory_followup(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()

    class BriefingRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["肯尼亚", "博彩政策新闻"]
        country_scope = ["KE"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.96

    class InventoryFollowupResult:
        decision_type = "inventory_qa"
        resolved_domain = "inventory"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "source_inventory"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "inventory followup"
        confidence = 0.81

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return BriefingRouterResult()
        return InventoryFollowupResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        lambda *args, **kwargs: RuntimeResult(answer="answer", citations=[{"event_id": "evt-1"}], trace={}),
    )

    captured: dict[str, object] = {}

    def fake_inventory(query: str, *, country_scope: list[str] | None = None) -> str:
        captured["query"] = query
        captured["country_scope"] = country_scope
        return "inventory answer"

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_inventory_answer",
        fake_inventory,
    )

    run_query("肯尼亚最近的博彩政策新闻给我总结一下", thread_id="thread-focus-2")
    second = run_query("把监管机构也告诉我", thread_id="thread-focus-2")

    assert second.trace["decision_type"] == "inventory_qa"
    assert second.trace["context_used"] is True
    assert captured == {
        "query": "把监管机构也告诉我",
        "country_scope": ["KE"],
    }


def test_run_query_treats_summary_followup_as_knowledge_request(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured_evidence: list[dict[str, object]] = []

    class BriefingRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["尼日利亚", "博彩动态"]
        country_scope = ["NG"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.96

    class FollowupRouterResult:
        decision_type = "abstain"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "abstain"
        data_surface = "none"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "followup unclear"
        confidence = 0.51

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return BriefingRouterResult()
        return FollowupRouterResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
        policy_subtype: str | None = None,
    ):
        captured_evidence.append(
            {
                "query": query,
                "answer_mode": answer_mode,
                "focus_terms": focus_terms,
                "country_scope": country_scope,
                "time_scope": time_scope,
                "focus_id": focus_id,
                "policy_subtype": policy_subtype,
            }
        )
        return RuntimeResult(answer="summary answer", citations=[{"event_id": "evt-ng-1"}], trace={})

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    first = run_query("尼日利亚最近的博彩新闻给我总结一下", thread_id="thread-summary-followup-2")
    second = run_query("总结一下", thread_id="thread-summary-followup-2")

    assert first.trace["decision_type"] == "evidence_answer"
    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["boundary_final"] == "allow"
    assert captured_evidence[1]["answer_mode"] == "briefing"


def test_run_query_switches_country_on_explicit_country_followup(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured: dict[str, object] = {}

    class BriefingRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["坦桑尼亚", "博彩动态"]
        country_scope = ["TZ"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.96

    class CountrySwitchFollowupResult:
        decision_type = "abstain"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "abstain"
        data_surface = "none"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ambiguous followup"
        confidence = 0.63

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return BriefingRouterResult()
        return CountrySwitchFollowupResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured["query"] = query
        captured["answer_mode"] = answer_mode
        captured["focus_terms"] = focus_terms
        captured["country_scope"] = country_scope
        captured["time_scope"] = time_scope
        captured["focus_id"] = focus_id
        return RuntimeResult(answer="followup answer", citations=[{"event_id": "evt-2"}], trace={})

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    run_query("坦桑尼亚最近有哪些博彩动态", thread_id="thread-focus-3")
    second = run_query("乌干达最近呢", thread_id="thread-focus-3")

    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["answer_mode"] == "briefing"
    assert second.trace["context_used"] is False
    assert captured == {
        "query": "乌干达最近呢",
        "answer_mode": "briefing",
        "focus_terms": ["乌干达"],
        "country_scope": ["UG"],
        "time_scope": "recent",
        "focus_id": None,
    }


def test_run_query_prefers_explicit_country_in_new_private_question_over_stale_focus(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured: list[dict[str, object]] = []

    class TanzaniaBriefingResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["坦桑尼亚", "博彩动态"]
        country_scope = ["TZ"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.96

    class RouterMissedCountryResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "router missed explicit country extraction"
        confidence = 0.78

    call_count = {"value": 0}

    def fake_route_query(**kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return TanzaniaBriefingResult()
        assert kwargs["query"] == "尼日利亚最近有什么新闻"
        return RouterMissedCountryResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured.append(
            {
                "query": query,
                "answer_mode": answer_mode,
                "focus_terms": focus_terms,
                "country_scope": country_scope,
                "time_scope": time_scope,
                "focus_id": focus_id,
            }
        )
        event_id = "evt-tz-1" if "坦桑尼亚" in query else "evt-ng-1"
        return RuntimeResult(answer="answer", citations=[{"event_id": event_id}], trace={})

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    run_query("坦桑尼亚最近有哪些博彩动态", thread_id="thread-private-stale-1", channel_type="private")
    second = run_query("尼日利亚最近有什么新闻", thread_id="thread-private-stale-1", channel_type="private")

    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["answer_mode"] == "briefing"
    assert captured[-1] == {
        "query": "尼日利亚最近有什么新闻",
        "answer_mode": "briefing",
        "focus_terms": ["尼日利亚"],
        "country_scope": ["NG"],
        "time_scope": "recent",
        "focus_id": None,
    }


def test_run_query_maps_ambiguous_trend_followup_to_knowledge_using_thread_focus(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured: dict[str, object] = {}

    class BriefingRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["尼日利亚", "新闻"]
        country_scope = ["NG"]
        time_scope = "latest"
        reason_short = "briefing query"
        confidence = 0.95

    class TrendFollowupResult:
        decision_type = "abstain"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "abstain"
        data_surface = "none"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ambiguous followup"
        confidence = 0.62

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return BriefingRouterResult()
        return TrendFollowupResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured["query"] = query
        captured["answer_mode"] = answer_mode
        captured["focus_terms"] = focus_terms
        captured["country_scope"] = country_scope
        captured["time_scope"] = time_scope
        captured["focus_id"] = focus_id
        return RuntimeResult(answer="knowledge answer", citations=[{"event_id": "evt-3"}], trace={})

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    run_query("尼日利亚最新有什么新闻", thread_id="thread-focus-4")
    second = run_query("这反映出什么趋势", thread_id="thread-focus-4")

    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["answer_mode"] == "knowledge"
    assert second.trace["context_used"] is True
    assert captured == {
        "query": "这反映出什么趋势",
        "answer_mode": "knowledge",
        "focus_terms": ["尼日利亚", "新闻"],
        "country_scope": ["NG"],
        "time_scope": "latest",
        "focus_id": "evt-3",
    }


def test_run_query_keeps_new_country_focus_for_factual_followup_after_country_switch(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured: list[dict[str, object]] = []

    class TanzaniaBriefingResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["坦桑尼亚", "博彩动态"]
        country_scope = ["TZ"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.96

    class AbstainFollowupResult:
        decision_type = "abstain"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "abstain"
        data_surface = "none"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ambiguous followup"
        confidence = 0.63

    class FactualFollowupResult:
        decision_type = "abstain"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "abstain"
        data_surface = "none"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ambiguous factual followup"
        confidence = 0.71

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return TanzaniaBriefingResult()
        if call_count["value"] == 2:
            return AbstainFollowupResult()
        return FactualFollowupResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured.append(
            {
                "query": query,
                "answer_mode": answer_mode,
                "focus_terms": focus_terms,
                "country_scope": country_scope,
                "time_scope": time_scope,
                "focus_id": focus_id,
            }
        )
        event_id = "evt-ug" if query == "乌干达最近呢" else "evt-factual"
        return RuntimeResult(answer="answer", citations=[{"event_id": event_id}], trace={})

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    run_query("坦桑尼亚最近有哪些博彩动态", thread_id="thread-focus-5")
    run_query("乌干达最近呢", thread_id="thread-focus-5")
    third = run_query("再提炼成核心事实", thread_id="thread-focus-5")

    assert third.trace["decision_type"] == "evidence_answer"
    assert third.trace["answer_mode"] == "factual"
    assert third.trace["context_used"] is True
    assert captured[-1] == {
        "query": "再提炼成核心事实",
        "answer_mode": "factual",
        "focus_terms": ["乌干达"],
        "country_scope": ["UG"],
        "time_scope": "recent",
        "focus_id": "evt-ug",
    }


def test_run_query_clears_old_candidate_chain_for_explicit_country_second_followup(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured: list[dict[str, object]] = []

    class TanzaniaBriefingResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["坦桑尼亚", "博彩动态"]
        country_scope = ["TZ"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.96

    class CountrySecondFollowupResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ambiguous second candidate followup"
        confidence = 0.72

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return TanzaniaBriefingResult()
        return CountrySecondFollowupResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured.append(
            {
                "query": query,
                "answer_mode": answer_mode,
                "focus_terms": focus_terms,
                "country_scope": country_scope,
                "time_scope": time_scope,
                "focus_id": focus_id,
            }
        )
        if country_scope == ["NG"]:
            return RuntimeResult(
                answer="围绕 尼日利亚，第二条是：尼日利亚广告监管动态。",
                citations=[{"event_id": "evt-ng-1"}, {"event_id": "evt-ng-2"}],
                trace={},
            )
        return RuntimeResult(
            answer="围绕 坦桑尼亚，当前最值得关注的是：第一条。",
            citations=[{"event_id": "evt-tz-1"}, {"event_id": "evt-tz-2"}],
            trace={},
        )

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    run_query("坦桑尼亚最近有哪些博彩动态", thread_id="thread-country-second-reset-1")
    second = run_query("回到尼日利亚，第二条是什么？", thread_id="thread-country-second-reset-1")

    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["answer_mode"] == "briefing"
    assert captured[-1] == {
        "query": "回到尼日利亚，第二条是什么？",
        "answer_mode": "briefing",
        "focus_terms": ["尼日利亚"],
        "country_scope": ["NG"],
        "time_scope": "recent",
        "focus_id": None,
    }
    assert "尼日利亚" in second.answer
    assert "坦桑尼亚" not in second.answer


def test_run_query_promotes_knowledge_mode_after_explicit_country_switch(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured: list[dict[str, object]] = []

    class TanzaniaBriefingResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["坦桑尼亚", "博彩动态"]
        country_scope = ["TZ"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.96

    class AbstainFollowupResult:
        decision_type = "abstain"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "abstain"
        data_surface = "none"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ambiguous followup"
        confidence = 0.63

    class KnowledgeFollowupResult:
        decision_type = "abstain"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "abstain"
        data_surface = "none"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ambiguous knowledge followup"
        confidence = 0.74

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return TanzaniaBriefingResult()
        if call_count["value"] == 2:
            return AbstainFollowupResult()
        return KnowledgeFollowupResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured.append(
            {
                "query": query,
                "answer_mode": answer_mode,
                "focus_terms": focus_terms,
                "country_scope": country_scope,
                "time_scope": time_scope,
                "focus_id": focus_id,
            }
        )
        return RuntimeResult(answer="knowledge answer", citations=[{"event_id": "evt-ug-2"}], trace={})

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    run_query("坦桑尼亚最近有哪些博彩动态", thread_id="thread-focus-6")
    run_query("乌干达最近呢", thread_id="thread-focus-6")
    third = run_query("根据乌干达这条，可以归纳出什么知识结论", thread_id="thread-focus-6")

    assert third.trace["decision_type"] == "evidence_answer"
    assert third.trace["answer_mode"] == "knowledge"
    assert third.trace["context_used"] is True
    assert captured[-1] == {
        "query": "根据乌干达这条，可以归纳出什么知识结论",
        "answer_mode": "knowledge",
        "focus_terms": ["乌干达"],
        "country_scope": ["UG"],
        "time_scope": "recent",
        "focus_id": None,
    }


def test_run_query_answers_source_actor_followup_from_thread_focus(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured: list[dict[str, object]] = []

    class BriefingRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["坦桑尼亚", "博彩动态"]
        country_scope = ["TZ"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.96

    class AbstainFollowupResult:
        decision_type = "abstain"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "abstain"
        data_surface = "none"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ambiguous source followup"
        confidence = 0.61

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return BriefingRouterResult()
        return AbstainFollowupResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured.append(
            {
                "query": query,
                "answer_mode": answer_mode,
                "focus_terms": focus_terms,
                "country_scope": country_scope,
                "time_scope": time_scope,
                "focus_id": focus_id,
            }
        )
        return RuntimeResult(
            answer="核心事实是：Gaming Board issued the notice",
            citations=[{"event_id": "evt-source", "source_url": "https://example.com"}],
            trace={},
        )

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    run_query("坦桑尼亚最近有哪些博彩动态", thread_id="thread-focus-7")
    second = run_query("这条是谁发的", thread_id="thread-focus-7")

    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["answer_mode"] == "factual"
    assert second.trace["context_used"] is True
    assert captured[-1] == {
        "query": "这条是谁发的",
        "answer_mode": "factual",
        "focus_terms": ["坦桑尼亚", "博彩动态"],
        "country_scope": ["TZ"],
        "time_scope": "recent",
        "focus_id": "evt-source",
    }


def test_run_query_answers_actor_followup_variant_with_thread_focus(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured: list[dict[str, object]] = []

    class BriefingRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["尼日利亚", "新闻"]
        country_scope = ["NG"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.95

    class AbstainFollowupResult:
        decision_type = "abstain"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "abstain"
        data_surface = "none"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ambiguous followup"
        confidence = 0.62

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return BriefingRouterResult()
        return AbstainFollowupResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured.append(
            {
                "query": query,
                "answer_mode": answer_mode,
                "focus_terms": focus_terms,
                "country_scope": country_scope,
                "time_scope": time_scope,
                "focus_id": focus_id,
            }
        )
        return RuntimeResult(
            answer="这条来自：National Assembly",
            citations=[{"event_id": "evt-ng-actor"}],
            trace={},
        )

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    run_query("尼日利亚最近有什么新闻", thread_id="thread-focus-actor-variant")
    second = run_query("这条动态的牵头机构是谁", thread_id="thread-focus-actor-variant")

    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["answer_mode"] == "factual"
    assert second.trace["context_used"] is True
    assert captured[-1] == {
        "query": "这条动态的牵头机构是谁",
        "answer_mode": "factual",
        "focus_terms": ["尼日利亚", "新闻"],
        "country_scope": ["NG"],
        "time_scope": "recent",
        "focus_id": "evt-ng-actor",
    }


def test_run_query_promotes_actor_followup_when_router_returns_inventory(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured: list[dict[str, object]] = []

    class BriefingRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["坦桑尼亚", "博彩动态"]
        country_scope = ["TZ"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.95

    class InventoryFollowupResult:
        decision_type = "inventory_qa"
        resolved_domain = "inventory"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "source_inventory"
        focus_terms = ["机构"]
        country_scope = []
        time_scope = "none"
        reason_short = "inventory query"
        confidence = 0.71

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return BriefingRouterResult()
        return InventoryFollowupResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured.append(
            {
                "query": query,
                "answer_mode": answer_mode,
                "focus_terms": focus_terms,
                "country_scope": country_scope,
                "time_scope": time_scope,
                "focus_id": focus_id,
            }
        )
        return RuntimeResult(
            answer="这条来自：Gaming Board of Tanzania",
            citations=[{"event_id": "evt-tz-actor"}],
            trace={},
        )

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    run_query("坦桑尼亚最近有哪些博彩动态", thread_id="thread-focus-actor-inventory")
    second = run_query("这条是哪个机构发布的", thread_id="thread-focus-actor-inventory")

    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["answer_mode"] == "factual"
    assert second.trace["context_used"] is True
    assert captured[-1] == {
        "query": "这条是哪个机构发布的",
        "answer_mode": "factual",
        "focus_terms": ["坦桑尼亚", "博彩动态"],
        "country_scope": ["TZ"],
        "time_scope": "recent",
        "focus_id": "evt-tz-actor",
    }


def test_run_query_promotes_inventory_recent_news_followup_to_briefing(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured: list[dict[str, object]] = []

    class InventoryRouterResult:
        decision_type = "inventory_qa"
        resolved_domain = "inventory"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "source_inventory"
        focus_terms = ["监管机构"]
        country_scope = ["UG"]
        time_scope = "none"
        reason_short = "inventory query"
        confidence = 0.93

    class AbstainFollowupResult:
        decision_type = "abstain"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "abstain"
        data_surface = "none"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ambiguous followup"
        confidence = 0.59

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return InventoryRouterResult()
        return AbstainFollowupResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_inventory_answer",
        lambda _query, *, country_scope=None: "乌干达监管机构包括 National Lotteries and Gaming Regulatory Board。",
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured.append(
            {
                "query": query,
                "answer_mode": answer_mode,
                "focus_terms": focus_terms,
                "country_scope": country_scope,
                "time_scope": time_scope,
                "focus_id": focus_id,
            }
        )
        return RuntimeResult(
            answer="围绕乌干达，当前最值得关注的是最新监管动态。",
            citations=[{"event_id": "evt-ug-news"}],
            trace={},
        )

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    run_query("乌干达有哪些监管机构", thread_id="thread-focus-inventory-news")
    second = run_query("那最近有什么新闻", thread_id="thread-focus-inventory-news")

    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["answer_mode"] == "briefing"
    assert second.trace["context_used"] is True
    assert captured[-1]["query"] == "那最近有什么新闻"
    assert captured[-1]["answer_mode"] == "briefing"
    assert captured[-1]["country_scope"] == ["UG"]
    assert captured[-1]["time_scope"] == "recent"
    assert captured[-1]["focus_id"] is None


def test_run_query_promotes_inventory_detail_followup_from_thread_focus(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured: dict[str, object] = {}

    class InventoryRouterResult:
        decision_type = "inventory_qa"
        resolved_domain = "inventory"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "source_inventory"
        focus_terms = ["数据源"]
        country_scope = ["NG"]
        time_scope = "none"
        reason_short = "inventory query"
        confidence = 0.93

    class AbstainFollowupResult:
        decision_type = "abstain"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "abstain"
        data_surface = "none"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ambiguous followup"
        confidence = 0.51

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return InventoryRouterResult()
        return AbstainFollowupResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_inventory(query: str, *, country_scope: list[str] | None = None) -> str:
        captured["query"] = query
        captured["country_scope"] = country_scope
        return "尼日利亚当前跟踪的监管机构有：共 7 个，机构1、机构2、机构3、机构4、机构5、机构6、机构7"

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_inventory_answer",
        fake_inventory,
    )

    run_query("尼日利亚的数据源有哪些", thread_id="thread-inventory-detail-1")
    second = run_query("能详细列一下吗", thread_id="thread-inventory-detail-1")

    assert second.trace["decision_type"] == "inventory_qa"
    assert second.trace["context_used"] is True
    assert second.answer.startswith("尼日利亚当前跟踪的监管机构有")
    assert captured == {
        "query": "能详细列一下吗",
        "country_scope": ["NG"],
    }


def test_run_query_abstains_on_ambiguous_country_pronoun_after_ops_turn(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()

    class OpsRouterResult:
        decision_type = "ops_status_qa"
        resolved_domain = "ops_status"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "runtime_status"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ops query"
        confidence = 0.95

    class AmbiguousFollowupResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = []
        country_scope = []
        time_scope = "recent"
        reason_short = "llm guessed policy followup"
        confidence = 0.78

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return OpsRouterResult()
        return AmbiguousFollowupResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_ops_status_answer",
        lambda _query: "服务当前运行中，公开状态面可返回数据库、beat 和消息接入是否就绪。",
    )

    evidence_called = {"value": False}

    def fake_evidence(*_args, **_kwargs):
        evidence_called["value"] = True
        return RuntimeResult(answer="should not execute", citations=[{"event_id": "evt-1"}], trace={})

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    first = run_query("当前运行状态正常吗", thread_id="thread-focus-ops-1")
    second = run_query("这个国家最近有什么新闻", thread_id="thread-focus-ops-1")

    assert first.trace["decision_type"] == "ops_status_qa"
    assert second.trace["decision_type"] == "abstain"
    assert second.trace["boundary_final"] == "abstain"
    assert second.trace["context_used"] is False
    assert second.answer == "当前无法基于安全且明确的证据回答这个问题。"
    assert evidence_called["value"] is False


def test_run_query_answers_actor_followup_with_source_name_using_thread_focus(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()

    class BriefingRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["坦桑尼亚", "博彩动态"]
        country_scope = ["TZ"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.96

    class ActorFollowupResult:
        decision_type = "abstain"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "abstain"
        data_surface = "none"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ambiguous followup"
        confidence = 0.63

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return BriefingRouterResult()
        return ActorFollowupResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.executors.evidence_answer.retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-source",
                "country": "坦桑尼亚",
                "title": "GBT | Gaming sector Contributes to Government Revenue as Oversight is Strengthened to Protect Society",
                "summary": "坦桑尼亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整；主要发布/牵头机构为 This was highlighted during a seminar organized by Gaming Board；Tier-1 影响评级为中；关键词包括 gambling, gaming, licensing, tax。",
                "source_url": "https://www.gamingboard.go.tz/news/gaming-sector-contributes-to-government-revenue-as-oversight-is-strengthened-to-protect-society",
                "source_name": "Gaming Board of Tanzania",
                "article_title": "GBT | Gaming sector Contributes to Government Revenue as Oversight is Strengthened to Protect Society",
                "published_at": "2026-04-23T00:00:00Z",
            }
        ],
    )

    run_query("坦桑尼亚最近有哪些博彩动态", thread_id="thread-focus-actor-1")
    second = run_query("这条是谁发的", thread_id="thread-focus-actor-1")

    assert second.answer == "这条来自：Gaming Board of Tanzania"
    assert second.citations == [
        {
            "event_id": "evt-source",
            "source_url": "https://www.gamingboard.go.tz/news/gaming-sector-contributes-to-government-revenue-as-oversight-is-strengthened-to-protect-society",
            "source_name": "Gaming Board of Tanzania",
            "article_title": "GBT | Gaming sector Contributes to Government Revenue as Oversight is Strengthened to Protect Society",
        }
    ]
    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["answer_mode"] == "factual"
    assert second.trace["context_used"] is True


def test_run_query_corrects_actor_followup_when_router_returns_briefing(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()

    class BriefingRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["尼日利亚", "新闻"]
        country_scope = ["NG"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.96

    class MisclassifiedActorFollowupResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["尼日利亚", "新闻"]
        country_scope = ["NG"]
        time_scope = "recent"
        reason_short = "llm guessed policy followup"
        confidence = 0.74

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return BriefingRouterResult()
        return MisclassifiedActorFollowupResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.executors.evidence_answer.retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-source-ng",
                "country": "尼日利亚",
                "title": "THE CENTRAL GAMING BILL",
                "summary": "尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整；主要发布/牵头机构为 National Assembly；Tier-1 影响评级为中；关键词包括 betting, bet, gambling, lottery。",
                "source_url": "https://example.com/nigeria-central-gaming-bill",
                "source_name": "National Assembly",
                "article_title": "THE CENTRAL GAMING BILL",
                "published_at": "2026-04-24T00:00:00Z",
            }
        ],
    )

    run_query("尼日利亚最近有什么新闻", thread_id="thread-focus-actor-2")
    second = run_query("这条动态是谁发的", thread_id="thread-focus-actor-2")

    assert second.answer == "这条来自：National Assembly"
    assert second.citations == [
        {
            "event_id": "evt-source-ng",
            "source_url": "https://example.com/nigeria-central-gaming-bill",
            "source_name": "National Assembly",
            "article_title": "THE CENTRAL GAMING BILL",
        }
    ]
    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["answer_mode"] == "factual"
    assert second.trace["context_used"] is True


def test_run_query_promotes_institution_name_followup_to_inventory(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured: dict[str, object] = {}

    class NigeriaBriefingResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["尼日利亚", "博彩新闻"]
        country_scope = ["NG"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.96

    class MisclassifiedFollowupResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["尼日利亚", "博彩新闻"]
        country_scope = ["NG"]
        time_scope = "recent"
        reason_short = "llm guessed event followup"
        confidence = 0.68

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return NigeriaBriefingResult()
        return MisclassifiedFollowupResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        lambda *args, **kwargs: RuntimeResult(
            answer="围绕 尼日利亚，当前最值得关注的是：尼日利亚 博彩政策事件……",
            citations=[{"event_id": "evt-ng-actor"}],
            trace={},
        ),
    )

    def fake_inventory(query: str, *, country_scope: list[str] | None = None) -> str:
        captured["query"] = query
        captured["country_scope"] = country_scope
        return "尼日利亚当前跟踪的博彩监管机构名称是：Lagos State Lotteries and Gaming Authority"

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_inventory_answer",
        fake_inventory,
    )

    run_query("尼日利亚最近有什么博彩新闻", thread_id="thread-focus-institution-name-1")
    second = run_query("拉各斯州彩票与博彩监管名称是什么", thread_id="thread-focus-institution-name-1")

    assert second.trace["decision_type"] == "inventory_qa"
    assert second.trace["context_used"] is True
    assert captured == {
        "query": "拉各斯州彩票与博彩监管名称是什么",
        "country_scope": ["NG"],
    }
    assert "Lagos State Lotteries and Gaming Authority" in second.answer


def test_run_query_promotes_classification_followup_from_thread_focus(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured: list[dict[str, object]] = []

    class BriefingRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["坦桑尼亚", "博彩动态"]
        country_scope = ["TZ"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.95

    class AbstainFollowupResult:
        decision_type = "abstain"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "abstain"
        data_surface = "none"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ambiguous followup"
        confidence = 0.61

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return BriefingRouterResult()
        return AbstainFollowupResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured.append(
            {
                "query": query,
                "answer_mode": answer_mode,
                "focus_terms": focus_terms,
                "country_scope": country_scope,
                "time_scope": time_scope,
                "focus_id": focus_id,
            }
        )
        return RuntimeResult(
            answer="这条动态属于牌照类调整，不是税务调整。",
            citations=[{"event_id": "evt-tz-classification"}],
            trace={},
        )

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    run_query("坦桑尼亚最近有哪些博彩动态", thread_id="thread-focus-classification-1")
    second = run_query("这条动态和税务有关还是牌照有关", thread_id="thread-focus-classification-1")

    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["answer_mode"] == "factual"
    assert second.trace["context_used"] is True
    assert captured[-1] == {
        "query": "这条动态和税务有关还是牌照有关",
        "answer_mode": "factual",
        "focus_terms": ["坦桑尼亚", "博彩动态"],
        "country_scope": ["TZ"],
        "time_scope": "recent",
        "focus_id": "evt-tz-classification",
    }


def test_run_query_corrects_classification_followup_when_router_returns_briefing(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured: list[dict[str, object]] = []

    class BriefingRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["坦桑尼亚", "博彩动态"]
        country_scope = ["TZ"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.95

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        return BriefingRouterResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured.append(
            {
                "query": query,
                "answer_mode": answer_mode,
                "focus_terms": focus_terms,
                "country_scope": country_scope,
                "time_scope": time_scope,
                "focus_id": focus_id,
            }
        )
        return RuntimeResult(
            answer="这条动态属于牌照类调整，不是税务调整。",
            citations=[{"event_id": "evt-tz-classification-2"}],
            trace={},
        )

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    run_query("坦桑尼亚最近有哪些博彩动态", thread_id="thread-focus-classification-2")
    second = run_query("这条动态和税务有关还是牌照有关", thread_id="thread-focus-classification-2")

    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["answer_mode"] == "factual"
    assert second.trace["context_used"] is True
    assert captured[-1] == {
        "query": "这条动态和税务有关还是牌照有关",
        "answer_mode": "factual",
        "focus_terms": ["坦桑尼亚", "博彩动态"],
        "country_scope": ["TZ"],
        "time_scope": "recent",
        "focus_id": "evt-tz-classification-2",
    }


def test_run_query_corrects_multi_option_classification_followup_when_router_returns_briefing(
    monkeypatch,
):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured: list[dict[str, object]] = []

    class BriefingRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["尼日利亚", "博彩新闻"]
        country_scope = ["NG"]
        time_scope = "recent"
        reason_short = "llm guessed briefing followup"
        confidence = 0.89

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: BriefingRouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured.append(
            {
                "query": query,
                "answer_mode": answer_mode,
                "focus_terms": focus_terms,
                "country_scope": country_scope,
                "time_scope": time_scope,
                "focus_id": focus_id,
            }
        )
        return RuntimeResult(
            answer="这条动态主要属于广告/营销合规监管，不是税务调整，也不是牌照调整。",
            citations=[{"event_id": "evt-ng-classification-options"}],
            trace={},
        )

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    run_query("尼日利亚最近有哪些博彩新闻？", thread_id="thread-focus-classification-options")
    second = run_query(
        "这条和税务、牌照、广告、执法哪个更相关？",
        thread_id="thread-focus-classification-options",
    )

    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["answer_mode"] == "factual"
    assert second.trace["context_used"] is True
    assert captured[-1] == {
        "query": "这条和税务、牌照、广告、执法哪个更相关？",
        "answer_mode": "factual",
        "focus_terms": ["尼日利亚", "博彩新闻"],
        "country_scope": ["NG"],
        "time_scope": "recent",
        "focus_id": "evt-ng-classification-options",
    }


def test_run_query_promotes_impact_followup_from_thread_focus(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured: list[dict[str, object]] = []

    class BriefingRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["坦桑尼亚", "博彩动态"]
        country_scope = ["TZ"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.95

    class AbstainFollowupResult:
        decision_type = "abstain"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "abstain"
        data_surface = "none"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ambiguous followup"
        confidence = 0.58

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return BriefingRouterResult()
        return AbstainFollowupResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured.append(
            {
                "query": query,
                "answer_mode": answer_mode,
                "focus_terms": focus_terms,
                "country_scope": country_scope,
                "time_scope": time_scope,
                "focus_id": focus_id,
            }
        )
        return RuntimeResult(
            answer="对运营商最直接的影响是：新申请人短期内无法获得新的老虎机/路线经营牌照。",
            citations=[{"event_id": "evt-tz-impact"}],
            trace={},
        )

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    run_query("坦桑尼亚最近有哪些博彩动态", thread_id="thread-focus-impact-1")
    second = run_query("对运营商最直接的影响是什么", thread_id="thread-focus-impact-1")

    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["answer_mode"] == "knowledge"
    assert second.trace["context_used"] is True
    assert captured[-1] == {
        "query": "对运营商最直接的影响是什么",
        "answer_mode": "knowledge",
        "focus_terms": ["坦桑尼亚", "博彩动态"],
        "country_scope": ["TZ"],
        "time_scope": "recent",
        "focus_id": "evt-tz-impact",
    }


def test_run_query_promotes_market_entry_followup_from_thread_focus(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured: list[dict[str, object]] = []

    class BriefingRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["坦桑尼亚", "博彩动态"]
        country_scope = ["TZ"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.95

    class AbstainFollowupResult:
        decision_type = "abstain"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "abstain"
        data_surface = "none"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ambiguous followup"
        confidence = 0.57

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return BriefingRouterResult()
        return AbstainFollowupResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured.append(
            {
                "query": query,
                "answer_mode": answer_mode,
                "focus_terms": focus_terms,
                "country_scope": country_scope,
                "time_scope": time_scope,
                "focus_id": focus_id,
            }
        )
        return RuntimeResult(
            answer="如果准备进入当地市场，优先要关注牌照暂停是否解除、电子监控系统建设进度以及新的准入时间表。",
            citations=[{"event_id": "evt-tz-market-entry"}],
            trace={},
        )

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    run_query("坦桑尼亚最近有哪些博彩动态", thread_id="thread-focus-market-entry-1")
    second = run_query("如果我是准备进入当地市场的人，要关注什么", thread_id="thread-focus-market-entry-1")

    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["answer_mode"] == "knowledge"
    assert second.trace["context_used"] is True
    assert captured[-1] == {
        "query": "如果我是准备进入当地市场的人，要关注什么",
        "answer_mode": "knowledge",
        "focus_terms": ["坦桑尼亚", "博彩动态"],
        "country_scope": ["TZ"],
        "time_scope": "recent",
        "focus_id": "evt-tz-market-entry",
    }


def test_run_query_promotes_time_followup_from_thread_focus(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured: list[dict[str, object]] = []

    class BriefingRouterResult:
        decision_type = "evidence_answer"
        resolved_domain = "policy_event"
        answer_mode = "briefing"
        boundary_candidate = "allow"
        data_surface = "policy_events"
        focus_terms = ["坦桑尼亚", "博彩动态"]
        country_scope = ["TZ"]
        time_scope = "recent"
        reason_short = "briefing query"
        confidence = 0.95

    class AbstainFollowupResult:
        decision_type = "abstain"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "abstain"
        data_surface = "none"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ambiguous followup"
        confidence = 0.58

    call_count = {"value": 0}

    def fake_route_query(**_kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return BriefingRouterResult()
        return AbstainFollowupResult()

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        fake_route_query,
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured.append(
            {
                "query": query,
                "answer_mode": answer_mode,
                "focus_terms": focus_terms,
                "country_scope": country_scope,
                "time_scope": time_scope,
                "focus_id": focus_id,
            }
        )
        return RuntimeResult(
            answer="这条动态的时间点是：2026年4月10日。",
            citations=[{"event_id": "evt-tz-time"}],
            trace={},
        )

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    run_query("坦桑尼亚最近有哪些博彩动态", thread_id="thread-focus-time-1")
    second = run_query("这条动态的时间点是什么", thread_id="thread-focus-time-1")

    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["answer_mode"] == "factual"
    assert second.trace["context_used"] is True
    assert captured[-1] == {
        "query": "这条动态的时间点是什么",
        "answer_mode": "factual",
        "focus_terms": ["坦桑尼亚", "博彩动态"],
        "country_scope": ["TZ"],
        "time_scope": "recent",
        "focus_id": "evt-tz-time",
    }


def test_run_query_prefers_reply_bound_focus_over_shared_private_thread(monkeypatch):
    from policy_runtime.runtime.conversation.service import clear_conversation_focus_store

    clear_conversation_focus_store()
    captured: list[dict[str, object]] = []

    class FollowupRouterResult:
        decision_type = "abstain"
        resolved_domain = "policy_event"
        answer_mode = "none"
        boundary_candidate = "abstain"
        data_surface = "none"
        focus_terms = []
        country_scope = []
        time_scope = "none"
        reason_short = "ambiguous followup"
        confidence = 0.61

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: FollowupRouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )

    def fake_evidence(
        query: str,
        *,
        answer_mode: str,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ):
        captured.append(
            {
                "query": query,
                "answer_mode": answer_mode,
                "focus_terms": focus_terms,
                "country_scope": country_scope,
                "time_scope": time_scope,
                "focus_id": focus_id,
            }
        )
        return RuntimeResult(
            answer="如果准备进入当地市场，优先要关注牌照暂停是否解除、电子监控系统建设进度以及新的准入时间表。",
            citations=[{"event_id": "evt-tz-market-entry"}],
            trace={},
        )

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_evidence_answer",
        fake_evidence,
    )

    from policy_runtime.runtime.conversation.service import remember_conversation_focus

    remember_conversation_focus(
        "oc_private_shared",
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
            "focus_id": "evt-tz-market-entry",
        },
    )

    second = run_query(
        "如果我是准备进入当地市场的人，要关注什么",
        thread_id="oc_private_shared",
        reply_to_id="msg-private-tz",
        channel_type="private",
    )

    assert second.trace["decision_type"] == "evidence_answer"
    assert second.trace["answer_mode"] == "knowledge"
    assert second.trace["context_used"] is True
    assert captured[-1] == {
        "query": "如果我是准备进入当地市场的人，要关注什么",
        "answer_mode": "knowledge",
        "focus_terms": ["坦桑尼亚", "博彩动态"],
        "country_scope": ["TZ"],
        "time_scope": "recent",
        "focus_id": "evt-tz-market-entry",
    }
