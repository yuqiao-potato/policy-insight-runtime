# Runtime Prod Init Bootstrap Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a one-time production bootstrap package that can be committed into the repo, restored into an empty PostgreSQL database, and verified before first runtime launch.

**Architecture:** Add a small Python bootstrap helper module for manifest parsing, empty-database checks, and post-restore verification so the risky logic is testable. Keep the actual database restore in a checked-in `restore.sh` script that calls `pg_restore`, then uses the project CLI to run the guardrails and verification steps around it. Ship a real `pg_dump -Fc` artifact plus package metadata under `deploy/bootstrap/prod-init-2026-05-22/`.

**Tech Stack:** Python, argparse CLI, SQLAlchemy inspection, PostgreSQL `pg_dump` / `pg_restore`, Alembic, pytest, shell script.

---

### Task 1: Add Testable Bootstrap Helper Module

**Files:**
- Create: `src/policy_runtime/infrastructure/bootstrap/__init__.py`
- Create: `src/policy_runtime/infrastructure/bootstrap/prod_init.py`
- Create: `tests/runtime/test_prod_init_bootstrap.py`

- [ ] **Step 1: Write the failing manifest + empty-db tests**

```python
from pathlib import Path

from policy_runtime.infrastructure.bootstrap.prod_init import (
    ProdInitManifest,
    check_target_database_is_empty,
    load_prod_init_manifest,
)


def test_load_prod_init_manifest_reads_expected_fields(tmp_path: Path) -> None:
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        """
        {
          "package_version": "2026-05-22",
          "git_commit": "950982ef70db081edbf49dcc9ece5be5999f68cf",
          "expected_alembic_revision": "20260521_01_runtime_source_crawl_state",
          "dump_file": "runtime-prod-init.dump",
          "include": {
            "schemas": ["policy_insight"],
            "tables": [
              "policy_runtime.runtime_sources",
              "policy_runtime.runtime_crawl_runs",
              "policy_runtime.runtime_raw_contents",
              "policy_runtime.runtime_articles",
              "public.alembic_version"
            ]
          },
          "exclude": {
            "tables": [
              "policy_runtime.runtime_dispatch_leases",
              "public.notification_sends",
              "public.notification_receipt_states"
            ]
          }
        }
        """.strip(),
        encoding="utf-8",
    )

    manifest = load_prod_init_manifest(manifest_path)

    assert isinstance(manifest, ProdInitManifest)
    assert manifest.package_version == "2026-05-22"
    assert manifest.expected_alembic_revision == "20260521_01_runtime_source_crawl_state"
    assert manifest.dump_file == "runtime-prod-init.dump"


def test_check_target_database_is_empty_reports_existing_objects(monkeypatch) -> None:
    monkeypatch.setattr(
        "policy_runtime.infrastructure.bootstrap.prod_init.inspect_database_objects",
        lambda _database_url: {
            "schemas": {"public", "policy_runtime"},
            "tables": {("public", "notification_sends")},
        },
    )

    result = check_target_database_is_empty(
        "postgresql://localhost/policy_insight",
        required_schemas=["policy_insight", "policy_runtime"],
        required_tables=[
            ("public", "notification_sends"),
            ("public", "notification_receipt_states"),
        ],
    )

    assert result["ok"] is False
    assert "policy_runtime" in result["found_schemas"]
    assert ("public", "notification_sends") in result["found_tables"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
cd /Users/yuqiao/.config/superpowers/worktrees/policy-insight-runtime/spec-runtime-prod-init-bootstrap
/Users/yuqiao/policy-insight-runtime/.venv/bin/pytest tests/runtime/test_prod_init_bootstrap.py -q
```

Expected: FAIL with `ModuleNotFoundError` or missing symbol errors for `policy_runtime.infrastructure.bootstrap.prod_init`.

- [ ] **Step 3: Write the minimal bootstrap helper package**

```python
# src/policy_runtime/infrastructure/bootstrap/__init__.py
from policy_runtime.infrastructure.bootstrap.prod_init import (
    check_target_database_is_empty,
    collect_post_restore_stats,
    load_prod_init_manifest,
)
```

