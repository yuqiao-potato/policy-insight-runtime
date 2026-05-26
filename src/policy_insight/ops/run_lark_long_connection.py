from __future__ import annotations

import asyncio
import fcntl
import json
import os
import socket
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import lark_oapi as lark
from lark_oapi import LogLevel, ws
from lark_oapi.api.im.v1 import P2ImMessageReceiveV1
from lark_oapi.event.callback.model.p2_card_action_trigger import (
    P2CardActionTrigger,
    P2CardActionTriggerResponse,
)
from lark_oapi.ws import client as ws_client_module
from sqlalchemy import text

from policy_insight.core.config import get_settings
from policy_insight.core.logging import configure_logging, get_logger
from policy_insight.db.session import SessionLocal
from policy_insight.ops.run_runtime_probe import (
    _LARK_LONG_STATUS_FILE_PATH,
    _current_release_fingerprint,
)
from policy_insight.services.approval_service import build_lark_approval_card_action_response
from policy_insight.services.lark_qa_service import (
    process_lark_event_payload,
    process_lark_event_payload_safe,
)
from policy_insight.services.notification_service import (
    apply_lark_notification_receipt_action,
    build_lark_notification_receipt_action_response,
    is_lark_notification_receipt_action,
)

logger = get_logger(__name__)
_PUBLIC_DNS_RESOLVER_URL = "https://dns.google/resolve"
_LOCK_FILE_PATH = Path(tempfile.gettempdir()) / "policy_insight_lark_long.lock"


def _acquire_single_instance_lock() -> object:
    _LOCK_FILE_PATH.parent.mkdir(parents=True, exist_ok=True)
    handle = _LOCK_FILE_PATH.open("a+", encoding="utf-8")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        handle.seek(0)
        existing_pid = handle.read().strip() or None
        handle.close()
        suffix = f" (pid={existing_pid})" if existing_pid else ""
        raise RuntimeError(f"Another lark-long instance is already running{suffix}") from exc
    handle.seek(0)
    handle.truncate()
    handle.write(str(os.getpid()))
    handle.flush()
    return handle


def _release_single_instance_lock(handle: object) -> None:
    try:
        if hasattr(handle, "seek"):
            handle.seek(0)
        if hasattr(handle, "truncate"):
            handle.truncate()
        if hasattr(handle, "flush"):
            handle.flush()
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def _warmup_database_connection() -> None:
    started_at = time.perf_counter()
    with SessionLocal() as session:
        session.execute(text("select 1"))
    logger.info(
        "lark.long_connection.db_warmed",
        pid=os.getpid(),
        latency_ms=int((time.perf_counter() - started_at) * 1000),
    )


def _write_runtime_status_file() -> None:
    payload = {
        "pid": os.getpid(),
        "service": "lark-long",
        "started_at": datetime.now(UTC).isoformat(),
        "release_fingerprint": _current_release_fingerprint(),
    }
    _LARK_LONG_STATUS_FILE_PATH.write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )


def _clear_runtime_status_file() -> None:
    try:
        _LARK_LONG_STATUS_FILE_PATH.unlink()
    except FileNotFoundError:
        return


def _user_id_dict(user_id: object) -> dict[str, str]:
    if user_id is None:
        return {}
    return {
        key: value
        for key in ("open_id", "user_id", "union_id")
        if (value := getattr(user_id, key, None))
    }


def _object_dict(value: object, fields: tuple[str, ...]) -> dict[str, object]:
    if value is None:
        return {}
    return {field: getattr(value, field, None) for field in fields}


def _mentions_payload(mentions: object) -> list[dict[str, object]]:
    if not mentions:
        return []
    payload: list[dict[str, object]] = []
    for mention in mentions:
        payload.append(
            {
                "key": getattr(mention, "key", None),
                "id": _user_id_dict(getattr(mention, "id", None)),
                "name": getattr(mention, "name", None),
                "tenant_key": getattr(mention, "tenant_key", None),
            }
        )
    return payload


def _event_to_payload(data: P2ImMessageReceiveV1) -> dict[str, object]:
    header = getattr(data, "header", None)
    event = getattr(data, "event", None)
    sender = getattr(event, "sender", None) if event is not None else None
    message = getattr(event, "message", None) if event is not None else None
    return {
        "schema": getattr(data, "schema", None) or "2.0",
        "header": {
            "event_id": getattr(header, "event_id", None),
            "token": getattr(header, "token", None),
            "create_time": getattr(header, "create_time", None),
            "event_type": getattr(header, "event_type", None) or "im.message.receive_v1",
            "tenant_key": getattr(header, "tenant_key", None),
            "app_id": getattr(header, "app_id", None),
        },
        "event": {
            "sender": {
                "sender_id": _user_id_dict(getattr(sender, "sender_id", None)),
                "sender_type": getattr(sender, "sender_type", None),
                "tenant_key": getattr(sender, "tenant_key", None),
            },
            "message": {
                "message_id": getattr(message, "message_id", None),
                "root_id": getattr(message, "root_id", None),
                "parent_id": getattr(message, "parent_id", None),
                "create_time": getattr(message, "create_time", None),
                "update_time": getattr(message, "update_time", None),
                "chat_id": getattr(message, "chat_id", None),
                "thread_id": getattr(message, "thread_id", None),
                "chat_type": getattr(message, "chat_type", None),
                "message_type": getattr(message, "message_type", None),
                "content": getattr(message, "content", None),
                "mentions": _mentions_payload(getattr(message, "mentions", None)),
                "user_agent": getattr(message, "user_agent", None),
            },
        },
    }


