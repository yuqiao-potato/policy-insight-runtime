# QA问答卡片 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为 `policy-insight-runtime` 的所有飞书问答默认接入统一的 `QA问答` 卡片展示层，支持标题超链接、最多 3 条来源和失败回退纯文本。

**Architecture:** 保持 `LLM intent -> boundary -> executor -> RuntimeResult` 的 runtime 主链路不变，在控制面新增一个通用 `qa_card_renderer`，根据 `answer + trace + citations` 生成统一的飞书 `card_payload`。飞书入口默认优先发送卡片，卡片不可用时回退文本，先覆盖 `briefing / factual / knowledge / inventory / ops` 问答，不动通知卡片体系。

**Tech Stack:** Python 3.12+, FastAPI, Pydantic, Feishu/Lark interactive cards, pytest.

---

## File Structure

### New Files

- `src/policy_runtime/runtime/presentation/qa_card.py`
  通用 `QA问答` 卡片渲染器，负责顶部标签、主结论、说明区、来源超链接和回退规则。
- `src/policy_runtime/runtime/presentation/__init__.py`
  暴露问答卡片渲染入口。
- `tests/runtime/test_qa_card_renderer.py`
  渲染器单测，覆盖 `briefing / factual / knowledge / inventory / ops`、来源超链接和来源截断规则。

### Modified Files

- `src/policy_runtime/runtime/control_plane/service.py`
  在飞书问答场景下为运行结果补充统一的 `card_payload`，并保持非飞书渠道不受影响。
- `src/policy_runtime/runtime/executors/inventory.py`
  让 inventory 执行层在不破坏文本回答的前提下更稳定地产出可供卡片拆分的内容。
- `src/policy_runtime/runtime/executors/ops_status.py`
  让 ops 执行层更稳定地产出适合卡片摘要和说明区拆分的文本。
- `src/policy_runtime/pipeline/synthesis/service.py`
  补齐 citation 标准字段，优先保留 `article_title / source_name / source_url` 以支持标题超链接。
- `src/policy_runtime/pipeline/synthesis/knowledge.py`
  保持 knowledge fallback 产出的 citation 字段完整，便于来源区展示。
- `tests/runtime/test_control_plane.py`
  覆盖飞书问答默认带 `card_payload`，非飞书渠道保持原样。
- `tests/app/test_lark_route.py`
  覆盖飞书问答默认走 `send_card()`，并验证卡片 payload 含 `QA问答` 标题。
- `tests/pipeline/test_evidence_answer_pipeline.py`
  校验 evidence/knowledge 路径保留稳定 citation 字段，支持标题超链接。

### Deferred / Not In This Plan

- `src/policy_runtime/runtime/notifications/cards.py`
  通知卡片体系不在本次计划内。
- 群聊/私聊差异化视觉主题
  本次统一采用同一套 `QA问答` 卡片骨架。
- LLM 直接生成卡片 JSON
  本次明确不做。

## Task 1: Create The QA Card Renderer Skeleton

**Files:**
- Create: `src/policy_runtime/runtime/presentation/qa_card.py`
- Create: `src/policy_runtime/runtime/presentation/__init__.py`
- Test: `tests/runtime/test_qa_card_renderer.py`

- [ ] **Step 1: Write the failing renderer contract test**

```python
from policy_runtime.contracts.runtime import RuntimeResult
from policy_runtime.runtime.presentation.qa_card import build_qa_card_payload


def test_build_qa_card_payload_returns_qa_header_for_briefing():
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
    assert any(element.get("tag") == "markdown" for element in card["elements"])
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/python -m pytest tests/runtime/test_qa_card_renderer.py::test_build_qa_card_payload_returns_qa_header_for_briefing -q`
Expected: FAIL because the new renderer module does not exist yet.

- [ ] **Step 3: Create the presentation package export**

```python
from policy_runtime.runtime.presentation.qa_card import build_qa_card_payload

__all__ = ["build_qa_card_payload"]
```

