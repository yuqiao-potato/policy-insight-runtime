from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from policy_insight.core.config import get_settings
from policy_insight.core.logging import get_logger
from policy_insight.domain.enums import (
    CountryCode,
    EntityType,
    EventState,
    ImpactRating,
    LLMCallType,
    PolicyType,
    ProcessingTier,
    SourceTier,
)
from policy_insight.domain.events import (
    POLICY_EVENT_TIER1_ANALYZED,
    POLICY_EVENT_TIER2_ANALYZED,
)
from policy_insight.integrations.llm import LLMClient
from policy_insight.models.content import CleanedArticle
from policy_insight.models.event import EventSource, PolicyEvent
from policy_insight.models.source import Source
from policy_insight.services.bitable_sync_request_service import enqueue_bitable_sync_request
from policy_insight.services.llm_audit_service import persist_llm_call_logs
from policy_insight.services.outbox_service import enqueue_outbox_event
from policy_insight.services.relevance_service import build_semantic_summary, detect_policy_type
from policy_insight.services.state_transition_service import record_state_transition

logger = get_logger(__name__)

SOURCE_TIER_RANK = {
    SourceTier.T1: 4,
    SourceTier.T2: 3,
    SourceTier.T3: 2,
    SourceTier.T4: 1,
}
SOURCE_TIER_WEIGHT = {
    SourceTier.T1: 1.0,
    SourceTier.T2: 0.75,
    SourceTier.T3: 0.45,
    SourceTier.T4: 0.2,
}
COUNTRY_NAMES_ZH = {
    CountryCode.NG: "尼日利亚",
    CountryCode.KE: "肯尼亚",
    CountryCode.TZ: "坦桑尼亚",
    CountryCode.UG: "乌干达",
}
POLICY_TYPE_LABELS_ZH = {
    PolicyType.LICENSE_CHANGE: "牌照调整",
    PolicyType.TAX_CHANGE: "税务调整",
    PolicyType.OPERATING_COMPLIANCE: "经营合规要求",
    PolicyType.ADVERTISING_RESTRICTION: "广告限制",
    PolicyType.CONSUMER_PROTECTION: "消费者保护",
    PolicyType.AML_COMPLIANCE: "反洗钱合规",
    PolicyType.MARKET_ACCESS_RESTRICTION: "市场准入限制",
    PolicyType.ENFORCEMENT_PENALTY: "执法处罚",
    PolicyType.OTHER: "其他政策变化",
}
IMPACT_LABELS_ZH = {
    ImpactRating.CRITICAL: "严重",
    ImpactRating.HIGH: "高",
    ImpactRating.MEDIUM: "中",
    ImpactRating.LOW: "低",
}
ELIGIBLE_ANALYSIS_STATES = {
    EventState.PENDING_ANALYSIS.value,
    EventState.NEEDS_REANALYSIS.value,
    EventState.ANALYZING_T1.value,
}
TIER2_READY_STATES = {
    EventState.VALIDATED.value,
    EventState.NOTIFIED.value,
    EventState.ANALYZING_T2.value,
}
TIER2_TRIGGER_RATINGS = {
    ImpactRating.HIGH,
    ImpactRating.CRITICAL,
}
CRITICAL_MARKERS = (
    "effective immediately",
    "with immediate effect",
    "immediate effect",
    "suspend",
    "suspension",
    "revoke",
    "revocation",
    "ban",
    "banned",
    "prohibit",
    "cease",
)
PROPOSAL_MARKERS = (
    "proposal",
    "proposed",
    "draft",
    "consultation",
    "review",
    "consider",
    "bill",
    "hearing",
)
HIGH_IMPACT_MARKERS = (
    "tax",
    "levy",
    "fee",
    "license",
    "licensing",
    "permit",
    "mandatory",
    "compliance",
    "enforcement",
    "penalty",
    "fine",
    "aml",
    "kyc",
)
OPERATING_COMPLIANCE_GUIDANCE_MARKERS = (
    "guidelines and policies",
    "guidelines and policy framework",
    "policy framework",
    "operational guidelines",
    "responsible gaming",
    "player protection",
    "consumer awareness",
    "public education",
    "central monitoring system",
    "self-exclusion",
    "spending limit",
    "underage gaming",
    "system audits",
    "data integrity",
)
ALLOWED_POLICY_STATUSES = {
    "effective_or_enforced",
    "proposal_or_review",
    "reported",
}
SUMMARY_ZH_MAX_LENGTH = 500
SUMMARY_EN_MAX_LENGTH = 700
RATING_REASON_MAX_LENGTH = 280
ISSUING_BODY_MAX_LENGTH = 160
KEY_VALUES_KEYWORDS_LIMIT = 8
KEY_VALUES_PRIMARY_SOURCES_LIMIT = 3
KEY_VALUES_DETECTED_VALUES_LIMIT = 8
SOURCE_DISCREPANCIES_LIMIT = 8
ACTION_ITEMS_LIMIT = 6
ACTION_ITEM_TASK_MAX_LENGTH = 240
ACTION_ITEM_OWNER_MAX_LENGTH = 64
ACTION_ITEM_PRIORITY_MAX_LENGTH = 16
ACTION_ITEM_REASON_MAX_LENGTH = 200
IMPACT_ANALYSIS_MAX_LENGTH = 1200
RISK_ASSESSMENT_MAX_LENGTH = 900
ISSUING_BODY_PATTERNS = (
    re.compile(
        r"\b([A-Z][A-Za-z&'’().,\- ]{2,100}?"
        r"(?:Authority|Board|Ministry|Commission|Agency|Parliament|Council|Treasury|"
        r"Department|Directorate|Office|Service))\b"
    ),
    re.compile(r"\b([A-Z][A-Za-z&'’().,\- ]{2,100}?Revenue Authority)\b"),
)
ISO_DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
MONTH_DAY_RE = re.compile(
    r"\b((?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\s+\d{1,2},\s+20\d{2})\b",
    re.IGNORECASE,
)
DAY_MONTH_RE = re.compile(
    r"\b(\d{1,2}\s+(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\s+20\d{2})\b",
    re.IGNORECASE,
)
EFFECTIVE_CUES = (
    "effective",
    "take effect",
    "takes effect",
    "effective date",
    "comes into force",
    "come into force",
    "starting",
    "starting on",
    "commencing",
    "commences",
    "from ",
)
PERCENT_RE = re.compile(r"\b\d+(?:\.\d+)?\s*%")
CURRENCY_RE = re.compile(
    r"\b(?:USD|US\$|KES|UGX|TZS|NGN)\s?\d[\d,]*(?:\.\d+)?(?:\s*(?:million|billion))?\b",
    re.IGNORECASE,
)
SCALED_NUMBER_RE = re.compile(r"\b\d[\d,]*(?:\.\d+)?\s*(?:million|billion)\b", re.IGNORECASE)


@dataclass(slots=True)
class EventContextItem:
    article: CleanedArticle
    source_name: str
    source_base_url: str
    source_tier: SourceTier
    is_independent: bool


@dataclass(slots=True)
class Tier1Analysis:
    countries: list[CountryCode]
    policy_type: PolicyType
    issuing_body: str | None
    summary_zh: str
    summary_en: str | None
    impact_rating: ImpactRating
    rating_reason: str
    key_values: dict[str, Any]
    effective_date: date | None
    source_discrepancies: list[dict[str, Any]]
    provider: str
    used_fallback: bool
    degraded_processing: bool = False
    llm_call_metadata: dict[str, Any] | None = None


@dataclass(slots=True)
class Tier2Analysis:
    action_items: list[dict[str, str]]
    impact_analysis: str
    risk_assessment: str
    provider: str
    used_fallback: bool
    degraded_processing: bool = False
    llm_call_metadata: dict[str, Any] | None = None


@dataclass(slots=True)
class AnalyzeEventResult:
    event_id: str
    state: str
    processing_tier: str | None
    impact_rating: str | None
    policy_type: str | None
    provider: str
    used_fallback: bool
    source_count: int
    status: str


@dataclass(slots=True)
class Tier2AnalyzeResult:
    event_id: str
    state: str
    processing_tier: str | None
    provider: str
    used_fallback: bool
    status: str
    skip_reason: str | None = None


