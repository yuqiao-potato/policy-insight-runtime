import json
import os
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config

from policy_runtime.infrastructure.bootstrap.prod_init import (
    ProdInitManifest,
    check_target_database_is_empty,
    collect_post_restore_stats,
    inspect_database_objects,
    load_prod_init_manifest,
)
from policy_runtime.infrastructure.db.session import _resolve_database_url


BOOTSTRAP_PACKAGE_DIR = (
    Path(__file__).resolve().parents[2]
    / "deploy/bootstrap/prod-init-2026-05-22"
)
BOOTSTRAP_EXPORTED_AT = "2026-05-22T09:26:17+0800"
BOOTSTRAP_GIT_COMMIT = "d17abe27bc23ad300c8369f148473e2e62a9760b"
BOOTSTRAP_EXPECTED_REVISION = "20260522_01_notification_schema_bridge"
LEGACY_PRE_BRIDGE_REVISION = "20260521_01_runtime_source_crawl_state"


def test_load_prod_init_manifest_reads_expected_fields(tmp_path: Path) -> None:
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        """
        {
          "package_version": "2026-05-22",
          "exported_at": "2026-05-22T09:26:17+0800",
          "git_commit": "d17abe27bc23ad300c8369f148473e2e62a9760b",
          "expected_alembic_revision": "20260522_01_notification_schema_bridge",
          "dump_file": "runtime-prod-init.dump",
          "source_database": "policy_insight@localhost:5432/policy_insight",
          "include": {
            "schemas": ["policy_insight", "policy_runtime"],
            "tables": [
              "public.alembic_version"
            ]
          },
          "exclude": {
            "tables": [
              "policy_runtime.runtime_dispatch_leases"
            ]
          }
        }
        """.strip(),
        encoding="utf-8",
    )

    manifest = load_prod_init_manifest(manifest_path)

    assert isinstance(manifest, ProdInitManifest)
    assert manifest.package_version == "2026-05-22"
    assert manifest.exported_at == BOOTSTRAP_EXPORTED_AT
    assert manifest.git_commit == BOOTSTRAP_GIT_COMMIT
    assert manifest.expected_alembic_revision == BOOTSTRAP_EXPECTED_REVISION
    assert manifest.dump_file == "runtime-prod-init.dump"
    assert manifest.source_database == "policy_insight@localhost:5432/policy_insight"
    assert manifest.include_schemas == ("policy_insight", "policy_runtime")
    assert manifest.include_tables == ("public.alembic_version",)
    assert manifest.exclude_tables == ("policy_runtime.runtime_dispatch_leases",)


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
            ("policy_insight", "notification_sends"),
            ("policy_insight", "notification_receipt_states"),
            ("public", "alembic_version"),
        ],
    )

    assert result["ok"] is False
    assert "policy_runtime" in result["found_schemas"]
    assert ("public", "notification_sends") in result["found_tables"]


def test_inspect_database_objects_surfaces_errors_and_disposes_engine(monkeypatch) -> None:
    class FakeEngine:
        def __init__(self) -> None:
            self.disposed = False

        def dispose(self) -> None:
            self.disposed = True

    class FakeInspector:
        def get_schema_names(self) -> list[str]:
            return ["public"]

        def get_table_names(self, *, schema: str) -> list[str]:
            raise RuntimeError("inspection failed")

    fake_engine = FakeEngine()

    monkeypatch.setattr(
        "policy_runtime.infrastructure.bootstrap.prod_init.create_engine",
        lambda _database_url, future=True: fake_engine,
    )
    monkeypatch.setattr(
        "policy_runtime.infrastructure.bootstrap.prod_init.inspect",
        lambda _engine: FakeInspector(),
    )

    try:
        inspect_database_objects("postgresql://localhost/policy_insight")
    except RuntimeError as exc:
        assert str(exc) == "inspection failed"
    else:
        raise AssertionError("Expected inspect_database_objects to raise RuntimeError")

    assert fake_engine.disposed is True


