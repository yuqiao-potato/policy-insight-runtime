from __future__ import annotations

import asyncio
import fcntl
import json
import os
import socket
import tempfile
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
from lark_oapi.ws.exception import ClientException

from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.infrastructure.lark.ingress import extract_chat_id, extract_message_id
from policy_runtime.infrastructure.lark.ingress_service import process_lark_event_payload
from policy_runtime.infrastructure.logging import get_logger


logger = get_logger(__name__)
_PUBLIC_DNS_RESOLVER_URL = "https://dns.google/resolve"
_LOCK_FILE_PATH = Path(tempfile.gettempdir()) / "policy_insight_runtime_lark_long.lock"
_FEISHU_OPEN_DOMAIN = "https://open.feishu.cn"
_LARKSUITE_OPEN_DOMAIN = "https://open.larksuite.com"
_MESSAGE_PROCESSING_EXECUTOR = ThreadPoolExecutor(
    max_workers=4,
    thread_name_prefix="policy-runtime-lark-message",
)


def _runtime_domain(settings: RuntimeSettings) -> str:
    return str(settings.lark_domain or "").strip() or _FEISHU_OPEN_DOMAIN


def _looks_like_incorrect_domain_error(exc: Exception) -> bool:
    if not isinstance(exc, ClientException):
        return False
    message = str(exc).casefold()
    return getattr(exc, "code", None) == 1000040351 or "incorrect domain name" in message


def _fallback_client_domain(client: Any) -> bool:
    current_domain = str(getattr(client, "_domain", "") or "").strip()
    if current_domain != _LARKSUITE_OPEN_DOMAIN:
        return False
    client._domain = _FEISHU_OPEN_DOMAIN
    return True


def diagnostic_long_connection_status(
    settings: RuntimeSettings | None = None,
) -> dict[str, object]:
    resolved_settings = settings or RuntimeSettings.from_env()
    configured = bool(
        resolved_settings.lark_app_id.strip()
        and resolved_settings.lark_app_secret.strip()
        and resolved_settings.lark_verification_token.strip()
    )
    return {
        "enabled": True,
        "configured": configured,
        "domain": _runtime_domain(resolved_settings),
        "lock_path": str(_LOCK_FILE_PATH),
    }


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


def _event_to_payload(data: Any) -> dict[str, object]:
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


def _card_action_to_payload(data: Any) -> dict[str, object]:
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


def _handle_message(data: Any, *, settings: RuntimeSettings | None = None) -> dict[str, Any]:
    payload = _event_to_payload(data)
    started_at = time.perf_counter()
    message_id = extract_message_id(payload)
    chat_id = extract_chat_id(payload)
    logger.info(
        "lark.long_connection.message_received pid=%s message_id=%s chat_id=%s",
        os.getpid(),
        message_id,
        chat_id,
        extra={
            "pid": os.getpid(),
            "message_id": message_id,
            "chat_id": chat_id,
            "payload": json.dumps(payload, ensure_ascii=False),
        },
    )
    resolved_settings = settings or RuntimeSettings.from_env()
    latency_ms = int((time.perf_counter() - started_at) * 1000)
    logger.info(
        "lark.long_connection.message_queued pid=%s message_id=%s chat_id=%s latency_ms=%s",
        os.getpid(),
        message_id,
        chat_id,
        latency_ms,
        extra={
            "pid": os.getpid(),
            "message_id": message_id,
            "chat_id": chat_id,
            "latency_ms": latency_ms,
        },
    )
    future = _MESSAGE_PROCESSING_EXECUTOR.submit(
        process_lark_event_payload,
        payload,
        settings=resolved_settings,
    )
    future.add_done_callback(
        lambda completed: _log_message_processing_result(
            completed,
            message_id=message_id,
            chat_id=chat_id,
            started_at=started_at,
        )
    )
    return {"accepted": True}