def _coerce_source_tier(value: SourceTier | str | None) -> SourceTier | None:
    if value is None:
        return None
    if isinstance(value, SourceTier):
        return value
    try:
        return SourceTier(value)
    except ValueError:
        return None


def _coerce_policy_type(value: PolicyType | str | None) -> PolicyType | None:
    if value is None:
        return None
    if isinstance(value, PolicyType):
        return value
    try:
        return PolicyType(value)
    except ValueError:
        return None


def _coerce_impact_rating(value: ImpactRating | str | None) -> ImpactRating | None:
    if value is None:
        return None
    if isinstance(value, ImpactRating):
        return value
    try:
        return ImpactRating(value)
    except ValueError:
        return None


def _coerce_country(value: CountryCode | str | None) -> CountryCode | None:
    if value is None:
        return None
    if isinstance(value, CountryCode):
        return value
    try:
        return CountryCode(value)
    except ValueError:
        return None


def _published_sort_value(item: EventContextItem) -> float:
    published_at = item.article.published_at
    if published_at is None:
        return -1.0
    return published_at.timestamp()


def _sort_context_items(items: list[EventContextItem]) -> list[EventContextItem]:
    return sorted(
        items,
        key=lambda item: (
            SOURCE_TIER_RANK[_coerce_source_tier(item.source_tier) or SourceTier.T4],
            _published_sort_value(item),
        ),
        reverse=True,
    )


def _fetch_event_context(session: Session, event_id: UUID) -> list[EventContextItem]:
    stmt = (
        sa.select(
            CleanedArticle,
            Source.name,
            Source.base_url,
            EventSource.source_tier,
            EventSource.is_independent,
        )
        .join(EventSource, EventSource.article_id == CleanedArticle.id)
        .join(Source, Source.id == EventSource.source_id)
        .where(EventSource.event_id == event_id)
    )
    rows = session.execute(stmt).all()
    items = [
        EventContextItem(
            article=article,
            source_name=source_name,
            source_base_url=source_base_url,
            source_tier=_coerce_source_tier(source_tier) or SourceTier.T4,
            is_independent=bool(is_independent),
        )
        for article, source_name, source_base_url, source_tier, is_independent in rows
    ]
    return _sort_context_items(items)


def _weighted_countries(
    items: list[EventContextItem], fallback: list[CountryCode | str] | None = None
) -> list[CountryCode]:
    scores: defaultdict[CountryCode, float] = defaultdict(float)
    for item in items:
        weight = SOURCE_TIER_WEIGHT[item.source_tier]
        for country in item.article.countries or []:
            normalized = _coerce_country(country)
            if normalized is not None:
                scores[normalized] += weight
    for country in fallback or []:
        normalized = _coerce_country(country)
        if normalized is not None:
            scores[normalized] += 0.1
    ordered = sorted(scores.items(), key=lambda pair: (-pair[1], pair[0].value))
    return [country for country, _ in ordered]


def _detected_policy_type(item: EventContextItem) -> PolicyType | None:
    full_text = " ".join(
        part
        for part in (
            item.article.title,
            item.article.semantic_summary,
            item.article.clean_text[:2500],
        )
        if part
    )
    detected_from_text = _coerce_policy_type(detect_policy_type(full_text))
    hinted_policy_type = _coerce_policy_type(item.article.event_type_hint)
    if (
        hinted_policy_type == PolicyType.TAX_CHANGE
        and detected_from_text == PolicyType.OPERATING_COMPLIANCE
    ):
        return detected_from_text
    return hinted_policy_type or detected_from_text


def _infer_policy_type(event: PolicyEvent, items: list[EventContextItem]) -> PolicyType:
    scores: defaultdict[PolicyType, float] = defaultdict(float)
    for item in items:
        policy_type = _detected_policy_type(item)
        if policy_type is None:
            continue
        scores[policy_type] += SOURCE_TIER_WEIGHT[item.source_tier]
    fallback_type = _coerce_policy_type(event.policy_type)
    if fallback_type is not None:
        scores[fallback_type] += 0.1
    if not scores:
        return fallback_type or PolicyType.OTHER
    ordered = sorted(scores.items(), key=lambda pair: (-pair[1], pair[0].value))
    return ordered[0][0]


def _normalize_space(value: str | None) -> str:
    if not value:
        return ""
    return " ".join(value.split())


def _coerce_text(
    value: object,
    *,
    max_length: int | None = None,
    lowercase: bool = False,
) -> str | None:
    text_value = value.value if hasattr(value, "value") else value
    if not isinstance(text_value, str):
        return None
    text = _normalize_space(text_value)
    if not text:
        return None
    if lowercase:
        text = text.lower()
    if max_length is not None and len(text) > max_length:
        text = text[:max_length].rstrip()
    return text or None


def _coerce_text_list(
    value: object,
    *,
    max_items: int,
    max_length: int = 80,
    lowercase: bool = False,
) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for item in value:
        text = _coerce_text(item, max_length=max_length, lowercase=lowercase)
        if text is None or text in seen:
            continue
        seen.add(text)
        result.append(text)
        if len(result) >= max_items:
            break
    return result


def _coerce_scalar_display(value: object, *, max_length: int = 80) -> str | None:
    scalar = value.value if hasattr(value, "value") else value
    if isinstance(scalar, bool):
        return "true" if scalar else "false"
    if isinstance(scalar, (int, float)) and not isinstance(scalar, bool):
        return str(scalar)
    return _coerce_text(scalar, max_length=max_length)


def _coerce_non_negative_int(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = int(value)
    except (TypeError, ValueError):
        return None
    if result < 0:
        return None
    return result


def _unique_countries(countries: list[CountryCode]) -> list[CountryCode]:
    unique: list[CountryCode] = []
    seen: set[CountryCode] = set()
    for country in countries:
        if country in seen:
            continue
        seen.add(country)
        unique.append(country)
    return unique


def _sanitize_primary_sources(
    value: object,
    *,
    fallback: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], bool]:
    if not isinstance(value, list):
        return fallback, True
    if not value:
        return [], False

    result: list[dict[str, Any]] = []
    repaired = False
    for item in value[:KEY_VALUES_PRIMARY_SOURCES_LIMIT]:
        if not isinstance(item, dict):
            repaired = True
            continue
        source_name = _coerce_text(item.get("source_name"), max_length=160)
        source_tier = _coerce_source_tier(item.get("source_tier"))
        title = _coerce_text(item.get("title"), max_length=240)
        published_at = _coerce_text(item.get("published_at"), max_length=64)
        is_independent = item.get("is_independent")
        if not any((source_name, title, published_at)):
            repaired = True
            continue
        payload: dict[str, Any] = {}
        if source_name is not None:
            payload["source_name"] = source_name
        if source_tier is not None:
            payload["source_tier"] = source_tier.value
        elif item.get("source_tier") is not None:
            repaired = True
        if title is not None:
            payload["title"] = title
        if published_at is not None:
            payload["published_at"] = published_at
        if isinstance(is_independent, bool):
            payload["is_independent"] = is_independent
        elif is_independent is not None:
            repaired = True
        result.append(payload)

    if result:
        return result, repaired
    return fallback, True


def _sanitize_detected_values(
    value: object,
    *,
    fallback: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], bool]:
    if not isinstance(value, list):
        return fallback, True
    if not value:
        return [], False

    result: list[dict[str, Any]] = []
    repaired = False
    for item in value[:KEY_VALUES_DETECTED_VALUES_LIMIT]:
        if not isinstance(item, dict):
            repaired = True
            continue
        value_type = _coerce_text(item.get("type"), max_length=40, lowercase=True)
        detected_value = _coerce_text(item.get("value"), max_length=80)
        source_name = _coerce_text(item.get("source_name"), max_length=160)
        if value_type is None or detected_value is None:
            repaired = True
            continue
        payload: dict[str, Any] = {
            "type": value_type,
            "value": detected_value,
        }
        if source_name is not None:
            payload["source_name"] = source_name
        result.append(payload)

    if result:
        return result, repaired
    return fallback, True