- [ ] **Step 4: Create the minimal card renderer**

```python
from __future__ import annotations

from policy_runtime.contracts.runtime import RuntimeResult


def build_qa_card_payload(result: RuntimeResult, *, channel_type: str) -> dict:
    _ = channel_type
    return {
        "config": {"wide_screen_mode": True, "enable_forward": True},
        "header": {
            "title": {"tag": "plain_text", "content": "QA问答"},
            "template": "blue",
        },
        "elements": [
            {
                "tag": "markdown",
                "content": result.answer,
            }
        ],
    }
```

- [ ] **Step 5: Run the targeted test to verify it passes**

Run: `./.venv/bin/python -m pytest tests/runtime/test_qa_card_renderer.py::test_build_qa_card_payload_returns_qa_header_for_briefing -q`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add src/policy_runtime/runtime/presentation/__init__.py src/policy_runtime/runtime/presentation/qa_card.py tests/runtime/test_qa_card_renderer.py
git commit -m "feat: add qa answer card renderer skeleton"
```

## Task 2: Add Source Link Rendering And Truncation Rules

**Files:**
- Modify: `src/policy_runtime/runtime/presentation/qa_card.py`
- Test: `tests/runtime/test_qa_card_renderer.py`

- [ ] **Step 1: Write the failing source rendering tests**

```python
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
            {"source_url": "https://example.com/fallback", "source_name": "Gaming Board", "article_title": ""},
        ],
        trace={"answer_mode": "factual", "country_scope": ["TZ"], "time_scope": "recent"},
    )

    card = build_qa_card_payload(result, channel_type="private")
    contents = "\n".join(element.get("content", "") for element in card["elements"] if isinstance(element, dict))

    assert "Gaming Board" in contents
    assert "https://example.com/fallback" in contents
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `./.venv/bin/python -m pytest tests/runtime/test_qa_card_renderer.py -k "title_links or title_missing" -q`
Expected: FAIL because the renderer does not yet add source links or truncation text.

- [ ] **Step 3: Add citation normalization helpers**

```python
def _citation_label(citation: dict) -> str:
    article_title = str(citation.get("article_title") or citation.get("title") or "").strip()
    if article_title:
        return article_title
    source_name = str(citation.get("source_name") or "").strip()
    if source_name:
        return source_name
    return "相关来源"


def _citation_url(citation: dict) -> str:
    return str(citation.get("source_url") or "").strip()
```

- [ ] **Step 4: Add a source block builder with max-three rule**

```python
def _build_source_block(citations: list[dict]) -> str:
    normalized = []
    for citation in citations:
        url = _citation_url(citation)
        if not url:
            continue
        label = _citation_label(citation)
        normalized.append(f"- [{label}]({url})")

    if not normalized:
        return ""

    visible = normalized[:3]
    overflow = len(normalized) - len(visible)
    body = ["**来源**", *visible]
    if overflow > 0:
        body.append(f"- 还有 {overflow} 条相关来源")
    return "\n".join(body)
```

- [ ] **Step 5: Append the source block to card elements only when non-empty**

```python
source_block = _build_source_block(result.citations)
elements = [{"tag": "markdown", "content": result.answer}]
if source_block:
    elements.append({"tag": "markdown", "content": source_block})
```

- [ ] **Step 6: Run the targeted tests to verify they pass**

