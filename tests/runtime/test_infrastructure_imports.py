from importlib import import_module, reload
from pathlib import Path
import tomllib


def _missing_env_file_path() -> str:
    return str(Path(__file__).resolve().parents[2] / ".env.test-missing")


def _clear_runtime_env(monkeypatch) -> None:
    monkeypatch.setenv("PI_RUNTIME_ENV_FILE", _missing_env_file_path())
    for name in (
        "PI_RUNTIME_ENV_FILE",
        "PI_DATABASE_URL",
        "PI_REDIS_URL",
        "PI_LLM_PROVIDER",
        "PI_LLM_API_KEY",
        "PI_LLM_BASE_URL",
        "PI_LLM_MODEL",
        "PI_LLM_FALLBACK_ENABLED",
        "PI_LLM_FALLBACK_PROVIDER",
        "PI_LLM_FALLBACK_API_KEY",
        "PI_LLM_FALLBACK_BASE_URL",
        "PI_LLM_FALLBACK_MODEL",
        "PI_LARK_APP_ID",
        "PI_LARK_APP_SECRET",
        "PI_LARK_DOMAIN",
        "PI_LARK_VERIFICATION_TOKEN",
        "PI_LARK_ENCRYPT_KEY",
        "PI_LARK_BOT_OPEN_ID",
        "PI_LARK_BOT_USER_ID",
        "PI_LARK_MESSAGE_DEDUP_TTL_SECONDS",
        "PI_LARK_MESSAGE_MAX_AGE_SECONDS",
        "PI_NOTIFICATION_DEFAULT_TARGETS",
        "PI_NOTIFICATION_GROUP_DEFAULT_TARGETS",
        "PI_NOTIFICATION_LARK_RECEIVE_ID_TYPE",
        "PI_NOTIFICATION_IMPORTANT_NOTIFICATION_KEYS",
        "PI_NOTIFICATION_RECEIPT_TTL_HOURS",
        "PI_NOTIFICATION_RECEIPT_REMIND_INTERVAL_HOURS",
        "PI_DAILY_BRIEFING_DISPATCH_RECEIPT_TARGET_ID",
        "PI_DAILY_BRIEFING_DISPATCH_RECEIPT_TARGET_TYPE",
        "PI_BREAKING_NEWS_SCAN_INTERVAL_SECONDS",
        "PI_BREAKING_NEWS_LOOKBACK_HOURS",
        "PI_BREAKING_NEWS_SCAN_LIMIT",
        "PI_BREAKING_NEWS_GROUP_TARGETS",
        "PI_BREAKING_NEWS_DM_TARGETS",
        "PI_BREAKING_NEWS_DM_TARGET_TYPE",
        "PI_RUNTIME_TEST_MODE",
        "PI_RUNTIME_TEST_TRACE_FOOTER_ENABLED",
        "PI_RUNTIME_SCHEDULED_PUSH_ENABLED",
        "PI_RUNTIME_LARK_REPLY_ENABLED",
        "PI_RUNTIME_LARK_GROUP_REPLY_ENABLED",
        "PI_RUNTIME_LARK_PRIVATE_REPLY_ENABLED",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PI_RUNTIME_ENV_FILE", _missing_env_file_path())


def test_runtime_settings_support_defaults_and_env_overrides(monkeypatch):
    _clear_runtime_env(monkeypatch)

    with Path(__file__).resolve().parents[2].joinpath("pyproject.toml").open("rb") as handle:
        dependencies = tomllib.load(handle)["project"]["dependencies"]

    assert any(dependency.startswith("psycopg[binary]") for dependency in dependencies)
    assert "uvicorn" in dependencies

    config_module = import_module("policy_runtime.infrastructure.config")

    defaults = config_module.RuntimeSettings.from_env()
    assert defaults.database_url == "postgresql://localhost/policy_insight"
    assert defaults.redis_url == "redis://localhost:6379/0"
    assert defaults.llm_provider == "openai"
    assert defaults.llm_api_key == ""
    assert defaults.llm_base_url == ""
    assert defaults.llm_model == "gpt-4.1-mini"
    assert defaults.llm_fallback_enabled is True
    assert defaults.llm_fallback_provider == ""
    assert defaults.llm_fallback_api_key == ""
    assert defaults.llm_fallback_base_url == ""
    assert defaults.llm_fallback_model == ""
    assert defaults.lark_app_id == ""
    assert defaults.lark_app_secret == ""
    assert defaults.lark_domain == "https://open.feishu.cn"
    assert defaults.lark_verification_token == ""
    assert defaults.lark_encrypt_key == ""
    assert defaults.lark_bot_open_id == ""
    assert defaults.lark_bot_user_id == ""
    assert defaults.lark_message_dedup_ttl_seconds == 300
    assert defaults.lark_message_max_age_seconds == 300
    assert defaults.notification_default_targets == []
    assert defaults.notification_group_default_targets == []
    assert defaults.notification_lark_receive_id_type == "user_id"
    assert defaults.notification_receipt_ttl_hours == 72
    assert defaults.notification_receipt_remind_interval_hours == 24
    assert defaults.notification_important_notification_keys == []
    assert defaults.daily_briefing_dispatch_receipt_target_id == ""
    assert defaults.daily_briefing_dispatch_receipt_target_type == "open_id"
    assert defaults.breaking_news_scan_interval_seconds == 3600
    assert defaults.breaking_news_lookback_hours == 48
    assert defaults.breaking_news_scan_limit == 200
    assert defaults.breaking_news_group_targets == []
    assert defaults.breaking_news_dm_targets == []
    assert defaults.breaking_news_dm_target_type == "user_id"
    assert defaults.runtime_test_mode is False
    assert defaults.runtime_test_trace_footer_enabled is True
    assert defaults.runtime_scheduled_push_enabled is True
    assert defaults.runtime_lark_reply_enabled is True
    assert defaults.runtime_lark_group_reply_enabled is True
    assert defaults.runtime_lark_private_reply_enabled is True

    monkeypatch.setenv("PI_DATABASE_URL", "sqlite+pysqlite:///./runtime.db")
    monkeypatch.setenv("PI_REDIS_URL", "redis://example.com:6380/2")
    monkeypatch.setenv("PI_LLM_PROVIDER", "openai")
    monkeypatch.setenv("PI_LLM_API_KEY", "sk-runtime-router")
    monkeypatch.setenv("PI_LLM_BASE_URL", "https://router-llm.example.com/v1")
    monkeypatch.setenv("PI_LLM_MODEL", "router-model")
    monkeypatch.setenv("PI_LLM_FALLBACK_ENABLED", "false")
    monkeypatch.setenv("PI_LLM_FALLBACK_PROVIDER", "openai")
    monkeypatch.setenv("PI_LLM_FALLBACK_API_KEY", "sk-runtime-router-fallback")
    monkeypatch.setenv("PI_LLM_FALLBACK_BASE_URL", "https://router-llm-backup.example.com/v1")
    monkeypatch.setenv("PI_LLM_FALLBACK_MODEL", "router-model-backup")
    monkeypatch.setenv("PI_LARK_APP_ID", "runtime-app-id")
    monkeypatch.setenv("PI_LARK_APP_SECRET", "runtime-app-secret")
    monkeypatch.setenv("PI_LARK_DOMAIN", "https://open.larksuite.com")
    monkeypatch.setenv("PI_LARK_VERIFICATION_TOKEN", "runtime-verification-token")
    monkeypatch.setenv("PI_LARK_ENCRYPT_KEY", "runtime-encrypt-key")
    monkeypatch.setenv("PI_LARK_BOT_OPEN_ID", "ou_runtime_bot")
    monkeypatch.setenv("PI_LARK_BOT_USER_ID", "cli_runtime_bot")
    monkeypatch.setenv("PI_LARK_MESSAGE_DEDUP_TTL_SECONDS", "42")
    monkeypatch.setenv("PI_LARK_MESSAGE_MAX_AGE_SECONDS", "90")
    monkeypatch.setenv("PI_NOTIFICATION_DEFAULT_TARGETS", "5bg6476c,ou_runtime")
    monkeypatch.setenv("PI_NOTIFICATION_GROUP_DEFAULT_TARGETS", "oc_group_123")
    monkeypatch.setenv("PI_NOTIFICATION_LARK_RECEIVE_ID_TYPE", "user_id")
    monkeypatch.setenv("PI_NOTIFICATION_RECEIPT_TTL_HOURS", "96")
    monkeypatch.setenv("PI_NOTIFICATION_RECEIPT_REMIND_INTERVAL_HOURS", "12")
    monkeypatch.setenv("PI_NOTIFICATION_IMPORTANT_NOTIFICATION_KEYS", "ops_alert,security_alert")
    monkeypatch.setenv("PI_DAILY_BRIEFING_DISPATCH_RECEIPT_TARGET_ID", "ou_dispatch_owner")
    monkeypatch.setenv("PI_DAILY_BRIEFING_DISPATCH_RECEIPT_TARGET_TYPE", "open_id")
    monkeypatch.setenv("PI_BREAKING_NEWS_SCAN_INTERVAL_SECONDS", "1800")
    monkeypatch.setenv("PI_BREAKING_NEWS_LOOKBACK_HOURS", "72")
    monkeypatch.setenv("PI_BREAKING_NEWS_SCAN_LIMIT", "88")
    monkeypatch.setenv("PI_BREAKING_NEWS_GROUP_TARGETS", "oc_breaking")
    monkeypatch.setenv("PI_BREAKING_NEWS_DM_TARGETS", "ou_breaking")
    monkeypatch.setenv("PI_BREAKING_NEWS_DM_TARGET_TYPE", "open_id")
    monkeypatch.setenv("PI_RUNTIME_TEST_MODE", "true")
    monkeypatch.setenv("PI_RUNTIME_TEST_TRACE_FOOTER_ENABLED", "false")
    monkeypatch.setenv("PI_RUNTIME_SCHEDULED_PUSH_ENABLED", "false")
    monkeypatch.setenv("PI_RUNTIME_LARK_REPLY_ENABLED", "false")
    monkeypatch.setenv("PI_RUNTIME_LARK_GROUP_REPLY_ENABLED", "false")
    monkeypatch.setenv("PI_RUNTIME_LARK_PRIVATE_REPLY_ENABLED", "false")

    overridden = config_module.RuntimeSettings.from_env()
    assert overridden.database_url == "sqlite+pysqlite:///./runtime.db"
    assert overridden.redis_url == "redis://example.com:6380/2"
    assert overridden.llm_provider == "openai"
    assert overridden.llm_api_key == "sk-runtime-router"
    assert overridden.llm_base_url == "https://router-llm.example.com/v1"
    assert overridden.llm_model == "router-model"
    assert overridden.llm_fallback_enabled is False
    assert overridden.llm_fallback_provider == "openai"
    assert overridden.llm_fallback_api_key == "sk-runtime-router-fallback"
    assert overridden.llm_fallback_base_url == "https://router-llm-backup.example.com/v1"
    assert overridden.llm_fallback_model == "router-model-backup"
    assert overridden.lark_app_id == "runtime-app-id"
    assert overridden.lark_app_secret == "runtime-app-secret"
    assert overridden.lark_domain == "https://open.larksuite.com"
    assert overridden.lark_verification_token == "runtime-verification-token"
    assert overridden.lark_encrypt_key == "runtime-encrypt-key"
    assert overridden.lark_bot_open_id == "ou_runtime_bot"
    assert overridden.lark_bot_user_id == "cli_runtime_bot"
    assert overridden.lark_message_dedup_ttl_seconds == 42
    assert overridden.lark_message_max_age_seconds == 90
    assert overridden.notification_default_targets == ["5bg6476c", "ou_runtime"]
    assert overridden.notification_group_default_targets == ["oc_group_123"]
    assert overridden.notification_lark_receive_id_type == "user_id"
    assert overridden.notification_receipt_ttl_hours == 96
    assert overridden.notification_receipt_remind_interval_hours == 12
    assert overridden.notification_important_notification_keys == ["ops_alert", "security_alert"]
    assert overridden.daily_briefing_dispatch_receipt_target_id == "ou_dispatch_owner"
    assert overridden.daily_briefing_dispatch_receipt_target_type == "open_id"
    assert overridden.breaking_news_scan_interval_seconds == 1800
    assert overridden.breaking_news_lookback_hours == 72
    assert overridden.breaking_news_scan_limit == 88
    assert overridden.breaking_news_group_targets == ["oc_breaking"]
    assert overridden.breaking_news_dm_targets == ["ou_breaking"]
    assert overridden.breaking_news_dm_target_type == "open_id"
    assert overridden.runtime_test_mode is True
    assert overridden.runtime_test_trace_footer_enabled is False
    assert overridden.runtime_scheduled_push_enabled is False
    assert overridden.runtime_lark_reply_enabled is False
    assert overridden.runtime_lark_group_reply_enabled is False
    assert overridden.runtime_lark_private_reply_enabled is False

    monkeypatch.setenv("PI_LARK_MESSAGE_DEDUP_TTL_SECONDS", "not-a-number")
    monkeypatch.setenv("PI_LARK_MESSAGE_MAX_AGE_SECONDS", "not-a-number")
    fallback = config_module.RuntimeSettings.from_env()
    assert fallback.lark_message_dedup_ttl_seconds == 300
    assert fallback.lark_message_max_age_seconds == 300


def test_runtime_settings_can_load_values_from_env_file(tmp_path, monkeypatch):
    _clear_runtime_env(monkeypatch)

    env_file = tmp_path / "runtime.env"
    env_file.write_text(
        "\n".join(
            [
                "PI_DATABASE_URL=sqlite+pysqlite:///./from-file.db",
                "PI_REDIS_URL=redis://file.example.com:6390/4",
                "PI_LLM_API_KEY=sk-from-file",
                "PI_LLM_MODEL=router-model-from-file",
                "PI_LARK_DOMAIN=https://open.larksuite.com",
                "PI_NOTIFICATION_RECEIPT_TTL_HOURS=88",
                "PI_NOTIFICATION_IMPORTANT_NOTIFICATION_KEYS=ops_alert,security_alert",
                "PI_DAILY_BRIEFING_DISPATCH_RECEIPT_TARGET_ID=ou_dispatch_from_file",
                "PI_BREAKING_NEWS_SCAN_LIMIT=77",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    config_module = import_module("policy_runtime.infrastructure.config")
    monkeypatch.setenv("PI_RUNTIME_ENV_FILE", str(env_file))

    loaded = config_module.RuntimeSettings.from_env()
    assert loaded.database_url == "sqlite+pysqlite:///./from-file.db"
    assert loaded.redis_url == "redis://file.example.com:6390/4"
    assert loaded.llm_api_key == "sk-from-file"
    assert loaded.llm_model == "router-model-from-file"
    assert loaded.lark_domain == "https://open.larksuite.com"
    assert loaded.notification_receipt_ttl_hours == 88
    assert loaded.notification_important_notification_keys == ["ops_alert", "security_alert"]
    assert loaded.daily_briefing_dispatch_receipt_target_id == "ou_dispatch_from_file"
    assert loaded.daily_briefing_dispatch_receipt_target_type == "open_id"
    assert loaded.breaking_news_scan_limit == 77


def test_runtime_settings_prioritize_process_env_over_env_file(tmp_path, monkeypatch):
    _clear_runtime_env(monkeypatch)

    env_file = tmp_path / "runtime.env"
    env_file.write_text(
        "PI_DATABASE_URL=sqlite+pysqlite:///./from-file.db\n",
        encoding="utf-8",
    )

    config_module = import_module("policy_runtime.infrastructure.config")
    monkeypatch.setenv("PI_RUNTIME_ENV_FILE", str(env_file))
    monkeypatch.setenv("PI_DATABASE_URL", "sqlite+pysqlite:///./from-process-env.db")

    loaded = config_module.RuntimeSettings.from_env()
    assert loaded.database_url == "sqlite+pysqlite:///./from-process-env.db"


def test_database_url_resolver_uses_installed_psycopg_driver() -> None:
    url_module = import_module("policy_runtime.infrastructure.db.url")

    assert (
        url_module.resolve_database_url("postgresql://policy_insight:secret@localhost:5432/policy_insight")
        == "postgresql+psycopg://policy_insight:secret@localhost:5432/policy_insight"
    )
    assert (
        url_module.resolve_database_url("postgresql+psycopg://policy_insight:secret@localhost:5432/policy_insight")
        == "postgresql+psycopg://policy_insight:secret@localhost:5432/policy_insight"
    )
    assert url_module.resolve_database_url("sqlite+pysqlite:///./runtime.db") == "sqlite+pysqlite:///./runtime.db"


def test_infrastructure_modules_import_and_expose_runtime_surfaces(monkeypatch):
    _clear_runtime_env(monkeypatch)

    paths = [
        "policy_runtime.infrastructure.config",
        "policy_runtime.infrastructure.logging",
        "policy_runtime.infrastructure.metrics",
        "policy_runtime.infrastructure.db.base",
        "policy_runtime.infrastructure.db.session",
        "policy_runtime.infrastructure.redis",
    ]
    modules = {path: import_module(path) for path in paths}

    session_module = reload(modules["policy_runtime.infrastructure.db.session"])
    assert session_module.engine.url.drivername == "postgresql+psycopg"

    monkeypatch.setenv("PI_DATABASE_URL", "sqlite+pysqlite:///./runtime.db")
    monkeypatch.setenv("PI_REDIS_URL", "redis://example.com:6380/2")

    session_module = reload(modules["policy_runtime.infrastructure.db.session"])
    assert session_module.engine.url.drivername == "sqlite+pysqlite"
    assert session_module.SessionLocal.kw["bind"] is session_module.engine

    redis_module = reload(modules["policy_runtime.infrastructure.redis"])
    client = redis_module.get_redis_client()
    assert client.connection_pool.connection_kwargs["host"] == "example.com"
    assert client.connection_pool.connection_kwargs["port"] == 6380
    assert client.connection_pool.connection_kwargs["db"] == 2
