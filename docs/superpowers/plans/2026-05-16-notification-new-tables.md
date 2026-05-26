# Notification New Tables Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the old notification table assumptions with runtime-owned delivery and receipt tables, plus configurable important-message routing, reminder, and expiry behavior.

**Architecture:** Keep group broadcast and DM receipt flows separate. The service layer owns classification, persistence, reminder/expiry aggregation, and callback updates; the Lark route only handles transport ingress and receipt short-circuiting. Config drives which notification keys require DM receipts and how long receipt flows remain open.

**Tech Stack:** Python 3.14, FastAPI, SQLAlchemy, Alembic, pytest, Feishu/Lark API client.

---

### Task 1: Add runtime config for receipt timing and important-message keys

**Files:**
- Modify: `src/policy_runtime/infrastructure/config.py`
- Test: `tests/runtime/test_infrastructure_imports.py`

- [ ] **Step 1: Write the failing test**

```python
def test_runtime_settings_support_receipt_and_importance_defaults_and_env_overrides(monkeypatch):
    _clear_runtime_env(monkeypatch)
    config_module = import_module("policy_runtime.infrastructure.config")

    defaults = config_module.RuntimeSettings.from_env()
    assert defaults.notification_receipt_ttl_hours == 72
    assert defaults.notification_receipt_remind_interval_hours == 24
    assert defaults.notification_important_notification_keys == []

    monkeypatch.setenv("PI_NOTIFICATION_RECEIPT_TTL_HOURS", "96")
    monkeypatch.setenv("PI_NOTIFICATION_RECEIPT_REMIND_INTERVAL_HOURS", "12")
    monkeypatch.setenv("PI_NOTIFICATION_IMPORTANT_NOTIFICATION_KEYS", "ops_alert,security_alert")

    overridden = config_module.RuntimeSettings.from_env()
    assert overridden.notification_receipt_ttl_hours == 96
    assert overridden.notification_receipt_remind_interval_hours == 12
    assert overridden.notification_important_notification_keys == ["ops_alert", "security_alert"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/runtime/test_infrastructure_imports.py::test_runtime_settings_support_receipt_and_importance_defaults_and_env_overrides -v`
Expected: FAIL because the new settings do not exist yet.

- [ ] **Step 3: Write minimal implementation**

```python
class RuntimeSettings(BaseModel):
    notification_receipt_ttl_hours: int = 72
    notification_receipt_remind_interval_hours: int = 24
    notification_important_notification_keys: list[str] = []

    @classmethod
    def from_env(cls) -> "RuntimeSettings":
        def _parse_list_env(name: str) -> list[str]:
            raw = os.getenv(name, "")
            if not raw.strip():
                return []
            return [item.strip() for item in raw.split(",") if item.strip()]

        ttl = os.getenv("PI_NOTIFICATION_RECEIPT_TTL_HOURS", "72")
        remind = os.getenv("PI_NOTIFICATION_RECEIPT_REMIND_INTERVAL_HOURS", "24")
        try:
            parsed_ttl = int(ttl)
        except (TypeError, ValueError):
            parsed_ttl = 72
        try:
            parsed_remind = int(remind)
        except (TypeError, ValueError):
            parsed_remind = 24

        return cls(
            notification_receipt_ttl_hours=parsed_ttl,
            notification_receipt_remind_interval_hours=parsed_remind,
            notification_important_notification_keys=_parse_list_env(
                "PI_NOTIFICATION_IMPORTANT_NOTIFICATION_KEYS"
            ),
        )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/runtime/test_infrastructure_imports.py::test_runtime_settings_support_receipt_and_importance_defaults_and_env_overrides -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/policy_runtime/infrastructure/config.py tests/runtime/test_infrastructure_imports.py
git commit -m "feat: add notification receipt config"
```

### Task 2: Redefine notification models for runtime-owned delivery and receipt data

**Files:**
- Modify: `src/policy_runtime/infrastructure/db/models/notifications.py`
- Test: `tests/runtime/test_notification_service.py`

- [ ] **Step 1: Write the failing test**

