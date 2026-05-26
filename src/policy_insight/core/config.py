from __future__ import annotations

from functools import lru_cache
import json
from typing import Any, Literal, get_origin

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="PI_",
        extra="ignore",
        case_sensitive=False,
        enable_decoding=False,
    )

    app_name: str = "Policy Insight AI Agent"
    app_env: Literal["local", "dev", "staging", "prod"] = "local"
    log_level: str = "INFO"
    docs_enabled: bool = True
    api_v1_prefix: str = "/api/v1"
    internal_api_key: str | None = None
    internal_api_default_operator: str = "internal_api"
    internal_api_admin_operators: list[str] = Field(default_factory=list)
    internal_api_review_operators: list[str] = Field(default_factory=list)
    internal_api_ops_operators: list[str] = Field(default_factory=list)
    db_schema: str = "policy_insight"
    database_url: str = (
        "postgresql+psycopg://policy_insight:policy_insight@127.0.0.1:5432/policy_insight"
    )
    redis_url: str = "redis://localhost:6379/0"
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: str | None = None
    qdrant_event_collection: str = "events_index"
    qdrant_article_collection: str = "articles_index"
    qdrant_agent_memory_collection: str = "agent_memories_index"
    lark_app_id: str | None = None
    lark_app_secret: str | None = None
    lark_domain: str = "https://open.feishu.cn"
    lark_bot_token: str | None = None
    lark_http_timeout_seconds: float = 10.0
    lark_ingress_mode: Literal["auto", "http_callback", "long_connection", "hybrid"] = "auto"
    lark_verification_token: str | None = None
    lark_encrypt_key: str | None = None
    lark_bitable_app_token: str | None = None
    lark_bitable_table_id: str | None = None
    lark_bitable_operator_table_id: str | None = None
    lark_bitable_strong_notification_table_id: str | None = None
    lark_bitable_receipt_detail_table_id: str | None = None
    lark_bitable_timeline_table_id: str | None = None
    lark_bitable_field_names: dict[str, str] = Field(default_factory=dict)
    lark_bitable_operator_field_names: dict[str, str] = Field(default_factory=dict)
    lark_bitable_strong_notification_table_field_names: dict[str, str] = Field(
        default_factory=dict
    )
    lark_bitable_receipt_detail_table_field_names: dict[str, str] = Field(
        default_factory=dict
    )
    lark_bitable_timeline_field_names: dict[str, str] = Field(default_factory=dict)
    lark_bitable_sync_interval_seconds: int = 300
    lark_bitable_sync_batch_size: int = 20
    lark_bitable_multitable_reconcile_enabled: bool = True
    lark_bitable_multitable_reconcile_interval_seconds: int = 600
    lark_bitable_multitable_reconcile_lookback_hours: int = 168
    lark_bitable_multitable_reconcile_batch_size: int = 50
    lark_message_dedup_ttl_seconds: int = 600
    llm_provider: str = "openai"
    llm_api_key: str | None = None
    llm_base_url: str | None = None
    llm_model: str = "gpt-4.1-mini"
    llm_fallback_provider: str | None = None
    llm_fallback_api_key: str | None = None
    llm_fallback_base_url: str | None = None
    llm_fallback_model: str | None = None
    llm_fallback_enabled: bool = True
    llm_circuit_breaker_enabled: bool = True
    llm_circuit_breaker_failure_threshold: int = 3
    llm_circuit_breaker_recovery_seconds: int = 300
    llm_degraded_processing_enabled: bool = True
    notification_default_targets: list[str] = Field(default_factory=lambda: ["compliance-team"])
    notification_high_targets: list[str] = Field(default_factory=lambda: ["compliance-manager"])
    notification_critical_targets: list[str] = Field(
        default_factory=lambda: ["compliance-director"]
    )
    notification_group_default_targets: list[str] = Field(default_factory=list)
    notification_group_high_targets: list[str] = Field(default_factory=list)
    notification_group_critical_targets: list[str] = Field(default_factory=list)
    notification_receipt_required_ratings: list[str] = Field(
        default_factory=lambda: ["high", "critical"]
    )
    notification_receipt_reminder_after_hours: int = 24
    notification_receipt_reminder_interval_hours: int = 24
    notification_receipt_ops_interval_seconds: int = 3600
    notification_receipt_ops_batch_size: int = 50
    notification_new_event_max_age_days: int = 90
    notification_stale_first_ingest_suppress_days: int = 30
    notification_lark_receive_id_type: Literal[
        "open_id", "union_id", "user_id", "email", "chat_id"
    ] = "user_id"
    latest_news_group_targets: list[str] = Field(default_factory=list)
    latest_news_private_targets: list[str] = Field(default_factory=list)
    approval_high_targets: list[str] = Field(default_factory=list)
    approval_critical_targets: list[str] = Field(default_factory=list)
    approval_lark_approval_code: str | None = None
    approval_lark_user_id: str | None = None
    approval_lark_open_id: str | None = None
    approval_lark_approver_node_id: str | None = None
    approval_lark_approver_id_type: Literal["user_id", "open_id"] = "user_id"
    approval_lark_form_widget_ids: dict[str, str] = Field(default_factory=dict)
    approval_lark_card_enabled: bool = True
    approval_expire_after_hours: int = 72
    approval_reminder_after_hours: int = 24
    approval_reminder_interval_hours: int = 24
    approval_ops_batch_size: int = 50
    approval_ops_interval_seconds: int = 300
    report_daily_generation_hour_utc: int = 1
    report_daily_generation_minute_utc: int = 5
    latest_news_max_age_days: int = 30
    latest_news_daily_push_hour_utc: int = 1
    latest_news_daily_push_minute_utc: int = 40
    daily_briefing_items_per_country: int = Field(default=2, ge=1)
    daily_briefing_focus_country_limit: int = Field(default=2, ge=0)
    daily_briefing_watch_country_limit: int = Field(default=3, ge=0)
    daily_briefing_require_regulator_source: bool = True
    agent_autonomy_self_improvement_enabled: bool = True
    agent_autonomy_self_improvement_hour_utc: int = 2
    agent_autonomy_self_improvement_minute_utc: int = 10
    agent_autonomy_self_improvement_lookback_hours: int = 72
    agent_autonomy_self_improvement_max_traces: int = 50
    agent_autonomy_self_improvement_max_manual_reviews: int = 50
    agent_autonomy_self_improvement_persist_memory: bool = True
    agent_autonomy_self_heal_enabled: bool = True
    agent_autonomy_self_heal_interval_seconds: int = 1800
    agent_autonomy_self_heal_apply_safe_fixes: bool = False
    agent_autonomy_self_heal_fix_llm_circuit_breakers: bool = True
    agent_autonomy_self_heal_fix_bitable_schema: bool = True
    agent_autonomy_self_heal_fix_safe_outbox_backlog: bool = True
    agent_autonomy_self_heal_outbox_limit_per_event: int = 20
    report_weekly_generation_day_of_week_utc: str = "mon"
    report_weekly_generation_hour_utc: int = 2
    report_weekly_generation_minute_utc: int = 5
    tier2_analysis_enabled: bool = True
    report_event_highlight_limit: int = 5
    report_problem_source_limit: int = 5
    embedding_dimensions: int = 128
    event_high_similarity_threshold: float = 0.85
    event_low_similarity_threshold: float = 0.65
    event_match_window_days: int = 7
    normalization_country_lock_enabled: bool = True
    normalization_country_lock_ttl_seconds: int = 120
    normalization_country_lock_wait_seconds: float = 15.0
    normalization_country_lock_retry_interval_seconds: float = 0.2
    crawl_scheduler_interval_minutes: int = 15
    crawl_schedule_batch_size: int = 20
    crawl_stuck_timeout_minutes: int = 120
    crawl_failure_backoff_base_minutes: int = 15
    crawl_failure_backoff_max_minutes: int = 360
    crawl_circuit_breaker_failure_threshold: int = 3
    crawl_circuit_breaker_cooldown_minutes: int = 180
    crawl_alert_failure_threshold: int = 2
    crawl_alert_outbox_interval_seconds: int = 60
    crawl_alert_outbox_batch_size: int = 20
    crawl_alert_lark_targets: list[str] = Field(default_factory=list)
    crawl_alert_fallback_to_notification_targets: bool = False
    crawl_alert_lark_receive_id_type: str = "user_id"
    crawl_alert_webhook_urls: list[str] = Field(default_factory=list)
    crawl_alert_webhook_secret: str | None = None
    crawl_alert_webhook_timeout_seconds: float = 10.0
    release_max_review_over_72h: int = 10
    release_max_single_source_high_impact: int = 5
    release_max_degraded_processing: int = 10
    release_max_open_knowledge_conflicts: int = 5
    crawl_http_timeout_seconds: float = 15.0
    crawl_http_max_retries: int = 2
    crawl_http_backoff_seconds: float = 0.5
    crawl_http_max_backoff_seconds: float = 4.0
    gnews_api_key: str | None = None
    gnews_base_url: str = "https://gnews.io/api/v4"
    newsapi_api_key: str | None = None
    newsapi_base_url: str = "https://newsapi.org/v2"
    bing_news_api_key: str | None = None
    bing_news_base_url: str = "https://api.bing.microsoft.com/v7.0/news"
    mediastack_api_key: str | None = None
    mediastack_base_url: str = "https://api.mediastack.com/v1"
    sqlalchemy_echo: bool = False
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://localhost:8000"]
    )

    @field_validator("*", mode="before")
    @classmethod
    def parse_runtime_collection_env_values(cls, value: Any, info) -> Any:
        field = cls.model_fields.get(info.field_name)
        if field is None or not isinstance(value, str):
            return value

        origin = get_origin(field.annotation)
        stripped = value.strip()
        if origin is list:
            if not stripped:
                return []
            if stripped.startswith("["):
                return json.loads(stripped)
            return [item.strip() for item in stripped.split(",") if item.strip()]
        if origin is dict:
            if not stripped:
                return {}
            return json.loads(stripped)
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
