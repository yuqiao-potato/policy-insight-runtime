# Runtime Bitable Five-Table Convergence Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Upgrade `policy-insight-runtime` from its current four-table placeholder Bitable adapter into one runtime-owned five-table product contract, then add safe migration and cleanup tooling so the visible Feishu workspace converges to the final five business tables.

**Architecture:** Keep PostgreSQL as the sole source of truth and treat Bitable as a rebuildable derived projection. Reuse the legacy live five-table business semantics as the target contract, but implement that contract inside `policy_runtime` instead of continuing to expose duplicate `policy_runtime_*` placeholder tables. Split the work into schema contract expansion, runtime sync data shaping, cleanup/rebuild tooling, and CLI/test hardening.

**Tech Stack:** Python, runtime `LarkClient`, Feishu Bitable APIs, SQLAlchemy models for runtime notifications, legacy substrate adapter reads, pytest.

---

## File Structure

### Runtime schema and sync surface

- Modify: `/Users/yuqiao/policy-insight-runtime/src/policy_runtime/infrastructure/config.py`
  - Rename defaults to the final five Chinese table names and add the missing technical-table config.
- Modify: `/Users/yuqiao/policy-insight-runtime/src/policy_runtime/infrastructure/lark/client.py`
  - Add runtime-side delete / batch-delete helpers needed for cleanup and rebuild.
- Modify: `/Users/yuqiao/policy-insight-runtime/src/policy_runtime/infrastructure/bitable/service.py`
  - Expand from 4 thin tables to 5 final tables.
  - Add richer field specs.
  - Add cleanup helpers and record projection helpers.
- Modify: `/Users/yuqiao/policy-insight-runtime/src/policy_runtime/app/workers/tasks.py`
  - Expose new runtime bitable reconcile/rebuild/cleanup entrypoints.
- Modify: `/Users/yuqiao/policy-insight-runtime/src/policy_runtime/app/cli.py`
  - Add new CLI commands for final-five-table workspace provision, clear, and rebuild.

### Runtime data shaping

- Create: `/Users/yuqiao/policy-insight-runtime/src/policy_runtime/infrastructure/bitable/projections.py`
  - Build final-five-table records from legacy policy events and runtime notification tables.
- Create: `/Users/yuqiao/policy-insight-runtime/src/policy_runtime/infrastructure/bitable/rebuild.py`
  - Gather SSOT-backed rows for each final table and perform rebuild orchestration.
- Create: `/Users/yuqiao/policy-insight-runtime/src/policy_runtime/infrastructure/bitable/cleanup.py`
  - List duplicate placeholder tables and clear/archive logic.

### Tests

- Modify: `/Users/yuqiao/policy-insight-runtime/tests/runtime/test_bitable_sync.py`
  - Replace the current four-table placeholder expectations with final five-table expectations.
  - Add tests for richer schemas, table cleanup helpers, and rebuild orchestration.
- Create: `/Users/yuqiao/policy-insight-runtime/tests/runtime/test_bitable_projections.py`
  - Verify record shaping for technical sync, operator board, strong notification board, receipt detail, and timeline.
- Modify: `/Users/yuqiao/policy-insight-runtime/tests/runtime/test_notification_entrypoints.py`
  - Verify any CLI/task surfaces changed by new runtime bitable commands.

### Docs

- Modify: `/Users/yuqiao/policy-insight-runtime/docs/runtime-slice.md`
  - Reflect the new five-table runtime-owned contract instead of the current four-table placeholder wording.
- Modify: `/Users/yuqiao/policy-insight-runtime/docs/superpowers/specs/2026-05-21-runtime-bitable-five-table-convergence-design.md`
  - Update if implementation reveals a small contract correction.

---

### Task 1: Expand Runtime Config and Table Contract to Final Five Tables

**Files:**
- Modify: `/Users/yuqiao/policy-insight-runtime/src/policy_runtime/infrastructure/config.py`
- Modify: `/Users/yuqiao/policy-insight-runtime/src/policy_runtime/infrastructure/bitable/service.py`
- Test: `/Users/yuqiao/policy-insight-runtime/tests/runtime/test_bitable_sync.py`

