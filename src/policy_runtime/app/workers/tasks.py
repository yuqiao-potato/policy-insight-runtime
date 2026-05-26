from __future__ import annotations

from celery import shared_task

from policy_runtime.domains.crawling.service import crawl_runtime_source_now
from policy_runtime.domains.crawling.source_repository import bootstrap_runtime_crawling
from policy_runtime.infrastructure.bitable.rebuild import rebuild_runtime_bitable_workspace
from policy_runtime.infrastructure.bitable.service import build_runtime_bitable_service
from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.domains.ops_status.service import summarize_public_runtime_status
from policy_runtime.infrastructure.lark.client import LarkClient
from policy_runtime.infrastructure.lark.long_connection import diagnostic_long_connection_status
from policy_runtime.runtime.notifications import (
    expire_runtime_notifications as expire_notifications,
    remind_runtime_notifications as remind_notifications,
)
from policy_runtime.runtime.operations import (
    dispatch_runtime_due_crawls,
    generate_runtime_latest_push,
    rebuild_runtime_knowledge,
    scan_runtime_breaking_news,
    replay_runtime_notifications,
)
from policy_runtime.runtime.notifications.service import (
    NotificationRequest,
    NotificationRecipient,
    build_notification_service,
)


def _build_recipients(
    recipient_user_ids: list[str],
    recipient_receive_id_types: list[str] | None = None,
) -> list[NotificationRecipient]:
    receive_id_types = recipient_receive_id_types or []
    return [
        NotificationRecipient(
            user_id=user_id,
            receive_id_type=receive_id_types[index] if index < len(receive_id_types) else "user_id",
        )
        for index, user_id in enumerate(recipient_user_ids)
    ]


def send_runtime_notification(
    *,
    notification_key: str | None = None,
    title: str | None = None,
    body: str | None = None,
    group_chat_id: str | None = None,
    recipient_user_ids: list[str] | None = None,
    recipient_receive_id_types: list[str] | None = None,
    source_kind: str = "worker",
    notification_type: str = "manual",
) -> dict[str, object]:
    required_fields = {
        "notification_key": notification_key,
        "title": title,
        "body": body,
        "group_chat_id": group_chat_id,
    }
    missing = [name for name, value in required_fields.items() if not str(value or "").strip()]
    if missing:
        raise ValueError(f"missing required runtime notification inputs: {', '.join(missing)}")

    service = build_notification_service()
    result = service.send_notification(
        NotificationRequest(
            notification_key=str(notification_key),
            title=str(title),
            body=str(body),
            group_chat_id=str(group_chat_id),
            recipients=_build_recipients(recipient_user_ids or [], recipient_receive_id_types),
        )
    )
    if isinstance(result, dict):
        return dict(result)
    payload = {
        "notification_id": result.notification_id,
        "group_message_id": result.group_message_id,
        "receipts": [
            {
                "user_id": receipt.user_id,
                "message_id": receipt.message_id,
                "receive_id_type": receipt.receive_id_type,
                "state": receipt.state,
            }
            for receipt in result.receipts
        ],
        "source_kind": source_kind,
        "notification_type": notification_type,
    }
    return payload


def remind_runtime_notifications() -> dict[str, object]:
    if not _runtime_scheduled_push_enabled():
        return _scheduled_push_disabled("remind_notifications")
    return remind_notifications()


def expire_runtime_notifications() -> dict[str, object]:
    return expire_notifications()


def run_runtime_latest_push(
    *,
    notification_key: str,
    title: str,
    body: str,
    group_chat_id: str,
    recipient_user_ids: list[str] | None = None,
    recipient_receive_id_types: list[str] | None = None,
) -> dict[str, object]:
    if not _runtime_scheduled_push_enabled():
        return _scheduled_push_disabled("latest_push")
    return send_runtime_notification(
        notification_key=notification_key,
        title=title,
        body=body,
        group_chat_id=group_chat_id,
        recipient_user_ids=recipient_user_ids or [],
        recipient_receive_id_types=recipient_receive_id_types or [],
        source_kind="latest_push",
        notification_type="latest_push",
    )