def test_collect_post_restore_stats_serializes_latest_article_datetimes(
    monkeypatch,
) -> None:
    class FakeResult:
        def __init__(self, scalar_value=None, rows=None) -> None:
            self._scalar_value = scalar_value
            self._rows = rows or []

        def scalar(self):
            return self._scalar_value

        def mappings(self):
            return self

        def all(self):
            return list(self._rows)

    class FakeConnection:
        def execute(self, statement):
            sql = str(statement)
            if "select version_num from alembic_version" in sql:
                return FakeResult(BOOTSTRAP_EXPECTED_REVISION)
            if "select count(*) from policy_insight.policy_events" in sql:
                return FakeResult(359)
            if "select count(*) from policy_insight.knowledge_base" in sql:
                return FakeResult(151)
            if "select count(*) from policy_runtime.runtime_sources" in sql:
                return FakeResult(60)
            if "select count(*) from policy_runtime.runtime_articles" in sql:
                return FakeResult(68)
            if "from policy_runtime.runtime_articles" in sql:
                return FakeResult(
                    rows=[
                        {
                            "title": "Latest article",
                            "published_at": datetime(
                                2026, 5, 21, 19, 28, 29, tzinfo=timezone.utc
                            ),
                        },
                        {"title": "Undated article", "published_at": None},
                    ]
                )
            raise AssertionError(f"Unexpected SQL: {sql}")

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    class FakeEngine:
        def __init__(self) -> None:
            self.disposed = False

        def connect(self):
            return FakeConnection()

        def dispose(self) -> None:
            self.disposed = True

    fake_engine = FakeEngine()
    monkeypatch.setattr(
        "policy_runtime.infrastructure.bootstrap.prod_init.create_engine",
        lambda _database_url, future=True: fake_engine,
    )

    payload = collect_post_restore_stats("postgresql://localhost/policy_insight")

    assert payload["alembic_version"] == BOOTSTRAP_EXPECTED_REVISION
    assert payload["policy_events_count"] == 359
    assert payload["knowledge_base_count"] == 151
    assert payload["runtime_sources_count"] == 60
    assert payload["runtime_articles_count"] == 68
    assert payload["latest_runtime_articles"] == [
        {"title": "Latest article", "published_at": "2026-05-21T19:28:29+00:00"},
        {"title": "Undated article", "published_at": None},
    ]
    assert fake_engine.disposed is True


def test_prod_init_package_manifest_has_expected_contents() -> None:
    manifest_path = BOOTSTRAP_PACKAGE_DIR / "manifest.json"

    manifest = load_prod_init_manifest(manifest_path)

    assert isinstance(manifest, ProdInitManifest)
    assert manifest.package_version == "2026-05-22"
    assert manifest.exported_at == BOOTSTRAP_EXPORTED_AT
    assert manifest.git_commit == BOOTSTRAP_GIT_COMMIT
    assert manifest.expected_alembic_revision == BOOTSTRAP_EXPECTED_REVISION
    assert manifest.dump_file == "runtime-prod-init.dump"
    assert manifest.source_database == "policy_insight@localhost:5432/policy_insight"
    assert manifest.include_schemas == ("policy_insight", "policy_runtime")
    assert manifest.include_tables == ("public.alembic_version",)
    assert manifest.exclude_tables == ("policy_runtime.runtime_dispatch_leases",)


def test_prod_init_restore_script_contains_guardrails() -> None:
    restore_path = BOOTSTRAP_PACKAGE_DIR / "restore.sh"

    contents = restore_path.read_text(encoding="utf-8")

    for expected_snippet in (
        "PI_DATABASE_URL",
        "pg_restore",
        "--file=-",
        "SET transaction_timeout = 0;",
        "CREATE SCHEMA public;",
        "COMMENT ON SCHEMA public IS 'standard public schema';",
        'psql "$PI_DATABASE_URL" -v ON_ERROR_STOP=1 -1',
        "prod-init-check-empty",
        "prod-init-verify",
        "git_commit",
        "dump_file",
    ):
        assert expected_snippet in contents

    assert contents.index("ALEMBIC_BIN") < contents.index("\npg_restore \\")
    assert contents.index("command -v alembic") < contents.index("\npg_restore \\")
    assert 'manifest["dump_file"]' in contents
    assert 'manifest["git_commit"]' in contents
    assert "_resolve_database_url" in contents
    assert 'export PYTHONPATH="$ROOT_DIR/src${PYTHONPATH:+:$PYTHONPATH}"' in contents
    assert 'mktemp "${TMPDIR:-/tmp}/prod-init-alembic.' in contents
    assert '"$ALEMBIC_BIN" -c "$ALEMBIC_CONFIG_PATH" upgrade head' in contents
    assert "--dbname=" not in contents
    assert "--single-transaction" not in contents
    assert "--exit-on-error" not in contents


def test_runtime_bootstrap_restore_script_mentions_alembic_upgrade_head() -> None:
    restore_path = BOOTSTRAP_PACKAGE_DIR / "restore.sh"

    contents = restore_path.read_text(encoding="utf-8")

    assert "upgrade head" in contents
    assert "prod-init-verify" in contents