```python
# src/policy_runtime/infrastructure/bootstrap/prod_init.py
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import create_engine, inspect, text

from policy_runtime.infrastructure.db.session import _resolve_database_url


@dataclass(frozen=True)
class ProdInitManifest:
    package_version: str
    git_commit: str
    expected_alembic_revision: str
    dump_file: str
    include_schemas: tuple[str, ...]
    include_tables: tuple[str, ...]
    exclude_tables: tuple[str, ...]


def load_prod_init_manifest(path: str | Path) -> ProdInitManifest:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return ProdInitManifest(
        package_version=str(payload["package_version"]),
        git_commit=str(payload["git_commit"]),
        expected_alembic_revision=str(payload["expected_alembic_revision"]),
        dump_file=str(payload["dump_file"]),
        include_schemas=tuple(payload.get("include", {}).get("schemas", [])),
        include_tables=tuple(payload.get("include", {}).get("tables", [])),
        exclude_tables=tuple(payload.get("exclude", {}).get("tables", [])),
    )


def inspect_database_objects(database_url: str) -> dict[str, object]:
    engine = create_engine(_resolve_database_url(database_url), future=True)
    inspector = inspect(engine)
    schemas = set(inspector.get_schema_names())
    tables: set[tuple[str, str]] = set()
    for schema in schemas:
        try:
            for table_name in inspector.get_table_names(schema=schema):
                tables.add((schema, table_name))
        except Exception:
            continue
    engine.dispose()
    return {"schemas": schemas, "tables": tables}


def check_target_database_is_empty(
    database_url: str,
    *,
    required_schemas: list[str],
    required_tables: list[tuple[str, str]],
) -> dict[str, object]:
    inspected = inspect_database_objects(database_url)
    schemas = inspected["schemas"]
    tables = inspected["tables"]
    found_schemas = sorted(schema for schema in required_schemas if schema in schemas)
    found_tables = sorted(table for table in required_tables if table in tables)
    return {
        "ok": not found_schemas and not found_tables,
        "found_schemas": found_schemas,
        "found_tables": found_tables,
    }


def collect_post_restore_stats(database_url: str) -> dict[str, object]:
    engine = create_engine(_resolve_database_url(database_url), future=True)
    with engine.connect() as conn:
        alembic_revision = conn.execute(text("select version_num from alembic_version")).scalar()
        policy_events = conn.execute(text("select count(*) from policy_insight.policy_events")).scalar()
        knowledge_base = conn.execute(text("select count(*) from policy_insight.knowledge_base")).scalar()
        runtime_sources = conn.execute(text("select count(*) from policy_runtime.runtime_sources")).scalar()
        runtime_articles = conn.execute(text("select count(*) from policy_runtime.runtime_articles")).scalar()
        latest_articles = conn.execute(
            text(
                """
                select title, published_at
                from policy_runtime.runtime_articles
                order by published_at desc nulls last, id desc
                limit 5
                """
            )
        ).mappings().all()
    engine.dispose()
    return {
        "alembic_version": alembic_revision,
        "policy_events_count": int(policy_events or 0),
        "knowledge_base_count": int(knowledge_base or 0),
        "runtime_sources_count": int(runtime_sources or 0),
        "runtime_articles_count": int(runtime_articles or 0),
        "latest_runtime_articles": [dict(row) for row in latest_articles],
    }
```

- [ ] **Step 4: Run tests to verify they pass**

Run:

```bash
cd /Users/yuqiao/.config/superpowers/worktrees/policy-insight-runtime/spec-runtime-prod-init-bootstrap
/Users/yuqiao/policy-insight-runtime/.venv/bin/pytest tests/runtime/test_prod_init_bootstrap.py -q
```

Expected: PASS

- [ ] **Step 5: Commit**

```bash
cd /Users/yuqiao/.config/superpowers/worktrees/policy-insight-runtime/spec-runtime-prod-init-bootstrap
git add src/policy_runtime/infrastructure/bootstrap/__init__.py \
        src/policy_runtime/infrastructure/bootstrap/prod_init.py \
        tests/runtime/test_prod_init_bootstrap.py
git commit -m "feat: add prod init bootstrap helpers"
```

