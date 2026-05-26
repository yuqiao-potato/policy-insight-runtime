from __future__ import annotations

import argparse
import json
import re
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from typing import Any
from uuid import UUID

import sqlalchemy as sa

from policy_insight.core.config import get_settings
from policy_insight.db.session import SessionLocal
from policy_insight.domain.enums import (
    CountryCode,
    EventState,
    FeedbackType,
    ImpactRating,
    KnowledgeValueType,
    PolicyType,
    SourceTier,
)
from policy_insight.integrations.lark import LarkClient, get_lark_runtime_status
from policy_insight.integrations.lark_delivery import (
    deliver_lark_card_to_targets,
    notification_delivery_targets,
)
from policy_insight.models.content import CleanedArticle, RawContent
from policy_insight.models.event import EventSource, PolicyEvent
from policy_insight.models.ops import OutboxEvent, UserFeedback
from policy_insight.models.source import Source
from policy_insight.services import daily_briefing_service
from policy_insight.services.agent_autonomy_service import (
    run_agent_self_heal,
    run_agent_self_improvement,
)
from policy_insight.services.agent_service import (
    count_agent_memories,
    get_agent_skill_registry_diagnostics,
    list_agent_memories,
    list_agent_skills,
    load_agent_route_policy,
    run_agent_query,
)
from policy_insight.services.approval_service import (
    get_approval_readiness,
    redeliver_lark_card_approval,
)
from policy_insight.services.bitable_multi_table_service import (
    backfill_multitable_sync,
    build_operator_record,
    build_timeline_records,
    clear_bitable_table,
    ensure_bitable_workspace,
    rebuild_bitable_tables,
    reconcile_multitable_sync,
)
from policy_insight.services.bitable_sync_request_service import enqueue_bitable_sync_request
from policy_insight.services.bitable_sync_service import (
    BITABLE_SYNC_EVENT_NAMES,
    deliver_bitable_sync_outbox_event,
    expected_bitable_fields,
    probe_bitable_schema,
    process_bitable_sync_outbox_batch,
    provision_bitable_schema,
)
from policy_insight.services.crawler_service import crawl_source_and_ingest
from policy_insight.services.event_date_policy import event_primary_source_published_at
from policy_insight.services.event_governance_service import (
    apply_false_positive_event_cleanup,
    preview_false_positive_event_cleanup,
)
from policy_insight.services.event_service import get_event_progress_graph
from policy_insight.services.harness_service import build_harness_snapshot
from policy_insight.services.knowledge_service import (
    count_knowledge_conflict_events,
    count_knowledge_entries,
    get_knowledge_conflict_summary,
    get_knowledge_conflict_trends,
    get_knowledge_conflict_workbench,
    list_knowledge_conflict_events,
    list_knowledge_entries,
)
from policy_insight.services.manual_audit_service import (
    count_manual_operation_audits,
    get_manual_operation_audit_summary,
    list_manual_operation_audits,
)
from policy_insight.services.policy_stats_service import get_policy_stats_snapshot
from policy_insight.services.qa_service import answer_policy_question, list_recent_qa_traces
from policy_insight.services.relevance_service import (
    COUNTRY_PATTERNS,
    GAMBLING_TERMS,
    POLICY_TERMS,
    country_pattern_matches,
    is_out_of_scope_foreign_article,
)
from policy_insight.services.review_service import get_review_queue_summary, get_review_workbench
from policy_insight.services.source_diagnostics_service import get_source_coverage_diagnostics
from policy_insight.services.source_seed_service import seed_default_sources

COUNTRY_LABELS = {
    CountryCode.NG: "尼日利亚",
    CountryCode.KE: "肯尼亚",
    CountryCode.TZ: "坦桑尼亚",
    CountryCode.UG: "乌干达",
}
POLICY_TYPE_LABELS = {
    PolicyType.LICENSE_CHANGE: "牌照调整",
    PolicyType.TAX_CHANGE: "税务调整",
    PolicyType.OPERATING_COMPLIANCE: "运营合规",
    PolicyType.ADVERTISING_RESTRICTION: "广告限制",
    PolicyType.CONSUMER_PROTECTION: "消费者保护",
    PolicyType.AML_COMPLIANCE: "反洗钱合规",
    PolicyType.MARKET_ACCESS_RESTRICTION: "市场准入限制",
    PolicyType.ENFORCEMENT_PENALTY: "执法处罚",
    PolicyType.OTHER: "其他",
}
IMPACT_LABELS = {
    ImpactRating.CRITICAL: "严重",
    ImpactRating.HIGH: "高",
    ImpactRating.MEDIUM: "中",
    ImpactRating.LOW: "低",
}
EVENT_STATES_FOR_LATEST = {
    EventState.VALIDATED.value,
    EventState.NOTIFIED.value,
    EventState.CONFIRMED.value,
}
LATEST_NEWS_MAX_ITEMS_PER_COUNTRY = 3
META_SUMMARY_RE = re.compile(
    r"综合\s*\d+\s*个来源判断|此事件属于|主要发布/牵头机构为|"
    r"Tier-1\s*影响评级|关键词包括|Issuing body:|Policy type:|Tier-1 impact:|Keywords include",
    re.IGNORECASE,
)
TRAILING_DOMAIN_RE = re.compile(
    r"(?:\s*[-–—|:]\s*|\s+)(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/[^\s]*)?\.?$",
    re.IGNORECASE,
)
LATEST_COUNTRY_ANCHOR_PATTERNS: dict[CountryCode, tuple[str, ...]] = {
    CountryCode.NG: (
        "nigeria",
        "nigerian",
        "abuja",
        "lagos",
        "尼日利亚",
        "national lottery regulatory commission",
        "nlrc",
        "lagos state lotteries and gaming authority",
        "lslga",
        "arcon",
    ),
    CountryCode.KE: (
        "kenya",
        "kenyan",
        "nairobi",
        "肯尼亚",
        "betting control and licensing board",
        "bclb",
        "kenya revenue authority",
        "kra",
    ),
    CountryCode.TZ: (
        "tanzania",
        "tanzanian",
        "dar es salaam",
        "dodoma",
        "坦桑尼亚",
        "gaming board of tanzania",
        "gbt",
    ),
    CountryCode.UG: (
        "uganda",
        "ugandan",
        "kampala",
        "乌干达",
        "national lotteries and gaming regulatory board",
        "nlgrb",
        "uganda gaming authority",
    ),
}
LATEST_ACTION_TERMS = (
    "issued",
    "announced",
    "approved",
    "adopted",
    "implemented",
    "effective",
    "takes effect",
    "came into force",
    "gazette",
    "gazetted",
    "directive",
    "notice",
    "requires operators",
    "must",
    "shall",
    "ban",
    "banned",
    "prohibit",
    "prohibited",
    "restrict",
    "restriction",
    "suspend",
    "suspended",
    "revoke",
    "revoked",
    "fine",
    "fined",
    "penalty",
    "penalties",
    "licensing",
    "license",
    "approval",
    "approvals",
    "tax rate",
    "levy",
    "compliance requirement",
    "responsible gambling",
    "player protection",
    "underage gambling",
    "minimum age",
)
LATEST_NEGATED_POLICY_PATTERNS = (
    "does not announce",
    "did not announce",
    "not announce",
    "未见明确新规",
    "未公布正式生效的新规",
    "不涉及博彩监管变化",
    "不涉及博彩",
    "without policy action",
    "without announcing",
)
LATEST_INFORMATIONAL_TERMS = (
    "summit",
    "conference",
    "forum",
    "seminar",
    "workshop",
    "panel discussion",
    "stakeholder engagement",
    "opens in",
    "charting",
    "opportunity",
    "market analysis",
    "market outlook",
    "social trend",
    "joblessness",
    "youth unemployment",
    "consumer trend",
    "lifestyle",
)
LATEST_ACTION_OVERRIDE_TERMS = (
    "mou",
    "memorandum of understanding",
    "signed",
    "effective april",
    "effective immediately",
    "takes effect",
    "came into force",
    "approved",
    "adopted",
    "implemented",
    "directive",
    "notice",
    "ban",
    "banned",
    "prohibit",
    "prohibited",
    "restrict",
    "restriction",
    "suspend",
    "suspended",
    "revoke",
    "revoked",
    "fine",
    "fined",
    "penalty",
    "licensing",
    "license",
    "tax",
    "levy",
    "responsible gambling",
    "underage gaming",
    "underage gambling",
    "minimum age",
)
LATEST_POLICY_CONTEXT_TERMS = (
    "regulation",
    "regulations",
    "rules",
    "rule",
    "public participation",
    "regulatory impact statement",
    "draft regulation",
    "draft regulations",
    "framework",
)


@dataclass(slots=True)
class LatestNewsItem:
    country: str
    country_label: str
    title: str | None
    summary: str | None
    source_name: str | None
    source_url: str | None
    published_at: str | None
    event_id: str
    policy_type: str | None
    policy_type_label: str | None
    impact_rating: str | None
    impact_rating_label: str | None
    status: str | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _enum_value(value: object) -> str | None:
    if value is None:
        return None
    enum_value = getattr(value, "value", None)
    if isinstance(enum_value, str):
        return enum_value
    return str(value)


def _country_from_value(value: object) -> CountryCode | None:
    normalized = _enum_value(value)
    if normalized is None:
        return None
    try:
        return CountryCode(normalized.upper())
    except ValueError:
        return None


def _country_arg(value: str) -> CountryCode:
    try:
        return CountryCode(value.strip().upper())
    except ValueError as exc:
        valid = ", ".join(item.value for item in CountryCode)
        message = f"invalid country '{value}', choose from: {valid}"
        raise argparse.ArgumentTypeError(message) from exc


def _event_state_arg(value: str) -> EventState:
    try:
        return EventState(value.strip())
    except ValueError as exc:
        valid = ", ".join(item.value for item in EventState)
        raise argparse.ArgumentTypeError(f"invalid state '{value}', choose from: {valid}") from exc


def _impact_rating_arg(value: str) -> ImpactRating:
    try:
        return ImpactRating(value.strip())
    except ValueError as exc:
        valid = ", ".join(item.value for item in ImpactRating)
        raise argparse.ArgumentTypeError(f"invalid impact '{value}', choose from: {valid}") from exc


def _policy_type_arg(value: str) -> PolicyType:
    try:
        return PolicyType(value.strip())
    except ValueError as exc:
        valid = ", ".join(item.value for item in PolicyType)
        raise argparse.ArgumentTypeError(
            f"invalid policy type '{value}', choose from: {valid}"
        ) from exc


def _uuid_arg(value: str) -> UUID:
    try:
        return UUID(value.strip())
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid uuid '{value}'") from exc


def _date_arg(value: str) -> date:
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid date '{value}', expected YYYY-MM-DD") from exc


def _feedback_type_arg(value: str) -> FeedbackType:
    try:
        return FeedbackType(value.strip())
    except ValueError as exc:
        valid = ", ".join(item.value for item in FeedbackType)
        raise argparse.ArgumentTypeError(
            f"invalid feedback type '{value}', choose from: {valid}"
        ) from exc


