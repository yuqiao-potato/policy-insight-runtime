# Policy Event Intent Subtype Router Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 给 `policy_event` 增加一个 LLM-first 的细分意图层，让 runtime 能区分 `tax / license / advertising_compliance / governance_market / other_policy`，同时尽量不影响现有准确答案和稳定分支。

**Architecture:** 保留当前 `LLM intent understanding -> boundary enforcement -> executor` 主结构，只在 `evidence_answer` 里新增 `policy_subtype` 作为软路由信号。第一阶段只做 shadow mode 和 trace 记录，不改变可见答案；第二阶段才把 subtype 用到检索与排序里。

**Tech Stack:** Python, Pydantic, pytest, runtime router, evidence retrieval/ranking, existing control plane

---

## File Map

- Modify: `src/policy_runtime/runtime/router/schema.py`
  - Add `policy_subtype` to the master router result model and keep validation strict.
- Modify: `src/policy_runtime/runtime/router/prompt.py`
  - Teach the master prompt to emit the new policy-event subtype.
- Modify: `src/policy_runtime/runtime/router/service.py`
  - Preserve and propagate the subtype through LLM, rescue prompt, fallback, and guardrails.
- Modify: `src/policy_runtime/runtime/control_plane/service.py`
  - Carry the subtype into trace and keep executor dispatch unchanged.
- Modify: `src/policy_runtime/runtime/trace/service.py`
  - Add subtype fields into runtime trace.
- Modify: `src/policy_runtime/runtime/executors/evidence_answer.py`
  - Pass subtype into retrieval and keep synthesis stable in phase 1.
- Modify: `src/policy_runtime/pipeline/evidence/retrieve.py`
  - Accept subtype as a soft retrieval hint.
- Modify: `src/policy_runtime/pipeline/evidence/rank.py`
  - Prefer subtype-matching candidates when ranking policy evidence.
- Possibly modify: `src/policy_runtime/pipeline/synthesis/service.py`
  - Only if phase 2 needs subtype-aware framing; not required for phase 1.
- Modify: `tests/runtime/test_router_service.py`
  - Cover subtype emission and fallback behavior.
- Modify: `tests/runtime/test_router_prompt.py`
  - Cover prompt instructions for subtype selection.
- Modify: `tests/runtime/test_control_plane.py`
  - Cover trace propagation without changing visible answers.
- Modify: `tests/pipeline/test_evidence_answer_pipeline.py`
  - Cover retrieval/ranking preference without changing answer modes.
- Modify: `tests/runtime/test_intent_service.py`
  - Keep coarse top-level classification stable.

## Task 1: Add policy subtype to the router contract

**Files:**
- Modify: `src/policy_runtime/runtime/router/schema.py`
- Test: `tests/runtime/test_router_service.py`

- [ ] **Step 1: Write the failing validation test**

```python
from pydantic import ValidationError

from policy_runtime.runtime.router.schema import MasterRouterResult


def test_master_router_result_accepts_policy_event_subtype():
    result = MasterRouterResult.model_validate(
        {
            "decision_type": "evidence_answer",
            "resolved_domain": "policy_event",
            "answer_mode": "briefing",
            "boundary_candidate": "allow",
            "data_surface": "policy_events",
            "policy_subtype": "license",
            "focus_terms": ["坦桑尼亚", "牌照"],
            "country_scope": ["TZ"],
            "time_scope": "recent",
            "reason_short": "license-related policy event",
            "confidence": 0.93,
        }
    )

    assert result.policy_subtype == "license"


def test_master_router_result_rejects_unknown_policy_subtype():
    with pytest.raises(ValidationError):
        MasterRouterResult.model_validate(
            {
                "decision_type": "evidence_answer",
                "resolved_domain": "policy_event",
                "answer_mode": "briefing",
                "boundary_candidate": "allow",
                "data_surface": "policy_events",
                "policy_subtype": "not_a_real_subtype",
                "focus_terms": ["坦桑尼亚"],
                "country_scope": ["TZ"],
                "time_scope": "recent",
                "reason_short": "invalid subtype",
                "confidence": 0.5,
            }
        )
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/runtime/test_router_service.py -q`
Expected: FAIL because `policy_subtype` is not yet part of the schema.

- [ ] **Step 3: Write the minimal schema change**

```python
PolicyEventSubtype = Literal["tax", "license", "advertising_compliance", "governance_market", "other_policy"]


class MasterRouterResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_type: DecisionType
    resolved_domain: ResolvedDomain
    answer_mode: AnswerMode
    boundary_candidate: BoundaryCandidate
    data_surface: str
    policy_subtype: PolicyEventSubtype | None = None
    focus_terms: list[str] = Field(default_factory=list)
    country_scope: list[str] = Field(default_factory=list)
    time_scope: TimeScope = "none"
    reason_short: str
    confidence: float
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/runtime/test_router_service.py -q`
Expected: PASS.

## Task 2: Teach the master router prompt to emit subtype

**Files:**
- Modify: `src/policy_runtime/runtime/router/prompt.py`
- Test: `tests/runtime/test_router_prompt.py`

- [ ] **Step 1: Write the failing prompt test**

```python
from policy_runtime.runtime.router.prompt import build_master_router_prompt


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
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/runtime/test_router_prompt.py -q`
Expected: FAIL because subtype guidance is missing.

- [ ] **Step 3: Add the minimal prompt guidance**

```python
MASTER_ROUTER_SYSTEM_PROMPT = """
...
When decision_type is evidence_answer and resolved_domain is policy_event, also set policy_subtype to one of:
tax | license | advertising_compliance | governance_market | other_policy
...
"""
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/runtime/test_router_prompt.py -q`
Expected: PASS.

## Task 3: Propagate subtype through router/service and trace

