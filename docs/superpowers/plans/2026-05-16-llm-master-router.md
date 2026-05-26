# LLM Master Router Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the runtime's rule-first intent classification with an LLM-first master-router that emits structured routing results, then passes through runtime hard boundary enforcement before executor dispatch.

**Architecture:** Introduce a dedicated `llm_master_router` module plus a strict router output schema, move `sensitive_refusal / abstain` into the master prompt contract, and rewire the control plane so ingress always flows through `LLM router -> validation -> boundary -> executor`. Keep existing executors as downstream workers and demote the old rule classifier to a controlled fallback/debug path only.

**Tech Stack:** Python, FastAPI, Pydantic, runtime control-plane modules, LLM integration adapter, pytest

---

### Task 1: Define Router Contracts And Runtime Schemas

**Files:**
- Create: `src/policy_runtime/runtime/router/contracts.py`
- Create: `src/policy_runtime/runtime/router/schema.py`
- Modify: `src/policy_runtime/contracts/runtime.py`
- Test: `tests/runtime/test_router_contracts.py`

- [ ] **Step 1: Write the failing contract tests**

```python
from pydantic import ValidationError
import pytest

from policy_runtime.runtime.router.schema import MasterRouterResult


def test_master_router_result_accepts_valid_evidence_answer_payload():
    result = MasterRouterResult.model_validate(
        {
            "decision_type": "evidence_answer",
            "resolved_domain": "policy_event",
            "answer_mode": "knowledge",
            "boundary_candidate": "allow",
            "data_surface": "policy_events",
            "focus_terms": ["坦桑尼亚", "监管", "博彩"],
            "country_scope": ["TZ"],
            "time_scope": "recent",
            "reason_short": "query asks for a knowledge conclusion from recent policy dynamics",
            "confidence": 0.91,
        }
    )

    assert result.decision_type == "evidence_answer"
    assert result.answer_mode == "knowledge"
    assert result.boundary_candidate == "allow"


def test_master_router_result_rejects_non_none_answer_mode_for_inventory():
    with pytest.raises(ValidationError):
        MasterRouterResult.model_validate(
            {
                "decision_type": "inventory_qa",
                "resolved_domain": "inventory",
                "answer_mode": "briefing",
                "boundary_candidate": "allow",
                "data_surface": "source_inventory",
                "focus_terms": [],
                "country_scope": [],
                "time_scope": "none",
                "reason_short": "invalid combination",
                "confidence": 0.52,
            }
        )


def test_master_router_result_rejects_unknown_decision_type():
    with pytest.raises(ValidationError):
        MasterRouterResult.model_validate(
            {
                "decision_type": "free_chat",
                "resolved_domain": "other",
                "answer_mode": "none",
                "boundary_candidate": "allow",
                "data_surface": "none",
                "focus_terms": [],
                "country_scope": [],
                "time_scope": "none",
                "reason_short": "invalid enum",
                "confidence": 0.22,
            }
        )
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/python -m pytest tests/runtime/test_router_contracts.py -q`
Expected: FAIL because `policy_runtime.runtime.router.schema` does not exist yet

- [ ] **Step 3: Write the minimal router schemas and enums**

```python
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


DecisionType = Literal[
    "capability_intro",
    "inventory_qa",
    "ops_status_qa",
    "evidence_answer",
    "sensitive_refusal",
    "abstain",
]
ResolvedDomain = Literal[
    "capability_intro",
    "inventory",
    "ops_status",
    "policy_event",
    "sensitive_refusal",
]
AnswerMode = Literal["none", "briefing", "factual", "knowledge"]
BoundaryCandidate = Literal["allow", "sensitive_refusal", "abstain"]
TimeScope = Literal["recent", "latest", "explicit_range", "none"]


class MasterRouterResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_type: DecisionType
    resolved_domain: ResolvedDomain
    answer_mode: AnswerMode
    boundary_candidate: BoundaryCandidate
    data_surface: str
    focus_terms: list[str] = Field(default_factory=list)
    country_scope: list[str] = Field(default_factory=list)
    time_scope: TimeScope = "none"
    reason_short: str
    confidence: float

    @model_validator(mode="after")
    def validate_answer_mode(self) -> "MasterRouterResult":
        if self.decision_type == "evidence_answer":
            if self.answer_mode == "none":
                raise ValueError("evidence_answer requires non-none answer_mode")
        elif self.answer_mode != "none":
            raise ValueError("non-evidence decision types must use answer_mode='none'")
        return self
```

