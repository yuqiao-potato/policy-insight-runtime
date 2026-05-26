from importlib import import_module
from logging.config import fileConfig
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory


def _missing_env_file_path() -> str:
    return str(Path(__file__).resolve().parents[2] / ".env.test-missing")


def test_deferred_integration_stubs_import():
    modules = [
        "policy_runtime.app.cli",
        "policy_runtime.app.workers.tasks",
        "policy_runtime.app.workers.runtime_celery",
        "policy_runtime.app.api.routes.lark",
        "policy_runtime.infrastructure.lark.client",
        "policy_runtime.infrastructure.lark.ingress_service",
        "policy_runtime.infrastructure.lark.long_connection",
        "policy_runtime.infrastructure.vector.qdrant",
        "policy_runtime.contracts.storage",
        "policy_runtime.domains.crawling.validation",
        "policy_runtime.domains.ops_status.service",
        "policy_runtime.domains.capability_intro.service",
        "policy_runtime.runtime.operations.service",
        "policy_runtime.runtime.operations.breaking_news",
    ]

    for module in modules:
        assert import_module(module) is not None


def test_deferred_integration_stub_minimal_contracts(monkeypatch):
    monkeypatch.setenv("PI_RUNTIME_ENV_FILE", _missing_env_file_path())
    for name in (
        "PI_LARK_VERIFICATION_TOKEN",
        "PI_LARK_ENCRYPT_KEY",
        "PI_LARK_DOMAIN",
        "PI_LARK_BOT_OPEN_ID",
        "PI_LARK_BOT_USER_ID",
        "PI_LARK_MESSAGE_DEDUP_TTL_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)

    cli = import_module("policy_runtime.app.cli")
    tasks = import_module("policy_runtime.app.workers.tasks")
    runtime_celery = import_module("policy_runtime.app.workers.runtime_celery")
    lark_client = import_module("policy_runtime.infrastructure.lark.client")
    ingress_service = import_module("policy_runtime.infrastructure.lark.ingress_service")
    long_connection = import_module("policy_runtime.infrastructure.lark.long_connection")
    config = import_module("policy_runtime.infrastructure.config")
    qdrant = import_module("policy_runtime.infrastructure.vector.qdrant")
    storage = import_module("policy_runtime.contracts.storage")
    ops_status = import_module("policy_runtime.domains.ops_status.service")
    capability_intro = import_module("policy_runtime.domains.capability_intro.service")

    assert callable(cli.main)
    assert tasks.register_tasks() == [
        tasks.send_runtime_notification,
        tasks.remind_runtime_notifications,
        tasks.expire_runtime_notifications,
        tasks.run_runtime_latest_push,
        tasks.run_runtime_generated_latest_push,
        tasks.run_runtime_crawl_dispatch,
        tasks.run_runtime_crawl_source,
        tasks.run_runtime_knowledge_rebuild,
        tasks.run_runtime_notification_replay,
        tasks.run_runtime_breaking_news_scan,
        tasks.run_runtime_bitable_workspace_sync,
        tasks.run_runtime_bitable_sync,
        tasks.run_runtime_bitable_rebuild,
        tasks.run_runtime_bitable_placeholder_audit,
        tasks.run_runtime_bitable_placeholder_clear,
        tasks.run_runtime_ops_diagnostics,
        tasks.run_runtime_daily_ops_diagnostics,
    ]
    celery_app = runtime_celery.create_runtime_celery_app()
    assert "runtime-dispatch-due-crawls" in celery_app.conf.beat_schedule
    assert "runtime-remind-notifications" in celery_app.conf.beat_schedule
    assert "runtime-expire-notifications" in celery_app.conf.beat_schedule
    assert "runtime-generated-latest-push-daily" in celery_app.conf.beat_schedule
    assert "runtime-breaking-news-scan" in celery_app.conf.beat_schedule
    assert "runtime-ops-diagnostics-daily" in celery_app.conf.beat_schedule
    assert "policy_runtime.runtime.notifications.remind" in celery_app.tasks
    assert "policy_runtime.runtime.notifications.expire" in celery_app.tasks
    assert "policy_runtime.runtime.operations.crawl_dispatch" in celery_app.tasks
    assert "policy_runtime.runtime.operations.crawl_source" in celery_app.tasks
    assert "policy_runtime.runtime.operations.generated_latest_push" in celery_app.tasks
    assert "policy_runtime.runtime.operations.breaking_news_scan" in celery_app.tasks
    assert "policy_runtime.runtime.operations.ops_diagnostics_daily" in celery_app.tasks
    client = lark_client.LarkClient()
    assert hasattr(lark_client, "LarkAPIError")
    assert callable(client.send_text)
    assert callable(client.send_card)
    assert callable(client.list_bitable_tables)
    assert callable(client.create_bitable_table)
    assert callable(client.list_bitable_fields)
    assert callable(client.create_bitable_field)
    assert callable(client.search_bitable_records)
    assert callable(client.list_bitable_records)
    assert callable(client.create_bitable_record)
    assert callable(client.update_bitable_record)
    assert callable(client.delete_bitable_record)
    assert callable(client.batch_delete_bitable_records)
    assert callable(client.batch_create_bitable_records)
    assert callable(client.add_drive_member)
    assert callable(ingress_service.process_lark_event_payload)
    assert callable(long_connection.run_lark_long_connection)
    settings = config.RuntimeSettings.from_env()
    assert settings.lark_verification_token == ""
    assert settings.lark_encrypt_key == ""
    assert settings.lark_domain == "https://open.feishu.cn"
    assert settings.lark_bot_open_id == ""
    assert settings.lark_bot_user_id == ""
    assert settings.lark_bitable_app_token == ""
    assert settings.lark_bitable_technical_table_name == "技术同步表"
    assert settings.lark_bitable_event_board_table_name == "运营事件看板"
    assert settings.lark_bitable_important_notification_table_name == "强通知运营看板"
    assert settings.lark_bitable_receipt_detail_table_name == "签收明细表"
    assert settings.lark_bitable_event_timeline_table_name == "事件时间线"
    assert settings.lark_message_dedup_ttl_seconds == 300
    assert qdrant.QdrantClientAdapter().collection_names() == [
        "policy_events",
        "articles",
        "memories",
    ]

    record = storage.StoredTraceRecord(
        resolved_domain="ops_status",
        decision_type="ops_status_qa",
    )
    assert record.model_dump() == {
        "resolved_domain": "ops_status",
        "decision_type": "ops_status_qa",
    }
    summary = ops_status.summarize_public_runtime_status()
    assert set(summary) == {
        "runtime_ok",
        "database_ready",
        "lark_configured",
        "router_llm_configured",
        "scheduler_observable",
    }
    assert capability_intro.get_capability_catalog() == {
        "supports": [
            "capability_intro",
            "inventory_qa",
            "ops_status_qa",
            "evidence_answer",
        ]
    }


def test_deferred_integration_config_examples_match_runtime_shape():
    root = Path(__file__).resolve().parents[2]

    env_example = root.joinpath(".env.example").read_text(encoding="utf-8")
    assert "PI_RUNTIME_ENV_FILE=" in env_example
    assert "PI_DATABASE_URL=" in env_example
    assert (
        "PI_DATABASE_URL=postgresql+psycopg://policy_insight:policy_insight@localhost:5432/policy_insight"
        in env_example
    )
    assert "PI_REDIS_URL=" in env_example
    assert "PI_LLM_PROVIDER=" in env_example
    assert "PI_LLM_API_KEY=" in env_example
    assert "PI_LLM_BASE_URL=" in env_example
    assert "PI_LLM_MODEL=" in env_example
    assert "PI_LLM_FALLBACK_ENABLED=" in env_example
    assert "PI_LLM_FALLBACK_PROVIDER=" in env_example
    assert "PI_LLM_FALLBACK_API_KEY=" in env_example
    assert "PI_LLM_FALLBACK_BASE_URL=" in env_example
    assert "PI_LLM_FALLBACK_MODEL=" in env_example
    assert "PI_GNEWS_API_KEY=" in env_example
    assert "PI_GNEWS_BASE_URL=" in env_example
    assert "PI_NEWSAPI_API_KEY=" in env_example
    assert "PI_NEWSAPI_BASE_URL=" in env_example
    assert "PI_BING_NEWS_API_KEY=" in env_example
    assert "PI_BING_NEWS_BASE_URL=" in env_example
    assert "PI_MEDIASTACK_API_KEY=" in env_example
    assert "PI_MEDIASTACK_BASE_URL=" in env_example
    assert "PI_LARK_APP_ID=" in env_example
    assert "PI_LARK_APP_SECRET=" in env_example
    assert "PI_LARK_DOMAIN=" in env_example
    assert "PI_LARK_VERIFICATION_TOKEN=" in env_example
    assert "PI_LARK_ENCRYPT_KEY=" in env_example
    assert "PI_LARK_BOT_OPEN_ID=" in env_example
    assert "PI_LARK_BOT_USER_ID=" in env_example
    assert "PI_LARK_BITABLE_APP_TOKEN=" in env_example
    assert "PI_LARK_BITABLE_TECHNICAL_TABLE_NAME=" in env_example
    assert "PI_LARK_BITABLE_EVENT_BOARD_TABLE_NAME=" in env_example
    assert "PI_LARK_BITABLE_IMPORTANT_NOTIFICATION_TABLE_NAME=" in env_example
    assert "PI_LARK_BITABLE_RECEIPT_DETAIL_TABLE_NAME=" in env_example
    assert "PI_LARK_BITABLE_EVENT_TIMELINE_TABLE_NAME=" in env_example
    assert "PI_LARK_MESSAGE_DEDUP_TTL_SECONDS=" in env_example
    assert "PI_LARK_MESSAGE_MAX_AGE_SECONDS=" in env_example
    assert "PI_BREAKING_NEWS_SCAN_INTERVAL_SECONDS=" in env_example
    assert "PI_BREAKING_NEWS_LOOKBACK_HOURS=" in env_example
    assert "PI_BREAKING_NEWS_SCAN_LIMIT=" in env_example
    assert "PI_BREAKING_NEWS_GROUP_TARGETS=" in env_example
    assert "PI_BREAKING_NEWS_DM_TARGETS=" in env_example
    assert "PI_BREAKING_NEWS_DM_TARGET_TYPE=" in env_example
    assert "QDRANT_URL=" in env_example

    alembic_ini = root.joinpath("alembic.ini").read_text(encoding="utf-8")
    assert "script_location = src/policy_runtime/infrastructure/db/alembic" in alembic_ini

    script_location = root.joinpath("src/policy_runtime/infrastructure/db/alembic")
    assert script_location.is_dir()
    assert script_location.joinpath("env.py").is_file()
    assert script_location.joinpath("script.py.mako").is_file()


def test_runtime_repo_ignores_local_env_and_python_caches():
    root = Path(__file__).resolve().parents[2]
    gitignore = root.joinpath(".gitignore").read_text(encoding="utf-8")

    assert ".env" in gitignore
    assert "__pycache__/" in gitignore


def test_runtime_crawling_defaults_exist_in_config_and_env_example():
    from policy_runtime.infrastructure.config import RuntimeSettings

    root = Path(__file__).resolve().parents[2]
    settings = RuntimeSettings.from_env()
    assert settings.database_url
    assert settings.runtime_crawl_schema == "policy_runtime"
    assert settings.runtime_crawl_dispatch_lease_ttl_seconds == 900
    assert settings.runtime_crawl_source_lease_ttl_seconds == 900
    assert settings.runtime_crawl_http_timeout_seconds == 15.0
    assert settings.runtime_crawl_http_max_retries == 2
    assert settings.runtime_crawl_http_backoff_seconds == 0.5
    assert settings.runtime_crawl_http_max_backoff_seconds == 4.0
    assert settings.runtime_crawl_seed_on_bootstrap is True

    env_example = root.joinpath(".env.example").read_text(encoding="utf-8")
    assert "PI_RUNTIME_CRAWL_SCHEMA=" in env_example
    assert "PI_RUNTIME_CRAWL_DISPATCH_LEASE_TTL_SECONDS=" in env_example
    assert "PI_RUNTIME_CRAWL_SOURCE_LEASE_TTL_SECONDS=" in env_example
    assert "PI_RUNTIME_CRAWL_HTTP_TIMEOUT_SECONDS=" in env_example
    assert "PI_RUNTIME_CRAWL_HTTP_MAX_RETRIES=" in env_example
    assert "PI_RUNTIME_CRAWL_HTTP_BACKOFF_SECONDS=" in env_example
    assert "PI_RUNTIME_CRAWL_HTTP_MAX_BACKOFF_SECONDS=" in env_example
    assert "PI_RUNTIME_CRAWL_SEED_ON_BOOTSTRAP=" in env_example


def test_deferred_integration_alembic_ini_supports_logging_config():
    root = Path(__file__).resolve().parents[2]

    fileConfig(root.joinpath("alembic.ini"), disable_existing_loggers=False)


def test_runtime_alembic_env_rewrites_database_url_to_installed_psycopg_driver():
    root = Path(__file__).resolve().parents[2]
    env_py = root.joinpath("src/policy_runtime/infrastructure/db/alembic/env.py").read_text(
        encoding="utf-8"
    )

    assert "resolve_database_url" in env_py
    assert "RuntimeSettings.from_env().database_url" in env_py
    assert 'config.set_main_option("sqlalchemy.url", _configured_database_url())' in env_py


def test_runtime_alembic_chain_bridges_legacy_policy_insight_baseline():
    root = Path(__file__).resolve().parents[2]
    cfg = Config(root.joinpath("alembic.ini"))
    script = ScriptDirectory.from_config(cfg)

    legacy = script.get_revision("20260507_000012")
    notification = script.get_revision("20260516_01_notification_tables")
    notification_bridge = script.get_revision(
        "20260522_01_notification_schema_bridge"
    )
    runtime_crawling = script.get_revision("20260517_01_runtime_crawling_tables")
    head = script.get_revision("20260522_01_notification_schema_bridge")

    assert legacy is not None
    assert notification is not None
    assert notification.down_revision == "20260507_000012"
    assert notification_bridge is not None
    assert notification_bridge.down_revision == "20260521_01_runtime_source_crawl_state"
    assert runtime_crawling is not None
    assert runtime_crawling.down_revision == "20260516_01_notification_tables"
    assert head is not None
    assert script.get_current_head() == "20260522_01_notification_schema_bridge"


def test_runtime_slice_docs_reference_llm_master_router():
    root = Path(__file__).resolve().parents[2]

    content = root.joinpath("docs/runtime-slice.md").read_text(encoding="utf-8")
    assert "LLM master-router" in content
    assert "domain-first" not in content
    assert "rule-first" not in content
    assert "bitable sync orchestration" not in content
    assert "runtime-owned Bitable adapters" in content


def test_readme_references_llm_master_router_runtime_identity():
    root = Path(__file__).resolve().parents[2]

    content = root.joinpath("README.md").read_text(encoding="utf-8")
    assert "LLM master-router" in content
    assert "domain-first" not in content


def test_runtime_repo_contains_prod_init_bootstrap_package():
    root = Path(__file__).resolve().parents[2]
    package_dir = root / "deploy/bootstrap/prod-init-2026-05-22"

    assert package_dir.joinpath("runtime-prod-init.dump").is_file()
    assert package_dir.joinpath("manifest.json").is_file()
    assert package_dir.joinpath("restore.sh").is_file()


def test_runtime_repo_contains_vendored_policy_insight_package():
    root = Path(__file__).resolve().parents[2]
    package_dir = root / "src/policy_insight"

    assert package_dir.joinpath("__init__.py").is_file()
    assert package_dir.joinpath("bootstrap/default_sources.json").is_file()
    assert package_dir.joinpath("services/knowledge_ops_service.py").is_file()
    assert package_dir.joinpath("services/pipeline_ops_service.py").is_file()


def test_vendored_policy_insight_substrate_imports_from_runtime_repo():
    root = Path(__file__).resolve().parents[2]
    vendored_root = root / "src/policy_insight"
    modules = [
        "policy_insight.services.source_seed_service",
        "policy_insight.services.knowledge_ops_service",
        "policy_insight.services.pipeline_ops_service",
        "policy_insight.db.session",
    ]

    for module_name in modules:
        module = import_module(module_name)
        assert module is not None
        assert Path(module.__file__).resolve().is_relative_to(vendored_root)


def test_vendored_policy_insight_settings_accept_runtime_list_env(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(
        "PI_NOTIFICATION_GROUP_DEFAULT_TARGETS",
        "oc_21ac71794b2d0f24a79b2110adcc533c",
    )
    monkeypatch.setenv("PI_LARK_BITABLE_FIELD_NAMES", '{"status":"状态"}')

    config = import_module("policy_insight.core.config")
    config.get_settings.cache_clear()

    settings = config.get_settings()

    assert settings.notification_group_default_targets == [
        "oc_21ac71794b2d0f24a79b2110adcc533c"
    ]
    assert settings.lark_bitable_field_names == {"status": "状态"}


def test_runtime_declares_bundled_policy_insight_dependencies():
    root = Path(__file__).resolve().parents[2]
    pyproject = root.joinpath("pyproject.toml").read_text(encoding="utf-8")

    for dependency in (
        "pydantic-settings",
        "qdrant-client",
        "prometheus-client",
        "structlog",
        "tenacity",
        "orjson",
        "readability-lxml",
        "pypdf",
        "playwright",
    ):
        assert dependency in pyproject


def test_runtime_owned_modules_do_not_reference_external_policy_insight_checkout():
    root = Path(__file__).resolve().parents[2]
    owned_modules = [
        root / "src/policy_runtime/infrastructure/adapters/legacy_operations.py",
        root / "src/policy_runtime/domains/inventory/repository.py",
        root / "src/policy_runtime/domains/policy_events/repository.py",
    ]

    for module_path in owned_modules:
        contents = module_path.read_text(encoding="utf-8")
        assert "/Users/yuqiao/policy-insight-agent" not in contents
        assert "sys.path.append" not in contents


def test_gray_release_docs_define_readiness_and_cutover_boundaries():
    root = Path(__file__).resolve().parents[2]

    readiness = root.joinpath("docs/audits/2026-05-17-gray-release-readiness.md").read_text(
        encoding="utf-8"
    )
    uat = root.joinpath("docs/audits/2026-05-17-uat-checklist.md").read_text(encoding="utf-8")
    cutover = root.joinpath("docs/audits/2026-05-17-cutover-gates.md").read_text(encoding="utf-8")

    assert "gray-release" in readiness
    assert "group Q&A" in readiness
    assert "private Q&A" in readiness
    assert "sensitive refusal" in readiness
    assert "non-goals" in readiness
    assert "group notification" in uat
    assert "DM receipt" in uat
    assert "latest push" in uat
    assert "rollback" in cutover
    assert "adapter dependencies" in cutover