**Files:**
- Modify: `src/policy_runtime/runtime/router/service.py`
- Modify: `src/policy_runtime/runtime/control_plane/service.py`
- Modify: `src/policy_runtime/runtime/trace/service.py`
- Test: `tests/runtime/test_router_service.py`
- Test: `tests/runtime/test_control_plane.py`

- [ ] **Step 1: Write the failing propagation tests**

```python
def test_route_query_preserves_policy_subtype_from_llm(monkeypatch):
    def fake_complete(_prompt: str) -> dict:
        return {
            "decision_type": "evidence_answer",
            "resolved_domain": "policy_event",
            "answer_mode": "briefing",
            "boundary_candidate": "allow",
            "data_surface": "policy_events",
            "policy_subtype": "license",
            "focus_terms": ["坦桑尼亚", "牌照"],
            "country_scope": ["TZ"],
            "time_scope": "recent",
            "reason_short": "license policy event",
            "confidence": 0.94,
        }

    monkeypatch.setattr("policy_runtime.runtime.router.service.complete_router_prompt", fake_complete)

    result = route_query(
        query="坦桑尼亚最近有哪些博彩动态",
        channel_type="private",
        is_followup=False,
        thread_id=None,
    )

    assert result.policy_subtype == "license"
```

```python
def test_run_query_carries_policy_subtype_into_trace(monkeypatch):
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

    ...
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/runtime/test_router_service.py tests/runtime/test_control_plane.py -q`
Expected: FAIL because subtype is not yet propagated.

- [ ] **Step 3: Thread subtype through the control plane**

```python
def build_trace(...):
    ...
    return {
        ...
        "policy_subtype": getattr(decision, "policy_subtype", None),
        "policy_subtype_source": getattr(decision, "_policy_subtype_source", "llm"),
    }
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/runtime/test_router_service.py tests/runtime/test_control_plane.py -q`
Expected: PASS.

## Task 4: Use subtype as a soft evidence retrieval hint

**Files:**
- Modify: `src/policy_runtime/runtime/executors/evidence_answer.py`
- Modify: `src/policy_runtime/pipeline/evidence/retrieve.py`
- Modify: `src/policy_runtime/pipeline/evidence/rank.py`
- Test: `tests/pipeline/test_evidence_answer_pipeline.py`

- [ ] **Step 1: Write the failing pipeline test**

```python
def test_evidence_answer_prefers_license_candidates_when_policy_subtype_is_license(monkeypatch):
    events = [
        {"event_id": "evt-tax", "country": "尼日利亚", "title": "VAT update", "summary": "税务调整", "published_at": "2026-05-21T10:00:00Z"},
        {"event_id": "evt-license", "country": "尼日利亚", "title": "License suspension", "summary": "牌照暂停", "published_at": "2026-05-22T10:00:00Z"},
    ]
    ...
    assert result.citations[0]["event_id"] == "evt-license"
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/pipeline/test_evidence_answer_pipeline.py -q`
Expected: FAIL because ranking does not know about subtype yet.

- [ ] **Step 3: Add the minimal retrieval/ranking hint**

```python
def retrieve_candidate_events(..., policy_subtype: str | None = None):
    ...

def rank_events(..., policy_subtype: str | None = None):
    ...
```

```python
if policy_subtype == "license":
    # prefer license-like summaries before generic policy events
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/pipeline/test_evidence_answer_pipeline.py -q`
Expected: PASS.

## Task 5: Keep existing stable answers unchanged

**Files:**
- Modify: `tests/runtime/test_intent_service.py`
- Modify: `tests/runtime/test_router_service.py`
- Modify: `tests/pipeline/test_evidence_answer_pipeline.py`

- [ ] **Step 1: Add regression tests for stable branches**

```python
def test_classify_briefing_question_still_routes_to_evidence_answer():
    decision = classify_intent("坦桑尼亚最近有哪些博彩动态")
    assert decision.decision_type == "evidence_answer"


def test_route_query_fallback_still_handles_ops_status_without_policy_subtype_noise(monkeypatch):
    ...
```

- [ ] **Step 2: Run the regression tests**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/runtime/test_intent_service.py tests/runtime/test_router_service.py tests/pipeline/test_evidence_answer_pipeline.py -q`
Expected: PASS.

## Task 6: Shadow-mode verification and commit

**Files:**
- Modify: `tests/runtime/test_control_plane.py`
- Possibly add: `tests/runtime/test_policy_event_subtype_shadow.py`

- [ ] **Step 1: Write a shadow-mode test**

```python
def test_policy_subtype_is_recorded_but_does_not_change_answer_mode(monkeypatch):
    ...
    assert result.answer.startswith("围绕")
    assert result.trace["policy_subtype"] == "license"
```

- [ ] **Step 2: Run the full target test slice**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/runtime/test_router_service.py tests/runtime/test_router_prompt.py tests/runtime/test_control_plane.py tests/runtime/test_intent_service.py tests/pipeline/test_evidence_answer_pipeline.py -q`
Expected: PASS.

- [ ] **Step 3: Commit**

```bash
cd /Users/yuqiao/policy-insight-runtime
git add src/policy_runtime/runtime/router/schema.py src/policy_runtime/runtime/router/prompt.py src/policy_runtime/runtime/router/service.py src/policy_runtime/runtime/control_plane/service.py src/policy_runtime/runtime/trace/service.py src/policy_runtime/runtime/executors/evidence_answer.py src/policy_runtime/pipeline/evidence/retrieve.py src/policy_runtime/pipeline/evidence/rank.py tests/runtime/test_router_service.py tests/runtime/test_router_prompt.py tests/runtime/test_control_plane.py tests/runtime/test_intent_service.py tests/pipeline/test_evidence_answer_pipeline.py
git commit -m "feat: add policy event intent subtype routing"
```