- [ ] **Step 1: Write the failing test for final five-table contract**

Add a new test in `test_bitable_sync.py` that expects:

```python
def test_runtime_bitable_table_specs_expose_final_five_tables() -> None:
    from policy_runtime.infrastructure.bitable.service import runtime_bitable_table_specs
    from policy_runtime.infrastructure.config import RuntimeSettings

    settings = RuntimeSettings(
        lark_bitable_app_token="bit_app_123",
        lark_bitable_event_board_table_name="运营事件看板",
        lark_bitable_important_notification_table_name="强通知运营看板",
        lark_bitable_receipt_detail_table_name="签收明细表",
        lark_bitable_event_timeline_table_name="事件时间线",
        lark_bitable_technical_table_name="技术同步表",
    )

    specs = runtime_bitable_table_specs(settings)

    assert set(specs) == {
        "technical_sync",
        "event_board",
        "important_notification_board",
        "receipt_detail",
        "event_timeline",
    }
    assert specs["technical_sync"]["table_name"] == "技术同步表"
    assert specs["important_notification_board"]["table_name"] == "强通知运营看板"
    assert specs["receipt_detail"]["table_name"] == "签收明细表"
```

- [ ] **Step 2: Run test to verify it fails**

Run:

```bash
cd /Users/yuqiao/policy-insight-runtime
./.venv/bin/pytest tests/runtime/test_bitable_sync.py::test_runtime_bitable_table_specs_expose_final_five_tables -q
```

Expected:

- FAIL because `RuntimeSettings` has no `lark_bitable_technical_table_name`
- FAIL because `runtime_bitable_table_specs()` still returns only 4 tables

- [ ] **Step 3: Add final five-table config fields and defaults**

In `config.py`, add:

```python
lark_bitable_technical_table_name: str = "技术同步表"
lark_bitable_event_board_table_name: str = "运营事件看板"
lark_bitable_important_notification_table_name: str = "强通知运营看板"
lark_bitable_receipt_detail_table_name: str = "签收明细表"
lark_bitable_event_timeline_table_name: str = "事件时间线"
```

Also wire `PI_LARK_BITABLE_TECHNICAL_TABLE_NAME` into `from_env()`.

- [ ] **Step 4: Expand runtime table specs to the final five-table contract**

In `service.py`, update `runtime_bitable_table_specs()` so it includes:

```python
"technical_sync": {
    "table_name": active.lark_bitable_technical_table_name or "技术同步表",
    "record_key_field": "event_id",
    "field_specs": {
        "event_id": {"type": 1, "display_name": "事件ID"},
        "current_state": {"type": 1, "display_name": "当前状态"},
        "impact_rating": {"type": 1, "display_name": "影响等级"},
        "validation_status": {"type": 1, "display_name": "校验状态"},
        "notification_status": {"type": 1, "display_name": "通知状态"},
        "receipt_status": {"type": 1, "display_name": "签收状态"},
        "receipt_received_count": {"type": 2, "display_name": "已签收人数"},
        "receipt_pending_count": {"type": 2, "display_name": "待签收人数"},
        "updated_at": {
            "type": 5,
            "display_name": "更新时间",
            "property": {"date_formatter": "yyyy/MM/dd HH:mm"},
        },
    },
}
```

And update the existing four tables to match the spec:

- `important_notification_board` visible name becomes `强通知运营看板`
- `receipt_detail` visible name becomes `签收明细表`
- richer business-facing field definitions replace the current minimal placeholder fields

- [ ] **Step 5: Run the focused test to verify it passes**

Run:

```bash
cd /Users/yuqiao/policy-insight-runtime
./.venv/bin/pytest tests/runtime/test_bitable_sync.py::test_runtime_bitable_table_specs_expose_final_five_tables -q
```

Expected:

- PASS

- [ ] **Step 6: Commit**

