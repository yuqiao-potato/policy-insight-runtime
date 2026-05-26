from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID

from policy_insight.core.celery_app import celery_app
from policy_insight.core.config import get_settings
from policy_insight.core.logging import get_logger
from policy_insight.core.metrics import track_task_metrics
from policy_insight.db.session import SessionLocal
from policy_insight.domain.enums import ImpactRating, JobStatus, ReportType
from policy_insight.models.ops import JobRun
from policy_insight.services.agent_autonomy_service import (
    run_agent_self_heal,
    run_agent_self_improvement,
)
from policy_insight.services.analysis_service import (
    analyze_event_record,
    analyze_event_record_tier2,
)
from policy_insight.services.approval_service import process_pending_approval_tasks
from policy_insight.services.bitable_multi_table_service import reconcile_multitable_sync
from policy_insight.services.bitable_sync_service import process_bitable_sync_outbox_batch
from policy_insight.services.cleaning_service import clean_raw_content_record
from policy_insight.services.crawl_scheduler_service import schedule_due_crawls
from policy_insight.services.crawler_service import crawl_source_and_ingest
from policy_insight.services.knowledge_service import sync_event_knowledge
from policy_insight.services.latest_news_push_service import send_latest_news_push
from policy_insight.services.normalization_service import normalize_article_record
from policy_insight.services.notification_service import (
    notify_event_record,
    process_pending_notification_receipts,
)
from policy_insight.services.report_service import generate_report_snapshot
from policy_insight.services.source_alert_delivery_service import process_source_alert_outbox_batch
from policy_insight.services.validation_service import validate_event_record

logger = get_logger(__name__)


def _parse_optional_date(value: str | None) -> date | None:
    if value is None:
        return None
    return date.fromisoformat(value)