def run_runtime_generated_latest_push(
    *,
    chat_id: str | None = None,
    countries: list[str] | None = None,
    scan_limit: int = 500,
) -> dict[str, object]:
    if not _runtime_scheduled_push_enabled():
        return _scheduled_push_disabled("generated_latest_push")
    return generate_runtime_latest_push(
        chat_id=chat_id,
        countries=countries,
        scan_limit=scan_limit,
    )


def run_runtime_crawl_dispatch() -> dict[str, object]:
    return dispatch_runtime_due_crawls()


def run_runtime_crawl_bootstrap() -> dict[str, object]:
    return bootstrap_runtime_crawling()


def run_runtime_crawl_source(
    *,
    source_id: str,
) -> dict[str, object]:
    return crawl_runtime_source_now(source_id)


def run_runtime_knowledge_rebuild(
    *,
    event_ids: list[str] | None = None,
    states: list[str] | None = None,
    limit: int = 100,
) -> dict[str, object]:
    return rebuild_runtime_knowledge(
        event_ids=event_ids,
        states=states,
        limit=limit,
    )


def run_runtime_notification_replay(
    *,
    event_ids: list[str] | None = None,
    states: list[str] | None = None,
    limit: int = 50,
    preview_limit: int = 5,
) -> dict[str, object]:
    return replay_runtime_notifications(
        event_ids=event_ids,
        states=states,
        limit=limit,
        preview_limit=preview_limit,
    )


def run_runtime_breaking_news_scan(
    *,
    country_codes: list[str] | None = None,
    scan_limit: int | None = None,
) -> dict[str, object]:
    if not _runtime_scheduled_push_enabled():
        return _scheduled_push_disabled("breaking_news_scan")
    return scan_runtime_breaking_news(
        country_codes=country_codes,
        scan_limit=scan_limit,
    )


def run_runtime_bitable_workspace_sync(
    *,
    collaborator_open_id: str | None = None,
) -> dict[str, object]:
    return build_runtime_bitable_service().ensure_workspace(
        collaborator_open_id=collaborator_open_id
    )


def run_runtime_bitable_sync(
    *,
    table_key: str,
    records: list[dict[str, object]] | None = None,
    assume_empty: bool = False,
) -> dict[str, object]:
    return build_runtime_bitable_service().sync_table(
        table_key,
        records=list(records or []),
        assume_empty=assume_empty,
    )


def run_runtime_bitable_rebuild(
    *,
    clear_first: bool = True,
) -> dict[str, object]:
    return rebuild_runtime_bitable_workspace(clear_first=clear_first)


def run_runtime_bitable_placeholder_audit() -> dict[str, object]:
    return build_runtime_bitable_service().audit_placeholder_tables()


def run_runtime_bitable_placeholder_clear() -> dict[str, object]:
    return build_runtime_bitable_service().clear_placeholder_tables()


def run_runtime_bitable_contract_audit() -> dict[str, object]:
    return build_runtime_bitable_service().audit_table_contracts()


def run_runtime_bitable_legacy_field_clear(
    *,
    apply: bool = False,
) -> dict[str, object]:
    return build_runtime_bitable_service().clear_legacy_fields(apply=apply)


@shared_task(name="policy_runtime.runtime.notifications.remind")
def remind_runtime_notifications_task() -> dict[str, object]:
    return remind_runtime_notifications()


@shared_task(name="policy_runtime.runtime.notifications.expire")
def expire_runtime_notifications_task() -> dict[str, object]:
    return expire_runtime_notifications()


@shared_task(name="policy_runtime.runtime.operations.generated_latest_push")
def generated_latest_push_task(
    chat_id: str | None = None,
    countries: list[str] | None = None,
    scan_limit: int = 500,
) -> dict[str, object]:
    return run_runtime_generated_latest_push(
        chat_id=chat_id,
        countries=countries,
        scan_limit=scan_limit,
    )


