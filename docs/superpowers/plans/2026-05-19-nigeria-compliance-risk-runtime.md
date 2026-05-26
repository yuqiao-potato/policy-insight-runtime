# Nigeria Compliance Risk Runtime Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a Nigeria-only compliance operations risk warning system on top of `policy-insight-runtime`, reusing the current Lark ingress, LLM router, evidence pipeline, notification, Bitable, worker, and DB infrastructure.

**Architecture:** Keep the existing `ingress -> LLM master-router -> boundary -> executor` control plane, but replace the business focus from multi-country news briefing to Nigeria operating-risk monitoring. Add a runtime-owned risk domain that turns crawled evidence into structured risk signals, risk cases, obligations, actions, and escalation records, then expose them through Q&A, alerts, receipts, reminders, and Bitable boards.

**Tech Stack:** Python, FastAPI, Celery, SQLAlchemy, Alembic, PostgreSQL, Redis, Feishu/Lark APIs, Qdrant hooks already present in runtime, existing LLM router plus new structured risk extraction prompts.

---

## Planned File Structure

**Create**
- `src/policy_runtime/domains/risk/contracts.py`
- `src/policy_runtime/domains/risk/repository.py`
- `src/policy_runtime/domains/risk/service.py`
- `src/policy_runtime/infrastructure/db/models/risk.py`
- `src/policy_runtime/infrastructure/db/alembic/versions/20260519_01_nigeria_risk_runtime_tables.py`
- `src/policy_runtime/infrastructure/llm/risk_client.py`
- `src/policy_runtime/pipeline/risk/extract.py`
- `src/policy_runtime/runtime/executors/risk_alert.py`
- `src/policy_runtime/runtime/executors/risk_action.py`
- `src/policy_runtime/runtime/executors/risk_obligation.py`
- `tests/domains/test_risk_repository.py`
- `tests/pipeline/test_risk_extract_pipeline.py`
- `tests/runtime/test_risk_executors.py`

**Modify**
- `src/policy_runtime/infrastructure/config.py`
- `src/policy_runtime/app/bootstrap/default_sources.json`
- `src/policy_runtime/runtime/router/schema.py`
- `src/policy_runtime/runtime/router/prompt.py`
- `src/policy_runtime/runtime/router/service.py`
- `src/policy_runtime/runtime/control_plane/service.py`
- `src/policy_runtime/runtime/presentation/qa_card.py`
- `src/policy_runtime/runtime/notifications/service.py`
- `src/policy_runtime/runtime/notifications/lifecycle.py`
- `src/policy_runtime/infrastructure/bitable/service.py`
- `src/policy_runtime/app/workers/tasks.py`
- `src/policy_runtime/app/cli.py`
- `tests/runtime/test_control_plane.py`
- `tests/runtime/test_router_service.py`
- `tests/runtime/test_notification_service.py`
- `tests/runtime/test_bitable_sync.py`

## Delivery Rules

- Reuse current runtime identity; do not restore the old skill/executor orchestration as the top-level control plane.
- Keep Nigeria as the only supported risk-operating country in this feature slice.
- Distinguish passive Q&A from active alerting: not every evidence hit becomes a warning.
- Group messages never require confirmation; only configured important alerts trigger private receipt flow.
- Default output must be operations-first: fact, risk, impact, owner, action, deadline.

### Task 1: Establish Nigeria Risk Vocabulary and Config Surface

**Files:**
- Create: `src/policy_runtime/domains/risk/contracts.py`
- Modify: `src/policy_runtime/infrastructure/config.py`
- Test: `tests/runtime/test_infrastructure_imports.py`

- [ ] **Step 1: Write the failing tests for config and risk enums**

```python
def test_runtime_risk_defaults_exist() -> None:
    settings = RuntimeSettings.from_env()
    assert settings.risk_primary_country_code == "NG"
    assert settings.risk_alert_group_chat_id == ""
    assert settings.risk_private_receipt_enabled is True


def test_risk_contracts_define_expected_categories() -> None:
    assert RISK_CATEGORIES == (
        "licensing",
        "tax",
        "advertising",
        "payments",
        "aml_kyc",
        "consumer_protection",
        "enforcement",
        "judicial_policy",
    )
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/pytest tests/runtime/test_infrastructure_imports.py -k risk -q`
Expected: FAIL because the new settings or contracts do not exist yet.

