from __future__ import annotations

from celery import Celery
from celery.schedules import crontab

from policy_insight.core.config import get_settings

settings = get_settings()

beat_schedule = {
    "dispatch-due-source-crawls": {
        "task": "policy_insight.tasks.dispatch_due_crawls",
        "schedule": settings.crawl_scheduler_interval_minutes * 60,
    },
    "process-source-alert-outbox": {
        "task": "policy_insight.tasks.process_source_alert_outbox",
        "schedule": settings.crawl_alert_outbox_interval_seconds,
    },
    "process-pending-notification-receipts": {
        "task": "policy_insight.tasks.process_pending_notification_receipts",
        "schedule": settings.notification_receipt_ops_interval_seconds,
    },
    "process-bitable-sync-outbox": {
        "task": "policy_insight.tasks.process_bitable_sync_outbox",
        "schedule": settings.lark_bitable_sync_interval_seconds,
    },
    "generate-daily-report": {
        "task": "policy_insight.tasks.generate_daily_report",
        "schedule": crontab(
            minute=settings.report_daily_generation_minute_utc,
            hour=settings.report_daily_generation_hour_utc,
        ),
    },
    "send-latest-news-daily-push": {
        "task": "policy_insight.tasks.send_latest_news_daily_push",
        "schedule": crontab(
            minute=settings.latest_news_daily_push_minute_utc,
            hour=settings.latest_news_daily_push_hour_utc,
        ),
    },
    "generate-weekly-report": {
        "task": "policy_insight.tasks.generate_weekly_report",
        "schedule": crontab(
            minute=settings.report_weekly_generation_minute_utc,
            hour=settings.report_weekly_generation_hour_utc,
            day_of_week=settings.report_weekly_generation_day_of_week_utc,
        ),
    },
}

if settings.lark_bitable_multitable_reconcile_enabled:
    beat_schedule["reconcile-bitable-multitable"] = {
        "task": "policy_insight.tasks.reconcile_bitable_multitable",
        "schedule": settings.lark_bitable_multitable_reconcile_interval_seconds,
    }

if settings.agent_autonomy_self_improvement_enabled:
    beat_schedule["run-agent-self-improvement"] = {
        "task": "policy_insight.tasks.run_agent_self_improvement_scheduled",
        "schedule": crontab(
            minute=settings.agent_autonomy_self_improvement_minute_utc,
            hour=settings.agent_autonomy_self_improvement_hour_utc,
        ),
    }

if settings.agent_autonomy_self_heal_enabled:
    beat_schedule["run-agent-self-heal"] = {
        "task": "policy_insight.tasks.run_agent_self_heal_scheduled",
        "schedule": settings.agent_autonomy_self_heal_interval_seconds,
    }

celery_app = Celery(
    "policy_insight",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["policy_insight.workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    beat_schedule=beat_schedule,
)
