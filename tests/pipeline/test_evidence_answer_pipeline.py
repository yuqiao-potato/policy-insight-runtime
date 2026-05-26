from policy_runtime.runtime.executors.evidence_answer import execute_evidence_answer
from policy_runtime.runtime.executors import evidence_answer


def _sample_runtime_event(
    *,
    event_id: str,
    country: str = "坦桑尼亚",
    title: str = "监管机构发布新的牌照通知",
    summary: str = "坦桑尼亚监管机构发布了新的博彩牌照通知。",
    source_url: str = "https://regulator.example/tz/license",
    source_name: str = "Tanzania Gaming Board",
    article_title: str = "Licensing notice",
    published_at: str = "2026-05-15T09:30:00Z",
) -> dict:
    return {
        "event_id": event_id,
        "country": country,
        "title": title,
        "summary": summary,
        "source_url": source_url,
        "source_name": source_name,
        "article_title": article_title,
        "published_at": published_at,
    }


def test_evidence_answer_pipeline_returns_briefing_with_citations(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [_sample_runtime_event(event_id="evt-briefing-1")],
    )

    result = execute_evidence_answer(
        query="坦桑尼亚最近有哪些博彩动态",
        answer_mode="briefing",
        focus_terms=["牌照", "监管"],
        country_scope=["TZ"],
    )
    assert "坦桑尼亚" in result.answer
    assert isinstance(result.citations, list)
    assert result.citations
    assert result.citations[0]["source_url"].startswith("https://")


def test_evidence_answer_pipeline_briefing_keeps_multiple_candidate_citations(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            _sample_runtime_event(
                event_id="evt-ng-1",
                country="尼日利亚",
                title="Central gaming bill",
                summary="尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整。",
                source_url="https://example.com/ng/central-gaming-bill",
                source_name="Lagos State Lotteries and Gaming Authority",
                article_title="THE CENTRAL GAMING BILL",
                published_at="2026-01-26T10:40:56Z",
            ),
            _sample_runtime_event(
                event_id="evt-ng-2",
                country="尼日利亚",
                title="VAT removed on betting stakes",
                summary="尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整；关键词包括 betting, vat。",
                source_url="https://example.com/ng/remove-vat-betting",
                source_name="FocusGN Africa",
                article_title="Nigeria removes VAT on betting stakes under new tax law",
                published_at="2026-01-15T08:00:00Z",
            ),
            _sample_runtime_event(
                event_id="evt-ng-3",
                country="尼日利亚",
                title="ARCON signs gaming advertising MoU",
                summary="尼日利亚 ARCON 与州博彩监管机构签署谅解备忘录，拟统一博彩广告监管。",
                source_url="https://example.com/ng/arcon-mou",
                source_name="BusinessDay Nigeria",
                article_title="ARCON, state gaming regulators sign MoU",
                published_at="2026-03-11T12:36:38Z",
            ),
        ],
    )

    result = execute_evidence_answer(
        query="尼日利亚最近有什么新闻",
        answer_mode="briefing",
        focus_terms=["尼日利亚", "最近新闻"],
        country_scope=["NG"],
        time_scope="recent",
    )

    assert len(result.citations) >= 3
    assert {citation["event_id"] for citation in result.citations[:3]} == {
        "evt-ng-1",
        "evt-ng-2",
        "evt-ng-3",
    }


def test_evidence_answer_pipeline_respects_explicit_recent_list_limit(monkeypatch):
    events = [
        _sample_runtime_event(
            event_id=f"evt-ng-{index}",
            country="尼日利亚",
            title=f"Nigeria gaming news {index}",
            summary=f"尼日利亚第 {index} 条博彩新闻摘要。",
            source_url=f"https://example.com/ng/news-{index}",
            source_name="Nigeria Gaming News",
            article_title=f"Nigeria gaming news {index}",
            published_at=f"2026-05-{index:02d}T09:00:00Z",
        )
        for index in range(1, 11)
    ]
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: events,
    )

    result = execute_evidence_answer(
        query="尼日利亚最近的10条新闻",
        answer_mode="briefing",
        focus_terms=["尼日利亚", "最近新闻"],
        country_scope=["NG"],
        time_scope="recent",
    )

    assert len(result.citations) == 10
    assert result.trace["presentation_mode"] == "news_list"
    assert "最近 10 条" in result.answer


def test_evidence_answer_pipeline_keeps_generic_recent_briefing(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            _sample_runtime_event(
                event_id="evt-ng-briefing-1",
                country="尼日利亚",
                title="Nigeria briefing event",
                summary="尼日利亚博彩行业正探索在增长与监管之间实现平衡。",
                source_url="https://example.com/ng/briefing-1",
                source_name="Nigeria Gaming News",
                article_title="Nigeria briefing event",
                published_at="2026-05-15T09:00:00Z",
            )
        ],
    )

    result = execute_evidence_answer(
        query="尼日利亚最近有哪些博彩新闻",
        answer_mode="briefing",
        focus_terms=["尼日利亚", "最近新闻"],
        country_scope=["NG"],
        time_scope="recent",
    )

    assert result.trace["answer_mode"] == "briefing"
    assert result.trace.get("presentation_mode") != "news_list"
    assert "围绕 尼日利亚，当前最值得关注的是：" in result.answer


def test_evidence_answer_pipeline_preserves_article_title_and_source_name_in_citations(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            _sample_runtime_event(
                event_id="evt-citation-fields-1",
                article_title="Licensing notice",
                source_name="Tanzania Gaming Board",
                source_url="https://regulator.example/tz/license",
            )
        ],
    )

    result = execute_evidence_answer(
        query="坦桑尼亚最近有哪些博彩动态",
        answer_mode="briefing",
        focus_terms=["牌照", "监管"],
        country_scope=["TZ"],
    )

    assert result.citations
    assert result.citations[0]["article_title"] == "Licensing notice"
    assert result.citations[0]["source_name"] == "Tanzania Gaming Board"
    assert result.citations[0]["source_url"] == "https://regulator.example/tz/license"


def test_evidence_answer_pipeline_returns_factual_with_citations(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [_sample_runtime_event(event_id="evt-factual-1")],
    )

    result = execute_evidence_answer(
        query="坦桑尼亚最近有哪些博彩动态",
        answer_mode="factual",
        focus_terms=["牌照", "监管"],
        country_scope=["TZ"],
    )
    assert result.answer.startswith("核心事实是：")
    assert isinstance(result.citations, list)
    assert result.citations