### Task 2: Expose Empty-Check and Verify Commands in CLI

**Files:**
- Modify: `src/policy_runtime/app/cli.py`
- Modify: `tests/runtime/test_notification_entrypoints.py`

- [ ] **Step 1: Write the failing CLI tests**

```python
def test_cli_prod_init_check_empty_emits_json(monkeypatch, capsys) -> None:
    from policy_runtime.app import cli

    monkeypatch.setattr(
        cli,
        "check_target_database_is_empty",
        lambda database_url, required_schemas, required_tables: {
            "ok": True,
            "found_schemas": [],
            "found_tables": [],
        },
    )

    exit_code = cli.main(
        [
            "prod-init-check-empty",
            "--database-url",
            "postgresql://localhost/policy_insight",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    assert '"ok": true' in captured.out.lower()


def test_cli_prod_init_verify_emits_post_restore_stats(monkeypatch, capsys) -> None:
    from policy_runtime.app import cli

    monkeypatch.setattr(
        cli,
        "collect_post_restore_stats",
        lambda database_url: {
            "alembic_version": "20260521_01_runtime_source_crawl_state",
            "policy_events_count": 12,
            "knowledge_base_count": 4,
            "runtime_sources_count": 7,
            "runtime_articles_count": 21,
            "latest_runtime_articles": [],
        },
    )

    exit_code = cli.main(
        [
            "prod-init-verify",
            "--database-url",
            "postgresql://localhost/policy_insight",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    assert "runtime_articles_count" in captured.out
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
cd /Users/yuqiao/.config/superpowers/worktrees/policy-insight-runtime/spec-runtime-prod-init-bootstrap
/Users/yuqiao/policy-insight-runtime/.venv/bin/pytest tests/runtime/test_notification_entrypoints.py -q
```

Expected: FAIL because the new CLI commands are not registered.

- [ ] **Step 3: Add the minimal CLI commands**

```python
# imports near top of src/policy_runtime/app/cli.py
from policy_runtime.infrastructure.bootstrap.prod_init import (
    check_target_database_is_empty,
    collect_post_restore_stats,
)
```

```python
# inside _build_parser()
prod_init_check = subparsers.add_parser("prod-init-check-empty")
prod_init_check.add_argument("--database-url", required=True)

prod_init_verify = subparsers.add_parser("prod-init-verify")
prod_init_verify.add_argument("--database-url", required=True)
```

```python
# inside main()
if args.command == "prod-init-check-empty":
    payload = check_target_database_is_empty(
        args.database_url,
        required_schemas=["policy_insight", "policy_runtime"],
        required_tables=[
            ("public", "notification_sends"),
            ("public", "notification_receipt_states"),
        ],
    )
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if payload.get("ok") else 1

if args.command == "prod-init-verify":
    payload = collect_post_restore_stats(args.database_url)
    print(json.dumps(payload, ensure_ascii=False))
    return 0
```

- [ ] **Step 4: Run tests to verify they pass**

Run:

```bash
cd /Users/yuqiao/.config/superpowers/worktrees/policy-insight-runtime/spec-runtime-prod-init-bootstrap
/Users/yuqiao/policy-insight-runtime/.venv/bin/pytest \
  tests/runtime/test_notification_entrypoints.py \
  tests/runtime/test_prod_init_bootstrap.py -q
```

Expected: PASS

- [ ] **Step 5: Commit**

```bash
cd /Users/yuqiao/.config/superpowers/worktrees/policy-insight-runtime/spec-runtime-prod-init-bootstrap
git add src/policy_runtime/app/cli.py tests/runtime/test_notification_entrypoints.py
git commit -m "feat: add prod init bootstrap cli commands"
```

### Task 3: Add Bootstrap Package Files and Guarded Restore Script

**Files:**
- Create: `deploy/bootstrap/prod-init-2026-05-22/README.md`
- Create: `deploy/bootstrap/prod-init-2026-05-22/manifest.json`
- Create: `deploy/bootstrap/prod-init-2026-05-22/restore.sh`

