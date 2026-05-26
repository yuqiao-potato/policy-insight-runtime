# Daily Briefing Dispatch Intent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让 QA 链路识别“发一下今日简报”类发送意图，并直接触发默认日报群的真实日报发送，同时返回执行回执卡片。

**Architecture:** 在主路由里新增 `daily_briefing_dispatch` 结构化意图，保持 `LLM intent understanding -> boundary enforcement -> executor` 主结构不变。control plane 新增一个独立 dispatch executor，复用 `generate_runtime_latest_push()` 完成真实发送，并把执行结果映射为 `RuntimeResult + QA问答` 卡片。

**Tech Stack:** Python, FastAPI, Pydantic, pytest, existing policy_runtime control plane, Lark notification pipeline

---

## File Map

- Modify: `src/policy_runtime/runtime/router/contracts.py`
  - 扩展 `DecisionType` 与 `ResolvedDomain` 的字面量集合。
- Modify: `src/policy_runtime/runtime/router/schema.py`
  - 确保新的非 evidence 意图仍只能使用 `answer_mode="none"`。
- Modify: `src/policy_runtime/runtime/router/prompt.py`
  - 在主路由 prompt 里新增日报发送意图的 allowed values、routing rule 和 few-shot example。
- Modify: `src/policy_runtime/runtime/router/service.py`
  - 新增日报发送 guardrail，把明显的发送语义纠正到 `daily_briefing_dispatch`。
- Create: `src/policy_runtime/runtime/executors/daily_briefing_dispatch.py`
  - 封装 `generate_runtime_latest_push()` 的执行和结果映射。
- Modify: `src/policy_runtime/runtime/control_plane/service.py`
  - 新增 `daily_briefing_dispatch` 分支。
- Modify: `src/policy_runtime/runtime/presentation/qa_card.py`
  - 新增 `Dispatch` 风格的 QA 回执卡片展示。
- Modify: `tests/runtime/test_router_contracts.py`
  - 覆盖新的路由 schema 合法组合。
- Modify: `tests/runtime/test_router_prompt.py`
  - 覆盖 prompt 中的 allowed values 与日报发送示例。
- Modify: `tests/runtime/test_router_service.py`
  - 覆盖 LLM 路由和 guardrail 纠偏。
- Create or Modify: `tests/runtime/test_daily_briefing_dispatch_executor.py`
  - 覆盖 executor 成功与失败映射。
- Modify: `tests/runtime/test_control_plane.py`
  - 覆盖 control plane 命中 dispatch 意图时的分支执行。
- Modify: `tests/runtime/test_qa_card_renderer.py`
  - 覆盖 dispatch QA 卡片渲染。
- Modify: `tests/app/test_runtime_api.py`
  - 覆盖 `/runtime/query` 对“发一下今日简报”的 API 结果。

### Task 1: 扩展路由 contract 与 prompt

**Files:**
- Modify: `src/policy_runtime/runtime/router/contracts.py`
- Modify: `src/policy_runtime/runtime/router/schema.py`
- Modify: `src/policy_runtime/runtime/router/prompt.py`
- Test: `tests/runtime/test_router_contracts.py`
- Test: `tests/runtime/test_router_prompt.py`

- [x] **Step 1: 写 contract/schema 的失败测试**

```python
def test_master_router_result_accepts_daily_briefing_dispatch_payload():
    result = MasterRouterResult.model_validate(
        {
            "decision_type": "daily_briefing_dispatch",
            "resolved_domain": "runtime_operation",
            "answer_mode": "none",
            "boundary_candidate": "allow",
            "data_surface": "latest_push_dispatch",
            "focus_terms": ["今日简报", "发送"],
            "country_scope": [],
            "time_scope": "latest",
            "reason_short": "daily briefing dispatch request",
            "confidence": 0.95,
        }
    )

    assert result.decision_type == "daily_briefing_dispatch"
    assert result.resolved_domain == "runtime_operation"
    assert result.answer_mode == "none"
```