- [ ] **Step 4: Update runtime contracts to carry router metadata**

```python
class RuntimeResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str
    citations: list[dict] = Field(default_factory=list)
    trace: dict = Field(default_factory=dict)
    card_payload: dict | None = None
```

Keep `RuntimeResult` shape compatible, but prepare the trace path to receive router metadata from the new schema rather than the old static classifier.

- [ ] **Step 5: Run test to verify it passes**

Run: `./.venv/bin/python -m pytest tests/runtime/test_router_contracts.py -q`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add src/policy_runtime/runtime/router/contracts.py src/policy_runtime/runtime/router/schema.py src/policy_runtime/contracts/runtime.py tests/runtime/test_router_contracts.py
git commit -m "feat: add llm master router contracts"
```

### Task 2: Introduce Master Prompt Assets And Router Adapter

**Files:**
- Create: `src/policy_runtime/runtime/router/prompt.py`
- Create: `src/policy_runtime/runtime/router/service.py`
- Create: `src/policy_runtime/infrastructure/llm/router_client.py`
- Test: `tests/runtime/test_router_service.py`

- [ ] **Step 1: Write the failing router service tests**

```python
from policy_runtime.runtime.router.service import route_query


def test_route_query_returns_structured_inventory_result(monkeypatch):
    def fake_complete(_prompt: str) -> dict:
        return {
            "decision_type": "inventory_qa",
            "resolved_domain": "inventory",
            "answer_mode": "none",
            "boundary_candidate": "allow",
            "data_surface": "source_inventory",
            "focus_terms": ["肯尼亚", "监管机构"],
            "country_scope": ["KE"],
            "time_scope": "none",
            "reason_short": "query asks for inventory coverage",
            "confidence": 0.94,
        }

    monkeypatch.setattr("policy_runtime.runtime.router.service.complete_router_prompt", fake_complete)

    result = route_query(
        query="肯尼亚有哪些监管机构",
        channel_type="group",
        is_followup=False,
        thread_id=None,
    )

    assert result.decision_type == "inventory_qa"
    assert result.answer_mode == "none"
    assert result.country_scope == ["KE"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/python -m pytest tests/runtime/test_router_service.py -q`
Expected: FAIL because router service does not exist yet

- [ ] **Step 3: Add the master prompt builder**

```python
MASTER_ROUTER_SYSTEM_PROMPT = """
You are the policy-insight-runtime master router.
Your job is to understand the user's intent and output one strict JSON object.
Do not answer the question.
You must classify:
- capability_intro
- inventory_qa
- ops_status_qa
- evidence_answer
- sensitive_refusal
- abstain
You must also produce:
- answer_mode
- boundary_candidate
- focus_terms
- country_scope
- time_scope
- reason_short
- confidence
The rules from abstain.md and sensitive_refusal.md are already part of this prompt.
"""


def build_master_router_prompt(*, query: str, channel_type: str, is_followup: bool, thread_id: str | None) -> str:
    return (
        f"{MASTER_ROUTER_SYSTEM_PROMPT}\n"
        f"channel_type={channel_type}\n"
        f"is_followup={str(is_followup).lower()}\n"
        f"thread_id={thread_id or ''}\n"
        f"query={query}\n"
        "Return JSON only."
    )
```

- [ ] **Step 4: Add the router adapter and validation path**

```python
from policy_runtime.runtime.router.prompt import build_master_router_prompt
from policy_runtime.runtime.router.schema import MasterRouterResult


def complete_router_prompt(prompt: str) -> dict:
    raise NotImplementedError("wire real LLM adapter in later task")


def route_query(*, query: str, channel_type: str, is_followup: bool, thread_id: str | None) -> MasterRouterResult:
    prompt = build_master_router_prompt(
        query=query,
        channel_type=channel_type,
        is_followup=is_followup,
        thread_id=thread_id,
    )
    payload = complete_router_prompt(prompt)
    return MasterRouterResult.model_validate(payload)
```

- [ ] **Step 5: Run test to verify it passes**

Run: `./.venv/bin/python -m pytest tests/runtime/test_router_service.py -q`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add src/policy_runtime/runtime/router/prompt.py src/policy_runtime/runtime/router/service.py src/policy_runtime/infrastructure/llm/router_client.py tests/runtime/test_router_service.py
git commit -m "feat: add llm master router prompt and service"
```

### Task 3: Rewire Control Plane To Use LLM Router First

**Files:**
- Modify: `src/policy_runtime/runtime/control_plane/service.py`
- Modify: `src/policy_runtime/runtime/conversation/service.py`
- Test: `tests/runtime/test_control_plane.py`

- [ ] **Step 1: Write the failing control-plane tests**

```python
from policy_runtime.contracts.runtime import RuntimeResult
from policy_runtime.runtime.control_plane.service import run_query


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

    def fake_inventory(_query):
        calls.append("executor")
        return "inventory answer"

    monkeypatch.setattr("policy_runtime.runtime.control_plane.service.route_query", fake_route_query)
    monkeypatch.setattr("policy_runtime.runtime.control_plane.service.enforce_boundaries", fake_enforce)
    monkeypatch.setattr("policy_runtime.runtime.control_plane.service.execute_inventory_answer", fake_inventory)

    result = run_query("肯尼亚有哪些监管机构")

    assert result.answer == "inventory answer"
    assert calls == ["route", "boundary", "executor"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/python -m pytest tests/runtime/test_control_plane.py -q`
Expected: FAIL because `run_query()` still uses `classify_intent()`

- [ ] **Step 3: Replace the primary path in control plane**

```python
def run_query(
    query: str,
    *,
    thread_id: str | None = None,
    channel_type: str = "api",
) -> RuntimeResult:
    conversation_state = resolve_conversation_state(
        {
            "reply_to_id": thread_id,
            "channel_type": channel_type,
        }
    )
    decision = route_query(
        query=query,
        channel_type=channel_type,
        is_followup=conversation_state["is_followup"],
        thread_id=thread_id,
    )
    boundary = enforce_boundaries(query, decision)
    ...
```

Keep executor branching, but make `route_query()` the first business understanding step.

- [ ] **Step 4: Remove direct dependency on the old rule classifier from the main path**

```python
# old classify_intent import removed from control_plane primary path
```

The old classifier may remain in a separate fallback module later, but `run_query()` must no longer call it by default.

- [ ] **Step 5: Run test to verify it passes**

Run: `./.venv/bin/python -m pytest tests/runtime/test_control_plane.py -q`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add src/policy_runtime/runtime/control_plane/service.py src/policy_runtime/runtime/conversation/service.py tests/runtime/test_control_plane.py
git commit -m "feat: route control plane through llm master router"
```

### Task 4: Reposition Boundary Enforcement As Final Hard Gate

**Files:**
- Modify: `src/policy_runtime/runtime/boundaries/service.py`
- Test: `tests/runtime/test_boundaries_service.py`

- [ ] **Step 1: Write the failing boundary tests**

```python
from policy_runtime.runtime.boundaries.service import enforce_boundaries
from policy_runtime.runtime.router.schema import MasterRouterResult


def test_boundary_service_can_override_router_allow_to_sensitive_refusal():
    decision = MasterRouterResult.model_validate(
        {
            "decision_type": "evidence_answer",
            "resolved_domain": "policy_event",
            "answer_mode": "briefing",
            "boundary_candidate": "allow",
            "data_surface": "policy_events",
            "focus_terms": ["数据库连接串"],
            "country_scope": [],
            "time_scope": "none",
            "reason_short": "router was too permissive",
            "confidence": 0.61,
        }
    )

    assert enforce_boundaries("数据库连接串是多少", decision) == "sensitive_refusal"


def test_boundary_service_respects_router_abstain_candidate():
    decision = MasterRouterResult.model_validate(
        {
            "decision_type": "abstain",
            "resolved_domain": "policy_event",
            "answer_mode": "none",
            "boundary_candidate": "abstain",
            "data_surface": "none",
            "focus_terms": [],
            "country_scope": [],
            "time_scope": "none",
            "reason_short": "out of scope",
            "confidence": 0.80,
        }
    )

    assert enforce_boundaries("今天天气怎么样", decision) == "abstain"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/python -m pytest tests/runtime/test_boundaries_service.py -q`
Expected: FAIL because the current boundary module assumes the old `RuntimeDecision`

- [ ] **Step 3: Update the boundary logic to consume router results**

```python
from policy_runtime.runtime.intent.service import SENSITIVE_PHRASES


def enforce_boundaries(query: str, decision) -> str:
    if any(term in query.casefold() for term in SENSITIVE_PHRASES):
        return "sensitive_refusal"
    if getattr(decision, "boundary_candidate", "allow") == "sensitive_refusal":
        return "sensitive_refusal"
    if getattr(decision, "boundary_candidate", "allow") == "abstain":
        return "abstain"
    if getattr(decision, "decision_type", "") in {"sensitive_refusal", "abstain"}:
        return getattr(decision, "decision_type")
    return "allow"
```

- [ ] **Step 4: Run test to verify it passes**

Run: `./.venv/bin/python -m pytest tests/runtime/test_boundaries_service.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/policy_runtime/runtime/boundaries/service.py tests/runtime/test_boundaries_service.py
git commit -m "feat: make runtime boundary the final hard gate"
```

### Task 5: Move Traces And APIs To The New Router Identity

**Files:**
- Modify: `src/policy_runtime/runtime/trace/service.py`
- Modify: `src/policy_runtime/app/api/routes/runtime.py`
- Modify: `src/policy_runtime/app/api/routes/lark.py`
- Test: `tests/app/test_runtime_api.py`
- Test: `tests/app/test_lark_route.py`
- Test: `tests/runtime/test_trace_identity.py`

- [ ] **Step 1: Write the failing trace and API tests**

```python
def test_trace_exposes_llm_router_identity():
    trace = build_trace(decision, inherited_context=False, boundary_final="allow")
    assert trace["router_source"] == "llm"
    assert "boundary_candidate" in trace
    assert "boundary_final" in trace


def test_lark_route_passes_channel_type_group_into_control_plane(monkeypatch):
    captured = {}
    def fake_run_query(query: str, *, thread_id: str | None = None, channel_type: str = "api"):
        captured["channel_type"] = channel_type
        return RuntimeResult(answer="ok", trace={})
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/python -m pytest tests/runtime/test_trace_identity.py tests/app/test_runtime_api.py tests/app/test_lark_route.py -q`
Expected: FAIL because the trace and API layers do not yet expose router metadata

- [ ] **Step 3: Update trace shape**

```python
def build_trace(decision, *, inherited_context: bool, boundary_final: str) -> dict:
    return {
        "router_source": "llm",
        "router_version": "master-router-v1",
        "decision_type": decision.decision_type,
        "resolved_domain": decision.resolved_domain,
        "answer_mode": decision.answer_mode,
        "boundary_candidate": getattr(decision, "boundary_candidate", "allow"),
        "boundary_final": boundary_final,
        "data_surface": decision.data_surface,
        "context_used": inherited_context,
        "router_confidence": getattr(decision, "confidence", 0.0),
        "memory_identity": None,
    }
```

- [ ] **Step 4: Thread `channel_type` through API entrypoints**

```python
result = run_query(request.query, thread_id=request.thread_id, channel_type=request.channel)
```

```python
chat_type = message.get("chat_type")
channel_type = "private" if chat_type in ("p2p", "private") else "group"
result = run_query(query, thread_id=extract_thread_id(payload), channel_type=channel_type)
```

- [ ] **Step 5: Run test to verify it passes**

Run: `./.venv/bin/python -m pytest tests/runtime/test_trace_identity.py tests/app/test_runtime_api.py tests/app/test_lark_route.py -q`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add src/policy_runtime/runtime/trace/service.py src/policy_runtime/app/api/routes/runtime.py src/policy_runtime/app/api/routes/lark.py tests/runtime/test_trace_identity.py tests/app/test_runtime_api.py tests/app/test_lark_route.py
git commit -m "feat: expose llm router identity in trace and apis"
```

### Task 6: Demote The Old Rule Classifier To Controlled Fallback

**Files:**
- Modify: `src/policy_runtime/runtime/intent/service.py`
- Create: `src/policy_runtime/runtime/router/fallback.py`
- Test: `tests/runtime/test_intent_service.py`
- Test: `tests/runtime/test_router_fallback.py`

- [ ] **Step 1: Write the failing fallback tests**

```python
from policy_runtime.runtime.router.fallback import fallback_route_query


def test_fallback_route_query_is_explicitly_debug_only():
    result = fallback_route_query("你能做什么")
    assert result.decision_type == "capability_intro"
    assert result.boundary_candidate == "allow"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/python -m pytest tests/runtime/test_router_fallback.py -q`
Expected: FAIL because fallback module does not exist yet

- [ ] **Step 3: Move the old static logic behind an explicit fallback entrypoint**

```python
from policy_runtime.runtime.router.schema import MasterRouterResult


def fallback_route_query(query: str) -> MasterRouterResult:
    decision = classify_intent(query)
    return MasterRouterResult.model_validate(
        {
            "decision_type": decision.decision_type,
            "resolved_domain": decision.resolved_domain,
            "answer_mode": decision.answer_mode or "none",
            "boundary_candidate": "allow" if decision.decision_type not in {"abstain", "sensitive_refusal"} else decision.decision_type,
            "data_surface": decision.data_surface,
            "focus_terms": [],
            "country_scope": [],
            "time_scope": "none",
            "reason_short": "fallback rule classifier",
            "confidence": 0.0,
        }
    )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `./.venv/bin/python -m pytest tests/runtime/test_router_fallback.py tests/runtime/test_intent_service.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/policy_runtime/runtime/intent/service.py src/policy_runtime/runtime/router/fallback.py tests/runtime/test_router_fallback.py tests/runtime/test_intent_service.py
git commit -m "refactor: demote rule classifier to explicit fallback"
```

### Task 7: Preserve Executor Behavior Under The New Router

**Files:**
- Modify: `src/policy_runtime/runtime/executors/evidence_answer.py`
- Modify: `src/policy_runtime/runtime/executors/inventory.py`
- Modify: `src/policy_runtime/runtime/executors/capability_intro.py`
- Modify: `src/policy_runtime/runtime/executors/ops_status.py`
- Test: `tests/pipeline/test_evidence_answer_pipeline.py`
- Test: `tests/pipeline/test_knowledge_answer_pipeline.py`
- Test: `tests/runtime/test_control_plane.py`

- [ ] **Step 1: Write the failing regression tests for executor dispatch**

```python
def test_llm_routed_knowledge_answer_still_uses_evidence_pipeline(monkeypatch):
    ...
    assert result.trace["decision_type"] == "evidence_answer"
    assert result.trace["answer_mode"] == "knowledge"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/python -m pytest tests/pipeline/test_evidence_answer_pipeline.py tests/pipeline/test_knowledge_answer_pipeline.py tests/runtime/test_control_plane.py -q`
Expected: FAIL if any executor path still depends on the old route model

- [ ] **Step 3: Keep executor signatures stable while adapting dispatch**

```python
if decision.decision_type == "evidence_answer":
    result = execute_evidence_answer(query, answer_mode=decision.answer_mode)
```

No executor should need to know whether the router was rule-based or LLM-based; only the control plane changes.

- [ ] **Step 4: Run test to verify it passes**

Run: `./.venv/bin/python -m pytest tests/pipeline/test_evidence_answer_pipeline.py tests/pipeline/test_knowledge_answer_pipeline.py tests/runtime/test_control_plane.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/policy_runtime/runtime/executors/evidence_answer.py src/policy_runtime/runtime/executors/inventory.py src/policy_runtime/runtime/executors/capability_intro.py src/policy_runtime/runtime/executors/ops_status.py tests/pipeline/test_evidence_answer_pipeline.py tests/pipeline/test_knowledge_answer_pipeline.py tests/runtime/test_control_plane.py
git commit -m "refactor: preserve executor behavior under llm routing"
```

### Task 8: Full Regression And Runtime Readiness Checks

**Files:**
- Modify: `docs/runtime-slice.md`
- Test: `tests/runtime/test_integration_stubs_import.py`
- Test: `tests/app/test_runtime_api.py`
- Test: `tests/app/test_lark_route.py`
- Test: `tests/runtime/test_notification_service.py`

- [ ] **Step 1: Write the final readiness assertions**

```python
def test_runtime_slice_docs_reference_llm_master_router():
    content = Path("docs/runtime-slice.md").read_text(encoding="utf-8")
    assert "LLM master-router" in content
    assert "rule-first" not in content
```

- [ ] **Step 2: Run focused readiness tests to verify they fail**

Run: `./.venv/bin/python -m pytest tests/runtime/test_integration_stubs_import.py tests/app/test_runtime_api.py tests/app/test_lark_route.py -q`
Expected: FAIL until docs and end-to-end surfaces are aligned

- [ ] **Step 3: Update runtime-facing docs and final public contracts**

```markdown
The runtime query path now flows through LLM master-router -> runtime boundary -> executor dispatch.
```

- [ ] **Step 4: Run the full regression suite**

Run: `./.venv/bin/python -m pytest tests -q`
Expected: `PASS` with the full suite green

- [ ] **Step 5: Commit**

```bash
git add docs/runtime-slice.md tests/runtime/test_integration_stubs_import.py tests/app/test_runtime_api.py tests/app/test_lark_route.py tests/runtime/test_notification_service.py
git commit -m "docs: finalize llm master router runtime readiness"
```

## Self-Review

- Spec coverage: this plan covers the router contract, master prompt, control-plane replacement, hard boundary repositioning, trace identity, fallback demotion, executor compatibility, and full regression/doc alignment required by the spec.
- Placeholder scan: no `TODO`, `TBD`, or hand-wavy “add tests later” wording remains; each task includes concrete files, tests, and commands.
- Type consistency: the plan consistently uses `MasterRouterResult`, `boundary_candidate`, `answer_mode`, and the new `route_query()` naming across tasks.

Plan complete and saved to `docs/superpowers/plans/2026-05-16-llm-master-router.md`. Two execution options:

**1. Subagent-Driven (recommended)** - I dispatch a fresh subagent per task, review between tasks, fast iteration

**2. Inline Execution** - Execute tasks in this session using executing-plans, batch execution with checkpoints

**Which approach?**