def _sanitize_source_discrepancies(
    value: object,
    *,
    fallback: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], bool]:
    if not isinstance(value, list):
        return fallback, True
    if not value:
        return [], False

    result: list[dict[str, Any]] = []
    repaired = False
    for item in value[:SOURCE_DISCREPANCIES_LIMIT]:
        if not isinstance(item, dict):
            repaired = True
            continue
        field = _coerce_text(item.get("field"), max_length=64, lowercase=True)
        reason = _coerce_text(item.get("reason"), max_length=200)
        raw_values = item.get("values")
        values: list[str] = []
        if isinstance(raw_values, list):
            values = [
                text
                for text in (
                    _coerce_scalar_display(entry, max_length=80) for entry in raw_values[:8]
                )
                if text is not None
            ]
            if len(values) != len(raw_values[:8]):
                repaired = True
        elif raw_values is not None:
            display_value = _coerce_scalar_display(raw_values, max_length=80)
            if display_value is not None:
                values = [display_value]
                repaired = True
            else:
                repaired = True
        if field is None and reason is None and not values:
            repaired = True
            continue
        result.append(
            {
                "field": field or "other",
                "values": values,
                "reason": reason or "Provider reported a discrepancy.",
            }
        )
        if field is None or reason is None:
            repaired = True

    if result:
        return result, repaired
    return fallback, True


def _sanitize_action_items(
    value: object,
    *,
    fallback: list[dict[str, str]],
) -> tuple[list[dict[str, str]], bool]:
    if not isinstance(value, list):
        return list(fallback), True
    if not value:
        return [], False

    result: list[dict[str, str]] = []
    seen: set[str] = set()
    repaired = False
    for item in value[:ACTION_ITEMS_LIMIT]:
        task: str | None
        owner: str | None = None
        priority: str | None = None
        reason: str | None = None
        if isinstance(item, dict):
            task = _coerce_text(
                item.get("task") or item.get("action"),
                max_length=ACTION_ITEM_TASK_MAX_LENGTH,
            )
            owner = _coerce_text(
                item.get("owner"),
                max_length=ACTION_ITEM_OWNER_MAX_LENGTH,
                lowercase=True,
            )
            priority = _coerce_text(
                item.get("priority"),
                max_length=ACTION_ITEM_PRIORITY_MAX_LENGTH,
                lowercase=True,
            )
            reason = _coerce_text(
                item.get("reason"),
                max_length=ACTION_ITEM_REASON_MAX_LENGTH,
            )
        else:
            task = _coerce_text(item, max_length=ACTION_ITEM_TASK_MAX_LENGTH)
            repaired = True

        if task is None:
            repaired = True
            continue

        normalized_task = task.lower()
        if normalized_task in seen:
            repaired = True
            continue
        seen.add(normalized_task)

        if priority not in {"critical", "high", "medium", "low"}:
            priority = "high"
            repaired = True
        if owner is None:
            owner = "compliance"
            repaired = True

        payload = {
            "task": task,
            "owner": owner,
            "priority": priority,
        }
        if reason is not None:
            payload["reason"] = reason
        result.append(payload)

    if result:
        return result, repaired
    return list(fallback), True


def _sanitize_key_values(
    value: object,
    *,
    fallback: dict[str, Any],
    countries: list[CountryCode],
    policy_type: PolicyType,
    issuing_body: str | None,
) -> tuple[dict[str, Any], bool]:
    if not isinstance(value, dict):
        return dict(fallback), True

    sanitized = dict(value)
    repaired = False
    sanitized["countries"] = [country.value for country in countries]
    sanitized["policy_type"] = policy_type.value
    sanitized["issuing_body"] = issuing_body

    policy_status = _coerce_text(value.get("policy_status"), max_length=40, lowercase=True)
    if policy_status in ALLOWED_POLICY_STATUSES:
        sanitized["policy_status"] = policy_status
    else:
        sanitized["policy_status"] = fallback.get("policy_status")
        if value.get("policy_status") is not None or fallback.get("policy_status") is not None:
            repaired = True

    keywords = _coerce_text_list(
        value.get("keywords"),
        max_items=KEY_VALUES_KEYWORDS_LIMIT,
        lowercase=True,
    )
    if keywords:
        sanitized["keywords"] = keywords
        if len(keywords) != len(value.get("keywords", [])[:KEY_VALUES_KEYWORDS_LIMIT]):
            repaired = True
    else:
        sanitized["keywords"] = fallback.get("keywords", [])
        if value.get("keywords") is not None or fallback.get("keywords"):
            repaired = True

    source_count = _coerce_non_negative_int(value.get("source_count"))
    if source_count is not None:
        sanitized["source_count"] = source_count
    else:
        sanitized["source_count"] = fallback.get("source_count")
        if value.get("source_count") is not None or fallback.get("source_count") is not None:
            repaired = True

    highest_source_tier = _coerce_source_tier(value.get("highest_source_tier"))
    if highest_source_tier is not None:
        sanitized["highest_source_tier"] = highest_source_tier.value
    else:
        sanitized["highest_source_tier"] = fallback.get("highest_source_tier")
        if (
            value.get("highest_source_tier") is not None
            or fallback.get("highest_source_tier") is not None
        ):
            repaired = True

    primary_sources, primary_sources_repaired = _sanitize_primary_sources(
        value.get("primary_sources"),
        fallback=list(fallback.get("primary_sources", [])),
    )
    sanitized["primary_sources"] = primary_sources
    repaired = repaired or primary_sources_repaired

    detected_values, detected_values_repaired = _sanitize_detected_values(
        value.get("detected_values"),
        fallback=list(fallback.get("detected_values", [])),
    )
    sanitized["detected_values"] = detected_values
    repaired = repaired or detected_values_repaired
    return sanitized, repaired


def _extract_issuing_body_from_text(text: str) -> str | None:
    normalized_text = _normalize_space(text)
    if not normalized_text:
        return None
    for pattern in ISSUING_BODY_PATTERNS:
        match = pattern.search(normalized_text)
        if match is None:
            continue
        return _normalize_space(match.group(1))
    return None


def _infer_issuing_body(items: list[EventContextItem]) -> str | None:
    for item in items:
        body = _extract_issuing_body_from_text(
            " ".join(
                part
                for part in (
                    item.article.title,
                    item.article.semantic_summary,
                    item.article.clean_text[:1200],
                )
                if part
            )
        )
        if body is not None:
            return body
    if items and items[0].source_tier in {SourceTier.T1, SourceTier.T2}:
        return items[0].source_name
    return None


def _parse_effective_date_token(token: str) -> date | None:
    for fmt in ("%Y-%m-%d", "%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y"):
        try:
            return datetime.strptime(token, fmt).date()
        except ValueError:
            continue
    return None


def _extract_effective_date_candidates(item: EventContextItem) -> list[date]:
    text = " ".join(
        part
        for part in (
            item.article.title,
            item.article.semantic_summary,
            item.article.clean_text[:1800],
        )
        if part
    )
    normalized_lower = text.lower()
    candidates: list[date] = []

    if any(
        marker in normalized_lower
        for marker in ("effective immediately", "with immediate effect", "immediate effect")
    ):
        if item.article.published_at is not None:
            candidates.append(item.article.published_at.date())

    for regex in (ISO_DATE_RE, MONTH_DAY_RE, DAY_MONTH_RE):
        for match in regex.finditer(text):
            token = match.group(1)
            parsed = _parse_effective_date_token(token)
            if parsed is None:
                continue
            start = max(0, match.start() - 60)
            end = min(len(normalized_lower), match.end() + 60)
            window = normalized_lower[start:end]
            if any(cue in window for cue in EFFECTIVE_CUES):
                candidates.append(parsed)

    unique_candidates: list[date] = []
    for candidate in candidates:
        if candidate not in unique_candidates:
            unique_candidates.append(candidate)
    return unique_candidates


def _infer_effective_date(items: list[EventContextItem]) -> date | None:
    scores: defaultdict[date, float] = defaultdict(float)
    for item in items:
        for candidate in _extract_effective_date_candidates(item):
            scores[candidate] += SOURCE_TIER_WEIGHT[item.source_tier]
    if not scores:
        return None
    ordered = sorted(scores.items(), key=lambda pair: (-pair[1], pair[0].isoformat()))
    return ordered[0][0]