```bash
cd /Users/yuqiao/policy-insight-runtime
git add src/policy_runtime/infrastructure/config.py src/policy_runtime/infrastructure/bitable/service.py tests/runtime/test_bitable_sync.py
git commit -m "feat: define runtime final five-table bitable contract"
```

### Task 2: Add Runtime Lark Delete Helpers and Cleanup Primitives

**Files:**
- Modify: `/Users/yuqiao/policy-insight-runtime/src/policy_runtime/infrastructure/lark/client.py`
- Modify: `/Users/yuqiao/policy-insight-runtime/src/policy_runtime/infrastructure/bitable/service.py`
- Create: `/Users/yuqiao/policy-insight-runtime/src/policy_runtime/infrastructure/bitable/cleanup.py`
- Test: `/Users/yuqiao/policy-insight-runtime/tests/runtime/test_bitable_sync.py`

- [ ] **Step 1: Write the failing tests for runtime-side delete helpers**

Add tests like:

```python
def test_runtime_bitable_service_lists_duplicate_placeholder_tables() -> None:
    from policy_runtime.infrastructure.bitable.cleanup import list_runtime_placeholder_tables

    tables = [
        {"table_id": "tbl_1", "name": "policy_runtime_event_board"},
        {"table_id": "tbl_2", "name": "运营事件看板"},
    ]

    result = list_runtime_placeholder_tables(tables)

    assert result == [{"table_id": "tbl_1", "name": "policy_runtime_event_board"}]
```

and:

```python
def test_fake_bitable_client_supports_batch_delete_records() -> None:
    client = FakeBitableClient()
    client.table_names_by_id["tbl_1"] = "测试表"
    client.records_by_table_id["tbl_1"] = {
        "rec_1": {"fields": {"事件ID": "evt-1"}},
        "rec_2": {"fields": {"事件ID": "evt-2"}},
    }

    client.batch_delete_bitable_records(
        app_token="bit_app_123",
        table_id="tbl_1",
        record_ids=["rec_1", "rec_2"],
    )

    assert client.records_by_table_id["tbl_1"] == {}
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
cd /Users/yuqiao/policy-insight-runtime
./.venv/bin/pytest tests/runtime/test_bitable_sync.py -k "placeholder_tables or batch_delete_records" -q
```

Expected:

- FAIL because runtime client/service has no delete helper support

- [ ] **Step 3: Add delete and batch-delete methods to runtime Lark client**

Port the old-project behavior into `policy_runtime.infrastructure.lark.client.LarkClient`:

```python
def delete_bitable_record(
    self,
    *,
    app_token: str,
    table_id: str,
    record_id: str,
) -> dict[str, Any]:
    return self._request(
        "DELETE",
        f"/bitable/v1/apps/{app_token}/tables/{table_id}/records/{record_id}",
    )


def batch_delete_bitable_records(
    self,
    *,
    app_token: str,
    table_id: str,
    record_ids: list[str],
) -> dict[str, Any]:
    return self._request(
        "POST",
        f"/bitable/v1/apps/{app_token}/tables/{table_id}/records/batch_delete",
        json={"records": list(record_ids)},
    )
```

- [ ] **Step 4: Add cleanup helpers for placeholder-table discovery and record clearing**

In `cleanup.py`, add:

```python
RUNTIME_PLACEHOLDER_TABLE_NAMES = {
    "policy_runtime_event_board",
    "policy_runtime_important_notification_board",
    "policy_runtime_receipt_detail",
    "policy_runtime_event_timeline",
}


def list_runtime_placeholder_tables(items: list[dict[str, object]]) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    for item in items:
        name = str(item.get("name") or "").strip()
        table_id = str(item.get("table_id") or "").strip()
        if name in RUNTIME_PLACEHOLDER_TABLE_NAMES and table_id:
            result.append({"table_id": table_id, "name": name})
    return result
```

Also add a service-level helper that paginates current records and clears rows with `batch_delete_bitable_records()`.

- [ ] **Step 5: Run the focused tests to verify they pass**

Run:

```bash
cd /Users/yuqiao/policy-insight-runtime
./.venv/bin/pytest tests/runtime/test_bitable_sync.py -k "placeholder_tables or batch_delete_records" -q
```

