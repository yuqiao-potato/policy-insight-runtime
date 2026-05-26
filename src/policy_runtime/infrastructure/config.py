import os
from pathlib import Path

from pydantic import BaseModel


class RuntimeSettings(BaseModel):
    database_url: str = "postgresql://localhost/policy_insight"
    redis_url: str = "redis://localhost:6379/0"
    runtime_crawl_schema: str = "policy_runtime"
    runtime_crawl_dispatch_lease_ttl_seconds: int = 900
    runtime_crawl_source_lease_ttl_seconds: int = 900
    runtime_crawl_run_stale_after_seconds: int = 3600
    runtime_crawl_failure_retry_backoff_seconds: int = 1800
    runtime_crawl_failure_retry_max_backoff_seconds: int = 21600
    runtime_crawl_circuit_breaker_failure_threshold: int = 3
    runtime_crawl_circuit_breaker_reopen_seconds: int = 1800
    runtime_crawl_http_timeout_seconds: float = 15.0
    runtime_crawl_http_max_retries: int = 2
    runtime_crawl_http_backoff_seconds: float = 0.5
    runtime_crawl_http_max_backoff_seconds: float = 4.0
    runtime_crawl_seed_on_bootstrap: bool = True
    llm_provider: str = "openai"
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model: str = "gpt-4.1-mini"
    llm_fallback_enabled: bool = True
    llm_fallback_provider: str = ""
    llm_fallback_api_key: str = ""
    llm_fallback_base_url: str = ""
    llm_fallback_model: str = ""
    gnews_api_key: str = ""
    gnews_base_url: str = "https://gnews.io/api/v4"
    newsapi_api_key: str = ""
    newsapi_base_url: str = "https://newsapi.org/v2"
    bing_news_api_key: str = ""
    bing_news_base_url: str = "https://api.bing.microsoft.com/v7.0/news"
    mediastack_api_key: str = ""
    mediastack_base_url: str = "https://api.mediastack.com/v1"
    lark_app_id: str = ""
    lark_app_secret: str = ""
    lark_domain: str = "https://open.feishu.cn"
    lark_verification_token: str = ""
    lark_encrypt_key: str = ""
    lark_bot_open_id: str = ""
    lark_bot_user_id: str = ""
    lark_bitable_app_token: str = ""
    lark_bitable_technical_table_name: str = "技术同步表"
    lark_bitable_event_board_table_name: str = "运营事件看板"
    lark_bitable_important_notification_table_name: str = "强通知运营看板"
    lark_bitable_receipt_detail_table_name: str = "签收明细表"
    lark_bitable_event_timeline_table_name: str = "事件时间线"
    lark_bitable_policy_archive_events_table_name: str = "政策事件库"
    lark_bitable_policy_archive_sources_table_name: str = "来源证据库"
    lark_bitable_country_timeline_table_name: str = "国家时间线"
    lark_bitable_management_summary_table_name: str = "管理层摘要视图"
    lark_bitable_operator_followup_table_name: str = "运营跟进视图"
    lark_message_dedup_ttl_seconds: int = 300
    lark_message_max_age_seconds: int = 300
    notification_default_targets: list[str] = []
    notification_group_default_targets: list[str] = []
    notification_lark_receive_id_type: str = "user_id"
    notification_receipt_ttl_hours: int = 72
    notification_receipt_remind_interval_hours: int = 24
    notification_important_notification_keys: list[str] = []
    daily_briefing_dispatch_receipt_target_id: str = ""
    daily_briefing_dispatch_receipt_target_type: str = "open_id"
    breaking_news_scan_interval_seconds: int = 3600
    breaking_news_lookback_hours: int = 48
    breaking_news_scan_limit: int = 200
    breaking_news_group_targets: list[str] = []
    breaking_news_dm_targets: list[str] = []
    breaking_news_dm_target_type: str = "user_id"
    runtime_test_mode: bool = False
    runtime_test_trace_footer_enabled: bool = True
    runtime_scheduled_push_enabled: bool = True
    runtime_lark_reply_enabled: bool = True
    runtime_lark_group_reply_enabled: bool = True
    runtime_lark_private_reply_enabled: bool = True

    @classmethod
    def from_env(cls) -> "RuntimeSettings":
        file_values = _load_env_file_values()

        def _env_value(name: str, default: str) -> str:
            if name in os.environ:
                return os.environ[name]
            return file_values.get(name, default)

        dedup_ttl = os.getenv(
            "PI_LARK_MESSAGE_DEDUP_TTL_SECONDS",
            _env_value(
                "PI_LARK_MESSAGE_DEDUP_TTL_SECONDS",
                str(cls.model_fields["lark_message_dedup_ttl_seconds"].default),
            ),
        )
        try:
            parsed_dedup_ttl = int(dedup_ttl)
        except (TypeError, ValueError):
            parsed_dedup_ttl = cls.model_fields["lark_message_dedup_ttl_seconds"].default

        message_max_age = os.getenv(
            "PI_LARK_MESSAGE_MAX_AGE_SECONDS",
            _env_value(
                "PI_LARK_MESSAGE_MAX_AGE_SECONDS",
                str(cls.model_fields["lark_message_max_age_seconds"].default),
            ),
        )
        try:
            parsed_message_max_age = int(message_max_age)
        except (TypeError, ValueError):
            parsed_message_max_age = cls.model_fields["lark_message_max_age_seconds"].default

        def _parse_list_env(name: str) -> list[str]:
            raw = _env_value(name, "")
            if not raw.strip():
                return []
            return [item.strip() for item in raw.split(",") if item.strip()]

        def _parse_int_env(name: str, default: int) -> int:
            raw = _env_value(name, str(default))
            try:
                return int(raw)
            except (TypeError, ValueError):
                return default

        def _parse_float_env(name: str, default: float) -> float:
            raw = _env_value(name, str(default))
            try:
                return float(raw)
            except (TypeError, ValueError):
                return default

        def _parse_bool_env(name: str, default: bool) -> bool:
            raw = _env_value(name, "true" if default else "false").strip().casefold()
            if raw in {"1", "true", "yes", "on"}:
                return True
            if raw in {"0", "false", "no", "off"}:
                return False
            return default

        return cls(
            database_url=_env_value("PI_DATABASE_URL", cls.model_fields["database_url"].default),
            redis_url=_env_value("PI_REDIS_URL", cls.model_fields["redis_url"].default),
            runtime_crawl_schema=_env_value(
                "PI_RUNTIME_CRAWL_SCHEMA",
                cls.model_fields["runtime_crawl_schema"].default,
            ),
            runtime_crawl_dispatch_lease_ttl_seconds=_parse_int_env(
                "PI_RUNTIME_CRAWL_DISPATCH_LEASE_TTL_SECONDS",
                cls.model_fields["runtime_crawl_dispatch_lease_ttl_seconds"].default,
            ),
            runtime_crawl_source_lease_ttl_seconds=_parse_int_env(
                "PI_RUNTIME_CRAWL_SOURCE_LEASE_TTL_SECONDS",
                cls.model_fields["runtime_crawl_source_lease_ttl_seconds"].default,
            ),
            runtime_crawl_run_stale_after_seconds=_parse_int_env(
                "PI_RUNTIME_CRAWL_RUN_STALE_AFTER_SECONDS",
                cls.model_fields["runtime_crawl_run_stale_after_seconds"].default,
            ),
            runtime_crawl_failure_retry_backoff_seconds=_parse_int_env(
                "PI_RUNTIME_CRAWL_FAILURE_RETRY_BACKOFF_SECONDS",
                cls.model_fields["runtime_crawl_failure_retry_backoff_seconds"].default,
            ),
            runtime_crawl_failure_retry_max_backoff_seconds=_parse_int_env(
                "PI_RUNTIME_CRAWL_FAILURE_RETRY_MAX_BACKOFF_SECONDS",
                cls.model_fields["runtime_crawl_failure_retry_max_backoff_seconds"].default,
            ),
            runtime_crawl_circuit_breaker_failure_threshold=_parse_int_env(
                "PI_RUNTIME_CRAWL_CIRCUIT_BREAKER_FAILURE_THRESHOLD",
                cls.model_fields["runtime_crawl_circuit_breaker_failure_threshold"].default,
            ),
            runtime_crawl_circuit_breaker_reopen_seconds=_parse_int_env(
                "PI_RUNTIME_CRAWL_CIRCUIT_BREAKER_REOPEN_SECONDS",
                cls.model_fields["runtime_crawl_circuit_breaker_reopen_seconds"].default,
            ),
            runtime_crawl_http_timeout_seconds=_parse_float_env(
                "PI_RUNTIME_CRAWL_HTTP_TIMEOUT_SECONDS",
                cls.model_fields["runtime_crawl_http_timeout_seconds"].default,
            ),
            runtime_crawl_http_max_retries=_parse_int_env(
                "PI_RUNTIME_CRAWL_HTTP_MAX_RETRIES",
                cls.model_fields["runtime_crawl_http_max_retries"].default,
            ),
            runtime_crawl_http_backoff_seconds=_parse_float_env(
                "PI_RUNTIME_CRAWL_HTTP_BACKOFF_SECONDS",
                cls.model_fields["runtime_crawl_http_backoff_seconds"].default,
            ),
            runtime_crawl_http_max_backoff_seconds=_parse_float_env(
                "PI_RUNTIME_CRAWL_HTTP_MAX_BACKOFF_SECONDS",
                cls.model_fields["runtime_crawl_http_max_backoff_seconds"].default,
            ),
            runtime_crawl_seed_on_bootstrap=_parse_bool_env(
                "PI_RUNTIME_CRAWL_SEED_ON_BOOTSTRAP",
                cls.model_fields["runtime_crawl_seed_on_bootstrap"].default,
            ),
            llm_provider=_env_value("PI_LLM_PROVIDER", cls.model_fields["llm_provider"].default),
            llm_api_key=_env_value("PI_LLM_API_KEY", cls.model_fields["llm_api_key"].default),
            llm_base_url=_env_value(
                "PI_LLM_BASE_URL",
                cls.model_fields["llm_base_url"].default,
            ),
            llm_model=_env_value("PI_LLM_MODEL", cls.model_fields["llm_model"].default),
            llm_fallback_enabled=_parse_bool_env(
                "PI_LLM_FALLBACK_ENABLED",
                cls.model_fields["llm_fallback_enabled"].default,
            ),
            llm_fallback_provider=_env_value(
                "PI_LLM_FALLBACK_PROVIDER",
                cls.model_fields["llm_fallback_provider"].default,
            ),
            llm_fallback_api_key=_env_value(
                "PI_LLM_FALLBACK_API_KEY",
                cls.model_fields["llm_fallback_api_key"].default,
            ),
            llm_fallback_base_url=_env_value(
                "PI_LLM_FALLBACK_BASE_URL",
                cls.model_fields["llm_fallback_base_url"].default,
            ),
            llm_fallback_model=_env_value(
                "PI_LLM_FALLBACK_MODEL",
                cls.model_fields["llm_fallback_model"].default,
            ),
            gnews_api_key=_env_value(
                "PI_GNEWS_API_KEY",
                cls.model_fields["gnews_api_key"].default,
            ),
            gnews_base_url=_env_value(
                "PI_GNEWS_BASE_URL",
                cls.model_fields["gnews_base_url"].default,
            ),
            newsapi_api_key=_env_value(
                "PI_NEWSAPI_API_KEY",
                cls.model_fields["newsapi_api_key"].default,
            ),
            newsapi_base_url=_env_value(
                "PI_NEWSAPI_BASE_URL",
                cls.model_fields["newsapi_base_url"].default,
            ),
            bing_news_api_key=_env_value(
                "PI_BING_NEWS_API_KEY",
                cls.model_fields["bing_news_api_key"].default,
            ),
            bing_news_base_url=_env_value(
                "PI_BING_NEWS_BASE_URL",
                cls.model_fields["bing_news_base_url"].default,
            ),
            mediastack_api_key=_env_value(
                "PI_MEDIASTACK_API_KEY",
                cls.model_fields["mediastack_api_key"].default,
            ),
            mediastack_base_url=_env_value(
                "PI_MEDIASTACK_BASE_URL",
                cls.model_fields["mediastack_base_url"].default,
            ),
            lark_app_id=_env_value("PI_LARK_APP_ID", cls.model_fields["lark_app_id"].default),
            lark_app_secret=_env_value(
                "PI_LARK_APP_SECRET",
                cls.model_fields["lark_app_secret"].default,
            ),
            lark_domain=_env_value(
                "PI_LARK_DOMAIN",
                cls.model_fields["lark_domain"].default,
            ),
            lark_verification_token=_env_value(
                "PI_LARK_VERIFICATION_TOKEN",
                cls.model_fields["lark_verification_token"].default,
            ),
            lark_encrypt_key=_env_value(
                "PI_LARK_ENCRYPT_KEY",
                cls.model_fields["lark_encrypt_key"].default,
            ),
            lark_bot_open_id=_env_value(
                "PI_LARK_BOT_OPEN_ID",
                cls.model_fields["lark_bot_open_id"].default,
            ),
            lark_bot_user_id=_env_value(
                "PI_LARK_BOT_USER_ID",
                cls.model_fields["lark_bot_user_id"].default,
            ),
            lark_bitable_app_token=_env_value(
                "PI_LARK_BITABLE_APP_TOKEN",
                cls.model_fields["lark_bitable_app_token"].default,
            ),
            lark_bitable_technical_table_name=_env_value(
                "PI_LARK_BITABLE_TECHNICAL_TABLE_NAME",
                cls.model_fields["lark_bitable_technical_table_name"].default,
            ),
            lark_bitable_event_board_table_name=_env_value(
                "PI_LARK_BITABLE_EVENT_BOARD_TABLE_NAME",
                cls.model_fields["lark_bitable_event_board_table_name"].default,
            ),
            lark_bitable_important_notification_table_name=_env_value(
                "PI_LARK_BITABLE_IMPORTANT_NOTIFICATION_TABLE_NAME",
                cls.model_fields["lark_bitable_important_notification_table_name"].default,
            ),
            lark_bitable_receipt_detail_table_name=_env_value(
                "PI_LARK_BITABLE_RECEIPT_DETAIL_TABLE_NAME",
                cls.model_fields["lark_bitable_receipt_detail_table_name"].default,
            ),
            lark_bitable_event_timeline_table_name=_env_value(
                "PI_LARK_BITABLE_EVENT_TIMELINE_TABLE_NAME",
                cls.model_fields["lark_bitable_event_timeline_table_name"].default,
            ),
            lark_bitable_policy_archive_events_table_name=_env_value(
                "PI_LARK_BITABLE_POLICY_ARCHIVE_EVENTS_TABLE_NAME",
                cls.model_fields["lark_bitable_policy_archive_events_table_name"].default,
            ),
            lark_bitable_policy_archive_sources_table_name=_env_value(
                "PI_LARK_BITABLE_POLICY_ARCHIVE_SOURCES_TABLE_NAME",
                cls.model_fields["lark_bitable_policy_archive_sources_table_name"].default,
            ),
            lark_bitable_country_timeline_table_name=_env_value(
                "PI_LARK_BITABLE_COUNTRY_TIMELINE_TABLE_NAME",
                cls.model_fields["lark_bitable_country_timeline_table_name"].default,
            ),
            lark_bitable_management_summary_table_name=_env_value(
                "PI_LARK_BITABLE_MANAGEMENT_SUMMARY_TABLE_NAME",
                cls.model_fields["lark_bitable_management_summary_table_name"].default,
            ),
            lark_bitable_operator_followup_table_name=_env_value(
                "PI_LARK_BITABLE_OPERATOR_FOLLOWUP_TABLE_NAME",
                cls.model_fields["lark_bitable_operator_followup_table_name"].default,
            ),
            lark_message_dedup_ttl_seconds=parsed_dedup_ttl,
            lark_message_max_age_seconds=parsed_message_max_age,
            notification_default_targets=_parse_list_env("PI_NOTIFICATION_DEFAULT_TARGETS"),
            notification_group_default_targets=_parse_list_env(
                "PI_NOTIFICATION_GROUP_DEFAULT_TARGETS"
            ),
            notification_lark_receive_id_type=_env_value(
                "PI_NOTIFICATION_LARK_RECEIVE_ID_TYPE",
                cls.model_fields["notification_lark_receive_id_type"].default,
            ),
            notification_receipt_ttl_hours=_parse_int_env(
                "PI_NOTIFICATION_RECEIPT_TTL_HOURS",
                cls.model_fields["notification_receipt_ttl_hours"].default,
            ),
            notification_receipt_remind_interval_hours=_parse_int_env(
                "PI_NOTIFICATION_RECEIPT_REMIND_INTERVAL_HOURS",
                cls.model_fields["notification_receipt_remind_interval_hours"].default,
            ),
            notification_important_notification_keys=_parse_list_env(
                "PI_NOTIFICATION_IMPORTANT_NOTIFICATION_KEYS"
            ),
            daily_briefing_dispatch_receipt_target_id=_env_value(
                "PI_DAILY_BRIEFING_DISPATCH_RECEIPT_TARGET_ID",
                cls.model_fields["daily_briefing_dispatch_receipt_target_id"].default,
            ),
            daily_briefing_dispatch_receipt_target_type=_env_value(
                "PI_DAILY_BRIEFING_DISPATCH_RECEIPT_TARGET_TYPE",
                cls.model_fields["daily_briefing_dispatch_receipt_target_type"].default,
            ),
            breaking_news_scan_interval_seconds=_parse_int_env(
                "PI_BREAKING_NEWS_SCAN_INTERVAL_SECONDS",
                cls.model_fields["breaking_news_scan_interval_seconds"].default,
            ),
            breaking_news_lookback_hours=_parse_int_env(
                "PI_BREAKING_NEWS_LOOKBACK_HOURS",
                cls.model_fields["breaking_news_lookback_hours"].default,
            ),
            breaking_news_scan_limit=_parse_int_env(
                "PI_BREAKING_NEWS_SCAN_LIMIT",
                cls.model_fields["breaking_news_scan_limit"].default,
            ),
            breaking_news_group_targets=_parse_list_env("PI_BREAKING_NEWS_GROUP_TARGETS"),
            breaking_news_dm_targets=_parse_list_env("PI_BREAKING_NEWS_DM_TARGETS"),
            breaking_news_dm_target_type=_env_value(
                "PI_BREAKING_NEWS_DM_TARGET_TYPE",
                cls.model_fields["breaking_news_dm_target_type"].default,
            ),
            runtime_test_mode=_parse_bool_env(
                "PI_RUNTIME_TEST_MODE",
                cls.model_fields["runtime_test_mode"].default,
            ),
            runtime_test_trace_footer_enabled=_parse_bool_env(
                "PI_RUNTIME_TEST_TRACE_FOOTER_ENABLED",
                cls.model_fields["runtime_test_trace_footer_enabled"].default,
            ),
            runtime_scheduled_push_enabled=_parse_bool_env(
                "PI_RUNTIME_SCHEDULED_PUSH_ENABLED",
                cls.model_fields["runtime_scheduled_push_enabled"].default,
            ),
            runtime_lark_reply_enabled=_parse_bool_env(
                "PI_RUNTIME_LARK_REPLY_ENABLED",
                cls.model_fields["runtime_lark_reply_enabled"].default,
            ),
            runtime_lark_group_reply_enabled=_parse_bool_env(
                "PI_RUNTIME_LARK_GROUP_REPLY_ENABLED",
                cls.model_fields["runtime_lark_group_reply_enabled"].default,
            ),
            runtime_lark_private_reply_enabled=_parse_bool_env(
                "PI_RUNTIME_LARK_PRIVATE_REPLY_ENABLED",
                cls.model_fields["runtime_lark_private_reply_enabled"].default,
            ),
        )


def _load_env_file_values() -> dict[str, str]:
    env_file = os.getenv("PI_RUNTIME_ENV_FILE", ".env").strip() or ".env"
    candidate = Path(env_file)
    if not candidate.exists():
        return {}
    values: dict[str, str] = {}
    try:
        lines = candidate.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values