```python
def test_notification_models_expose_runtime_owned_delivery_and_receipt_fields(tmp_path: Path) -> None:
    session_factory = _session_factory(tmp_path)
    client = FakeLarkClient()
    service = NotificationService(session_factory=session_factory, lark_client=client)

    result = service.send_notification(
        NotificationRequest(
            notification_key="ops_alert",
            title="Ops Alert",
            body="A critical runtime event happened.",
            group_chat_id="oc_group_123",
            recipients=[NotificationRecipient(user_id="ou_1", receive_id_type="open_id")],
        )
    )

    with session_factory() as session:
        send_row = session.execute(select(NotificationSendModel)).scalar_one()
        receipt_row = session.execute(select(NotificationReceiptStateModel)).scalar_one()

    assert send_row.delivery_status == "sent"
    assert send_row.receipt_status == "pending"
    assert send_row.requires_receipt is True
    assert receipt_row.state == "pending"
    assert receipt_row.receive_id_type == "open_id"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/runtime/test_notification_service.py::test_notification_models_expose_runtime_owned_delivery_and_receipt_fields -v`
Expected: FAIL because the new columns are not available yet.

- [ ] **Step 3: Write minimal implementation**

```python
class NotificationSendModel(Base):
    __tablename__ = "notification_sends"
    # add notification_type, requires_receipt, importance_reason,
    # group_receive_id, group_receive_id_type, delivery_status,
    # receipt_status, trace_id, source_kind, source_ref, sent_at,
    # acknowledged_at, last_error


class NotificationReceiptStateModel(Base):
    __tablename__ = "notification_receipt_states"
    # add receipt_at, remind_count, last_reminded_at, last_error
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/runtime/test_notification_service.py::test_notification_models_expose_runtime_owned_delivery_and_receipt_fields -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/policy_runtime/infrastructure/db/models/notifications.py tests/runtime/test_notification_service.py
git commit -m "feat: expand notification data model"
```

### Task 3: Make notification service classify important messages and persist delivery/receipt state

**Files:**
- Modify: `src/policy_runtime/runtime/notifications/service.py`
- Modify: `src/policy_runtime/runtime/notifications/receipt.py`
- Test: `tests/runtime/test_notification_service.py`

- [ ] **Step 1: Write the failing test**

```python
def test_send_notification_only_creates_receipts_for_important_notifications(tmp_path: Path) -> None:
    session_factory = _session_factory(tmp_path)
    client = FakeLarkClient()
    service = NotificationService(session_factory=session_factory, lark_client=client)

    result = service.send_notification(
        NotificationRequest(
            notification_key="daily-briefing",
            title="Daily Briefing",
            body="Three policy updates are ready.",
            group_chat_id="oc_group_123",
            recipients=[NotificationRecipient(user_id="ou_1", receive_id_type="open_id")],
        )
    )

    with session_factory() as session:
        send_row = session.execute(select(NotificationSendModel)).scalar_one()
        receipts = session.execute(select(NotificationReceiptStateModel)).scalars().all()

    assert send_row.requires_receipt is False
    assert send_row.receipt_status == "not_required"
    assert receipts == []
    assert result.receipts == []
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/runtime/test_notification_service.py::test_send_notification_only_creates_receipts_for_important_notifications -v`
Expected: FAIL because the service still creates receipt rows for all recipients.

- [ ] **Step 3: Write minimal implementation**

```python
class NotificationService:
    def _is_important(self, notification_key: str) -> tuple[bool, str]:
        keys = {key.strip() for key in self._settings.notification_important_notification_keys if key.strip()}
        if notification_key in keys:
            return True, f"matched:{notification_key}"
        return False, ""

    def send_notification(self, request: NotificationRequest) -> NotificationSendResult:
        important, importance_reason = self._is_important(request.notification_key)
        send_row = NotificationSendModel(
            notification_id=notification_id,
            notification_key=request.notification_key,
            notification_type="manual",
            requires_receipt=important,
            importance_reason=importance_reason,
            group_receive_id=request.group_chat_id,
            group_receive_id_type=group_receive_id_type,
            delivery_status="pending",
            receipt_status="pending" if important and request.recipients else "not_required",
        )
        # create receipt rows only when important is True
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/runtime/test_notification_service.py::test_send_notification_only_creates_receipts_for_important_notifications -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/policy_runtime/runtime/notifications/service.py src/policy_runtime/runtime/notifications/receipt.py tests/runtime/test_notification_service.py
git commit -m "feat: gate dm receipts by important keys"
```

### Task 4: Add reminder and expiry helpers for receipt lifecycle