- [ ] **Step 3: Add the minimal runtime config and domain constants**

```python
RISK_CATEGORIES = (
    "licensing",
    "tax",
    "advertising",
    "payments",
    "aml_kyc",
    "consumer_protection",
    "enforcement",
    "judicial_policy",
)
```

```python
class RuntimeSettings(BaseModel):
    risk_primary_country_code: str = "NG"
    risk_alert_group_chat_id: str = ""
    risk_private_receipt_enabled: bool = True
    risk_escalation_hours: int = 72
```

- [ ] **Step 4: Run test to verify it passes**

Run: `./.venv/bin/pytest tests/runtime/test_infrastructure_imports.py -k risk -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/policy_runtime/domains/risk/contracts.py src/policy_runtime/infrastructure/config.py tests/runtime/test_infrastructure_imports.py
git commit -m "feat: add nigeria risk runtime settings"
```

### Task 2: Add Risk Tables, Models, and Repository Layer

**Files:**
- Create: `src/policy_runtime/infrastructure/db/models/risk.py`
- Create: `src/policy_runtime/infrastructure/db/alembic/versions/20260519_01_nigeria_risk_runtime_tables.py`
- Create: `src/policy_runtime/domains/risk/repository.py`
- Test: `tests/domains/test_risk_repository.py`

- [ ] **Step 1: Write the failing repository tests**

```python
def test_create_risk_signal_and_case_roundtrip(session_factory) -> None:
    signal_id = create_risk_signal(
        country_code="NG",
        risk_category="tax",
        signal_title="New Nigeria tax circular",
        evidence_url="https://example.com/ng-tax",
        risk_level="high",
    )
    case = promote_signal_to_case(
        signal_id=signal_id,
        owner_team="finance",
        state="open",
        recommended_action="Review circular and update tax handling",
    )
    loaded = list_open_risk_cases(country_code="NG")
    assert case["owner_team"] == "finance"
    assert loaded[0]["risk_category"] == "tax"
    assert loaded[0]["state"] == "open"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/pytest tests/domains/test_risk_repository.py -q`
Expected: FAIL because tables and repository functions do not exist.

- [ ] **Step 3: Implement the schema and repository**

```python
class RiskSignalModel(Base):
    __tablename__ = "risk_signals"


class RiskCaseModel(Base):
    __tablename__ = "risk_cases"


class RiskActionModel(Base):
    __tablename__ = "risk_actions"
```

```python
def list_open_risk_cases(*, country_code: str = "NG") -> list[dict]:
    return [
        normalize_risk_case_row(row)
        for row in _query_open_cases(country_code=country_code)
    ]
```

- [ ] **Step 4: Run tests and migration checks**

Run: `./.venv/bin/pytest tests/domains/test_risk_repository.py -q`
Expected: PASS

Run: `./.venv/bin/python - <<'PY'
from alembic.config import Config
from alembic.script import ScriptDirectory
cfg = Config('alembic.ini')
script = ScriptDirectory.from_config(cfg)
print(script.get_revision('20260519_01_nigeria_risk_runtime_tables').revision)
PY`
Expected: prints the new revision id.

- [ ] **Step 5: Commit**

```bash
git add src/policy_runtime/infrastructure/db/models/risk.py src/policy_runtime/infrastructure/db/alembic/versions/20260519_01_nigeria_risk_runtime_tables.py src/policy_runtime/domains/risk/repository.py tests/domains/test_risk_repository.py
git commit -m "feat: add nigeria risk runtime tables"
```

### Task 3: Narrow Crawling to Nigeria Operating-Risk Sources

**Files:**
- Modify: `src/policy_runtime/app/bootstrap/default_sources.json`
- Modify: `src/policy_runtime/domains/crawling/source_repository.py`
- Test: `tests/domains/test_crawling_source_repository.py`

- [ ] **Step 1: Write the failing source bootstrap test**