def _handle_message(data: P2ImMessageReceiveV1) -> None:
    payload = _event_to_payload(data)
    logger.info(
        "lark.long_connection.message_received",
        pid=os.getpid(),
        payload=json.dumps(payload, ensure_ascii=False),
    )
    process_lark_event_payload_safe(payload)


def _card_action_to_payload(data: P2CardActionTrigger) -> dict[str, object]:
    header = getattr(data, "header", None)
    event = getattr(data, "event", None)
    action = getattr(event, "action", None) if event is not None else None
    context = getattr(event, "context", None) if event is not None else None
    operator = getattr(event, "operator", None) if event is not None else None
    return {
        "schema": getattr(data, "schema", None) or "2.0",
        "header": {
            "event_id": getattr(header, "event_id", None),
            "token": getattr(header, "token", None),
            "create_time": getattr(header, "create_time", None),
            "event_type": getattr(header, "event_type", None) or "card.action.trigger",
            "tenant_key": getattr(header, "tenant_key", None),
            "app_id": getattr(header, "app_id", None),
        },
        "event": {
            "operator": _object_dict(
                operator,
                ("tenant_key", "user_id", "open_id", "union_id"),
            ),
            "token": getattr(event, "token", None),
            "action": _object_dict(
                action,
                (
                    "value",
                    "tag",
                    "option",
                    "timezone",
                    "name",
                    "form_value",
                    "input_value",
                    "options",
                    "checked",
                ),
            ),
            "host": getattr(event, "host", None),
            "delivery_type": getattr(event, "delivery_type", None),
            "context": _object_dict(
                context,
                ("url", "preview_token", "open_message_id", "open_chat_id"),
            ),
        },
    }


def _handle_card_action(data: P2CardActionTrigger) -> P2CardActionTriggerResponse:
    started_at = time.perf_counter()
    payload = _card_action_to_payload(data)
    logger.info(
        "lark.long_connection.card_action_received",
        pid=os.getpid(),
        payload=json.dumps(payload, ensure_ascii=False),
    )
    try:
        if is_lark_notification_receipt_action(payload):
            with SessionLocal() as session:
                outcome = apply_lark_notification_receipt_action(session, payload=payload)
            response_payload = build_lark_notification_receipt_action_response(outcome)
        else:
            outcome = process_lark_event_payload(payload)
            response_payload = build_lark_approval_card_action_response(outcome)
        logger.info(
            "lark.long_connection.card_action_completed",
            pid=os.getpid(),
            status=str(outcome.get("status") or ""),
            approval_task_id=outcome.get("approval_task_id"),
            approval_status=outcome.get("approval_status"),
            decision=outcome.get("decision"),
            latency_ms=int((time.perf_counter() - started_at) * 1000),
        )
    except Exception as exc:  # pragma: no cover
        logger.exception(
            "lark.long_connection.card_action_failed",
            pid=os.getpid(),
            error=str(exc),
            latency_ms=int((time.perf_counter() - started_at) * 1000),
        )
        response_payload = {"toast": {"type": "error", "content": "审批处理失败，请稍后重试"}}
    return P2CardActionTriggerResponse(response_payload)


def _connection_metadata(conn_url: str) -> tuple[str, str, str]:
    parsed = urlparse(conn_url)
    query = parse_qs(parsed.query)
    host = parsed.hostname or ""
    conn_id = str(query.get("device_id", [""])[0])
    service_id = str(query.get("service_id", [""])[0])
    return host, conn_id, service_id


def _resolve_socket_addresses(host: str) -> list[str]:
    if not host:
        return []
    values: list[str] = []
    try:
        records = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except OSError:
        return values
    for item in records:
        address = item[4][0]
        if address not in values:
            values.append(address)
    return values


def _resolve_public_dns(host: str) -> list[str]:
    if not host:
        return []
    try:
        response = httpx.get(
            _PUBLIC_DNS_RESOLVER_URL,
            params={"name": host, "type": "A"},
            timeout=5.0,
        )
        response.raise_for_status()
        payload = response.json()
    except Exception:
        return []

    values: list[str] = []
    for answer in payload.get("Answer", []):
        if not isinstance(answer, dict) or int(answer.get("type", 0)) != 1:
            continue
        address = str(answer.get("data") or "").strip()
        if address and address not in values:
            values.append(address)
    return values