def test_evidence_answer_pipeline_returns_knowledge_with_citations(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [_sample_runtime_event(event_id="evt-knowledge-source-1")],
    )
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_knowledge",
        lambda _query, *, source_event_ids: [
            {
                "knowledge_id": "kn-1",
                "source_event_id": source_event_ids[0],
                "current_value": "坦桑尼亚监管收紧的趋势正在增强。",
                "source_url": "https://regulator.example/tz/license",
                "topic": "licensing",
            }
        ],
    )

    result = execute_evidence_answer(
        query="坦桑尼亚最近有哪些博彩动态",
        answer_mode="knowledge",
        focus_terms=["牌照", "监管"],
        country_scope=["TZ"],
    )
    assert result.answer.startswith("基于当前事件证据，可初步判断")
    assert isinstance(result.citations, list)
    assert result.citations


def test_evidence_answer_pipeline_does_not_present_bootstrap_onboarding_copy_as_briefing(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "bootstrap-ng-1",
                "country": "尼日利亚",
                "title": "Special Control Unit against Money Laundering 最新监管来源更新",
                "summary": "尼日利亚政府政策来源 Special Control Unit against Money Laundering 已纳入 runtime 只读证据候选。",
                "source_url": "https://www.scuml.org/",
                "source_name": "Special Control Unit against Money Laundering",
                "article_title": "SCUML source bootstrap",
            }
        ],
    )

    result = execute_evidence_answer(
        query="尼日利亚最新有什么新闻",
        answer_mode="briefing",
    )

    assert result.answer == "当前缺少可直接用于新闻简报的真实事件证据，请换一个更具体的国家、机构或时间范围再试。"
    assert result.citations == []


def test_evidence_answer_pipeline_does_not_present_bootstrap_onboarding_copy_as_factual(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "bootstrap-tz-1",
                "country": "坦桑尼亚",
                "title": "Parliament of Tanzania 最新监管来源更新",
                "summary": "坦桑尼亚政府政策来源 Parliament of Tanzania 已纳入 runtime 只读证据候选。",
                "source_url": "https://www.parliament.go.tz/",
                "source_name": "Parliament of Tanzania",
                "article_title": "Parliament source bootstrap",
            }
        ],
    )

    result = execute_evidence_answer(
        query="坦桑尼亚这条博彩动态的核心事实是什么",
        answer_mode="factual",
    )

    assert result.answer == "当前缺少可直接用于事实提炼的真实事件证据，请换一个更具体的国家、机构或时间范围再试。"
    assert result.citations == []


def test_evidence_answer_pipeline_does_not_present_bootstrap_onboarding_copy_as_knowledge(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "bootstrap-ke-1",
                "country": "肯尼亚",
                "title": "Parliament of Kenya 最新监管来源更新",
                "summary": "肯尼亚政府政策来源 Parliament of Kenya 已纳入 runtime 只读证据候选。",
                "source_url": "https://www.parliament.go.ke/",
                "source_name": "Parliament of Kenya",
                "article_title": "Parliament source bootstrap",
            }
        ],
    )

    result = execute_evidence_answer(
        query="根据肯尼亚最近新闻，可以归纳出什么知识结论",
        answer_mode="knowledge",
    )

    assert result.answer == "当前缺少可直接用于知识归纳的真实事件证据，请换一个更具体的国家、机构或时间范围再试。"
    assert result.citations == []


def test_evidence_answer_pipeline_ranks_event_results_with_query_signal(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            _sample_runtime_event(
                event_id="evt-kenya-rank-1",
                country="肯尼亚",
                title="监管机构发布新的牌照通知",
                summary="肯尼亚监管机构发布了新的博彩牌照通知。",
                source_url="https://regulator.example/ke/license",
                source_name="Kenya Regulator",
                article_title="Licensing notice",
            )
        ],
    )

    result = execute_evidence_answer(
        query="肯尼亚监管机构最近有哪些博彩动态",
        answer_mode="briefing",
        focus_terms=["监管机构", "牌照"],
        country_scope=["KE"],
    )

    assert result.answer
    assert result.citations


def test_evidence_answer_pipeline_prefers_policy_core_events_over_country_only_disclaimers(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            _sample_runtime_event(
                event_id="evt-ng-disclaimer-1",
                country="尼日利亚",
                title="Industrial chemical may trigger hormone-sensitive cancers",
                summary="该来源报道尼日利亚研究人员呼吁对PFOS实施更严格监管，但未披露尼日利亚政府或监管机构已发布任何博彩相关政策或正式法规变更。",
                source_url="https://example.com/ng/pfos",
                source_name="Vanguard Nigeria",
                article_title="Industrial chemical may trigger hormone-sensitive cancers",
                published_at="2026-05-10T10:05:58Z",
            ),
            _sample_runtime_event(
                event_id="evt-ng-policy-core-1",
                country="尼日利亚",
                title="The federal government lacks the power to regulate lottery and gaming in Nigeria.",
                summary="尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于市场准入限制；Tier-1 影响评级为中；关键词包括 nigeria, lottery, gaming, regulatory authority。",
                source_url="https://example.com/ng/gaming-bill",
                source_name="BusinessDay Nigeria",
                article_title="The federal government lacks the power to regulate lottery and gaming in Nigeria.",
                published_at="2026-03-11T12:36:38Z",
            ),
        ],
    )

    result = execute_evidence_answer(
        query="尼日利亚最新有什么新闻",
        answer_mode="briefing",
        country_scope=["NG"],
        time_scope="latest",
    )

    assert "PFOS" not in result.answer
    assert result.citations
    assert result.citations[0]["event_id"] == "evt-ng-policy-core-1"


def test_evidence_answer_prefers_license_candidates_when_policy_subtype_is_license(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            _sample_runtime_event(
                event_id="evt-tax",
                country="尼日利亚",
                title="Nigeria betting VAT update",
                summary="尼日利亚博彩税务调整，涉及 VAT 和投注税务安排。",
                source_url="https://example.com/ng/tax",
                source_name="Focus Gaming News",
                article_title="Nigeria betting VAT update",
                published_at="2026-05-22T10:00:00Z",
            ),
            _sample_runtime_event(
                event_id="evt-license",
                country="尼日利亚",
                title="Nigeria license suspension notice",
                summary="尼日利亚监管机构发布牌照暂停和许可发放相关通知。",
                source_url="https://example.com/ng/license",
                source_name="Nigeria Regulator",
                article_title="Nigeria license suspension notice",
                published_at="2026-05-21T10:00:00Z",
            ),
        ],
    )

    result = execute_evidence_answer(
        query="尼日利亚最近有哪些博彩新闻",
        answer_mode="briefing",
        country_scope=["NG"],
        time_scope="recent",
        policy_subtype="license",
    )

    assert result.citations[0]["event_id"] == "evt-license"


