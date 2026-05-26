from policy_runtime.contracts.runtime import RuntimeResult
from policy_runtime.runtime.executors import evidence_answer
from policy_runtime.domains.knowledge import repository as knowledge_repository
from policy_runtime.pipeline.synthesis import knowledge as knowledge_synthesis
from policy_runtime.infrastructure.llm.router_client import RouterLLMUnavailableError


def test_knowledge_mode_prefers_runtime_knowledge_records(monkeypatch):
    def fake_events(
        _query: str,
        *,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
    ) -> list[dict]:
        assert focus_terms is None
        assert country_scope is None
        assert time_scope is None
        return [
            {
                "event_id": "evt-1",
                "country": "坦桑尼亚",
                "title": "Licensing circular",
                "summary": "监管机构确认了新的牌照规则。",
                "source_url": "https://regulator.example/tz/license-change",
                "source_name": "Tanzania Gaming Board",
                "article_title": "Licensing circular",
            }
        ]

    def fake_knowledge(query: str, *, source_event_ids: list[str]) -> list[dict]:
        assert "坦桑尼亚" in query
        assert source_event_ids == ["evt-1"]
        return [
            {
                "knowledge_id": "kb-1",
                "country": "坦桑尼亚",
                "topic": "license_change.policy_status",
                "current_value": "审批收紧",
                "value_type": "text",
                "effective_date": "2026-05-01",
                "source_event_id": "evt-1",
                "source_url": "https://regulator.example/tz/license-change",
                "source_name": "Tanzania Gaming Board",
                "event_title": "Licensing circular",
                "summary": "New licensing rule confirmed.",
            }
        ]

    monkeypatch.setattr(evidence_answer, "retrieve_candidate_knowledge", fake_knowledge)
    monkeypatch.setattr(evidence_answer, "retrieve_candidate_events", fake_events)

    result = evidence_answer.execute_evidence_answer(
        query="根据坦桑尼亚最近的博彩动态，可以归纳出什么知识结论",
        answer_mode="knowledge",
    )

    assert result.answer.startswith("基于当前事件证据，可初步判断：")
    assert "审批收紧" not in result.answer
    assert "New licensing rule confirmed" in result.answer
    assert result.citations == [
        {
            "event_id": "evt-1",
            "knowledge_id": "kb-1",
            "source_event_id": "evt-1",
            "source_url": "https://regulator.example/tz/license-change",
            "source_name": "Tanzania Gaming Board",
            "article_title": "Licensing circular",
            "topic": "license_change.policy_status",
        }
    ]


def test_knowledge_mode_normalizes_event_title_into_article_title_for_confirmed_knowledge(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, *, focus_terms=None, country_scope=None, time_scope=None: [
            {
                "event_id": "evt-knowledge-title-1",
                "country": "坦桑尼亚",
                "title": "Licensing circular",
                "summary": "监管机构确认了新的牌照规则。",
                "source_url": "https://regulator.example/tz/license-change",
                "source_name": "Tanzania Gaming Board",
                "article_title": "Licensing circular",
            }
        ],
    )
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_knowledge",
        lambda _query, *, source_event_ids: [
            {
                "knowledge_id": "kb-title-1",
                "country": "坦桑尼亚",
                "topic": "license_change.policy_status",
                "current_value": "审批收紧",
                "value_type": "text",
                "effective_date": "2026-05-01",
                "source_event_id": source_event_ids[0],
                "source_url": "https://regulator.example/tz/license-change",
                "source_name": "Tanzania Gaming Board",
                "event_title": "Confirmed knowledge title",
                "summary": "New licensing rule confirmed.",
            }
        ],
    )

    result = evidence_answer.execute_evidence_answer(
        query="根据坦桑尼亚最近的博彩动态，可以归纳出什么知识结论",
        answer_mode="knowledge",
    )

    assert result.answer.startswith("基于当前事件证据，可初步判断：")
    assert result.citations == [
        {
            "event_id": "evt-knowledge-title-1",
            "knowledge_id": "kb-title-1",
            "source_event_id": "evt-knowledge-title-1",
            "source_url": "https://regulator.example/tz/license-change",
            "source_name": "Tanzania Gaming Board",
            "article_title": "Confirmed knowledge title",
            "topic": "license_change.policy_status",
        }
    ]


