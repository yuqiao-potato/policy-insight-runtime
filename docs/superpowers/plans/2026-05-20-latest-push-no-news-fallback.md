# Latest Push No-News Fallback Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the daily briefing distinguish between normal updates, quiet days with carry-over watch items, and true data anomalies.

**Architecture:** Keep the current runtime-owned notification path, but split body generation into three branches: recent high-signal events, no-new-event watch items, and data anomaly fallback. Use published timestamps to classify recency and a bounded lookback window to surface carry-over items.

**Tech Stack:** Python, pytest, existing runtime notification service, existing substrate adapter.

---

### Task 1: Add failing tests for quiet-day and anomaly behavior

**Files:**
- Modify: `tests/runtime/test_operations_tasks.py`

- [ ] **Step 1: Write the failing test**

```python
def test_generate_runtime_latest_push_uses_watch_items_when_no_recent_news(monkeypatch) -> None:
    ...

def test_generate_runtime_latest_push_flags_data_anomaly_when_no_items(monkeypatch) -> None:
    ...
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/runtime/test_operations_tasks.py -k "watch_items or data_anomaly" -v`
Expected: FAIL because the current implementation has no quiet-day fallback and no anomaly body.

- [ ] **Step 3: Write minimal implementation**

Implement the quiet-day and anomaly branches in `src/policy_runtime/runtime/operations/service.py`.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/runtime/test_operations_tasks.py -k "watch_items or data_anomaly" -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tests/runtime/test_operations_tasks.py src/policy_runtime/runtime/operations/service.py
git commit -m "feat: add quiet-day latest push fallback"
```

### Task 2: Refresh the preview copy to match the new behavior

**Files:**
- Modify: `docs/previews/best-gambling-daily-briefing-preview.html`

- [ ] **Step 1: Update the sample copy**
- [ ] **Step 2: Verify the preview still renders**
- [ ] **Step 3: Commit**
