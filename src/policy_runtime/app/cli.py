from __future__ import annotations

import argparse
import json
from pathlib import Path

from policy_runtime.app.api.router import create_app
from policy_runtime.app.workers.runtime_celery import create_runtime_celery_app
from policy_runtime.domains.crawling.country_attribution import (
    backfill_runtime_article_country_hints,
)
from policy_runtime.infrastructure.lark.long_connection import run_lark_long_connection
from policy_runtime.infrastructure.lark.diagnostics import diagnose_lark_runtime
from policy_runtime.infrastructure.bootstrap.prod_init import (
    check_target_database_is_empty,
    collect_post_restore_stats,
)
from policy_runtime.app.workers.tasks import (
    run_runtime_bitable_contract_audit,
    run_runtime_bitable_legacy_field_clear,
    run_runtime_bitable_placeholder_audit,
    run_runtime_bitable_placeholder_clear,
    run_runtime_bitable_rebuild,
    run_runtime_bitable_sync,
    run_runtime_bitable_workspace_sync,
    run_runtime_crawl_bootstrap,
    run_runtime_crawl_dispatch,
    run_runtime_crawl_source,
    run_runtime_generated_latest_push,
    run_runtime_breaking_news_scan,
    run_runtime_beat,
    run_runtime_knowledge_rebuild,
    run_runtime_latest_push,
    run_runtime_notification_replay,
    run_runtime_ops_diagnostics,
    run_runtime_worker,
    run_runtime_crawl_bootstrap,
)
from policy_runtime.runtime.notifications import (
    expire_runtime_notifications,
    remind_runtime_notifications,
)
from policy_runtime.runtime.notifications.service import (
    NotificationRecipient,
    NotificationRequest,
    build_notification_service,
)

PROD_INIT_REQUIRED_SCHEMAS = ["policy_insight", "policy_runtime"]
PROD_INIT_REQUIRED_TABLES = [
    ("public", "notification_sends"),
    ("public", "notification_receipt_states"),
    ("policy_insight", "notification_sends"),
    ("policy_insight", "notification_receipt_states"),
    ("public", "alembic_version"),
]


def run_runtime_server(host: str, port: int) -> int:
    import uvicorn

    uvicorn.run(create_app(), host=host, port=port)
    return 0


def launch_runtime_worker() -> int:
    app = create_runtime_celery_app()
    app.worker_main(["worker", "--loglevel=INFO"])
    return 0


