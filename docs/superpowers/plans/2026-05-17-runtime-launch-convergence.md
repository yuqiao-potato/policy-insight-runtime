# Runtime Launch Convergence Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Take `policy-insight-runtime` from the current narrow runtime slice to a launchable product path: stable group/private Q&A for gray release first, then full notification, async, data-pipeline, and ops parity needed for production cutover.

**Architecture:** Keep the new runtime identity unchanged: `Lark ingress -> LLM intent understanding -> structured route -> boundary enforcement -> executor / evidence-answer`. Reuse the old project's stable substrate only behind adapters: ingestion, crawl, analysis, knowledge sync, push, Bitable, and operational tooling. Build launch readiness in layers: first public-safe Q&A stability, then notification/receipt closure, then background jobs and data substrate, then release diagnostics and cutover.

**Tech Stack:** Python, FastAPI, SQLAlchemy, pytest, Lark/Feishu callback + long connection adapters, runtime notification services, old-project adapter reuse

---

### Task 1: Harden public-safe runtime boundaries and real ops answers

**Files:**
- Modify: `src/policy_runtime/runtime/intent/service.py`
- Modify: `src/policy_runtime/runtime/boundaries/service.py`
- Modify: `src/policy_runtime/runtime/executors/ops_status.py`
- Modify: `src/policy_runtime/domains/ops_status/service.py`
- Modify: `src/policy_runtime/app/api/routes/health.py`
- Test: `tests/runtime/test_intent_service.py`
- Test: `tests/runtime/test_boundaries_service.py`
- Test: `tests/runtime/test_control_plane.py`
- Test: `tests/app/test_runtime_api.py`

- [ ] Expand sensitive phrase coverage so secrets, callback details, passwords, webhook endpoints, IPs, and prompt text refuse consistently in group, private, API, and follow-up flows.
- [ ] Replace the placeholder ops executor answer with a real public-safe aggregation that reports only safe booleans and readiness summaries, never raw secrets or config values.
- [ ] Reuse one runtime status aggregation source for `/health/ready` and `ops_status_qa` where possible, while keeping `/health/live` simple.
- [ ] Verify with:
  - `./.venv/bin/python -m pytest tests/runtime/test_intent_service.py tests/runtime/test_boundaries_service.py tests/runtime/test_control_plane.py tests/app/test_runtime_api.py -q`
- [ ] Commit with:
  - `git commit -m "feat: harden runtime boundaries and public ops status"`

### Task 2: Close the important-notification receipt lifecycle

**Files:**
- Modify: `src/policy_runtime/runtime/notifications/service.py`
- Modify: `src/policy_runtime/runtime/notifications/lifecycle.py`
- Modify: `src/policy_runtime/runtime/notifications/receipt.py`
- Modify: `src/policy_runtime/app/workers/tasks.py`
- Modify: `src/policy_runtime/app/cli.py`
- Test: `tests/runtime/test_notification_service.py`
- Test: `tests/runtime/test_notification_entrypoints.py`

- [ ] Keep group messages as no-confirmation broadcasts.
- [ ] Ensure only configured important notification keys trigger DM receipt cards.
- [ ] Turn reminder and expiry from DB-state mutation into real DM resend / expiry transitions with safe aggregation.
- [ ] Keep `72h ttl` and `24h remind interval` configurable via runtime settings.
- [ ] Verify with:
  - `./.venv/bin/python -m pytest tests/runtime/test_notification_service.py tests/runtime/test_notification_entrypoints.py -q`
- [ ] Commit with:
  - `git commit -m "feat: complete important notification receipt lifecycle"`

### Task 3: Promote async entrypoints from stubs to runtime operations

**Files:**
- Modify: `src/policy_runtime/app/cli.py`
- Modify: `src/policy_runtime/app/workers/tasks.py`
- Modify: `src/policy_runtime/infrastructure/lark/long_connection.py`
- Test: `tests/runtime/test_notification_entrypoints.py`
- Test: `tests/runtime/test_lark_long_connection.py`
- Test: `tests/runtime/test_integration_stubs_import.py`

- [ ] Add formal runtime entrypoints for `serve`, `worker`, `beat`, `lark-long`, `latest-push`, and `ops-diagnostics`.
- [ ] Remove hard-coded demo task payloads and require explicit runtime inputs or adapter-backed defaults.
- [ ] Keep `lark-long` as a supported ingress path and make its health diagnosable from public-safe status.
- [ ] Verify with:
  - `./.venv/bin/python -m pytest tests/runtime/test_notification_entrypoints.py tests/runtime/test_lark_long_connection.py tests/runtime/test_integration_stubs_import.py -q`
