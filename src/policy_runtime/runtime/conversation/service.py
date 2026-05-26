from __future__ import annotations

from collections import OrderedDict
from threading import Lock


_MAX_THREAD_FOCUS_ITEMS = 512
_THREAD_FOCUS_STORE: OrderedDict[str, dict] = OrderedDict()
_THREAD_FOCUS_LOCK = Lock()


def _normalize_thread_focus(payload: dict | None) -> dict:
    payload = payload or {}
    normalized: dict[str, object] = {}

    resolved_domain = str(payload.get("resolved_domain") or "").strip()
    if resolved_domain:
        normalized["resolved_domain"] = resolved_domain

    answer_mode = str(payload.get("answer_mode") or "").strip()
    if answer_mode and answer_mode != "none":
        normalized["answer_mode"] = answer_mode

    country_scope = [
        str(country).strip()
        for country in payload.get("country_scope", []) or []
        if str(country).strip()
    ]
    if country_scope:
        normalized["country_scope"] = country_scope

    focus_terms = [
        str(term).strip()
        for term in payload.get("focus_terms", []) or []
        if str(term).strip()
    ]
    if focus_terms:
        normalized["focus_terms"] = focus_terms

    time_scope = str(payload.get("time_scope") or "").strip()
    if time_scope and time_scope != "none":
        normalized["time_scope"] = time_scope

    policy_subtype = str(payload.get("policy_subtype") or "").strip()
    if policy_subtype:
        normalized["policy_subtype"] = policy_subtype

    focus_id = str(payload.get("focus_id") or "").strip()
    if focus_id:
        normalized["focus_id"] = focus_id

    candidate_event_ids = [
        str(event_id).strip()
        for event_id in payload.get("candidate_event_ids", []) or []
        if str(event_id).strip()
    ]
    if candidate_event_ids:
        normalized["candidate_event_ids"] = candidate_event_ids

    raw_candidate_position = payload.get("candidate_position")
    try:
        candidate_position = int(raw_candidate_position)
    except (TypeError, ValueError):
        candidate_position = None
    if candidate_position is not None and candidate_position >= 0:
        normalized["candidate_position"] = candidate_position

    return normalized


def remember_conversation_focus(thread_id: str | None, payload: dict | None) -> None:
    normalized_thread_id = str(thread_id or "").strip()
    if not normalized_thread_id:
        return
    normalized_payload = _normalize_thread_focus(payload)
    if not normalized_payload:
        return
    with _THREAD_FOCUS_LOCK:
        _THREAD_FOCUS_STORE[normalized_thread_id] = normalized_payload
        _THREAD_FOCUS_STORE.move_to_end(normalized_thread_id)
        while len(_THREAD_FOCUS_STORE) > _MAX_THREAD_FOCUS_ITEMS:
            _THREAD_FOCUS_STORE.popitem(last=False)


def get_conversation_focus(thread_id: str | None) -> dict:
    normalized_thread_id = str(thread_id or "").strip()
    if not normalized_thread_id:
        return {}
    with _THREAD_FOCUS_LOCK:
        payload = _THREAD_FOCUS_STORE.get(normalized_thread_id, {})
        if payload:
            _THREAD_FOCUS_STORE.move_to_end(normalized_thread_id)
        return dict(payload)


def clear_conversation_focus_store() -> None:
    with _THREAD_FOCUS_LOCK:
        _THREAD_FOCUS_STORE.clear()


def resolve_conversation_state(metadata: dict | None) -> dict:
    metadata = metadata or {}
    reply_to_id = str(metadata.get("reply_to_id") or "").strip()
    thread_id = str(metadata.get("thread_id") or "").strip()
    chat_focus_id = str(metadata.get("chat_focus_id") or "").strip()
    reply_focus = get_conversation_focus(reply_to_id) if reply_to_id else {}
    chat_focus = get_conversation_focus(chat_focus_id) if chat_focus_id else {}
    thread_focus = reply_focus or get_conversation_focus(thread_id) or chat_focus
    is_followup = bool(reply_to_id) or bool(thread_focus)
    try:
        ambiguity_score = float(metadata.get("ambiguity_score", 0.0) or 0.0)
    except (TypeError, ValueError):
        ambiguity_score = 0.0
    return {
        "is_followup": is_followup,
        "focus_id": (
            reply_focus.get("focus_id")
            or chat_focus.get("focus_id")
            or metadata.get("focus_id")
            if bool(reply_to_id)
            else None
        ),
        "ambiguity_score": ambiguity_score,
        "thread_focus": thread_focus,
        "context_used": bool(thread_focus),
    }