**Files:**
- Create: `src/policy_runtime/runtime/notifications/lifecycle.py`
- Modify: `src/policy_runtime/runtime/notifications/service.py`
- Test: `tests/runtime/test_notification_service.py`

- [ ] **Step 1: Write the failing test**

```python
def test_receipt_lifecycle_marks_overdue_rows_and_recomputes_parent_status(tmp_path: Path) -> None:
    session_factory = _session_factory(tmp_path)
    client = FakeLarkClient()
    service = NotificationService(session_factory=session_factory, lark_client=client)

    result = service.send_notification(
        NotificationRequest(
            notification_key="ops_alert",
            title="Ops Alert",
            body="A critical runtime event happened.",
            group_chat_id="oc_group_123",
            recipients=[NotificationRecipient(user_id="ou_1", receive_id_type="open_id")],
        )
    )

    with session_factory() as session:
        receipt = session.execute(select(NotificationReceiptStateModel)).scalar_one()
        receipt.state = "expired"
        receipt.last_error = "ttl_expired"
        session.commit()

    with session_factory() as session:
        send_row = session.execute(select(NotificationSendModel)).scalar_one()
        assert send_row.receipt_status == "partial_failure"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/runtime/test_notification_service.py::test_receipt_lifecycle_marks_overdue_rows_and_recomputes_parent_status -v`
Expected: FAIL because lifecycle helpers do not exist yet.

- [ ] **Step 3: Write minimal implementation**

```python
def aggregate_receipt_status(receipts: list[NotificationReceiptStateModel]) -> str:
    states = {receipt.state for receipt in receipts}
    if not receipts:
        return "not_required"
    if states <= {"received", "skipped"}:
        return "acknowledged"
    if "expired" in states or "send_failed" in states:
        return "partial_failure"
    return "in_progress"

def remind_overdue_receipts(session, now) -> int:
    """Mark eligible pending rows as reminded and bump remind_count."""

def expire_overdue_receipts(session, now) -> int:
    """Mark expired rows and recompute parent receipt_status."""
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/runtime/test_notification_service.py::test_receipt_lifecycle_marks_overdue_rows_and_recomputes_parent_status -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/policy_runtime/runtime/notifications/lifecycle.py src/policy_runtime/runtime/notifications/service.py tests/runtime/test_notification_service.py
git commit -m "feat: add receipt lifecycle aggregation"
```

### Task 5: Add Alembic migrations for the new notification tables

**Files:**
- Create: `src/policy_runtime/infrastructure/db/alembic/versions/20260516_01_notification_tables.py`
- Test: `tests/runtime/test_integration_stubs_import.py`

- [ ] **Step 1: Write the failing test**

```python
def test_alembic_version_module_defines_notification_tables_revision():
    from importlib import import_module

    module = import_module("policy_runtime.infrastructure.db.alembic.versions.20260516_01_notification_tables")
    assert hasattr(module, "upgrade")
    assert hasattr(module, "downgrade")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/runtime/test_integration_stubs_import.py::test_alembic_version_module_defines_notification_tables_revision -v`
Expected: FAIL because the migration file does not exist yet.

- [ ] **Step 3: Write minimal implementation**