def _log_message_processing_result(
    future: Future[dict[str, Any]],
    *,
    message_id: str | None,
    chat_id: str | None,
    started_at: float,
) -> None:
    latency_ms = int((time.perf_counter() - started_at) * 1000)
    try:
        outcome = future.result()
    except Exception as exc:
        logger.exception(
            "lark.long_connection.message_failed pid=%s message_id=%s chat_id=%s latency_ms=%s error=%s",
            os.getpid(),
            message_id,
            chat_id,
            latency_ms,
            exc,
            extra={
                "pid": os.getpid(),
                "message_id": message_id,
                "chat_id": chat_id,
                "error": str(exc),
                "latency_ms": latency_ms,
            },
        )
        return

    logger.info(
        (
            "lark.long_connection.message_completed pid=%s message_id=%s chat_id=%s "
            "accepted=%s duplicate=%s ignored=%s latency_ms=%s"
        ),
        os.getpid(),
        message_id,
        chat_id,
        bool(outcome.get("accepted", False)),
        bool(outcome.get("duplicate", False)),
        bool(outcome.get("ignored", False)),
        latency_ms,
        extra={
            "pid": os.getpid(),
            "message_id": message_id,
            "chat_id": chat_id,
            "accepted": bool(outcome.get("accepted", False)),
            "duplicate": bool(outcome.get("duplicate", False)),
            "ignored": bool(outcome.get("ignored", False)),
            "latency_ms": latency_ms,
        },
    )


def _handle_card_action(data: Any, *, settings: RuntimeSettings | None = None) -> dict[str, Any]:
    payload = _card_action_to_payload(data)
    return process_lark_event_payload(payload, settings=settings or RuntimeSettings.from_env())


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
    from lark_oapi.ws import client as ws_client_module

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


async def _connect_client(client: Any) -> dict[str, object]:
    try:
        conn_url = client._get_conn_url()
    except Exception as exc:
        if not _looks_like_incorrect_domain_error(exc) or not _fallback_client_domain(client):
            raise
        logger.warning(
            "lark.long_connection.domain_fallback",
            extra={
                "from_domain": _LARKSUITE_OPEN_DOMAIN,
                "to_domain": _FEISHU_OPEN_DOMAIN,
                "error_type": type(exc).__name__,
                "error_message": str(exc) or None,
            },
        )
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
            extra={
                "host": host,
                "local_ips": local_ips,
                "public_ips": public_ips,
                "direct_error_type": type(exc).__name__,
                "direct_error_message": str(exc) or None,
            },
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
                    extra={
                        "host": host,
                        "target_ip": candidate_ip,
                        "error_type": type(override_exc).__name__,
                        "error_message": str(override_exc) or None,
                    },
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


async def _run_long_connection_client(client: Any) -> None:
    try:
        from lark_oapi.ws import client as ws_client_module
    except ModuleNotFoundError:
        ws_client_module = None
    if ws_client_module is not None:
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
                extra={
                    "attempt": attempt,
                    "conn_id": getattr(client, "_conn_id", None),
                    "service_id": getattr(client, "_service_id", None),
                    "host": connection.get("host"),
                    "resolution_mode": connection.get("resolution_mode"),
                    "target_ip": connection.get("target_ip"),
                    "local_ips": connection.get("local_ips"),
                },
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
                extra={
                    "attempt": attempt,
                    "error_type": type(exc).__name__,
                    "error_message": str(exc) or None,
                    "retry_in_seconds": delay_seconds,
                },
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


def run_lark_long_connection() -> int:
    settings = RuntimeSettings.from_env()
    if not settings.lark_app_id.strip() or not settings.lark_app_secret.strip():
        raise RuntimeError("PI_LARK_APP_ID and PI_LARK_APP_SECRET are required")

    try:
        import lark_oapi as lark
        from lark_oapi import LogLevel, ws
    except ModuleNotFoundError as exc:
        raise RuntimeError("lark-oapi dependency is required for lark-long") from exc

    lock_handle = _acquire_single_instance_lock()

    event_handler = (
        lark.EventDispatcherHandler.builder(
            settings.lark_encrypt_key.strip(),
            settings.lark_verification_token.strip(),
            LogLevel.INFO,
        )
        .register_p2_im_message_receive_v1(lambda data: _handle_message(data, settings=settings))
        .register_p2_card_action_trigger(lambda data: _handle_card_action(data, settings=settings))
        .build()
    )

    async def _main() -> None:
        from lark_oapi.ws import client as ws_client_module

        ws_client_module.loop = asyncio.get_running_loop()
        client = ws.Client(
            settings.lark_app_id,
            settings.lark_app_secret,
            log_level=LogLevel.INFO,
            event_handler=event_handler,
            auto_reconnect=False,
            domain=_runtime_domain(settings),
        )
        await _run_long_connection_client(client)

    try:
        asyncio.run(_main())
    finally:
        _release_single_instance_lock(lock_handle)

    return 0