def test_notification_schema_bridge_migrates_legacy_public_tables_when_tools_available() -> None:
    if subprocess.run(["bash", "-lc", "command -v psql >/dev/null"], check=False).returncode != 0:
        return

    root = Path(__file__).resolve().parents[2]
    database_name = f"pi_notification_bridge_{uuid.uuid4().hex[:8]}"
    admin_url = "postgresql://policy_insight:policy_insight@localhost:5432/postgres"
    database_url = f"postgresql://policy_insight:policy_insight@localhost:5432/{database_name}"
    env = os.environ.copy()
    env["PYTHONPATH"] = f"{root / 'src'}:{env.get('PYTHONPATH', '')}".rstrip(":")
    env["PI_DATABASE_URL"] = database_url
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", _resolve_database_url(database_url))

    try:
        subprocess.run(
            [
                "psql",
                admin_url,
                "-v",
                "ON_ERROR_STOP=1",
                "-c",
                f"DROP DATABASE IF EXISTS {database_name} WITH (FORCE);",
                "-c",
                f"CREATE DATABASE {database_name};",
            ],
            cwd=root,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        command.upgrade(cfg, LEGACY_PRE_BRIDGE_REVISION)
        legacy_tables = subprocess.run(
            [
                "psql",
                database_url,
                "-Atqc",
                (
                    "select schemaname || '.' || tablename "
                    "from pg_tables "
                    "where tablename in ('notification_sends','notification_receipt_states') "
                    "order by 1;"
                ),
            ],
            cwd=root,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip().splitlines()
        assert legacy_tables == [
            "public.notification_receipt_states",
            "public.notification_sends",
        ]

        command.upgrade(cfg, "head")
        migrated_tables = subprocess.run(
            [
                "psql",
                database_url,
                "-Atqc",
                (
                    "select schemaname || '.' || tablename "
                    "from pg_tables "
                    "where tablename in ('notification_sends','notification_receipt_states') "
                    "order by 1;"
                ),
            ],
            cwd=root,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip().splitlines()
        assert migrated_tables == [
            "policy_insight.notification_receipt_states",
            "policy_insight.notification_sends",
        ]
    finally:
        subprocess.run(
            [
                "psql",
                admin_url,
                "-v",
                "ON_ERROR_STOP=1",
                "-c",
                f"DROP DATABASE IF EXISTS {database_name} WITH (FORCE);",
            ],
            cwd=root,
            env=env,
            check=False,
            capture_output=True,
            text=True,
        )


def test_prod_init_empty_check_rejects_legacy_and_bootstrapped_objects_when_tools_available() -> None:
    if subprocess.run(["bash", "-lc", "command -v psql >/dev/null"], check=False).returncode != 0:
        return

    root = Path(__file__).resolve().parents[2]
    admin_url = "postgresql://policy_insight:policy_insight@localhost:5432/postgres"
    required_schemas = ["policy_insight", "policy_runtime"]
    required_tables = [
        ("public", "notification_sends"),
        ("public", "notification_receipt_states"),
        ("policy_insight", "notification_sends"),
        ("policy_insight", "notification_receipt_states"),
        ("public", "alembic_version"),
    ]

    def _run_case(*, name: str, setup_sql: str) -> dict[str, object]:
        database_name = f"{name}_{uuid.uuid4().hex[:8]}"
        database_url = f"postgresql://policy_insight:policy_insight@localhost:5432/{database_name}"
        env = os.environ.copy()
        env["PYTHONPATH"] = f"{root / 'src'}:{env.get('PYTHONPATH', '')}".rstrip(":")
        try:
            subprocess.run(
                [
                    "psql",
                    admin_url,
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-c",
                    f"DROP DATABASE IF EXISTS {database_name} WITH (FORCE);",
                    "-c",
                    f"CREATE DATABASE {database_name};",
                ],
                cwd=root,
                env=env,
                check=True,
                capture_output=True,
                text=True,
            )
            subprocess.run(
                ["psql", database_url, "-v", "ON_ERROR_STOP=1", "-c", setup_sql],
                cwd=root,
                env=env,
                check=True,
                capture_output=True,
                text=True,
            )
            return check_target_database_is_empty(
                database_url,
                required_schemas=required_schemas,
                required_tables=required_tables,
            )
        finally:
            subprocess.run(
                [
                    "psql",
                    admin_url,
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-c",
                    f"DROP DATABASE IF EXISTS {database_name} WITH (FORCE);",
                ],
                cwd=root,
                env=env,
                check=False,
                capture_output=True,
                text=True,
            )

    public_notification = _run_case(
        name="pi_guard_public_notification",
        setup_sql="create table public.notification_sends (id text primary key);",
    )
    assert public_notification["ok"] is False
    assert public_notification["found_schemas"] == []
    assert public_notification["found_tables"] == [("public", "notification_sends")]

    policy_insight_notification = _run_case(
        name="pi_guard_policy_notification",
        setup_sql=(
            "create schema policy_insight; "
            "create table policy_insight.notification_receipt_states (id text primary key);"
        ),
    )
    assert policy_insight_notification["ok"] is False
    assert policy_insight_notification["found_schemas"] == ["policy_insight"]
    assert policy_insight_notification["found_tables"] == [
        ("policy_insight", "notification_receipt_states")
    ]

    public_alembic = _run_case(
        name="pi_guard_public_alembic",
        setup_sql="create table public.alembic_version (version_num text primary key);",
    )
    assert public_alembic["ok"] is False
    assert public_alembic["found_schemas"] == []
    assert public_alembic["found_tables"] == [("public", "alembic_version")]


def test_prod_init_readme_documents_restore_command() -> None:
    readme_path = BOOTSTRAP_PACKAGE_DIR / "README.md"

    contents = readme_path.read_text(encoding="utf-8")

    assert "bash deploy/bootstrap/prod-init-2026-05-22/restore.sh" in contents