def test_evidence_answer_prefers_market_change_article_over_older_policy_core_for_governance_market(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            _sample_runtime_event(
                event_id="evt-ng-policy-core-1",
                country="尼日利亚",
                title="Central gaming bill",
                summary="尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整；主要发布/牵头机构为 Governor of Lagos State, he established the Lagos State Lotteries Board；Tier-1 影响评级为中；关键词包括 betting, bet, gambling, lottery。",
                source_url="https://example.com/ng/gaming-bill",
                source_name="Lagos State Lotteries and Gaming Authority",
                article_title="THE CENTRAL GAMING BILL",
                published_at="2026-03-11T12:36:38Z",
            ),
            _sample_runtime_event(
                event_id="evt-ng-market-1",
                country="尼日利亚",
                title="Gift Tuadibofa on Balancing Growth and Governance",
                summary="尼日利亚博彩市场正在经历更强的增长与治理平衡调整，行业结构和监管协调成为近期关注重点。",
                source_url="https://example.com/ng/market-change",
                source_name="iGaming Afrika",
                article_title="Gift Tuadibofa on Balancing Growth and Governance: Inside Nigeria’s Evolving Gaming Landscape",
                published_at="2026-05-13T10:00:00Z",
            ),
        ],
    )

    result = execute_evidence_answer(
        query="尼日利亚博彩市场最近有什么变化？",
        answer_mode="briefing",
        focus_terms=["尼日利亚", "博彩市场", "变化"],
        country_scope=["NG"],
        time_scope="recent",
        policy_subtype="governance_market",
    )

    assert result.citations[0]["event_id"] == "evt-ng-market-1"
    assert "增长与治理" in result.answer or "行业结构" in result.answer


def test_evidence_answer_pipeline_deprioritizes_cross_country_content_mismatch(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            _sample_runtime_event(
                event_id="evt-ke-contaminated-1",
                country="肯尼亚",
                title="Somalia gambling regulations",
                summary="索马里实行全面赌博禁令，不发放任何博彩牌照，也不存在博彩监管机构或许可程序；除国家彩票外，博彩、投注站及相关经营均被禁止，线上与离岸博彩亦无合法监管框架。",
                source_url="https://example.com/so/regulations",
                source_name="iGaming Today",
                article_title="Gambling regulations in Somalia",
                published_at="2026-05-10T09:00:00Z",
            ),
            _sample_runtime_event(
                event_id="evt-ke-clean-1",
                country="肯尼亚",
                title="Kenya regulatory impact statement",
                summary="肯尼亚发布《2026年赌博管制条例》监管影响说明书，涵盖许可、运营、广告、国家彩票、外国运营商及上诉法庭等配套规则。这是拟议监管框架说明，并非已生效税收措施。",
                source_url="https://example.com/ke/ris",
                source_name="Kenya Gambling Regulatory Authority",
                article_title="REGULATORY IMPACT STATEMENT",
                published_at="2026-05-01T10:00:00Z",
            ),
        ],
    )

    result = execute_evidence_answer(
        query="肯尼亚最近监管动态反映出什么趋势",
        answer_mode="knowledge",
        country_scope=["KE"],
        time_scope="latest",
    )

    assert "索马里" not in result.answer
    assert result.citations
    assert result.citations[0]["event_id"] == "evt-ke-clean-1"


def test_evidence_answer_pipeline_prefers_policy_event_for_broad_knowledge_query(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            _sample_runtime_event(
                event_id="evt-ng-non-core-1",
                country="尼日利亚",
                title="Industrial chemical may trigger hormone-sensitive cancers",
                summary="该来源报道尼日利亚研究人员呼吁对PFOS实施更严格监管，但未披露尼日利亚政府或监管机构已发布任何博彩相关政策或正式法规变更。",
                source_url="https://example.com/ng/pfos",
                source_name="Vanguard Nigeria",
                article_title="Industrial chemical may trigger hormone-sensitive cancers",
                published_at="2026-05-10T10:05:58Z",
            ),
            _sample_runtime_event(
                event_id="evt-ng-policy-1",
                country="尼日利亚",
                title="Central gaming bill",
                summary="尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整；主要发布/牵头机构为 Lagos State Lotteries and Gaming Authority；Tier-1 影响评级为中；关键词包括 betting, bet, gambling, lottery。",
                source_url="https://example.com/ng/gaming-bill",
                source_name="Lagos State Lotteries and Gaming Authority",
                article_title="Central gaming bill",
                published_at="2026-03-10T10:05:58Z",
            ),
        ],
    )

    result = execute_evidence_answer(
        query="尼日利亚最近新闻里能提炼出什么认知",
        answer_mode="knowledge",
        country_scope=["NG"],
        time_scope="recent",
    )

    assert "PFOS" not in result.answer
    assert result.citations
    assert result.citations[0]["event_id"] == "evt-ng-policy-1"


def test_evidence_answer_pipeline_for_tanzania_regulatory_query_does_not_depend_on_demo_copy(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [_sample_runtime_event(event_id="evt-no-demo-1")],
    )

    result = execute_evidence_answer(
        query="坦桑尼亚最近有哪些监管动态",
        answer_mode="briefing",
        focus_terms=["监管", "政策"],
        country_scope=["TZ"],
    )

    assert "示例" not in result.answer
    assert result.citations
    assert result.citations[0]["event_id"] != "evt-demo-1"


def test_evidence_answer_pipeline_threads_router_hints_into_retrieval(monkeypatch):
    captured: dict[str, object] = {}

    def fake_retrieve(
        query: str,
        *,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ) -> list[dict]:
        captured["query"] = query
        captured["focus_terms"] = focus_terms
        captured["country_scope"] = country_scope
        captured["time_scope"] = time_scope
        captured["focus_id"] = focus_id
        return [
            {
                "event_id": "evt-1",
                "country": "坦桑尼亚",
                "title": "Licensing notice",
                "summary": "监管机构发布了新的牌照通知。",
                "source_url": "https://regulator.example/tz/notice",
                "source_name": "Tanzania Gaming Board",
                "article_title": "Board notice",
            }
        ]

    monkeypatch.setattr(evidence_answer, "retrieve_candidate_events", fake_retrieve)

    result = execute_evidence_answer(
        query="最近有什么动态",
        answer_mode="briefing",
        focus_terms=["坦桑尼亚", "博彩", "监管"],
        country_scope=["TZ"],
        time_scope="recent",
    )

    assert result.answer
    assert captured == {
        "query": "最近有什么动态",
        "focus_terms": ["坦桑尼亚", "博彩", "监管"],
        "country_scope": ["TZ"],
        "time_scope": "recent",
        "focus_id": None,
    }