@shared_task(name="policy_runtime.runtime.operations.crawl_dispatch")
def crawl_dispatch_task() -> dict[str, object]:
    return run_runtime_crawl_dispatch()


@shared_task(name="policy_runtime.runtime.operations.crawl_source")
def crawl_source_task(source_id: str) -> dict[str, object]:
    return run_runtime_crawl_source(source_id=source_id)


@shared_task(name="policy_runtime.runtime.operations.knowledge_rebuild")
def knowledge_rebuild_task(
    event_ids: list[str] | None = None,
    states: list[str] | None = None,
    limit: int = 100,
) -> dict[str, object]:
    return run_runtime_knowledge_rebuild(
        event_ids=event_ids,
        states=states,
        limit=limit,
    )


@shared_task(name="policy_runtime.runtime.operations.notification_replay")
def notification_replay_task(
    event_ids: list[str] | None = None,
    states: list[str] | None = None,
    limit: int = 50,
    preview_limit: int = 5,
) -> dict[str, object]:
    return run_runtime_notification_replay(
        event_ids=event_ids,
        states=states,
        limit=limit,
        preview_limit=preview_limit,
    )


@shared_task(name="policy_runtime.runtime.operations.breaking_news_scan")
def breaking_news_scan_task(
    country_codes: list[str] | None = None,
    scan_limit: int | None = None,
) -> dict[str, object]:
    return run_runtime_breaking_news_scan(
        country_codes=country_codes,
        scan_limit=scan_limit,
    )


@shared_task(name="policy_runtime.runtime.bitable.ensure_workspace")
def bitable_ensure_workspace_task(
    collaborator_open_id: str | None = None,
) -> dict[str, object]:
    return run_runtime_bitable_workspace_sync(collaborator_open_id=collaborator_open_id)


@shared_task(name="policy_runtime.runtime.bitable.sync")
def bitable_sync_task(
    table_key: str,
    records: list[dict[str, object]] | None = None,
    assume_empty: bool = False,
) -> dict[str, object]:
    return run_runtime_bitable_sync(
        table_key=table_key,
        records=records,
        assume_empty=assume_empty,
    )


@shared_task(name="policy_runtime.runtime.bitable.rebuild")
def bitable_rebuild_task(
    clear_first: bool = True,
) -> dict[str, object]:
    return run_runtime_bitable_rebuild(clear_first=clear_first)


@shared_task(name="policy_runtime.runtime.bitable.placeholder_audit")
def bitable_placeholder_audit_task() -> dict[str, object]:
    return run_runtime_bitable_placeholder_audit()


@shared_task(name="policy_runtime.runtime.bitable.placeholder_clear")
def bitable_placeholder_clear_task() -> dict[str, object]:
    return run_runtime_bitable_placeholder_clear()


def run_runtime_ops_diagnostics() -> dict[str, object]:
    status = summarize_public_runtime_status()
    long_connection = diagnostic_long_connection_status()
    return {
        "ok": True,
        "status": {
            **status,
            "supported_ingress": ["lark-long"],
            "scheduler_observable": bool(status.get("scheduler_observable", False)),
            "lark_long_enabled": bool(long_connection.get("enabled", False)),
            "lark_long_configured": bool(long_connection.get("configured", False)),
        },
    }


