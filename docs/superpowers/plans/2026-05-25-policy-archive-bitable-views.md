# Policy Archive Bitable Views Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add operator- and management-friendly Feishu Bitable tables for viewing historical gambling policy/news records.

**Architecture:** Extend the existing runtime Bitable projection layer instead of replacing QA, notifications, or daily briefing flows. New tables are generated from the same legacy/runtime evidence substrate and synced through the existing `bitable-rebuild` command.

**Tech Stack:** Python, SQLAlchemy, pytest, Feishu/Lark Bitable projection service.

---

### Task 1: Add Projection Tests

**Files:**
- Modify: `tests/runtime/test_bitable_projections.py`

- [ ] **Step 1: Write failing tests**

Add tests for these projection builders:
- `build_policy_archive_event_record`
- `build_policy_archive_source_record`
- `build_country_timeline_record`
- `build_management_summary_record`
- `build_operator_followup_record`

Expected behavior:
- Records use Chinese display field names.
- Source rows preserve source URL and source tier.
- Timeline rows include a deterministic timeline key.
- Management rows contain conclusion, why-it-matters, confidence, and next watch fields.
- Operator follow-up rows include owner/follow-up/status placeholders without requiring notification rows.

- [ ] **Step 2: Verify red**

Run:

```bash
./.venv/bin/pytest tests/runtime/test_bitable_projections.py -q
```

Expected: fails because the new projection builders do not exist.

### Task 2: Add Bitable Table Specs

**Files:**
- Modify: `src/policy_runtime/infrastructure/config.py`
- Modify: `src/policy_runtime/infrastructure/bitable/service.py`
- Modify: `tests/runtime/test_bitable_sync.py`

- [ ] **Step 1: Write failing tests**

Add tests asserting `runtime_bitable_table_specs(...)` contains these keys:
- `policy_archive_events`
- `policy_archive_sources`
- `country_timeline`
- `management_summary`
- `operator_followup`

Expected table names:
- `政策事件库`
- `来源证据库`
- `国家时间线`
- `管理层摘要视图`
- `运营跟进视图`

- [ ] **Step 2: Verify red**

Run:

```bash
./.venv/bin/pytest tests/runtime/test_bitable_sync.py -q
```

Expected: fails because the new table keys do not exist.

### Task 3: Implement Projection Builders

**Files:**
- Modify: `src/policy_runtime/infrastructure/bitable/projections.py`

- [ ] **Step 1: Implement minimal builders**

Add pure projection functions that map normalized event dictionaries to Chinese Bitable field names. Keep them side-effect free and do not call Lark or the database.

- [ ] **Step 2: Verify green**

Run:

```bash
./.venv/bin/pytest tests/runtime/test_bitable_projections.py -q
```

Expected: passes.

### Task 4: Implement Table Specs and Rebuild Wiring

**Files:**
- Modify: `src/policy_runtime/infrastructure/config.py`
- Modify: `src/policy_runtime/infrastructure/bitable/service.py`
- Modify: `src/policy_runtime/infrastructure/bitable/rebuild.py`
- Modify: `src/policy_runtime/app/cli.py`

- [ ] **Step 1: Add configurable table names**

Add settings and env mappings for the five new table names. Defaults should work without new env vars.

- [ ] **Step 2: Add table specs**

Add field specs and record keys for all five archive tables.

- [ ] **Step 3: Add rows to rebuild**

Extend `FINAL_TABLE_KEYS` and `_collect_event_projection_bundle(...)` so archive tables receive rows from each normalized event.

- [ ] **Step 4: Allow direct sync**

Add the five keys to the `bitable-sync --table-key` choices.

- [ ] **Step 5: Verify green**

Run:

```bash
./.venv/bin/pytest tests/runtime/test_bitable_sync.py tests/runtime/test_bitable_projections.py -q
```

Expected: passes.

### Task 5: Full Verification

**Files:**
- No production file changes unless tests reveal a real issue.

- [ ] **Step 1: Run targeted runtime tests**

```bash
./.venv/bin/pytest tests/runtime/test_bitable_sync.py tests/runtime/test_bitable_projections.py tests/runtime/test_operations_tasks.py -q
```

- [ ] **Step 2: Run import and syntax checks**

```bash
./.venv/bin/python -m py_compile src/policy_runtime/infrastructure/bitable/projections.py src/policy_runtime/infrastructure/bitable/service.py src/policy_runtime/infrastructure/bitable/rebuild.py src/policy_runtime/infrastructure/config.py src/policy_runtime/app/cli.py
git diff --check
```

- [ ] **Step 3: Report manual sync command**

If tests pass, provide:

```bash
export PI_RUNTIME_ENV_FILE=/path/to/.env.prod
./.venv/bin/policy-runtime bitable-ensure-workspace
./.venv/bin/policy-runtime bitable-rebuild
```