def test_evidence_answer_pipeline_prefers_focus_term_match_in_ranking(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-b",
                "country": "坦桑尼亚",
                "title": "Generic industry update",
                "summary": "博彩行业出现了一般性动态。",
                "source_url": "https://news.example/generic",
                "source_name": "Generic News",
                "article_title": "Generic update",
            },
            {
                "event_id": "evt-a",
                "country": "坦桑尼亚",
                "title": "Licensing notice",
                "summary": "监管机构发布了新的牌照通知。",
                "source_url": "https://regulator.example/tz/license",
                "source_name": "Tanzania Gaming Board",
                "article_title": "Licensing notice",
            },
        ],
    )

    result = execute_evidence_answer(
        query="最近有什么动态",
        answer_mode="briefing",
        focus_terms=["牌照", "监管机构"],
        country_scope=["TZ"],
        time_scope="recent",
    )

    assert "牌照通知" in result.answer
    assert result.citations[0]["event_id"] == "evt-a"


def test_evidence_answer_pipeline_prefers_recent_event_when_time_scope_is_recent(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-old",
                "country": "坦桑尼亚",
                "title": "Older notice",
                "summary": "较早前发布的监管说明。",
                "source_url": "https://regulator.example/tz/older",
                "source_name": "Tanzania Gaming Board",
                "article_title": "Older notice",
                "published_at": "2026-05-01T08:00:00Z",
            },
            {
                "event_id": "evt-new",
                "country": "坦桑尼亚",
                "title": "Latest notice",
                "summary": "最新发布的监管更新。",
                "source_url": "https://regulator.example/tz/latest",
                "source_name": "Tanzania Gaming Board",
                "article_title": "Latest notice",
                "published_at": "2026-05-15T09:30:00Z",
            },
        ],
    )

    result = execute_evidence_answer(
        query="最近有什么动态",
        answer_mode="briefing",
        focus_terms=["监管更新"],
        country_scope=["TZ"],
        time_scope="recent",
    )

    assert "最新发布的监管更新" in result.answer
    assert result.citations[0]["event_id"] == "evt-new"


def test_evidence_answer_pipeline_prefers_more_recent_market_intelligence_for_generic_recent_news_queries(
    monkeypatch,
):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-old-policy-core",
                "country": "尼日利亚",
                "title": "THE CENTRAL GAMING BILL",
                "summary": "尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整。",
                "source_url": "https://example.com/ng/central-gaming-bill",
                "source_name": "Lagos State Lotteries and Gaming Authority",
                "article_title": "THE CENTRAL GAMING BILL",
                "published_at": "2026-01-26T10:40:56Z",
            },
            {
                "event_id": "evt-new-market-intel",
                "country": "尼日利亚",
                "title": "Gift Tuadibofa on Balancing Growth and Governance: Inside Nigeria’s Evolving Gaming Landscape",
                "summary": "这是一篇关于尼日利亚博彩行业增长、治理平衡与市场演进的最新洞察。",
                "source_url": "https://example.com/ng/evolving-gaming-landscape",
                "source_name": "iGaming Afrika Nigeria Gambling News",
                "article_title": "Gift Tuadibofa on Balancing Growth and Governance: Inside Nigeria’s Evolving Gaming Landscape",
                "published_at": "2026-05-13T14:01:00Z",
            },
        ],
    )

    result = execute_evidence_answer(
        query="尼日利亚最近有什么新闻",
        answer_mode="briefing",
        focus_terms=["尼日利亚", "最近新闻"],
        country_scope=["NG"],
        time_scope="recent",
    )

    assert "增长、治理平衡与市场演进" in result.answer
    assert result.citations[0]["event_id"] == "evt-new-market-intel"


def test_evidence_answer_pipeline_treats_punctuated_gambling_recent_news_as_generic(
    monkeypatch,
):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-old-policy-core",
                "country": "尼日利亚",
                "title": "THE CENTRAL GAMING BILL",
                "summary": "尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整。",
                "source_url": "https://example.com/ng/central-gaming-bill",
                "source_name": "Lagos State Lotteries and Gaming Authority",
                "article_title": "THE CENTRAL GAMING BILL",
                "published_at": "2026-01-26T10:40:56Z",
            },
            {
                "event_id": "evt-new-market-intel",
                "country": "尼日利亚",
                "title": "Gift Tuadibofa on Balancing Growth and Governance: Inside Nigeria’s Evolving Gaming Landscape",
                "summary": "这是一篇关于尼日利亚博彩行业增长、治理平衡与市场演进的最新洞察。",
                "source_url": "https://example.com/ng/evolving-gaming-landscape",
                "source_name": "iGaming Afrika Nigeria Gambling News",
                "article_title": "Gift Tuadibofa on Balancing Growth and Governance: Inside Nigeria’s Evolving Gaming Landscape",
                "published_at": "2026-05-13T14:01:00Z",
            },
        ],
    )

    result = execute_evidence_answer(
        query="尼日利亚最近有什么博彩新闻？",
        answer_mode="briefing",
        focus_terms=["尼日利亚"],
        country_scope=["NG"],
        time_scope="recent",
    )

    assert "增长、治理平衡与市场演进" in result.answer
    assert result.citations[0]["event_id"] == "evt-new-market-intel"


def test_evidence_answer_pipeline_briefing_sanitizes_runtime_recent_page_chrome_summary(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "runtime-article:evt-ng-1",
                "country": "尼日利亚",
                "title": "Gift Tuadibofa on Balancing Growth and Governance: Inside Nigeria’s Evolving Gaming Landscape",
                "summary": "Home/iGaming AFRIKA Magazine/Gift Tuadibofa on Balancing Growth and Governance: Inside Nigeria’s Evolving Gaming Landscape iGaming AFRIKA Magazine Interviews News Nigeria Send an email Facebook Twitter LinkedIn WhatsApp Telegram Share via Email",
                "source_url": "https://example.com/ng/evolving-gaming-landscape",
                "source_name": "iGaming Afrika Nigeria Gambling News",
                "article_title": "Gift Tuadibofa on Balancing Growth and Governance: Inside Nigeria’s Evolving Gaming Landscape",
                "published_at": "2026-05-13T14:01:00Z",
            },
        ],
    )

    result = execute_evidence_answer(
        query="尼日利亚最近有什么新闻",
        answer_mode="briefing",
        focus_terms=["尼日利亚", "最近新闻"],
        country_scope=["NG"],
        time_scope="recent",
    )

    assert "Home/" not in result.answer
    assert "Send an email" not in result.answer
    assert "Gift Tuadibofa on Balancing Growth and Governance" in result.answer