def _finalize_effective_date(
    effective_date: date | None,
    *,
    key_values: dict[str, Any] | None,
    policy_status: str | None = None,
) -> date | None:
    if effective_date is None:
        return None
    if not isinstance(key_values, dict):
        return effective_date
    formal_measure_announced = key_values.get("formal_measure_announced")
    if formal_measure_announced is False:
        return None
    normalized_status = str(policy_status or key_values.get("policy_status") or "").strip().lower()
    if (
        normalized_status in {"reported", "proposal_or_review"}
        and formal_measure_announced is False
    ):
        return None
    return effective_date


def _collect_keywords(items: list[EventContextItem], policy_type: PolicyType) -> list[str]:
    counts: Counter[str] = Counter()
    for item in items:
        weight = SOURCE_TIER_RANK[item.source_tier]
        keywords = [
            _normalize_space(keyword).lower() for keyword in item.article.semantic_keywords or []
        ]
        if not keywords and item.article.clean_text:
            fallback_summary = build_semantic_summary(item.article.clean_text)
            keywords = [token.lower() for token in fallback_summary.split()[:5]]
        for keyword in keywords:
            if keyword:
                counts[keyword] += weight
    counts[policy_type.value] += 1
    return [keyword for keyword, _ in counts.most_common(8)]


def _collect_detected_values(items: list[EventContextItem]) -> list[dict[str, str]]:
    values: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in items[:3]:
        text = item.article.clean_text[:2000]
        for pattern, value_type in (
            (PERCENT_RE, "percentage"),
            (CURRENCY_RE, "currency"),
            (SCALED_NUMBER_RE, "scaled_number"),
        ):
            for match in pattern.finditer(text):
                token = _normalize_space(match.group(0))
                key = (value_type, token.lower())
                if key in seen:
                    continue
                seen.add(key)
                values.append(
                    {
                        "type": value_type,
                        "value": token,
                        "source_name": item.source_name,
                    }
                )
                if len(values) >= 8:
                    return values
    return values


def _infer_policy_status(items: list[EventContextItem]) -> str:
    combined_text = " ".join(
        " ".join(
            part
            for part in (
                item.article.title,
                item.article.semantic_summary,
                item.article.clean_text[:1000],
            )
            if part
        )
        for item in items
    ).lower()
    if any(marker in combined_text for marker in CRITICAL_MARKERS):
        return "effective_or_enforced"
    if any(marker in combined_text for marker in PROPOSAL_MARKERS):
        return "proposal_or_review"
    return "reported"


def _infer_impact_rating(
    items: list[EventContextItem],
    policy_type: PolicyType,
    effective_date: date | None,
) -> tuple[ImpactRating, str]:
    combined_text = " ".join(
        " ".join(
            part
            for part in (
                item.article.title,
                item.article.semantic_summary,
                item.article.clean_text[:1200],
            )
            if part
        )
        for item in items
    ).lower()
    highest_source_tier = items[0].source_tier if items else SourceTier.T4
    lead_text = (
        " ".join(
            part
            for part in (
                items[0].article.title,
                items[0].article.semantic_summary,
                items[0].article.clean_text[:1200],
            )
            if part
        ).lower()
        if items
        else ""
    )
    has_critical_markers = any(marker in combined_text for marker in CRITICAL_MARKERS)
    has_proposal_markers = any(marker in combined_text for marker in PROPOSAL_MARKERS)
    lead_has_proposal_markers = any(marker in lead_text for marker in PROPOSAL_MARKERS)
    has_high_impact_markers = any(marker in combined_text for marker in HIGH_IMPACT_MARKERS)
    has_operating_guidance_markers = any(
        marker in combined_text for marker in OPERATING_COMPLIANCE_GUIDANCE_MARKERS
    )

    if has_critical_markers:
        if (
            policy_type == PolicyType.OPERATING_COMPLIANCE
            and has_operating_guidance_markers
            and not any(marker in lead_text for marker in ("ban", "banned", "prohibit"))
        ):
            return (
                ImpactRating.HIGH,
                (
                    "The guidance imposes material compliance and system obligations, "
                    "but it reads as an operating framework rather than an emergency ban."
                ),
            )
        reason = "Sources mention suspension, revocation, a ban, or immediate effectiveness."
        if highest_source_tier in {SourceTier.T3, SourceTier.T4}:
            reason += " Current evidence is lower-tier and should be validated."
        return ImpactRating.CRITICAL, reason

    if (
        policy_type
        in {
            PolicyType.TAX_CHANGE,
            PolicyType.LICENSE_CHANGE,
            PolicyType.OPERATING_COMPLIANCE,
            PolicyType.AML_COMPLIANCE,
            PolicyType.MARKET_ACCESS_RESTRICTION,
            PolicyType.ENFORCEMENT_PENALTY,
        }
        or has_high_impact_markers
        or effective_date is not None
    ):
        if highest_source_tier in {SourceTier.T1, SourceTier.T2} and not lead_has_proposal_markers:
            return (
                ImpactRating.HIGH,
                (
                    "Higher-tier sources indicate a concrete policy change "
                    "affecting gambling operators."
                ),
            )
        return (
            ImpactRating.MEDIUM,
            (
                "Policy change signals exist, but the wording remains provisional "
                "or the source authority is limited."
            ),
        )

    if has_proposal_markers:
        return (
            ImpactRating.MEDIUM,
            (
                "The event appears to be in proposal or review stage rather than "
                "an immediately binding change."
            ),
        )

    return (
        ImpactRating.LOW,
        (
            "Current sources are mostly informational and do not yet indicate "
            "a high-impact operator action."
        ),
    )


def _build_summary_en(
    items: list[EventContextItem],
    policy_type: PolicyType,
    issuing_body: str | None,
    effective_date: date | None,
    impact_rating: ImpactRating,
) -> str:
    lead_item = items[0]
    lead_summary = lead_item.article.semantic_summary or build_semantic_summary(
        lead_item.article.clean_text
    )
    parts = [lead_summary.rstrip(". ")]
    if issuing_body:
        parts.append(f"Issuing body: {issuing_body}")
    parts.append(f"Policy type: {policy_type.value}")
    if effective_date is not None:
        parts.append(f"Effective date: {effective_date.isoformat()}")
    parts.append(f"Tier-1 impact: {impact_rating.value}")
    return ". ".join(part for part in parts if part).strip() + "."


def _build_summary_zh(
    countries: list[CountryCode],
    policy_type: PolicyType,
    issuing_body: str | None,
    effective_date: date | None,
    impact_rating: ImpactRating,
    source_count: int,
    keywords: list[str],
) -> str:
    country_label = (
        "、".join(COUNTRY_NAMES_ZH.get(country, country.value) for country in countries)
        or "相关国家"
    )
    clauses = [f"综合 {source_count} 个来源判断，此事件属于{POLICY_TYPE_LABELS_ZH[policy_type]}"]
    if issuing_body:
        clauses.append(f"主要发布/牵头机构为 {issuing_body}")
    clauses.append(f"Tier-1 影响评级为{IMPACT_LABELS_ZH[impact_rating]}")
    if effective_date is not None:
        clauses.append(f"识别到的生效日期为 {effective_date.isoformat()}")
    if keywords:
        clauses.append(f"关键词包括 {', '.join(keywords[:4])}")
    return f"{country_label} 博彩政策事件：" + "；".join(clauses) + "。"