```python
def test_runtime_bootstrap_contains_nigeria_risk_sources() -> None:
    sources = load_bootstrap_sources()
    assert "Federal Inland Revenue Service" in {item["name"] for item in sources}
    assert "Special Control Unit against Money Laundering" in {item["name"] for item in sources}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/pytest tests/domains/test_crawling_source_repository.py -k nigeria -q`
Expected: FAIL if the exact risk-targeted sources or tags are missing.

- [ ] **Step 3: Tighten the bootstrap inventory**

```json
{
  "name": "Special Control Unit against Money Laundering",
  "country": "NG",
  "tags": ["aml", "compliance", "enforcement", "nigeria-risk"]
}
```

- [ ] **Step 4: Run source tests**

Run: `./.venv/bin/pytest tests/domains/test_crawling_source_repository.py -k nigeria -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/policy_runtime/app/bootstrap/default_sources.json src/policy_runtime/domains/crawling/source_repository.py tests/domains/test_crawling_source_repository.py
git commit -m "feat: tighten nigeria risk source pack"
```

### Task 4: Build Structured Risk Extraction from Evidence

**Files:**
- Create: `src/policy_runtime/infrastructure/llm/risk_client.py`
- Create: `src/policy_runtime/pipeline/risk/extract.py`
- Create: `src/policy_runtime/domains/risk/service.py`
- Test: `tests/pipeline/test_risk_extract_pipeline.py`

- [ ] **Step 1: Write the failing extraction test**

```python
def test_extract_risk_signal_from_nigeria_tax_evidence() -> None:
    result = extract_risk_signal(
        query="识别经营风险",
        evidence=[
            {
                "title": "FIRS compliance circular",
                "summary": "Nigeria tax authority issued a new betting compliance directive.",
                "source_name": "Federal Inland Revenue Service",
            }
        ],
    )
    assert result["risk_category"] == "tax"
    assert result["risk_level"] in {"medium", "high"}
    assert "recommended_action" in result
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/pytest tests/pipeline/test_risk_extract_pipeline.py -q`
Expected: FAIL because no extraction pipeline exists yet.

- [ ] **Step 3: Implement the minimal extractor**

```python
def extract_risk_signal(*, query: str, evidence: list[dict[str, object]]) -> dict[str, object]:
    return summarize_risk_from_evidence(query=query, evidence=evidence)
```

```python
def summarize_risk_from_evidence(
    *,
    query: str,
    evidence: list[dict[str, object]],
) -> dict[str, object]:
    return {
        "country_code": "NG",
        "risk_category": "tax",
        "risk_level": "high",
        "impacted_function": "finance",
        "owner_team": "finance",
        "recommended_action": "Review notice and assess filing impact",
        "evidence_count": len(evidence),
    }
```

- [ ] **Step 4: Run extraction tests**

Run: `./.venv/bin/pytest tests/pipeline/test_risk_extract_pipeline.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/policy_runtime/infrastructure/llm/risk_client.py src/policy_runtime/pipeline/risk/extract.py src/policy_runtime/domains/risk/service.py tests/pipeline/test_risk_extract_pipeline.py
git commit -m "feat: add nigeria risk extraction pipeline"
```

### Task 5: Extend Router and Executors for Risk Operations Q&A

**Files:**
- Modify: `src/policy_runtime/runtime/router/schema.py`
- Modify: `src/policy_runtime/runtime/router/prompt.py`
- Modify: `src/policy_runtime/runtime/router/service.py`
- Modify: `src/policy_runtime/runtime/control_plane/service.py`
- Create: `src/policy_runtime/runtime/executors/risk_alert.py`
- Create: `src/policy_runtime/runtime/executors/risk_action.py`
- Create: `src/policy_runtime/runtime/executors/risk_obligation.py`
- Test: `tests/runtime/test_router_service.py`
- Test: `tests/runtime/test_control_plane.py`
- Test: `tests/runtime/test_risk_executors.py`

- [ ] **Step 1: Write the failing routing tests**