def test_evidence_answer_pipeline_briefing_respects_runtime_article_focus_id(monkeypatch):
    focused = {
        "event_id": "runtime-article:evt-ng-1",
        "country": "尼日利亚",
        "title": "Gift Tuadibofa on Balancing Growth and Governance: Inside Nigeria’s Evolving Gaming Landscape",
        "summary": "这是一篇关于尼日利亚博彩行业增长、治理平衡与市场演进的最新洞察。",
        "source_url": "https://example.com/ng/evolving-gaming-landscape",
        "source_name": "iGaming Afrika Nigeria Gambling News",
        "article_title": "Gift Tuadibofa on Balancing Growth and Governance: Inside Nigeria’s Evolving Gaming Landscape",
        "published_at": "2026-05-13T14:01:00Z",
    }
    competing = {
        "event_id": "evt-old-policy-core",
        "country": "尼日利亚",
        "title": "THE CENTRAL GAMING BILL",
        "summary": "尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整。",
        "source_url": "https://example.com/ng/central-gaming-bill",
        "source_name": "Lagos State Lotteries and Gaming Authority",
        "article_title": "THE CENTRAL GAMING BILL",
        "published_at": "2026-01-26T10:40:56Z",
    }

    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **kwargs: [focused] if kwargs.get("focus_id") == "runtime-article:evt-ng-1" else [competing, focused],
    )

    result = execute_evidence_answer(
        query="总结一下",
        answer_mode="briefing",
        focus_terms=["尼日利亚"],
        country_scope=["NG"],
        time_scope="recent",
        focus_id="runtime-article:evt-ng-1",
    )

    assert "增长、治理平衡与市场演进" in result.answer
    assert result.citations[0]["event_id"] == "runtime-article:evt-ng-1"


def test_evidence_answer_pipeline_keeps_latest_record_after_bridge_dedup(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-old",
                "country": "尼日利亚",
                "title": "Older record",
                "summary": "较早旧记录。",
                "source_url": "https://example.com/ng/latest",
                "source_name": "Nigeria Gaming Authority",
                "article_title": "Older record",
                "published_at": "2026-05-01T08:00:00Z",
            },
            {
                "event_id": "evt-new",
                "country": "尼日利亚",
                "title": "Latest record",
                "summary": "最新记录。",
                "source_url": "https://example.com/ng/latest/",
                "source_name": "Nigeria Gaming Authority",
                "article_title": "Latest record",
                "published_at": "2026-05-15T08:00:00Z",
            },
        ],
    )

    result = execute_evidence_answer(
        "尼日利亚最近有什么新闻",
        answer_mode="briefing",
        focus_terms=["尼日利亚", "最近新闻"],
        country_scope=["NG"],
        time_scope="latest",
    )

    assert "最新记录" in result.answer
    assert result.citations[0]["event_id"] == "evt-new"


def test_evidence_answer_pipeline_deduplicates_duplicate_source_urls_before_knowledge_selection(monkeypatch):
    captured: dict[str, list[str]] = {}

    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-dup-old",
                "country": "坦桑尼亚",
                "title": "Older notice",
                "summary": "较早前发布的监管说明。",
                "source_url": "https://regulator.example/tz/latest",
                "source_name": "Tanzania Gaming Board",
                "article_title": "Older notice",
                "published_at": "2026-05-01T08:00:00Z",
            },
            {
                "event_id": "evt-dup-new",
                "country": "坦桑尼亚",
                "title": "Latest notice",
                "summary": "最新发布的监管更新。",
                "source_url": "https://regulator.example/tz/latest/",
                "source_name": "Tanzania Gaming Board",
                "article_title": "Latest notice",
                "published_at": "2026-05-15T09:30:00Z",
            },
            {
                "event_id": "evt-unique",
                "country": "坦桑尼亚",
                "title": "Unique notice",
                "summary": "另一条独立监管更新。",
                "source_url": "https://regulator.example/tz/unique",
                "source_name": "Tanzania Gaming Board",
                "article_title": "Unique notice",
                "published_at": "2026-05-10T09:30:00Z",
            },
        ],
    )
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_knowledge",
        lambda _query, *, source_event_ids: _capture_source_event_ids(captured, source_event_ids),
    )

    result = execute_evidence_answer(
        query="坦桑尼亚最近有哪些博彩动态",
        answer_mode="knowledge",
        focus_terms=["监管更新"],
        country_scope=["TZ"],
        time_scope="recent",
    )

    assert captured["source_event_ids"] == ["evt-dup-new", "evt-unique"]
    assert result.answer.startswith("基于当前事件证据")


def _capture_source_event_ids(captured: dict[str, list[str]], source_event_ids: list[str]) -> list[dict]:
    captured["source_event_ids"] = source_event_ids
    return []


def test_evidence_answer_pipeline_uses_focus_id_to_anchor_followup_event(monkeypatch):
    captured: dict[str, object] = {}

    def fake_retrieve(
        query: str,
        *,
        focus_terms: list[str] | None = None,
        country_scope: list[str] | None = None,
        time_scope: str | None = None,
        focus_id: str | None = None,
    ) -> list[dict]:
        captured["query"] = query
        captured["focus_terms"] = focus_terms
        captured["country_scope"] = country_scope
        captured["time_scope"] = time_scope
        captured["focus_id"] = focus_id
        return [
            {
                "event_id": "evt-other-1",
                "country": "乌干达",
                "title": "Other event title",
                "summary": "乌干达另一条事件。",
                "source_url": "https://example.com/ug/other",
                "source_name": "Uganda Other Source",
                "article_title": "Other event",
                "published_at": "2026-05-16T09:30:00Z",
            },
            {
                "event_id": "evt-focus-1",
                "country": "乌干达",
                "title": "Focused event title",
                "summary": "乌干达监管机构发布了重点事件。",
                "source_url": "https://example.com/ug/focus",
                "source_name": "Uganda Focus Source",
                "article_title": "Focused event",
                "published_at": "2026-05-15T09:30:00Z",
            },
        ]

    monkeypatch.setattr(evidence_answer, "retrieve_candidate_events", fake_retrieve)

    result = execute_evidence_answer(
        query="再说核心事实",
        answer_mode="factual",
        focus_terms=["乌干达"],
        country_scope=["UG"],
        time_scope="recent",
        focus_id="evt-focus-1",
    )

    assert captured == {
        "query": "再说核心事实",
        "focus_terms": ["乌干达"],
        "country_scope": ["UG"],
        "time_scope": "recent",
        "focus_id": "evt-focus-1",
    }
    assert result.answer == "核心事实是：乌干达监管机构发布了重点事件。"
    assert result.citations[0]["event_id"] == "evt-focus-1"


