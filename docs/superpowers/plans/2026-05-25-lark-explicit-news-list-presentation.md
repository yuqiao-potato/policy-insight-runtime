# Lark Explicit News List Presentation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让 Feishu/Lark 中“尼日利亚最近的10条新闻”“列出最近博彩新闻”这类明确列表意图走专门的新闻清单卡片，同时保持“尼日利亚最近有哪些博彩新闻”这类泛化问法继续走原来的简报卡。

**Architecture:** 只改 `policy_insight` 的 Lark 问答出口，不动底层证据检索和事实判断。入口层先识别“明确列表型最近新闻”意图，再把这个意图传到卡片渲染层；卡片渲染层为列表型查询展示更多条目并去掉固定的业务总结模板，泛化问法保持现有简报结构。

**Tech Stack:** Python, pytest, Feishu/Lark card payloads, existing `policy_insight` service layer

---

## File Map

- Modify: `src/policy_insight/services/lark_qa_service.py`
  - Add explicit news-list intent detection.
  - Return list presentation metadata from `_resolve_lark_query`.
  - Render a dedicated news-list card for explicit list queries.
  - Keep generic briefing rendering unchanged.
- Modify: `tests/services/test_lark_qa_service.py`
  - Cover explicit list intent resolution.
  - Cover generic recent-news queries staying in briefing mode.
  - Cover the dedicated news-list card layout.
  - Cover end-to-end Lark question processing for the news-list case.

## Task 1: Detect explicit list-style recent-news intent

**Files:**
- Modify: `src/policy_insight/services/lark_qa_service.py`
- Test: `tests/services/test_lark_qa_service.py`

- [ ] **Step 1: Write the failing test**

```python
from policy_insight.domain.enums import CountryCode
from policy_insight.services.lark_qa_service import _resolve_lark_query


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
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/services/test_lark_qa_service.py -q`
Expected: FAIL because `_resolve_lark_query` still only returns two values and does not distinguish explicit list intent.

- [ ] **Step 3: Write minimal implementation**

```python
def _resolve_lark_query(question: str, countries: list[CountryCode]) -> tuple[str, int, str]:
    normalized = _strip_reference_markers(question)
    list_limit = _resolve_explicit_news_list_limit(normalized)
    if list_limit is not None:
        return question, list_limit, "news_list"
    if len(countries) == 1 and _LATEST_NEWS_FOLLOWUP_RE.search(normalized):
        country_label = _country_display_name(countries[0])
        topic = "博彩" if not _GAMING_TOPIC_RE.search(normalized) else ""
        return f"{country_label}最近这条{topic}新闻，再详细介绍一下", 1, "briefing"
    return question, 3, "briefing"
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/services/test_lark_qa_service.py -q`
Expected: PASS.

## Task 2: Render a dedicated news-list card for explicit list queries

**Files:**
- Modify: `src/policy_insight/services/lark_qa_service.py`
- Test: `tests/services/test_lark_qa_service.py`

- [ ] **Step 1: Write the failing test**

```python
from types import SimpleNamespace

from policy_insight.domain.enums import CountryCode
from policy_insight.services.lark_qa_service import build_news_list_card


def test_build_news_list_card_renders_many_items_without_business_brief():
    citations = [
        SimpleNamespace(
            event_id=f"evt-{index}",
            summary_zh=f"第 {index} 条摘要",
            summary_en=None,
            article_citations=[
                SimpleNamespace(
                    title=f"News {index}",
                    url=f"https://example.com/{index}",
                    source_name="Source",
                    published_at=None,
                )
            ],
        )
        for index in range(1, 11)
    ]
    result = SimpleNamespace(citations=citations, answer="ignored")

    card = build_news_list_card(
        question="尼日利亚最近的10条新闻",
        result=result,
        requested_countries=[CountryCode.NG],
        list_limit=10,
    )

    joined = "\n".join(
        element["content"] for element in card["elements"] if element.get("tag") == "markdown"
    )
    assert "最近 10 条新闻" in joined
    assert "业务总结与洞察" not in joined
    assert "News 1" in joined
    assert "News 10" in joined
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/services/test_lark_qa_service.py -q`
Expected: FAIL because the dedicated news-list card does not exist yet.

- [ ] **Step 3: Write minimal implementation**

```python
def build_news_list_card(
    *,
    question: str,
    result: QAAnswerResult,
    requested_countries: list[CountryCode] | None = None,
    list_limit: int = 10,
) -> dict[str, Any]:
    events = _displayable_answer_card_events(
        question=question,
        result=result,
        limit=list_limit,
        requested_countries=requested_countries,
    )
    ...
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/services/test_lark_qa_service.py -q`
Expected: PASS.

## Task 3: Wire the Lark question path to the list card and preserve generic briefing behavior

**Files:**
- Modify: `src/policy_insight/services/lark_qa_service.py`
- Test: `tests/services/test_lark_qa_service.py`

- [ ] **Step 1: Write the failing integration test**

```python
from policy_insight.domain.enums import CountryCode
from policy_insight.services.lark_qa_service import process_lark_question_message


def test_process_lark_question_message_uses_news_list_card_for_explicit_list_query(monkeypatch):
    captured = {}

    def fake_run_agent_query(session, *, query, countries, channel, retrieval_limit_override, details_context):
        captured["query"] = query
        captured["countries"] = countries
        captured["channel"] = channel
        captured["retrieval_limit_override"] = retrieval_limit_override
        captured["details_context"] = details_context
        return SimpleNamespace(
            selected_skill="latest_news",
            reasoning="reason",
            qa_result=SimpleNamespace(
                query=query,
                answer="ignored",
                provider="heuristic",
                used_llm=False,
                retrieval_mode="heuristic",
                used_fallback=False,
                used_retrieval_fallback=False,
                used_answer_fallback=False,
                citation_count=10,
                citations=[],
                time_scope=None,
            ),
            card_payload=None,
            trace={},
        )

    ...
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/services/test_lark_qa_service.py -q`
Expected: FAIL because the message path still routes through the generic briefing card.

- [ ] **Step 3: Write minimal implementation**

```python
resolved_query, answer_limit, presentation_mode = _resolve_lark_query(message.question, message.countries)
...
if presentation_mode == "news_list":
    card = build_news_list_card(
        question=message.question,
        result=agent_result.qa_result,
        requested_countries=message.countries,
        list_limit=answer_limit,
    )
else:
    ...
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/services/test_lark_qa_service.py -q`
Expected: PASS.

## Task 4: Verify generic recent-news queries remain unchanged

**Files:**
- Modify: `src/policy_insight/services/lark_qa_service.py`
- Test: `tests/services/test_lark_qa_service.py`

- [ ] **Step 1: Write the failing test**

```python
def test_process_lark_question_message_keeps_generic_recent_news_as_briefing(monkeypatch):
    ...
    # Assert the message path still uses the old briefing-style card for:
    # "尼日利亚最近有哪些博彩新闻"
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/services/test_lark_qa_service.py -q`
Expected: FAIL until the list-only branch is isolated.

- [ ] **Step 3: Keep the existing briefing branch untouched**

```python
if presentation_mode == "news_list":
    card = build_news_list_card(...)
else:
    card = build_answer_card(...)
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/services/test_lark_qa_service.py -q`
Expected: PASS.