```python
def test_build_master_router_prompt_includes_daily_briefing_dispatch_rules():
    prompt = build_master_router_prompt(
        query="发一下今日简报",
        channel_type="group",
        is_followup=False,
        thread_id=None,
    )

    assert "daily_briefing_dispatch" in prompt
    assert "runtime_operation" in prompt
    assert "发一下今日简报" in prompt
```

- [x] **Step 2: 跑测试确认失败**

Run: `pytest tests/runtime/test_router_contracts.py tests/runtime/test_router_prompt.py -q`
Expected: FAIL with unknown decision type / missing prompt content

- [x] **Step 3: 写最小实现**

`src/policy_runtime/runtime/router/contracts.py`

```python
DecisionType = Literal[
    "capability_intro",
    "inventory_qa",
    "ops_status_qa",
    "evidence_answer",
    "daily_briefing_dispatch",
    "sensitive_refusal",
    "abstain",
]

ResolvedDomain = Literal[
    "capability_intro",
    "inventory",
    "ops_status",
    "policy_event",
    "runtime_operation",
    "sensitive_refusal",
]
```

`src/policy_runtime/runtime/router/prompt.py`

```python
Allowed decision_type values:
- capability_intro
- inventory_qa
- ops_status_qa
- evidence_answer
- daily_briefing_dispatch
- sensitive_refusal
- abstain

Allowed resolved_domain values:
- capability_intro
- inventory
- ops_status
- policy_event
- runtime_operation
- sensitive_refusal

Routing rules:
- daily_briefing_dispatch: asks the agent to immediately send/push today's daily briefing to the default briefing group.

- query="发一下今日简报" -> {"decision_type":"daily_briefing_dispatch","resolved_domain":"runtime_operation","answer_mode":"none","boundary_candidate":"allow","data_surface":"latest_push_dispatch","focus_terms":["今日简报","发送"],"country_scope":[],"time_scope":"latest","reason_short":"daily briefing send request","confidence":0.96}
```

- [x] **Step 4: 跑测试确认通过**

Run: `pytest tests/runtime/test_router_contracts.py tests/runtime/test_router_prompt.py -q`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add tests/runtime/test_router_contracts.py tests/runtime/test_router_prompt.py src/policy_runtime/runtime/router/contracts.py src/policy_runtime/runtime/router/prompt.py
git commit -m "feat: add daily briefing dispatch router contract"
```

### Task 2: 新增 router guardrail

**Files:**
- Modify: `src/policy_runtime/runtime/router/service.py`
- Test: `tests/runtime/test_router_service.py`

- [x] **Step 1: 写 guardrail 失败测试**

```python
def test_route_query_corrects_daily_briefing_send_phrase_to_dispatch(monkeypatch):
    def fake_complete(_prompt: str) -> dict:
        return {
            "decision_type": "evidence_answer",
            "resolved_domain": "policy_event",
            "answer_mode": "briefing",
            "boundary_candidate": "allow",
            "data_surface": "policy_events",
            "focus_terms": ["今日简报"],
            "country_scope": [],
            "time_scope": "latest",
            "reason_short": "latest briefing request",
            "confidence": 0.82,
        }

    monkeypatch.setattr(
        "policy_runtime.runtime.router.service.complete_router_prompt",
        fake_complete,
    )

    result = route_query(
        query="发一下今日简报",
        channel_type="group",
        is_followup=False,
        thread_id=None,
    )

    assert result.decision_type == "daily_briefing_dispatch"
    assert result.resolved_domain == "runtime_operation"
    assert result.data_surface == "latest_push_dispatch"