def test_knowledge_mode_falls_back_to_event_pipeline_when_no_knowledge_match(monkeypatch):
    llm_calls: list[dict] = []

    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_knowledge",
        lambda _query, *, source_event_ids: [] if source_event_ids == ["evt-2"] else [],
    )
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, *, focus_terms=None, country_scope=None, time_scope=None: [
            {
                "event_id": "evt-2",
                "country": "坦桑尼亚",
                "title": "Licensing notice",
                "summary": "监管机构发布了新的牌照通知。",
                "source_url": "https://regulator.example/tz/notice",
                "source_name": "Tanzania Gaming Board",
                "article_title": "Board notice",
            }
        ],
    )
    monkeypatch.setattr(
        evidence_answer,
        "synthesize_knowledge_from_events",
        lambda query, events: llm_calls.append({"query": query, "events": events})
        or RuntimeResult(
            answer="基于当前事件证据，可初步判断监管机构正在收紧牌照管理。",
            citations=[
                {
                    "event_id": "evt-2",
                    "source_url": "https://regulator.example/tz/notice",
                }
            ],
            trace={"answer_mode": "knowledge", "knowledge_generation": "llm_event_synthesis"},
        ),
        raising=False,
    )

    result = evidence_answer.execute_evidence_answer(
        query="根据坦桑尼亚最近的博彩动态，可以归纳出什么知识结论",
        answer_mode="knowledge",
    )

    assert result.answer == "基于当前事件证据，可初步判断监管机构正在收紧牌照管理。"
    assert result.citations == [
        {
            "event_id": "evt-2",
            "source_url": "https://regulator.example/tz/notice",
        }
    ]
    assert llm_calls == [
        {
            "query": "根据坦桑尼亚最近的博彩动态，可以归纳出什么知识结论",
            "events": [
                {
                    "event_id": "evt-2",
                    "country": "坦桑尼亚",
                    "title": "Licensing notice",
                    "summary": "监管机构发布了新的牌照通知。",
                    "source_url": "https://regulator.example/tz/notice",
                    "source_name": "Tanzania Gaming Board",
                    "article_title": "Board notice",
                }
            ],
        }
    ]


def test_knowledge_mode_does_not_echo_current_value_template(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, *, focus_terms=None, country_scope=None, time_scope=None: [
            {
                "event_id": "evt-template-1",
                "country": "坦桑尼亚",
                "title": "Licensing circular",
                "summary": "监管机构确认了新的牌照规则。",
                "source_url": "https://regulator.example/tz/license-change",
                "source_name": "Tanzania Gaming Board",
                "article_title": "Licensing circular",
            }
        ],
    )
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_knowledge",
        lambda _query, *, source_event_ids: [
            {
                "knowledge_id": "kb-template-1",
                "country": "坦桑尼亚",
                "topic": "license_change.policy_status",
                "current_value": "审批收紧",
                "value_type": "text",
                "effective_date": "2026-05-01",
                "source_event_id": source_event_ids[0],
                "source_url": "https://regulator.example/tz/license-change",
                "source_name": "Tanzania Gaming Board",
                "event_title": "Licensing circular",
                "summary": "监管机构确认了新的牌照规则。",
            }
        ],
    )

    result = evidence_answer.execute_evidence_answer(
        query="根据坦桑尼亚最近的博彩动态，可以归纳出什么知识结论",
        answer_mode="knowledge",
    )

    assert "当前可归纳出的知识结论是：" not in result.answer
    assert "审批收紧" not in result.answer
    assert result.answer.startswith("基于当前事件证据，可初步判断：")