def run_runtime_daily_ops_diagnostics() -> dict[str, object]:
    settings = RuntimeSettings.from_env()
    if not _settings_scheduled_push_enabled(settings):
        return _scheduled_push_disabled("daily_ops_diagnostics")
    target_id = str(settings.daily_briefing_dispatch_receipt_target_id or "").strip()
    target_type = str(settings.daily_briefing_dispatch_receipt_target_type or "").strip()
    if not target_id:
        return {
            "ok": False,
            "sent": False,
            "reason": "daily diagnostics receipt target is not configured",
        }
    if target_type not in {"chat_id", "open_id", "user_id"}:
        target_type = "open_id"

    ok = True
    try:
        payload = run_runtime_ops_diagnostics()
        status = payload.get("status") if isinstance(payload, dict) else {}
        if not isinstance(status, dict):
            status = {}
        lines = _build_daily_ops_diagnostics_lines(status=status)
    except Exception as exc:
        ok = False
        lines = _build_daily_ops_diagnostics_error_lines(exc)

    response = LarkClient(settings=settings).send_text(
        target_id,
        "\n".join(lines),
        receive_id_type=target_type,
    )
    return {
        "ok": ok,
        "sent": True,
        "message_id": response.get("message_id"),
        "target_type": target_type,
    }


def _build_daily_ops_diagnostics_lines(*, status: dict[str, object]) -> list[str]:
    lines = [
        "每日自检",
        f"runtime_ok: {_bool_text(status.get('runtime_ok'))}",
        f"database_ready: {_bool_text(status.get('database_ready'))}",
        f"lark_configured: {_bool_text(status.get('lark_configured'))}",
        f"router_llm_configured: {_bool_text(status.get('router_llm_configured'))}",
        f"scheduler_observable: {_bool_text(status.get('scheduler_observable'))}",
        f"lark_long_enabled: {_bool_text(status.get('lark_long_enabled'))}",
        f"lark_long_configured: {_bool_text(status.get('lark_long_configured'))}",
    ]
    supported_ingress = status.get("supported_ingress")
    if isinstance(supported_ingress, (list, tuple)):
        lines.append("supported_ingress: " + ", ".join(str(item) for item in supported_ingress))
    return lines


def _build_daily_ops_diagnostics_error_lines(exc: Exception) -> list[str]:
    return [
        "每日自检",
        "状态：异常",
        "说明：运行自检时发生错误，请检查 API、数据库、worker 或 lark-long 服务日志。",
        f"错误类型：{type(exc).__name__}",
    ]


def _bool_text(value: object) -> str:
    return "true" if bool(value) else "false"


def _scheduled_push_disabled(operation: str) -> dict[str, object]:
    return {
        "ok": True,
        "sent": False,
        "skipped": True,
        "reason": "runtime_scheduled_push_disabled",
        "operation": operation,
    }


def _runtime_scheduled_push_enabled() -> bool:
    return _settings_scheduled_push_enabled(RuntimeSettings.from_env())


def _settings_scheduled_push_enabled(settings: object) -> bool:
    return bool(getattr(settings, "runtime_scheduled_push_enabled", True))


@shared_task(name="policy_runtime.runtime.operations.ops_diagnostics_daily")
def daily_ops_diagnostics_task() -> dict[str, object]:
    return run_runtime_daily_ops_diagnostics()


def run_runtime_worker() -> dict[str, object]:
    registered = register_tasks()
    return {"ok": True, "registered": len(registered)}


def run_runtime_beat() -> dict[str, object]:
    return {
        "ok": True,
        "scheduled": [
            "run_runtime_crawl_dispatch",
            "remind_runtime_notifications",
            "expire_runtime_notifications",
            "run_runtime_generated_latest_push",
            "run_runtime_breaking_news_scan",
            "run_runtime_daily_ops_diagnostics",
        ],
    }


def register_tasks() -> list[object]:
    return [
        send_runtime_notification,
        remind_runtime_notifications,
        expire_runtime_notifications,
        run_runtime_latest_push,
        run_runtime_generated_latest_push,
        run_runtime_crawl_dispatch,
        run_runtime_crawl_source,
        run_runtime_knowledge_rebuild,
        run_runtime_notification_replay,
        run_runtime_breaking_news_scan,
        run_runtime_bitable_workspace_sync,
        run_runtime_bitable_sync,
        run_runtime_bitable_rebuild,
        run_runtime_bitable_placeholder_audit,
        run_runtime_bitable_placeholder_clear,
        run_runtime_ops_diagnostics,
        run_runtime_daily_ops_diagnostics,
    ]
