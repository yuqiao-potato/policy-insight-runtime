from policy_runtime.contracts.runtime import RuntimeResult
from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.runtime.presentation.qa_card import build_qa_card_payload


def test_build_qa_card_payload_maps_briefing_answer_into_private_card_body():
    result = RuntimeResult(
        answer="当前最值得关注的是：坦桑尼亚监管正在同步收紧税务和牌照管理。",
        citations=[
            {
                "event_id": "evt-1",
                "source_url": "https://example.com/tz/notice",
                "source_name": "Tanzania Gaming Board",
                "article_title": "Licensing notice",
            }
        ],
        trace={
            "answer_mode": "briefing",
            "country_scope": ["TZ"],
            "time_scope": "recent",
        },
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["header"]["title"]["content"] == "QA问答"
    assert card["config"]["enable_forward"] is False
    assert card["elements"][0] == {
        "tag": "markdown",
        "content": "`Briefing` `坦桑尼亚` `最近`",
    }
    assert card["elements"][1] == {
        "tag": "markdown",
        "content": "**一句结论**\n当前最值得关注的是：坦桑尼亚监管正在同步收紧税务和牌照管理。",
    }
    assert card["elements"][2] == {
        "tag": "markdown",
        "content": "**关键信号**\n当前可直接核验的信号是：Licensing notice。",
    }
    assert card["elements"][3] == {
        "tag": "markdown",
        "content": "**为什么重要**\n这条动态已经进入值得持续跟踪的范围。",
    }
    assert card["elements"][4] == {
        "tag": "markdown",
        "content": "**来源**\n- [Licensing notice](https://example.com/tz/notice)",
    }


def test_build_qa_card_payload_adds_test_trace_footer_only_in_test_mode():
    result = RuntimeResult(
        answer="尼日利亚广告监管出现统一化信号。",
        citations=[],
        trace={
            "trace_id": "trace-qa-1",
            "message_id": "om_qa_1",
            "decision_type": "evidence_answer",
            "answer_mode": "briefing",
            "resolved_domain": "policy_event",
            "duplicate": False,
        },
    )

    normal_card = build_qa_card_payload(
        result,
        channel_type="group",
        settings=RuntimeSettings(runtime_test_mode=False),
    )
    test_card = build_qa_card_payload(
        result,
        channel_type="group",
        settings=RuntimeSettings(runtime_test_mode=True),
    )

    assert not any("trace: trace-qa-1" in element["content"] for element in normal_card["elements"])
    assert test_card["elements"][-1] == {
        "tag": "markdown",
        "content": "trace: trace-qa-1 | msg: om_qa_1 | route: evidence_answer | mode: briefing | duplicate=false",
    }


def test_build_qa_card_payload_uses_effective_mode_and_sanitizes_product_text():
    result = RuntimeResult(
        answer="PotatoPotato\n当前支持查询监管机构。",
        citations=[],
        trace={
            "trace_id": "trace-inv-1",
            "message_id": "om_inv_1",
            "decision_type": "inventory_qa",
            "answer_mode": None,
            "presentation_mode": "inventory",
            "resolved_domain": "inventory",
        },
    )

    card = build_qa_card_payload(
        result,
        channel_type="group",
        settings=RuntimeSettings(runtime_test_mode=True),
    )

    assert not any("Potato" in element["content"] for element in card["elements"])
    assert card["elements"][-1] == {
        "tag": "markdown",
        "content": "trace: trace-inv-1 | msg: om_inv_1 | route: inventory_qa | mode: inventory | duplicate=false",
    }


def test_build_qa_card_payload_renders_briefing_signal_and_why_it_matters_blocks():
    result = RuntimeResult(
        answer=(
            "围绕 坦桑尼亚，当前最值得关注的是：监管机构正在同步收紧税务和牌照管理；"
            "主要发布/牵头机构为 Tanzania Gaming Board；Tier-1 影响评级为中。"
        ),
        citations=[
            {
                "source_url": "https://example.com/tz/notice",
                "source_name": "Tanzania Gaming Board",
                "article_title": "Licensing notice",
            }
        ],
        trace={"presentation_mode": "briefing", "country_scope": ["TZ"], "time_scope": "recent"},
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert any("**关键信号**" in element["content"] for element in card["elements"])
    assert any("**为什么重要**" in element["content"] for element in card["elements"])


def test_build_qa_card_payload_does_not_repeat_signal_as_why_it_matters_for_two_clause_briefing():
    result = RuntimeResult(
        answer=(
            "围绕 坦桑尼亚，当前最值得关注的是：监管机构正在同步收紧税务和牌照管理；"
            "主要发布/牵头机构为 Tanzania Gaming Board。"
        ),
        citations=[],
        trace={"presentation_mode": "briefing", "country_scope": ["TZ"], "time_scope": "recent"},
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][2] == {
        "tag": "markdown",
        "content": "**关键信号**\n主要发布/牵头机构为 Tanzania Gaming Board。",
    }
    assert card["elements"][3] == {
        "tag": "markdown",
        "content": "**为什么重要**\n这条动态已经进入值得持续跟踪的范围。",
    }
def test_build_qa_card_payload_prefixes_knowledge_answer_when_missing_standard_opening():
    result = RuntimeResult(
        answer="这更像是一次监管讨论信号，而不是已经生效的新规。",
        citations=[],
        trace={
            "answer_mode": "knowledge",
            "country_scope": ["NG"],
            "time_scope": "recent",
        },
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][1] == {
        "tag": "markdown",
        "content": (
            "**一句结论**\n"
            "基于当前事件证据，可初步判断：这更像是一次监管讨论信号，而不是已经生效的新规。"
        ),
    }


def test_build_qa_card_payload_renders_knowledge_basis_and_uncertainty_blocks():
    result = RuntimeResult(
        answer="基于当前事件证据，可初步判断：坦桑尼亚短期内会继续强化税收与牌照并行监管，但正式规则边界仍需等待后续公告确认。",
        citations=[
            {
                "source_url": "https://example.com/tz/notice",
                "source_name": "Tanzania Gaming Board",
                "article_title": "Licensing notice",
            }
        ],
        trace={"presentation_mode": "knowledge", "country_scope": ["TZ"], "time_scope": "recent"},
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert any("**判断依据**" in element["content"] for element in card["elements"])
    assert any("**当前不确定性**" in element["content"] for element in card["elements"])


def test_build_qa_card_payload_separates_knowledge_basis_from_uncertainty_tail():
    result = RuntimeResult(
        answer=(
            "基于当前事件证据，可初步判断：坦桑尼亚短期内会继续强化税收与牌照并行监管；"
            "当前最直接的依据是：Licensing notice，但正式规则边界仍需等待后续公告确认。"
        ),
        citations=[],
        trace={"presentation_mode": "knowledge", "country_scope": ["TZ"], "time_scope": "recent"},
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][2] == {
        "tag": "markdown",
        "content": "**判断依据**\nLicensing notice。",
    }
    assert card["elements"][3] == {
        "tag": "markdown",
        "content": "**当前不确定性**\n但正式规则边界仍需等待后续公告确认。",
    }
def test_build_qa_card_payload_renders_no_evidence_knowledge_as_gap_card():
    result = RuntimeResult(
        answer="当前缺少可直接用于知识归纳的真实事件证据，请换一个更具体的国家、机构或时间范围再试。",
        citations=[],
        trace={
            "answer_mode": "knowledge",
            "country_scope": ["KE"],
            "time_scope": "recent",
        },
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][0] == {
        "tag": "markdown",
        "content": "`Knowledge` `肯尼亚` `最近`",
    }
    assert card["elements"][1] == {
        "tag": "markdown",
        "content": "**当前结论**\n当前还不能稳定产出知识结论。",
    }
    assert card["elements"][2] == {
        "tag": "markdown",
        "content": (
            "**原因说明**\n"
            "当前缺少可直接用于知识归纳的真实事件证据，请换一个更具体的国家、机构或时间范围再试。"
        ),
    }


def test_build_qa_card_payload_uses_fact_support_block_for_thin_factual_summary():
    result = RuntimeResult(
        answer="核心事实是：尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整",
        citations=[
            {
                "source_url": "https://example.com/ng/bill",
                "source_name": "Lagos State Lotteries and Gaming Authority",
                "article_title": "THE CENTRAL GAMING BILL",
            }
        ],
        trace={
            "answer_mode": "factual",
            "country_scope": ["NG"],
            "time_scope": "recent",
        },
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][0] == {
        "tag": "markdown",
        "content": "`Factual` `尼日利亚` `最近`",
    }
    assert card["elements"][1] == {
        "tag": "markdown",
        "content": "**核心事实**\n当前能确认的硬信息是：THE CENTRAL GAMING BILL。",
    }
    assert card["elements"][2] == {
        "tag": "markdown",
        "content": "**补充事实**\n发布机构：Lagos State Lotteries and Gaming Authority",
    }


def test_build_qa_card_payload_renders_factual_supplemental_fact_block():
    result = RuntimeResult(
        answer="核心事实是：THE CENTRAL GAMING BILL",
        citations=[
            {
                "source_url": "https://example.com/ng/bill",
                "source_name": "Lagos State Lotteries and Gaming Authority",
                "article_title": "THE CENTRAL GAMING BILL",
            }
        ],
        trace={"presentation_mode": "factual", "country_scope": ["NG"], "time_scope": "recent"},
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert any("**补充事实**" in element["content"] for element in card["elements"])


def test_build_qa_card_payload_translates_english_briefing_body_but_keeps_original_source_links(monkeypatch):
    english_title = "Gift Tuadibofa on Balancing Growth and Governance: Inside Nigeria’s Evolving Gaming Landscape"
    translated_summary = "围绕 尼日利亚，当前最值得关注的是：尼日利亚博彩行业正在平衡增长与治理。"

    monkeypatch.setattr(
        "policy_runtime.runtime.presentation.qa_card._translate_body_text_to_zh",
        lambda text, **_: translated_summary if text == english_title else text,
        raising=False,
    )

    result = RuntimeResult(
        answer=english_title,
        citations=[
            {
                "source_url": "https://example.com/ng/gift",
                "source_name": "iGaming Afrika Nigeria Gambling News",
                "article_title": english_title,
            }
        ],
        trace={"presentation_mode": "briefing", "country_scope": ["NG"], "time_scope": "recent"},
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][1] == {
        "tag": "markdown",
        "content": f"**一句结论**\n{translated_summary}",
    }


def test_build_qa_card_payload_renders_news_list_mode():
    result = RuntimeResult(
        answer=(
            "尼日利亚最近 3 条可核验博彩新闻如下：\n"
            "1. 2026年5月1日｜A：A 摘要\n"
            "2. 2026年5月2日｜B：B 摘要\n"
            "3. 2026年5月3日｜C：C 摘要"
        ),
        citations=[
            {
                "source_url": "https://example.com/ng/a",
                "source_name": "Nigeria Gaming News",
                "article_title": "A",
            },
            {
                "source_url": "https://example.com/ng/b",
                "source_name": "Nigeria Gaming News",
                "article_title": "B",
            },
            {
                "source_url": "https://example.com/ng/c",
                "source_name": "Nigeria Gaming News",
                "article_title": "C",
            },
        ],
        trace={
            "presentation_mode": "news_list",
            "answer_mode": "briefing",
            "country_scope": ["NG"],
            "time_scope": "recent",
        },
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][0]["content"] == "`Briefing` `尼日利亚` `最近`"
    assert card["elements"][1]["content"].startswith("**最近 10 条新闻**")
    assert card["elements"][2]["content"].startswith("**列表内容**")
    assert card["elements"][3]["content"].startswith("**来源**")
def test_build_qa_card_payload_translates_mixed_chinese_prefix_plus_english_title_in_briefing_body(
    monkeypatch,
):
    english_title = "Gift Tuadibofa on Balancing Growth and Governance: Inside Nigeria’s Evolving Gaming Landscape"
    mixed_summary = f"围绕 尼日利亚，当前最值得关注的是：{english_title}"
    translated_summary = "围绕 尼日利亚，当前最值得关注的是：尼日利亚博彩行业正在平衡增长与治理。"

    monkeypatch.setattr(
        "policy_insight.integrations.llm.LLMClient.summarize_event_text_zh",
        lambda self, payload: {"summary_zh": translated_summary},
    )

    result = RuntimeResult(
        answer=mixed_summary,
        citations=[
            {
                "source_url": "https://example.com/ng/gift",
                "source_name": "iGaming Afrika Nigeria Gambling News",
                "article_title": english_title,
            }
        ],
        trace={"presentation_mode": "briefing", "country_scope": ["NG"], "time_scope": "recent"},
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][1] == {
        "tag": "markdown",
        "content": f"**一句结论**\n{translated_summary}",
    }
    assert card["elements"][2] == {
        "tag": "markdown",
        "content": f"**关键信号**\n当前可直接核验的信号是：{english_title}。",
    }


def test_build_qa_card_payload_translates_only_english_title_segment_when_mixed_summary_translation_is_unstable(
    monkeypatch,
):
    english_title = "Gift Tuadibofa on Balancing Growth and Governance: Inside Nigeria’s Evolving Gaming Landscape"
    mixed_summary = f"围绕 尼日利亚，当前最值得关注的是：{english_title}"
    translated_title = "尼日利亚博彩业正发展演变，并关注增长与监管的平衡。"
    seen_texts: list[str] = []

    def fake_translate(self, payload):
        text = str(payload.get("text") or "")
        seen_texts.append(text)
        if text == english_title:
            return {"summary_zh": translated_title}
        raise RuntimeError("mixed summary translation should not be used directly")

    monkeypatch.setattr(
        "policy_insight.integrations.llm.LLMClient.summarize_event_text_zh",
        fake_translate,
    )

    result = RuntimeResult(
        answer=mixed_summary,
        citations=[
            {
                "source_url": "https://example.com/ng/gift",
                "source_name": "iGaming Afrika Nigeria Gambling News",
                "article_title": english_title,
            }
        ],
        trace={"presentation_mode": "briefing", "country_scope": ["NG"], "time_scope": "recent"},
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][1] == {
        "tag": "markdown",
        "content": (
            "**一句结论**\n"
            "围绕 尼日利亚，当前最值得关注的是：尼日利亚博彩业正发展演变，并关注增长与监管的平衡。"
        ),
    }
    assert seen_texts == [english_title]


def test_build_qa_card_payload_translates_english_factual_core_fact_but_keeps_original_source_title(
    monkeypatch,
):
    english_title = "Gift Tuadibofa on Balancing Growth and Governance: Inside Nigeria’s Evolving Gaming Landscape"
    translated_fact = "这篇报道讨论了尼日利亚博彩市场在增长与治理之间的平衡。"

    monkeypatch.setattr(
        "policy_runtime.runtime.presentation.qa_card._translate_body_text_to_zh",
        lambda text, **_: translated_fact if text == english_title else text,
        raising=False,
    )

    result = RuntimeResult(
        answer=f"核心事实是：{english_title}",
        citations=[
            {
                "source_url": "https://example.com/ng/gift",
                "source_name": "iGaming Afrika Nigeria Gambling News",
                "article_title": english_title,
            }
        ],
        trace={"presentation_mode": "factual", "country_scope": ["NG"], "time_scope": "recent"},
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][1] == {
        "tag": "markdown",
        "content": f"**核心事实**\n{translated_fact}",
    }
    assert card["elements"][2] == {
        "tag": "markdown",
        "content": (
            "**补充事实**\n"
            f"来源标题：{english_title}。\n"
            "发布机构：iGaming Afrika Nigeria Gambling News"
        ),
    }


def test_build_qa_card_payload_keeps_actual_fact_when_thin_factual_answer_is_more_specific_than_title():
    result = RuntimeResult(
        answer="核心事实是：监管机构发布了新的牌照续期时间表；此事件属于牌照管理调整，影响评级为高。",
        citations=[
            {
                "source_url": "https://example.com/tz/notice",
                "source_name": "Tanzania Gaming Board",
                "article_title": "Licensing notice",
            }
        ],
        trace={"presentation_mode": "factual", "country_scope": ["TZ"], "time_scope": "recent"},
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][1] == {
        "tag": "markdown",
        "content": "**核心事实**\n监管机构发布了新的牌照续期时间表。",
    }
    assert card["elements"][2] == {
        "tag": "markdown",
        "content": "**补充事实**\n发布机构：Tanzania Gaming Board",
    }
def test_build_qa_card_payload_hides_followup_block_for_no_evidence_briefing():
    result = RuntimeResult(
        answer="当前无法基于安全且明确的证据回答这个问题。",
        citations=[],
        trace={
            "answer_mode": "briefing",
            "country_scope": ["KE"],
            "time_scope": "recent",
        },
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"] == [
        {
            "tag": "markdown",
            "content": "`Briefing` `肯尼亚` `最近`",
        },
        {
            "tag": "markdown",
            "content": "**当前结论**\n当前无法基于安全且明确的证据回答这个问题。",
        },
        {
            "tag": "markdown",
            "content": "**建议下一步**\n请换一个更具体的国家、机构、时间范围或事件再试。",
        },
    ]


def test_build_qa_card_payload_renders_structured_capability_card():
    result = RuntimeResult(
        answer=(
            "当前支持重点国家的博彩动态简报、事件事实问答、监管机构与数据源查询，"
            "以及公开安全的运行状态说明。 重点覆盖国家包括尼日利亚、肯尼亚、坦桑尼亚和乌干达。"
        ),
        citations=[],
        trace={
            "answer_mode": "none",
            "presentation_mode": "capability",
            "resolved_domain": "capability_intro",
            "decision_type": "capability_intro",
        },
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][0] == {
        "tag": "markdown",
        "content": "`Capability`",
    }
    assert card["elements"][1] == {
        "tag": "markdown",
        "content": "**当前支持**\n当前支持重点国家的博彩动态简报、事件事实问答、监管机构与数据源查询，以及公开安全的运行状态说明。",
    }
    assert card["elements"][2] == {
        "tag": "markdown",
        "content": "**覆盖国家**\n尼日利亚、肯尼亚、坦桑尼亚、乌干达",
    }
    assert card["elements"][3] == {
        "tag": "markdown",
        "content": (
            "**你可以继续这样问**\n"
            "- 坦桑尼亚最近有哪些博彩动态？\n"
            "- 乌干达有哪些监管机构？"
        ),
    }


def test_build_qa_card_payload_renders_meta_capability_card_without_country_coverage():
    result = RuntimeResult(
        answer=(
            "当前不会自动自我学习或在后台自行改规则。"
            " 我会在单个线程里记住上下文，支持多轮追问；"
            " 也会基于当前证据做知识归纳，但这些都不是自动长期学习。"
            " 如果要优化回答，需要人工调整提示词、路由规则、数据源或测试基线。"
        ),
        citations=[],
        trace={
            "answer_mode": "none",
            "presentation_mode": "capability",
            "resolved_domain": "capability_intro",
            "decision_type": "capability_intro",
        },
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][0] == {
        "tag": "markdown",
        "content": "`Capability`",
    }
    assert card["elements"][1] == {
        "tag": "markdown",
        "content": (
            "**回答结论**\n"
            "当前不会自动自我学习或在后台自行改规则。"
            " 我会在单个线程里记住上下文，支持多轮追问；"
            " 也会基于当前证据做知识归纳，但这些都不是自动长期学习。"
            " 如果要优化回答，需要人工调整提示词、路由规则、数据源或测试基线。"
        ),
    }
    assert card["elements"][2] == {
        "tag": "markdown",
        "content": (
            "**你可以继续这样问**\n"
            "- 现在的记忆模式是怎样的？\n"
            "- 你有自我纠错机制吗？"
        ),
    }


def test_build_qa_card_payload_uses_core_fact_heading_for_factual_mode():
    result = RuntimeResult(
        answer="监管机构发布了新的牌照续期时间表。",
        citations=[],
        trace={
            "answer_mode": "factual",
            "country_scope": ["TZ"],
            "time_scope": "recent",
        },
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][1] == {
        "tag": "markdown",
        "content": "**核心事实**\n监管机构发布了新的牌照续期时间表。",
    }


def test_build_qa_card_payload_maps_inventory_body_when_answer_mode_is_none_but_domain_is_inventory():
    result = RuntimeResult(
        answer="当前跟踪的监管机构有 3 个：A、B、C。",
        citations=[],
        trace={
            "answer_mode": "none",
            "presentation_mode": "inventory",
            "resolved_domain": "inventory",
            "country_scope": ["NG"],
        },
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][1] == {
        "tag": "markdown",
        "content": "**清单概览**\n当前跟踪的监管机构有 3 个：A、B、C。",
    }


def test_build_qa_card_payload_renders_inventory_followup_guidance():
    result = RuntimeResult(
        answer="当前跟踪的监管机构有 3 个：A、B、C。",
        citations=[],
        trace={"presentation_mode": "inventory", "country_scope": ["NG"]},
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][2] == {
        "tag": "markdown",
        "content": (
            "**你可以继续这样问**\n"
            "- 这个国家有哪些新闻源？\n"
            "- 当前跟踪的数据源类型概览是什么？"
        ),
    }


def test_build_qa_card_payload_maps_ops_body_when_answer_mode_is_none_but_decision_type_is_ops_status():
    result = RuntimeResult(
        answer="当前运行状态：运行正常。\n- 数据库：就绪\n- Lark 接入：已配置",
        citations=[],
        trace={
            "answer_mode": "none",
            "presentation_mode": "ops",
            "decision_type": "ops_status_qa",
        },
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][1] == {
        "tag": "markdown",
        "content": (
            "**运行状态**\n"
            "当前运行状态：运行正常。\n- 数据库：就绪\n- Lark 接入：已配置"
        ),
    }


def test_build_qa_card_payload_renders_ops_followup_guidance():
    result = RuntimeResult(
        answer="当前运行状态：运行正常。\n- 数据库：就绪\n- Lark 接入：已配置",
        citations=[],
        trace={"presentation_mode": "ops"},
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][2] == {
        "tag": "markdown",
        "content": (
            "**你可以继续这样问**\n"
            "- 服务现在是不是健康？\n"
            "- 任务调度状态怎么样？"
        ),
    }


def test_build_qa_card_payload_renders_dispatch_execution_card():
    result = RuntimeResult(
        answer="已触发发送：今日简报已发送到 1 个默认群；本次生成 3 条内容；生成时间为 2026-05-21T15:00:00+08:00；消息引用为 msg-1。",
        citations=[],
        trace={
            "presentation_mode": "dispatch",
            "decision_type": "daily_briefing_dispatch",
            "target_ids": ["oc_test_group"],
            "item_count": 3,
            "generated_at": "2026-05-21T15:00:00+08:00",
            "message_id": "msg-1",
        },
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][0] == {
        "tag": "markdown",
        "content": "`Dispatch` `每日简报`",
    }
    assert card["elements"][1] == {
        "tag": "markdown",
        "content": (
            "**执行结果**\n"
            "已触发发送：今日简报已发送到 1 个默认群；本次生成 3 条内容；"
            "生成时间为 2026-05-21T15:00:00+08:00；消息引用为 msg-1。"
        ),
    }
    assert card["elements"][2] == {
        "tag": "markdown",
        "content": "**发送目标**\n默认日报群：1 个\n- oc_test_group",
    }
    assert card["elements"][3] == {
        "tag": "markdown",
        "content": "**生成摘要**\n本次生成 3 条内容\n生成时间：2026-05-21T15:00:00+08:00",
    }
    assert card["elements"][4] == {
        "tag": "markdown",
        "content": "**消息引用**\nmsg-1",
    }


def test_build_qa_card_payload_renders_dispatch_failure_card_with_defaults():
    result = RuntimeResult(
        answer="发送失败：当前未配置默认日报群，无法发送今日简报。",
        citations=[],
        trace={
            "presentation_mode": "dispatch",
            "decision_type": "daily_briefing_dispatch",
            "dispatch_status": "failed",
            "target_ids": [],
            "item_count": 0,
            "generated_at": "",
            "message_id": "",
        },
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][0] == {
        "tag": "markdown",
        "content": "`Dispatch` `每日简报`",
    }
    assert card["elements"][1] == {
        "tag": "markdown",
        "content": "**执行结果**\n发送失败：当前未配置默认日报群，无法发送今日简报。",
    }
    assert card["elements"][2] == {
        "tag": "markdown",
        "content": "**发送目标**\n默认日报群：0 个",
    }
    assert card["elements"][3] == {
        "tag": "markdown",
        "content": "**生成摘要**\n本次生成 0 条内容\n生成时间：未知",
    }
    assert card["elements"][4] == {
        "tag": "markdown",
        "content": "**消息引用**\n未知",
    }


def test_build_qa_card_payload_falls_back_to_dispatch_mode_from_decision_type():
    result = RuntimeResult(
        answer="已触发发送：今日简报已发送到 1 个默认群；本次生成 1 条内容；生成时间为 2026-05-21T18:00:00+08:00；消息引用为 msg-2。",
        citations=[],
        trace={
            "decision_type": "daily_briefing_dispatch",
            "resolved_domain": "runtime_operation",
            "target_ids": ["oc_group"],
            "item_count": 1,
            "generated_at": "2026-05-21T18:00:00+08:00",
            "message_id": "msg-2",
        },
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][0] == {
        "tag": "markdown",
        "content": "`Dispatch` `每日简报`",
    }
    assert card["elements"][4] == {
        "tag": "markdown",
        "content": "**消息引用**\nmsg-2",
    }


def test_build_qa_card_payload_prefers_presentation_mode_over_legacy_trace_fields():
    result = RuntimeResult(
        answer="这是一条库存清单回答。",
        citations=[],
        trace={
            "presentation_mode": "inventory",
            "answer_mode": "knowledge",
            "resolved_domain": "policy_event",
            "decision_type": "evidence_answer",
        },
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][1] == {
        "tag": "markdown",
        "content": "**清单概览**\n这是一条库存清单回答。",
    }


def test_build_qa_card_payload_falls_back_to_legacy_trace_fields_without_presentation_mode():
    result = RuntimeResult(
        answer="当前运行状态：运行正常。\n- 数据库：就绪\n- Lark 接入：已配置",
        citations=[],
        trace={
            "answer_mode": "none",
            "decision_type": "ops_status_qa",
        },
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][1] == {
        "tag": "markdown",
        "content": (
            "**运行状态**\n"
            "当前运行状态：运行正常。\n- 数据库：就绪\n- Lark 接入：已配置"
        ),
    }


def test_build_qa_card_payload_renders_up_to_three_title_links():
    result = RuntimeResult(
        answer="当前最值得关注的是：坦桑尼亚监管正在同步收紧税务和牌照管理。",
        citations=[
            {"source_url": "https://example.com/1", "article_title": "News 1", "source_name": "S1"},
            {"source_url": "https://example.com/2", "article_title": "News 2", "source_name": "S2"},
            {"source_url": "https://example.com/3", "article_title": "News 3", "source_name": "S3"},
            {"source_url": "https://example.com/4", "article_title": "News 4", "source_name": "S4"},
        ],
        trace={"answer_mode": "briefing", "country_scope": ["TZ"], "time_scope": "recent"},
    )

    card = build_qa_card_payload(result, channel_type="private")
    contents = "\n".join(element.get("content", "") for element in card["elements"] if isinstance(element, dict))

    assert "News 1" in contents
    assert "News 2" in contents
    assert "News 3" in contents
    assert "News 4" not in contents
    assert "还有 1 条相关来源" in contents


def test_build_qa_card_payload_uses_source_name_when_title_missing():
    result = RuntimeResult(
        answer="核心事实是：监管机构发布了新公告。",
        citations=[
            {
                "source_url": "https://example.com/fallback",
                "source_name": "Gaming Board",
                "article_title": "",
            },
        ],
        trace={"answer_mode": "factual", "country_scope": ["TZ"], "time_scope": "recent"},
    )

    card = build_qa_card_payload(result, channel_type="private")
    contents = "\n".join(element.get("content", "") for element in card["elements"] if isinstance(element, dict))

    assert "Gaming Board" in contents
    assert "https://example.com/fallback" in contents


def test_build_qa_card_payload_ignores_invalid_citation_urls():
    result = RuntimeResult(
        answer="监管机构发布了多条公告。",
        citations=[
            {"source_url": "javascript:alert(1)", "article_title": "Bad JS", "source_name": "S1"},
            {"source_url": "not-a-url", "article_title": "Bad Text", "source_name": "S2"},
            {"source_url": "   ", "article_title": "Blank", "source_name": "S3"},
            {"source_url": "https://example.com/valid", "article_title": "Valid News", "source_name": "S4"},
        ],
        trace={"answer_mode": "factual", "country_scope": ["TZ"], "time_scope": "recent"},
    )

    card = build_qa_card_payload(result, channel_type="private")
    contents = "\n".join(element.get("content", "") for element in card["elements"] if isinstance(element, dict))

    assert "Valid News" in contents
    assert "https://example.com/valid" in contents
    assert "Bad JS" not in contents
    assert "Bad Text" not in contents
    assert "javascript:alert(1)" not in contents
    assert "not-a-url" not in contents


def test_build_qa_card_payload_hides_source_block_when_all_citation_urls_are_invalid():
    result = RuntimeResult(
        answer="监管机构发布了多条公告。",
        citations=[
            {"source_url": "javascript:alert(1)", "article_title": "Bad JS", "source_name": "S1"},
            {"source_url": "not-a-url", "article_title": "Bad Text", "source_name": "S2"},
            {"source_url": "   ", "article_title": "Blank", "source_name": "S3"},
        ],
        trace={"answer_mode": "factual", "country_scope": ["TZ"], "time_scope": "recent"},
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"] == [
        {
            "tag": "markdown",
            "content": "`Factual` `坦桑尼亚` `最近`",
        },
        {
            "tag": "markdown",
            "content": "**核心事实**\n监管机构发布了多条公告。",
        },
    ]


def test_build_qa_card_payload_renders_trace_tags_before_body_for_briefing_mode():
    result = RuntimeResult(
        answer="当前最值得关注的是：坦桑尼亚监管正在同步收紧税务和牌照管理。",
        citations=[],
        trace={
            "presentation_mode": "briefing",
            "country_scope": ["TZ"],
            "time_scope": "recent",
        },
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["elements"][0] == {
        "tag": "markdown",
        "content": "`Briefing` `坦桑尼亚` `最近`",
    }
    assert card["elements"][1] == {
        "tag": "markdown",
        "content": "**一句结论**\n当前最值得关注的是：坦桑尼亚监管正在同步收紧税务和牌照管理。",
    }
    assert card["elements"][2] == {
        "tag": "markdown",
        "content": "**关键信号**\n当前可直接核验的公开信号还不够充分。",
    }
    assert card["elements"][3] == {
        "tag": "markdown",
        "content": "**为什么重要**\n这条动态已经进入值得持续跟踪的范围。",
    }


def test_build_qa_card_payload_orders_tags_body_and_source_block():
    result = RuntimeResult(
        answer="当前最值得关注的是：坦桑尼亚监管正在同步收紧税务和牌照管理。",
        citations=[
            {
                "source_url": "https://example.com/tz/notice",
                "source_name": "Tanzania Gaming Board",
                "article_title": "Licensing notice",
            }
        ],
        trace={
            "presentation_mode": "briefing",
            "country_scope": ["TZ"],
            "time_scope": "recent",
        },
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert len(card["elements"]) == 5
    assert card["elements"][0]["content"] == "`Briefing` `坦桑尼亚` `最近`"
    assert card["elements"][1]["content"] == (
        "**一句结论**\n当前最值得关注的是：坦桑尼亚监管正在同步收紧税务和牌照管理。"
    )
    assert card["elements"][2]["content"] == (
        "**关键信号**\n当前可直接核验的信号是：Licensing notice。"
    )
    assert card["elements"][3]["content"] == "**为什么重要**\n这条动态已经进入值得持续跟踪的范围。"
    assert card["elements"][4]["content"] == "**来源**\n- [Licensing notice](https://example.com/tz/notice)"