def _detect_source_discrepancies(items: list[EventContextItem]) -> list[dict[str, Any]]:
    discrepancies: list[dict[str, Any]] = []

    country_sets = {
        tuple(sorted(country.value for country in item.article.countries or []))
        for item in items
        if item.article.countries
    }
    if len(country_sets) > 1:
        discrepancies.append(
            {
                "field": "countries",
                "values": [list(country_set) for country_set in sorted(country_sets)],
                "reason": "Linked sources mention different country scopes.",
            }
        )

    policy_types = {
        policy_type.value
        for item in items
        if (policy_type := _detected_policy_type(item)) is not None
    }
    if len(policy_types) > 1:
        discrepancies.append(
            {
                "field": "policy_type",
                "values": sorted(policy_types),
                "reason": "Sources point to different policy change categories.",
            }
        )

    effective_dates = {
        candidate.isoformat()
        for item in items
        for candidate in _extract_effective_date_candidates(item)
    }
    if len(effective_dates) > 1:
        discrepancies.append(
            {
                "field": "effective_date",
                "values": sorted(effective_dates),
                "reason": "Different sources imply different effective dates.",
            }
        )

    statuses = {
        status
        for status in (_infer_policy_status([item]) for item in items)
        if status != "reported"
    }
    if len(statuses) > 1:
        discrepancies.append(
            {
                "field": "policy_status",
                "values": sorted(statuses),
                "reason": (
                    "Some sources describe the event as proposed while others imply enforcement."
                ),
            }
        )

    return discrepancies


def _build_primary_sources(items: list[EventContextItem]) -> list[dict[str, Any]]:
    primary_sources: list[dict[str, Any]] = []
    for item in items[:3]:
        payload = {
            "source_name": item.source_name,
            "source_tier": item.source_tier.value,
            "title": item.article.title,
            "is_independent": item.is_independent,
        }
        if item.article.published_at is not None:
            payload["published_at"] = item.article.published_at.isoformat()
        primary_sources.append(payload)
    return primary_sources


def _run_heuristic_tier1_analysis(
    event: PolicyEvent, items: list[EventContextItem]
) -> Tier1Analysis:
    countries = _weighted_countries(items, fallback=list(event.countries or []))
    policy_type = _infer_policy_type(event, items)
    issuing_body = _infer_issuing_body(items)
    effective_date = _infer_effective_date(items)
    keywords = _collect_keywords(items, policy_type)
    policy_status = _infer_policy_status(items)
    impact_rating, rating_reason = _infer_impact_rating(items, policy_type, effective_date)
    source_discrepancies = _detect_source_discrepancies(items)
    key_values = {
        "countries": [country.value for country in countries],
        "policy_type": policy_type.value,
        "policy_status": policy_status,
        "keywords": keywords,
        "source_count": len(items),
        "highest_source_tier": items[0].source_tier.value if items else None,
        "primary_sources": _build_primary_sources(items),
        "detected_values": _collect_detected_values(items),
        "issuing_body": issuing_body,
    }
    effective_date = _finalize_effective_date(
        effective_date,
        key_values=key_values,
        policy_status=policy_status,
    )
    summary_en = _build_summary_en(items, policy_type, issuing_body, effective_date, impact_rating)
    summary_zh = _build_summary_zh(
        countries,
        policy_type,
        issuing_body,
        effective_date,
        impact_rating,
        len(items),
        keywords,
    )
    return Tier1Analysis(
        countries=countries,
        policy_type=policy_type,
        issuing_body=issuing_body,
        summary_zh=summary_zh,
        summary_en=summary_en,
        impact_rating=impact_rating,
        rating_reason=rating_reason,
        key_values=key_values,
        effective_date=effective_date,
        source_discrepancies=source_discrepancies,
        provider="heuristic",
        used_fallback=True,
    )


def _tier2_country_label(countries: list[CountryCode]) -> str:
    return (
        "、".join(COUNTRY_NAMES_ZH.get(country, country.value) for country in countries)
        or "相关国家"
    )


def _tier2_action_focus(policy_type: PolicyType) -> str:
    if policy_type == PolicyType.TAX_CHANGE:
        return "税务申报、计费参数与财务测算"
    if policy_type == PolicyType.LICENSE_CHANGE:
        return "牌照范围、主体资质与续期安排"
    if policy_type in {PolicyType.AML_COMPLIANCE, PolicyType.CONSUMER_PROTECTION}:
        return "KYC/AML 流程、风控阈值与用户触达"
    if policy_type in {
        PolicyType.OPERATING_COMPLIANCE,
        PolicyType.ADVERTISING_RESTRICTION,
    }:
        return "运营流程、营销素材与渠道投放"
    if policy_type in {
        PolicyType.MARKET_ACCESS_RESTRICTION,
        PolicyType.ENFORCEMENT_PENALTY,
    }:
        return "市场准入、业务连续性与应急处置"
    return "内部合规规则与业务执行口径"


def _build_tier2_action_items(
    event: PolicyEvent,
    countries: list[CountryCode],
    policy_type: PolicyType,
) -> list[dict[str, str]]:
    source_count = max(1, int(event.source_count or 0))
    effective_date = (
        event.effective_date.isoformat() if event.effective_date is not None else "待进一步确认"
    )
    action_items: list[dict[str, str]] = [
        {
            "task": (
                f"复核 {effective_date} 生效安排与正式监管文本，"
                f"确认 {source_count} 个来源中的口径一致性。"
            ),
            "owner": "compliance",
            "priority": (
                "critical"
                if _coerce_impact_rating(event.impact_rating) == ImpactRating.CRITICAL
                else "high"
            ),
        },
        {
            "task": (
                f"围绕{_tier2_action_focus(policy_type)}完成影响评估，"
                f"并同步 {_tier2_country_label(countries)} 国家负责人。"
            ),
            "owner": "ops",
            "priority": "high",
        },
        {
            "task": "更新内部政策库、审批材料与通知模板，确保后续人工处置有统一依据。",
            "owner": "compliance",
            "priority": "high",
        },
    ]
    if event.source_discrepancies:
        action_items.append(
            {
                "task": "针对来源差异字段发起人工复核，锁定最终口径后再更新对外/对内结论。",
                "owner": "analyst",
                "priority": "high",
            }
        )
    return action_items[:ACTION_ITEMS_LIMIT]


def _build_tier2_impact_analysis(
    event: PolicyEvent,
    countries: list[CountryCode],
    policy_type: PolicyType,
    items: list[EventContextItem],
) -> str:
    country_label = _tier2_country_label(countries)
    issuing_body = event.issuing_body or "相关监管机构"
    effective_date = (
        event.effective_date.isoformat() if event.effective_date is not None else "待确认"
    )
    lead_source = items[0].source_name if items else "已收集来源"
    impact_label = IMPACT_LABELS_ZH.get(
        _coerce_impact_rating(event.impact_rating) or ImpactRating.MEDIUM,
        "中",
    )
    summary = _normalize_space(event.summary_zh or "") or "该事件已触发进一步合规分析。"
    return (
        f"{country_label} 市场出现{POLICY_TYPE_LABELS_ZH[policy_type]}信号，当前由 {issuing_body} "
        f"及 {max(1, int(event.source_count or 0))} 个关联来源支撑，主参考来源为 {lead_source}。"
        f"结合现有摘要“{summary}”，该事件被评为 {impact_label} 影响，"
        f"意味着业务需要在 {effective_date} "
        f"前完成规则确认、内部口径同步以及对关键运营流程的准备。"
    )[:IMPACT_ANALYSIS_MAX_LENGTH].rstrip()


def _build_tier2_risk_assessment(
    event: PolicyEvent,
    policy_type: PolicyType,
    items: list[EventContextItem],
) -> str:
    highest_source_tier = items[0].source_tier.value if items else "t4"
    risk_parts = [
        (
            f"该事件涉及{POLICY_TYPE_LABELS_ZH[policy_type]}，若处置延迟，可能带来规则误读、"
            "内部执行偏差或对关键业务参数调整不及时的风险。"
        ),
        f"当前最高来源等级为 {highest_source_tier}。",
    ]
    if event.source_discrepancies:
        risk_parts.append("现有来源间存在字段差异，需要在审批或知识库更新前完成人工收敛。")
    if bool(event.degraded_processing):
        risk_parts.append("链路已发生降级处理，建议优先补充官方原文或人工复核结论。")
    if _coerce_impact_rating(event.impact_rating) == ImpactRating.CRITICAL:
        risk_parts.append("由于影响评级为 critical，应按应急节奏推进通知、审批与后续补救。")
    return " ".join(risk_parts)[:RISK_ASSESSMENT_MAX_LENGTH].rstrip()