Expected:

- PASS

- [ ] **Step 6: Commit**

```bash
cd /Users/yuqiao/policy-insight-runtime
git add src/policy_runtime/infrastructure/lark/client.py src/policy_runtime/infrastructure/bitable/service.py src/policy_runtime/infrastructure/bitable/cleanup.py tests/runtime/test_bitable_sync.py
git commit -m "feat: add runtime bitable cleanup primitives"
```

### Task 3: Build Final Five-Table Projection Mappers

**Files:**
- Create: `/Users/yuqiao/policy-insight-runtime/src/policy_runtime/infrastructure/bitable/projections.py`
- Modify: `/Users/yuqiao/policy-insight-runtime/src/policy_runtime/infrastructure/bitable/service.py`
- Test: `/Users/yuqiao/policy-insight-runtime/tests/runtime/test_bitable_projections.py`

- [ ] **Step 1: Write failing tests for projection builders**

Create `test_bitable_projections.py` with tests like:

```python
def test_build_operator_event_board_record_omits_pipeline_processing_state() -> None:
    from policy_runtime.infrastructure.bitable.projections import build_operator_event_board_record

    record = build_operator_event_board_record(
        {
            "event_id": "evt-1",
            "title": "Kenya licensing rule draft",
            "country": "KE",
            "policy_type": "license_change",
            "impact_rating": "high",
            "summary": "Draft license framework published.",
            "issuing_body": "Kenya GRA",
            "source_count": 2,
            "current_state": "validated",
        }
    )

    assert record["事件ID"] == "evt-1"
    assert "处理状态" not in record
```

```python
def test_build_strong_notification_board_record_uses_three_status_values() -> None:
    from policy_runtime.infrastructure.bitable.projections import build_strong_notification_board_record

    record = build_strong_notification_board_record(
        event={"event_id": "evt-1", "title": "TZ license halt", "country": "TZ", "impact_rating": "high"},
        notification={"notification_id": "notif-1", "notification_key": "important_policy_alert"},
        receipts=[{"state": "pending"}, {"state": "received"}],
    )

    assert record["处理状态"] == "待签收"
```

```python
def test_build_receipt_detail_record_is_one_row_per_recipient() -> None:
    from policy_runtime.infrastructure.bitable.projections import build_receipt_detail_record

    record = build_receipt_detail_record(
        event={"event_id": "evt-1", "title": "TZ license halt", "country": "TZ", "impact_rating": "high"},
        notification={"notification_id": "notif-1", "notification_key": "important_policy_alert"},
        receipt={"receipt_id": "rcpt-1", "user_id": "ou_123", "state": "pending", "message_id": "om_123"},
    )

    assert record["回执ID"] == "rcpt-1"
    assert record["接收人"] == "ou_123"
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
cd /Users/yuqiao/policy-insight-runtime
./.venv/bin/pytest tests/runtime/test_bitable_projections.py -q
```

Expected:

- FAIL because the projection module does not exist yet

- [ ] **Step 3: Implement the projection module**

Create `projections.py` with focused builders:

```python
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any


def build_technical_sync_record(event: dict[str, Any]) -> dict[str, Any]:
    return {
        "事件ID": str(event.get("event_id") or ""),
        "当前状态": str(event.get("current_state") or ""),
        "影响等级": str(event.get("impact_rating") or ""),
        "校验状态": str(event.get("validation_status") or ""),
        "通知状态": str(event.get("notification_status") or ""),
        "签收状态": str(event.get("receipt_status") or ""),
        "已签收人数": int(event.get("receipt_received_count") or 0),
        "待签收人数": int(event.get("receipt_pending_count") or 0),
        "更新时间": event.get("updated_at"),
    }
```

Add equivalent builders for:

- `build_operator_event_board_record(...)`
- `build_strong_notification_board_record(...)`
- `build_receipt_detail_record(...)`
- `build_timeline_record(...)`

Keep each builder responsibility narrow and do not let the operator board emit internal pipeline `处理状态`.