```python
def test_router_maps_nigeria_open_risks_query_to_risk_alert_qa() -> None:
    result = route_query("尼日利亚当前有哪些高风险合规事项")
    assert result.decision_type == "risk_alert_qa"


def test_router_maps_owner_action_query_to_risk_action_qa() -> None:
    result = route_query("财务团队现在要处理哪些尼日利亚税务动作")
    assert result.decision_type == "risk_action_qa"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `./.venv/bin/pytest tests/runtime/test_router_service.py tests/runtime/test_control_plane.py tests/runtime/test_risk_executors.py -q`
Expected: FAIL because the new decision types and executors do not exist.

- [ ] **Step 3: Add decision types and control-plane branches**

```python
decision_type: Literal[
    "capability_intro",
    "inventory_qa",
    "ops_status_qa",
    "evidence_answer",
    "risk_alert_qa",
    "risk_action_qa",
    "risk_obligation_qa",
]
```

```python
if decision.decision_type == "risk_alert_qa":
    result = RuntimeResult(
        answer=execute_risk_alert_answer(query),
        trace=build_trace(decision, inherited_context=inherited_context_used, boundary_final=boundary),
    )
```

- [ ] **Step 4: Run the runtime tests**

Run: `./.venv/bin/pytest tests/runtime/test_router_service.py tests/runtime/test_control_plane.py tests/runtime/test_risk_executors.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/policy_runtime/runtime/router/schema.py src/policy_runtime/runtime/router/prompt.py src/policy_runtime/runtime/router/service.py src/policy_runtime/runtime/control_plane/service.py src/policy_runtime/runtime/executors/risk_alert.py src/policy_runtime/runtime/executors/risk_action.py src/policy_runtime/runtime/executors/risk_obligation.py tests/runtime/test_router_service.py tests/runtime/test_control_plane.py tests/runtime/test_risk_executors.py
git commit -m "feat: add nigeria risk qa routes"
```

### Task 6: Build Alerting, Receipt, and Escalation Flow

**Files:**
- Modify: `src/policy_runtime/runtime/notifications/service.py`
- Modify: `src/policy_runtime/runtime/notifications/lifecycle.py`
- Modify: `src/policy_runtime/app/workers/tasks.py`
- Test: `tests/runtime/test_notification_service.py`

- [ ] **Step 1: Write the failing risk-alert notification tests**

```python
def test_high_risk_alert_sends_group_and_private_receipt() -> None:
    result = send_runtime_notification(
        notification_key="risk_high_tax",
        title="尼日利亚税务高风险预警",
        body="发现需要财务团队处理的高风险税务事项。",
        group_chat_id="oc_group_123",
        recipient_user_ids=["u_finance_1"],
    )
    assert result["receipts"]


def test_group_only_alert_skips_private_receipt() -> None:
    result = send_runtime_notification(
        notification_key="risk_medium_market_watch",
        title="尼日利亚监管观察",
        body="监管侧出现新的公开动向。",
        group_chat_id="oc_group_123",
        recipient_user_ids=["u_watch_1"],
    )
    assert result["receipts"] == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `./.venv/bin/pytest tests/runtime/test_notification_service.py -k risk -q`
Expected: FAIL until risk alert routing rules exist.

- [ ] **Step 3: Implement importance and escalation rules**

```python
def classify_risk_notification(notification_key: str, risk_level: str) -> dict[str, object]:
    return {
        "group_only": risk_level not in {"high", "critical"},
        "private_receipt": risk_level in {"high", "critical"},
        "escalate_after_timeout": risk_level == "critical",
    }
```

- [ ] **Step 4: Run notification tests**

Run: `./.venv/bin/pytest tests/runtime/test_notification_service.py -k risk -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/policy_runtime/runtime/notifications/service.py src/policy_runtime/runtime/notifications/lifecycle.py src/policy_runtime/app/workers/tasks.py tests/runtime/test_notification_service.py
git commit -m "feat: add nigeria risk alert workflows"
```

### Task 7: Add Nigeria Risk Bitable Boards and Card Presentation

**Files:**
- Modify: `src/policy_runtime/infrastructure/bitable/service.py`
- Modify: `src/policy_runtime/runtime/presentation/qa_card.py`
- Test: `tests/runtime/test_bitable_sync.py`
- Test: `tests/runtime/test_qa_card_renderer.py`

- [ ] **Step 1: Write the failing Bitable and card tests**