def _run_heuristic_tier2_analysis(
    event: PolicyEvent, items: list[EventContextItem]
) -> Tier2Analysis:
    countries = _weighted_countries(items, fallback=list(event.countries or []))
    policy_type = _coerce_policy_type(event.policy_type) or _infer_policy_type(event, items)
    return Tier2Analysis(
        action_items=_build_tier2_action_items(event, countries, policy_type),
        impact_analysis=_build_tier2_impact_analysis(event, countries, policy_type, items),
        risk_assessment=_build_tier2_risk_assessment(event, policy_type, items),
        provider="heuristic",
        used_fallback=True,
    )


def _build_llm_payload(event: PolicyEvent, items: list[EventContextItem]) -> dict[str, Any]:
    return {
        "event": {
            "id": str(event.id),
            "countries": [
                country.value if hasattr(country, "value") else str(country)
                for country in event.countries or []
            ],
            "policy_type": event.policy_type.value
            if hasattr(event.policy_type, "value")
            else event.policy_type,
            "current_state": event.current_state.value
            if hasattr(event.current_state, "value")
            else str(event.current_state),
            "revision_no": int(event.revision_no or 1),
            "source_count": int(event.source_count or 0),
            "highest_source_tier": (
                event.highest_source_tier.value
                if hasattr(event.highest_source_tier, "value")
                else event.highest_source_tier
            ),
        },
        "sources": [
            {
                "source_name": item.source_name,
                "source_base_url": item.source_base_url,
                "source_tier": item.source_tier.value,
                "title": item.article.title,
                "published_at": (
                    item.article.published_at.isoformat()
                    if item.article.published_at is not None
                    else None
                ),
                "countries": [country.value for country in item.article.countries or []],
                "event_type_hint": (
                    item.article.event_type_hint.value
                    if hasattr(item.article.event_type_hint, "value")
                    else item.article.event_type_hint
                ),
                "semantic_summary": item.article.semantic_summary,
                "semantic_keywords": list(item.article.semantic_keywords or []),
                "clean_text": item.article.clean_text[:2500],
            }
            for item in items
        ],
    }


def _build_tier2_llm_payload(event: PolicyEvent, items: list[EventContextItem]) -> dict[str, Any]:
    payload = _build_llm_payload(event, items)
    event_payload = dict(payload.get("event", {}))
    event_payload.update(
        {
            "summary_zh": event.summary_zh,
            "summary_en": event.summary_en,
            "impact_rating": (
                event.impact_rating.value
                if hasattr(event.impact_rating, "value")
                else event.impact_rating
            ),
            "effective_date": (
                event.effective_date.isoformat() if event.effective_date is not None else None
            ),
            "issuing_body": event.issuing_body,
            "source_discrepancies": list(event.source_discrepancies or []),
            "validation_result": dict(event.validation_result or {}),
        }
    )
    payload["event"] = event_payload
    return payload


def _analysis_from_provider_response(
    response: dict[str, Any],
    fallback: Tier1Analysis,
    *,
    provider_name: str | None = None,
) -> Tier1Analysis:
    used_fallback = False

    raw_countries = response.get("countries")
    provider_countries = []
    if isinstance(raw_countries, list):
        provider_countries = [
            country
            for country in (_coerce_country(value) for value in raw_countries)
            if country is not None
        ]
        provider_countries = _unique_countries(provider_countries)
    countries = provider_countries or fallback.countries
    if not isinstance(raw_countries, list) or not provider_countries:
        used_fallback = True
    elif len(provider_countries) != len(raw_countries):
        used_fallback = True

    raw_policy_type = response.get("policy_type")
    policy_type = _coerce_policy_type(raw_policy_type) or fallback.policy_type
    if _coerce_policy_type(raw_policy_type) is None:
        used_fallback = True

    raw_impact_rating = response.get("impact_rating")
    impact_rating = _coerce_impact_rating(raw_impact_rating) or fallback.impact_rating
    if _coerce_impact_rating(raw_impact_rating) is None:
        used_fallback = True

    raw_issuing_body = response.get("issuing_body")
    issuing_body = _coerce_text(raw_issuing_body, max_length=ISSUING_BODY_MAX_LENGTH)
    if issuing_body is None:
        issuing_body = fallback.issuing_body
        if raw_issuing_body is not None or fallback.issuing_body is not None:
            used_fallback = True
    elif len(_normalize_space(str(raw_issuing_body))) > ISSUING_BODY_MAX_LENGTH:
        used_fallback = True

    raw_summary_zh = response.get("summary_zh")
    summary_zh = _coerce_text(raw_summary_zh, max_length=SUMMARY_ZH_MAX_LENGTH)
    if summary_zh is None or len(summary_zh) < 20:
        summary_zh = fallback.summary_zh
        used_fallback = True
    elif len(_normalize_space(str(raw_summary_zh))) > SUMMARY_ZH_MAX_LENGTH:
        used_fallback = True

    raw_summary_en = response.get("summary_en")
    summary_en = _coerce_text(raw_summary_en, max_length=SUMMARY_EN_MAX_LENGTH)
    if summary_en is None:
        summary_en = fallback.summary_en
        if raw_summary_en is not None or fallback.summary_en is not None:
            used_fallback = True
    elif len(_normalize_space(str(raw_summary_en))) > SUMMARY_EN_MAX_LENGTH:
        used_fallback = True

    raw_rating_reason = response.get("rating_reason")
    rating_reason = _coerce_text(raw_rating_reason, max_length=RATING_REASON_MAX_LENGTH)
    if rating_reason is None or len(rating_reason) < 12:
        rating_reason = fallback.rating_reason
        used_fallback = True
    elif len(_normalize_space(str(raw_rating_reason))) > RATING_REASON_MAX_LENGTH:
        used_fallback = True

    effective_date_value = response.get("effective_date")
    parsed_effective_date: date | None = fallback.effective_date
    if isinstance(effective_date_value, str) and effective_date_value:
        parsed_effective_date = _parse_effective_date_token(effective_date_value)
        if parsed_effective_date is None:
            used_fallback = True
            parsed_effective_date = fallback.effective_date
    elif effective_date_value is not None:
        used_fallback = True

    key_values, key_values_repaired = _sanitize_key_values(
        response.get("key_values"),
        fallback=fallback.key_values,
        countries=countries,
        policy_type=policy_type,
        issuing_body=issuing_body,
    )
    parsed_effective_date = _finalize_effective_date(
        parsed_effective_date,
        key_values=key_values,
    )
    source_discrepancies, discrepancies_repaired = _sanitize_source_discrepancies(
        response.get("source_discrepancies"),
        fallback=fallback.source_discrepancies,
    )
    used_fallback = used_fallback or key_values_repaired or discrepancies_repaired

    return Tier1Analysis(
        countries=countries,
        policy_type=policy_type,
        issuing_body=issuing_body,
        summary_zh=summary_zh,
        summary_en=summary_en,
        impact_rating=impact_rating,
        rating_reason=rating_reason,
        key_values=key_values,
        effective_date=parsed_effective_date,
        source_discrepancies=source_discrepancies,
        provider=f"llm:{provider_name or get_settings().llm_provider}",
        used_fallback=used_fallback,
        degraded_processing=False,
    )


def _tier2_analysis_from_provider_response(
    response: dict[str, Any],
    fallback: Tier2Analysis,
    *,
    provider_name: str | None = None,
) -> Tier2Analysis:
    action_items, action_items_repaired = _sanitize_action_items(
        response.get("action_items"),
        fallback=fallback.action_items,
    )
    impact_analysis = _coerce_text(
        response.get("impact_analysis"),
        max_length=IMPACT_ANALYSIS_MAX_LENGTH,
    )
    risk_assessment = _coerce_text(
        response.get("risk_assessment"),
        max_length=RISK_ASSESSMENT_MAX_LENGTH,
    )

    used_fallback = action_items_repaired
    if impact_analysis is None or len(impact_analysis) < 40:
        impact_analysis = fallback.impact_analysis
        used_fallback = True
    if risk_assessment is None or len(risk_assessment) < 30:
        risk_assessment = fallback.risk_assessment
        used_fallback = True

    return Tier2Analysis(
        action_items=action_items,
        impact_analysis=impact_analysis,
        risk_assessment=risk_assessment,
        provider=f"llm:{provider_name or get_settings().llm_provider}",
        used_fallback=used_fallback,
        degraded_processing=False,
    )


