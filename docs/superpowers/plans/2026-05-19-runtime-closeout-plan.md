# Runtime Closeout Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the highest-risk remaining runtime launch gaps by removing legacy latest-push dependency, verifying runtime-owned latest push behavior, and refreshing the remaining launch blockers list.

**Status (2026-05-19):** Completed. Generated latest push is now runtime-owned, CLI/worker entrypoints were re-verified, and the blocker list has been refreshed around the remaining launch gaps instead of the removed legacy latest-push dependency.

**Architecture:** Keep the runtime control plane unchanged and replace only the legacy `generate_runtime_latest_push` implementation with a runtime-owned path that reads current runtime data and sends notifications through the runtime notification service. Preserve existing CLI/worker entrypoints so deployment and operator workflows do not change.

**Tech Stack:** Python, pytest, SQLAlchemy, Alembic, runtime notification service, runtime repositories, Lark delivery client

---

### Task 1: Document closeout scope and runtime-owned latest push target

**Files:**
- Modify: `docs/superpowers/plans/2026-05-19-runtime-closeout-plan.md`

- [x] Confirm the closeout scope is limited to latest push de-legacy first, then blocker refresh.
- [x] Keep the runtime-owned design constraint explicit: no reintroducing old runtime top-level routing.

### Task 2: Add failing tests for runtime-owned generated latest push

**Files:**
- Modify: `tests/runtime/test_operations_tasks.py`
- Test: `tests/runtime/test_operations_tasks.py`

- [x] **Step 1: Write the failing test**

```python
def test_generate_runtime_latest_push_uses_runtime_owned_services(monkeypatch) -> None:
    calls: dict[str, object] = {}

    def fake_collect_latest_push_candidates(*, countries, scan_limit):
        calls["collect"] = {
            "countries": countries,
            "scan_limit": scan_limit,
        }
        return [
            {
                "title": "Runtime Title",
                "body": "Runtime Body",
                "country": "TZ",
            }
        ]

    class FakeNotificationService:
        def send_notification(self, request):
            calls["request"] = request
            return {
                "notification_id": "notif-runtime",
                "group_message_id": "msg-runtime",
                "receipts": [],
            }

    monkeypatch.setattr(
        operations_service,
        "_collect_runtime_latest_push_candidates",
        fake_collect_latest_push_candidates,
    )
    monkeypatch.setattr(
        operations_service,
        "build_notification_service",
        lambda: FakeNotificationService(),
    )

    result = operations_service.generate_runtime_latest_push(
        chat_id="oc_runtime",
        countries=["TZ"],
        scan_limit=25,
    )

    assert calls["collect"] == {"countries": ["TZ"], "scan_limit": 25}
    assert result["delivery_mode"] == "runtime_notification"
```

- [x] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/pytest tests/runtime/test_operations_tasks.py -k runtime_owned_latest_push -q`
Expected: FAIL because `generate_runtime_latest_push()` still delegates to `LegacyOperationsAdapter`.

- [x] **Step 3: Write minimal implementation**

```python
def generate_runtime_latest_push(...):
    candidates = _collect_runtime_latest_push_candidates(
        countries=countries or [],
        scan_limit=scan_limit,
    )
    ...
    notification_service = build_notification_service()
    delivery = notification_service.send_notification(request)
    return {
        "delivery_mode": "runtime_notification",
        ...
    }
```

- [x] **Step 4: Run test to verify it passes**

Run: `./.venv/bin/pytest tests/runtime/test_operations_tasks.py -k runtime_owned_latest_push -q`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add tests/runtime/test_operations_tasks.py src/policy_runtime/runtime/operations/service.py
git commit -m "feat: make latest push runtime-owned"
```

### Task 3: Add minimal runtime candidate collection path

**Files:**
- Modify: `src/policy_runtime/runtime/operations/service.py`
- Test: `tests/runtime/test_operations_tasks.py`

- [x] Add a small helper that gathers latest push candidates from runtime-owned data surfaces only.
- [x] Keep the first implementation intentionally minimal: if no real candidate is found, return a clear runtime-native empty result instead of falling back to the old project.
- [x] Ensure the public result shape is traceable from CLI/worker surfaces.

### Task 4: Verify CLI and worker paths still call the runtime-owned latest push path

**Files:**
- Modify: `tests/runtime/test_notification_entrypoints.py`
- Test: `tests/runtime/test_notification_entrypoints.py`

- [x] Add or update an assertion proving `run_runtime_generated_latest_push()` still returns a callable result through the existing task registry.
- [x] Keep the command surface unchanged so operators do not need a new command syntax.

### Task 5: Refresh closeout blockers after code verification

**Files:**
- Modify: `docs/audits/2026-05-17-gray-release-readiness.md`
- Modify: `docs/audits/2026-05-17-cutover-gates.md`

- [x] Update the blocker list to remove the “latest push depends on legacy adapter” item once verification passes.
- [x] Keep the remaining launch blockers explicit: Bitable live validation, full crawl regression, multi-turn gray validation, and deployment automation.