- [ ] **Step 1: Write the failing package-content tests**

```python
from pathlib import Path


def test_prod_init_manifest_lists_expected_includes_and_excludes() -> None:
    root = Path(__file__).resolve().parents[2]
    manifest = root.joinpath("deploy/bootstrap/prod-init-2026-05-22/manifest.json").read_text(
        encoding="utf-8"
    )

    assert '"expected_alembic_revision": "20260521_01_runtime_source_crawl_state"' in manifest
    assert '"policy_runtime.runtime_dispatch_leases"' in manifest
    assert '"public.notification_sends"' in manifest


def test_prod_init_restore_script_contains_guardrails() -> None:
    root = Path(__file__).resolve().parents[2]
    script = root.joinpath("deploy/bootstrap/prod-init-2026-05-22/restore.sh").read_text(
        encoding="utf-8"
    )

    assert "PI_DATABASE_URL" in script
    assert "pg_restore" in script
    assert "--single-transaction" in script
    assert "--exit-on-error" in script
    assert "prod-init-check-empty" in script
    assert "prod-init-verify" in script


def test_prod_init_readme_shows_single_restore_command() -> None:
    root = Path(__file__).resolve().parents[2]
    readme = root.joinpath("deploy/bootstrap/prod-init-2026-05-22/README.md").read_text(
        encoding="utf-8"
    )

    assert "bash deploy/bootstrap/prod-init-2026-05-22/restore.sh" in readme
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
cd /Users/yuqiao/.config/superpowers/worktrees/policy-insight-runtime/spec-runtime-prod-init-bootstrap
/Users/yuqiao/policy-insight-runtime/.venv/bin/pytest tests/runtime/test_prod_init_bootstrap.py -q
```

Expected: FAIL because the bootstrap package files do not exist yet.

- [ ] **Step 3: Create the package files**

```json
// deploy/bootstrap/prod-init-2026-05-22/manifest.json
{
  "package_version": "2026-05-22",
  "git_commit": "950982ef70db081edbf49dcc9ece5be5999f68cf",
  "expected_alembic_revision": "20260521_01_runtime_source_crawl_state",
  "dump_file": "runtime-prod-init.dump",
  "include": {
    "schemas": ["policy_insight"],
    "tables": [
      "policy_runtime.runtime_sources",
      "policy_runtime.runtime_crawl_runs",
      "policy_runtime.runtime_raw_contents",
      "policy_runtime.runtime_articles",
      "public.alembic_version"
    ]
  },
  "exclude": {
    "tables": [
      "policy_runtime.runtime_dispatch_leases",
      "public.notification_sends",
      "public.notification_receipt_states"
    ]
  }
}
```

```bash
#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
PACKAGE_DIR="$ROOT_DIR/deploy/bootstrap/prod-init-2026-05-22"
DUMP_PATH="$PACKAGE_DIR/runtime-prod-init.dump"
MANIFEST_PATH="$PACKAGE_DIR/manifest.json"

if [[ -z "${PI_DATABASE_URL:-}" ]]; then
  echo "PI_DATABASE_URL is required" >&2
  exit 1
fi

command -v psql >/dev/null
command -v pg_restore >/dev/null

if [[ -x "$ROOT_DIR/.venv/bin/python" ]]; then
  PYTHON_BIN="$ROOT_DIR/.venv/bin/python"
else
  PYTHON_BIN="$(command -v python3)"
fi

test -f "$DUMP_PATH"
test -f "$MANIFEST_PATH"

CURRENT_COMMIT="$(git -C "$ROOT_DIR" rev-parse HEAD)"
MANIFEST_COMMIT="$("$PYTHON_BIN" - <<'PY'
import json, pathlib
manifest = json.loads(pathlib.Path("$MANIFEST_PATH").read_text(encoding="utf-8"))
print(manifest["git_commit"])
PY
)"

if [[ "$CURRENT_COMMIT" != "$MANIFEST_COMMIT" ]]; then
  echo "warning: current commit ($CURRENT_COMMIT) differs from manifest commit ($MANIFEST_COMMIT)" >&2
fi

"$PYTHON_BIN" -m policy_runtime.app.cli prod-init-check-empty --database-url "$PI_DATABASE_URL"

pg_restore \
  --dbname="$PI_DATABASE_URL" \
  --no-owner \
  --no-privileges \
  --single-transaction \
  --exit-on-error \
  "$DUMP_PATH"

if [[ -x "$ROOT_DIR/.venv/bin/alembic" ]]; then
  ALEMBIC_BIN="$ROOT_DIR/.venv/bin/alembic"
else
  ALEMBIC_BIN="$(command -v alembic)"
fi

PI_DATABASE_URL="$PI_DATABASE_URL" "$ALEMBIC_BIN" upgrade head
"$PYTHON_BIN" -m policy_runtime.app.cli prod-init-verify --database-url "$PI_DATABASE_URL"
```