def launch_runtime_beat() -> int:
    app = create_runtime_celery_app()
    app.start(["beat", "--loglevel=INFO"])
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="policy-runtime")
    subparsers = parser.add_subparsers(dest="command")

    serve = subparsers.add_parser("serve")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)

    send_notification = subparsers.add_parser("send-notification")
    send_notification.add_argument("--notification-key", required=True)
    send_notification.add_argument("--title", required=True)
    send_notification.add_argument("--body", required=True)
    send_notification.add_argument("--group-chat-id", required=True)
    send_notification.add_argument(
        "--recipient-user-id",
        action="append",
        default=[],
    )
    send_notification.add_argument(
        "--recipient-receive-id-type",
        action="append",
        default=[],
    )
    latest_push = subparsers.add_parser("latest-push")
    latest_push.add_argument("--notification-key", required=True)
    latest_push.add_argument("--title", required=True)
    latest_push.add_argument("--body", required=True)
    latest_push.add_argument("--group-chat-id", required=True)
    latest_push.add_argument("--recipient-user-id", action="append", default=[])
    latest_push.add_argument("--recipient-receive-id-type", action="append", default=[])
    generated_latest_push = subparsers.add_parser("generate-latest-push")
    generated_latest_push.add_argument("--chat-id", default="")
    generated_latest_push.add_argument("--country", action="append", default=[])
    generated_latest_push.add_argument("--scan-limit", type=int, default=500)
    breaking_news_scan = subparsers.add_parser("breaking-news-scan")
    breaking_news_scan.add_argument("--country", action="append", default=[])
    breaking_news_scan.add_argument("--scan-limit", type=int, default=0)
    subparsers.add_parser("crawl-bootstrap")
    crawl_dispatch = subparsers.add_parser("crawl-dispatch")
    crawl_source = subparsers.add_parser("crawl-source")
    crawl_source.add_argument("--source-id", required=True)
    bitable_workspace = subparsers.add_parser("bitable-ensure-workspace")
    bitable_workspace.add_argument("--collaborator-open-id", default="")
    subparsers.add_parser("bitable-audit-placeholders")
    subparsers.add_parser("bitable-clear-placeholders")
    subparsers.add_parser("bitable-audit-contracts")
    bitable_clear_legacy_fields = subparsers.add_parser("bitable-clear-legacy-fields")
    bitable_clear_legacy_fields.add_argument("--apply", action="store_true")
    bitable_rebuild = subparsers.add_parser("bitable-rebuild")
    bitable_rebuild.add_argument(
        "--no-clear-first",
        action="store_true",
    )
    bitable_sync = subparsers.add_parser("bitable-sync")
    bitable_sync.add_argument(
        "--table-key",
        required=True,
        choices=[
            "technical_sync",
            "event_board",
            "important_notification_board",
            "receipt_detail",
            "event_timeline",
            "policy_archive_events",
            "policy_archive_sources",
            "country_timeline",
            "management_summary",
            "operator_followup",
        ],
    )
    bitable_sync.add_argument("--records-file", required=True)
    bitable_sync.add_argument("--assume-empty", action="store_true")
    knowledge_rebuild = subparsers.add_parser("knowledge-rebuild")
    knowledge_rebuild.add_argument("--event-id", action="append", default=[])
    knowledge_rebuild.add_argument("--state", action="append", default=[])
    knowledge_rebuild.add_argument("--limit", type=int, default=100)
    country_hints_backfill = subparsers.add_parser("country-hints-backfill")
    country_hints_backfill.add_argument("--limit", type=int, default=0)
    notification_replay = subparsers.add_parser("notification-replay")
    notification_replay.add_argument("--event-id", action="append", default=[])
    notification_replay.add_argument("--state", action="append", default=[])
    notification_replay.add_argument("--limit", type=int, default=50)
    notification_replay.add_argument("--preview-limit", type=int, default=5)
    prod_init_check = subparsers.add_parser("prod-init-check-empty")
    prod_init_check.add_argument("--database-url", required=True)
    prod_init_verify = subparsers.add_parser("prod-init-verify")
    prod_init_verify.add_argument("--database-url", required=True)

    subparsers.add_parser("worker")
    subparsers.add_parser("beat")
    subparsers.add_parser("ops-diagnostics")
    subparsers.add_parser("remind-notifications")
    subparsers.add_parser("expire-notifications")
    subparsers.add_parser("lark-long")
    lark_diagnose = subparsers.add_parser("lark-diagnose")
    lark_diagnose.add_argument("--message-id", default="")
    lark_diagnose.add_argument("--chat-id", default="")
    lark_diagnose.add_argument("--max-lines", type=int, default=200)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "serve":
        return run_runtime_server(args.host, args.port)

    if args.command == "lark-long":
        return run_lark_long_connection()

    if args.command == "worker":
        return launch_runtime_worker()

    if args.command == "beat":
        return launch_runtime_beat()

    if args.command == "latest-push":
        print(
            json.dumps(
                run_runtime_latest_push(
                    notification_key=args.notification_key,
                    title=args.title,
                    body=args.body,
                    group_chat_id=args.group_chat_id,
                    recipient_user_ids=list(args.recipient_user_id),
                    recipient_receive_id_types=list(args.recipient_receive_id_type),
                ),
                ensure_ascii=False,
            )
        )
        return 0

    if args.command == "generate-latest-push":
        print(
            json.dumps(
                run_runtime_generated_latest_push(
                    chat_id=str(args.chat_id or "").strip() or None,
                    countries=list(args.country),
                    scan_limit=args.scan_limit,
                ),
                ensure_ascii=False,
            )
        )
        return 0

    if args.command == "breaking-news-scan":
        print(
            json.dumps(
                run_runtime_breaking_news_scan(
                    country_codes=list(args.country),
                    scan_limit=args.scan_limit if args.scan_limit > 0 else None,
                ),
                ensure_ascii=False,
            )
        )
        return 0

    if args.command == "crawl-bootstrap":
        print(json.dumps(run_runtime_crawl_bootstrap(), ensure_ascii=False))
        return 0

    if args.command == "crawl-dispatch":
        print(json.dumps(run_runtime_crawl_dispatch(), ensure_ascii=False))
        return 0

    if args.command == "crawl-source":
        print(
            json.dumps(
                run_runtime_crawl_source(source_id=args.source_id),
                ensure_ascii=False,
            )
        )
        return 0

    if args.command == "bitable-ensure-workspace":
        print(
            json.dumps(
                run_runtime_bitable_workspace_sync(
                    collaborator_open_id=str(args.collaborator_open_id or "").strip() or None,
                ),
                ensure_ascii=False,
            )
        )
        return 0

    if args.command == "bitable-audit-placeholders":
        print(json.dumps(run_runtime_bitable_placeholder_audit(), ensure_ascii=False))
        return 0

    if args.command == "bitable-clear-placeholders":
        print(json.dumps(run_runtime_bitable_placeholder_clear(), ensure_ascii=False))
        return 0

    if args.command == "bitable-audit-contracts":
        print(json.dumps(run_runtime_bitable_contract_audit(), ensure_ascii=False))
        return 0

    if args.command == "bitable-clear-legacy-fields":
        print(
            json.dumps(
                run_runtime_bitable_legacy_field_clear(apply=bool(args.apply)),
                ensure_ascii=False,
            )
        )
        return 0

    if args.command == "bitable-rebuild":
        print(
            json.dumps(
                run_runtime_bitable_rebuild(clear_first=not bool(args.no_clear_first)),
                ensure_ascii=False,
            )
        )
        return 0

    if args.command == "bitable-sync":
        records = json.loads(Path(args.records_file).read_text(encoding="utf-8"))
        print(
            json.dumps(
                run_runtime_bitable_sync(
                    table_key=args.table_key,
                    records=list(records),
                    assume_empty=bool(args.assume_empty),
                ),
                ensure_ascii=False,
            )
        )
        return 0

    if args.command == "knowledge-rebuild":
        print(
            json.dumps(
                run_runtime_knowledge_rebuild(
                    event_ids=list(args.event_id),
                    states=list(args.state),
                    limit=args.limit,
                ),
                ensure_ascii=False,
            )
        )
        return 0

    if args.command == "country-hints-backfill":
        from policy_runtime.infrastructure.db.session import SessionLocal

        with SessionLocal() as session:
            payload = backfill_runtime_article_country_hints(
                session,
                limit=args.limit if args.limit > 0 else None,
            )
            session.commit()
        print(json.dumps(payload, ensure_ascii=False))
        return 0

    if args.command == "notification-replay":
        print(
            json.dumps(
                run_runtime_notification_replay(
                    event_ids=list(args.event_id),
                    states=list(args.state),
                    limit=args.limit,
                    preview_limit=args.preview_limit,
                ),
                ensure_ascii=False,
            )
        )
        return 0

    if args.command == "prod-init-check-empty":
        payload = check_target_database_is_empty(
            args.database_url,
            required_schemas=PROD_INIT_REQUIRED_SCHEMAS,
            required_tables=PROD_INIT_REQUIRED_TABLES,
        )
        print(json.dumps(payload, ensure_ascii=False))
        return 0 if payload.get("ok") else 1

    if args.command == "prod-init-verify":
        payload = collect_post_restore_stats(args.database_url)
        print(json.dumps(payload, ensure_ascii=False))
        return 0

    if args.command == "ops-diagnostics":
        print(json.dumps(run_runtime_ops_diagnostics(), ensure_ascii=False))
        return 0

    if args.command == "lark-diagnose":
        print(
            json.dumps(
                diagnose_lark_runtime(
                    message_id=args.message_id,
                    chat_id=args.chat_id,
                    max_lines=args.max_lines,
                ),
                ensure_ascii=False,
            )
        )
        return 0

    if args.command == "remind-notifications":
        print(remind_runtime_notifications())
        return 0

    if args.command == "expire-notifications":
        print(expire_runtime_notifications())
        return 0

    if args.command != "send-notification":
        parser.print_help()
        return 0

    service = build_notification_service()
    result = service.send_notification(
        NotificationRequest(
            notification_key=args.notification_key,
            title=args.title,
            body=args.body,
            group_chat_id=args.group_chat_id,
            recipients=[
                NotificationRecipient(
                    user_id=user_id,
                    receive_id_type=args.recipient_receive_id_type[index]
                    if index < len(args.recipient_receive_id_type)
                    else "user_id",
                )
                for index, user_id in enumerate(args.recipient_user_id)
            ],
        )
    )
    print(result.group_message_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