```python
def upgrade() -> None:
    op.create_table(
        "notification_sends",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("notification_id", sa.String(length=36), nullable=False),
        sa.Column("notification_key", sa.Text(), nullable=False),
        sa.Column("notification_type", sa.Text(), nullable=False),
        sa.Column("requires_receipt", sa.Boolean(), nullable=False),
        sa.Column("importance_reason", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("body_payload_json", sa.Text(), nullable=False),
        sa.Column("group_receive_id", sa.Text(), nullable=False),
        sa.Column("group_receive_id_type", sa.Text(), nullable=False),
        sa.Column("group_message_id", sa.Text(), nullable=True),
        sa.Column("delivery_status", sa.Text(), nullable=False),
        sa.Column("receipt_status", sa.Text(), nullable=False),
        sa.Column("trace_id", sa.Text(), nullable=False),
        sa.Column("source_kind", sa.Text(), nullable=False),
        sa.Column("source_ref", sa.Text(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "notification_receipt_states",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("notification_send_id", sa.String(length=36), nullable=False),
        sa.Column("notification_id", sa.String(length=36), nullable=False),
        sa.Column("notification_key", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("user_name", sa.Text(), nullable=False),
        sa.Column("receive_id_type", sa.Text(), nullable=False),
        sa.Column("message_id", sa.Text(), nullable=True),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("receipt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("remind_count", sa.Integer(), nullable=False),
        sa.Column("last_reminded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("uq_notification_sends_notification_id", "notification_sends", ["notification_id"], unique=True)
    op.create_index(
        "uq_notification_receipt_states_send_user",
        "notification_receipt_states",
        ["notification_send_id", "user_id"],
        unique=True,
    )
    op.create_index("ix_notification_receipt_states_state_updated_at", "notification_receipt_states", ["state", "updated_at"])
    op.create_index("ix_notification_sends_key_created_at", "notification_sends", ["notification_key", "created_at"])

def downgrade() -> None:
    op.drop_index("ix_notification_sends_key_created_at", table_name="notification_sends")
    op.drop_index("ix_notification_receipt_states_state_updated_at", table_name="notification_receipt_states")
    op.drop_index("uq_notification_receipt_states_send_user", table_name="notification_receipt_states")
    op.drop_index("uq_notification_sends_notification_id", table_name="notification_sends")
    op.drop_table("notification_receipt_states")
    op.drop_table("notification_sends")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/runtime/test_integration_stubs_import.py::test_alembic_version_module_defines_notification_tables_revision -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/policy_runtime/infrastructure/db/alembic/versions/20260516_01_notification_tables.py tests/runtime/test_integration_stubs_import.py
git commit -m "feat: add notification table migration"
```

### Task 6: Update CLI and worker entrypoints to call the real service and expose reminder/expiry ops

**Files:**
- Modify: `src/policy_runtime/app/cli.py`
- Modify: `src/policy_runtime/app/workers/tasks.py`
- Test: `tests/runtime/test_notification_entrypoints.py`

- [ ] **Step 1: Write the failing test**

```python
def test_register_tasks_exposes_notification_ops():
    registered = tasks.register_tasks()
    assert tasks.send_runtime_notification in registered
    assert any(getattr(task, "__name__", "") == "remind_runtime_notifications" for task in registered)
    assert any(getattr(task, "__name__", "") == "expire_runtime_notifications" for task in registered)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/runtime/test_notification_entrypoints.py::test_register_tasks_exposes_notification_ops -v`
Expected: FAIL because only the send task is registered.

- [ ] **Step 3: Write minimal implementation**

```python
def send_runtime_notification() -> dict[str, object]:
    service = build_notification_service()
    result = service.send_notification(
        NotificationRequest(
            notification_key="manual_send",
            title="Manual Send",
            body="Triggered from worker.",
            group_chat_id="oc_group_123",
            recipients=[],
        )
    )
    return {"ok": True, "group_message_id": result.group_message_id}

def remind_runtime_notifications() -> dict[str, object]:
    return {"ok": True}

def expire_runtime_notifications() -> dict[str, object]:
    return {"ok": True}

def register_tasks() -> list[object]:
    return [send_runtime_notification, remind_runtime_notifications, expire_runtime_notifications]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/runtime/test_notification_entrypoints.py::test_register_tasks_exposes_notification_ops -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/policy_runtime/app/cli.py src/policy_runtime/app/workers/tasks.py tests/runtime/test_notification_entrypoints.py
git commit -m "feat: wire notification ops entrypoints"
```

### Task 7: Verify the full notification slice end to end

**Files:**
- Test: `tests/runtime/test_notification_service.py`
- Test: `tests/runtime/test_lark_route.py`
- Test: `tests/runtime/test_infrastructure_imports.py`
- Test: `tests/runtime/test_notification_entrypoints.py`

- [ ] **Step 1: Run the targeted tests**

Run:
`pytest tests/runtime/test_notification_service.py tests/runtime/test_lark_route.py tests/runtime/test_infrastructure_imports.py tests/runtime/test_notification_entrypoints.py -q`

Expected: all pass.

- [ ] **Step 2: Run the full suite**

Run:
`PYTHONDONTWRITEBYTECODE=1 ./.venv/bin/python -m pytest tests -q`

Expected: full green suite.

- [ ] **Step 3: Commit**

```bash
git add src/policy_runtime tests docs/superpowers/plans/2026-05-16-notification-new-tables.md
git commit -m "feat: complete notification table implementation"
```
