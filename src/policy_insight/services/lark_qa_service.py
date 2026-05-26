from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fastapi import HTTPException, status
from redis.exceptions import RedisError

from policy_insight.core.config import get_settings
from policy_insight.core.logging import get_logger
from policy_insight.db.session import SessionLocal
from policy_insight.domain.enums import CountryCode, EventState, ImpactRating, PolicyType
from policy_insight.integrations.lark import (
    LarkAPIError,
    LarkClient,
    decrypt_event_payload,
    verify_event_signature,
)
from policy_insight.integrations.llm import LLMClient
from policy_insight.integrations.redis import get_redis_client
from policy_insight.services.agent_service import run_agent_query
from policy_insight.services.approval_service import (
    is_lark_approval_card_action,
)
from policy_insight.services.qa_service import (
    QAAnswerResult,
    attach_lark_reply_context_to_latest_qa_trace,
    filter_displayable_latest_news_items,
    find_qa_trace_by_lark_reply,
    list_recent_qa_traces,
)
from policy_insight.services.relevance_service import country_alias_patterns

logger = get_logger(__name__)

_MENTION_TAG_RE = re.compile(r"<at\b[^>]*>.*?</at>", re.IGNORECASE | re.DOTALL)
_LARK_INLINE_MENTION_RE = re.compile(r"@_[A-Za-z0-9_]+")
_SPACE_RE = re.compile(r"\s+")
_ZERO_WIDTH_RE = re.compile(r"[\u200b\ufeff]")
_MAX_CARD_CITATIONS = 3
_MAX_BUSINESS_BRIEF_CONTEXT = 5
_CARD_SUMMARY_MIN_CHARS = 50
_CARD_SUMMARY_MAX_CHARS = 100
_LARK_MESSAGE_DEDUP_PREFIX = "policy_insight:lark:message:"
_COUNTRY_DISPLAY_NAMES: dict[CountryCode, str] = {
    CountryCode.NG: "尼日利亚",
    CountryCode.KE: "肯尼亚",
    CountryCode.TZ: "坦桑尼亚",
    CountryCode.UG: "乌干达",
}
_POLICY_TYPE_DISPLAY_NAMES: dict[PolicyType, str] = {
    PolicyType.LICENSE_CHANGE: "牌照变更",
    PolicyType.TAX_CHANGE: "税务调整",
    PolicyType.OPERATING_COMPLIANCE: "运营合规",
    PolicyType.ADVERTISING_RESTRICTION: "广告限制",
    PolicyType.CONSUMER_PROTECTION: "消费者保护",
    PolicyType.AML_COMPLIANCE: "反洗钱合规",
    PolicyType.MARKET_ACCESS_RESTRICTION: "市场准入",
    PolicyType.ENFORCEMENT_PENALTY: "执法处罚",
    PolicyType.OTHER: "其他",
}
_PENDING_REVIEW_STATES: set[EventState] = {
    EventState.PENDING_ANALYSIS,
    EventState.ANALYZING_T1,
    EventState.ANALYZING_T2,
    EventState.VALIDATING,
    EventState.NEEDS_REANALYSIS,
    EventState.VALIDATION_FAILED,
    EventState.ERROR,
}
_REFERENCE_MARKER_RE = re.compile(r"\s*\[[^\]]+\]")
_LATEST_NEWS_FOLLOWUP_RE = re.compile(
    r"(这条|这则|该条|该则|刚才|上面|上一条|上条|最新).{0,12}(新闻|动态|消息|update|news)|"
    r"(新闻|动态|消息).{0,12}(详细|介绍|展开|说一下|讲一下)",
    re.IGNORECASE,
)
_EXPLICIT_NEWS_LIST_RE = re.compile(
    r"(?:最近|最新|近|前)?\s*(?:的)?\s*(?P<count>\d{1,2})\s*条(?:新闻|动态|消息|博彩新闻|博彩动态|博彩消息)",
    re.IGNORECASE,
)
_EXPLICIT_NEWS_LIST_VERB_RE = re.compile(
    r"(?:列出|罗列|整理|汇总|清单|盘点).{0,12}(?:最近|最新|近)?(?:新闻|动态|消息|博彩新闻|博彩动态|博彩消息)",
    re.IGNORECASE,
)
_APPROVAL_DISABLED_TOAST = {
    "toast": {
        "type": "info",
        "content": "当前版本未启用审批流，当前只提供通知与签收确认。",
    }
}
_DEICTIC_FOLLOWUP_RE = re.compile(
    r"(这条|该条|这则|该则|上条|上一条|刚才|这篇|该篇).{0,18}"
    r"(新闻|动态|消息|原文|来源|出处|依据|证据|详细|展开|介绍|说一下|讲一下|是什么)",
    re.IGNORECASE,
)
_GAMING_TOPIC_RE = re.compile(
    r"博彩|赌博|gaming|betting|gambling|lottery|casino",
    re.IGNORECASE,
)


@dataclass(slots=True)
class LarkEventEnvelope:
    payload: dict[str, Any]
    is_url_verification: bool = False
    challenge: str | None = None


@dataclass(slots=True)
class LarkQuestionMessage:
    event_id: str | None
    message_id: str | None
    root_id: str | None
    parent_id: str | None
    thread_id: str | None
    chat_id: str
    chat_type: str | None
    message_type: str | None
    sender_type: str | None
    sender_id: str | None
    mentions: list[dict[str, str]]
    question: str
    countries: list[CountryCode]


def _load_callback_json(raw_body: bytes) -> dict[str, Any]:
    try:
        payload = json.loads(raw_body.decode("utf-8") or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Lark callback body must be valid JSON",
        ) from exc
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Lark callback body must be a JSON object",
        )
    return payload


def _extract_lark_verification_token(payload: dict[str, Any]) -> str | None:
    header = payload.get("header")
    if isinstance(header, dict) and header.get("token") is not None:
        return str(header.get("token"))
    if payload.get("token") is not None:
        return str(payload.get("token"))
    return None


def _is_lark_url_verification(payload: dict[str, Any]) -> bool:
    return str(payload.get("type") or "") == "url_verification" and isinstance(
        payload.get("challenge"), str
    )


def _verify_lark_callback_token(payload: dict[str, Any]) -> None:
    configured_token = getattr(get_settings(), "lark_verification_token", None)
    if not configured_token:
        return
    if _extract_lark_verification_token(payload) != configured_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Lark verification token",
        )


def parse_lark_event_envelope(*, raw_body: bytes, headers: dict[str, str]) -> LarkEventEnvelope:
    payload = _load_callback_json(raw_body)
    encrypt_key = getattr(get_settings(), "lark_encrypt_key", None)

    if isinstance(payload.get("encrypt"), str):
        if not encrypt_key:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Lark encrypt key is not configured",
            )
        try:
            payload = decrypt_event_payload(payload["encrypt"], encrypt_key=encrypt_key)
        except LarkAPIError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

    if _is_lark_url_verification(payload):
        _verify_lark_callback_token(payload)
        return LarkEventEnvelope(
            payload=payload,
            is_url_verification=True,
            challenge=str(payload["challenge"]),
        )

    if encrypt_key:
        timestamp = headers.get("x-lark-request-timestamp")
        nonce = headers.get("x-lark-request-nonce")
        signature = headers.get("x-lark-signature")
        if not timestamp or not nonce or not signature:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing Lark signature headers",
            )
        if not verify_event_signature(
            timestamp=timestamp,
            nonce=nonce,
            encrypt_key=encrypt_key,
            body=raw_body,
            signature=signature,
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid Lark callback signature",
            )

    _verify_lark_callback_token(payload)
    return LarkEventEnvelope(payload=payload)


def _extract_event_type(payload: dict[str, Any]) -> str:
    header = payload.get("header")
    if isinstance(header, dict) and header.get("event_type") is not None:
        return str(header.get("event_type"))
    event = payload.get("event")
    if isinstance(event, dict) and event.get("type") is not None:
        return str(event.get("type"))
    return str(payload.get("type") or "")


def _parse_message_content(content: object) -> dict[str, Any]:
    if isinstance(content, dict):
        return dict(content)
    if isinstance(content, str):
        try:
            payload = json.loads(content)
        except json.JSONDecodeError:
            return {"text": content}
        return payload if isinstance(payload, dict) else {"text": content}
    return {}


def _extract_sender_id(sender: dict[str, Any]) -> str | None:
    sender_id = sender.get("sender_id")
    if isinstance(sender_id, dict):
        for field in ("open_id", "user_id", "union_id"):
            value = sender_id.get(field)
            if value is not None:
                return str(value)
        return None
    if sender_id is None:
        return None
    return str(sender_id)