def _knowledge_value_type_arg(value: str) -> KnowledgeValueType:
    try:
        return KnowledgeValueType(value.strip())
    except ValueError as exc:
        valid = ", ".join(item.value for item in KnowledgeValueType)
        raise argparse.ArgumentTypeError(
            f"invalid knowledge value type '{value}', choose from: {valid}"
        ) from exc


def _country_label(country: CountryCode) -> str:
    return COUNTRY_LABELS.get(country, country.value)


def _policy_type_label(value: object) -> str | None:
    normalized = _enum_value(value)
    if normalized is None:
        return None
    try:
        return POLICY_TYPE_LABELS[PolicyType(normalized)]
    except ValueError:
        return normalized


def _impact_rating_label(value: object) -> str | None:
    normalized = _enum_value(value)
    if normalized is None:
        return None
    try:
        return IMPACT_LABELS[ImpactRating(normalized)]
    except ValueError:
        return normalized


def _format_datetime(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime("%Y-%m-%d")


def _truncate(value: str | None, *, max_length: int = 220) -> str | None:
    if value is None:
        return None
    text = " ".join(value.split())
    if len(text) <= max_length:
        return text
    return text[: max_length - 1].rstrip() + "…"


def _strip_trailing_source_noise(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split()).strip()
    if not cleaned:
        return None
    stripped = TRAILING_DOMAIN_RE.sub("", cleaned).strip(" -–—|:")
    return stripped or cleaned


def _normalize_latest_text(value: str | None) -> str:
    cleaned = _strip_trailing_source_noise(value)
    if not cleaned:
        return ""
    normalized = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", cleaned.lower())
    return normalized


def _clean_latest_title(value: str | None) -> str | None:
    cleaned = _strip_trailing_source_noise(value)
    if not cleaned:
        return None
    return _truncate(cleaned, max_length=120)


def _contains_country_signal(text: str | None, country: CountryCode) -> bool:
    raw = " ".join(str(text or "").split()).strip()
    if not raw:
        return False
    lowered = raw.lower()
    normalized = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", lowered).strip()
    if not normalized:
        return False
    for pattern in COUNTRY_PATTERNS.get(country, ()):
        normalized_pattern = re.sub(
            r"[^0-9a-z\u4e00-\u9fff]+",
            " ",
            str(pattern).lower(),
        ).strip()
        if not normalized_pattern or not country_pattern_matches(normalized, normalized_pattern):
            continue
        if pattern.isascii():
            escaped = re.escape(pattern.lower())
            negated_pattern = re.compile(
                rf"(?:did\s+not|does\s+not|not|without)\s+(?:\w+\s+){{0,6}}{escaped}"
            )
            if negated_pattern.search(lowered):
                continue
        return True
    return False


def _contains_latest_country_anchor(text: str | None, country: CountryCode) -> bool:
    raw = " ".join(str(text or "").split()).strip()
    if not raw:
        return False
    lowered = raw.lower()
    normalized = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", lowered).strip()
    if not normalized:
        return False
    for pattern in LATEST_COUNTRY_ANCHOR_PATTERNS.get(country, ()):
        normalized_pattern = re.sub(
            r"[^0-9a-z\u4e00-\u9fff]+",
            " ",
            str(pattern).lower(),
        ).strip()
        if not normalized_pattern or not country_pattern_matches(normalized, normalized_pattern):
            continue
        if pattern.isascii():
            escaped = re.escape(pattern.lower())
            negated_pattern = re.compile(
                rf"(?:did\s+not|does\s+not|not|without)\s+(?:\w+\s+){{0,6}}{escaped}"
            )
            if negated_pattern.search(lowered):
                continue
        return True
    return False


def _format_lark_link(url: str, *, label: str = "查看原文") -> str:
    normalized = url.strip()
    return f"[{label}]({normalized})"


def _latest_news_overview(items: list[LatestNewsItem]) -> str:
    if not items:
        return "业务总结与洞察：当前没有可发送的最新博彩政策动态。"
    countries = "、".join(dict.fromkeys(item.country_label for item in items if item.country_label))
    policy_labels = "、".join(
        dict.fromkeys(item.policy_type_label for item in items if item.policy_type_label)
    )
    high_impact_count = sum(
        1 for item in items if (item.impact_rating or "").lower() in {"high", "critical"}
    )
    status_terms: list[str] = []
    policy_values = {str(item.policy_type or "").lower() for item in items}
    if any(value in {"license_change"} for value in policy_values):
        status_terms.append("牌照与准入规则仍在调整")
    if any(value in {"tax_change"} for value in policy_values):
        status_terms.append("税务口径需要持续跟踪")
    if any(value in {"advertising_restriction"} for value in policy_values):
        status_terms.append("广告投放合规继续收紧")
    if any(
        value in {"operating_compliance", "aml_compliance", "consumer_protection"}
        for value in policy_values
    ):
        status_terms.append("运营合规与消费者保护要求上升")
    parts = [f"业务总结与洞察：本期共 {len(items)} 条动态"]
    if countries:
        parts.append(f"覆盖{countries}")
    if policy_labels:
        parts.append(f"重点集中在{policy_labels}")
    if high_impact_count:
        parts.append(f"高影响事件 {high_impact_count} 条")
    overview = "，".join(parts) + "。"
    if status_terms:
        overview += "整体看，" + "；".join(status_terms[:3]) + "。"
    return overview


def build_daily_briefing_from_latest_items(
    *,
    items: list[LatestNewsItem],
    coverage_rows: list[object],
    settings: object | None = None,
) -> daily_briefing_service.DailyBriefing:
    coverage: dict[str, daily_briefing_service.CountryCoverageSummary] = {}
    for row in coverage_rows:
        country = str(getattr(row, "country", "")).strip().upper()
        if not country:
            continue
        coverage[country] = daily_briefing_service.CountryCoverageSummary(
            country=country,
            regulator_count=int(getattr(row, "regulator_sources", 0) or 0),
            government_count=int(getattr(row, "government_sources", 0) or 0),
            tax_count=int(getattr(row, "tax_sources", 0) or 0),
            media_count=int(getattr(row, "media_sources", 0) or 0),
            fallback_count=int(getattr(row, "fallback_sources", 0) or 0),
        )
    return daily_briefing_service.build_daily_briefing(
        items=[item.to_dict() for item in items],
        coverage=coverage,
        settings=settings,
    )


def _clean_latest_summary(value: str | None) -> str | None:
    if value is None:
        return None
    raw = " ".join(value.split()).strip()
    if not raw:
        return None
    raw = re.sub(r"\bIssuing body:.*$", "", raw, flags=re.IGNORECASE).strip()
    raw = re.sub(r"\bPolicy type:.*$", "", raw, flags=re.IGNORECASE).strip()
    raw = re.sub(r"\bTier-1 impact:.*$", "", raw, flags=re.IGNORECASE).strip()
    raw = re.sub(r"\bKeywords include.*$", "", raw, flags=re.IGNORECASE).strip()
    segments = re.split(r"(?<=[；;。!?])\s*|(?<=\.)\s+", raw)
    kept = [
        segment.strip("；;。 ")
        for segment in segments
        if segment.strip() and not META_SUMMARY_RE.search(segment)
    ]
    cleaned = " ".join(segment for segment in kept if segment).strip()
    if not cleaned and not META_SUMMARY_RE.search(raw):
        cleaned = raw
    if not cleaned:
        return None
    cleaned = _strip_trailing_source_noise(cleaned) or cleaned
    suffix = "" if cleaned.endswith(("。", "！", "？", ".", "!", "?")) else "。"
    return _truncate(f"{cleaned}{suffix}")


def _is_title_like_summary(summary: str | None, article: CleanedArticle) -> bool:
    normalized_summary = _normalize_latest_text(summary)
    if not normalized_summary:
        return False
    normalized_title = _normalize_latest_text(article.title)
    if normalized_title and normalized_summary == normalized_title:
        return True

    normalized_clean_text = _normalize_latest_text(getattr(article, "clean_text", None))
    if normalized_clean_text and normalized_summary == normalized_clean_text:
        return True

    normalized_semantic_summary = _normalize_latest_text(article.semantic_summary)
    if (
        normalized_semantic_summary
        and normalized_title
        and normalized_semantic_summary == normalized_title
        and normalized_summary == normalized_semantic_summary
    ):
        return True
    return False


def _fallback_latest_summary(
    country: CountryCode,
    event: PolicyEvent,
    article: CleanedArticle,
) -> str | None:
    title = _clean_latest_title(article.title)
    if not title:
        return None
    title = title.rstrip("。.!?；;")
    policy_label = _policy_type_label(event.policy_type) or "博彩动态"
    return _truncate(f"{_country_label(country)}最新{policy_label}动态：{title}。")


def _event_summary_for_latest(
    country: CountryCode,
    event: PolicyEvent,
    article: CleanedArticle,
) -> str | None:
    for candidate in (event.summary_zh, event.summary_en, article.semantic_summary):
        summary = _clean_latest_summary(candidate)
        if summary and not _is_title_like_summary(summary, article):
            return summary
    return _fallback_latest_summary(country, event, article)


def _latest_country_scope_text(
    event: PolicyEvent,
    article: CleanedArticle,
    source: Source | Any,
) -> str:
    parts = [
        article.title,
        event.summary_zh,
        event.summary_en,
        article.semantic_summary,
        (article.clean_text or "")[:320],
        getattr(source, "name", None),
    ]
    return "\n".join(part.strip() for part in parts if isinstance(part, str) and part.strip())


def _is_latest_item_country_consistent(
    country: CountryCode,
    event: PolicyEvent,
    article: CleanedArticle,
    source: Source | Any,
) -> bool:
    scope_text = _latest_country_scope_text(event, article, source)
    if is_out_of_scope_foreign_article(scope_text):
        return False
    if _contains_latest_country_anchor(scope_text, country):
        return True
    if any(
        other_country != country and _contains_latest_country_anchor(scope_text, other_country)
        for other_country in CountryCode
    ):
        return False
    return False


def _is_low_value_policy_event(event: PolicyEvent) -> bool:
    policy_type = _enum_value(event.policy_type)
    impact_rating = _enum_value(event.impact_rating)
    return policy_type == PolicyType.OTHER.value and impact_rating == ImpactRating.LOW.value


def _latest_item_reference_datetime(
    event: PolicyEvent,
    article: CleanedArticle,
) -> datetime | None:
    for candidate in (
        article.published_at,
        event_primary_source_published_at(event),
    ):
        if candidate is None:
            continue
        if candidate.tzinfo is None:
            return candidate.replace(tzinfo=UTC)
        return candidate.astimezone(UTC)
    return None


def _latest_item_is_notification_suppressed(event: PolicyEvent) -> bool:
    validation_result = getattr(event, "validation_result", None)
    if not isinstance(validation_result, dict):
        return False
    if validation_result.get("notification_suppressed") is True:
        return True
    review_reasons = validation_result.get("review_reasons")
    if not isinstance(review_reasons, list):
        return False
    normalized = {str(item).strip() for item in review_reasons if str(item).strip()}
    return bool(
        {
            "historical_first_ingest_notification_suppressed",
            "historical_cross_year_notification_suppressed",
        }
        & normalized
    )


def _is_latest_item_recent(
    event: PolicyEvent,
    article: CleanedArticle,
) -> bool:
    reference_at = _latest_item_reference_datetime(event, article)
    if reference_at is None:
        return False
    settings = get_settings()
    max_age_days = max(
        1,
        int(
            getattr(
                settings,
                "latest_news_max_age_days",
                getattr(settings, "notification_new_event_max_age_days", 30),
            )
            or 30
        ),
    )
    return reference_at >= datetime.now(UTC) - timedelta(days=max_age_days)


def _latest_item_scope_text(event: PolicyEvent, article: CleanedArticle) -> str:
    parts = [
        article.title,
        event.summary_zh,
        event.summary_en,
        article.semantic_summary,
        getattr(article, "clean_text", None),
    ]
    return "\n".join(part.strip() for part in parts if isinstance(part, str) and part.strip())


def _contains_any_normalized_term(text: str, terms: tuple[str, ...]) -> bool:
    normalized = text.lower()
    return any(_term_present(normalized, term) for term in terms)


@lru_cache(maxsize=512)
def _term_regex(term: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![a-z]){re.escape(term.lower())}(?![a-z])")


def _term_present(text: str, term: str) -> bool:
    return _term_regex(term).search(text) is not None


def _latest_item_article_scope_text(article: CleanedArticle) -> str:
    parts = [
        article.title,
        article.semantic_summary,
        getattr(article, "clean_text", None),
    ]
    return "\n".join(part.strip() for part in parts if isinstance(part, str) and part.strip())


def _is_latest_item_gambling_relevant(
    event: PolicyEvent,
    article: CleanedArticle,
) -> bool:
    scope_text = _latest_item_article_scope_text(article).lower()
    if not _contains_any_normalized_term(scope_text, GAMBLING_TERMS):
        return False
    if not _contains_any_normalized_term(
        scope_text,
        (
            POLICY_TERMS
            + LATEST_ACTION_TERMS
            + LATEST_ACTION_OVERRIDE_TERMS
            + LATEST_POLICY_CONTEXT_TERMS
        ),
    ):
        return False
    source_tier = getattr(article, "source_tier", None)
    if source_tier == SourceTier.T1:
        return True
    if _contains_any_normalized_term(scope_text, LATEST_NEGATED_POLICY_PATTERNS):
        return False
    return True


def _latest_item_bool_key(event: PolicyEvent, key: str) -> bool | None:
    key_values = getattr(event, "key_values", None)
    if not isinstance(key_values, dict):
        return None
    value = key_values.get(key)
    if isinstance(value, bool):
        return value
    return None


def _latest_item_text_key(event: PolicyEvent, key: str) -> str | None:
    key_values = getattr(event, "key_values", None)
    if not isinstance(key_values, dict):
        return None
    value = key_values.get(key)
    if value is None:
        return None
    text = str(value).strip().lower()
    return text or None


def _is_latest_item_policy_change_worthy(
    event: PolicyEvent,
    article: CleanedArticle,
) -> bool:
    article_text = _latest_item_article_scope_text(article).lower()
    full_text = _latest_item_scope_text(event, article).lower()
    source_tier = getattr(article, "source_tier", None)
    formal_measure_announced = _latest_item_bool_key(event, "formal_measure_announced")
    official_policy_announced = _latest_item_bool_key(event, "official_policy_announced")
    policy_status = _latest_item_text_key(event, "policy_status")
    impact_rating = _enum_value(event.impact_rating)
    has_action_marker = _contains_any_normalized_term(
        full_text,
        LATEST_ACTION_TERMS + LATEST_ACTION_OVERRIDE_TERMS,
    )
    has_informational_noise = _contains_any_normalized_term(
        article_text,
        LATEST_INFORMATIONAL_TERMS,
    )

    if official_policy_announced is False:
        return False
    if formal_measure_announced is False:
        if source_tier in {SourceTier.T3, SourceTier.T4}:
            return False
        if not has_action_marker:
            return False
    if (
        policy_status == "reported"
        and impact_rating == ImpactRating.LOW.value
        and not has_action_marker
    ):
        return False
    if source_tier in {SourceTier.T3, SourceTier.T4}:
        if has_informational_noise and not has_action_marker:
            return False
        if policy_status in {"reported", "proposal_or_review"} and not has_action_marker:
            return False
    return True


def _event_state_allowed(event: PolicyEvent) -> bool:
    if _latest_item_is_notification_suppressed(event):
        return False
    state = _enum_value(event.current_state)
    return state in EVENT_STATES_FOR_LATEST


def _item_from_row(
    *,
    country: CountryCode,
    event: PolicyEvent,
    article: CleanedArticle,
    raw_content: RawContent,
    source: Source,
) -> LatestNewsItem:
    return LatestNewsItem(
        country=country.value,
        country_label=_country_label(country),
        title=_clean_latest_title(article.title),
        summary=_event_summary_for_latest(country, event, article),
        source_name=source.name,
        source_url=raw_content.url,
        published_at=_format_datetime(article.published_at),
        event_id=str(event.id),
        policy_type=_enum_value(event.policy_type),
        policy_type_label=_policy_type_label(event.policy_type),
        impact_rating=_enum_value(event.impact_rating),
        impact_rating_label=_impact_rating_label(event.impact_rating),
        status=_enum_value(event.current_state),
    )


def _impact_rank(value: object) -> int:
    normalized = (_enum_value(value) or "").lower()
    return {
        ImpactRating.CRITICAL.value: 4,
        ImpactRating.HIGH.value: 3,
        ImpactRating.MEDIUM.value: 2,
        ImpactRating.LOW.value: 1,
    }.get(normalized, 0)


def _policy_priority_rank(value: object) -> int:
    normalized = (_enum_value(value) or "").lower()
    return {
        PolicyType.MARKET_ACCESS_RESTRICTION.value: 8,
        PolicyType.ENFORCEMENT_PENALTY.value: 7,
        PolicyType.LICENSE_CHANGE.value: 6,
        PolicyType.TAX_CHANGE.value: 5,
        PolicyType.OPERATING_COMPLIANCE.value: 4,
        PolicyType.ADVERTISING_RESTRICTION.value: 3,
        PolicyType.CONSUMER_PROTECTION.value: 2,
        PolicyType.AML_COMPLIANCE.value: 1,
        PolicyType.OTHER.value: 0,
    }.get(normalized, 0)


def _latest_item_rank(
    event: PolicyEvent,
    article: CleanedArticle,
    item: LatestNewsItem,
) -> tuple[float, int, int, str]:
    reference_at = _latest_item_reference_datetime(event, article)
    published_rank = reference_at.timestamp() if reference_at is not None else 0.0
    return (
        published_rank,
        _impact_rank(event.impact_rating),
        _policy_priority_rank(event.policy_type),
        str(item.event_id),
    )


def find_latest_news_items(
    session: Any,
    *,
    countries: list[CountryCode] | None = None,
    policy_first: bool = True,
    scan_limit: int = 500,
    total_scan_limit: int | None = None,
    per_country_limit: int = LATEST_NEWS_MAX_ITEMS_PER_COUNTRY,
) -> list[LatestNewsItem]:
    requested = set(countries or list(CountryCode))
    strict: dict[CountryCode, list[tuple[tuple[float, int, int, str], LatestNewsItem]]] = {}
    fallback: dict[CountryCode, list[tuple[tuple[float, int, int, str], LatestNewsItem]]] = {}
    seen_event_by_country: set[tuple[CountryCode, str]] = set()
    page_size = max(1, scan_limit)
    per_country_limit = max(1, per_country_limit)
    remaining_scan = max(1, total_scan_limit) if total_scan_limit is not None else None
    offset = 0
    def _effective_count(country: CountryCode) -> int:
        if strict.get(country):
            return len(strict[country])
        return len(fallback.get(country, []))

    while not requested or any(
        _effective_count(country) < per_country_limit for country in requested
    ):
        if remaining_scan is not None and remaining_scan <= 0:
            break
        current_page_size = page_size if remaining_scan is None else min(page_size, remaining_scan)
        stmt = (
            sa.select(PolicyEvent, CleanedArticle, RawContent, Source)
            .join(EventSource, EventSource.event_id == PolicyEvent.id)
            .join(CleanedArticle, CleanedArticle.id == EventSource.article_id)
            .join(RawContent, RawContent.id == CleanedArticle.raw_content_id)
            .join(Source, Source.id == EventSource.source_id)
            .where(PolicyEvent.deleted_at.is_(None))
            .where(CleanedArticle.deleted_at.is_(None))
            .order_by(CleanedArticle.published_at.desc().nullslast(), PolicyEvent.updated_at.desc())
            .limit(current_page_size)
            .offset(offset)
        )
        rows = session.execute(stmt).all()
        if not rows:
            break
        offset += len(rows)
        if remaining_scan is not None:
            remaining_scan -= len(rows)
        for event, article, raw_content, source in rows:
            if not _event_state_allowed(event):
                continue
            if not _is_latest_item_recent(event, article):
                continue
            if not _is_latest_item_gambling_relevant(event, article):
                continue
            if not _is_latest_item_policy_change_worthy(event, article):
                continue
            event_id = str(event.id)
            for raw_country in event.countries or []:
                country = _country_from_value(raw_country)
                if country is None or country not in requested:
                    continue
                if not _is_latest_item_country_consistent(country, event, article, source):
                    continue
                key = (country, event_id)
                if key in seen_event_by_country:
                    continue
                seen_event_by_country.add(key)
                item = _item_from_row(
                    country=country,
                    event=event,
                    article=article,
                    raw_content=raw_content,
                    source=source,
                )
                rank = _latest_item_rank(event, article, item)
                fallback.setdefault(country, []).append((rank, item))
                if not policy_first or not _is_low_value_policy_event(event):
                    strict.setdefault(country, []).append((rank, item))
        if len(rows) < current_page_size:
            break
    items = []
    for country in sorted(requested, key=lambda item: item.value):
        ranked_items = strict.get(country) or fallback.get(country) or []
        ranked_items.sort(key=lambda entry: entry[0], reverse=True)
        items.extend(item for _, item in ranked_items[:per_country_limit])
    return items


def _country_code_label(value: str) -> str:
    try:
        return COUNTRY_LABELS[CountryCode(value)]
    except ValueError:
        return value


def build_latest_news_card(
    briefing: daily_briefing_service.DailyBriefing,
    *,
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    generated_at = generated_at or datetime.now(UTC)
    elements: list[dict[str, Any]] = []
    if briefing.is_empty:
        elements.append(
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": briefing.overview},
            }
        )
    for index, country in enumerate(briefing.countries):
        if index > 0:
            elements.append({"tag": "hr"})
        content_lines = [country.country_label]
        content_lines.append(f"关键变化：{country.key_change}")
        content_lines.append(f"为什么重要：{country.why_it_matters}")
        content_lines.append(f"业务影响：{country.business_impact}")
        content_lines.append("后续观察点：")
        content_lines.extend(f"- {watchpoint}" for watchpoint in country.next_watchpoints)
        if country.confidence_reason:
            content_lines.append(f"置信度说明：{country.confidence_reason}")
        elements.append(
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": "\n".join(content_lines)},
            }
        )
    focus_labels = "、".join(_country_code_label(item) for item in briefing.focus_countries) or "无"
    watch_labels = "、".join(_country_code_label(item) for item in briefing.watch_countries) or "无"
    elements.append(
        {
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": "\n".join(
                    [
                        f"重点国家：{focus_labels}",
                        f"观察国家：{watch_labels}",
                        f"总体判断：{briefing.overview}",
                    ]
                ),
            },
        }
    )
    footer = generated_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
    elements.append(
        {
            "tag": "note",
            "elements": [{"tag": "plain_text", "content": f"生成时间：{footer}"}],
        }
    )
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "blue",
            "title": {"tag": "plain_text", "content": briefing.title},
        },
        "elements": elements,
    }