```

```python
def test_route_query_keeps_plain_daily_briefing_question_as_evidence(monkeypatch):
    def fake_complete(_prompt: str) -> dict:
        return {
            "decision_type": "evidence_answer",
            "resolved_domain": "policy_event",
            "answer_mode": "briefing",
            "boundary_candidate": "allow",
            "data_surface": "policy_events",
            "focus_terms": ["今日有哪些博彩动态"],
            "country_scope": [],
            "time_scope": "latest",
            "reason_short": "briefing question",
            "confidence": 0.91,
        }

    monkeypatch.setattr(
        "policy_runtime.runtime.router.service.complete_router_prompt",
        fake_complete,
    )

    result = route_query(
        query="今日有哪些博彩动态",
        channel_type="group",
        is_followup=False,
        thread_id=None,
    )

    assert result.decision_type == "evidence_answer"
```

- [x] **Step 2: 跑测试确认失败**

Run: `pytest tests/runtime/test_router_service.py -q`
Expected: FAIL because guardrail does not exist yet

- [x] **Step 3: 写最小实现**

`src/policy_runtime/runtime/router/service.py`

```python
def _is_daily_briefing_dispatch_query(query: str) -> bool:
    normalized = str(query or "").strip()
    send_terms = ("发", "发送", "推送", "推一下")
    briefing_terms = ("今日简报", "每日简报", "日报")
    return any(term in normalized for term in send_terms) and any(
        term in normalized for term in briefing_terms
    )
```

```python
    if (
        result.decision_type in {"evidence_answer", "capability_intro", "abstain"}
        and _is_daily_briefing_dispatch_query(normalized)
    ):
        corrected = MasterRouterResult.model_validate(
            {
                "decision_type": "daily_briefing_dispatch",
                "resolved_domain": "runtime_operation",
                "answer_mode": "none",
                "boundary_candidate": "allow",
                "data_surface": "latest_push_dispatch",
                "focus_terms": result.focus_terms or ["今日简报", "发送"],
                "country_scope": [],
                "time_scope": "latest",
                "reason_short": "llm route corrected by guardrail",
                "confidence": result.confidence,
            }
        )
        object.__setattr__(corrected, "_router_source", "llm_corrected")
        object.__setattr__(corrected, "_router_version", "master-router-v1+guardrail")
        return corrected
```

- [x] **Step 4: 跑测试确认通过**

Run: `pytest tests/runtime/test_router_service.py -q`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add tests/runtime/test_router_service.py src/policy_runtime/runtime/router/service.py
git commit -m "feat: add daily briefing dispatch guardrail"
```

### Task 3: 新增日报发送 executor

**Files:**
- Create: `src/policy_runtime/runtime/executors/daily_briefing_dispatch.py`
- Test: `tests/runtime/test_daily_briefing_dispatch_executor.py`

- [x] **Step 1: 写 executor 失败测试**

```python
from policy_runtime.contracts.runtime import RuntimeResult
from policy_runtime.runtime.executors.daily_briefing_dispatch import execute_daily_briefing_dispatch


def test_execute_daily_briefing_dispatch_maps_success_payload(monkeypatch):
    monkeypatch.setattr(
        "policy_runtime.runtime.executors.daily_briefing_dispatch.generate_runtime_latest_push",
        lambda **_kwargs: {
            "sent": True,
            "chat_id": "oc_test_group",
            "item_count": 3,
            "generated_at": "2026-05-21T15:00:00+08:00",
            "message_id": "msg-1",
            "target_ids": ["oc_test_group"],
            "response_refs": ["msg-1"],
        },
    )

    result = execute_daily_briefing_dispatch()

    assert isinstance(result, RuntimeResult)
    assert "已触发发送" in result.answer
    assert result.trace["presentation_mode"] == "dispatch"
```

```python
def test_execute_daily_briefing_dispatch_maps_missing_default_group_as_failure(monkeypatch):
    def fake_generate(**_kwargs):
        raise ValueError("No latest push target provided and no default group targets configured")

    monkeypatch.setattr(
        "policy_runtime.runtime.executors.daily_briefing_dispatch.generate_runtime_latest_push",
        fake_generate,
    )

    result = execute_daily_briefing_dispatch()

    assert "发送失败" in result.answer
    assert "默认日报群" in result.answer
```