Run: `./.venv/bin/python -m pytest tests/runtime/test_qa_card_renderer.py -k "title_links or title_missing" -q`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add src/policy_runtime/runtime/presentation/qa_card.py tests/runtime/test_qa_card_renderer.py
git commit -m "feat: render citation title links in qa cards"
```

## Task 3: Add Mode-Specific Body Mapping For Briefing, Factual, Knowledge, Inventory, And Ops

**Files:**
- Modify: `src/policy_runtime/runtime/presentation/qa_card.py`
- Modify: `src/policy_runtime/runtime/executors/inventory.py`
- Modify: `src/policy_runtime/runtime/executors/ops_status.py`
- Test: `tests/runtime/test_qa_card_renderer.py`

- [ ] **Step 1: Write the failing mode-mapping tests**

```python
def test_build_qa_card_payload_adds_briefing_lead_and_followup_hint():
    result = RuntimeResult(
        answer="围绕 坦桑尼亚，当前最值得关注的是：税务与牌照管理同步收紧。",
        citations=[],
        trace={"answer_mode": "briefing", "country_scope": ["TZ"], "time_scope": "recent"},
    )

    card = build_qa_card_payload(result, channel_type="private")
    contents = "\n".join(element.get("content", "") for element in card["elements"] if isinstance(element, dict))

    assert "当前最值得关注的是" in contents
    assert "建议继续追问" in contents


def test_build_qa_card_payload_adds_knowledge_initial_judgment_prefix():
    result = RuntimeResult(
        answer="监管正在把税务约束和持牌经营要求一起往前推。",
        citations=[],
        trace={"answer_mode": "knowledge", "country_scope": ["TZ"], "time_scope": "recent"},
    )

    card = build_qa_card_payload(result, channel_type="private")
    contents = "\n".join(element.get("content", "") for element in card["elements"] if isinstance(element, dict))

    assert "基于当前事件证据，可初步判断" in contents
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `./.venv/bin/python -m pytest tests/runtime/test_qa_card_renderer.py -k "briefing_lead or knowledge_initial_judgment_prefix" -q`
Expected: FAIL because the renderer still dumps raw answer text.

- [ ] **Step 3: Add answer-mode dispatch helpers in the renderer**

```python
def _render_body(answer: str, *, answer_mode: str) -> list[str]:
    if answer_mode == "briefing":
        return [
            f"**一句结论**\n{answer}",
            "**建议继续追问**\n- 这条动态的核心事实是什么\n- 能归纳出什么知识结论",
        ]
    if answer_mode == "knowledge":
        normalized = answer.strip()
        if "基于当前事件证据，可初步判断" not in normalized:
            normalized = f"基于当前事件证据，可初步判断：{normalized}"
        return [f"**一句结论**\n{normalized}"]
    if answer_mode == "factual":
        return [f"**核心事实**\n{answer}"]
    if answer_mode == "inventory":
        return [f"**清单概览**\n{answer}"]
    if answer_mode == "ops":
        return [f"**运行状态**\n{answer}"]
    return [f"**回答**\n{answer}"]
```

- [ ] **Step 4: Make inventory and ops text more card-friendly without changing answer semantics**

```python
return f"{_COUNTRY_DISPLAY_NAMES[country]}当前跟踪的监管机构有 {len(names[:8])} 个： " + "、".join(names[:8])
```

```python
return (
    f"当前运行状态：{runtime_label}。\n"
    f"- 数据库：{database_label}\n"
    f"- Lark 接入：{lark_label}\n"
    f"- 路由 LLM：{router_label}\n"
    f"- 调度观测：{scheduler_label}"
)
```

- [ ] **Step 5: Render the mode-specific body blocks into separate markdown elements**

```python
elements = []
for block in _render_body(result.answer, answer_mode=answer_mode):
    elements.append({"tag": "markdown", "content": block})
```

- [ ] **Step 6: Run the targeted tests to verify they pass**

