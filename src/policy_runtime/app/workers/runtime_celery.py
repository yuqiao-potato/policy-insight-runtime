from __future__ import annotations

from celery import Celery
from celery.schedules import crontab

from policy_runtime.domains.crawling.source_repository import bootstrap_runtime_crawling
from policy_runtime.infrastructure.config import RuntimeSettings


def create_runtime_celery_app(
    settings: RuntimeSettings | None = None,
) -> Celery:
    resolved_settings = settings or RuntimeSettings.from_env()
    app = Celery(
        "policy_runtime",
        broker=resolved_settings.redis_url,
        backend=resolved_settings.redis_url,
    )
    app.conf.update(
        task_default_queue="policy_runtime",
        timezone="Asia/Shanghai",
        enable_utc=True,
        include=["policy_runtime.app.workers.tasks"],
        beat_schedule={
            "runtime-dispatch-due-crawls": {
                "task": "policy_runtime.runtime.operations.crawl_dispatch",
                "schedule": 15 * 60,
            },
            "runtime-remind-notifications": {
                "task": "policy_runtime.runtime.notifications.remind",
                "schedule": 24 * 60 * 60,
            },
            "runtime-expire-notifications": {
                "task": "policy_runtime.runtime.notifications.expire",
                "schedule": 60 * 60,
            },
            "runtime-generated-latest-push-daily": {
                "task": "policy_runtime.runtime.operations.generated_latest_push",
                "schedule": crontab(hour=15, minute=0),
            },
            "runtime-breaking-news-scan": {
                "task": "policy_runtime.runtime.operations.breaking_news_scan",
                "schedule": resolved_settings.breaking_news_scan_interval_seconds,
            },
            "runtime-ops-diagnostics-daily": {
                "task": "policy_runtime.runtime.operations.ops_diagnostics_daily",
                "schedule": crontab(hour=9, minute=0),
            },
        },
    )
    bootstrap_runtime_crawling(settings=resolved_settings)
    return app