def format_latest_news_text(briefing: daily_briefing_service.DailyBriefing) -> str:
    lines: list[str] = [briefing.title]
    if briefing.is_empty:
        lines.append(briefing.overview)
    for country in briefing.countries:
        lines.append("")
        lines.append(country.country_label)
        lines.append(f"关键变化：{country.key_change}")
        lines.append(f"为什么重要：{country.why_it_matters}")
        lines.append(f"业务影响：{country.business_impact}")
        lines.append("后续观察点：")
        lines.extend(f"- {watchpoint}" for watchpoint in country.next_watchpoints)
        if country.confidence_reason:
            lines.append(f"置信度说明：{country.confidence_reason}")
    focus_labels = "、".join(_country_code_label(item) for item in briefing.focus_countries) or "无"
    watch_labels = "、".join(_country_code_label(item) for item in briefing.watch_countries) or "无"
    lines.append("")
    lines.append(f"重点国家：{focus_labels}")
    lines.append(f"观察国家：{watch_labels}")
    lines.append(f"总体判断：{briefing.overview}")
    return "\n".join(lines).rstrip()


def _default_lark_chat_id() -> str | None:
    for target in _default_lark_targets():
        if target.startswith("oc_"):
            return target
    return None


def _default_lark_targets() -> list[str]:
    settings = get_settings()
    target_groups = [
        getattr(settings, "notification_group_default_targets", []),
        getattr(settings, "notification_group_high_targets", []),
        getattr(settings, "notification_group_critical_targets", []),
        settings.notification_default_targets,
        settings.notification_high_targets,
        settings.notification_critical_targets,
    ]
    for targets in target_groups:
        normalized = [
            str(target).strip()
            for target in list(targets or [])
            if isinstance(target, str) and str(target).strip()
        ]
        if normalized:
            return normalized
    return []