def test_evidence_answer_pipeline_answers_actor_followup_with_source_name(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-focus-actor-1",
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

    result = execute_evidence_answer(
        query="这条是谁发的",
        answer_mode="factual",
        focus_terms=["坦桑尼亚"],
        country_scope=["TZ"],
        time_scope="recent",
        focus_id="evt-focus-actor-1",
    )

    assert result.answer == "这条来自：Gaming Board of Tanzania"
    assert result.citations[0]["event_id"] == "evt-focus-actor-1"


def test_evidence_answer_pipeline_answers_actor_followup_variant_with_source_name(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-focus-actor-2",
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

    result = execute_evidence_answer(
        query="这条是哪个机构发布的",
        answer_mode="factual",
        focus_terms=["尼日利亚"],
        country_scope=["NG"],
        time_scope="recent",
        focus_id="evt-focus-actor-2",
    )

    assert result.answer == "这条来自：National Assembly"
    assert result.citations[0]["event_id"] == "evt-focus-actor-2"


def test_evidence_answer_pipeline_answers_classification_followup(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-focus-classification-1",
                "country": "坦桑尼亚",
                "title": "GBT | Suspension on Issuance of New Slot Machine/Route Operation Licenses",
                "summary": "坦桑尼亚 博彩政策事件：综合 1 个来源判断，此事件属于牌照调整；主要发布/牵头机构为 The Gaming Board；Tier-1 影响评级为严重；关键词包括 gaming, regulatory, license, suspension。",
                "source_url": "https://www.gamingboard.go.tz/announcements/suspension-on-issuance-of-new-slot-machine-route-operation-licences",
                "source_name": "Gaming Board of Tanzania",
                "article_title": "GBT | Suspension on Issuance of New Slot Machine/Route Operation Licenses",
                "published_at": "2026-04-10T00:00:00Z",
            }
        ],
    )

    result = execute_evidence_answer(
        query="这条动态和税务有关还是牌照有关",
        answer_mode="factual",
        focus_terms=["坦桑尼亚"],
        country_scope=["TZ"],
        time_scope="recent",
        focus_id="evt-focus-classification-1",
    )

    assert result.answer == "这条动态属于牌照类调整，不是税务调整。"
    assert result.citations[0]["event_id"] == "evt-focus-classification-1"


def test_evidence_answer_pipeline_classifies_advertising_followup_as_neither_tax_nor_license(
    monkeypatch,
):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-focus-classification-ad-1",
                "country": "尼日利亚",
                "title": "ARCON, state gaming regulators sign MoU to unify gaming advertising regulation effective April - Business News Nigeria",
                "summary": "尼日利亚ARCON与各州博彩监管机构签署谅解备忘录，拟自4月起统一博彩广告监管，意味着广告审批与合规要求可能趋于一致。",
                "source_url": "https://example.com/ng/arcon-gaming-advertising-mou",
                "source_name": "BusinessDay Nigeria",
                "article_title": "ARCON, state gaming regulators sign MoU to unify gaming advertising regulation effective April - Business News Nigeria",
                "published_at": "2026-03-11T12:36:38Z",
            }
        ],
    )

    result = execute_evidence_answer(
        query="这条和税务有关还是牌照有关",
        answer_mode="factual",
        focus_terms=["尼日利亚", "博彩新闻"],
        country_scope=["NG"],
        time_scope="recent",
        focus_id="evt-focus-classification-ad-1",
    )

    assert result.answer == "这条动态主要属于广告/营销合规监管，不是税务调整，也不是牌照调整。"
    assert result.citations[0]["event_id"] == "evt-focus-classification-ad-1"


def test_evidence_answer_pipeline_classifies_multi_option_followup_with_advertising(
    monkeypatch,
):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-focus-classification-ad-options-1",
                "country": "尼日利亚",
                "title": "ARCON, state gaming regulators sign MoU to unify gaming advertising regulation effective April - Business News Nigeria",
                "summary": "尼日利亚ARCON与各州博彩监管机构签署谅解备忘录，拟自4月起统一博彩广告监管，意味着广告审批与合规要求可能趋于一致。",
                "source_url": "https://example.com/ng/arcon-gaming-advertising-mou",
                "source_name": "BusinessDay Nigeria",
                "article_title": "ARCON, state gaming regulators sign MoU to unify gaming advertising regulation effective April - Business News Nigeria",
                "published_at": "2026-03-11T12:36:38Z",
            }
        ],
    )

    result = execute_evidence_answer(
        query="这条和税务、牌照、广告、执法哪个更相关？",
        answer_mode="factual",
        focus_terms=["尼日利亚", "博彩新闻"],
        country_scope=["NG"],
        time_scope="recent",
        focus_id="evt-focus-classification-ad-options-1",
    )

    assert result.answer == "这条动态主要属于广告/营销合规监管，不是税务调整，也不是牌照调整。"
    assert result.citations[0]["event_id"] == "evt-focus-classification-ad-options-1"


def test_evidence_answer_pipeline_classifies_compliance_risk_followup_without_options(
    monkeypatch,
):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-focus-classification-risk-1",
                "country": "尼日利亚",
                "title": "ARCON, state gaming regulators sign MoU to unify gaming advertising regulation effective April - Business News Nigeria",
                "summary": "尼日利亚ARCON与各州博彩监管机构签署谅解备忘录，拟自4月起统一博彩广告监管，意味着广告审批与合规要求可能趋于一致。",
                "source_url": "https://example.com/ng/arcon-gaming-advertising-mou",
                "source_name": "BusinessDay Nigeria",
                "article_title": "ARCON, state gaming regulators sign MoU to unify gaming advertising regulation effective April - Business News Nigeria",
                "published_at": "2026-03-11T12:36:38Z",
            }
        ],
    )

    result = execute_evidence_answer(
        query="这条主要算哪类合规风险？",
        answer_mode="factual",
        focus_terms=["尼日利亚", "博彩新闻"],
        country_scope=["NG"],
        time_scope="recent",
        focus_id="evt-focus-classification-risk-1",
    )

    assert result.answer == "这条动态主要属于广告/营销合规监管，不是税务调整，也不是牌照调整。"
    assert result.citations[0]["event_id"] == "evt-focus-classification-risk-1"