- [ ] Commit with:
  - `git commit -m "feat: promote runtime async entrypoints"`

### Task 4: Reattach the old project data substrate behind adapters

**Files:**
- Create or modify adapter modules under: `src/policy_runtime/infrastructure/adapters/`
- Modify: `src/policy_runtime/domains/policy_events/repository.py`
- Modify: `src/policy_runtime/domains/knowledge/repository.py`
- Modify: `src/policy_runtime/pipeline/evidence/retrieve.py`
- Modify: `src/policy_runtime/runtime/executors/evidence_answer.py`
- Test: `tests/domains/test_policy_events_repository.py`
- Test: `tests/pipeline/test_evidence_answer_pipeline.py`
- Test: `tests/pipeline/test_knowledge_answer_pipeline.py`

- [ ] Reuse the old project's crawl / clean / analysis / knowledge outputs as runtime-readable adapters, not as a restored legacy runtime.
- [ ] Remove dependence on bootstrap placeholder fallback for normal briefing/factual/knowledge answers in supported markets.
- [ ] Make answer traces and citations clearly grounded in runtime-readable evidence rows.
- [ ] Verify with:
  - `./.venv/bin/python -m pytest tests/domains/test_policy_events_repository.py tests/pipeline/test_evidence_answer_pipeline.py tests/pipeline/test_knowledge_answer_pipeline.py -q`
- [ ] Commit with:
  - `git commit -m "feat: attach runtime evidence pipeline to reused data substrate"`

### Task 5: Add push, replay, and rebuild operations

**Files:**
- Modify: `src/policy_runtime/app/workers/tasks.py`
- Modify: `src/policy_runtime/app/cli.py`
- Create or modify services under: `src/policy_runtime/runtime/operations/`
- Test: `tests/runtime/test_notification_entrypoints.py`
- Create: `tests/runtime/test_operations_tasks.py`

- [ ] Register latest push, crawl dispatch, knowledge rebuild, and notification replay as first-class runtime tasks.
- [ ] Ensure these operations route through runtime adapters instead of calling old top-level runtime orchestration.
- [ ] Verify with:
  - `./.venv/bin/python -m pytest tests/runtime/test_notification_entrypoints.py tests/runtime/test_operations_tasks.py -q`
- [ ] Commit with:
  - `git commit -m "feat: add runtime push and rebuild operations"`

### Task 6: Introduce runtime-owned Bitable sync adapters

**Files:**
- Create or modify services under: `src/policy_runtime/infrastructure/bitable/`
- Modify: `src/policy_runtime/app/workers/tasks.py`
- Modify: `src/policy_runtime/app/cli.py`
- Create: `tests/runtime/test_bitable_sync.py`

- [ ] Create runtime-owned adapters for the new Bitable tables rather than reusing old Bitable table identities.
- [ ] Support at least: event board, important-notification board, receipt detail table, and event timeline table.
- [ ] Verify with:
  - `./.venv/bin/python -m pytest tests/runtime/test_bitable_sync.py -q`
- [ ] Commit with:
  - `git commit -m "feat: add runtime-owned bitable sync adapters"`

### Task 7: Release readiness and gray-release verification

**Files:**
- Modify: `src/policy_runtime/app/api/routes/health.py`
- Modify: `docs/runtime-slice.md`
- Create: `docs/audits/2026-05-17-gray-release-readiness.md`
- Create or modify: `tests/app/test_runtime_api.py`
- Create or modify: `tests/app/test_lark_route.py`

- [ ] Expand readiness checks to include DB readiness, router LLM config, Lark ingress config, and task-runner visibility.
- [ ] Record gray-release criteria and explicit non-goals so the team knows what is safe to release before full parity.
- [ ] Verify with:
  - `./.venv/bin/python -m pytest tests/app/test_runtime_api.py tests/app/test_lark_route.py -q`
- [ ] Commit with:
  - `git commit -m "docs: define gray-release readiness and runtime checks"`

### Task 8: Production cutover UAT pack

**Files:**
- Create: `docs/audits/2026-05-17-uat-checklist.md`
- Create: `docs/audits/2026-05-17-cutover-gates.md`

- [ ] Build one operator-facing UAT checklist covering group Q&A, private Q&A, sensitive refusal, follow-up stability, group notification, DM receipt, reminder, expiry, latest push, and diagnostics.
- [ ] Build one engineering cutover gate list covering rollback path, old-project adapter dependencies, and launch blockers.
- [ ] Commit with:
  - `git commit -m "docs: add runtime uat and cutover gates"`