- [ ] **Step 4: Run the projection tests to verify they pass**

Run:

```bash
cd /Users/yuqiao/policy-insight-runtime
./.venv/bin/pytest tests/runtime/test_bitable_projections.py -q
```

Expected:

- PASS

- [ ] **Step 5: Commit**

```bash
cd /Users/yuqiao/policy-insight-runtime
git add src/policy_runtime/infrastructure/bitable/projections.py tests/runtime/test_bitable_projections.py
git commit -m "feat: add runtime final-five bitable projections"
```

### Task 4: Add Rebuild Orchestration for the Final Five Tables

**Files:**
- Create: `/Users/yuqiao/policy-insight-runtime/src/policy_runtime/infrastructure/bitable/rebuild.py`
- Modify: `/Users/yuqiao/policy-insight-runtime/src/policy_runtime/infrastructure/bitable/service.py`
- Modify: `/Users/yuqiao/policy-insight-runtime/src/policy_runtime/app/workers/tasks.py`
- Test: `/Users/yuqiao/policy-insight-runtime/tests/runtime/test_bitable_sync.py`

- [ ] **Step 1: Write the failing rebuild orchestration test**

Add a test like:

```python
def test_runtime_bitable_rebuild_runs_all_final_tables(monkeypatch) -> None:
    from policy_runtime.infrastructure.bitable.rebuild import rebuild_runtime_bitable_workspace

    calls: list[tuple[str, int]] = []

    class FakeService:
        def clear_table_records(self, table_key: str) -> dict[str, object]:
            calls.append((f"clear:{table_key}", 0))
            return {"table_key": table_key, "deleted": 0}

        def sync_table(self, table_key: str, *, records, assume_empty=False):
            calls.append((table_key, len(records)))
            return {"table_key": table_key, "processed": len(records), "created": len(records), "updated": 0}

    monkeypatch.setattr(
        "policy_runtime.infrastructure.bitable.rebuild.build_runtime_bitable_service",
        lambda: FakeService(),
    )
```

Assert all five table keys are rebuilt.

- [ ] **Step 2: Run the test to verify it fails**

Run:

```bash
cd /Users/yuqiao/policy-insight-runtime
./.venv/bin/pytest tests/runtime/test_bitable_sync.py -k rebuild_runtime_bitable_workspace -q
```

Expected:

- FAIL because rebuild orchestration does not exist yet

- [ ] **Step 3: Implement rebuild orchestration**

In `rebuild.py`, add:

```python
FINAL_TABLE_KEYS = [
    "technical_sync",
    "event_board",
    "important_notification_board",
    "receipt_detail",
    "event_timeline",
]


def rebuild_runtime_bitable_workspace(*, clear_first: bool = True) -> dict[str, object]:
    service = build_runtime_bitable_service()
    payload: dict[str, object] = {"ok": True, "tables": {}}
    records_by_table = collect_runtime_bitable_projection_rows()
    for table_key in FINAL_TABLE_KEYS:
        if clear_first:
            service.clear_table_records(table_key)
        payload["tables"][table_key] = service.sync_table(
            table_key,
            records=list(records_by_table.get(table_key) or []),
            assume_empty=True,
        )
    return payload
```

Keep `collect_runtime_bitable_projection_rows()` separate so later we can improve data sourcing without rewriting the rebuild coordinator.

- [ ] **Step 4: Wire worker task wrappers**

In `tasks.py`, add:

```python
def run_runtime_bitable_rebuild(*, clear_first: bool = True) -> dict[str, object]:
    from policy_runtime.infrastructure.bitable.rebuild import rebuild_runtime_bitable_workspace

    return rebuild_runtime_bitable_workspace(clear_first=clear_first)
```

And a matching Celery task entrypoint.

- [ ] **Step 5: Run the focused tests to verify they pass**

Run:

```bash
cd /Users/yuqiao/policy-insight-runtime
./.venv/bin/pytest tests/runtime/test_bitable_sync.py -k rebuild_runtime_bitable_workspace -q
```

Expected:

- PASS