def _find_source(session: Any, identifier: str) -> Source:
    normalized = identifier.strip()
    if not normalized:
        raise ValueError("source identifier is required")
    try:
        source_id = UUID(normalized)
    except ValueError:
        source_id = None
    if source_id is not None:
        source = session.get(Source, source_id)
        if source is not None:
            return source
    source = session.execute(
        sa.select(Source).where(sa.func.lower(Source.name) == normalized.lower())
    ).scalar_one_or_none()
    if source is not None:
        return source
    matches = (
        session.execute(
            sa.select(Source)
            .where(Source.name.ilike(f"%{normalized}%"))
            .order_by(Source.name.asc())
        )
        .scalars()
        .all()
    )
    if len(matches) == 1:
        return matches[0]
    if matches:
        names = ", ".join(source.name for source in matches[:8])
        raise ValueError(f"source identifier is ambiguous, matches: {names}")
    raise ValueError(f"source not found: {identifier}")


def _print_payload(payload: Any, *, json_only: bool = False) -> None:
    if json_only:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        return
    if isinstance(payload, str):
        print(payload)
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run(
        "policy_insight.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
    )
    return 0


def _cmd_seed_sources(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        result = seed_default_sources(session, force_update=args.force)
        session.commit()
    _print_payload(
        {
            "created": result.created_count,
            "updated": result.updated_count,
            "unchanged": result.unchanged_count,
            "source_ids": result.source_ids,
        },
        json_only=args.json,
    )
    return 0


def _cmd_crawl_source(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        source = _find_source(session, args.source)
        result = crawl_source_and_ingest(session, source.id)
    _print_payload(result.to_dict(), json_only=args.json)
    return 0


def _cmd_qa(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        result = answer_policy_question(
            session,
            query=args.query,
            countries=args.country,
            limit=args.limit,
        )
    payload = result.to_dict()
    if args.json:
        _print_payload(payload, json_only=True)
    else:
        print(result.answer)
    return 0


def _cmd_latest(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        items = find_latest_news_items(
            session,
            countries=args.country,
            policy_first=not args.include_low_value,
            scan_limit=args.scan_limit,
            total_scan_limit=args.scan_limit,
        )
        source_coverage = get_source_coverage_diagnostics(session)
        briefing = build_daily_briefing_from_latest_items(
            items=items,
            coverage_rows=list(source_coverage.countries),
            settings=get_settings(),
        )
    if args.send_lark:
        target_ids = [args.chat_id] if args.chat_id else _default_lark_targets()
        if not target_ids:
            raise ValueError("No Lark target provided and no notification targets configured")
        deliveries = deliver_lark_card_to_targets(
            card=build_latest_news_card(briefing),
            targets=notification_delivery_targets(target_ids),
            client=LarkClient(),
        )
        primary_delivery = deliveries[0] if deliveries else {}
        primary_chat_id = next(
            (
                str(item.get("target_id") or "")
                for item in deliveries
                if str(item.get("receive_id_type") or "") == "chat_id"
            ),
            None,
        )
        payload = {
            "sent": True,
            "chat_id": primary_chat_id,
            "message_id": primary_delivery.get("message_id"),
            "request_id": primary_delivery.get("request_id"),
            "status_code": primary_delivery.get("status_code"),
            "target_ids": list(target_ids),
            "response_refs": [
                str(item.get("message_id") or item.get("target_id") or "")
                for item in deliveries
                if str(item.get("message_id") or item.get("target_id") or "").strip()
            ],
            "deliveries": list(deliveries),
            "items": [item.to_dict() for item in items],
            "briefing": briefing.to_dict(),
        }
        _print_payload(payload, json_only=args.json)
        return 0
    if args.json:
        _print_payload(
            {
                "items": [item.to_dict() for item in items],
                "briefing": briefing.to_dict(),
            },
            json_only=True,
        )
    else:
        print(format_latest_news_text(briefing))
    return 0


def _cmd_latest_daily_push(args: argparse.Namespace) -> int:
    from policy_insight.services.latest_news_push_service import send_latest_news_push

    with SessionLocal() as session:
        result = send_latest_news_push(
            session,
            countries=args.country,
            scan_limit=args.scan_limit,
            chat_id=args.chat_id,
        )
    _print_payload(result.to_dict(), json_only=args.json)
    return 0


def _cmd_agent_trace_panel(args: argparse.Namespace) -> int:
    from policy_insight.api.routes.ops import get_agent_trace_panel

    with SessionLocal() as session:
        payload = get_agent_trace_panel(
            session,
            None,  # type: ignore[arg-type]
            trace_limit=args.trace_limit,
            days=args.days,
        )
    _print_payload(payload.model_dump(mode="json"), json_only=args.json)
    return 0


def _cmd_harness_snapshot(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        payload = build_harness_snapshot(
            session,
            trace_limit=args.trace_limit,
            usage_days=args.days,
            probe_lark=args.probe_lark_live,
            probe_llm=args.probe_llm_live,
        ).to_dict()
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_harness_verify(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        snapshot = build_harness_snapshot(
            session,
            trace_limit=args.trace_limit,
            usage_days=args.days,
            probe_lark=args.probe_lark_live,
            probe_llm=args.probe_llm_live,
        )
    payload = snapshot.to_dict()
    _print_payload(payload, json_only=args.json)
    return 0 if payload.get("ok") else 1


def _cmd_release_check(args: argparse.Namespace) -> int:
    from policy_insight.ops.release_check import (
        format_release_check_report,
        run_release_check,
    )

    report = run_release_check(
        quality_mode=(
            "skip" if args.skip_quality else ("full" if args.full_quality else "incremental")
        ),
        run_harness_verify=not args.skip_harness,
        trace_limit=args.trace_limit,
        usage_days=args.days,
        probe_lark_live=args.probe_lark_live,
        probe_llm_live=args.probe_llm_live,
        run_uat_smoke_check=args.run_uat_smoke,
        uat_base_url=args.base_url,
        uat_source_id=args.source_id,
        uat_event_id=args.event_id,
        uat_api_key=args.api_key,
        uat_operator_id=args.operator_id,
        uat_timeout=args.uat_timeout,
        uat_crawl_wait_seconds=args.crawl_wait_seconds,
    )
    payload = report.to_dict()
    if args.json:
        _print_payload(payload, json_only=True)
    else:
        print(format_release_check_report(report))
    return 0 if payload.get("ok") else 1


def _cmd_lark_long(_args: argparse.Namespace) -> int:
    from policy_insight.ops.run_lark_long_connection import main as lark_long_main

    lark_long_main()
    return 0


def _cmd_runtime_probe(args: argparse.Namespace) -> int:
    from policy_insight.ops.run_runtime_probe import run_runtime_probe

    return 0 if run_runtime_probe(args.target) else 1


def _feedback_to_dict(row: UserFeedback) -> dict[str, Any]:
    return {
        "id": row.id,
        "event_id": str(row.event_id),
        "feedback_type": _enum_value(row.feedback_type),
        "feedback_by": row.feedback_by,
        "notes": row.notes,
        "feedback_source": getattr(row, "feedback_source", None),
        "feedback_channel": getattr(row, "feedback_channel", None),
        "feedback_priority": getattr(row, "feedback_priority", None),
        "review_status": getattr(row, "review_status", None),
        "reviewed_at": (
            row.reviewed_at.astimezone(UTC).isoformat()
            if getattr(row, "reviewed_at", None) is not None
            else None
        ),
        "supersedes_ai": bool(getattr(row, "supersedes_ai", False)),
        "metadata": dict(getattr(row, "metadata_", {}) or {}),
        "created_at": (
            row.created_at.astimezone(UTC).isoformat() if row.created_at is not None else None
        ),
    }


def _cmd_feedback_list(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        stmt = sa.select(UserFeedback).order_by(
            UserFeedback.created_at.desc(),
            UserFeedback.id.desc(),
        )
        if args.event_id is not None:
            stmt = stmt.where(UserFeedback.event_id == args.event_id)
        if args.feedback_type is not None:
            stmt = stmt.where(UserFeedback.feedback_type == args.feedback_type)
        if args.feedback_source:
            stmt = stmt.where(UserFeedback.feedback_source == args.feedback_source)
        if args.feedback_by:
            stmt = stmt.where(UserFeedback.feedback_by == args.feedback_by)
        rows = list(
            session.scalars(stmt.limit(max(1, args.limit)).offset(max(0, args.offset))).all()
        )
    payload = [_feedback_to_dict(row) for row in rows]
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_knowledge_entries(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        items = list_knowledge_entries(
            session,
            country=args.country,
            topic_prefix=args.topic_prefix,
            value_type=args.value_type,
            confirmed=args.confirmed,
            limit=args.limit,
            offset=args.offset,
        )
        total = count_knowledge_entries(
            session,
            country=args.country,
            topic_prefix=args.topic_prefix,
            value_type=args.value_type,
            confirmed=args.confirmed,
        )
    payload = {
        "items": [
            {
                "id": str(item.id),
                "country": _enum_value(item.country),
                "topic": item.topic,
                "current_value": item.current_value,
                "value_type": _enum_value(item.value_type),
                "effective_date": (
                    item.effective_date.isoformat() if item.effective_date is not None else None
                ),
                "source_event_id": (
                    str(item.source_event_id) if item.source_event_id is not None else None
                ),
                "is_confirmed": bool(item.is_confirmed),
                "confirmed_by": item.confirmed_by,
                "confirmed_at": (
                    item.confirmed_at.astimezone(UTC).isoformat()
                    if item.confirmed_at is not None
                    else None
                ),
                "previous_value": item.previous_value,
                "created_at": item.created_at.astimezone(UTC).isoformat(),
                "updated_at": item.updated_at.astimezone(UTC).isoformat(),
            }
            for item in items
        ],
        "total": total,
        "limit": args.limit,
        "offset": args.offset,
    }
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_knowledge_conflicts(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        items = list_knowledge_conflict_events(
            session,
            state=args.state,
            country=args.country,
            policy_type=args.policy_type,
            topic=args.topic,
            limit=args.limit,
            offset=args.offset,
        )
        total = count_knowledge_conflict_events(
            session,
            state=args.state,
            country=args.country,
            policy_type=args.policy_type,
            topic=args.topic,
        )
    payload = {
        "items": [item.to_dict() for item in items],
        "total": total,
        "limit": args.limit,
        "offset": args.offset,
    }
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_knowledge_summary(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        payload = get_knowledge_conflict_summary(
            session,
            state=args.state,
            country=args.country,
            policy_type=args.policy_type,
        ).to_dict()
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_knowledge_trends(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        payload = get_knowledge_conflict_trends(
            session,
            days=args.days,
            end_date=args.end_date,
            state=args.state,
            country=args.country,
            policy_type=args.policy_type,
        ).to_dict()
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_knowledge_workbench(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        payload = get_knowledge_conflict_workbench(
            session,
            state=args.state,
            country=args.country,
            policy_type=args.policy_type,
            topic=args.topic,
            limit=args.limit,
        ).to_dict()
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_review_summary(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        payload = get_review_queue_summary(
            session,
            state=args.state,
            country=args.country,
            impact_rating=args.impact_rating,
            validation_status=args.validation_status,
            knowledge_conflict=args.knowledge_conflict,
        ).to_dict()
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_review_workbench(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        payload = get_review_workbench(
            session,
            state=args.state,
            country=args.country,
            impact_rating=args.impact_rating,
            validation_status=args.validation_status,
            knowledge_conflict=args.knowledge_conflict,
            limit=args.limit,
        ).to_dict()
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_manual_audits(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        items = list_manual_operation_audits(
            session,
            operation_type=args.operation_type,
            operator_id=args.operator_id,
            auth_mode=args.auth_mode,
            resource_type=args.resource_type,
            limit=args.limit,
            offset=args.offset,
        )
        total = count_manual_operation_audits(
            session,
            operation_type=args.operation_type,
            operator_id=args.operator_id,
            auth_mode=args.auth_mode,
            resource_type=args.resource_type,
        )
    payload = {
        "items": [
            {
                "id": str(item.id),
                "operation_type": item.operation_type,
                "resource_type": item.resource_type,
                "resource_id": str(item.resource_id) if item.resource_id is not None else None,
                "operator_id": item.operator_id,
                "auth_mode": item.auth_mode,
                "result_status": item.result_status,
                "payload_snapshot": dict(item.payload_snapshot or {}),
                "result_summary": dict(item.result_summary or {}),
                "created_at": item.created_at.astimezone(UTC).isoformat(),
            }
            for item in items
        ],
        "total": total,
        "limit": args.limit,
        "offset": args.offset,
    }
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_manual_audit_summary(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        payload = get_manual_operation_audit_summary(
            session,
            operation_type=args.operation_type,
            operator_id=args.operator_id,
            auth_mode=args.auth_mode,
            resource_type=args.resource_type,
            lookback_hours=args.lookback_hours,
            top_n=args.top_n,
        ).to_dict()
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_event_governance_false_positive_cleanup(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        if args.apply:
            payload = apply_false_positive_event_cleanup(
                session,
                operator_id=args.operator_id,
                auth_mode="cli",
                heuristic_reason=args.heuristic_reason,
                state=args.state,
                impact_rating=args.impact_rating,
                max_source_count=args.max_source_count,
                limit=args.limit,
            ).to_dict()
        else:
            payload = preview_false_positive_event_cleanup(
                session,
                heuristic_reason=args.heuristic_reason,
                state=args.state,
                impact_rating=args.impact_rating,
                max_source_count=args.max_source_count,
                limit=args.limit,
            ).to_dict()
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_qa_recent_traces(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        rows = list_recent_qa_traces(
            session,
            limit=args.limit,
            offset=args.offset,
            provider=args.provider,
            country=args.country,
            skill=args.skill,
            channel=args.channel,
            fallback_only=args.fallback_only,
            start_at=args.start_at,
            end_at=args.end_at,
        )
    payload = [
        {
            "id": str(row.id),
            "created_at": row.created_at.astimezone(UTC).isoformat(),
            "query_text": row.query_text,
            "countries": row.countries,
            "provider": row.provider,
            "used_llm": row.used_llm,
            "retrieval_mode": row.retrieval_mode,
            "used_retrieval_fallback": row.used_retrieval_fallback,
            "used_answer_fallback": row.used_answer_fallback,
            "success": row.success,
            "citation_count": row.citation_count,
            "latency_ms": row.latency_ms,
            "top_event_id": str(row.top_event_id) if row.top_event_id is not None else None,
            "error_message": row.error_message,
            "details": row.details,
            "agent_trace": row.agent_trace,
        }
        for row in rows
    ]
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_ops_diagnostics(args: argparse.Namespace) -> int:
    from policy_insight.api.routes.ops import get_ops_diagnostics

    with SessionLocal() as session:
        payload = get_ops_diagnostics(
            session,
            None,  # type: ignore[arg-type]
            trace_limit=args.trace_limit,
        )
    _print_payload(payload.model_dump(mode="json"), json_only=args.json)
    return 0


def _cmd_source_coverage(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        payload = get_source_coverage_diagnostics(session).to_dict()
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_policy_stats(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        payload = get_policy_stats_snapshot(session, window_days=args.window_days).to_dict()
    _print_payload(payload, json_only=args.json)
    return 0


def _build_ops_diagnostics_card(payload: dict[str, Any]) -> dict[str, Any]:
    manual = dict(payload.get("manual_audit_summary") or {})
    bitable = dict(payload.get("bitable") or {})
    traces = list(payload.get("qa_recent_traces") or [])
    llm = dict(payload.get("llm_resilience") or {})
    source_coverage = dict(payload.get("source_coverage") or {})
    policy_stats = dict(payload.get("policy_stats") or {})
    recent_lines = []
    for item in traces[:3]:
        trace = dict(item.get("agent_trace") or {})
        recent_lines.append(
            f"- {item.get('query_text')}｜"
            f"skill={trace.get('selected_skill') or '-'}｜"
            f"provider={item.get('provider') or '-'}｜"
            f"mode={item.get('retrieval_mode') or '-'}"
        )
    if not recent_lines:
        recent_lines.append("- 暂无最近 trace")
    return {
        "config": {"wide_screen_mode": True, "enable_forward": True},
        "header": {
            "title": {"tag": "plain_text", "content": "🤖 Policy Insight 运维诊断"},
            "template": "blue",
        },
        "elements": [
            {
                "tag": "markdown",
                "content": "\n".join(
                    [
                        f"Bitable 就绪：{bitable.get('ok')}",
                        f"LLM fallback：{llm.get('fallback_enabled')}",
                        f"近24h 手工操作：{manual.get('total_count')}",
                        f"覆盖国家数：{len(source_coverage.get('countries') or [])}",
                        f"近30天事件数：{policy_stats.get('total_events')}",
                    ]
                ),
            },
            {"tag": "hr"},
            {"tag": "markdown", "content": "**最近 QA Trace**\n" + "\n".join(recent_lines)},
        ],
    }


def _cmd_send_ops_diagnostics(args: argparse.Namespace) -> int:
    from policy_insight.api.routes.ops import get_ops_diagnostics

    with SessionLocal() as session:
        payload = get_ops_diagnostics(
            session,
            None,  # type: ignore[arg-type]
            trace_limit=args.trace_limit,
        ).model_dump(mode="json")
    card = _build_ops_diagnostics_card(payload)
    response = LarkClient().send_card(
        receive_id=args.chat_id,
        receive_id_type="chat_id",
        card=card,
    )
    _print_payload(
        {"message_id": response.get("message_id"), "payload": payload},
        json_only=args.json,
    )
    return 0


def _cmd_agent_skills(args: argparse.Namespace) -> int:
    payload = {
        "diagnostics": get_agent_skill_registry_diagnostics(),
        "skills": [item.to_schema().model_dump(mode="json") for item in list_agent_skills()],
    }
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_agent_route_policy(args: argparse.Namespace) -> int:
    payload = load_agent_route_policy().to_runtime_payload()
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_agent_memory(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        items = list_agent_memories(
            session,
            memory_kind=args.memory_kind,
            country=args.country,
            skill_name=args.skill_name,
            limit=args.limit,
            offset=args.offset,
        )
        total = count_agent_memories(
            session,
            memory_kind=args.memory_kind,
            country=args.country,
            skill_name=args.skill_name,
        )
    payload = {
        "items": [
            {
                "id": str(item.id),
                "memory_kind": item.memory_kind,
                "scope_key": item.scope_key,
                "skill_name": item.skill_name,
                "country": item.country.value if getattr(item.country, "value", None) else None,
                "topic": item.topic,
                "summary": item.summary,
                "details": dict(item.details or {}),
                "source_event_ids": list(item.source_event_ids or []),
                "last_used_at": (
                    item.last_used_at.astimezone(UTC).isoformat()
                    if item.last_used_at is not None
                    else None
                ),
                "created_at": item.created_at.astimezone(UTC).isoformat(),
                "updated_at": item.updated_at.astimezone(UTC).isoformat(),
            }
            for item in items
        ],
        "total": total,
        "limit": args.limit,
        "offset": args.offset,
    }
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_agent_run(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        result = run_agent_query(
            session,
            query=args.query,
            countries=args.country,
            channel=args.channel,
        )
    _print_payload(result.to_dict(), json_only=args.json)
    return 0


def _cmd_agent_improve(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        payload = run_agent_self_improvement(
            session,
            lookback_hours=args.lookback_hours,
            max_traces=args.max_traces,
            max_manual_reviews=args.max_manual_reviews,
            persist_memory=not args.no_persist_memory,
        ).to_dict()
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_agent_heal(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        payload = run_agent_self_heal(
            session,
            dry_run=not args.apply_safe_fixes,
            fix_llm_circuit_breakers=not args.skip_llm_circuit_breakers,
            fix_bitable_schema=not args.skip_bitable_schema,
            fix_safe_outbox_backlog=not args.skip_safe_outbox_backlog,
            outbox_limit_per_event=args.outbox_limit_per_event,
        ).to_dict()
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_approval_readiness(args: argparse.Namespace) -> int:
    _print_payload(get_approval_readiness(), json_only=args.json)
    return 0


def _cmd_approval_resend_card(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        approval_task = redeliver_lark_card_approval(
            session,
            args.approval_task_id,
            requested_to=args.requested_to,
        )
        payload = {
            "id": str(approval_task.id),
            "event_id": str(approval_task.event_id),
            "notification_id": (
                str(approval_task.notification_id)
                if approval_task.notification_id is not None
                else None
            ),
            "status": _enum_value(approval_task.status),
            "requested_to": list(approval_task.requested_to or []),
            "response_payload": dict(approval_task.response_payload or {}),
            "updated_at": approval_task.updated_at.astimezone(UTC).isoformat(),
        }
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_bitable_status(args: argparse.Namespace) -> int:
    status = get_lark_runtime_status().to_dict()
    status["expected_fields"] = expected_bitable_fields()
    _print_payload(status, json_only=args.json)
    return 0


def _cmd_bitable_schema(args: argparse.Namespace) -> int:
    payload = probe_bitable_schema()
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_bitable_provision(args: argparse.Namespace) -> int:
    payload = provision_bitable_schema(
        app_token=args.app_token,
        table_id=args.table_id,
    )
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_bitable_sync(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        if args.event_id:
            event = session.get(PolicyEvent, args.event_id)
            if event is None:
                raise RuntimeError(f"event not found: {args.event_id}")
            outbox_event = enqueue_bitable_sync_request(
                session,
                event_id=event.id,
                trigger_event_name=args.trigger_event_name,
                trigger_idempotency_key=f"cli:{event.id}:{args.trigger_event_name}",
            )
            session.commit()
            result = deliver_bitable_sync_outbox_event(session, outbox_event)
            session.commit()
            payload = result.to_dict()
        else:
            payload = process_bitable_sync_outbox_batch(session, limit=args.limit).to_dict()
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_bitable_smoke(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        stmt = (
            sa.select(OutboxEvent)
            .where(OutboxEvent.event_name.in_(BITABLE_SYNC_EVENT_NAMES))
            .order_by(OutboxEvent.created_at.desc())
            .limit(10)
        )
        recent_outbox = list(session.scalars(stmt).all())
        recent_payload = [
            {
                "id": str(item.id),
                "aggregate_id": str(item.aggregate_id),
                "event_name": item.event_name,
                "status": getattr(item.status, "value", item.status),
                "attempt_count": int(item.attempt_count or 0),
                "last_error": getattr(item, "last_error", None),
                "available_at": item.available_at.astimezone(UTC).isoformat(),
                "created_at": item.created_at.astimezone(UTC).isoformat(),
            }
            for item in recent_outbox
        ]
    payload = {
        "lark_status": get_lark_runtime_status().to_dict(),
        "schema_probe": probe_bitable_schema(),
        "recent_bitable_outbox": recent_payload,
    }
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_bitable_workspace(args: argparse.Namespace) -> int:
    payload = ensure_bitable_workspace(collaborator_open_id=args.collaborator_open_id)
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_bitable_sync_operator(args: argparse.Namespace) -> int:
    settings = get_settings()
    if not settings.lark_bitable_app_token or not settings.lark_bitable_operator_table_id:
        raise RuntimeError("operator bitable table is not configured")
    client = LarkClient()
    with SessionLocal() as session:
        stmt = (
            sa.select(PolicyEvent)
            .where(PolicyEvent.deleted_at.is_(None))
            .order_by(PolicyEvent.updated_at.desc(), PolicyEvent.created_at.desc())
            .limit(args.limit)
        )
        events = list(session.scalars(stmt).all())
        payloads: list[dict[str, object]] = []
        for event in events:
            fields = build_operator_record(event, session=session)
            search = client.search_bitable_records(
                app_token=settings.lark_bitable_app_token,
                table_id=settings.lark_bitable_operator_table_id,
                filter_payload={
                    "conjunction": "and",
                    "conditions": [
                        {
                            "field_name": "事件ID",
                            "operator": "is",
                            "value": [str(event.id)],
                        }
                    ],
                },
                page_size=1,
            )
            items = list(search.get("items") or search.get("data", {}).get("items") or [])
            record_id = None
            if items and isinstance(items[0], dict):
                record_id = items[0].get("record_id")
            if record_id:
                response = client.update_bitable_record(
                    app_token=settings.lark_bitable_app_token,
                    table_id=settings.lark_bitable_operator_table_id,
                    record_id=str(record_id),
                    fields=fields,
                )
                operation = "update"
            else:
                response = client.create_bitable_record(
                    app_token=settings.lark_bitable_app_token,
                    table_id=settings.lark_bitable_operator_table_id,
                    fields=fields,
                )
                operation = "create"
            payloads.append(
                {
                    "event_id": str(event.id),
                    "operation": operation,
                    "response_status": response.get("status_code"),
                }
            )
    _print_payload({"count": len(payloads), "items": payloads}, json_only=args.json)
    return 0


def _cmd_bitable_sync_timeline(args: argparse.Namespace) -> int:
    settings = get_settings()
    if not settings.lark_bitable_app_token or not settings.lark_bitable_timeline_table_id:
        raise RuntimeError("timeline bitable table is not configured")
    client = LarkClient()
    with SessionLocal() as session:
        stmt = (
            sa.select(PolicyEvent)
            .where(PolicyEvent.deleted_at.is_(None))
            .order_by(PolicyEvent.updated_at.desc(), PolicyEvent.created_at.desc())
            .limit(args.limit)
        )
        events = list(session.scalars(stmt).all())
        payloads: list[dict[str, object]] = []
        for event in events:
            graph = get_event_progress_graph(session, event.id).model_dump(mode="json")
            records = build_timeline_records(graph)
            for fields in records:
                timeline_key = str(fields["时间线主键"])
                search = client.search_bitable_records(
                    app_token=settings.lark_bitable_app_token,
                    table_id=settings.lark_bitable_timeline_table_id,
                    filter_payload={
                        "conjunction": "and",
                        "conditions": [
                            {
                                "field_name": "时间线主键",
                                "operator": "is",
                                "value": [timeline_key],
                            }
                        ],
                    },
                    page_size=1,
                )
                items = list(search.get("items") or search.get("data", {}).get("items") or [])
                record_id = None
                if items and isinstance(items[0], dict):
                    record_id = items[0].get("record_id")
                if record_id:
                    response = client.update_bitable_record(
                        app_token=settings.lark_bitable_app_token,
                        table_id=settings.lark_bitable_timeline_table_id,
                        record_id=str(record_id),
                        fields=fields,
                    )
                    operation = "update"
                else:
                    response = client.create_bitable_record(
                        app_token=settings.lark_bitable_app_token,
                        table_id=settings.lark_bitable_timeline_table_id,
                        fields=fields,
                    )
                    operation = "create"
                payloads.append(
                    {
                        "event_id": str(event.id),
                        "timeline_key": timeline_key,
                        "operation": operation,
                        "response_status": response.get("status_code"),
                    }
                )
    _print_payload({"count": len(payloads), "items": payloads[:20]}, json_only=args.json)
    return 0


def _cmd_bitable_backfill_multitable(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        payload = backfill_multitable_sync(
            session,
            limit=args.limit,
            offset=args.offset,
        ).to_dict()
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_bitable_reconcile_multitable(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        payload = reconcile_multitable_sync(
            session,
            lookback_hours=args.lookback_hours,
            limit=args.limit,
        ).to_dict()
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_bitable_clear_table(args: argparse.Namespace) -> int:
    settings = get_settings()
    if not settings.lark_bitable_app_token:
        raise RuntimeError("bitable app token is not configured")
    targets = {
        "technical": settings.lark_bitable_table_id,
        "operator": settings.lark_bitable_operator_table_id,
        "timeline": settings.lark_bitable_timeline_table_id,
    }
    selected = (
        ["technical", "operator", "timeline"] if args.target == "all" else [str(args.target)]
    )
    client = LarkClient()
    payload = {
        key: clear_bitable_table(
            app_token=settings.lark_bitable_app_token,
            table_id=str(targets[key]),
            client=client,
            batch_size=args.batch_size,
        )
        for key in selected
    }
    _print_payload(payload, json_only=args.json)
    return 0


def _cmd_bitable_rebuild_multitable(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        cleanup_payload = None
        if args.apply_false_positive_cleanup:
            cleanup_payload = apply_false_positive_event_cleanup(
                session,
                operator_id=args.operator_id,
                auth_mode="cli",
            ).to_dict()
        payload = rebuild_bitable_tables(
            session,
            clear_batch_size=args.batch_size,
        ).to_dict()
    if cleanup_payload is not None:
        payload = {
            "false_positive_cleanup": cleanup_payload,
            "rebuild": payload,
        }
    _print_payload(payload, json_only=args.json)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="policy-insight",
        description="Operational command line tools for Policy Insight Agent.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    serve = subparsers.add_parser("serve", help="Run the FastAPI service with uvicorn.")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true")
    serve.set_defaults(func=_cmd_serve)

    seed = subparsers.add_parser("seed-sources", help="Seed or update default sources.")
    seed.add_argument("--force", action="store_true", help="Update existing sources too.")
    seed.add_argument("--json", action="store_true", help="Print JSON output.")
    seed.set_defaults(func=_cmd_seed_sources)

    crawl = subparsers.add_parser("crawl-source", help="Run one source crawl by id or name.")
    crawl.add_argument("source", help="Source UUID, exact name, or unique partial name.")
    crawl.add_argument("--json", action="store_true", help="Print JSON output.")
    crawl.set_defaults(func=_cmd_crawl_source)

    qa = subparsers.add_parser("qa", help="Ask a natural language policy question.")
    qa.add_argument("query")
    qa.add_argument("--country", action="append", type=_country_arg, default=[])
    qa.add_argument("--limit", type=int, default=3)
    qa.add_argument("--json", action="store_true", help="Print JSON output.")
    qa.set_defaults(func=_cmd_qa)

    qa_recent_traces = subparsers.add_parser(
        "qa-recent-traces",
        help="Show recent QA trace logs.",
    )
    qa_recent_traces.add_argument("--limit", type=int, default=20)
    qa_recent_traces.add_argument("--offset", type=int, default=0)
    qa_recent_traces.add_argument("--provider")
    qa_recent_traces.add_argument("--country", type=_country_arg)
    qa_recent_traces.add_argument("--skill")
    qa_recent_traces.add_argument("--channel")
    qa_recent_traces.add_argument("--fallback-only", action="store_true")
    qa_recent_traces.add_argument("--start-at", type=datetime.fromisoformat)
    qa_recent_traces.add_argument("--end-at", type=datetime.fromisoformat)
    qa_recent_traces.add_argument("--json", action="store_true", help="Print JSON output.")
    qa_recent_traces.set_defaults(func=_cmd_qa_recent_traces)

    ops_diagnostics = subparsers.add_parser(
        "ops-diagnostics",
        help="Show unified ops diagnostics snapshot.",
    )
    ops_diagnostics.add_argument("--trace-limit", type=int, default=10)
    ops_diagnostics.add_argument("--json", action="store_true", help="Print JSON output.")
    ops_diagnostics.set_defaults(func=_cmd_ops_diagnostics)

    source_coverage = subparsers.add_parser(
        "source-coverage",
        help="Show source official-coverage and config diagnostics.",
    )
    source_coverage.add_argument("--json", action="store_true", help="Print JSON output.")
    source_coverage.set_defaults(func=_cmd_source_coverage)

    policy_stats = subparsers.add_parser(
        "policy-stats",
        help="Show recent policy-change statistics snapshot.",
    )
    policy_stats.add_argument("--window-days", type=int, default=30)
    policy_stats.add_argument("--json", action="store_true", help="Print JSON output.")
    policy_stats.set_defaults(func=_cmd_policy_stats)

    send_ops_diagnostics = subparsers.add_parser(
        "send-ops-diagnostics",
        help="Send unified ops diagnostics card to a Lark chat.",
    )
    send_ops_diagnostics.add_argument("--chat-id", required=True)
    send_ops_diagnostics.add_argument("--trace-limit", type=int, default=10)
    send_ops_diagnostics.add_argument("--json", action="store_true", help="Print JSON output.")
    send_ops_diagnostics.set_defaults(func=_cmd_send_ops_diagnostics)

    latest = subparsers.add_parser("latest", help="Show or send latest policy news per country.")
    latest.add_argument("--country", action="append", type=_country_arg, default=[])
    latest.add_argument("--include-low-value", action="store_true")
    latest.add_argument("--scan-limit", type=int, default=500)
    latest.add_argument("--send-lark", action="store_true", help="Send a Lark card to a chat.")
    latest.add_argument(
        "--chat-id",
        help="Lark chat_id. Defaults to first oc_ notification target.",
    )
    latest.add_argument("--json", action="store_true", help="Print JSON output.")
    latest.set_defaults(func=_cmd_latest)

    latest_push = subparsers.add_parser(
        "latest-daily-push",
        help="Send daily latest-news policy card to a Lark chat.",
    )
    latest_push.add_argument("--country", action="append", type=_country_arg, default=[])
    latest_push.add_argument("--scan-limit", type=int, default=500)
    latest_push.add_argument("--chat-id")
    latest_push.add_argument("--json", action="store_true", help="Print JSON output.")
    latest_push.set_defaults(func=_cmd_latest_daily_push)

    feedback = subparsers.add_parser("feedback", help="Inspect persisted feedback records.")
    feedback_sub = feedback.add_subparsers(dest="feedback_command", required=True)
    feedback_list = feedback_sub.add_parser("list", help="List feedback records.")
    feedback_list.add_argument("--event-id", type=_uuid_arg)
    feedback_list.add_argument("--feedback-type", type=_feedback_type_arg)
    feedback_list.add_argument("--feedback-source")
    feedback_list.add_argument("--feedback-by")
    feedback_list.add_argument("--limit", type=int, default=20)
    feedback_list.add_argument("--offset", type=int, default=0)
    feedback_list.add_argument("--json", action="store_true", help="Print JSON output.")
    feedback_list.set_defaults(func=_cmd_feedback_list)

    knowledge = subparsers.add_parser("knowledge", help="Inspect knowledge base and conflicts.")
    knowledge_sub = knowledge.add_subparsers(dest="knowledge_command", required=True)

    knowledge_entries = knowledge_sub.add_parser("entries", help="List knowledge entries.")
    knowledge_entries.add_argument("--country", type=_country_arg)
    knowledge_entries.add_argument("--topic-prefix")
    knowledge_entries.add_argument("--value-type", type=_knowledge_value_type_arg)
    knowledge_entries.add_argument("--confirmed", type=lambda v: v.lower() == "true")
    knowledge_entries.add_argument("--limit", type=int, default=20)
    knowledge_entries.add_argument("--offset", type=int, default=0)
    knowledge_entries.add_argument("--json", action="store_true", help="Print JSON output.")
    knowledge_entries.set_defaults(func=_cmd_knowledge_entries)

    knowledge_conflicts = knowledge_sub.add_parser("conflicts", help="List knowledge conflicts.")
    knowledge_conflicts.add_argument("--state", type=_event_state_arg)
    knowledge_conflicts.add_argument("--country", type=_country_arg)
    knowledge_conflicts.add_argument("--policy-type", type=_policy_type_arg)
    knowledge_conflicts.add_argument("--topic")
    knowledge_conflicts.add_argument("--limit", type=int, default=20)
    knowledge_conflicts.add_argument("--offset", type=int, default=0)
    knowledge_conflicts.add_argument("--json", action="store_true", help="Print JSON output.")
    knowledge_conflicts.set_defaults(func=_cmd_knowledge_conflicts)

    knowledge_summary = knowledge_sub.add_parser("summary", help="Show knowledge conflict summary.")
    knowledge_summary.add_argument("--state", type=_event_state_arg)
    knowledge_summary.add_argument("--country", type=_country_arg)
    knowledge_summary.add_argument("--policy-type", type=_policy_type_arg)
    knowledge_summary.add_argument("--json", action="store_true", help="Print JSON output.")
    knowledge_summary.set_defaults(func=_cmd_knowledge_summary)

    knowledge_trends = knowledge_sub.add_parser("trends", help="Show knowledge conflict trends.")
    knowledge_trends.add_argument("--days", type=int, default=7)
    knowledge_trends.add_argument("--end-date", type=_date_arg)
    knowledge_trends.add_argument("--state", type=_event_state_arg)
    knowledge_trends.add_argument("--country", type=_country_arg)
    knowledge_trends.add_argument("--policy-type", type=_policy_type_arg)
    knowledge_trends.add_argument("--json", action="store_true", help="Print JSON output.")
    knowledge_trends.set_defaults(func=_cmd_knowledge_trends)

    knowledge_workbench = knowledge_sub.add_parser(
        "workbench", help="Show knowledge conflict workbench."
    )
    knowledge_workbench.add_argument("--state", type=_event_state_arg)
    knowledge_workbench.add_argument("--country", type=_country_arg)
    knowledge_workbench.add_argument("--policy-type", type=_policy_type_arg)
    knowledge_workbench.add_argument("--topic")
    knowledge_workbench.add_argument("--limit", type=int, default=5)
    knowledge_workbench.add_argument("--json", action="store_true", help="Print JSON output.")
    knowledge_workbench.set_defaults(func=_cmd_knowledge_workbench)

    review = subparsers.add_parser("review", help="Inspect review queue state.")
    review_sub = review.add_subparsers(dest="review_command", required=True)
    review_summary = review_sub.add_parser("summary", help="Show review queue summary.")
    review_summary.add_argument("--state", type=_event_state_arg)
    review_summary.add_argument("--country", type=_country_arg)
    review_summary.add_argument("--impact-rating", type=_impact_rating_arg)
    review_summary.add_argument("--validation-status")
    review_summary.add_argument("--knowledge-conflict", type=lambda v: v.lower() == "true")
    review_summary.add_argument("--json", action="store_true", help="Print JSON output.")
    review_summary.set_defaults(func=_cmd_review_summary)

    review_workbench = review_sub.add_parser("workbench", help="Show review workbench.")
    review_workbench.add_argument("--state", type=_event_state_arg)
    review_workbench.add_argument("--country", type=_country_arg)
    review_workbench.add_argument("--impact-rating", type=_impact_rating_arg)
    review_workbench.add_argument("--validation-status")
    review_workbench.add_argument("--knowledge-conflict", type=lambda v: v.lower() == "true")
    review_workbench.add_argument("--limit", type=int, default=5)
    review_workbench.add_argument("--json", action="store_true", help="Print JSON output.")
    review_workbench.set_defaults(func=_cmd_review_workbench)

    audits = subparsers.add_parser("manual-audits", help="Inspect manual operation audit logs.")
    audits_sub = audits.add_subparsers(dest="manual_audit_command", required=True)
    audits_list = audits_sub.add_parser("list", help="List manual audit records.")
    audits_list.add_argument("--operation-type")
    audits_list.add_argument("--operator-id")
    audits_list.add_argument("--auth-mode")
    audits_list.add_argument("--resource-type")
    audits_list.add_argument("--limit", type=int, default=20)
    audits_list.add_argument("--offset", type=int, default=0)
    audits_list.add_argument("--json", action="store_true", help="Print JSON output.")
    audits_list.set_defaults(func=_cmd_manual_audits)

    audits_summary = audits_sub.add_parser("summary", help="Show manual audit summary.")
    audits_summary.add_argument("--operation-type")
    audits_summary.add_argument("--operator-id")
    audits_summary.add_argument("--auth-mode")
    audits_summary.add_argument("--resource-type")
    audits_summary.add_argument("--lookback-hours", type=int, default=24)
    audits_summary.add_argument("--top-n", type=int, default=10)
    audits_summary.add_argument("--json", action="store_true", help="Print JSON output.")
    audits_summary.set_defaults(func=_cmd_manual_audit_summary)

    event_governance = subparsers.add_parser(
        "event-governance",
        help="Preview or apply event inventory governance actions.",
    )
    event_governance_sub = event_governance.add_subparsers(
        dest="event_governance_command",
        required=True,
    )
    event_governance_false_positive = event_governance_sub.add_parser(
        "false-positive-cleanup",
        help="Preview or soft-delete obvious false-positive active events.",
    )
    event_governance_false_positive.add_argument("--apply", action="store_true")
    event_governance_false_positive.add_argument(
        "--operator-id",
        default="ops-false-positive-cleanup",
    )
    event_governance_false_positive.add_argument(
        "--heuristic-reason",
        choices=[
            "explicit_non_gambling_event",
            "informational_gambling_feature_event",
            "known_static_inventory_page",
            "irrelevant_single_source_event",
            "irrelevant_single_source_blocker",
            "irrelevant_validation_failed_event",
        ],
    )
    event_governance_false_positive.add_argument("--state", type=_event_state_arg)
    event_governance_false_positive.add_argument("--impact-rating", type=_impact_rating_arg)
    event_governance_false_positive.add_argument("--max-source-count", type=int)
    event_governance_false_positive.add_argument("--limit", type=int)
    event_governance_false_positive.add_argument(
        "--json", action="store_true", help="Print JSON output."
    )
    event_governance_false_positive.set_defaults(func=_cmd_event_governance_false_positive_cleanup)

    agent = subparsers.add_parser("agent", help="Inspect agent skills, memory, and runtime.")
    agent_sub = agent.add_subparsers(dest="agent_command", required=True)

    agent_skills = agent_sub.add_parser("skills", help="List registered agent skills.")
    agent_skills.add_argument("--json", action="store_true", help="Print JSON output.")
    agent_skills.set_defaults(func=_cmd_agent_skills)

    agent_route_policy = agent_sub.add_parser(
        "route-policy", help="Show runtime agent routing policy."
    )
    agent_route_policy.add_argument("--json", action="store_true", help="Print JSON output.")
    agent_route_policy.set_defaults(func=_cmd_agent_route_policy)

    agent_memory = agent_sub.add_parser("memory", help="List persisted agent memories.")
    agent_memory.add_argument("--memory-kind")
    agent_memory.add_argument("--country", type=_country_arg)
    agent_memory.add_argument("--skill-name")
    agent_memory.add_argument("--limit", type=int, default=20)
    agent_memory.add_argument("--offset", type=int, default=0)
    agent_memory.add_argument("--json", action="store_true", help="Print JSON output.")
    agent_memory.set_defaults(func=_cmd_agent_memory)

    agent_run = agent_sub.add_parser("run", help="Run the agent entrypoint on one query.")
    agent_run.add_argument("query")
    agent_run.add_argument("--country", action="append", type=_country_arg, default=[])
    agent_run.add_argument(
        "--channel",
        choices=["api", "cli", "lark_group", "lark_private"],
        default="cli",
    )
    agent_run.add_argument("--json", action="store_true", help="Print JSON output.")
    agent_run.set_defaults(func=_cmd_agent_run)

    agent_improve = agent_sub.add_parser(
        "improve",
        help="Inspect recent traces/reviews and write a safe self-improvement brief.",
    )
    agent_improve.add_argument("--lookback-hours", type=int, default=72)
    agent_improve.add_argument("--max-traces", type=int, default=50)
    agent_improve.add_argument("--max-manual-reviews", type=int, default=50)
    agent_improve.add_argument("--no-persist-memory", action="store_true")
    agent_improve.add_argument("--json", action="store_true", help="Print JSON output.")
    agent_improve.set_defaults(func=_cmd_agent_improve)

    agent_heal = agent_sub.add_parser(
        "heal",
        help="Run safe self-heal diagnostics; apply fixes only when explicitly requested.",
    )
    agent_heal.add_argument("--apply-safe-fixes", action="store_true")
    agent_heal.add_argument("--outbox-limit-per-event", type=int, default=20)
    agent_heal.add_argument("--skip-llm-circuit-breakers", action="store_true")
    agent_heal.add_argument("--skip-bitable-schema", action="store_true")
    agent_heal.add_argument("--skip-safe-outbox-backlog", action="store_true")
    agent_heal.add_argument("--json", action="store_true", help="Print JSON output.")
    agent_heal.set_defaults(func=_cmd_agent_heal)

    agent_trace_panel = agent_sub.add_parser(
        "trace-panel",
        help="Show agent telemetry trace panel.",
    )
    agent_trace_panel.add_argument("--trace-limit", type=int, default=20)
    agent_trace_panel.add_argument("--days", type=int, default=7)
    agent_trace_panel.add_argument("--json", action="store_true", help="Print JSON output.")
    agent_trace_panel.set_defaults(func=_cmd_agent_trace_panel)

    harness = subparsers.add_parser(
        "harness",
        help="Run unified runtime harness snapshot and verification.",
    )
    harness_sub = harness.add_subparsers(dest="harness_command", required=True)

    harness_snapshot = harness_sub.add_parser(
        "snapshot",
        help="Show unified harness runtime snapshot.",
    )
    harness_snapshot.add_argument("--trace-limit", type=int, default=10)
    harness_snapshot.add_argument("--days", type=int, default=7)
    harness_snapshot.add_argument("--probe-lark-live", action="store_true")
    harness_snapshot.add_argument("--probe-llm-live", action="store_true")
    harness_snapshot.add_argument("--json", action="store_true", help="Print JSON output.")
    harness_snapshot.set_defaults(func=_cmd_harness_snapshot)

    harness_verify = harness_sub.add_parser(
        "verify",
        help="Verify harness checks and exit non-zero on failure.",
    )
    harness_verify.add_argument("--trace-limit", type=int, default=10)
    harness_verify.add_argument("--days", type=int, default=7)
    harness_verify.add_argument("--probe-lark-live", action="store_true")
    harness_verify.add_argument("--probe-llm-live", action="store_true")
    harness_verify.add_argument("--json", action="store_true", help="Print JSON output.")
    harness_verify.set_defaults(func=_cmd_harness_verify)

    release_check = subparsers.add_parser(
        "release-check",
        help="Run release gate: quality, harness verify, and optional UAT smoke.",
    )
    release_check.add_argument("--skip-quality", action="store_true")
    release_check.add_argument("--full-quality", action="store_true")
    release_check.add_argument("--skip-harness", action="store_true")
    release_check.add_argument("--trace-limit", type=int, default=10)
    release_check.add_argument("--days", type=int, default=7)
    release_check.add_argument("--probe-lark-live", action="store_true")
    release_check.add_argument("--probe-llm-live", action="store_true")
    release_check.add_argument("--run-uat-smoke", action="store_true")
    release_check.add_argument("--base-url")
    release_check.add_argument("--source-id")
    release_check.add_argument("--event-id")
    release_check.add_argument("--api-key")
    release_check.add_argument("--operator-id")
    release_check.add_argument("--uat-timeout", type=float, default=60.0)
    release_check.add_argument("--crawl-wait-seconds", type=float, default=10.0)
    release_check.add_argument("--json", action="store_true", help="Print JSON output.")
    release_check.set_defaults(func=_cmd_release_check)

    approval = subparsers.add_parser("approval", help="Inspect approval runtime readiness.")
    approval_sub = approval.add_subparsers(dest="approval_command", required=True)
    approval_readiness = approval_sub.add_parser(
        "readiness",
        help="Show Lark approval readiness checklist.",
    )
    approval_readiness.add_argument("--json", action="store_true", help="Print JSON output.")
    approval_readiness.set_defaults(func=_cmd_approval_readiness)
    approval_resend_card = approval_sub.add_parser(
        "resend-card",
        help="Resend one pending Lark approval card.",
    )
    approval_resend_card.add_argument("approval_task_id", type=_uuid_arg)
    approval_resend_card.add_argument("--requested-to", action="append", default=[])
    approval_resend_card.add_argument("--json", action="store_true", help="Print JSON output.")
    approval_resend_card.set_defaults(func=_cmd_approval_resend_card)

    bitable = subparsers.add_parser("bitable", help="Inspect and operate Lark Bitable sync.")
    bitable_sub = bitable.add_subparsers(dest="bitable_command", required=True)

    bitable_status = bitable_sub.add_parser("status", help="Show Bitable runtime status.")
    bitable_status.add_argument("--json", action="store_true", help="Print JSON output.")
    bitable_status.set_defaults(func=_cmd_bitable_status)

    bitable_schema = bitable_sub.add_parser("schema", help="Probe Bitable fields.")
    bitable_schema.add_argument("--json", action="store_true", help="Print JSON output.")
    bitable_schema.set_defaults(func=_cmd_bitable_schema)

    bitable_provision = bitable_sub.add_parser(
        "provision",
        help="Create missing Bitable fields for the configured table or a target table.",
    )
    bitable_provision.add_argument("--app-token")
    bitable_provision.add_argument("--table-id")
    bitable_provision.add_argument("--json", action="store_true", help="Print JSON output.")
    bitable_provision.set_defaults(func=_cmd_bitable_provision)

    bitable_sync = bitable_sub.add_parser("sync", help="Process Bitable sync or one event.")
    bitable_sync.add_argument("--event-id", type=_uuid_arg)
    bitable_sync.add_argument("--trigger-event-name", default="policy_event.validated")
    bitable_sync.add_argument("--limit", type=int, default=10)
    bitable_sync.add_argument("--json", action="store_true", help="Print JSON output.")
    bitable_sync.set_defaults(func=_cmd_bitable_sync)

    bitable_smoke = bitable_sub.add_parser("smoke", help="Run schema + recent outbox smoke check.")
    bitable_smoke.add_argument("--json", action="store_true", help="Print JSON output.")
    bitable_smoke.set_defaults(func=_cmd_bitable_smoke)

    bitable_workspace = bitable_sub.add_parser(
        "workspace",
        help="Ensure operator/timeline tables and add collaborator.",
    )
    bitable_workspace.add_argument("--collaborator-open-id")
    bitable_workspace.add_argument("--json", action="store_true", help="Print JSON output.")
    bitable_workspace.set_defaults(func=_cmd_bitable_workspace)

    bitable_sync_operator = bitable_sub.add_parser(
        "sync-operator",
        help="Sync latest events into operator-facing table.",
    )
    bitable_sync_operator.add_argument("--limit", type=int, default=20)
    bitable_sync_operator.add_argument("--json", action="store_true", help="Print JSON output.")
    bitable_sync_operator.set_defaults(func=_cmd_bitable_sync_operator)

    bitable_sync_timeline = bitable_sub.add_parser(
        "sync-timeline",
        help="Sync event timelines into timeline table.",
    )
    bitable_sync_timeline.add_argument("--limit", type=int, default=10)
    bitable_sync_timeline.add_argument("--json", action="store_true", help="Print JSON output.")
    bitable_sync_timeline.set_defaults(func=_cmd_bitable_sync_timeline)

    bitable_backfill_multitable = bitable_sub.add_parser(
        "backfill-multitable",
        help="Full historical backfill into operator and timeline tables.",
    )
    bitable_backfill_multitable.add_argument("--limit", type=int)
    bitable_backfill_multitable.add_argument("--offset", type=int, default=0)
    bitable_backfill_multitable.add_argument(
        "--json",
        action="store_true",
        help="Print JSON output.",
    )
    bitable_backfill_multitable.set_defaults(func=_cmd_bitable_backfill_multitable)

    bitable_reconcile_multitable = bitable_sub.add_parser(
        "reconcile-multitable",
        help="Reconcile recent updates into operator and timeline tables.",
    )
    bitable_reconcile_multitable.add_argument("--lookback-hours", type=int)
    bitable_reconcile_multitable.add_argument("--limit", type=int)
    bitable_reconcile_multitable.add_argument(
        "--json", action="store_true", help="Print JSON output."
    )
    bitable_reconcile_multitable.set_defaults(func=_cmd_bitable_reconcile_multitable)

    bitable_clear_table = bitable_sub.add_parser(
        "clear-table",
        help="Clear one active bitable table or all active bitable tables.",
    )
    bitable_clear_table.add_argument(
        "--target",
        required=True,
        choices=["technical", "operator", "timeline", "all"],
    )
    bitable_clear_table.add_argument("--batch-size", type=int, default=200)
    bitable_clear_table.add_argument("--json", action="store_true", help="Print JSON output.")
    bitable_clear_table.set_defaults(func=_cmd_bitable_clear_table)

    bitable_rebuild = bitable_sub.add_parser(
        "rebuild-multitable",
        help="Clear and rebuild the three active bitable tables from PostgreSQL.",
    )
    bitable_rebuild.add_argument("--batch-size", type=int, default=200)
    bitable_rebuild.add_argument(
        "--apply-false-positive-cleanup",
        action="store_true",
        help="Soft-delete known false-positive events before rebuilding.",
    )
    bitable_rebuild.add_argument("--operator-id", default="codex")
    bitable_rebuild.add_argument("--json", action="store_true", help="Print JSON output.")
    bitable_rebuild.set_defaults(func=_cmd_bitable_rebuild_multitable)

    runtime_probe = subparsers.add_parser(
        "runtime-probe",
        help="Probe beat or lark-long runtime readiness.",
    )
    runtime_probe.add_argument("--target", required=True, choices=["beat", "lark-long"])
    runtime_probe.set_defaults(func=_cmd_runtime_probe)

    lark_long = subparsers.add_parser("lark-long", help="Run Feishu/Lark long connection receiver.")
    lark_long.set_defaults(func=_cmd_lark_long)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except Exception as exc:
        detail = str(exc) or exc.__class__.__name__
        parser.exit(1, f"policy-insight: error: {detail}\n")


if __name__ == "__main__":
    raise SystemExit(main())