@celery_app.task(
    name="policy_insight.tasks.dispatch_due_crawls",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def dispatch_due_crawls() -> dict[str, object]:
    with track_task_metrics("dispatch_due_crawls"):
        logger.info("task.dispatch_due_crawls.started")
        with SessionLocal() as session:
            result = schedule_due_crawls(session)
            for item in result.queued_sources:
                try:
                    crawl_source.delay(item.source_id, item.run_token)
                except Exception as exc:
                    now = datetime.now(UTC)
                    session.add(
                        JobRun(
                            job_type="dispatch_due_crawls",
                            queue_name="crawl",
                            entity_type="source",
                            entity_id=UUID(str(item.source_id)),
                            status=JobStatus.FAILED,
                            payload={
                                "source_id": str(item.source_id),
                                "run_token": item.run_token,
                                "queued_at": item.queued_at,
                                "due_reason": item.due_reason,
                                "dispatch_as_of": result.as_of,
                            },
                            error_message=str(exc),
                            started_at=now,
                            finished_at=now,
                        )
                    )
                    session.commit()
                    logger.warning(
                        "task.dispatch_due_crawls.enqueue_failed",
                        source_id=str(item.source_id),
                        run_token=item.run_token,
                        error=str(exc),
                    )
                    raise
        payload = {
            "queued_source_ids": result.queued_source_ids,
            "queued_count": result.queued_count,
            "as_of": result.as_of,
            "queued_sources": [item.to_dict() for item in result.queued_sources],
        }
        logger.info("task.dispatch_due_crawls.finished", **payload)
        return payload


@celery_app.task(
    name="policy_insight.tasks.crawl_source",
    queue="crawl",
)
def crawl_source(source_id: str, run_token: str | None = None) -> dict:
    with track_task_metrics("crawl_source"):
        logger.info("task.crawl_source.started", source_id=source_id, run_token=run_token)
        with SessionLocal() as session:
            result = crawl_source_and_ingest(session, UUID(source_id), run_token=run_token)
        for raw_content_id in result.raw_content_ids:
            clean_raw_content.delay(raw_content_id)
        payload = result.to_dict()
        logger.info("task.crawl_source.finished", **payload)
        return payload


@celery_app.task(
    name="policy_insight.tasks.process_source_alert_outbox",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def process_source_alert_outbox() -> dict[str, int]:
    with track_task_metrics("process_source_alert_outbox"):
        logger.info("task.process_source_alert_outbox.started")
        with SessionLocal() as session:
            result = process_source_alert_outbox_batch(session)
        payload = result.to_dict()
        logger.info("task.process_source_alert_outbox.finished", **payload)
        return payload


@celery_app.task(
    name="policy_insight.tasks.process_pending_approvals",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def process_pending_approvals() -> dict[str, object]:
    with track_task_metrics("process_pending_approvals"):
        logger.info("task.process_pending_approvals.started")
        with SessionLocal() as session:
            result = process_pending_approval_tasks(session)
        payload = result.to_dict()
        logger.info("task.process_pending_approvals.finished", **payload)
        return payload


@celery_app.task(
    name="policy_insight.tasks.process_pending_notification_receipts",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def process_pending_notification_receipts_task() -> dict[str, object]:
    with track_task_metrics("process_pending_notification_receipts"):
        logger.info("task.process_pending_notification_receipts.started")
        with SessionLocal() as session:
            result = process_pending_notification_receipts(session)
        payload = result.to_dict()
        logger.info("task.process_pending_notification_receipts.finished", **payload)
        return payload


@celery_app.task(
    name="policy_insight.tasks.process_bitable_sync_outbox",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def process_bitable_sync_outbox() -> dict[str, int]:
    with track_task_metrics("process_bitable_sync_outbox"):
        logger.info("task.process_bitable_sync_outbox.started")
        with SessionLocal() as session:
            result = process_bitable_sync_outbox_batch(session)
        payload = result.to_dict()
        logger.info("task.process_bitable_sync_outbox.finished", **payload)
        return payload


@celery_app.task(
    name="policy_insight.tasks.reconcile_bitable_multitable",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def reconcile_bitable_multitable() -> dict[str, object]:
    with track_task_metrics("reconcile_bitable_multitable"):
        settings = get_settings()
        logger.info("task.reconcile_bitable_multitable.started")
        with SessionLocal() as session:
            result = reconcile_multitable_sync(
                session,
                lookback_hours=settings.lark_bitable_multitable_reconcile_lookback_hours,
                limit=settings.lark_bitable_multitable_reconcile_batch_size,
            )
        payload = result.to_dict()
        logger.info("task.reconcile_bitable_multitable.finished", **payload)
        return payload


@celery_app.task(
    name="policy_insight.tasks.clean_raw_content",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def clean_raw_content(raw_content_id: str) -> dict[str, str | bool]:
    with track_task_metrics("clean_raw_content"):
        logger.info("task.clean_raw_content.started", raw_content_id=raw_content_id)
        with SessionLocal() as session:
            result = clean_raw_content_record(session, UUID(raw_content_id))
        if result.should_continue:
            normalize_article.delay(result.article_id)
        payload = {
            "raw_content_id": raw_content_id,
            "article_id": result.article_id,
            "state": result.state,
            "relevance_label": result.relevance_label,
            "should_continue": result.should_continue,
        }
        logger.info("task.clean_raw_content.finished", **payload)
        return payload


@celery_app.task(
    name="policy_insight.tasks.normalize_article",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def normalize_article(article_id: str) -> dict[str, str]:
    with track_task_metrics("normalize_article"):
        logger.info("task.normalize_article.started", article_id=article_id)
        with SessionLocal() as session:
            result = normalize_article_record(session, UUID(article_id))
        if result.needs_analysis:
            analyze_event.delay(result.event_id)
        payload = {
            "article_id": result.article_id,
            "event_id": result.event_id,
            "action": result.action,
            "match_type": result.match_type,
            "candidate_score": result.candidate_score,
            "needs_analysis": result.needs_analysis,
            "needs_reanalysis": result.needs_reanalysis,
        }
        logger.info("task.normalize_article.finished", **payload)
        return payload


@celery_app.task(
    name="policy_insight.tasks.analyze_event",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def analyze_event(event_id: str) -> dict[str, str | bool | int | None]:
    with track_task_metrics("analyze_event"):
        logger.info("task.analyze_event.started", event_id=event_id)
        settings = get_settings()
        tier2_result = None
        knowledge_result = None
        with SessionLocal() as session:
            analysis_result = analyze_event_record(session, UUID(event_id))
            validation_result = validate_event_record(session, UUID(event_id))
            if (
                validation_result.state == "validated"
                and validation_result.impact_rating
                in {
                    ImpactRating.HIGH.value,
                    ImpactRating.CRITICAL.value,
                }
                and bool(getattr(settings, "tier2_analysis_enabled", True))
            ):
                tier2_result = analyze_event_record_tier2(session, UUID(event_id))
            if validation_result.state == "validated":
                knowledge_result = sync_event_knowledge(session, UUID(event_id))

        if tier2_result is not None:
            tier2_status = tier2_result.status
            tier2_provider = tier2_result.provider
            tier2_used_fallback = tier2_result.used_fallback
            tier2_skip_reason = getattr(tier2_result, "skip_reason", None)
        elif validation_result.state != "validated":
            tier2_status = "skipped"
            tier2_provider = None
            tier2_used_fallback = False
            tier2_skip_reason = "validation_not_ready"
        elif not bool(getattr(settings, "tier2_analysis_enabled", True)):
            tier2_status = "skipped"
            tier2_provider = None
            tier2_used_fallback = False
            tier2_skip_reason = "disabled_by_config"
        elif validation_result.impact_rating not in {
            ImpactRating.HIGH.value,
            ImpactRating.CRITICAL.value,
        }:
            tier2_status = "skipped"
            tier2_provider = None
            tier2_used_fallback = False
            tier2_skip_reason = "rating_not_eligible"
        else:
            tier2_status = "skipped"
            tier2_provider = None
            tier2_used_fallback = False
            tier2_skip_reason = None

        notification_queued = validation_result.state == "validated"
        if notification_queued:
            notify_event.delay(event_id)

        payload = {
            "event_id": analysis_result.event_id,
            "state": validation_result.state,
            "processing_tier": (
                tier2_result.processing_tier
                if tier2_result is not None and tier2_result.processing_tier is not None
                else analysis_result.processing_tier
            ),
            "impact_rating": validation_result.impact_rating,
            "original_rating": validation_result.original_rating,
            "policy_type": analysis_result.policy_type,
            "provider": analysis_result.provider,
            "used_fallback": analysis_result.used_fallback,
            "source_count": analysis_result.source_count,
            "analysis_status": analysis_result.status,
            "tier2_status": tier2_status,
            "tier2_provider": tier2_provider,
            "tier2_used_fallback": tier2_used_fallback,
            "tier2_skip_reason": tier2_skip_reason,
            "knowledge_sync_status": (
                knowledge_result.status if knowledge_result is not None else "skipped"
            ),
            "knowledge_conflict": (
                knowledge_result.knowledge_conflict if knowledge_result is not None else False
            ),
            "knowledge_conflict_count": (
                knowledge_result.conflict_count if knowledge_result is not None else 0
            ),
            "validation_status": validation_result.validation_status,
            "validation_state": validation_result.state,
            "validation_result": validation_result.status,
            "was_downgraded": validation_result.downgraded,
            "warning_count": validation_result.warning_count,
            "error_count": validation_result.error_count,
            "notification_queued": notification_queued,
        }
        logger.info("task.analyze_event.finished", **payload)
        return payload


@celery_app.task(
    name="policy_insight.tasks.notify_event",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def notify_event(event_id: str) -> dict[str, str | int | None]:
    with track_task_metrics("notify_event"):
        logger.info("task.notify_event.started", event_id=event_id)
        with SessionLocal() as session:
            result = notify_event_record(session, UUID(event_id))
        payload = {
            "event_id": result.event_id,
            "notification_id": result.notification_id,
            "state": result.state,
            "notification_type": result.notification_type,
            "channel": result.channel,
            "send_status": result.send_status,
            "target_count": result.target_count,
            "delivery_mode": result.delivery_mode,
            "status": result.status,
        }
        logger.info("task.notify_event.finished", **payload)
        return payload


@celery_app.task(
    name="policy_insight.tasks.generate_daily_report",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def generate_daily_report(
    window_end: str | None = None,
    force: bool = False,
) -> dict[str, object]:
    with track_task_metrics("generate_daily_report"):
        logger.info(
            "task.generate_daily_report.started",
            window_end=window_end,
            force=force,
        )
        with SessionLocal() as session:
            result = generate_report_snapshot(
                session,
                report_type=ReportType.DAILY,
                window_end=_parse_optional_date(window_end),
                force=force,
                generation_trigger="scheduled.daily" if window_end is None else "manual.daily",
            )
        payload = result.to_dict()
        logger.info("task.generate_daily_report.finished", **payload)
        return payload


@celery_app.task(
    name="policy_insight.tasks.generate_weekly_report",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def generate_weekly_report(
    window_end: str | None = None,
    force: bool = False,
) -> dict[str, object]:
    with track_task_metrics("generate_weekly_report"):
        logger.info(
            "task.generate_weekly_report.started",
            window_end=window_end,
            force=force,
        )
        with SessionLocal() as session:
            result = generate_report_snapshot(
                session,
                report_type=ReportType.WEEKLY,
                window_end=_parse_optional_date(window_end),
                force=force,
                generation_trigger="scheduled.weekly" if window_end is None else "manual.weekly",
            )
        payload = result.to_dict()
        logger.info("task.generate_weekly_report.finished", **payload)
        return payload


@celery_app.task(
    name="policy_insight.tasks.send_latest_news_daily_push",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def send_latest_news_daily_push() -> dict[str, object]:
    with track_task_metrics("send_latest_news_daily_push"):
        logger.info("task.send_latest_news_daily_push.started")
        with SessionLocal() as session:
            result = send_latest_news_push(session)
        payload = result.to_dict()
        logger.info("task.send_latest_news_daily_push.finished", **payload)
        return payload


@celery_app.task(
    name="policy_insight.tasks.run_agent_self_improvement_scheduled",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def run_agent_self_improvement_scheduled() -> dict[str, object]:
    with track_task_metrics("run_agent_self_improvement_scheduled"):
        settings = get_settings()
        logger.info("task.run_agent_self_improvement_scheduled.started")
        with SessionLocal() as session:
            result = run_agent_self_improvement(
                session,
                lookback_hours=settings.agent_autonomy_self_improvement_lookback_hours,
                max_traces=settings.agent_autonomy_self_improvement_max_traces,
                max_manual_reviews=settings.agent_autonomy_self_improvement_max_manual_reviews,
                persist_memory=settings.agent_autonomy_self_improvement_persist_memory,
            )
        payload = result.to_dict()
        logger.info("task.run_agent_self_improvement_scheduled.finished", **payload)
        return payload


@celery_app.task(
    name="policy_insight.tasks.run_agent_self_heal_scheduled",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def run_agent_self_heal_scheduled() -> dict[str, object]:
    with track_task_metrics("run_agent_self_heal_scheduled"):
        settings = get_settings()
        logger.info("task.run_agent_self_heal_scheduled.started")
        with SessionLocal() as session:
            result = run_agent_self_heal(
                session,
                dry_run=not settings.agent_autonomy_self_heal_apply_safe_fixes,
                fix_llm_circuit_breakers=settings.agent_autonomy_self_heal_fix_llm_circuit_breakers,
                fix_bitable_schema=settings.agent_autonomy_self_heal_fix_bitable_schema,
                fix_safe_outbox_backlog=settings.agent_autonomy_self_heal_fix_safe_outbox_backlog,
                outbox_limit_per_event=settings.agent_autonomy_self_heal_outbox_limit_per_event,
            )
        payload = result.to_dict()
        logger.info("task.run_agent_self_heal_scheduled.finished", **payload)
        return payload