- [ ] **Step 6: Commit**

```bash
cd /Users/yuqiao/policy-insight-runtime
git add src/policy_runtime/infrastructure/bitable/rebuild.py src/policy_runtime/infrastructure/bitable/service.py src/policy_runtime/app/workers/tasks.py tests/runtime/test_bitable_sync.py
git commit -m "feat: add runtime bitable rebuild orchestration"
```

### Task 5: Add Runtime CLI Commands for Final Five-Table Provision, Clear, and Rebuild

**Files:**
- Modify: `/Users/yuqiao/policy-insight-runtime/src/policy_runtime/app/cli.py`
- Modify: `/Users/yuqiao/policy-insight-runtime/src/policy_runtime/app/workers/tasks.py`
- Test: `/Users/yuqiao/policy-insight-runtime/tests/runtime/test_bitable_sync.py`

- [ ] **Step 1: Write the failing CLI tests**

Extend `test_cli_bitable_commands_delegate_to_runtime_service` style coverage with:

```python
def test_cli_bitable_rebuild_command_delegates(monkeypatch, capsys) -> None:
    from policy_runtime.app import cli

    rebuild_calls: list[dict[str, object]] = []

    monkeypatch.setattr(
        cli,
        "run_runtime_bitable_rebuild",
        lambda *, clear_first=True: rebuild_calls.append({"clear_first": clear_first})
        or {"ok": True, "tables": {"technical_sync": {"processed": 1}}},
        raising=False,
    )

    exit_code = cli.main(["bitable-rebuild", "--clear-first"])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert rebuild_calls == [{"clear_first": True}]
    assert "technical_sync" in captured.out
```

- [ ] **Step 2: Run the test to verify it fails**

Run:

```bash
cd /Users/yuqiao/policy-insight-runtime
./.venv/bin/pytest tests/runtime/test_bitable_sync.py -k "bitable_rebuild_command" -q
```

Expected:

- FAIL because `bitable-rebuild` does not exist

- [ ] **Step 3: Add CLI commands**

In `cli.py`, add parsers for:

```python
bitable_clear = subparsers.add_parser("bitable-clear")
bitable_clear.add_argument("--table-key", required=True)

bitable_rebuild = subparsers.add_parser("bitable-rebuild")
bitable_rebuild.add_argument("--clear-first", action="store_true")

bitable_list_duplicates = subparsers.add_parser("bitable-list-duplicates")
```

And wire them to:

- `run_runtime_bitable_clear_table(...)`
- `run_runtime_bitable_rebuild(...)`
- `run_runtime_bitable_list_duplicates(...)`

- [ ] **Step 4: Run the focused CLI tests to verify they pass**

Run:

```bash
cd /Users/yuqiao/policy-insight-runtime
./.venv/bin/pytest tests/runtime/test_bitable_sync.py -k "bitable_rebuild_command or cli_bitable_commands_delegate" -q
```

Expected:

- PASS

- [ ] **Step 5: Commit**

```bash
cd /Users/yuqiao/policy-insight-runtime
git add src/policy_runtime/app/cli.py src/policy_runtime/app/workers/tasks.py tests/runtime/test_bitable_sync.py
git commit -m "feat: add runtime bitable rebuild cli commands"
```

### Task 6: Make Runtime Docs and Final Names Match the Converged Five-Table System

**Files:**
- Modify: `/Users/yuqiao/policy-insight-runtime/docs/runtime-slice.md`
- Modify: `/Users/yuqiao/policy-insight-runtime/src/policy_runtime/infrastructure/config.py`
- Test: `/Users/yuqiao/policy-insight-runtime/tests/runtime/test_integration_stubs_import.py`

- [ ] **Step 1: Write the failing test for env/document defaults**

Add assertions to `test_integration_stubs_import.py` that expect:

```python
assert settings.lark_bitable_technical_table_name == "技术同步表"
assert settings.lark_bitable_important_notification_table_name == "强通知运营看板"
assert settings.lark_bitable_receipt_detail_table_name == "签收明细表"
```