def test_knowledge_mode_resolves_operator_impact_for_advertising_compliance_event(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, *, focus_terms=None, country_scope=None, time_scope=None: [
            {
                "event_id": "evt-arcon-1",
                "country": "尼日利亚",
                "title": "ARCON, state gaming regulators sign MoU to unify gaming advertising regulation effective April - Business News Nigeria",
                "summary": "尼日利亚ARCON与各州博彩监管机构签署谅解备忘录，拟自4月起统一博彩广告监管，意味着广告审批与合规要求可能趋于一致。",
                "source_url": "https://example.com/ng/arcon-gaming-advertising-mou",
                "source_name": "BusinessDay Nigeria",
                "article_title": "ARCON, state gaming regulators sign MoU to unify gaming advertising regulation effective April - Business News Nigeria",
            }
        ],
    )

    result = evidence_answer.execute_evidence_answer(
        query="尼日利亚最近的博彩新闻对运营商最直接的影响是什么",
        answer_mode="knowledge",
        focus_terms=["尼日利亚", "博彩新闻"],
        country_scope=["NG"],
        time_scope="recent",
        policy_subtype="advertising_compliance",
    )

    assert "广告审批" in result.answer or "合规要求" in result.answer
    assert result.citations[0]["event_id"] == "evt-arcon-1"


def test_knowledge_mode_degrades_to_event_grounded_summary_when_event_llm_is_unavailable(monkeypatch):
    monkeypatch.setattr(
        knowledge_synthesis,
        "summarize_knowledge_from_events",
        lambda _query, *, events: (_ for _ in ()).throw(RouterLLMUnavailableError("empty llm payload")),
    )

    result = knowledge_synthesis.synthesize_knowledge_from_events(
        "根据尼日利亚最近的博彩动态，可以归纳出什么知识结论",
        [
            {
                "event_id": "evt-3",
                "country": "尼日利亚",
                "title": "Central gaming bill",
                "summary": "监管机构发布了新的博彩法案说明。",
                "source_url": "https://example.com/ng/bill",
                "source_name": "Nigeria Regulator",
                "article_title": "Central gaming bill",
            }
        ],
    )

    assert result.answer == "基于当前事件证据，可初步判断尼日利亚博彩监管出现了新的政策动向；当前最直接的依据是 Central gaming bill。"
    assert result.citations == [
        {
            "event_id": "evt-3",
            "source_url": "https://example.com/ng/bill",
            "source_name": "Nigeria Regulator",
            "article_title": "Central gaming bill",
        }
    ]
    assert result.trace["knowledge_generation"] == "event_grounded_degrade"


def test_list_confirmed_knowledge_by_event_ids_uses_adapter_backed_substrate(monkeypatch):
    captured: dict[str, object] = {}

    class _Adapter:
        def list_confirmed_knowledge_by_event_ids(self, *, source_event_ids: list[str], limit: int) -> list[dict]:
            captured["source_event_ids"] = source_event_ids
            captured["limit"] = limit
            return [
                {
                    "knowledge_id": "kb-adapter-1",
                    "country": "TZ",
                    "topic": "license_change.policy_status",
                    "current_value": "审批收紧",
                    "value_type": "text",
                    "effective_date": "2026-05-01",
                    "source_event_id": "evt-1",
                    "source_url": "https://regulator.example/tz/license-change",
                    "source_name": "Tanzania Gaming Board",
                    "event_title": "Licensing circular",
                    "summary": "New licensing rule confirmed.",
                }
            ]

    monkeypatch.setattr(
        knowledge_repository,
        "get_policy_substrate_adapter",
        lambda: _Adapter(),
        raising=False,
    )

    records = knowledge_repository.list_confirmed_knowledge_by_event_ids([" evt-1 ", "", "evt-1"])

    assert records == [
        {
            "knowledge_id": "kb-adapter-1",
            "country": "坦桑尼亚",
            "topic": "license_change.policy_status",
            "current_value": "审批收紧",
            "value_type": "text",
            "effective_date": "2026-05-01",
            "source_event_id": "evt-1",
            "source_url": "https://regulator.example/tz/license-change",
            "source_name": "Tanzania Gaming Board",
            "event_title": "Licensing circular",
            "summary": "New licensing rule confirmed.",
        }
    ]
    assert captured == {
        "source_event_ids": ["evt-1", "evt-1"],
        "limit": 10,
    }