```md
# Runtime Production Init Bootstrap

## Restore

```bash
export PI_DATABASE_URL='postgresql://user:pass@host:5432/dbname'
bash deploy/bootstrap/prod-init-2026-05-22/restore.sh
```

## Notes

- Target database must be empty.
- `psql`, `pg_restore`, and Alembic must be available.
- The script restores the bootstrap dump, runs `alembic upgrade head`, then prints verification stats.
```

- [ ] **Step 4: Run tests to verify they pass**

Run:

```bash
cd /Users/yuqiao/.config/superpowers/worktrees/policy-insight-runtime/spec-runtime-prod-init-bootstrap
/Users/yuqiao/policy-insight-runtime/.venv/bin/pytest tests/runtime/test_prod_init_bootstrap.py -q
```

Expected: PASS

- [ ] **Step 5: Mark the restore script executable and commit**

```bash
cd /Users/yuqiao/.config/superpowers/worktrees/policy-insight-runtime/spec-runtime-prod-init-bootstrap
chmod +x deploy/bootstrap/prod-init-2026-05-22/restore.sh
git add deploy/bootstrap/prod-init-2026-05-22/README.md \
        deploy/bootstrap/prod-init-2026-05-22/manifest.json \
        deploy/bootstrap/prod-init-2026-05-22/restore.sh \
        tests/runtime/test_prod_init_bootstrap.py
git commit -m "feat: add prod init bootstrap package scaffolding"
```

### Task 4: Wire the Bootstrap Package into Import and Doc Regression Coverage

**Files:**
- Modify: `tests/runtime/test_integration_stubs_import.py`
- Modify: `tests/runtime/test_prod_init_bootstrap.py`

- [ ] **Step 1: Write the failing integration assertions**

```python
def test_runtime_repo_contains_prod_init_bootstrap_package() -> None:
    root = Path(__file__).resolve().parents[2]

    assert root.joinpath("deploy/bootstrap/prod-init-2026-05-22/runtime-prod-init.dump").exists()
    assert root.joinpath("deploy/bootstrap/prod-init-2026-05-22/manifest.json").exists()
    assert root.joinpath("deploy/bootstrap/prod-init-2026-05-22/restore.sh").exists()


def test_runtime_bootstrap_restore_script_mentions_alembic_upgrade_head() -> None:
    root = Path(__file__).resolve().parents[2]
    script = root.joinpath("deploy/bootstrap/prod-init-2026-05-22/restore.sh").read_text(
        encoding="utf-8"
    )

    assert "upgrade head" in script
    assert "prod-init-verify" in script
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
cd /Users/yuqiao/.config/superpowers/worktrees/policy-insight-runtime/spec-runtime-prod-init-bootstrap
/Users/yuqiao/policy-insight-runtime/.venv/bin/pytest \
  tests/runtime/test_integration_stubs_import.py \
  tests/runtime/test_prod_init_bootstrap.py -q
```

Expected: FAIL because the dump artifact does not exist yet.

- [ ] **Step 3: Add the integration assertions**