def test_evidence_answer_pipeline_classifies_advertising_vs_enforcement_followup(
    monkeypatch,
):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-focus-classification-ad-enforcement-1",
                "country": "尼日利亚",
                "title": "ARCON, state gaming regulators sign MoU to unify gaming advertising regulation effective April - Business News Nigeria",
                "summary": "尼日利亚ARCON与各州博彩监管机构签署谅解备忘录，拟自4月起统一博彩广告监管，意味着广告审批与合规要求可能趋于一致。",
                "source_url": "https://example.com/ng/arcon-gaming-advertising-mou",
                "source_name": "BusinessDay Nigeria",
                "article_title": "ARCON, state gaming regulators sign MoU to unify gaming advertising regulation effective April - Business News Nigeria",
                "published_at": "2026-03-11T12:36:38Z",
            }
        ],
    )

    result = execute_evidence_answer(
        query="这属于广告监管还是执法处罚？",
        answer_mode="factual",
        focus_terms=["尼日利亚", "博彩新闻"],
        country_scope=["NG"],
        time_scope="recent",
        focus_id="evt-focus-classification-ad-enforcement-1",
    )

    assert result.answer == "这条动态主要属于广告/营销合规监管，不是执法处罚。"
    assert result.citations[0]["event_id"] == "evt-focus-classification-ad-enforcement-1"


def test_evidence_answer_pipeline_classifies_market_intelligence_vs_regulatory_action(
    monkeypatch,
):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-focus-classification-market-intel-1",
                "country": "尼日利亚",
                "title": "What Nigerians actually search for before picking an operator",
                "summary": "Blask 数据显示，尼日利亚用户在选择博彩运营商前的搜索需求以品牌和垂直品类兴趣为主，反映市场成熟度和用户偏好。",
                "source_url": "https://example.com/ng/search-demand-before-operator",
                "source_name": "iGaming Afrika",
                "article_title": "What Nigerians actually search for before picking an operator",
                "published_at": "2026-05-20T10:00:00Z",
            }
        ],
    )

    result = execute_evidence_answer(
        query="它更偏市场情报还是监管动作？",
        answer_mode="factual",
        focus_terms=["尼日利亚", "博彩新闻"],
        country_scope=["NG"],
        time_scope="recent",
        focus_id="evt-focus-classification-market-intel-1",
    )

    assert result.answer == "这条动态更偏市场情报/行业观察，不是明确的监管动作。"
    assert result.citations[0]["event_id"] == "evt-focus-classification-market-intel-1"


def test_evidence_answer_pipeline_classifies_governance_followup_as_neither_tax_nor_license(
    monkeypatch,
):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-focus-classification-governance-1",
                "country": "尼日利亚",
                "title": "Gift Tuadibofa on Balancing Growth and Governance: Inside Nigeria’s Evolving Gaming Landscape",
                "summary": "尼日利亚博彩业正在发展，并在增长与治理之间寻求平衡。",
                "source_url": "https://example.com/ng/growth-governance",
                "source_name": "iGaming Afrika Nigeria Gambling News",
                "article_title": "Gift Tuadibofa on Balancing Growth and Governance: Inside Nigeria’s Evolving Gaming Landscape",
                "published_at": "2026-05-13T00:00:00Z",
            }
        ],
    )

    result = execute_evidence_answer(
        query="这条和税务有关还是牌照有关",
        answer_mode="factual",
        focus_terms=["尼日利亚", "博彩新闻"],
        country_scope=["NG"],
        time_scope="recent",
        focus_id="evt-focus-classification-governance-1",
    )

    assert result.answer == "这条动态不属于税务调整，也不属于牌照调整；更接近行业治理/市场发展动态。"
    assert result.citations[0]["event_id"] == "evt-focus-classification-governance-1"


def test_evidence_answer_pipeline_answers_operator_impact_followup(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-focus-impact-1",
                "country": "坦桑尼亚",
                "title": "GBT | Suspension on Issuance of New Slot Machine/Route Operation Licenses",
                "summary": "坦桑尼亚博彩委员会宣布，自2026年4月10日起，因监管挑战并为完成电子监控系统建设，暂时暂停向新申请人发放老虎机/路线经营牌照。",
                "source_url": "https://www.gamingboard.go.tz/announcements/suspension-on-issuance-of-new-slot-machine-route-operation-licences",
                "source_name": "Gaming Board of Tanzania",
                "article_title": "GBT | Suspension on Issuance of New Slot Machine/Route Operation Licenses",
                "published_at": "2026-04-10T00:00:00Z",
            }
        ],
    )

    result = execute_evidence_answer(
        query="对运营商最直接的影响是什么",
        answer_mode="knowledge",
        focus_terms=["坦桑尼亚"],
        country_scope=["TZ"],
        time_scope="recent",
        focus_id="evt-focus-impact-1",
    )

    assert "新申请人短期内无法获得新的老虎机/路线经营牌照" in result.answer
    assert result.citations[0]["event_id"] == "evt-focus-impact-1"


def test_evidence_answer_pipeline_is_cautious_for_low_signal_operator_impact_followup(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-focus-low-signal-impact-1",
                "country": "尼日利亚",
                "title": "Registration Portal Opens for Enugu Gaming Conference 2026",
                "summary": "Enugu Gaming Conference 2026 开放报名，内容主要涉及行业交流、会议安排和市场参与者沟通。",
                "source_url": "https://example.com/ng/enugu-gaming-conference",
                "source_name": "iGaming Afrika",
                "article_title": "Registration Portal Opens for Enugu Gaming Conference 2026",
                "published_at": "2026-05-20T00:00:00Z",
            }
        ],
    )

    result = execute_evidence_answer(
        query="对运营商最直接的影响是什么",
        answer_mode="knowledge",
        focus_terms=["尼日利亚", "博彩新闻"],
        country_scope=["NG"],
        time_scope="recent",
        focus_id="evt-focus-low-signal-impact-1",
    )

    assert "当前证据不能确认" in result.answer
    assert "博彩监管出现了新的政策动向" not in result.answer
    assert result.citations[0]["event_id"] == "evt-focus-low-signal-impact-1"