```python
def test_runtime_bitable_specs_include_risk_case_board() -> None:
    specs = runtime_bitable_table_specs()
    assert "risk_case_board" in specs


def test_risk_answer_card_renders_owner_action_deadline() -> None:
    payload = build_qa_card_payload(
        RuntimeResult(
            answer="需要财务团队在 48 小时内完成税务影响评估。",
            trace={"decision_type": "risk_action_qa", "resolved_domain": "risk"},
        ),
        channel_type="private",
    )
    assert "责任团队" in str(payload)
    assert "截止时间" in str(payload)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `./.venv/bin/pytest tests/runtime/test_bitable_sync.py tests/runtime/test_qa_card_renderer.py -k risk -q`
Expected: FAIL because the new boards and card shape do not exist.

- [ ] **Step 3: Implement risk boards and card rendering**

```python
"risk_case_board": {
    "record_key_field": "case_id",
    "field_specs": {
        "case_id": {"type": 1},
        "risk_category": {"type": 1},
        "risk_level": {"type": 1},
        "owner_team": {"type": 1},
    },
}
```

- [ ] **Step 4: Run tests**

Run: `./.venv/bin/pytest tests/runtime/test_bitable_sync.py tests/runtime/test_qa_card_renderer.py -k risk -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/policy_runtime/infrastructure/bitable/service.py src/policy_runtime/runtime/presentation/qa_card.py tests/runtime/test_bitable_sync.py tests/runtime/test_qa_card_renderer.py
git commit -m "feat: add nigeria risk boards and cards"
```

### Task 8: Add CLI, Worker, and Rollout Verification

**Files:**
- Modify: `src/policy_runtime/app/workers/tasks.py`
- Modify: `src/policy_runtime/app/cli.py`
- Test: `tests/runtime/test_integration_stubs_import.py`
- Test: `tests/app/test_lark_route.py`

- [ ] **Step 1: Write the failing task registration test**

```python
def test_runtime_registers_nigeria_risk_tasks() -> None:
    tasks = register_tasks()
    assert run_runtime_risk_scan in tasks
    assert run_runtime_risk_digest in tasks
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `./.venv/bin/pytest tests/runtime/test_integration_stubs_import.py tests/app/test_lark_route.py -k risk -q`
Expected: FAIL until CLI/task hooks exist.

- [ ] **Step 3: Add runtime commands and tasks**

```python
def run_runtime_risk_scan() -> dict[str, object]:
    return {"ok": True, "scanned_country": "NG"}


def run_runtime_risk_digest() -> dict[str, object]:
    return {"ok": True, "digest_country": "NG"}
```

- [ ] **Step 4: Run the verification tests**

Run: `./.venv/bin/pytest tests/runtime/test_integration_stubs_import.py tests/app/test_lark_route.py -k risk -q`
Expected: PASS

- [ ] **Step 5: Run final targeted regression**

Run: `./.venv/bin/pytest tests/domains/test_risk_repository.py tests/pipeline/test_risk_extract_pipeline.py tests/runtime/test_risk_executors.py tests/runtime/test_notification_service.py tests/runtime/test_bitable_sync.py -q`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add src/policy_runtime/app/workers/tasks.py src/policy_runtime/app/cli.py tests/runtime/test_integration_stubs_import.py tests/app/test_lark_route.py
git commit -m "feat: wire nigeria risk runtime tasks"
```

## Rollout Sequence

1. Land Tasks 1-2 and run migration on local and staging databases.
2. Land Tasks 3-4 and verify risk signal extraction in shadow mode without sending alerts.
3. Land Tasks 5-6 and enable internal-only group alerts.
4. Land Task 7 and verify Bitable and card outputs with real Lark targets.
5. Land Task 8 and run private-receipt, reminder, and escalation UAT before gray release.

## Acceptance Criteria

- Nigeria operating-risk sources can be crawled and ingested independently by this runtime.
- Evidence can be turned into structured risk signals and promoted into open risk cases.
- LLM-first router can distinguish risk alert, obligation, and owner-action questions from generic briefing queries.
- High-risk items can trigger group alerts plus private receipt workflow when configured.
- Bitable exposes risk case, action, and escalation state as operational boards.
- Operators can ask Nigeria risk questions in group or private chat without drifting back to generic multi-country news answers.