Run: `./.venv/bin/python -m pytest tests/runtime/test_qa_card_renderer.py -k "briefing_lead or knowledge_initial_judgment_prefix" -q`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add src/policy_runtime/runtime/presentation/qa_card.py src/policy_runtime/runtime/executors/inventory.py src/policy_runtime/runtime/executors/ops_status.py tests/runtime/test_qa_card_renderer.py
git commit -m "feat: map answer modes into qa card sections"
```

## Task 4: Build Header Tags From Trace Metadata

**Files:**
- Modify: `src/policy_runtime/runtime/presentation/qa_card.py`
- Test: `tests/runtime/test_qa_card_renderer.py`

- [ ] **Step 1: Write the failing trace tag test**

```python
def test_build_qa_card_payload_adds_mode_country_and_time_tags():
    result = RuntimeResult(
        answer="当前最值得关注的是：税务与牌照管理同步收紧。",
        citations=[],
        trace={"answer_mode": "briefing", "country_scope": ["TZ"], "time_scope": "recent"},
    )

    card = build_qa_card_payload(result, channel_type="private")

    assert card["header"]["title"]["content"] == "QA问答"
    assert "坦桑尼亚" in str(card)
    assert "Briefing" in str(card) or "简报" in str(card)
    assert "最近" in str(card)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/python -m pytest tests/runtime/test_qa_card_renderer.py::test_build_qa_card_payload_adds_mode_country_and_time_tags -q`
Expected: FAIL because the card header does not yet render trace-derived tags.

- [ ] **Step 3: Add trace-to-tag mapping helpers**

```python
_MODE_LABELS = {
    "briefing": "Briefing",
    "factual": "Factual",
    "knowledge": "Knowledge",
    "inventory": "Inventory",
    "ops": "Ops",
}
_COUNTRY_LABELS = {"TZ": "坦桑尼亚", "NG": "尼日利亚", "KE": "肯尼亚", "UG": "乌干达"}


def _trace_tags(trace: dict) -> list[str]:
    tags: list[str] = []
    answer_mode = str(trace.get("answer_mode") or "").strip().lower()
    if answer_mode in _MODE_LABELS:
        tags.append(_MODE_LABELS[answer_mode])
    country_scope = trace.get("country_scope") or []
    if country_scope:
        tags.append(_COUNTRY_LABELS.get(str(country_scope[0]).upper(), str(country_scope[0])))
    time_scope = str(trace.get("time_scope") or "").strip().lower()
    if time_scope == "recent":
        tags.append("最近")
    elif time_scope and time_scope != "none":
        tags.append(time_scope)
    return tags[:3]
```

- [ ] **Step 4: Render the tags as a markdown element at the top of the card**

```python
tag_line = " ".join(f"`{tag}`" for tag in _trace_tags(result.trace))
if tag_line:
    elements.insert(0, {"tag": "markdown", "content": tag_line})
```

- [ ] **Step 5: Run the targeted test to verify it passes**

Run: `./.venv/bin/python -m pytest tests/runtime/test_qa_card_renderer.py::test_build_qa_card_payload_adds_mode_country_and_time_tags -q`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add src/policy_runtime/runtime/presentation/qa_card.py tests/runtime/test_qa_card_renderer.py
git commit -m "feat: add metadata tags to qa answer cards"
```

## Task 5: Attach QA Cards In The Control Plane For Feishu Channels

**Files:**
- Modify: `src/policy_runtime/runtime/control_plane/service.py`
- Test: `tests/runtime/test_control_plane.py`

- [ ] **Step 1: Write the failing control-plane card attachment tests**