```python
# append near the end of tests/runtime/test_integration_stubs_import.py
def test_runtime_repo_contains_prod_init_bootstrap_package() -> None:
    root = Path(__file__).resolve().parents[2]

    assert root.joinpath("deploy/bootstrap/prod-init-2026-05-22/runtime-prod-init.dump").exists()
    assert root.joinpath("deploy/bootstrap/prod-init-2026-05-22/manifest.json").exists()
    assert root.joinpath("deploy/bootstrap/prod-init-2026-05-22/restore.sh").exists()
```

- [ ] **Step 4: Re-run the relevant tests**

Run:

```bash
cd /Users/yuqiao/.config/superpowers/worktrees/policy-insight-runtime/spec-runtime-prod-init-bootstrap
/Users/yuqiao/policy-insight-runtime/.venv/bin/pytest \
  tests/runtime/test_integration_stubs_import.py \
  tests/runtime/test_prod_init_bootstrap.py \
  tests/runtime/test_notification_entrypoints.py -q
```

Expected: still FAIL, but now only because the real dump file has not been generated yet.

- [ ] **Step 5: Commit**

```bash
cd /Users/yuqiao/.config/superpowers/worktrees/policy-insight-runtime/spec-runtime-prod-init-bootstrap
git add tests/runtime/test_integration_stubs_import.py tests/runtime/test_prod_init_bootstrap.py
git commit -m "test: assert prod init bootstrap package presence"
```

### Task 5: Generate and Add the Real Bootstrap Dump Artifact

**Files:**
- Create: `deploy/bootstrap/prod-init-2026-05-22/runtime-prod-init.dump`
- Modify: `deploy/bootstrap/prod-init-2026-05-22/manifest.json`

- [ ] **Step 1: Verify the local source database is reachable**

Run:

```bash
export LOCAL_DATABASE_URL='postgresql://policy_insight:policy_insight@localhost:5432/policy_insight'
psql "$LOCAL_DATABASE_URL" -c "select current_database();"
psql "$LOCAL_DATABASE_URL" -c "select count(*) from policy_insight.policy_events;"
psql "$LOCAL_DATABASE_URL" -c "select count(*) from policy_runtime.runtime_articles;"
```

Expected: all commands succeed and print non-error row counts.

- [ ] **Step 2: Generate the bootstrap dump**

Run:

```bash
cd /Users/yuqiao/.config/superpowers/worktrees/policy-insight-runtime/spec-runtime-prod-init-bootstrap
export LOCAL_DATABASE_URL='postgresql://policy_insight:policy_insight@localhost:5432/policy_insight'
pg_dump "$LOCAL_DATABASE_URL" \
  --format=custom \
  --no-owner \
  --no-privileges \
  --schema=policy_insight \
  --table=policy_runtime.runtime_sources \
  --table=policy_runtime.runtime_crawl_runs \
  --table=policy_runtime.runtime_raw_contents \
  --table=policy_runtime.runtime_articles \
  --table=public.alembic_version \
  --file=deploy/bootstrap/prod-init-2026-05-22/runtime-prod-init.dump
```

Expected: file `deploy/bootstrap/prod-init-2026-05-22/runtime-prod-init.dump` exists.

- [ ] **Step 3: Update the manifest with final export metadata**

```json
{
  "package_version": "2026-05-22",
  "exported_at": "2026-05-22T00:00:00+08:00",
  "git_commit": "950982ef70db081edbf49dcc9ece5be5999f68cf",
  "expected_alembic_revision": "20260521_01_runtime_source_crawl_state",
  "dump_file": "runtime-prod-init.dump",
  "source_database": "policy_insight@localhost:5432/policy_insight",
  "include": {
    "schemas": ["policy_insight"],
    "tables": [
      "policy_runtime.runtime_sources",
      "policy_runtime.runtime_crawl_runs",
      "policy_runtime.runtime_raw_contents",
      "policy_runtime.runtime_articles",
      "public.alembic_version"
    ]
  },
  "exclude": {
    "tables": [
      "policy_runtime.runtime_dispatch_leases",
      "public.notification_sends",
      "public.notification_receipt_states"
    ]
  }
}
```

- [ ] **Step 4: Run tests to verify the repository-level assertions now pass**

Run:

```bash
cd /Users/yuqiao/.config/superpowers/worktrees/policy-insight-runtime/spec-runtime-prod-init-bootstrap
/Users/yuqiao/policy-insight-runtime/.venv/bin/pytest \
  tests/runtime/test_prod_init_bootstrap.py \
  tests/runtime/test_integration_stubs_import.py \
  tests/runtime/test_notification_entrypoints.py -q
```

Expected: PASS

- [ ] **Step 5: Commit**

```bash
cd /Users/yuqiao/.config/superpowers/worktrees/policy-insight-runtime/spec-runtime-prod-init-bootstrap
git add deploy/bootstrap/prod-init-2026-05-22/runtime-prod-init.dump \
        deploy/bootstrap/prod-init-2026-05-22/manifest.json
git commit -m "chore: add prod init bootstrap dump artifact"
```

### Task 6: Dry-Run the End-to-End Restore Flow on an Empty Database

**Files:**
- Modify: `deploy/bootstrap/prod-init-2026-05-22/README.md` (only if dry-run reveals missing guidance)
- Modify: `deploy/bootstrap/prod-init-2026-05-22/restore.sh` (only if dry-run reveals a real bug)

- [ ] **Step 1: Create a disposable empty database**

Run:

```bash
dropdb --if-exists policy_insight_prod_init_dryrun
createdb policy_insight_prod_init_dryrun
export DRYRUN_DATABASE_URL='postgresql://policy_insight:policy_insight@localhost:5432/policy_insight_prod_init_dryrun'
psql "$DRYRUN_DATABASE_URL" -c "select current_database();"
```

Expected: empty disposable database exists.

- [ ] **Step 2: Run the real restore script against the empty database**

Run:

```bash
cd /Users/yuqiao/.config/superpowers/worktrees/policy-insight-runtime/spec-runtime-prod-init-bootstrap
export PI_DATABASE_URL="$DRYRUN_DATABASE_URL"
bash deploy/bootstrap/prod-init-2026-05-22/restore.sh
```

Expected: restore succeeds, Alembic upgrade succeeds, verification stats print at the end.

- [ ] **Step 3: Run the focused regression tests after the dry-run**

Run:

```bash
cd /Users/yuqiao/.config/superpowers/worktrees/policy-insight-runtime/spec-runtime-prod-init-bootstrap
/Users/yuqiao/policy-insight-runtime/.venv/bin/pytest \
  tests/runtime/test_prod_init_bootstrap.py \
  tests/runtime/test_integration_stubs_import.py \
  tests/runtime/test_notification_entrypoints.py -q
```

Expected: PASS

- [ ] **Step 4: If the dry-run required script/doc fixes, patch only the root cause and re-run Step 2 and Step 3**

```bash
# Re-run exactly:
bash deploy/bootstrap/prod-init-2026-05-22/restore.sh
/Users/yuqiao/policy-insight-runtime/.venv/bin/pytest \
  tests/runtime/test_prod_init_bootstrap.py \
  tests/runtime/test_integration_stubs_import.py \
  tests/runtime/test_notification_entrypoints.py -q
```

Expected: both commands PASS cleanly.

- [ ] **Step 5: Commit the final polish**

```bash
cd /Users/yuqiao/.config/superpowers/worktrees/policy-insight-runtime/spec-runtime-prod-init-bootstrap
git add deploy/bootstrap/prod-init-2026-05-22/README.md \
        deploy/bootstrap/prod-init-2026-05-22/restore.sh
git commit -m "fix: polish prod init bootstrap restore flow"
```

## Self-Review

- Spec coverage:
  - initialization package structure: covered in Task 3 and Task 5
  - empty database guardrail: covered in Task 1 and Task 2
  - restore flow with `pg_restore` + `alembic upgrade head`: covered in Task 3 and Task 6
  - excluded runtime-state tables: covered in Task 3 manifest assertions
  - production verification output: covered in Task 1, Task 2, and Task 6
- Placeholder scan:
  - no unresolved placeholder markers
  - no ambiguous “add validation afterwards” steps
- Type consistency:
  - helper function names (`load_prod_init_manifest`, `check_target_database_is_empty`, `collect_post_restore_stats`) are used consistently across Tasks 1-6