async def _open_websocket_connection(
    conn_url: str,
    *,
    target_ip: str | None = None,
) -> object:
    parsed = urlparse(conn_url)
    kwargs = {
        "proxy": None,
        "compression": None,
        "ping_interval": None,
        "open_timeout": 10,
        "close_timeout": 10,
    }
    if target_ip:
        kwargs.update(
            {
                "host": target_ip,
                "port": parsed.port or 443,
                "server_hostname": parsed.hostname,
            }
        )
    return await ws_client_module.websockets.connect(conn_url, **kwargs)


async def _connect_client(client: ws.Client) -> dict[str, object]:
    conn_url = client._get_conn_url()
    host, conn_id, service_id = _connection_metadata(conn_url)
    local_ips = _resolve_socket_addresses(host)

    try:
        conn = await _open_websocket_connection(conn_url)
        resolution_mode = "direct"
        target_ip = None
    except Exception as exc:
        public_ips = _resolve_public_dns(host)
        if not public_ips or set(public_ips).intersection(local_ips):
            raise

        logger.warning(
            "lark.long_connection.dns_mismatch_detected",
            host=host,
            local_ips=local_ips,
            public_ips=public_ips,
            direct_error_type=type(exc).__name__,
            direct_error_message=str(exc) or None,
        )
        last_exc = exc
        conn = None
        target_ip = None
        for candidate_ip in public_ips:
            try:
                conn = await _open_websocket_connection(conn_url, target_ip=candidate_ip)
                target_ip = candidate_ip
                break
            except Exception as override_exc:
                last_exc = override_exc
                logger.warning(
                    "lark.long_connection.connect_override_failed",
                    host=host,
                    target_ip=candidate_ip,
                    error_type=type(override_exc).__name__,
                    error_message=str(override_exc) or None,
                )
        if conn is None:
            raise last_exc from None
        resolution_mode = "public_dns_override"

    client._conn = conn
    client._conn_url = conn_url
    client._conn_id = conn_id
    client._service_id = service_id
    return {
        "host": host,
        "conn_id": conn_id,
        "service_id": service_id,
        "resolution_mode": resolution_mode,
        "target_ip": target_ip,
        "local_ips": local_ips,
    }


async def _run_long_connection_client(client: ws.Client) -> None:
    ws_client_module.loop = asyncio.get_running_loop()
    attempt = 0
    while True:
        ping_task: asyncio.Task[object] | None = None
        receive_task: asyncio.Task[object] | None = None
        try:
            attempt += 1
            connection = await _connect_client(client)
            logger.info(
                "lark.long_connection.connected",
                pid=os.getpid(),
                attempt=attempt,
                conn_id=getattr(client, "_conn_id", None),
                service_id=getattr(client, "_service_id", None),
                host=connection.get("host"),
                resolution_mode=connection.get("resolution_mode"),
                target_ip=connection.get("target_ip"),
                local_ips=connection.get("local_ips"),
            )
            attempt = 0
            ping_task = asyncio.create_task(client._ping_loop())
            receive_task = asyncio.create_task(client._receive_message_loop())
            await receive_task
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            delay_seconds = min(30, 2 ** min(attempt - 1, 4))
            logger.warning(
                "lark.long_connection.connect_retry",
                pid=os.getpid(),
                attempt=attempt,
                error_type=type(exc).__name__,
                error_message=str(exc) or None,
                retry_in_seconds=delay_seconds,
            )
            await asyncio.sleep(delay_seconds)
        finally:
            for task in (ping_task, receive_task):
                if task is not None and not task.done():
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
                    except Exception:
                        pass
            await client._disconnect()


def main() -> None:
    configure_logging()
    lock_handle = _acquire_single_instance_lock()
    settings = get_settings()
    if not settings.lark_app_id or not settings.lark_app_secret:
        raise RuntimeError("PI_LARK_APP_ID and PI_LARK_APP_SECRET are required")
    _warmup_database_connection()
    _write_runtime_status_file()

    event_handler = (
        lark.EventDispatcherHandler.builder(
            getattr(settings, "lark_encrypt_key", "") or "",
            getattr(settings, "lark_verification_token", "") or "",
            LogLevel.INFO,
        )
        .register_p2_im_message_receive_v1(_handle_message)
        .register_p2_card_action_trigger(_handle_card_action)
        .build()
    )

    async def _main() -> None:
        # The SDK creates background tasks during Client() initialization and also
        # caches a module-level loop reference for its receive loop. Instantiate the
        # client only after asyncio.run() has established the real runtime loop.
        ws_client_module.loop = asyncio.get_running_loop()
        logger.info(
            "lark.long_connection.starting",
            pid=os.getpid(),
            lock_file=str(_LOCK_FILE_PATH),
        )
        client = ws.Client(
            settings.lark_app_id,
            settings.lark_app_secret,
            log_level=LogLevel.INFO,
            event_handler=event_handler,
            auto_reconnect=False,
            domain=str(
                getattr(settings, "lark_domain", "https://open.feishu.cn")
                or "https://open.feishu.cn"
            ),
        )
        await _run_long_connection_client(client)

    try:
        asyncio.run(_main())
    finally:
        _clear_runtime_status_file()
        _release_single_instance_lock(lock_handle)


if __name__ == "__main__":
    main()