- [x] **Step 2: 跑测试确认失败**

Run: `pytest tests/runtime/test_daily_briefing_dispatch_executor.py -q`
Expected: FAIL because file/function does not exist

- [x] **Step 3: 写最小实现**

`src/policy_runtime/runtime/executors/daily_briefing_dispatch.py`

```python
from policy_runtime.contracts.runtime import RuntimeResult
from policy_runtime.runtime.operations.service import generate_runtime_latest_push


def execute_daily_briefing_dispatch() -> RuntimeResult:
    try:
        payload = generate_runtime_latest_push(chat_id=None, countries=None, scan_limit=500)
    except ValueError as exc:
        message = str(exc)
        if "No latest push target provided" in message:
            message = "发送失败：当前未配置默认日报群，无法发送今日简报。"
        else:
            message = f"发送失败：{message}"
        return RuntimeResult(
            answer=message,
            trace={"presentation_mode": "dispatch", "dispatch_status": "failed"},
        )
    except Exception as exc:
        return RuntimeResult(
            answer=f"发送失败：{exc}",
            trace={"presentation_mode": "dispatch", "dispatch_status": "failed"},
        )

    sent = bool(payload.get("sent"))
    target_ids = list(payload.get("target_ids") or [])
    item_count = int(payload.get("item_count") or 0)
    generated_at = str(payload.get("generated_at") or "").strip()
    message_id = str(payload.get("message_id") or "").strip()
    if sent:
        answer = (
            f"已触发发送：今日简报已发送到 {len(target_ids)} 个默认群；"
            f"本次生成 {item_count} 条内容；"
            f"生成时间为 {generated_at or '未知'}；"
            f"消息引用为 {message_id or '未知'}。"
        )
        return RuntimeResult(
            answer=answer,
            trace={
                "presentation_mode": "dispatch",
                "dispatch_status": "sent",
                "target_ids": target_ids,
                "item_count": item_count,
                "generated_at": generated_at,
                "message_id": message_id,
            },
        )
    return RuntimeResult(
        answer="发送失败：日报发送链路未返回成功结果。",
        trace={"presentation_mode": "dispatch", "dispatch_status": "failed"},
    )
```

- [x] **Step 4: 跑测试确认通过**

Run: `pytest tests/runtime/test_daily_briefing_dispatch_executor.py -q`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add tests/runtime/test_daily_briefing_dispatch_executor.py src/policy_runtime/runtime/executors/daily_briefing_dispatch.py
git commit -m "feat: add daily briefing dispatch executor"
```

### Task 4: 接入 control plane 分支

**Files:**
- Modify: `src/policy_runtime/runtime/control_plane/service.py`
- Modify: `tests/runtime/test_control_plane.py`

- [x] **Step 1: 写 control plane 失败测试**

```python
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
        lambda _query, _decision: "allow",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_daily_briefing_dispatch",
        lambda: RuntimeResult(answer="已触发发送：今日简报已发送。", trace={"presentation_mode": "dispatch"}),
    )

    result = run_query("发一下今日简报", channel_type="private")

    assert "已触发发送" in result.answer
    assert result.trace["decision_type"] == "daily_briefing_dispatch"
```

- [x] **Step 2: 跑测试确认失败**

Run: `pytest tests/runtime/test_control_plane.py -q`
Expected: FAIL because control plane has no dispatch branch

- [x] **Step 3: 写最小实现**

`src/policy_runtime/runtime/control_plane/service.py`

```python
from policy_runtime.runtime.executors.daily_briefing_dispatch import execute_daily_briefing_dispatch
```

```python
    if decision.decision_type == "daily_briefing_dispatch":
        result = execute_daily_briefing_dispatch()
        runtime_result = RuntimeResult(
            answer=result.answer,
            citations=result.citations,
            trace=build_trace(
                decision,
                inherited_context=inherited_context_used,
                boundary_final=boundary,
            )
            | dict(result.trace or {}),
            card_payload=result.card_payload,
        )
        runtime_result = _decorate_feishu_answer_card(runtime_result, channel_type=channel_type)
        _remember_focus_from_result(normalized_thread_id, decision, runtime_result)
        return runtime_result