```python
def test_run_query_attaches_card_payload_for_private_channel(monkeypatch):
    class RouterResult:
        decision_type = "ops_status_qa"
        resolved_domain = "ops_status"
        answer_mode = "ops"
        boundary_candidate = "allow"
        data_surface = "ops"
        reason_short = "ops"
        confidence = 0.9

    monkeypatch.setattr("policy_runtime.runtime.control_plane.service.route_query", lambda **_: RouterResult())
    monkeypatch.setattr("policy_runtime.runtime.control_plane.service.enforce_boundaries", lambda *_: "allow")
    monkeypatch.setattr("policy_runtime.runtime.control_plane.service.execute_ops_status_answer", lambda _query: "当前运行状态：运行正常。")

    result = run_query("当前运行状态正常吗", channel_type="private")

    assert result.card_payload is not None
    assert result.card_payload["header"]["title"]["content"] == "QA问答"


def test_run_query_keeps_api_channel_without_card_payload(monkeypatch):
    class RouterResult:
        decision_type = "ops_status_qa"
        resolved_domain = "ops_status"
        answer_mode = "ops"
        boundary_candidate = "allow"
        data_surface = "ops"
        reason_short = "ops"
        confidence = 0.9

    monkeypatch.setattr("policy_runtime.runtime.control_plane.service.route_query", lambda **_: RouterResult())
    monkeypatch.setattr("policy_runtime.runtime.control_plane.service.enforce_boundaries", lambda *_: "allow")
    monkeypatch.setattr("policy_runtime.runtime.control_plane.service.execute_ops_status_answer", lambda _query: "当前运行状态：运行正常。")

    result = run_query("当前运行状态正常吗", channel_type="api")

    assert result.card_payload is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `./.venv/bin/python -m pytest tests/runtime/test_control_plane.py -k "attaches_card_payload_for_private_channel or keeps_api_channel_without_card_payload" -q`
Expected: FAIL because the control plane does not yet add QA cards by channel.

- [ ] **Step 3: Add a helper that decorates runtime results for Feishu channels**

```python
from policy_runtime.runtime.presentation.qa_card import build_qa_card_payload


def _decorate_feishu_answer_card(result: RuntimeResult, *, channel_type: str) -> RuntimeResult:
    if channel_type not in {"private", "group"}:
        return result
    if result.card_payload is not None:
        return result
    try:
        result.card_payload = build_qa_card_payload(result, channel_type=channel_type)
    except Exception:
        return result
    return result
```

- [ ] **Step 4: Apply the decorator before returning successful QA results**

```python
result = RuntimeResult(...)
result = _decorate_feishu_answer_card(result, channel_type=channel_type)
_remember_focus_from_result(normalized_thread_id, decision, result)
return result
```

- [ ] **Step 5: Run the targeted tests to verify they pass**

Run: `./.venv/bin/python -m pytest tests/runtime/test_control_plane.py -k "attaches_card_payload_for_private_channel or keeps_api_channel_without_card_payload" -q`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add src/policy_runtime/runtime/control_plane/service.py tests/runtime/test_control_plane.py
git commit -m "feat: attach qa cards for feishu answers"
```

## Task 6: Verify Lark Delivery Prefers QA Cards End-To-End

**Files:**
- Modify: `tests/app/test_lark_route.py`
- Modify: `tests/pipeline/test_evidence_answer_pipeline.py`

- [ ] **Step 1: Write the failing Lark route QA card tests**

```python
def test_lark_message_event_sends_qa_card_when_runtime_returns_card_payload(monkeypatch):
    from policy_runtime.app.api.routes import lark as lark_route
    from policy_runtime.contracts.runtime import RuntimeResult

    monkeypatch.setenv("PI_LARK_VERIFICATION_TOKEN", "verification-token")
    sent = []

    class FakeLarkClient:
        def send_text(self, *args, **kwargs):
            raise AssertionError("text reply should not be sent")

        def send_card(self, receive_id, card, receive_id_type="chat_id"):
            sent.append((receive_id, card, receive_id_type))
            return {"message_id": "msg-card"}

    def fake_run_query(query: str, *, thread_id: str | None = None, channel_type: str = "api"):
        return RuntimeResult(
            answer=f"answer: {query}",
            card_payload={
                "header": {"title": {"tag": "plain_text", "content": "QA问答"}, "template": "blue"},
                "elements": [{"tag": "markdown", "content": "card body"}],
            },
            trace={},
        )

    monkeypatch.setattr(lark_route, "run_query", fake_run_query)
    monkeypatch.setattr(lark_route, "LarkClient", FakeLarkClient)
```

- [ ] **Step 2: Add the failing citation completeness pipeline test**