def _resolve_tier1_analysis(event: PolicyEvent, items: list[EventContextItem]) -> Tier1Analysis:
    heuristic_analysis = _run_heuristic_tier1_analysis(event, items)
    settings = get_settings()
    if not settings.llm_api_key:
        return heuristic_analysis
    degraded_processing_enabled = bool(getattr(settings, "llm_degraded_processing_enabled", True))

    client = LLMClient()
    try:
        response = client.tier1_analysis(_build_llm_payload(event, items))
    except NotImplementedError:
        if not degraded_processing_enabled:
            raise
        logger.info(
            "analysis.tier1_provider_unavailable",
            event_id=str(event.id),
            provider=settings.llm_provider,
        )
        return replace(
            heuristic_analysis,
            degraded_processing=True,
            llm_call_metadata=dict(getattr(client, "last_call_metadata", {}) or {}),
        )
    except Exception as exc:  # pragma: no cover
        if not degraded_processing_enabled:
            raise
        logger.warning(
            "analysis.tier1_provider_failed",
            event_id=str(event.id),
            provider=settings.llm_provider,
            error=str(exc),
        )
        return replace(
            heuristic_analysis,
            degraded_processing=True,
            llm_call_metadata=dict(getattr(client, "last_call_metadata", {}) or {}),
        )

    if not isinstance(response, dict):
        if not degraded_processing_enabled:
            raise RuntimeError("Tier-1 provider returned invalid payload")
        logger.warning(
            "analysis.tier1_provider_invalid_payload",
            event_id=str(event.id),
            provider=settings.llm_provider,
        )
        return replace(
            heuristic_analysis,
            degraded_processing=True,
            llm_call_metadata=dict(getattr(client, "last_call_metadata", {}) or {}),
        )

    metadata = getattr(client, "last_call_metadata", {}) or {}
    provider_name = metadata.get("provider") or settings.llm_provider
    analysis = _analysis_from_provider_response(
        response,
        heuristic_analysis,
        provider_name=provider_name,
    )
    analysis.llm_call_metadata = dict(metadata)
    if metadata.get("used_fallback_provider"):
        logger.info(
            "analysis.tier1_provider_fallback_used",
            event_id=str(event.id),
            provider=provider_name,
        )
    if analysis.used_fallback:
        logger.info(
            "analysis.tier1_provider_repaired_output",
            event_id=str(event.id),
            provider=provider_name,
        )
    return analysis


def _resolve_tier2_analysis(event: PolicyEvent, items: list[EventContextItem]) -> Tier2Analysis:
    heuristic_analysis = _run_heuristic_tier2_analysis(event, items)
    settings = get_settings()
    if not settings.llm_api_key:
        return heuristic_analysis
    degraded_processing_enabled = bool(getattr(settings, "llm_degraded_processing_enabled", True))

    client = LLMClient()
    try:
        response = client.tier2_analysis(_build_tier2_llm_payload(event, items))
    except NotImplementedError:
        if not degraded_processing_enabled:
            raise
        logger.info(
            "analysis.tier2_provider_unavailable",
            event_id=str(event.id),
            provider=settings.llm_provider,
        )
        return replace(
            heuristic_analysis,
            degraded_processing=True,
            llm_call_metadata=dict(getattr(client, "last_call_metadata", {}) or {}),
        )
    except Exception as exc:  # pragma: no cover
        if not degraded_processing_enabled:
            raise
        logger.warning(
            "analysis.tier2_provider_failed",
            event_id=str(event.id),
            provider=settings.llm_provider,
            error=str(exc),
        )
        return replace(
            heuristic_analysis,
            degraded_processing=True,
            llm_call_metadata=dict(getattr(client, "last_call_metadata", {}) or {}),
        )

    if not isinstance(response, dict):
        if not degraded_processing_enabled:
            raise RuntimeError("Tier-2 provider returned invalid payload")
        logger.warning(
            "analysis.tier2_provider_invalid_payload",
            event_id=str(event.id),
            provider=settings.llm_provider,
        )
        return replace(
            heuristic_analysis,
            degraded_processing=True,
            llm_call_metadata=dict(getattr(client, "last_call_metadata", {}) or {}),
        )

    metadata = getattr(client, "last_call_metadata", {}) or {}
    provider_name = metadata.get("provider") or settings.llm_provider
    analysis = _tier2_analysis_from_provider_response(
        response,
        heuristic_analysis,
        provider_name=provider_name,
    )
    analysis.llm_call_metadata = dict(metadata)
    if metadata.get("used_fallback_provider"):
        logger.info(
            "analysis.tier2_provider_fallback_used",
            event_id=str(event.id),
            provider=provider_name,
        )
    if analysis.used_fallback:
        logger.info(
            "analysis.tier2_provider_repaired_output",
            event_id=str(event.id),
            provider=provider_name,
        )
    return analysis


def _build_validation_placeholder(
    analysis: Tier1Analysis, items: list[EventContextItem]
) -> dict[str, Any]:
    warnings: list[str] = []
    highest_source_tier = items[0].source_tier if items else SourceTier.T4
    if analysis.source_discrepancies:
        warnings.append("source_discrepancies_detected")
    if analysis.impact_rating in {
        ImpactRating.HIGH,
        ImpactRating.CRITICAL,
    } and highest_source_tier in {
        SourceTier.T3,
        SourceTier.T4,
    }:
        warnings.append("high_impact_low_authority_source")

    return {
        "status": "pending",
        "validator": "not_implemented",
        "warnings": warnings,
        "tier1": {
            "provider": analysis.provider,
            "used_fallback": analysis.used_fallback,
            "degraded_processing": analysis.degraded_processing,
            "completed_at": datetime.now(UTC).isoformat(),
            "source_count": len(items),
        },
    }