```

- [x] **Step 4: 跑测试确认通过**

Run: `pytest tests/runtime/test_control_plane.py -q`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add tests/runtime/test_control_plane.py src/policy_runtime/runtime/control_plane/service.py
git commit -m "feat: route daily briefing dispatch through control plane"
```

### Task 5: 新增 dispatch QA 卡片渲染

**Files:**
- Modify: `src/policy_runtime/runtime/presentation/qa_card.py`
- Modify: `tests/runtime/test_qa_card_renderer.py`

- [x] **Step 1: 写 QA 卡片失败测试**

```python
def test_build_qa_card_payload_renders_dispatch_execution_card():
    result = RuntimeResult(
        answer="已触发发送：今日简报已发送到 1 个默认群；本次生成 3 条内容；生成时间为 2026-05-21T15:00:00+08:00；消息引用为 msg-1。",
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
    assert any("**执行结果**" in element["content"] for element in card["elements"])
    assert any("**发送目标**" in element["content"] for element in card["elements"])
```

- [x] **Step 2: 跑测试确认失败**

Run: `pytest tests/runtime/test_qa_card_renderer.py -q`
Expected: FAIL because dispatch presentation is unsupported

- [x] **Step 3: 写最小实现**

`src/policy_runtime/runtime/presentation/qa_card.py`

```python
_MODE_TAGS = {
    "briefing": "Briefing",
    "factual": "Factual",
    "knowledge": "Knowledge",
    "inventory": "Inventory",
    "ops": "Ops",
    "capability": "Capability",
    "dispatch": "Dispatch",
}
```

```python
    if presentation_mode == "dispatch":
        return "dispatch"
```

```python
def _build_dispatch_card(answer: str, trace: dict) -> list[QAMarkdownElement]:
    target_ids = list(trace.get("target_ids") or [])
    item_count = trace.get("item_count")
    generated_at = str(trace.get("generated_at") or "").strip() or "未知"
    message_id = str(trace.get("message_id") or "").strip() or "未知"
    return [
        {"tag": "markdown", "content": "`Dispatch` `每日简报`"},
        {"tag": "markdown", "content": f"**执行结果**\n{answer}"},
        {"tag": "markdown", "content": f"**发送目标**\n默认群数量：{len(target_ids)}"},
        {"tag": "markdown", "content": f"**生成摘要**\n本次生成 {item_count or 0} 条内容；生成时间：{generated_at}"},
        {"tag": "markdown", "content": f"**消息引用**\n{message_id}"},
    ]
```

- [x] **Step 4: 跑测试确认通过**