def test_evidence_answer_pipeline_answers_market_entry_followup(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-focus-market-entry-1",
                "country": "坦桑尼亚",
                "title": "GBT | Suspension on Issuance of New Slot Machine/Route Operation Licenses",
                "summary": "坦桑尼亚博彩委员会宣布，自2026年4月10日起，因监管挑战并为完成电子监控系统建设，暂时暂停向新申请人发放老虎机/路线经营牌照。",
                "source_url": "https://www.gamingboard.go.tz/announcements/suspension-on-issuance-of-new-slot-machine-route-operation-licences",
                "source_name": "Gaming Board of Tanzania",
                "article_title": "GBT | Suspension on Issuance of New Slot Machine/Route Operation Licenses",
                "published_at": "2026-04-10T00:00:00Z",
            }
        ],
    )

    result = execute_evidence_answer(
        query="如果我是准备进入当地市场的人，要关注什么",
        answer_mode="knowledge",
        focus_terms=["坦桑尼亚"],
        country_scope=["TZ"],
        time_scope="recent",
        focus_id="evt-focus-market-entry-1",
    )

    assert "牌照暂停是否解除" in result.answer
    assert "新的准入时间表" in result.answer
    assert result.citations[0]["event_id"] == "evt-focus-market-entry-1"


def test_evidence_answer_pipeline_answers_time_followup_with_short_date_fact(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-focus-time-1",
                "country": "坦桑尼亚",
                "title": "GBT | Suspension on Issuance of New Slot Machine/Route Operation Licenses",
                "summary": "坦桑尼亚博彩委员会宣布，自2026年4月10日起，因监管挑战并为完成电子监控系统建设，暂时暂停向新申请人发放老虎机/路线经营牌照。",
                "source_url": "https://www.gamingboard.go.tz/announcements/suspension-on-issuance-of-new-slot-machine-route-operation-licences",
                "source_name": "Gaming Board of Tanzania",
                "article_title": "GBT | Suspension on Issuance of New Slot Machine/Route Operation Licenses",
                "published_at": "2026-04-10T00:00:00Z",
            }
        ],
    )

    result = execute_evidence_answer(
        query="这条动态的时间点是什么",
        answer_mode="factual",
        focus_terms=["坦桑尼亚"],
        country_scope=["TZ"],
        time_scope="recent",
        focus_id="evt-focus-time-1",
    )

    assert result.answer == "这条动态的时间点是：2026年4月10日。"
    assert result.citations[0]["event_id"] == "evt-focus-time-1"


def test_evidence_answer_pipeline_prefers_raw_fact_record_over_analysis_summary_for_same_url(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-analysis-1",
                "country": "坦桑尼亚",
                "title": "GBT | Suspension on Issuance of New Slot Machine/Route Operation Licenses",
                "summary": "坦桑尼亚 博彩政策事件：综合 1 个来源判断，此事件属于牌照调整；主要发布/牵头机构为 The Gaming Board；Tier-1 影响评级为严重；关键词包括 gaming, regulatory, license, suspension。",
                "source_url": "https://www.gamingboard.go.tz/announcements/suspension-on-issuance-of-new-slot-machine-route-operation-licences",
                "source_name": "Gaming Board of Tanzania",
                "article_title": "GBT | Suspension on Issuance of New Slot Machine/Route Operation Licenses",
                "published_at": "2026-04-10T00:00:00Z",
            },
            {
                "event_id": "evt-raw-1",
                "country": "坦桑尼亚",
                "title": "GBT | Suspension on Issuance of New Slot Machine/Route Operation Licenses",
                "summary": "坦桑尼亚博彩委员会宣布，自2026年4月10日起，因监管挑战并为完成电子监控系统建设，暂时暂停向新申请人发放老虎机/路线经营牌照。",
                "source_url": "https://www.gamingboard.go.tz/announcements/suspension-on-issuance-of-new-slot-machine-route-operation-licences",
                "source_name": "Gaming Board of Tanzania",
                "article_title": "GBT | Suspension on Issuance of New Slot Machine/Route Operation Licenses",
                "published_at": "2026-04-10T00:00:00Z",
            },
        ],
    )

    result = execute_evidence_answer(
        query="对运营商最直接的影响是什么",
        answer_mode="knowledge",
        focus_terms=["坦桑尼亚"],
        country_scope=["TZ"],
        time_scope="recent",
    )

    assert "新申请人短期内无法获得新的老虎机/路线经营牌照" in result.answer
    assert result.citations[0]["event_id"] == "evt-raw-1"


def test_evidence_answer_pipeline_synthesizes_cross_country_management_comparison(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-ng-ad-1",
                "country": "尼日利亚",
                "title": "ARCON and state gaming regulators sign MoU",
                "summary": "尼日利亚ARCON与各州博彩监管机构签署谅解备忘录，拟统一博彩广告监管。",
                "source_url": "https://example.com/ng/arcon-mou",
                "source_name": "BusinessDay Nigeria",
                "article_title": "ARCON, state gaming regulators sign MoU",
                "published_at": "2026-04-11T12:00:00Z",
            },
            {
                "event_id": "evt-ke-license-1",
                "country": "肯尼亚",
                "title": "BCLB license renewal directive",
                "summary": "肯尼亚博彩监管机构发布牌照续期和合规材料要求。",
                "source_url": "https://example.com/ke/license",
                "source_name": "Betting Control and Licensing Board",
                "article_title": "BCLB license renewal directive",
                "published_at": "2026-04-10T12:00:00Z",
            },
            {
                "event_id": "evt-tz-license-1",
                "country": "坦桑尼亚",
                "title": "GBT | Suspension on Issuance of New Slot Machine Licenses",
                "summary": "坦桑尼亚博彩委员会宣布暂时暂停向新申请人发放老虎机/路线经营牌照。",
                "source_url": "https://example.com/tz/slot-license",
                "source_name": "Gaming Board of Tanzania",
                "article_title": "GBT | Suspension on Issuance of New Slot Machine Licenses",
                "published_at": "2026-04-12T12:00:00Z",
            },
        ],
    )

    result = execute_evidence_answer(
        query="尼日利亚、肯尼亚、坦桑尼亚最近哪个国家更值得管理层盯？",
        answer_mode="knowledge",
        focus_terms=["尼日利亚", "肯尼亚", "坦桑尼亚"],
        country_scope=["NG", "KE", "TZ"],
        time_scope="recent",
    )

    assert result.trace["presentation_mode"] == "country_compare"
    assert "管理层优先关注" in result.answer
    assert "尼日利亚" in result.answer
    assert "肯尼亚" in result.answer
    assert "坦桑尼亚" in result.answer
    assert "排序依据" in result.answer
    assert [citation["event_id"] for citation in result.citations] == [
        "evt-tz-license-1",
        "evt-ng-ad-1",
        "evt-ke-license-1",
    ]