def analyze_event_record(session: Session, event_id: UUID) -> AnalyzeEventResult:
    event = session.get(PolicyEvent, event_id)
    if event is None:
        raise ValueError(f"Policy event not found: {event_id}")

    current_state = (
        event.current_state.value
        if hasattr(event.current_state, "value")
        else str(event.current_state)
    )
    if current_state not in ELIGIBLE_ANALYSIS_STATES:
        return AnalyzeEventResult(
            event_id=str(event.id),
            state=current_state,
            processing_tier=(
                event.processing_tier.value
                if hasattr(event.processing_tier, "value")
                else (str(event.processing_tier) if event.processing_tier is not None else None)
            ),
            impact_rating=(
                event.impact_rating.value
                if hasattr(event.impact_rating, "value")
                else (str(event.impact_rating) if event.impact_rating is not None else None)
            ),
            policy_type=(
                event.policy_type.value
                if hasattr(event.policy_type, "value")
                else (str(event.policy_type) if event.policy_type is not None else None)
            ),
            provider="none",
            used_fallback=False,
            source_count=int(event.source_count or 0),
            status="skipped",
        )

    items = _fetch_event_context(session, event.id)
    if not items:
        raise ValueError(f"Policy event has no linked articles: {event_id}")

    if current_state != EventState.ANALYZING_T1.value:
        event.current_state = EventState.ANALYZING_T1
        session.add(event)
        session.flush()
        record_state_transition(
            session,
            entity_type=EntityType.EVENT,
            entity_id=event.id,
            from_state=current_state,
            to_state=EventState.ANALYZING_T1.value,
            triggered_by="analysis_worker",
            reason="Start Tier-1 analysis",
        )

    analysis = _resolve_tier1_analysis(event, items)
    persist_llm_call_logs(
        session,
        entity_type=EntityType.EVENT,
        entity_id=event.id,
        call_type=LLMCallType.TIER1_ANALYSIS,
        metadata=analysis.llm_call_metadata,
    )
    event.countries = list(analysis.countries)
    event.policy_type = analysis.policy_type
    event.summary_zh = analysis.summary_zh
    event.summary_en = analysis.summary_en
    event.impact_rating = analysis.impact_rating
    event.original_rating = analysis.impact_rating
    event.rating_reason = analysis.rating_reason
    event.key_values = analysis.key_values
    event.effective_date = analysis.effective_date
    event.issuing_body = analysis.issuing_body
    event.source_discrepancies = analysis.source_discrepancies
    event.processing_tier = ProcessingTier.TIER1
    event.degraded_processing = bool(event.degraded_processing or analysis.degraded_processing)
    event.current_state = EventState.VALIDATING
    event.validation_result = _build_validation_placeholder(analysis, items)
    session.add(event)
    session.flush()

    record_state_transition(
        session,
        entity_type=EntityType.EVENT,
        entity_id=event.id,
        from_state=EventState.ANALYZING_T1.value,
        to_state=EventState.VALIDATING.value,
        triggered_by="analysis_worker",
        reason="Tier-1 analysis completed",
        metadata={
            "processing_tier": ProcessingTier.TIER1.value,
            "impact_rating": analysis.impact_rating.value,
            "provider": analysis.provider,
            "used_fallback": analysis.used_fallback,
            "degraded_processing": analysis.degraded_processing,
        },
    )

    enqueue_outbox_event(
        session,
        aggregate_type="policy_event",
        aggregate_id=event.id,
        event_name=POLICY_EVENT_TIER1_ANALYZED,
        payload={
            "event_id": str(event.id),
            "processing_tier": ProcessingTier.TIER1.value,
            "impact_rating": analysis.impact_rating.value,
            "policy_type": analysis.policy_type.value,
            "provider": analysis.provider,
            "used_fallback": analysis.used_fallback,
            "degraded_processing": analysis.degraded_processing,
        },
        idempotency_key=f"policy_event:{event.id}:{POLICY_EVENT_TIER1_ANALYZED}:{event.revision_no}",
    )
    session.commit()

    return AnalyzeEventResult(
        event_id=str(event.id),
        state=EventState.VALIDATING.value,
        processing_tier=ProcessingTier.TIER1.value,
        impact_rating=analysis.impact_rating.value,
        policy_type=analysis.policy_type.value,
        provider=analysis.provider,
        used_fallback=analysis.used_fallback,
        source_count=len(items),
        status="analyzed",
    )


def analyze_event_record_tier2(session: Session, event_id: UUID) -> Tier2AnalyzeResult:
    event = session.get(PolicyEvent, event_id)
    if event is None:
        raise ValueError(f"Policy event not found: {event_id}")
    settings = get_settings()

    current_state = (
        event.current_state.value
        if hasattr(event.current_state, "value")
        else str(event.current_state)
    )
    processing_tier = (
        event.processing_tier.value
        if hasattr(event.processing_tier, "value")
        else (str(event.processing_tier) if event.processing_tier is not None else None)
    )
    impact_rating = _coerce_impact_rating(event.impact_rating)
    existing_tier2 = {}
    if isinstance(event.validation_result, dict):
        tier2_payload = event.validation_result.get("tier2")
        if isinstance(tier2_payload, dict):
            existing_tier2 = dict(tier2_payload)

    if not bool(getattr(settings, "tier2_analysis_enabled", True)):
        return Tier2AnalyzeResult(
            event_id=str(event.id),
            state=current_state,
            processing_tier=processing_tier,
            provider=str(existing_tier2.get("provider") or "none"),
            used_fallback=bool(existing_tier2.get("used_fallback") or False),
            status="skipped",
            skip_reason="disabled_by_config",
        )

    if current_state not in TIER2_READY_STATES:
        return Tier2AnalyzeResult(
            event_id=str(event.id),
            state=current_state,
            processing_tier=processing_tier,
            provider=str(existing_tier2.get("provider") or "none"),
            used_fallback=bool(existing_tier2.get("used_fallback") or False),
            status="skipped",
            skip_reason="state_not_ready",
        )

    if impact_rating not in TIER2_TRIGGER_RATINGS:
        return Tier2AnalyzeResult(
            event_id=str(event.id),
            state=current_state,
            processing_tier=processing_tier,
            provider=str(existing_tier2.get("provider") or "none"),
            used_fallback=bool(existing_tier2.get("used_fallback") or False),
            status="skipped",
            skip_reason="rating_not_eligible",
        )

    if processing_tier == ProcessingTier.TIER2.value and (
        event.action_items or event.impact_analysis or event.risk_assessment
    ):
        return Tier2AnalyzeResult(
            event_id=str(event.id),
            state=current_state,
            processing_tier=processing_tier,
            provider=str(existing_tier2.get("provider") or "none"),
            used_fallback=bool(existing_tier2.get("used_fallback") or False),
            status="skipped",
            skip_reason="already_completed",
        )

    items = _fetch_event_context(session, event.id)
    if not items:
        raise ValueError(f"Policy event has no linked articles: {event_id}")

    resume_state = (
        EventState.NOTIFIED if current_state == EventState.NOTIFIED.value else EventState.VALIDATED
    )
    if current_state != EventState.ANALYZING_T2.value:
        event.current_state = EventState.ANALYZING_T2
        session.add(event)
        session.flush()
        record_state_transition(
            session,
            entity_type=EntityType.EVENT,
            entity_id=event.id,
            from_state=current_state,
            to_state=EventState.ANALYZING_T2.value,
            triggered_by="analysis_worker",
            reason="Start Tier-2 analysis",
        )

    analysis = _resolve_tier2_analysis(event, items)
    persist_llm_call_logs(
        session,
        entity_type=EntityType.EVENT,
        entity_id=event.id,
        call_type=LLMCallType.TIER2_ANALYSIS,
        metadata=analysis.llm_call_metadata,
    )

    validation_result = dict(event.validation_result or {})
    validation_result["tier2"] = {
        "provider": analysis.provider,
        "used_fallback": analysis.used_fallback,
        "degraded_processing": analysis.degraded_processing,
        "completed_at": datetime.now(UTC).isoformat(),
        "source_count": len(items),
    }

    event.action_items = list(analysis.action_items)
    event.impact_analysis = analysis.impact_analysis
    event.risk_assessment = analysis.risk_assessment
    event.processing_tier = ProcessingTier.TIER2
    event.degraded_processing = bool(event.degraded_processing or analysis.degraded_processing)
    event.validation_result = validation_result
    event.current_state = resume_state
    session.add(event)
    session.flush()

    record_state_transition(
        session,
        entity_type=EntityType.EVENT,
        entity_id=event.id,
        from_state=EventState.ANALYZING_T2.value,
        to_state=resume_state.value,
        triggered_by="analysis_worker",
        reason="Tier-2 analysis completed",
        metadata={
            "processing_tier": ProcessingTier.TIER2.value,
            "provider": analysis.provider,
            "used_fallback": analysis.used_fallback,
            "degraded_processing": analysis.degraded_processing,
        },
    )

    enqueue_outbox_event(
        session,
        aggregate_type="policy_event",
        aggregate_id=event.id,
        event_name=POLICY_EVENT_TIER2_ANALYZED,
        payload={
            "event_id": str(event.id),
            "processing_tier": ProcessingTier.TIER2.value,
            "impact_rating": (impact_rating.value if impact_rating is not None else None),
            "provider": analysis.provider,
            "used_fallback": analysis.used_fallback,
            "degraded_processing": analysis.degraded_processing,
        },
        idempotency_key=f"policy_event:{event.id}:{POLICY_EVENT_TIER2_ANALYZED}:{event.revision_no}",
    )
    enqueue_bitable_sync_request(
        session,
        event_id=event.id,
        trigger_event_name=POLICY_EVENT_TIER2_ANALYZED,
        trigger_idempotency_suffix=f"{event.revision_no}:tier2",
        payload={"processing_tier": ProcessingTier.TIER2.value},
    )
    session.commit()

    return Tier2AnalyzeResult(
        event_id=str(event.id),
        state=resume_state.value,
        processing_tier=ProcessingTier.TIER2.value,
        provider=analysis.provider,
        used_fallback=analysis.used_fallback,
        status="analyzed",
        skip_reason=None,
    )