def _extract_message_mentions(value: object) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    mentions: list[dict[str, str]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        mention_id = item.get("id") if isinstance(item.get("id"), dict) else {}
        mentions.append(
            {
                "name": str(item.get("name") or "").strip(),
                "key": str(item.get("key") or "").strip(),
                "open_id": str(mention_id.get("open_id") or "").strip(),
                "user_id": str(mention_id.get("user_id") or "").strip(),
                "union_id": str(mention_id.get("union_id") or "").strip(),
            }
        )
    return mentions


def _is_private_chat(chat_type: str | None) -> bool:
    normalized = str(chat_type or "").strip().lower()
    return normalized in {"p2p", "private"}


def _is_group_chat(chat_type: str | None) -> bool:
    normalized = str(chat_type or "").strip().lower()
    return normalized in {"group", "chat", "topic_group"}


def _should_reply_to_lark_message(message: LarkQuestionMessage) -> tuple[bool, str | None]:
    if _is_private_chat(message.chat_type):
        return True, None
    if _is_group_chat(message.chat_type):
        if message.mentions:
            return True, None
        return False, "group_not_mentioned"
    return False, "unsupported_chat_type"


def _normalize_question(text: object) -> str:
    raw = _ZERO_WIDTH_RE.sub("", str(text or ""))
    without_rich_mentions = _MENTION_TAG_RE.sub(" ", raw)
    without_mentions = _LARK_INLINE_MENTION_RE.sub(" ", without_rich_mentions)
    return _SPACE_RE.sub(" ", without_mentions).strip()


def _extract_countries(question: str) -> list[CountryCode]:
    normalized = question.casefold()
    result: list[CountryCode] = []
    for country, aliases in country_alias_patterns().items():
        for alias in aliases:
            candidate = alias.casefold()
            if len(candidate) <= 3 and candidate.isascii() and candidate.isalpha():
                if re.search(rf"(?<![A-Za-z]){re.escape(candidate)}(?![A-Za-z])", normalized):
                    if country not in result:
                        result.append(country)
                    break
            elif candidate in normalized:
                if country not in result:
                    result.append(country)
                break
    return result


def _resolve_explicit_news_list_limit(question: str) -> int | None:
    normalized = _strip_reference_markers(question)
    match = _EXPLICIT_NEWS_LIST_RE.search(normalized)
    if match is not None:
        try:
            limit = int(match.group("count"))
        except (TypeError, ValueError):
            return None
        if limit >= 2:
            return min(limit, 10)
    if _EXPLICIT_NEWS_LIST_VERB_RE.search(normalized):
        return 10
    return None


def _resolve_lark_query(question: str, countries: list[CountryCode]) -> tuple[str, int, str]:
    normalized = _strip_reference_markers(question)
    list_limit = _resolve_explicit_news_list_limit(normalized)
    if list_limit is not None:
        return question, list_limit, "news_list"
    if len(countries) == 1 and _LATEST_NEWS_FOLLOWUP_RE.search(normalized):
        country_label = _country_display_name(countries[0])
        topic = "博彩" if not _GAMING_TOPIC_RE.search(normalized) else ""
        return f"{country_label}最近这条{topic}新闻，再详细介绍一下", 1, "briefing"
    return question, 3, "briefing"


def _is_deictic_followup_query(question: str) -> bool:
    normalized = _strip_reference_markers(question)
    return _DEICTIC_FOLLOWUP_RE.search(normalized) is not None


def _has_reply_binding_markers(message: LarkQuestionMessage) -> bool:
    return any(
        str(value or "").strip()
        for value in (message.parent_id, message.root_id, message.thread_id)
    )


def _followup_event_ids(
    session: Any,
    *,
    message: LarkQuestionMessage,
) -> list[str]:
    normalized = _strip_reference_markers(message.question)
    channel = "lark_private" if _is_private_chat(message.chat_type) else "lark_group"
    exact_reply_ids = {
        str(value).strip()
        for value in (message.parent_id, message.root_id, message.thread_id)
        if str(value or "").strip()
    }
    for reply_id in exact_reply_ids:
        try:
            trace = find_qa_trace_by_lark_reply(
                session,
                reply_message_id=reply_id,
                reply_chat_id=str(message.chat_id or ""),
                channel=channel,
            )
        except Exception:
            trace = None
        if trace is None:
            continue
        details = dict(getattr(trace, "details", {}) or {})
        event_ids = details.get("citation_event_ids")
        if not isinstance(event_ids, list) or not event_ids:
            continue
        normalized_event_ids = [str(value) for value in event_ids if str(value).strip()]
        followup_binding = (
            dict(details.get("followup_binding") or {})
            if isinstance(details.get("followup_binding"), dict)
            else {}
        )
        primary_event_id = str(followup_binding.get("primary_event_id") or "").strip()
        if primary_event_id and _is_deictic_followup_query(normalized):
            return [primary_event_id]
        if normalized_event_ids:
            return normalized_event_ids
    if not (_LATEST_NEWS_FOLLOWUP_RE.search(normalized) or _is_deictic_followup_query(normalized)):
        return []
    traces = list_recent_qa_traces(
        session,
        limit=10,
        channel=channel,
    )
    for trace in traces:
        details = dict(getattr(trace, "details", {}) or {})
        lark_context = dict(details.get("lark_context") or {})
        if str(lark_context.get("reply_chat_id") or "") != str(message.chat_id or ""):
            continue
        reply_message_id = str(lark_context.get("reply_message_id") or "").strip()
        if reply_message_id == "":
            continue
        event_ids = details.get("citation_event_ids")
        if not isinstance(event_ids, list) or not event_ids:
            continue
        normalized_event_ids = [str(value) for value in event_ids if str(value).strip()]
        if exact_reply_ids and reply_message_id in exact_reply_ids:
            followup_binding = (
                dict(details.get("followup_binding") or {})
                if isinstance(details.get("followup_binding"), dict)
                else {}
            )
            primary_event_id = str(followup_binding.get("primary_event_id") or "").strip()
            if primary_event_id and _is_deictic_followup_query(normalized):
                return [primary_event_id]
            return normalized_event_ids
    return []


def _resolve_conversation_context(
    session: Any,
    *,
    message: LarkQuestionMessage,
    locked_event_ids: list[str],
) -> dict[str, Any]:
    _ = session
    normalized = _strip_reference_markers(message.question)
    has_reply_binding = _has_reply_binding_markers(message)
    if locked_event_ids:
        return {
            "is_followup": True,
            "last_domain": "policy_event_qa",
            "focus_type": "event",
            "focus_id": str(locked_event_ids[0]),
            "country": message.countries[0].value if message.countries else None,
            "time_scope": "近30天",
            "ambiguity_score": 0.0,
            "has_reply_binding": has_reply_binding,
            "followup_style": "reply_bound" if has_reply_binding else "deictic",
        }
    if (
        _is_group_chat(message.chat_type)
        and not has_reply_binding
        and _is_deictic_followup_query(normalized)
    ):
        return {
            "is_followup": True,
            "last_domain": "policy_event_qa",
            "focus_type": None,
            "focus_id": None,
            "country": message.countries[0].value if message.countries else None,
            "time_scope": "近30天",
            "ambiguity_score": 0.9,
            "has_reply_binding": False,
            "followup_style": "deictic",
        }
    if has_reply_binding or _is_deictic_followup_query(normalized):
        return {
            "is_followup": True,
            "last_domain": "policy_event_qa",
            "focus_type": None,
            "focus_id": None,
            "country": message.countries[0].value if message.countries else None,
            "time_scope": "近30天",
            "ambiguity_score": 0.9,
            "has_reply_binding": has_reply_binding,
            "followup_style": "reply_bound" if has_reply_binding else "deictic",
        }
    return {
        "is_followup": False,
        "last_domain": None,
        "focus_type": None,
        "focus_id": None,
        "country": message.countries[0].value if message.countries else None,
        "time_scope": None,
        "ambiguity_score": 0.0,
        "has_reply_binding": False,
        "followup_style": "none",
    }


def extract_lark_question_message(payload: dict[str, Any]) -> LarkQuestionMessage | None:
    if _extract_event_type(payload) != "im.message.receive_v1":
        return None
    event = payload.get("event")
    if not isinstance(event, dict):
        return None
    message = event.get("message")
    if not isinstance(message, dict):
        return None
    chat_id = message.get("chat_id")
    if not isinstance(chat_id, str) or not chat_id.strip():
        return None

    sender = event.get("sender") if isinstance(event.get("sender"), dict) else {}
    sender_type = str(sender.get("sender_type") or "").strip() or None
    message_type = str(message.get("message_type") or "").strip() or None
    content = _parse_message_content(message.get("content"))
    text = content.get("text")
    if text is None and isinstance(message.get("content"), str):
        text = message.get("content")

    header = payload.get("header") if isinstance(payload.get("header"), dict) else {}
    question = _normalize_question(text)
    return LarkQuestionMessage(
        event_id=str(header.get("event_id")) if header.get("event_id") is not None else None,
        message_id=(
            str(message.get("message_id")) if message.get("message_id") is not None else None
        ),
        root_id=str(message.get("root_id")) if message.get("root_id") is not None else None,
        parent_id=(
            str(message.get("parent_id")) if message.get("parent_id") is not None else None
        ),
        thread_id=(
            str(message.get("thread_id")) if message.get("thread_id") is not None else None
        ),
        chat_id=chat_id,
        chat_type=str(message.get("chat_type")) if message.get("chat_type") is not None else None,
        message_type=message_type,
        sender_type=sender_type,
        sender_id=_extract_sender_id(sender),
        mentions=_extract_message_mentions(message.get("mentions")),
        question=question,
        countries=_extract_countries(question),
    )


def _format_country_badges(
    result: QAAnswerResult,
    requested_countries: list[CountryCode] | None = None,
) -> str:
    if requested_countries:
        explicit: list[str] = []
        for country in requested_countries:
            value = country.value if hasattr(country, "value") else str(country)
            if value and value not in explicit:
                explicit.append(value)
        if explicit:
            return " / ".join(explicit[:4])

    countries: list[str] = []
    for item in result.citations:
        for country in item.countries:
            value = country.value if hasattr(country, "value") else str(country)
            if value and value not in countries:
                countries.append(value)
    return " / ".join(countries[:4]) if countries else "未限定"


def _escape_markdown_text(value: str) -> str:
    return value.replace("\\", "\\\\")


def _format_citation_date(published_at: object) -> str:
    if not isinstance(published_at, datetime):
        return "时间不详"
    return published_at.date().isoformat()


def _strip_reference_markers(value: str | None) -> str:
    if not value:
        return ""
    return _SPACE_RE.sub(" ", _REFERENCE_MARKER_RE.sub("", value)).strip()


def _split_answer_segments(text: str) -> tuple[str | None, list[str], list[str]]:
    normalized = _SPACE_RE.sub(" ", text).strip()
    if not normalized:
        return None, [], []
    marker_pattern = re.compile(r"(^|[：:；;。.!?]\s*)(\d+[）)]|[一二三四五六七八九十]是)")
    markers = list(marker_pattern.finditer(normalized))
    if not markers:
        return normalized, [], []
    lead = normalized[: markers[0].start(2)].strip(" ：:；;") or None
    items: list[str] = []
    notes: list[str] = []
    note_pattern = re.compile(r"([。！？；;])\s*(如需|不过|但|此外|另外|同时|需要注意|综上)")
    for index, match in enumerate(markers):
        end_index = markers[index + 1].start(2) if index + 1 < len(markers) else len(normalized)
        chunk = normalized[match.start(2) : end_index].strip()
        if not chunk:
            continue
        note_match = note_pattern.search(chunk)
        if note_match:
            item_text = chunk[: note_match.start() + 1].strip()
            note_text = chunk[note_match.start() + 1 :].strip()
            if item_text:
                items.append(item_text)
            if note_text:
                notes.append(note_text)
            continue
        items.append(chunk.strip("；;"))
    return lead, items, notes


def _answer_sections(answer: str) -> tuple[str | None, list[str], list[str]]:
    text = _escape_markdown_text(answer).strip()
    if not text:
        return None, [], []
    return _split_answer_segments(text)


def _country_display_name(country: CountryCode | str) -> str:
    if isinstance(country, CountryCode):
        return _COUNTRY_DISPLAY_NAMES.get(country, country.value)
    normalized = str(country or "").strip().upper()
    for enum_value, label in _COUNTRY_DISPLAY_NAMES.items():
        if enum_value.value == normalized:
            return label
    return normalized or "未限定"


def _briefing_region(result: QAAnswerResult, requested_countries: list[CountryCode] | None) -> str:
    if requested_countries:
        values = requested_countries
    else:
        values: list[CountryCode] = []
        for item in result.citations:
            for country in item.countries:
                if country not in values:
                    values.append(country)
    if not values:
        return "未限定地区"
    return " / ".join(_country_display_name(country) for country in values[:4])


def _format_policy_type(policy_type: PolicyType | None) -> str:
    if policy_type is None:
        return "其他"
    return _POLICY_TYPE_DISPLAY_NAMES.get(
        policy_type, getattr(policy_type, "value", str(policy_type))
    )


def _format_impact_rating(impact_rating: ImpactRating | None) -> str:
    if impact_rating in {ImpactRating.CRITICAL, ImpactRating.HIGH}:
        return "高"
    if impact_rating == ImpactRating.MEDIUM:
        return "中"
    if impact_rating == ImpactRating.LOW:
        return "低"
    return "待定"


def _format_review_status(item: Any) -> str:
    current_state = getattr(item, "current_state", None)
    if getattr(item, "knowledge_conflict", False):
        return "待进一步确认"
    if current_state in _PENDING_REVIEW_STATES or current_state is None:
        return "待进一步确认"
    return "正常"


def _time_scope_text(result: QAAnswerResult) -> str:
    time_scope = getattr(result, "time_scope", None)
    if time_scope is None:
        return datetime.now().date().isoformat()
    label = str(getattr(time_scope, "label", None) or "").strip()
    basis = str(getattr(time_scope, "basis", None) or "").strip()
    expanded = bool(getattr(time_scope, "expanded", False))
    if not label:
        return datetime.now().date().isoformat()
    basis_text = "按来源发布时间"
    if basis and basis != "source_published_at":
        basis_text = basis
    if expanded:
        return f"{label}（结果不足时已扩展；{basis_text}）"
    return f"{label}（{basis_text}）"


def _format_briefing_topic(question: str, result: QAAnswerResult) -> str:
    lowered = question.lower()
    if "博彩" in question or "gaming" in lowered or "betting" in lowered or "gambling" in lowered:
        if "税" in question or "tax" in lowered:
            return "博彩税务"
        if "监管" in question or "合规" in question or "compliance" in lowered:
            return "博彩监管"
        if (
            "新闻" in question
            or "动态" in question
            or "最近" in question
            or "近期" in question
            or "update" in lowered
        ):
            return "博彩动态"
        return "博彩政策"
    if "税" in question or "tax" in lowered:
        return "税务"
    if "监管" in question or "合规" in question or "compliance" in lowered:
        return "监管"
    if "新闻" in question or "动态" in question or "update" in lowered:
        return "新闻动态"
    if result.citations:
        return _format_policy_type(result.citations[0].policy_type)
    return "政策"


def _table_cell(value: str) -> str:
    cleaned = _SPACE_RE.sub(" ", value.replace("|", "/")).strip()
    return cleaned or "-"


def _clean_display_title(value: str | None) -> str:
    raw = _strip_reference_markers(value)
    if not raw:
        return ""
    raw = re.sub(r"\bIssuing body:.*$", "", raw, flags=re.IGNORECASE).strip()
    raw = re.sub(r"\bPolicy type:.*$", "", raw, flags=re.IGNORECASE).strip()
    raw = re.sub(r"\bTier-1 impact:.*$", "", raw, flags=re.IGNORECASE).strip()
    raw = re.sub(r"\bKeywords include.*$", "", raw, flags=re.IGNORECASE).strip()
    raw = re.sub(r"\s+", " ", raw.replace("|", "/")).strip(" -–—:：.;,")
    raw = re.sub(r"\s+\d{1,2}\s+[A-Za-z]{3,9},?\s+\d{4}.*$", "", raw).strip()
    if not raw or _META_ANALYSIS_RE.search(raw) or _GENERIC_SUMMARY_RE.search(raw):
        return ""
    if _TITLE_NOISE_RE.search(raw):
        return ""
    if len(raw) > 100:
        return ""
    return raw


def _normalize_article_title(value: str | None) -> str:
    raw = _strip_reference_markers(value)
    if not raw:
        return ""
    raw = re.sub(r"\bIssuing body:.*$", "", raw, flags=re.IGNORECASE).strip()
    raw = re.sub(r"\bPolicy type:.*$", "", raw, flags=re.IGNORECASE).strip()
    raw = re.sub(r"\bTier-1 impact:.*$", "", raw, flags=re.IGNORECASE).strip()
    raw = re.sub(r"\bKeywords include.*$", "", raw, flags=re.IGNORECASE).strip()
    raw = re.sub(r"\s+", " ", raw.replace("|", "/")).strip(" -–—:：.;,")
    raw = re.sub(r"^(?:[A-Z]{2,10}\s*[/|:-]\s*)+", "", raw).strip()
    raw = re.sub(r"\s+\d{1,2}\s+[A-Za-z]{3,9},?\s+\d{4}.*$", "", raw).strip()
    if not raw or _META_ANALYSIS_RE.search(raw) or _GENERIC_SUMMARY_RE.search(raw):
        return ""
    if _TITLE_NOISE_RE.search(raw):
        return ""
    if len(raw) > 180:
        return ""
    return raw


def _translated_event_title(item: Any, question: str) -> str:
    article_citations = getattr(item, "article_citations", []) or []
    for citation in article_citations:
        raw_title = _normalize_article_title(getattr(citation, "title", None))
        if not raw_title:
            continue
        if _contains_cjk(raw_title):
            return raw_title.rstrip("。")
        translated = _translate_summary_to_zh(
            raw_title,
            question=question,
            policy_type=_format_policy_type(getattr(item, "policy_type", None)),
            issuing_body=_event_lead_agency(item),
        ).rstrip("。")
        if (
            translated
            and _contains_cjk(translated)
            and not _GENERIC_EVENT_TITLE_RE.match(translated.strip())
        ):
            return translated
        return raw_title
    return ""


def _summary_starts_with_title(summary: str, title: str) -> bool:
    normalized_summary = _SPACE_RE.sub(" ", summary.strip()).strip("。；;，,：:")
    normalized_title = _SPACE_RE.sub(" ", title.strip()).strip("。；;，,：:")
    if not normalized_summary or not normalized_title:
        return False
    return normalized_summary.startswith(normalized_title)


def _strip_title_prefix_from_summary(summary: str, title: str) -> str:
    if _summary_starts_with_title(summary, title):
        trimmed = summary[len(title) :].lstrip(" ：:，,。；;")
        return trimmed or summary
    if _contains_cjk(summary):
        first_sentence = re.split(r"(?<=[。！？；;])", summary, maxsplit=1)[0].strip()
        if first_sentence and len(first_sentence) >= 18:
            trimmed = summary[len(first_sentence) :].lstrip(" ：:，,。；;")
            if trimmed:
                return trimmed
        if len(summary) > 40:
            pivot = max(
                summary.find("。"), summary.find("；"), summary.find("!"), summary.find("?")
            )
            if pivot < 0:
                pivot = summary.find("，", 24)
            if pivot > 0 and pivot + 1 < len(summary):
                trimmed = summary[pivot + 1 :].lstrip(" ：:，,。；;")
                if trimmed:
                    return trimmed
    return summary


def _event_title(item: Any, question: str, index: int) -> str:
    summary_zh_title = _clean_display_title(getattr(item, "summary_zh", None))
    if summary_zh_title and _contains_cjk(summary_zh_title) and len(summary_zh_title) <= 40:
        return summary_zh_title

    translated_title = _translated_event_title(item, question)
    if translated_title:
        return translated_title

    if summary_zh_title and _contains_cjk(summary_zh_title):
        return summary_zh_title

    summary_en_title = _clean_display_title(getattr(item, "summary_en", None))
    if summary_en_title:
        return summary_en_title

    countries = getattr(item, "countries", []) or []
    country_label = _country_display_name(countries[0]) if countries else ""
    lowered = question.lower()
    if "博彩" in question or "gaming" in lowered or "betting" in lowered or "gambling" in lowered:
        topic_label = "博彩政策"
    elif "税" in question or "tax" in lowered:
        topic_label = "税务"
    elif "监管" in question or "合规" in question or "compliance" in lowered:
        topic_label = "监管"
    else:
        topic_label = "政策"
    title = f"{country_label} {topic_label}事件".strip()
    return title or f"事件 {index}"


def _event_lead_agency(item: Any) -> str:
    issuing_body = _strip_reference_markers(getattr(item, "issuing_body", None))
    if issuing_body:
        return issuing_body
    article_citations = getattr(item, "article_citations", []) or []
    if article_citations and getattr(article_citations[0], "source_name", None):
        return _strip_reference_markers(article_citations[0].source_name)
    return "待补充"


def _event_keywords(item: Any, question: str) -> str:
    keywords: list[str] = []
    lowered = question.lower()
    if "博彩" in question or "gaming" in lowered or "betting" in lowered or "gambling" in lowered:
        keywords.append("博彩")
    for country in getattr(item, "countries", []) or []:
        label = _country_display_name(country)
        if label not in keywords:
            keywords.append(label)
    type_label = _format_policy_type(getattr(item, "policy_type", None))
    if type_label != "其他" and type_label not in keywords:
        keywords.append(type_label)
    agency = _event_lead_agency(item)
    if agency != "待补充" and agency not in keywords:
        keywords.append(agency)
    return "、".join(keywords[:4]) if keywords else "待补充"


def _event_summary(
    item: Any,
    index: int,
    answer_items: list[str],
    lead: str | None,
    full_answer: str,
) -> str:
    article_citations = getattr(item, "article_citations", []) or []
    article_snippets = [getattr(citation, "snippet", None) for citation in article_citations]
    preferred_candidates: list[str | None] = []
    if index - 1 < len(answer_items):
        preferred_candidates.append(answer_items[index - 1])
    preferred_candidates.extend(
        [
            getattr(item, "summary_zh", None),
            getattr(item, "summary_en", None),
            *article_snippets,
        ]
    )
    if index == 1 and lead:
        preferred_candidates.append(lead)
    preferred_candidates.append(full_answer)

    strict = _first_nonempty_display_text(preferred_candidates, allow_generic=False)
    if strict:
        return strict
    relaxed = _first_nonempty_display_text(preferred_candidates, allow_generic=True)
    if relaxed:
        return relaxed
    return "暂无结构化摘要。"


def _reference_lines(item: Any) -> list[str]:
    lines: list[str] = []
    seen_urls: set[str] = set()
    article_citations = getattr(item, "article_citations", []) or []
    line_index = 1
    for citation in article_citations:
        url = str(getattr(citation, "url", None) or "").strip()
        dedup_key = url or _strip_reference_markers(getattr(citation, "title", None))
        if dedup_key and dedup_key in seen_urls:
            continue
        if dedup_key:
            seen_urls.add(dedup_key)
        if url:
            lines.append(f"{line_index}. [查看原文]({url})")
        else:
            title = (
                _strip_reference_markers(getattr(citation, "title", None)) or f"来源 {line_index}"
            )
            date_text = _format_citation_date(getattr(citation, "published_at", None))
            lines.append(f"{line_index}. {title}（{date_text}）")
        line_index += 1
    return lines or ["1. 暂无来源（时间不详）"]


_SUMMARY_RETRIEVAL_NOISE_RE = re.compile(
    r"^(?:按|近|过去|本周|本月|今年|截至|自).{0,40}(?:看|内|以来|可确认|检索到|主要有)",
    re.IGNORECASE,
)
_SUMMARY_BOILERPLATE_RE = re.compile(
    r"^(?:根据现有材料|根据所给证据|"
    r"围绕[^。；;：:]{0,40}|综合[^。；;：:]{0,40}|按[^。；;：:]{0,40})[，,：: ]*"
)
_LEADING_LIST_MARKER_RE = re.compile(
    r"^(?:(?:\d+|[一二三四五六七八九十])[）\)\.、:]|"
    r"(?:一是|二是|三是|四是|首先|其次|另外|此外|同时))[ ]*"
)
_META_ANALYSIS_RE = re.compile(
    r"综合\s*\d+\s*个来源判断|此事件属于|主要发布/牵头机构为|Tier-1\s*影响评级|"
    r"关键词包括|Issuing body:|Policy type:|Tier-1 impact:|Keywords include"
)
_GENERIC_SUMMARY_RE = re.compile(r"^(根据现有材料|根据所给证据|围绕.+检索到)")
_HAS_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_TITLE_NOISE_RE = re.compile(
    r"\b(?:hereby announces|data availed|show that|shows that|reported that|"
    r"announced that|collected)\b",
    re.IGNORECASE,
)
_GENERIC_EVENT_TITLE_RE = re.compile(
    r"^(?:暂无|相关|该|此)?(?:具体)?(?:博彩|赌博|监管|政策|合规|行业)?"
    r"(?:新闻|动态|消息|事件|政策变化|监管政策变化|博彩监管政策变化)(?:内容)?$"
)
_ENGLISH_HEADLINE_PREFIX_RE = re.compile(
    r"^[A-Z][A-Za-z\s&,-]{6,}(?:\d{1,2}\s+[A-Za-z]{3,9},?\s+\d{4}|\d{2,4}/\d{2,4}).*?\b(?:show|shows|data|report|reported|reports|said|says|announced|announces)\b",
    re.IGNORECASE,
)


def _truncate_display_text(value: str, *, max_length: int = 34) -> str:
    text = _SPACE_RE.sub(" ", str(value or "")).strip()
    if len(text) <= max_length:
        return text
    return text[: max_length - 1].rstrip() + "…"


def _trim_text_at_boundary(value: str, *, max_length: int) -> str:
    text = _SPACE_RE.sub(" ", str(value or "")).strip()
    if len(text) <= max_length:
        return text
    sentence_cut = max(text.rfind(mark, 0, max_length) for mark in ("。", "！", "？", "；"))
    if sentence_cut >= max_length // 2:
        return text[: sentence_cut + 1].strip()
    comma_cut = max(text.rfind(mark, 0, max_length) for mark in ("，", ","))
    if comma_cut >= max_length // 2:
        return text[:comma_cut].rstrip("，,") + "。"
    return text[: max_length - 1].rstrip(" ，,；;。") + "…"


def _build_briefing_summary(
    *,
    question: str,
    result: QAAnswerResult,
    events: list[Any],
    lead: str | None,
) -> str:
    for candidate in (lead, result.answer):
        cleaned = _clean_display_text(candidate)
        if not cleaned:
            continue
        if _SUMMARY_RETRIEVAL_NOISE_RE.search(cleaned):
            continue
        if not _contains_cjk(cleaned):
            cleaned = _translate_summary_to_zh(
                cleaned,
                question=question,
                policy_type="博彩动态",
                issuing_body="相关监管机构",
            )
        if cleaned:
            return cleaned.rstrip("。") + "。"

    event_summaries: list[str] = []
    for _index, item in enumerate(events[:2], start=1):
        summary = _clean_display_text(getattr(item, "summary_zh", None))
        if not summary:
            summary = _clean_display_text(getattr(item, "summary_en", None))
        if summary and not _contains_cjk(summary):
            summary = _translate_summary_to_zh(
                summary,
                question=question,
                policy_type=_format_policy_type(getattr(item, "policy_type", None)),
                issuing_body=_event_lead_agency(item),
            )
        if summary:
            event_summaries.append(summary.rstrip("。"))
    if event_summaries:
        return "；".join(event_summaries) + "。"
    return "暂无摘要。"


def _contains_cjk(value: str | None) -> bool:
    return bool(value and _HAS_CJK_RE.search(value))


def _translate_summary_to_zh(
    text: str,
    *,
    question: str,
    policy_type: str,
    issuing_body: str,
) -> str:
    normalized = _strip_reference_markers(text).strip()
    if not normalized or _contains_cjk(normalized):
        return normalized
    try:
        payload = {
            "question": question,
            "text": normalized[:500],
            "policy_type": policy_type,
            "issuing_body": issuing_body,
            "language": "zh-CN",
        }
        response = LLMClient().summarize_event_text_zh(payload)
        summary = _clean_display_text(str(response.get("summary_zh") or ""))
        return summary or normalized
    except Exception as exc:  # pragma: no cover
        logger.warning("lark.qa.summary_translate_failed", error=str(exc))
        return normalized


def _first_nonempty_display_text(candidates: list[str | None], *, allow_generic: bool) -> str:
    for candidate in candidates:
        cleaned = _clean_display_text(candidate)
        if not cleaned:
            continue
        if not allow_generic and _GENERIC_SUMMARY_RE.search(cleaned):
            continue
        return cleaned
    return ""


def _clean_display_text(value: str | None) -> str:
    raw = _strip_reference_markers(value)
    if not raw:
        return ""
    raw = re.sub(r"\bIssuing body:.*$", "", raw, flags=re.IGNORECASE).strip()
    raw = re.sub(r"\bPolicy type:.*$", "", raw, flags=re.IGNORECASE).strip()
    raw = re.sub(r"\bTier-1 impact:.*$", "", raw, flags=re.IGNORECASE).strip()
    raw = re.sub(r"\bKeywords include.*$", "", raw, flags=re.IGNORECASE).strip()
    raw = re.sub(r"^[A-Z][A-Za-z\s&,-]{6,}\d{1,2}\s+[A-Za-z]{3,9},?\s+\d{4}\s+", "", raw).strip()
    segments = re.split(r"(?<=[；;。.!?])", raw)
    kept: list[str] = []
    for segment in segments:
        normalized = segment.strip()
        if not normalized:
            continue
        if _META_ANALYSIS_RE.search(normalized):
            continue
        if _ENGLISH_HEADLINE_PREFIX_RE.search(normalized):
            continue
        kept.append(normalized)
    cleaned = " ".join(part.strip("；;。 ") for part in kept if part.strip("；;。 ")).strip()
    if cleaned:
        return cleaned + ("。" if not cleaned.endswith(("。", "！", "？")) else "")
    return ""


def _strip_summary_boilerplate(value: str) -> str:
    text = _SPACE_RE.sub(" ", str(value or "")).strip()
    if not text:
        return ""
    text = _SUMMARY_BOILERPLATE_RE.sub("", text).strip()
    text = re.sub(
        r"^[^。；;：:]{0,40}(?:主要有两点|主要有三点|主要有|检索到\s*\d+\s*个相关事件)[：:，, ]*",
        "",
        text,
    ).strip()
    return text


def _strip_leading_list_marker(value: str) -> str:
    text = str(value or "").strip()
    previous = None
    while text and text != previous:
        previous = text
        text = _LEADING_LIST_MARKER_RE.sub("", text).lstrip(" ：:，,；;-")
    return text.strip()


def _summary_fingerprint(value: str) -> str:
    return re.sub(r"[\W_]+", "", str(value or "")).lower()


def _normalize_card_summary(value: str, *, title: str) -> str:
    text = _clean_display_text(value)
    if not text:
        return ""
    text = _strip_title_prefix_from_summary(text, title)
    text = _strip_summary_boilerplate(text)
    text = _strip_leading_list_marker(text)
    text = _SPACE_RE.sub(" ", text).strip()
    if not text:
        return ""
    if not text.endswith(("。", "！", "？")):
        text = text.rstrip("；;，,") + "。"
    return text


def _build_event_card_summary(
    *,
    item: Any,
    index: int,
    title: str,
    question: str,
    answer_items: list[str],
    lead: str | None,
    full_answer: str,
) -> str:
    article_citations = getattr(item, "article_citations", []) or []
    candidates: list[str | None] = []
    if index - 1 < len(answer_items):
        candidates.append(answer_items[index - 1])
    candidates.extend(
        [
            getattr(item, "summary_zh", None),
            getattr(item, "summary_en", None),
            *[getattr(citation, "snippet", None) for citation in article_citations],
            lead,
            full_answer,
        ]
    )

    fragments: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        cleaned = _clean_display_text(candidate)
        if not cleaned:
            continue
        if not _contains_cjk(cleaned):
            cleaned = _translate_summary_to_zh(
                cleaned,
                question=question,
                policy_type=_format_policy_type(getattr(item, "policy_type", None)),
                issuing_body=_event_lead_agency(item),
            )
        cleaned = _normalize_card_summary(cleaned, title=title)
        fingerprint = _summary_fingerprint(cleaned)
        if not cleaned or not fingerprint or fingerprint in seen:
            continue
        fragments.append(cleaned.rstrip("。；;"))
        seen.add(fingerprint)
        combined = "；".join(fragments).strip()
        if len(combined) >= _CARD_SUMMARY_MIN_CHARS:
            return _trim_text_at_boundary(combined + "。", max_length=_CARD_SUMMARY_MAX_CHARS)

    if fragments:
        return _trim_text_at_boundary(
            "；".join(fragments) + "。", max_length=_CARD_SUMMARY_MAX_CHARS
        )
    return "暂无结构化摘要。"


def _escape_markdown_link_text(value: str) -> str:
    return str(value or "").replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def _primary_reference_line(item: Any) -> str:
    article_citations = getattr(item, "article_citations", []) or []
    for citation in article_citations:
        title = _normalize_article_title(getattr(citation, "title", None))
        url = str(getattr(citation, "url", None) or "").strip()
        date_text = _format_citation_date(getattr(citation, "published_at", None))
        if title and url:
            return f"原文：[{_escape_markdown_link_text(title)}]({url})｜发布时间：{date_text}"
        if url:
            return f"原文：[查看原文]({url})｜发布时间：{date_text}"
        if title:
            return f"原文：{title}｜发布时间：{date_text}"
    return "原文：暂无来源"


def _event_country_labels(item: Any) -> tuple[str, ...]:
    labels: list[str] = []
    for country in getattr(item, "countries", []) or []:
        label = _country_display_name(country)
        if label and label not in labels:
            labels.append(label)
    return tuple(labels)


def _requested_country_labels(countries: list[CountryCode] | None) -> tuple[str, ...]:
    labels: list[str] = []
    for country in countries or []:
        label = _country_display_name(country)
        if label and label not in labels:
            labels.append(label)
    return tuple(labels)


def _has_briefing_scope_overlap(
    *,
    requested_countries: list[CountryCode] | None,
    event_country_sets: list[tuple[str, ...]],
) -> bool:
    requested_labels = set(_requested_country_labels(requested_countries))
    if requested_labels:
        return True
    distinct_countries = {label for labels in event_country_sets for label in labels}
    if len(distinct_countries) <= 1:
        return True
    shared_countries = set(event_country_sets[0])
    for labels in event_country_sets[1:]:
        shared_countries &= set(labels)
    return bool(shared_countries)


def _should_unify_business_brief(
    *,
    requested_countries: list[CountryCode] | None,
    events: list[Any],
) -> bool:
    if len(events) <= 1:
        return True

    event_country_sets = [_event_country_labels(item) for item in events]
    if not _has_briefing_scope_overlap(
        requested_countries=requested_countries,
        event_country_sets=event_country_sets,
    ):
        return False

    policy_types = {
        _format_policy_type(getattr(item, "policy_type", None))
        for item in events
        if _format_policy_type(getattr(item, "policy_type", None)) != "其他"
    }
    if len(policy_types) <= 2:
        return True

    high_impact_count = sum(
        1
        for item in events
        if getattr(item, "impact_rating", None) in {ImpactRating.CRITICAL, ImpactRating.HIGH}
    )
    return high_impact_count >= len(events) - 1


def _build_heterogeneous_brief_notice(
    *,
    requested_countries: list[CountryCode] | None,
    events: list[Any],
) -> str:
    requested = _requested_country_labels(requested_countries)
    if requested:
        scope = "、".join(requested[:4])
        return (
            f"本次结果同时覆盖 {scope} 的多条独立政策动态。"
            "这些事件的国家范围、政策类型或成熟度不一致，暂不适合合并成一个统一结论；"
            "更稳妥的做法是按单条事件分别判断是否影响牌照、税负、投放和本地运营。"
        )

    countries: list[str] = []
    for item in events:
        for label in _event_country_labels(item):
            if label not in countries:
                countries.append(label)
    scope = "、".join(countries[:4]) or "多个市场"
    return (
        f"本次结果包含 {scope} 的多条独立动态，地区与政策主题并不完全一致。"
        "当前应逐条跟踪正式公告、执行口径和落地时间，不建议直接合并为统一业务判断。"
    )


def _build_business_brief_fallback(
    *,
    question: str,
    result: QAAnswerResult,
    events: list[Any],
) -> str:
    if not events:
        fallback = _clean_display_text(result.answer)
        if fallback:
            fallback = fallback.split("历史记忆上下文：", 1)[0].strip()
            fallback = _trim_text_at_boundary(fallback, max_length=150)
            if fallback:
                return fallback if fallback.endswith(("。", "！", "？")) else fallback + "。"
        return "暂未检索到可用于总结的有效新闻，建议调整关键词或扩大时间范围后重试。"

    country_labels: list[str] = []
    policy_labels: list[str] = []
    for item in events:
        for label in _event_country_labels(item):
            if label not in country_labels:
                country_labels.append(label)
        policy_label = _format_policy_type(getattr(item, "policy_type", None))
        if policy_label not in policy_labels and policy_label != "其他":
            policy_labels.append(policy_label)

    scope_label = "、".join(country_labels[:3]) if country_labels else "相关市场"
    topic_label = (
        "、".join(policy_labels[:2]) if policy_labels else _format_briefing_topic(question, result)
    )
    opening = f"{scope_label}近期的重点变化主要集中在{topic_label}。"
    body = _build_business_impact_conclusion(events)
    return _trim_text_at_boundary(f"{opening}{body}", max_length=180)


def _build_business_brief(
    *,
    question: str,
    result: QAAnswerResult,
    requested_countries: list[CountryCode] | None,
    answer_items: list[str],
    lead: str | None,
) -> str:
    context_events = list(
        filter_displayable_latest_news_items(
            list(result.citations),
            query=question,
            requested_countries=[],
        )[:_MAX_BUSINESS_BRIEF_CONTEXT]
    )
    if not context_events:
        return _build_business_brief_fallback(question=question, result=result, events=[])
    if not _should_unify_business_brief(
        requested_countries=requested_countries,
        events=context_events,
    ):
        return _build_heterogeneous_brief_notice(
            requested_countries=requested_countries,
            events=context_events,
        )

    payload_events: list[dict[str, Any]] = []
    for index, item in enumerate(context_events, start=1):
        title = _event_title(item, question, index)
        summary = _build_event_card_summary(
            item=item,
            index=index,
            title=title,
            question=question,
            answer_items=answer_items,
            lead=lead,
            full_answer=result.answer,
        )
        sources: list[dict[str, str | None]] = []
        for citation in (getattr(item, "article_citations", []) or [])[:2]:
            sources.append(
                {
                    "title": _normalize_article_title(getattr(citation, "title", None)) or None,
                    "url": str(getattr(citation, "url", None) or "").strip() or None,
                    "published_at": _format_citation_date(getattr(citation, "published_at", None)),
                }
            )
        payload_events.append(
            {
                "title": title,
                "summary": summary,
                "countries": [
                    _country_display_name(country)
                    for country in getattr(item, "countries", []) or []
                ],
                "policy_type": _format_policy_type(getattr(item, "policy_type", None)),
                "issuing_body": _event_lead_agency(item),
                "impact_rating": _format_impact_rating(getattr(item, "impact_rating", None)),
                "review_status": _format_review_status(item),
                "sources": sources,
            }
        )

    try:
        response = LLMClient().business_brief_zh(
            {
                "question": question,
                "region": _briefing_region(result, requested_countries),
                "topic": _format_briefing_topic(question, result),
                "time_scope": _time_scope_text(result),
                "events": payload_events,
            }
        )
        brief = _SPACE_RE.sub(" ", str(response.get("brief_zh") or "")).strip().strip('"“”')
        brief = _strip_summary_boilerplate(_clean_display_text(brief) or brief)
        brief = _trim_text_at_boundary(brief, max_length=180)
        if brief:
            return brief if brief.endswith(("。", "！", "？")) else brief + "。"
    except Exception as exc:  # pragma: no cover
        logger.warning("lark.qa.business_brief_failed", error=str(exc))

    return _build_business_brief_fallback(question=question, result=result, events=context_events)


def _build_business_impact_conclusion(events: list[Any]) -> str:
    policy_types = {getattr(item, "policy_type", None) for item in events}
    high_impact = any(
        getattr(item, "impact_rating", None) in {ImpactRating.CRITICAL, ImpactRating.HIGH}
        for item in events
    )
    pending_review = any(_format_review_status(item) == "待进一步确认" for item in events)
    has_tax = PolicyType.TAX_CHANGE in policy_types
    has_license = PolicyType.LICENSE_CHANGE in policy_types
    has_market_access = PolicyType.MARKET_ACCESS_RESTRICTION in policy_types
    has_enforcement = PolicyType.ENFORCEMENT_PENALTY in policy_types
    has_operating = PolicyType.OPERATING_COMPLIANCE in policy_types
    has_consumer = PolicyType.CONSUMER_PROTECTION in policy_types

    if has_market_access or (has_license and high_impact) or has_enforcement:
        direct_impact = (
            "对博彩业务存在较直接的经营影响，重点关注牌照申请/续期、产品上线、"
            "渠道投放和本地运营连续性是否会受限。"
        )
    elif has_tax:
        direct_impact = (
            "对博彩业务存在较直接的财务影响，建议重点评估税负变化对返奖率、"
            "促销强度、毛利率和本地利润模型的影响。"
        )
    elif has_operating or has_consumer:
        direct_impact = (
            "对博彩业务的直接影响主要在合规运营层面；当前未见新的税率、"
            "牌照门槛或市场准入限制，但年龄核验、营销表述、日常报送和现场检查要求可能趋严。"
        )
    else:
        direct_impact = (
            "目前更像是监管信号或政策风向，短期对收入、税负和牌照状态的直接影响相对有限，"
            "但仍需持续跟踪是否会落地为正式措施。"
        )

    if pending_review:
        risk_tip = (
            "由于部分事件仍待进一步确认，涉及税率、处罚、牌照状态或市场准入的判断，"
            "建议在拿到正式公告前不要直接据此调整业务决策。"
        )
    elif has_operating or has_consumer:
        risk_tip = (
            "如果公司在当地已有业务，建议优先复核实名/KYC、未成年人拦截、营销素材审查、"
            "监管报送和门店/代理培训，避免后续检查或整改风险。"
        )
    elif high_impact:
        risk_tip = (
            "如果公司在当地已有业务，建议优先检查牌照、合同、渠道和资金流安排，"
            "预留应对监管收紧的执行空间。"
        )
    else:
        risk_tip = (
            "若现有本地合规控制和牌照管理已较完善，短期业务影响预计可控，"
            "但建议继续关注后续配套细则或执法动作。"
        )

    return f"{direct_impact} {risk_tip}"


def _displayable_answer_card_events(
    *,
    question: str,
    result: QAAnswerResult,
    limit: int = _MAX_CARD_CITATIONS,
    requested_countries: list[CountryCode] | None = None,
) -> list[Any]:
    return list(
        filter_displayable_latest_news_items(
            list(result.citations),
            query=question,
            requested_countries=requested_countries or [],
        )[: max(1, int(limit))]
    )


def _followup_binding_payload(
    *,
    question: str,
    result: QAAnswerResult,
    card_mode: str,
) -> dict[str, object]:
    if card_mode == "lark_assistant_card":
        candidate_items = list(result.citations[:_MAX_CARD_CITATIONS])
    else:
        candidate_items = _displayable_answer_card_events(question=question, result=result)
    event_ids = [str(getattr(item, "event_id", "") or "").strip() for item in candidate_items]
    event_ids = [value for value in event_ids if value]
    if not event_ids:
        return {}
    return {
        "primary_event_id": event_ids[0],
        "display_event_ids": event_ids,
        "display_event_count": len(event_ids),
    }


def _build_briefing_conclusion(
    *,
    question: str,
    result: QAAnswerResult,
    events: list[Any],
    lead: str | None,
    notes: list[str],
) -> str:
    if not events:
        fallback = _clean_display_text(result.answer)
        return (
            fallback
            or "暂未检索到可用于评估业务影响的有效事件，建议调整关键词或扩大时间范围后重试。"
        )
    return _build_business_impact_conclusion(events)


def _build_briefing_text(
    *,
    question: str,
    result: QAAnswerResult,
    requested_countries: list[CountryCode] | None = None,
) -> str:
    events = list(
        filter_displayable_latest_news_items(
            list(result.citations),
            query=question,
            requested_countries=[],
        )[:_MAX_CARD_CITATIONS]
    )
    lead, answer_items, notes = _answer_sections(result.answer)
    lines: list[str] = [
        (
            f"{_briefing_region(result, requested_countries)}｜"
            f"{_format_briefing_topic(question, result)}简报"
        ),
    ]

    overall_summary = _clean_display_text(lead) or _clean_display_text(result.answer)
    if overall_summary and not _contains_cjk(overall_summary):
        overall_summary = _translate_summary_to_zh(
            overall_summary,
            question=question,
            policy_type="博彩动态",
            issuing_body="相关监管机构",
        )
    if overall_summary:
        lines.extend(["", f"摘要：{overall_summary}"])

    if events:
        for index, item in enumerate(events, start=1):
            summary = _clean_display_text(
                _event_summary(item, index, answer_items, lead, result.answer)
            )
            if not summary:
                summary = _clean_display_text(getattr(item, "summary_zh", None))
            if not summary:
                summary = _clean_display_text(getattr(item, "summary_en", None))
            if summary and not _contains_cjk(summary):
                summary = _translate_summary_to_zh(
                    summary,
                    question=question,
                    policy_type=_format_policy_type(getattr(item, "policy_type", None)),
                    issuing_body=_event_lead_agency(item),
                )
            if not summary:
                summary = "暂无结构化摘要。"
            title = _event_title(item, question, index)
            summary = _strip_title_prefix_from_summary(summary, title)
            lines.extend(
                [
                    "",
                    f"事件 {index}｜{title}",
                    f"动态：{summary}",
                    (
                        f"事件类型：{_format_policy_type(getattr(item, 'policy_type', None))}  "
                        f"牵头机构：{_event_lead_agency(item)}  "
                        f"影响评级：{_format_impact_rating(getattr(item, 'impact_rating', None))}  "
                        f"状态：{_format_review_status(item)}"
                    ),
                    "参考来源：",
                    *_reference_lines(item),
                ]
            )
    else:
        lines.extend(["", "暂无可展示事件。"])
    return "\n".join(lines).strip()


def _dedup_message_key(message: LarkQuestionMessage) -> str | None:
    for value in (message.message_id, message.event_id):
        normalized = str(value or "").strip()
        if normalized:
            return f"{_LARK_MESSAGE_DEDUP_PREFIX}{normalized}"
    return None


def _claim_message_processing(message: LarkQuestionMessage) -> bool:
    key = _dedup_message_key(message)
    if not key:
        return True
    settings = get_settings()
    try:
        client = get_redis_client()
        return bool(
            client.set(
                key,
                "1",
                nx=True,
                ex=max(60, int(getattr(settings, "lark_message_dedup_ttl_seconds", 600))),
            )
        )
    except RedisError as exc:  # pragma: no cover
        logger.warning("lark.qa.dedup_failed_open", key=key, error=str(exc))
        return True


def build_usage_card() -> dict[str, Any]:
    return {
        "config": {
            "wide_screen_mode": True,
            "enable_forward": True,
        },
        "header": {
            "title": {
                "tag": "plain_text",
                "content": "🤖 Policy Insight 提问方式",
            },
            "template": "blue",
        },
        "elements": [
            {
                "tag": "markdown",
                "content": (
                    "请在群里 @机器人 + 具体问题。\n\n"
                    "示例：\n"
                    "1. @机器人 坦桑尼亚最近有哪些博彩监管政策变化？\n"
                    "2. @机器人 肯尼亚博彩税务本周有什么更新？"
                ),
            }
        ],
    }


def build_answer_card(
    *,
    question: str,
    result: QAAnswerResult,
    requested_countries: list[CountryCode] | None = None,
) -> dict[str, Any]:
    events = _displayable_answer_card_events(question=question, result=result)
    lead, answer_items, _notes = _answer_sections(result.answer)
    elements: list[dict[str, Any]] = []

    if events:
        for index, item in enumerate(events, start=1):
            title = _event_title(item, question, index)
            summary = _build_event_card_summary(
                item=item,
                index=index,
                title=title,
                question=question,
                answer_items=answer_items,
                lead=lead,
                full_answer=result.answer,
            )
            if elements:
                elements.append({"tag": "hr"})
            elements.append(
                {
                    "tag": "markdown",
                    "content": "\n".join(
                        [
                            f"【{title}】",
                            f"摘要：{summary}",
                            _primary_reference_line(item),
                        ]
                    ),
                }
            )
    else:
        elements.append({"tag": "markdown", "content": "暂无可展示新闻。"})

    business_brief = _build_business_brief(
        question=question,
        result=result,
        requested_countries=requested_countries,
        answer_items=answer_items,
        lead=lead,
    )
    if elements:
        elements.append({"tag": "hr"})
    elements.append(
        {
            "tag": "markdown",
            "content": f"**业务总结与洞察**\n{business_brief}",
        }
    )
    return {
        "config": {
            "wide_screen_mode": True,
            "enable_forward": True,
        },
        "header": {
            "title": {
                "tag": "plain_text",
                "content": "🤖 Policy Insight 简报",
            },
            "template": "turquoise",
        },
        "elements": elements,
    }


def build_news_list_card(
    *,
    question: str,
    result: QAAnswerResult,
    requested_countries: list[CountryCode] | None = None,
    list_limit: int = 10,
) -> dict[str, Any]:
    events = _displayable_answer_card_events(
        question=question,
        result=result,
        limit=list_limit,
        requested_countries=requested_countries,
    )
    lead = (
        f"{_briefing_region(result, requested_countries)}｜最近 {len(events)} 条新闻"
        if events
        else f"{_briefing_region(result, requested_countries)}｜最近新闻"
    )
    elements: list[dict[str, Any]] = [
        {
            "tag": "markdown",
            "content": f"**最近 {max(1, min(int(list_limit), 10))} 条新闻**\n{lead}",
        }
    ]
    if events:
        lines: list[str] = []
        for index, item in enumerate(events, start=1):
            title = _event_title(item, question, index)
            summary = _build_event_card_summary(
                item=item,
                index=index,
                title=title,
                question=question,
                answer_items=[],
                lead=None,
                full_answer=result.answer,
            )
            lines.extend(
                [
                    f"{index}. 【{title}】",
                    f"摘要：{summary}",
                    _primary_reference_line(item),
                ]
            )
        elements.append(
            {
                "tag": "markdown",
                "content": "\n".join(["**列表内容**", *lines]),
            }
        )
    else:
        elements.append({"tag": "markdown", "content": "**列表内容**\n暂无可展示新闻。"})
    return {
        "config": {
            "wide_screen_mode": True,
            "enable_forward": True,
        },
        "header": {
            "title": {
                "tag": "plain_text",
                "content": "🤖 Policy Insight 新闻清单",
            },
            "template": "turquoise",
        },
        "elements": elements,
    }


def _assistant_answer_markdown(answer: str) -> str:
    lead, answer_items, notes = _answer_sections(answer)
    lines: list[str] = []
    if lead:
        lines.append(lead)
    if answer_items:
        for index, item in enumerate(answer_items, start=1):
            lines.append(f"{index}. {item}")
    elif not lines:
        fallback = _escape_markdown_text(answer).strip()
        if fallback:
            lines.append(fallback)
    if notes:
        if lines:
            lines.append("")
        lines.append("**补充说明**")
        for note in notes:
            lines.append(f"- {note}")
    return "\n".join(lines).strip() or "暂无回答。"


def _assistant_reference_markdown(*, question: str, result: QAAnswerResult) -> str | None:
    events = list(result.citations[:_MAX_CARD_CITATIONS])
    if not events:
        return None

    lines: list[str] = ["**相关依据**"]
    for index, item in enumerate(events, start=1):
        title = _event_title(item, question, index)
        reference = _primary_reference_line(item)
        lines.append(f"{index}. {title}")
        lines.append(reference)
    return "\n".join(lines)


def build_assistant_card(
    *,
    question: str,
    result: QAAnswerResult,
) -> dict[str, Any]:
    elements: list[dict[str, Any]] = [
        {
            "tag": "markdown",
            "content": f"**问题**\n{_escape_markdown_text(question).strip()}",
        },
        {"tag": "hr"},
        {
            "tag": "markdown",
            "content": f"**回答**\n{_assistant_answer_markdown(result.answer)}",
        },
    ]

    reference_block = _assistant_reference_markdown(question=question, result=result)
    if reference_block:
        elements.extend(
            [
                {"tag": "hr"},
                {"tag": "markdown", "content": reference_block},
            ]
        )

    return {
        "config": {
            "wide_screen_mode": True,
            "enable_forward": True,
        },
        "header": {
            "title": {
                "tag": "plain_text",
                "content": "🤖 Policy Insight 助手答复",
            },
            "template": "blue",
        },
        "elements": elements,
    }


def send_usage_hint(chat_id: str) -> dict[str, Any]:
    return LarkClient().send_card(
        receive_id=chat_id,
        receive_id_type="chat_id",
        card=build_usage_card(),
    )


def send_answer_card(
    *,
    chat_id: str,
    question: str,
    result: QAAnswerResult,
    requested_countries: list[CountryCode] | None = None,
) -> dict[str, Any]:
    return LarkClient().send_card(
        receive_id=chat_id,
        receive_id_type="chat_id",
        card=build_answer_card(
            question=question,
            result=result,
            requested_countries=requested_countries,
        ),
    )


def process_lark_question_message(payload: dict[str, Any]) -> dict[str, Any]:
    message = extract_lark_question_message(payload)
    if message is None:
        return {"status": "ignored", "reason": "unsupported_event"}
    if (message.sender_type or "").lower() == "app":
        return {"status": "ignored", "reason": "app_sender"}
    if (message.message_type or "").lower() not in {"", "text"}:
        return {"status": "ignored", "reason": "unsupported_message_type"}
    should_reply, ignore_reason = _should_reply_to_lark_message(message)
    if not should_reply:
        return {"status": "ignored", "reason": ignore_reason or "reply_not_allowed"}
    if not _claim_message_processing(message):
        return {
            "status": "ignored",
            "reason": "duplicate_message",
            "chat_id": message.chat_id,
            "message_id": message.message_id,
        }
    if len(message.question) < 3:
        response = send_usage_hint(message.chat_id)
        return {
            "status": "usage_hint_sent",
            "chat_id": message.chat_id,
            "message_id": response.get("message_id"),
        }

    resolved_query, answer_limit, presentation_mode = _resolve_lark_query(
        message.question,
        message.countries,
    )
    session = SessionLocal()
    try:
        locked_event_ids = _followup_event_ids(session, message=message)
        conversation_context = _resolve_conversation_context(
            session,
            message=message,
            locked_event_ids=locked_event_ids,
        )
        agent_result = run_agent_query(
            session,
            query=resolved_query,
            countries=message.countries,
            channel="lark_private" if _is_private_chat(message.chat_type) else "lark_group",
            retrieval_limit_override=answer_limit,
            details_context={
                "lark_context": {
                    "source_message_id": message.message_id,
                    "source_event_id": message.event_id,
                    "source_chat_id": message.chat_id,
                },
                "conversation_context": conversation_context,
                "locked_event_ids": locked_event_ids,
            },
        )
    finally:
        session.close()

    plan_payload = dict(getattr(agent_result, "plan", {}) or {})
    card_mode = str(plan_payload.get("card_mode") or "").strip()
    if not card_mode:
        card_mode = (
            "lark_assistant_card"
            if agent_result.selected_skill == "policy_qa"
            else "lark_answer_card"
        )
    if presentation_mode == "news_list":
        card = build_news_list_card(
            question=message.question,
            result=agent_result.qa_result,
            requested_countries=message.countries,
            list_limit=answer_limit,
        )
    elif agent_result.card_payload:
        card = agent_result.card_payload
    elif card_mode == "lark_assistant_card":
        card = build_assistant_card(
            question=message.question,
            result=agent_result.qa_result,
        )
    else:
        card = build_answer_card(
            question=message.question,
            result=agent_result.qa_result,
            requested_countries=message.countries,
        )
    response = LarkClient().send_card(
        receive_id=message.chat_id,
        receive_id_type="chat_id",
        card=card,
    )
    reply_session = SessionLocal()
    try:
        attach_lark_reply_context_to_latest_qa_trace(
            reply_session,
            query_text=agent_result.qa_result.query,
            source_message_id=message.message_id,
            source_chat_id=message.chat_id,
            reply_message_id=str(response.get("message_id") or ""),
            reply_chat_id=message.chat_id,
            followup_binding=_followup_binding_payload(
                question=message.question,
                result=agent_result.qa_result,
                card_mode=card_mode,
            ),
        )
    except Exception:  # pragma: no cover
        logger.warning(
            "lark.qa_reply_context_attach_failed",
            source_message_id=message.message_id,
            reply_message_id=str(response.get("message_id") or ""),
        )
    finally:
        reply_session.close()
    agent_trace = dict(getattr(agent_result, "trace", None) or {})
    agent_trace["lark_context"] = {
        "has_source_binding": bool(
            str(message.message_id or "").strip() and str(message.chat_id or "").strip()
        ),
        "has_reply_binding": bool(
            str(response.get("message_id") or "").strip() and str(message.chat_id or "").strip()
        ),
    }
    return {
        "status": "answered",
        "chat_id": message.chat_id,
        "message_id": response.get("message_id"),
        "provider": agent_result.qa_result.provider,
        "retrieval_mode": agent_result.qa_result.retrieval_mode,
        "selected_skill": agent_result.selected_skill,
        "agent_reasoning": agent_result.reasoning,
        "agent_trace": agent_trace,
        "answer_limit": answer_limit,
        "locked_event_ids": list(locked_event_ids),
    }


def process_lark_event_payload(payload: dict[str, Any]) -> dict[str, Any]:
    if is_lark_approval_card_action(payload):
        return dict(_APPROVAL_DISABLED_TOAST)
    return process_lark_question_message(payload)


def process_lark_event_payload_safe(payload: dict[str, Any]) -> None:
    try:
        outcome = process_lark_event_payload(payload)
        logger.info("lark.event.callback_processed", **outcome)
    except Exception as exc:  # pragma: no cover
        logger.exception("lark.event.callback_failed", error=str(exc))


def process_lark_question_message_safe(payload: dict[str, Any]) -> None:
    process_lark_event_payload_safe(payload)