```python
def test_evidence_answer_pipeline_keeps_article_title_and_source_name_in_citations(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda *_args, **_kwargs: [_make_event_record()],
    )

    result = evidence_answer.execute_evidence_answer(
        query="坦桑尼亚最近有哪些博彩动态",
        answer_mode="briefing",
    )

    assert result.citations[0]["article_title"] == "Licensing notice"
    assert result.citations[0]["source_name"] == "Tanzania Gaming Board"
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `./.venv/bin/python -m pytest tests/app/test_lark_route.py -k qa_card tests/pipeline/test_evidence_answer_pipeline.py -k article_title_and_source_name -q`
Expected: FAIL because route coverage and citation completeness are not asserted yet.

- [ ] **Step 4: Update or normalize citation payload assembly**

```python
citations = [
    {
        "event_id": top.get("event_id", ""),
        "source_url": top.get("source_url", ""),
        "source_name": top.get("source_name", ""),
        "article_title": top.get("article_title", ""),
    }
]
```

- [ ] **Step 5: Complete the Lark route test assertions**

```python
assert sent == [
    (
        "oc_test_chat",
        {
            "header": {"title": {"tag": "plain_text", "content": "QA问答"}, "template": "blue"},
            "elements": [{"tag": "markdown", "content": "card body"}],
        },
        "chat_id",
    )
]
```

- [ ] **Step 6: Run the targeted tests to verify they pass**

Run: `./.venv/bin/python -m pytest tests/app/test_lark_route.py -k qa_card tests/pipeline/test_evidence_answer_pipeline.py -k article_title_and_source_name -q`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add tests/app/test_lark_route.py tests/pipeline/test_evidence_answer_pipeline.py src/policy_runtime/pipeline/synthesis/service.py src/policy_runtime/pipeline/synthesis/knowledge.py
git commit -m "test: cover qa card delivery and citation fields"
```

## Task 7: Run Full Verification And Push A Private Preview

**Files:**
- Modify: none
- Test: `tests/runtime/test_qa_card_renderer.py`
- Test: `tests/runtime/test_control_plane.py`
- Test: `tests/app/test_lark_route.py`
- Test: `tests/pipeline/test_evidence_answer_pipeline.py`

- [ ] **Step 1: Run the renderer and control-plane suite**

Run: `./.venv/bin/python -m pytest tests/runtime/test_qa_card_renderer.py tests/runtime/test_control_plane.py -q`
Expected: PASS

- [ ] **Step 2: Run the Lark and pipeline suite**

Run: `./.venv/bin/python -m pytest tests/app/test_lark_route.py tests/pipeline/test_evidence_answer_pipeline.py tests/pipeline/test_knowledge_answer_pipeline.py -q`
Expected: PASS

- [ ] **Step 3: Run the combined QA card regression suite**

Run: `./.venv/bin/python -m pytest tests/runtime/test_lark_ingress_service.py tests/runtime/test_qa_card_renderer.py tests/runtime/test_control_plane.py tests/app/test_lark_route.py tests/pipeline/test_evidence_answer_pipeline.py tests/pipeline/test_knowledge_answer_pipeline.py -q`
Expected: PASS

- [ ] **Step 4: Restart the local API and `lark-long` services**

Run:

```bash
kill "$(cat .run/runtime-api.pid)" "$(cat .run/lark-long.pid)" || true
nohup ./.venv/bin/python -m uvicorn policy_runtime.app.api.router:app --host 127.0.0.1 --port 8000 > .run/runtime-api.log 2>&1 & echo $! > .run/runtime-api.pid
nohup ./.venv/bin/policy-runtime lark-long > .run/lark-long.log 2>&1 & echo $! > .run/lark-long.pid
sleep 3
curl -s http://127.0.0.1:8000/health/live
```

Expected: `{"ok":true}`

- [ ] **Step 5: Push the real private preview example**

In Feishu private chat, send the real query:

```text
坦桑尼亚最近有哪些博彩动态
```

Expected:

- 返回 `QA问答` 卡片
- 标题为 `QA问答`
- 来源区存在新闻标题超链接或在缺链接时被隐藏

- [ ] **Step 6: Commit**

```bash
git add .
git commit -m "feat: enable qa answer cards for feishu qna"
```
