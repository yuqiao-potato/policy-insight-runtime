from __future__ import annotations

from typing import Any, Callable

from policy_runtime.contracts.runtime import RuntimeResult
from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.infrastructure.lark.client import LarkClient
from policy_runtime.infrastructure.lark.ingress import (
    extract_parent_id,
    extract_conversation_thread_id,
    extract_chat_id,
    extract_message_fingerprint,
    extract_message_id,
    extract_message_type,
    extract_sender_type,
    extract_message_text,
    extract_root_id,
    is_message_eligible,
    is_message_event,
    is_message_stale,
    message_dedup_store,
)
from policy_runtime.infrastructure.logging import get_logger
from policy_runtime.runtime.conversation.service import (
    get_conversation_focus,
    remember_conversation_focus,
)
from policy_runtime.runtime.control_plane.service import run_query
from policy_runtime.runtime.notifications.receipt import (
    apply_lark_notification_receipt_action,
    build_lark_notification_receipt_action_response,
    is_lark_notification_receipt_action,
)
from policy_runtime.runtime.presentation.qa_card import build_qa_card_payload


logger = get_logger(__name__)


def process_lark_event_payload(
    payload: dict[str, Any],
    *,
    settings: RuntimeSettings | None = None,
    run_query_fn: Callable[..., RuntimeResult] | None = None,
    lark_client: LarkClient | Any | None = None,
    lark_client_factory: Callable[[], Any] | None = None,
    dedup_store: Any | None = None,
    apply_receipt_action_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    build_receipt_response_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    resolved_settings = settings or RuntimeSettings.from_env()
    resolved_run_query = run_query_fn or run_query
    resolved_dedup_store = dedup_store or message_dedup_store
    resolved_apply_receipt_action = apply_receipt_action_fn or apply_lark_notification_receipt_action
    resolved_build_receipt_response = (
        build_receipt_response_fn or build_lark_notification_receipt_action_response
    )

    if is_lark_notification_receipt_action(payload):
        outcome = resolved_apply_receipt_action(payload)
        return resolved_build_receipt_response(outcome)

    if not is_message_event(payload):
        return {"accepted": True, "ignored": True}

    if not resolved_settings.runtime_lark_reply_enabled:
        return {"accepted": True, "ignored": True, "reason": "lark_reply_disabled"}

    if is_message_stale(
        payload,
        max_age_seconds=resolved_settings.lark_message_max_age_seconds,
    ):
        logger.info(
            "lark.ingress.message_ignored",
            extra={
                "reason": "stale_message",
                "chat_id": extract_chat_id(payload),
                "message_id": extract_message_id(payload),
            },
        )
        return {"accepted": True, "ignored": True, "reason": "stale_message"}

    message_eligible = is_message_eligible(
        payload,
        bot_open_id=resolved_settings.lark_bot_open_id.strip(),
        bot_user_id=resolved_settings.lark_bot_user_id.strip(),
    )
    if not message_eligible:
        logger.info(
            "lark.ingress.message_ignored",
            extra={
                "reason": "message_not_eligible",
                "chat_id": extract_chat_id(payload),
                "message_id": extract_message_id(payload),
                "message_type": extract_message_type(payload),
                "sender_type": extract_sender_type(payload),
                "bot_open_id_configured": bool(resolved_settings.lark_bot_open_id.strip()),
                "bot_user_id_configured": bool(resolved_settings.lark_bot_user_id.strip()),
            },
        )
        return {"accepted": True, "ignored": True}

    sender_type = str(extract_sender_type(payload) or "").strip().lower()
    if sender_type == "app":
        return {"accepted": True, "ignored": True}

    message_type = str(extract_message_type(payload) or "").strip().lower()
    if message_type not in {"", "text"}:
        return {"accepted": True, "ignored": True}

    message_id = extract_message_id(payload)
    if (
        message_id is not None
        and resolved_settings.lark_message_dedup_ttl_seconds > 0
        and resolved_dedup_store.claim(
            message_id,
            ttl_seconds=resolved_settings.lark_message_dedup_ttl_seconds,
        )
    ):
        return {"accepted": True, "duplicate": True}

    query = extract_message_text(payload)
    if query is None:
        return {"accepted": True, "ignored": True}

    message_fingerprint = extract_message_fingerprint(payload, query)
    if (
        message_fingerprint is not None
        and resolved_settings.lark_message_dedup_ttl_seconds > 0
        and resolved_dedup_store.claim(
            message_fingerprint,
            ttl_seconds=resolved_settings.lark_message_dedup_ttl_seconds,
        )
    ):
        return {"accepted": True, "duplicate": True}

    message = payload.get("event", {}).get("message", {})
    chat_type = message.get("chat_type")
    channel_type = "private" if chat_type in ("p2p", "private") else "group"
    if channel_type == "group" and not resolved_settings.runtime_lark_group_reply_enabled:
        return {"accepted": True, "ignored": True, "reason": "lark_group_reply_disabled"}
    if channel_type == "private" and not resolved_settings.runtime_lark_private_reply_enabled:
        return {"accepted": True, "ignored": True, "reason": "lark_private_reply_disabled"}

    conversation_thread_id = extract_conversation_thread_id(payload)
    reply_to_id = extract_parent_id(payload) or extract_root_id(payload)
    stable_thread_id = conversation_thread_id
    if reply_to_id:
        explicit_thread_id = str(message.get("thread_id") or "").strip()
        if explicit_thread_id:
            stable_thread_id = explicit_thread_id
        elif channel_type == "private":
            stable_thread_id = extract_chat_id(payload) or conversation_thread_id
        else:
            stable_thread_id = reply_to_id

    try:
        run_query_kwargs = {
            "thread_id": stable_thread_id,
            "channel_type": channel_type,
        }
        chat_focus_id = _chat_focus_id(extract_chat_id(payload))
        if chat_focus_id:
            run_query_kwargs["chat_focus_id"] = chat_focus_id
        if reply_to_id:
            run_query_kwargs["reply_to_id"] = reply_to_id
        result = _run_query_with_optional_context(
            resolved_run_query,
            query,
            run_query_kwargs,
        )
        result = _attach_lark_trace_to_result(
            result,
            message_id=message_id,
            channel_type=channel_type,
            settings=resolved_settings,
        )
        chat_id = extract_chat_id(payload)
        if chat_id is not None:
            resolved_client = lark_client
            if resolved_client is None:
                if lark_client_factory is not None:
                    resolved_client = lark_client_factory()
                else:
                    resolved_client = LarkClient(settings=resolved_settings)
            response = _send_runtime_result(
                client=resolved_client,
                chat_id=chat_id,
                result=result,
                settings=resolved_settings,
            )
            _remember_reply_message_focus(
                conversation_thread_id=stable_thread_id,
                chat_focus_id=_chat_focus_id(chat_id),
                response=response,
            )
    except Exception:
        if message_id is not None and resolved_settings.lark_message_dedup_ttl_seconds > 0:
            resolved_dedup_store.release(message_id)
        if (
            message_fingerprint is not None
            and resolved_settings.lark_message_dedup_ttl_seconds > 0
        ):
            resolved_dedup_store.release(message_fingerprint)
        raise

    return {"accepted": True}


def _attach_lark_trace_to_result(
    result: RuntimeResult,
    *,
    message_id: str | None,
    channel_type: str,
    settings: RuntimeSettings,
) -> RuntimeResult:
    normalized_message_id = str(message_id or "").strip()
    if not normalized_message_id:
        return result
    trace = dict(result.trace or {})
    trace.setdefault("trace_id", normalized_message_id)
    trace["message_id"] = normalized_message_id
    updated = result.model_copy(update={"trace": trace})
    if updated.card_payload is not None and settings.runtime_test_mode:
        try:
            return updated.model_copy(
                update={
                    "card_payload": build_qa_card_payload(
                        updated,
                        channel_type=channel_type,
                        settings=settings,
                    )
                }
            )
        except Exception:
            return updated
    return updated


def _dispatch_receipt_target(settings: RuntimeSettings) -> tuple[str | None, str]:
    target_id = str(settings.daily_briefing_dispatch_receipt_target_id or "").strip()
    target_type = str(settings.daily_briefing_dispatch_receipt_target_type or "").strip()
    if not target_id:
        return None, "open_id"
    if target_type not in {"chat_id", "open_id", "user_id"}:
        target_type = "open_id"
    return target_id, target_type


def _run_query_with_optional_context(
    run_query_fn: Callable[..., RuntimeResult],
    query: str,
    kwargs: dict[str, Any],
) -> RuntimeResult:
    remaining_kwargs = dict(kwargs)
    while True:
        try:
            return run_query_fn(query, **remaining_kwargs)
        except TypeError as exc:
            message = str(exc)
            removed = False
            for optional_key in ("reply_to_id", "chat_focus_id"):
                if optional_key in remaining_kwargs and optional_key in message:
                    remaining_kwargs.pop(optional_key, None)
                    removed = True
                    break
            if not removed:
                raise


def _should_redirect_dispatch_receipt(result: RuntimeResult) -> bool:
    trace = result.trace or {}
    presentation_mode = str(trace.get("presentation_mode") or "").strip().lower()
    dispatch_status = str(trace.get("dispatch_status") or "").strip().lower()
    return presentation_mode == "dispatch" and dispatch_status in {"sent", "failed"}


def _send_runtime_result(
    *,
    client: LarkClient,
    chat_id: str,
    result: RuntimeResult,
    settings: RuntimeSettings,
) -> dict[str, Any]:
    receive_id = chat_id
    receive_id_type = "chat_id"
    if _should_redirect_dispatch_receipt(result):
        target_id, target_type = _dispatch_receipt_target(settings)
        if target_id is not None:
            receive_id = target_id
            receive_id_type = target_type

    if result.card_payload is not None:
        return client.send_card(
            receive_id,
            result.card_payload,
            receive_id_type=receive_id_type,
        )
    return client.send_text(
        receive_id,
        result.answer,
        receive_id_type=receive_id_type,
    )


def _remember_reply_message_focus(
    *,
    conversation_thread_id: str | None,
    chat_focus_id: str | None = None,
    response: dict[str, Any] | None,
) -> None:
    normalized_thread_id = str(conversation_thread_id or "").strip()
    if not normalized_thread_id:
        return
    reply_message_id = str((response or {}).get("message_id") or "").strip()
    if not reply_message_id:
        return
    focus_payload = get_conversation_focus(normalized_thread_id)
    if not focus_payload:
        return
    remember_conversation_focus(reply_message_id, focus_payload)
    remember_conversation_focus(chat_focus_id, focus_payload)


def _chat_focus_id(chat_id: str | None) -> str | None:
    normalized_chat_id = str(chat_id or "").strip()
    if not normalized_chat_id:
        return None
    return f"chat:{normalized_chat_id}"