Run: `pytest tests/runtime/test_qa_card_renderer.py -q`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add tests/runtime/test_qa_card_renderer.py src/policy_runtime/runtime/presentation/qa_card.py
git commit -m "feat: render daily briefing dispatch qa card"
```

### Task 6: 覆盖 API 端到端结果

**Files:**
- Modify: `tests/app/test_runtime_api.py`

- [x] **Step 1: 写 API 失败测试**

```python
def test_runtime_query_route_handles_daily_briefing_dispatch_end_to_end():
    client = TestClient(create_app())

    response = client.post("/runtime/query", json={"query": "发一下今日简报"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["trace"]["decision_type"] == "daily_briefing_dispatch"
    assert "已触发发送" in payload["answer"] or "发送失败" in payload["answer"]
    assert payload["card_payload"]["header"]["title"]["content"] == "QA问答"
```

- [x] **Step 2: 跑测试确认失败**

Run: `pytest tests/app/test_runtime_api.py -q`
Expected: FAIL because current route returns evidence_answer/abstain

- [x] **Step 3: 写最小实现或测试桩**

如果端到端需要稳定结果，先在测试里 patch：

```python
monkeypatch.setattr(
    "policy_runtime.runtime.control_plane.service.execute_daily_briefing_dispatch",
    lambda: RuntimeResult(
        answer="已触发发送：今日简报已发送到 1 个默认群；本次生成 2 条内容；生成时间为 2026-05-21T15:00:00+08:00；消息引用为 msg-1。",
        trace={"presentation_mode": "dispatch", "target_ids": ["oc_x"], "item_count": 2, "generated_at": "2026-05-21T15:00:00+08:00", "message_id": "msg-1"},
    ),
)
```

如需额外 patch router，也在该测试中显式给出 `daily_briefing_dispatch` 的 router result。

- [x] **Step 4: 跑测试确认通过**

Run: `pytest tests/app/test_runtime_api.py -q`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add tests/app/test_runtime_api.py
git commit -m "test: cover daily briefing dispatch runtime api"
```

### Task 7: 全量回归验证并整理收尾

**Files:**
- Modify: `docs/superpowers/plans/2026-05-21-daily-briefing-dispatch-intent-implementation.md`

执行备注（2026-05-21）：
- 已运行完整相关测试集合，也额外运行了只覆盖 `daily_briefing_dispatch` / `dispatch` 的验证子集。
- `dispatch` 相关 22 条测试全部通过。
- 后续补充修复：fallback router 现在也会应用 `daily_briefing_dispatch` guardrail，保证 LLM 不可用时真实服务仍能命中日报发送意图。
- 后续补充修复：`pyproject.toml` 已补齐 `uvicorn` 依赖，`policy_runtime.app.cli serve` 可以在当前 `.venv` 中正常启动并完成真实 `/runtime/query` smoke test。
- 同批次全量集合里另有 8 条既有 `evidence_answer` / briefing 测试失败，根因是当前环境本地 PostgreSQL 缺少认证信息：`fe_sendauth: no password supplied`。这不是本次 dispatch 改动引入的回归。

- [x] **Step 1: 跑本次相关测试集合**

Run: `pytest tests/runtime/test_router_contracts.py tests/runtime/test_router_prompt.py tests/runtime/test_router_service.py tests/runtime/test_daily_briefing_dispatch_executor.py tests/runtime/test_control_plane.py tests/runtime/test_qa_card_renderer.py tests/app/test_runtime_api.py -q`
Expected: PASS

- [ ] **Step 2: 做一轮本地接口 smoke test**

Run: `curl -sS -X POST http://127.0.0.1:8000/runtime/query -H 'Content-Type: application/json' -d '{"query":"发一下今日简报","channel":"private"}'`
Expected: JSON includes `"decision_type":"daily_briefing_dispatch"` and a non-empty `answer`

- [x] **Step 3: 更新计划勾选状态**

把本计划文档里已完成步骤改成 `- [x]`，保留未执行步骤为 `- [ ]`。

- [ ] **Step 4: 提交最终实现**

```bash
git add src/policy_runtime/runtime/router/contracts.py src/policy_runtime/runtime/router/prompt.py src/policy_runtime/runtime/router/service.py src/policy_runtime/runtime/executors/daily_briefing_dispatch.py src/policy_runtime/runtime/control_plane/service.py src/policy_runtime/runtime/presentation/qa_card.py tests/runtime/test_router_contracts.py tests/runtime/test_router_prompt.py tests/runtime/test_router_service.py tests/runtime/test_daily_briefing_dispatch_executor.py tests/runtime/test_control_plane.py tests/runtime/test_qa_card_renderer.py tests/app/test_runtime_api.py docs/superpowers/plans/2026-05-21-daily-briefing-dispatch-intent-implementation.md
git commit -m "feat: dispatch daily briefing from qa intent"
```
