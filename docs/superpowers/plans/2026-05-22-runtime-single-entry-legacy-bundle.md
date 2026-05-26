# Runtime 单入口 + 旧问答底座打包 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `policy-insight-runtime` deployable as a single-entry repo by bundling the old `policy_insight` QA substrate into this repository and removing external local-path assumptions.

**Architecture:** Vendor `src/policy_insight` into the runtime repo, replace hard-coded `/Users/yuqiao/policy-insight-agent/src` path assumptions with in-repo imports, align runtime dependencies to satisfy the bundled legacy package, and verify the combined cold-start path with prod-init plus targeted runtime regressions.

**Tech Stack:** Python, pyproject dependencies, vendored source package, PostgreSQL, Alembic, pytest.

---

### Task 1: Capture Deployment Spec And Plan In Repo

**Files:**
- Create: `docs/superpowers/specs/2026-05-22-runtime-single-entry-legacy-bundle-design.md`
- Create: `docs/superpowers/plans/2026-05-22-runtime-single-entry-legacy-bundle.md`

- [ ] Write the approved design into the spec file.
- [ ] Write the implementation plan into the plan file.
- [ ] Sanity-check both files for contradictions with the already-merged prod-init bootstrap design.

### Task 2: Vendor The Legacy `policy_insight` Package Into `src/`

**Files:**
- Create: `src/policy_insight/**` by copying from `/Users/yuqiao/policy-insight-agent/src/policy_insight`

- [ ] Copy the full `policy_insight` package tree into `src/policy_insight`.
- [ ] Remove copied `.DS_Store` and `__pycache__` artifacts from the vendored tree.
- [ ] Verify the expected key files exist after copy:
  - `src/policy_insight/bootstrap/default_sources.json`
  - `src/policy_insight/services/source_seed_service.py`
  - `src/policy_insight/services/knowledge_ops_service.py`
  - `src/policy_insight/services/pipeline_ops_service.py`
  - `src/policy_insight/db/session.py`

### Task 3: Remove External Source-Tree Path Assumptions

**Files:**
- Modify: `src/policy_runtime/infrastructure/adapters/legacy_operations.py`
- Modify: `src/policy_runtime/domains/inventory/repository.py`
- Modify: `src/policy_runtime/domains/policy_events/repository.py`
- Add or modify tests under:
  - `tests/runtime/test_integration_stubs_import.py`
  - `tests/domains/test_policy_events_repository.py`
  - `tests/domains/test_inventory_repository.py` if absent, create it
  - `tests/runtime/test_operations_tasks.py`

- [ ] Replace hard-coded `_AGENT_SRC_PATH` and `sys.path.append(...)` logic with direct in-repo imports.
- [ ] Replace direct absolute-path seed JSON access with a path derived from the vendored `policy_insight` package location.
- [ ] Add regression tests that fail if these modules still reference `/Users/yuqiao/policy-insight-agent`.
- [ ] Re-run the affected targeted tests.

### Task 4: Align Runtime Dependencies For Bundled Legacy Imports

**Files:**
- Modify: `pyproject.toml`
- Modify tests that verify config/import health:
  - `tests/runtime/test_integration_stubs_import.py`

- [ ] Add the missing old-substrate runtime dependencies to the runtime repo `pyproject.toml`.
- [ ] Verify that the runtime `.venv` can import the bundled modules used by:
  - `policy_insight.services.source_seed_service`
  - `policy_insight.services.knowledge_ops_service`
  - `policy_insight.services.pipeline_ops_service`
- [ ] Update import health tests to assert bundled imports succeed without external checkout assumptions.

### Task 5: Verify Single-Repo Cold Start And QA Substrate Availability

**Files:**
- Modify if needed:
  - `deploy/bootstrap/prod-init-2026-05-22/README.md`
  - runtime test files tied to prod-init and import health

- [ ] Re-run prod-init bootstrap verification against the bundled code layout.
- [ ] Re-run targeted runtime regressions covering:
  - prod-init restore helpers
  - legacy-backed policy event retrieval
  - inventory seed loading
  - knowledge rebuild task delegation
- [ ] Confirm `policy-insight-runtime` source tree alone is sufficient for startup and no external repo path remains in runtime-owned code.

### Task 6: Commit The Bundled Single-Entry Packaging Work

**Files:**
- Commit all files touched by Tasks 1-5

- [ ] Review `git diff --stat` and verify only intended packaging and substrate changes are included.
- [ ] Run final targeted verification commands.
- [ ] Commit with a message describing bundled single-entry legacy substrate packaging.