- [ ] **Step 2: Run the test to verify it fails**

Run:

```bash
cd /Users/yuqiao/policy-insight-runtime
./.venv/bin/pytest tests/runtime/test_integration_stubs_import.py -k "bitable" -q
```

Expected:

- FAIL until defaults and documentation references are updated

- [ ] **Step 3: Update docs and examples**

In `docs/runtime-slice.md`, change wording that currently says:

- runtime-owned Bitable adapters for only event board / important notification / receipt detail / timeline

to reflect:

- one final five-table runtime-owned product contract
- `技术同步表`
- `运营事件看板`
- `强通知运营看板`
- `签收明细表`
- `事件时间线`

Also update any env example or import-stub expectations to include `PI_LARK_BITABLE_TECHNICAL_TABLE_NAME`.

- [ ] **Step 4: Run the focused test to verify it passes**

Run:

```bash
cd /Users/yuqiao/policy-insight-runtime
./.venv/bin/pytest tests/runtime/test_integration_stubs_import.py -k "bitable" -q
```

Expected:

- PASS

- [ ] **Step 5: Commit**

```bash
cd /Users/yuqiao/policy-insight-runtime
git add docs/runtime-slice.md src/policy_runtime/infrastructure/config.py tests/runtime/test_integration_stubs_import.py
git commit -m "docs: align runtime bitable docs with final five-table contract"
```

### Task 7: Run Final Regression for Runtime Bitable Convergence

**Files:**
- Modify: `/Users/yuqiao/policy-insight-runtime/tests/runtime/test_bitable_sync.py`
- Modify: `/Users/yuqiao/policy-insight-runtime/tests/runtime/test_bitable_projections.py`
- Modify: `/Users/yuqiao/policy-insight-runtime/tests/runtime/test_integration_stubs_import.py`
- Modify: `/Users/yuqiao/policy-insight-runtime/tests/runtime/test_notification_entrypoints.py`

- [ ] **Step 1: Run the full targeted regression**

Run:

```bash
cd /Users/yuqiao/policy-insight-runtime
./.venv/bin/pytest \
  tests/runtime/test_bitable_sync.py \
  tests/runtime/test_bitable_projections.py \
  tests/runtime/test_integration_stubs_import.py \
  tests/runtime/test_notification_entrypoints.py \
  -q
```

Expected:

- All targeted runtime bitable tests pass

- [ ] **Step 2: Fix the first failing regression only if needed**

If a failure appears, fix only the first real blocker and re-run the exact same command.

- [ ] **Step 3: Record the final migration checklist in the plan comments or execution notes**

Checklist to verify manually after code lands:

```text
1. visible workspace target names are the final five tables
2. 运营事件看板 no longer uses internal pipeline-state 处理状态
3. 强通知运营看板 only uses 已通知 / 待签收 / 已签收
4. 签收明细表 can hold one row per recipient
5. policy_runtime_* placeholder tables are no longer presented as the product-facing destination
```

- [ ] **Step 4: Commit**

```bash
cd /Users/yuqiao/policy-insight-runtime
git add tests/runtime/test_bitable_sync.py tests/runtime/test_bitable_projections.py tests/runtime/test_integration_stubs_import.py tests/runtime/test_notification_entrypoints.py
git commit -m "test: verify runtime bitable five-table convergence"
```

## Self-Review

### Spec coverage

- Final five-table contract: covered by Task 1
- Runtime cleanup/archive boundary: covered by Task 2 and Task 5
- Runtime-owned sync path and rebuild: covered by Task 3 and Task 4
- Docs and visible naming convergence: covered by Task 6
- Final regression and rollout checklist: covered by Task 7

No spec gap remains unassigned.

### Placeholder scan

- No `TODO` or `TBD` markers remain.
- Every task includes exact file paths, commands, and expected outcomes.

### Type consistency

- Final canonical table keys in this plan are:
  - `technical_sync`
  - `event_board`
  - `important_notification_board`
  - `receipt_detail`
  - `event_timeline`
- These names are used consistently across config, service, CLI, and tests in the plan.
