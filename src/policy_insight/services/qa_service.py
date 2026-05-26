from __future__ import annotations

import re
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from datetime import time as dt_time
from functools import lru_cache
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from policy_insight.core.config import get_settings
from policy_insight.core.logging import get_logger
from policy_insight.core.metrics import record_qa_request
from policy_insight.domain.enums import (
    CountryCode,
    EventState,
    ImpactRating,
    PolicyType,
    SourceTier,
)
from policy_insight.integrations.llm import LLMClient
from policy_insight.integrations.qdrant import PolicyQdrantClient
from policy_insight.models.content import CleanedArticle, RawContent
from policy_insight.models.event import EventSource, PolicyEvent
from policy_insight.models.ops import QAQueryLog
from policy_insight.models.source import Source
from policy_insight.services.relevance_service import (
    GAMBLING_TERMS,
    POLICY_TERMS,
    country_alias_patterns,
    country_pattern_matches,
    is_out_of_scope_foreign_article,
)
from policy_insight.services.vector_service import cosine_similarity, embed_text

logger = get_logger(__name__)

_SPACE_RE = re.compile(r"\s+")
_WORD_RE = re.compile(r"[A-Za-z0-9_-]{3,}")
_RECENT_QUERY_RE = re.compile(r"(最近|近期|latest|recent)", re.IGNORECASE)
_RECENT_QA_TRACES_BATCH_SIZE = 20
_RECENT_QA_TRACES_MAX_SCAN_ROWS = 400
_EXPLICIT_DAYS_PATTERNS = (
    re.compile(r"最近\s*(?P<days>7|14|30|60|90|180)\s*天"),
    re.compile(r"过去\s*(?P<days>7|14|30|60|90|180)\s*天"),
    re.compile(r"近\s*(?P<days>7|14|30|60|90|180)\s*天"),
)
_CURRENT_DAY_PATTERNS = (
    re.compile(r"(今天|今日)"),
    re.compile(r"\b(today)\b", re.IGNORECASE),
)
_PREVIOUS_DAY_PATTERNS = (
    re.compile(r"(昨天|昨日)"),
    re.compile(r"\b(yesterday)\b", re.IGNORECASE),
)
_CURRENT_WEEK_PATTERNS = (
    re.compile(r"(本周|这周|这一周)"),
    re.compile(r"(this\s*week|current\s*week)", re.IGNORECASE),
)
_PREVIOUS_WEEK_PATTERNS = (
    re.compile(r"(上周|上一周)"),
    re.compile(r"(last\s*week|previous\s*week)", re.IGNORECASE),
)
_ROLLING_WEEK_PATTERNS = (
    re.compile(r"(最近一周|近一周|过去一周)"),
    re.compile(r"(past\s*week)", re.IGNORECASE),
)
_CURRENT_MONTH_PATTERNS = (
    re.compile(r"(本月|这个月|这一月)"),
    re.compile(r"(this\s*month|current\s*month)", re.IGNORECASE),
)
_PREVIOUS_MONTH_PATTERNS = (
    re.compile(r"(上月|上个月)"),
    re.compile(r"(last\s*month|previous\s*month)", re.IGNORECASE),
)
_ROLLING_MONTH_PATTERNS = (
    re.compile(r"(最近一个月|近一个月|过去一个月)"),
    re.compile(r"(past\s*month)", re.IGNORECASE),
)
_EXPLICIT_HALF_YEAR_PATTERNS = (
    re.compile(r"(最近半年|近半年|过去半年)"),
    re.compile(r"(past\s*6\s*months|last\s*6\s*months|half\s*year)", re.IGNORECASE),
)
_CURRENT_YEAR_PATTERNS = (
    re.compile(r"(今年|本年)"),
    re.compile(r"(this\s*year|current\s*year)", re.IGNORECASE),
)
_PREVIOUS_YEAR_PATTERNS = (
    re.compile(r"(去年)"),
    re.compile(r"(last\s*year|previous\s*year)", re.IGNORECASE),
)
_EXPLICIT_YEAR_MONTH_SINCE_PATTERNS = (
    re.compile(r"(?P<year>20\d{2})年\s*(?P<month>\d{1,2})月以来"),
)
_EXPLICIT_MONTH_SINCE_PATTERNS = (re.compile(r"(?P<month>\d{1,2})月以来"),)
_MAX_CONTEXT_EVENTS = 5
_MAX_ARTICLE_CITATIONS_PER_EVENT = 2
_DEFAULT_RECENT_WINDOW_DAYS = 30
_EXTENDED_RECENT_WINDOW_DAYS = 180
_MIN_RECENT_RESULTS = 3
_RUNTIME_DISPLAY_GAMBLING_TERMS = GAMBLING_TERMS + (
    "博彩",
    "赌博",
    "彩票",
    "投注",
    "赌场",
    "体育博彩",
)
_RUNTIME_DISPLAY_POLICY_TERMS = POLICY_TERMS + (
    "政策",
    "监管",
    "合规",
    "税",
    "牌照",
    "广告",
    "处罚",
    "执法",
    "法案",
    "公告",
    "通知",
    "审批",
    "要求",
    "限制",
    "advertising",
    "advertisement",
    "ads",
    "complaint",
    "complaints",
    "filing",
    "filings",
    "reporting",
    "appointment",
    "appointments",
)
_RUNTIME_DISPLAY_ACTION_TERMS = (
    "issued",
    "announced",
    "announce",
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
    "mou",
    "memorandum of understanding",
    "signed",
    "update",
    "updated",
    "launch",
    "launches",
    "launched",
    "appoint",
    "appointed",
    "appointment",
    "政策",
    "监管",
    "要求",
    "公告",
    "通知",
    "收紧",
    "调整",
    "暂停",
    "禁止",
    "批准",
    "签署",
    "生效",
    "实施",
    "处罚",
    "撤销",
    "吊销",
)
_RUNTIME_DISPLAY_INFORMATIONAL_TERMS = (
    "summit",
    "conference",
    "forum",
    "seminar",
    "workshop",
    "panel discussion",
    "stakeholder engagement",
    "market analysis",
    "market outlook",
    "social trend",
    "joblessness",
    "youth unemployment",
    "consumer trend",
    "lifestyle",
    "排名",
    "评测",
    "论坛",
    "峰会",
    "研讨会",
    "市场分析",
    "生活方式",
)
_RUNTIME_DISPLAY_REJECTION_TERMS = (
    "与博彩监管无关",
    "不涉及博彩监管变化",
    "不涉及博彩",
    "未见任何赌博政策",
    "暂无有效新闻内容",
    "without policy action",
    "contains no gambling policy action",
    "unrelated to gambling regulation",
    "does not announce any gambling policy change",
)


@dataclass(slots=True)
class QAArticleCitation:
    event_id: UUID
    article_id: UUID
    score: float
    title: str | None
    source_name: str | None
    source_tier: SourceTier | None
    url: str | None
    published_at: datetime | None
    snippet: str

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class QARetrievalItem:
    event_id: UUID
    score: float
    countries: list[CountryCode]
    policy_type: PolicyType | None
    impact_rating: ImpactRating | None
    current_state: EventState | None
    effective_date: date | None
    summary_zh: str | None
    summary_en: str | None
    issuing_body: str | None
    source_count: int
    knowledge_conflict: bool
    article_citations: list[QAArticleCitation] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class QATimeScope:
    label: str | None
    cutoff: datetime | None
    end_at: datetime | None = None
    expanded: bool = False
    basis: str = "source_published_at"
    requested_recent: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "label": self.label,
            "cutoff": self.cutoff.isoformat() if self.cutoff is not None else None,
            "end_at": self.end_at.isoformat() if self.end_at is not None else None,
            "expanded": self.expanded,
            "basis": self.basis,
            "requested_recent": self.requested_recent,
        }


@dataclass(slots=True)
class QARetrievalResult:
    query: str
    retrieval_mode: str
    used_fallback: bool
    items: list[QARetrievalItem]
    time_scope: QATimeScope | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "query": self.query,
            "retrieval_mode": self.retrieval_mode,
            "used_fallback": self.used_fallback,
            "candidate_count": len(self.items),
            "items": [item.to_dict() for item in self.items],
            "time_scope": self.time_scope.to_dict() if self.time_scope is not None else None,
        }


@dataclass(slots=True)
class QAAnswerResult:
    query: str
    answer: str
    provider: str
    used_llm: bool
    retrieval_mode: str
    used_fallback: bool
    used_retrieval_fallback: bool
    used_answer_fallback: bool
    citation_count: int
    citations: list[QARetrievalItem]
    time_scope: QATimeScope | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "query": self.query,
            "answer": self.answer,
            "provider": self.provider,
            "used_llm": self.used_llm,
            "retrieval_mode": self.retrieval_mode,
            "used_fallback": self.used_fallback,
            "used_retrieval_fallback": self.used_retrieval_fallback,
            "used_answer_fallback": self.used_answer_fallback,
            "citation_count": self.citation_count,
            "citations": [item.to_dict() for item in self.citations],
            "time_scope": self.time_scope.to_dict() if self.time_scope is not None else None,
        }


@dataclass(slots=True)
class QAUsageProviderSummary:
    provider: str
    count: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class QAUsageRetrievalModeSummary:
    retrieval_mode: str
    count: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class QAUsageTrendPoint:
    date: date
    request_count: int
    llm_count: int
    retrieval_fallback_count: int
    answer_fallback_count: int
    success_count: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class QAUsageSummary:
    days: int
    start_date: date
    end_date: date
    total_requests: int
    successful_requests: int
    llm_requests: int
    heuristic_requests: int
    retrieval_fallback_requests: int
    answer_fallback_requests: int
    average_citation_count: float
    average_latency_ms: float
    by_provider: list[QAUsageProviderSummary]
    by_retrieval_mode: list[QAUsageRetrievalModeSummary]
    daily_usage: list[QAUsageTrendPoint]

    def to_dict(self) -> dict[str, object]:
        return {
            "days": self.days,
            "start_date": self.start_date.isoformat(),
            "end_date": self.end_date.isoformat(),
            "total_requests": self.total_requests,
            "successful_requests": self.successful_requests,
            "llm_requests": self.llm_requests,
            "heuristic_requests": self.heuristic_requests,
            "retrieval_fallback_requests": self.retrieval_fallback_requests,
            "answer_fallback_requests": self.answer_fallback_requests,
            "average_citation_count": self.average_citation_count,
            "average_latency_ms": self.average_latency_ms,
            "by_provider": [item.to_dict() for item in self.by_provider],
            "by_retrieval_mode": [item.to_dict() for item in self.by_retrieval_mode],
            "daily_usage": [item.to_dict() for item in self.daily_usage],
        }


@dataclass(slots=True)
class QARecentTrace:
    id: UUID
    created_at: datetime
    query_text: str
    countries: list[str]
    provider: str | None
    used_llm: bool
    retrieval_mode: str
    used_retrieval_fallback: bool
    used_answer_fallback: bool
    success: bool
    citation_count: int
    latency_ms: int
    top_event_id: UUID | None
    error_message: str | None
    details: dict[str, object]
    agent_trace: dict[str, object]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class QARecentTraceWindowMeta:
    limit: int
    offset: int
    scanned_rows: int
    max_scan_rows: int
    batch_size: int
    matched_count: int
    returned_count: int
    truncated: bool

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class QARecentTraceWindow:
    traces: list[QARecentTrace]
    meta: QARecentTraceWindowMeta

    def to_dict(self) -> dict[str, object]:
        return {
            "traces": [item.to_dict() for item in self.traces],
            "meta": self.meta.to_dict(),
        }


def _normalize_text(value: object) -> str:
    if value is None:
        return ""
    return _SPACE_RE.sub(" ", str(value).strip())


def _sanitize_public_lark_context(value: object) -> dict[str, object]:
    context = dict(value or {}) if isinstance(value, dict) else {}
    return {
        "has_source_binding": bool(
            str(context.get("source_message_id") or "").strip()
            and str(context.get("source_chat_id") or "").strip()
        ),
        "has_reply_binding": bool(
            str(context.get("reply_message_id") or "").strip()
            and str(context.get("reply_chat_id") or "").strip()
        ),
    }


def _sanitize_public_agent_trace(value: object) -> dict[str, object]:
    trace = dict(value or {}) if isinstance(value, dict) else {}
    sanitized = dict(trace)
    sanitized["memory_context_present"] = bool(trace.get("memory_context"))
    sanitized["memory_context"] = None
    metadata = dict(trace.get("metadata") or {}) if isinstance(trace.get("metadata"), dict) else {}
    if metadata.get("lark_context") is not None:
        metadata["lark_context"] = _sanitize_public_lark_context(metadata.get("lark_context"))
    if metadata:
        sanitized["metadata"] = metadata
    return sanitized


def _sanitize_public_qa_details(value: object) -> dict[str, object]:
    details = dict(value or {}) if isinstance(value, dict) else {}
    sanitized = dict(details)
    if sanitized.get("lark_context") is not None:
        sanitized["lark_context"] = _sanitize_public_lark_context(sanitized.get("lark_context"))
    if sanitized.get("agent_trace") is not None:
        sanitized["agent_trace"] = _sanitize_public_agent_trace(sanitized.get("agent_trace"))
    return sanitized


def _event_text(event: PolicyEvent) -> str:
    parts: list[str] = []
    if event.summary_zh:
        parts.append(event.summary_zh)
    if event.summary_en:
        parts.append(event.summary_en)
    if event.issuing_body:
        parts.append(event.issuing_body)
    if event.policy_type:
        parts.append(
            str(
                event.policy_type.value
                if hasattr(event.policy_type, "value")
                else event.policy_type
            )
        )
    if event.effective_date is not None:
        parts.append(event.effective_date.isoformat())
    return " | ".join(parts)


def _country_values(countries: list[CountryCode]) -> set[str]:
    return {country.value if hasattr(country, "value") else str(country) for country in countries}


def _event_matches_countries(event: PolicyEvent, countries: list[CountryCode]) -> bool:
    if not countries:
        return True
    expected = _country_values(countries)
    actual = {
        country.value if hasattr(country, "value") else str(country)
        for country in event.countries or []
    }
    return bool(expected & actual)


def _build_retrieval_item(event: PolicyEvent, *, score: float) -> QARetrievalItem:
    return QARetrievalItem(
        event_id=event.id,
        score=round(float(score), 6),
        countries=list(event.countries or []),
        policy_type=event.policy_type,
        impact_rating=event.impact_rating,
        current_state=event.current_state,
        effective_date=event.effective_date,
        summary_zh=event.summary_zh,
        summary_en=event.summary_en,
        issuing_body=event.issuing_body,
        source_count=int(event.source_count or 0),
        knowledge_conflict=bool(event.knowledge_conflict),
    )


def _event_reference_datetime(event: PolicyEvent) -> datetime | None:
    if event.first_seen_at is not None:
        return event.first_seen_at
    if event.effective_date is not None:
        return datetime.combine(event.effective_date, dt_time.min, tzinfo=UTC)
    return event.created_at


def _recent_cutoff(days: int, *, now: datetime | None = None) -> datetime:
    current = now or datetime.now(UTC)
    return current - timedelta(days=max(1, days))


def _start_of_week(current: datetime) -> datetime:
    return datetime.combine(
        (current - timedelta(days=current.weekday())).date(),
        dt_time.min,
        tzinfo=UTC,
    )


def _start_of_previous_week(current: datetime) -> datetime:
    return _start_of_week(current) - timedelta(days=7)


def _start_of_month(current: datetime) -> datetime:
    return datetime(current.year, current.month, 1, tzinfo=UTC)


def _start_of_previous_month(current: datetime) -> datetime:
    if current.month == 1:
        return datetime(current.year - 1, 12, 1, tzinfo=UTC)
    return datetime(current.year, current.month - 1, 1, tzinfo=UTC)


def _start_of_year(current: datetime) -> datetime:
    return datetime(current.year, 1, 1, tzinfo=UTC)


def _start_of_previous_year(current: datetime) -> datetime:
    return datetime(current.year - 1, 1, 1, tzinfo=UTC)


def _month_since_cutoff(*, year: int, month: int) -> datetime | None:
    if month < 1 or month > 12:
        return None
    return datetime(year, month, 1, tzinfo=UTC)


def _build_recent_time_scope(
    *,
    label: str,
    cutoff: datetime,
    end_at: datetime | None = None,
) -> QATimeScope:
    return QATimeScope(
        label=label,
        cutoff=cutoff,
        end_at=end_at,
        expanded=False,
        basis="source_published_at",
        requested_recent=True,
    )


def _start_of_day(value: datetime) -> datetime:
    current = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return datetime(current.year, current.month, current.day, tzinfo=current.tzinfo or UTC)


def _detect_time_scope(query: str, *, now: datetime | None = None) -> QATimeScope | None:
    normalized_query = _normalize_text(query)
    if not normalized_query:
        return None
    current = now or datetime.now(UTC)

    for pattern in _EXPLICIT_YEAR_MONTH_SINCE_PATTERNS:
        match = pattern.search(normalized_query)
        if match is None:
            continue
        year = int(match.group("year"))
        month = int(match.group("month"))
        cutoff = _month_since_cutoff(year=year, month=month)
        if cutoff is None:
            continue
        return _build_recent_time_scope(
            label=f"{year}年{month}月以来",
            cutoff=cutoff,
        )

    for pattern in _EXPLICIT_MONTH_SINCE_PATTERNS:
        match = pattern.search(normalized_query)
        if match is None:
            continue
        month = int(match.group("month"))
        cutoff = _month_since_cutoff(year=current.year, month=month)
        if cutoff is None:
            continue
        return _build_recent_time_scope(
            label=f"{current.year}年{month}月以来",
            cutoff=cutoff,
        )

    for pattern in _EXPLICIT_DAYS_PATTERNS:
        match = pattern.search(normalized_query)
        if match is not None:
            days = max(1, int(match.group("days")))
            cutoff = _recent_cutoff(days, now=current)
            return _build_recent_time_scope(
                label=f"近{days}天",
                cutoff=cutoff,
            )

    if any(pattern.search(normalized_query) for pattern in _CURRENT_DAY_PATTERNS):
        return _build_recent_time_scope(
            label="今天",
            cutoff=_start_of_day(current),
            end_at=current,
        )

    if any(pattern.search(normalized_query) for pattern in _PREVIOUS_DAY_PATTERNS):
        start_today = _start_of_day(current)
        return _build_recent_time_scope(
            label="昨天",
            cutoff=start_today - timedelta(days=1),
            end_at=start_today,
        )

    if any(pattern.search(normalized_query) for pattern in _CURRENT_WEEK_PATTERNS):
        return _build_recent_time_scope(
            label="本周",
            cutoff=_start_of_week(current),
        )

    if any(pattern.search(normalized_query) for pattern in _PREVIOUS_WEEK_PATTERNS):
        return _build_recent_time_scope(
            label="上周",
            cutoff=_start_of_previous_week(current),
            end_at=_start_of_week(current),
        )

    if any(pattern.search(normalized_query) for pattern in _ROLLING_WEEK_PATTERNS):
        return _build_recent_time_scope(
            label="近7天",
            cutoff=_recent_cutoff(7, now=current),
        )

    if any(pattern.search(normalized_query) for pattern in _CURRENT_MONTH_PATTERNS):
        return _build_recent_time_scope(
            label="本月",
            cutoff=_start_of_month(current),
        )

    if any(pattern.search(normalized_query) for pattern in _PREVIOUS_MONTH_PATTERNS):
        return _build_recent_time_scope(
            label="上月",
            cutoff=_start_of_previous_month(current),
            end_at=_start_of_month(current),
        )

    if any(pattern.search(normalized_query) for pattern in _ROLLING_MONTH_PATTERNS):
        return _build_recent_time_scope(
            label="近30天",
            cutoff=_recent_cutoff(30, now=current),
        )

    if any(pattern.search(normalized_query) for pattern in _EXPLICIT_HALF_YEAR_PATTERNS):
        return _build_recent_time_scope(
            label="近180天",
            cutoff=_recent_cutoff(180, now=current),
        )

    if any(pattern.search(normalized_query) for pattern in _CURRENT_YEAR_PATTERNS):
        return _build_recent_time_scope(
            label=f"{current.year}年初至今",
            cutoff=_start_of_year(current),
        )

    if any(pattern.search(normalized_query) for pattern in _PREVIOUS_YEAR_PATTERNS):
        return _build_recent_time_scope(
            label="去年",
            cutoff=_start_of_previous_year(current),
            end_at=_start_of_year(current),
        )

    if _is_recent_query(normalized_query):
        cutoff = _recent_cutoff(_DEFAULT_RECENT_WINDOW_DAYS, now=current)
        return _build_recent_time_scope(
            label=_time_scope_label(_DEFAULT_RECENT_WINDOW_DAYS),
            cutoff=cutoff,
        )

    return None


def _event_latest_article_datetime(
    session: Session,
    event_ids: list[UUID],
    *,
    end_at: datetime | None = None,
) -> dict[UUID, datetime]:
    if not event_ids:
        return {}
    stmt = (
        sa.select(
            EventSource.event_id,
            sa.func.max(CleanedArticle.published_at),
        )
        .join(CleanedArticle, EventSource.article_id == CleanedArticle.id)
        .where(EventSource.event_id.in_(event_ids))
        .where(CleanedArticle.deleted_at.is_(None))
    )
    if end_at is not None:
        stmt = stmt.where(CleanedArticle.published_at < end_at)
    stmt = stmt.group_by(EventSource.event_id)
    return {
        event_id: latest_at
        for event_id, latest_at in session.execute(stmt).all()
        if latest_at is not None
    }


def _is_recent_query(query: str) -> bool:
    return bool(_RECENT_QUERY_RE.search(query))


def _time_scope_label(days: int) -> str:
    return f"近{max(1, days)}天"


def _build_time_scope(
    *,
    base_scope: QATimeScope | None,
    requested_recent: bool,
    cutoff: datetime | None,
    end_at: datetime | None,
    expanded: bool,
) -> QATimeScope | None:
    if base_scope is None and not requested_recent:
        return None
    if cutoff is None:
        return QATimeScope(
            label=getattr(base_scope, "label", None),
            cutoff=None,
            end_at=getattr(base_scope, "end_at", None),
            expanded=expanded,
            basis=getattr(base_scope, "basis", "source_published_at"),
            requested_recent=True,
        )
    current = datetime.now(UTC)
    if base_scope is not None and getattr(base_scope, "label", None):
        label = str(base_scope.label)
        if expanded and label == _time_scope_label(_DEFAULT_RECENT_WINDOW_DAYS):
            label = _time_scope_label(_EXTENDED_RECENT_WINDOW_DAYS)
        return QATimeScope(
            label=label,
            cutoff=cutoff,
            end_at=end_at if end_at is not None else getattr(base_scope, "end_at", None),
            expanded=expanded,
            basis=getattr(base_scope, "basis", "source_published_at"),
            requested_recent=True,
        )
    days = max(1, (current.date() - cutoff.date()).days)
    return QATimeScope(
        label=_time_scope_label(days),
        cutoff=cutoff,
        end_at=end_at,
        expanded=expanded,
        basis="source_published_at",
        requested_recent=True,
    )


def _runtime_display_scope_text(item: QARetrievalItem) -> str:
    parts: list[str] = [
        str(item.summary_zh or "").strip(),
        str(item.summary_en or "").strip(),
        str(item.issuing_body or "").strip(),
    ]
    for citation in item.article_citations:
        parts.extend(
            [
                str(citation.title or "").strip(),
                str(citation.snippet or "").strip(),
                str(citation.source_name or "").strip(),
            ]
        )
    return "\n".join(part for part in parts if part)


def _runtime_display_article_texts(item: QARetrievalItem) -> list[str]:
    texts = []
    for citation in item.article_citations:
        text = "\n".join(
            part
            for part in (
                str(citation.title or "").strip(),
                str(citation.snippet or "").strip(),
                str(citation.source_name or "").strip(),
            )
            if part
        ).strip()
        if text:
            texts.append(text)
    if texts:
        return texts
    fallback = _runtime_display_scope_text(item)
    return [fallback] if fallback else []


def _runtime_evidence_scope_text(item: QARetrievalItem) -> str:
    return "\n".join(text for text in _runtime_display_article_texts(item) if text).strip()


@lru_cache(maxsize=512)
def _runtime_term_regex(term: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![a-z]){re.escape(term.lower())}(?![a-z])")


def _runtime_term_present(text: str, term: str) -> bool:
    normalized_text = text.lower()
    if any(ord(char) > 127 for char in term):
        return term.lower() in normalized_text
    return _runtime_term_regex(term).search(normalized_text) is not None


def _runtime_contains_any_term(text: str, terms: tuple[str, ...]) -> bool:
    normalized = _normalize_text(text).lower()
    if not normalized:
        return False
    return any(_runtime_term_present(normalized, term) for term in terms)


def _runtime_contains_country_anchor(text: str, country: CountryCode) -> bool:
    normalized = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", _normalize_text(text).lower()).strip()
    if not normalized:
        return False
    for pattern in country_alias_patterns().get(country, ()):
        normalized_pattern = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", pattern.lower()).strip()
        if not normalized_pattern or not country_pattern_matches(normalized, normalized_pattern):
            continue
        if pattern.isascii():
            escaped = re.escape(pattern.lower())
            negated_pattern = re.compile(
                rf"(?:did\s+not|does\s+not|not|without)\s+(?:\w+\s+){{0,6}}{escaped}"
            )
            if negated_pattern.search(normalized):
                continue
        return True
    return False


def _runtime_item_country_consistent(
    item: QARetrievalItem,
    requested_countries: list[CountryCode],
) -> bool:
    if not requested_countries:
        return True
    scope_text = _runtime_evidence_scope_text(item)
    if not scope_text:
        return False
    if is_out_of_scope_foreign_article(scope_text):
        return False
    for country in requested_countries:
        if _runtime_contains_country_anchor(scope_text, country):
            return True
    if any(
        _runtime_contains_country_anchor(scope_text, other_country)
        for other_country in CountryCode
        if other_country not in requested_countries
    ):
        return False
    return False


def _runtime_item_explicitly_irrelevant(item: QARetrievalItem) -> bool:
    return _runtime_contains_any_term(
        _runtime_display_scope_text(item),
        _RUNTIME_DISPLAY_REJECTION_TERMS,
    )


def _runtime_item_has_gambling_signal(item: QARetrievalItem) -> bool:
    return any(
        _runtime_contains_any_term(text, _RUNTIME_DISPLAY_GAMBLING_TERMS)
        for text in _runtime_display_article_texts(item)
    )


def _runtime_item_has_policy_signal(item: QARetrievalItem) -> bool:
    evidence_text = _runtime_evidence_scope_text(item)
    if _runtime_contains_any_term(evidence_text, _RUNTIME_DISPLAY_POLICY_TERMS):
        return True
    if item.policy_type in {None, PolicyType.OTHER}:
        return False
    return _runtime_item_has_action_marker(item)


def _runtime_item_has_action_marker(item: QARetrievalItem) -> bool:
    return _runtime_contains_any_term(
        _runtime_evidence_scope_text(item),
        _RUNTIME_DISPLAY_ACTION_TERMS,
    )


def _runtime_item_has_informational_noise(item: QARetrievalItem) -> bool:
    return any(
        _runtime_contains_any_term(text, _RUNTIME_DISPLAY_INFORMATIONAL_TERMS)
        for text in _runtime_display_article_texts(item)
    )


def _runtime_item_is_weak_single_source_policy_claim(item: QARetrievalItem) -> bool:
    citations = list(item.article_citations or [])
    if not citations:
        return False
    if int(getattr(item, "source_count", 0) or 0) > 1:
        return False
    if not all(citation.source_tier in {SourceTier.T3, SourceTier.T4} for citation in citations):
        return False
    if getattr(item, "policy_type", None) in {None, PolicyType.OTHER}:
        return False
    if _runtime_item_has_action_marker(item):
        return False
    if str(getattr(item, "issuing_body", None) or "").strip():
        return False
    return True


def _should_apply_display_guardrails(query: str) -> bool:
    normalized = _normalize_text(query)
    if not normalized:
        return False
    return any(
        marker in normalized
        for marker in (
            "今天",
            "今日",
            "昨天",
            "最近",
            "近期",
            "新闻",
            "动态",
            "消息",
            "latest",
            "recent",
            "today",
            "yesterday",
        )
    )


def filter_displayable_latest_news_items(
    items: list[QARetrievalItem],
    *,
    query: str,
    requested_countries: list[CountryCode] | None = None,
) -> list[QARetrievalItem]:
    if not items:
        return []
    if not _should_apply_display_guardrails(query):
        return items
    effective_countries = list(requested_countries or [])
    filtered: list[QARetrievalItem] = []
    for item in items:
        if _runtime_item_explicitly_irrelevant(item):
            continue
        if not _runtime_item_country_consistent(item, effective_countries):
            continue
        if not _runtime_item_has_gambling_signal(item):
            continue
        if not _runtime_item_has_policy_signal(item):
            continue
        has_action_marker = _runtime_item_has_action_marker(item)
        has_informational_noise = _runtime_item_has_informational_noise(item)
        all_lower_tier = bool(item.article_citations) and all(
            citation.source_tier in {SourceTier.T3, SourceTier.T4}
            for citation in item.article_citations
        )
        if item.policy_type == PolicyType.OTHER and item.impact_rating in {
            None,
            ImpactRating.LOW,
        } and not has_action_marker:
            continue
        if _runtime_item_is_weak_single_source_policy_claim(item):
            continue
        if has_informational_noise and not has_action_marker:
            continue
        if all_lower_tier and not has_action_marker and item.policy_type in {
            None,
            PolicyType.OTHER,
        }:
            continue
        filtered.append(item)
    return filtered


def _is_within_time_scope(
    reference_dt: datetime | None,
    *,
    cutoff: datetime | None,
    end_at: datetime | None = None,
) -> bool:
    if reference_dt is None:
        return False
    if cutoff is not None and reference_dt < cutoff:
        return False
    if end_at is not None and reference_dt >= end_at:
        return False
    return True


def _event_meets_cutoff(
    event: PolicyEvent,
    *,
    cutoff: datetime | None,
    end_at: datetime | None = None,
) -> bool:
    if cutoff is None and end_at is None:
        return True
    reference_dt = _event_reference_datetime(event)
    return _is_within_time_scope(reference_dt, cutoff=cutoff, end_at=end_at)


def _apply_recent_cutoff(
    items: list[QARetrievalItem],
    event_map: dict[UUID, PolicyEvent],
    *,
    cutoff: datetime | None,
    end_at: datetime | None = None,
    recent_map: dict[UUID, datetime] | None = None,
) -> list[QARetrievalItem]:
    if cutoff is None and end_at is None:
        return items
    lookup = recent_map or {}
    filtered: list[QARetrievalItem] = []
    for item in items:
        reference_dt = lookup.get(item.event_id)
        if _is_within_time_scope(reference_dt, cutoff=cutoff, end_at=end_at):
            filtered.append(item)
    return filtered


def _score_recentness(
    event: PolicyEvent,
    *,
    cutoff: datetime | None,
    reference_dt: datetime | None = None,
) -> float:
    if cutoff is None:
        return 0.0
    current_reference = reference_dt or _event_reference_datetime(event)
    if current_reference is None:
        return -1.0
    age_seconds = max(0.0, (datetime.now(UTC) - current_reference).total_seconds())
    return -age_seconds


def _rank_items(
    items: list[QARetrievalItem],
    event_map: dict[UUID, PolicyEvent],
    *,
    prefer_recent: bool,
    limit: int,
    cutoff: datetime | None = None,
    recent_map: dict[UUID, datetime] | None = None,
) -> list[QARetrievalItem]:
    lookup = recent_map or {}
    ranked = list(items)
    ranked.sort(
        key=lambda item: (
            _score_recentness(
                event_map[item.event_id],
                cutoff=cutoff,
                reference_dt=lookup.get(item.event_id),
            )
            if prefer_recent
            else 0.0,
            item.score,
            int(event_map[item.event_id].source_count or 0),
        ),
        reverse=True,
    )
    return ranked[:limit]


def _fetch_events_by_ids(session: Session, event_ids: list[UUID]) -> list[PolicyEvent]:
    if not event_ids:
        return []
    stmt = (
        sa.select(PolicyEvent)
        .where(PolicyEvent.deleted_at.is_(None))
        .where(PolicyEvent.id.in_(event_ids))
    )
    rows = list(session.scalars(stmt).all())
    event_map = {event.id: event for event in rows}
    return [event_map[event_id] for event_id in event_ids if event_id in event_map]


def _locked_event_ids(details_context: dict[str, object] | None) -> list[UUID]:
    if not isinstance(details_context, dict):
        return []
    raw_values = details_context.get("locked_event_ids")
    if not isinstance(raw_values, list):
        return []
    result: list[UUID] = []
    seen: set[UUID] = set()
    for value in raw_values:
        try:
            event_id = UUID(str(value))
        except (TypeError, ValueError):
            continue
        if event_id in seen:
            continue
        seen.add(event_id)
        result.append(event_id)
    return result


def _recent_events_for_qa(
    session: Session,
    *,
    limit: int,
    cutoff: datetime | None = None,
    end_at: datetime | None = None,
) -> list[PolicyEvent]:
    stmt = (
        sa.select(PolicyEvent)
        .where(PolicyEvent.deleted_at.is_(None))
        .where(PolicyEvent.source_count > 0)
        .order_by(PolicyEvent.updated_at.desc(), PolicyEvent.created_at.desc())
        .limit(max(1, limit))
    )
    events = list(session.scalars(stmt).all())
    if cutoff is None and end_at is None:
        return events
    return [event for event in events if _event_meets_cutoff(event, cutoff=cutoff, end_at=end_at)]


def _query_vector_quality(query: str) -> tuple[list[float], bool]:
    query_vector = embed_text(query)
    has_signal = any(abs(value) > 0 for value in query_vector)
    return query_vector, has_signal


def _retrieve_with_qdrant(
    session: Session,
    *,
    query: str,
    countries: list[CountryCode],
    limit: int,
    cutoff: datetime | None = None,
    end_at: datetime | None = None,
    prefer_recent: bool = False,
    locked_event_ids: list[UUID] | None = None,
) -> list[QARetrievalItem]:
    effective_locked_event_ids = list(locked_event_ids or [])
    query_vector, has_signal = _query_vector_quality(query)
    if not has_signal:
        return []
    hits = PolicyQdrantClient().search_candidate_events(
        query_vector,
        {
            "countries": [country.value for country in countries],
            "limit": max(20, limit * 5),
            "created_after": None,
        },
    )
    event_ids: list[UUID] = []
    score_map: dict[UUID, float] = {}
    for hit in hits:
        try:
            event_id = UUID(str(hit.get("id")))
        except (TypeError, ValueError):
            continue
        event_ids.append(event_id)
        score_map[event_id] = float(hit.get("score") or 0.0)
    events = _fetch_events_by_ids(session, event_ids)
    if effective_locked_event_ids:
        locked_event_id_set = set(effective_locked_event_ids)
        events = [event for event in events if event.id in locked_event_id_set]
    event_map = {event.id: event for event in events}
    recent_map = (
        _event_latest_article_datetime(session, list(event_map), end_at=end_at)
        if prefer_recent or cutoff is not None or end_at is not None
        else {}
    )
    items = [
        _build_retrieval_item(event, score=score_map.get(event.id, 0.0))
        for event in events
        if _event_matches_countries(event, countries)
    ]
    items = _apply_recent_cutoff(
        items,
        event_map,
        cutoff=cutoff,
        end_at=end_at,
        recent_map=recent_map,
    )
    return _rank_items(
        items,
        event_map,
        prefer_recent=prefer_recent,
        limit=limit,
        cutoff=cutoff,
        recent_map=recent_map,
    )


def _retrieve_with_heuristics(
    session: Session,
    *,
    query: str,
    countries: list[CountryCode],
    limit: int,
    cutoff: datetime | None = None,
    end_at: datetime | None = None,
    prefer_recent: bool = False,
    locked_event_ids: list[UUID] | None = None,
) -> list[QARetrievalItem]:
    effective_locked_event_ids = list(locked_event_ids or [])
    query_vector, has_signal = _query_vector_quality(query)
    if effective_locked_event_ids:
        candidates = _fetch_events_by_ids(session, effective_locked_event_ids)
    else:
        candidates = _recent_events_for_qa(
            session,
            limit=max(40, limit * 20),
            cutoff=cutoff,
            end_at=end_at,
        )
    recent_map = (
        _event_latest_article_datetime(
            session,
            [event.id for event in candidates],
            end_at=end_at,
        )
        if prefer_recent or cutoff is not None or end_at is not None
        else {}
    )
    scored: list[tuple[float, PolicyEvent]] = []
    query_terms = set(_query_terms(query))
    for event in candidates:
        if not _event_matches_countries(event, countries):
            continue
        reference_dt = recent_map.get(event.id)
        if cutoff is not None or end_at is not None:
            if not _is_within_time_scope(reference_dt, cutoff=cutoff, end_at=end_at):
                continue
        event_text = _event_text(event)
        score = cosine_similarity(query_vector, embed_text(event_text)) if has_signal else 0.0
        if query_terms:
            lowered = event_text.casefold()
            overlap = sum(1 for term in query_terms if term in lowered)
            score += overlap * 0.08
        if score <= 0:
            continue
        scored.append((score, event))
    scored.sort(
        key=lambda item: (
            _score_recentness(item[1], cutoff=cutoff, reference_dt=recent_map.get(item[1].id))
            if prefer_recent
            else 0.0,
            item[0],
            int(item[1].source_count or 0),
        ),
        reverse=True,
    )
    return [_build_retrieval_item(event, score=score) for score, event in scored[:limit]]


def _query_terms(query: str) -> list[str]:
    seen: set[str] = set()
    terms: list[str] = []
    for match in _WORD_RE.finditer(query.lower()):
        term = match.group(0)
        if term in seen:
            continue
        seen.add(term)
        terms.append(term)
        if len(terms) >= 6:
            break
    return terms


def _article_search_text(title: str | None, summary: str | None, clean_text: str) -> str:
    parts = [value for value in (title, summary, clean_text[:1000]) if value]
    return _normalize_text(" ".join(parts))


def _extract_snippet(text: str, query: str, *, max_length: int = 240) -> str:
    normalized = _normalize_text(text)
    if not normalized:
        return ""

    lowered = normalized.lower()
    best_index = -1
    for term in _query_terms(query):
        best_index = lowered.find(term)
        if best_index >= 0:
            break

    if best_index < 0:
        return normalized[:max_length].strip()

    start = max(0, best_index - max_length // 3)
    end = min(len(normalized), start + max_length)
    snippet = normalized[start:end].strip()
    if start > 0:
        snippet = f"...{snippet}"
    if end < len(normalized):
        snippet = f"{snippet}..."
    return snippet


def _attach_article_citations(
    session: Session,
    *,
    query: str,
    items: list[QARetrievalItem],
) -> list[QARetrievalItem]:
    event_ids = [item.event_id for item in items]
    if not event_ids:
        return items

    query_vector = embed_text(query)
    stmt = (
        sa.select(
            EventSource.event_id,
            CleanedArticle.id,
            CleanedArticle.title,
            CleanedArticle.clean_text,
            CleanedArticle.semantic_summary,
            CleanedArticle.published_at,
            Source.name,
            Source.source_tier,
            RawContent.canonical_url,
            RawContent.url,
        )
        .join(CleanedArticle, EventSource.article_id == CleanedArticle.id)
        .join(Source, CleanedArticle.source_id == Source.id)
        .join(RawContent, CleanedArticle.raw_content_id == RawContent.id)
        .where(EventSource.event_id.in_(event_ids))
        .where(CleanedArticle.deleted_at.is_(None))
    )
    rows = session.execute(stmt).all()

    grouped: dict[UUID, list[tuple[float, QAArticleCitation]]] = {
        event_id: [] for event_id in event_ids
    }
    for (
        event_id,
        article_id,
        title,
        clean_text,
        semantic_summary,
        published_at,
        source_name,
        source_tier,
        canonical_url,
        raw_url,
    ) in rows:
        search_text = _article_search_text(title, semantic_summary, clean_text)
        if not search_text:
            continue
        score = cosine_similarity(query_vector, embed_text(search_text))
        citation = QAArticleCitation(
            event_id=event_id,
            article_id=article_id,
            score=round(float(score), 6),
            title=title,
            source_name=source_name,
            source_tier=source_tier,
            url=canonical_url or raw_url,
            published_at=published_at,
            snippet=_extract_snippet(clean_text, query),
        )
        grouped.setdefault(event_id, []).append((score, citation))

    for item in items:
        ranked = sorted(
            grouped.get(item.event_id, []),
            key=lambda entry: (entry[0], entry[1].published_at or datetime.min.replace(tzinfo=UTC)),
            reverse=True,
        )
        item.article_citations = [
            citation for _score, citation in ranked[:_MAX_ARTICLE_CITATIONS_PER_EVENT]
        ]
    return items


def retrieve_policy_context(
    session: Session,
    *,
    query: str,
    countries: list[CountryCode] | None = None,
    limit: int = 3,
    details_context: dict[str, object] | None = None,
) -> QARetrievalResult:
    normalized_query = " ".join(query.split())
    effective_countries = list(countries or [])
    locked_event_ids = _locked_event_ids(details_context)
    if not normalized_query:
        return QARetrievalResult(
            query=query,
            retrieval_mode="none",
            used_fallback=False,
            items=[],
        )

    requested_time_scope = _detect_time_scope(normalized_query)
    prefer_recent = requested_time_scope is not None
    time_windows: list[tuple[datetime | None, datetime | None]] = [(None, None)]
    if prefer_recent and requested_time_scope is not None:
        time_windows = [
            (
                requested_time_scope.cutoff,
                getattr(requested_time_scope, "end_at", None),
            )
        ]

    qdrant_failed = False
    qdrant_items: list[QARetrievalItem] = []
    qdrant_mode = "qdrant"
    selected_cutoff: datetime | None = None
    selected_end_at: datetime | None = None
    time_scope_expanded = False
    for index, (cutoff, end_at) in enumerate(time_windows):
        try:
            candidate_items = _retrieve_with_qdrant(
                session,
                query=normalized_query,
                countries=effective_countries,
                limit=limit,
                cutoff=cutoff,
                end_at=end_at,
                prefer_recent=prefer_recent,
                locked_event_ids=locked_event_ids,
            )
        except Exception:
            qdrant_items = []
            qdrant_failed = True
            break
        if not candidate_items:
            continue
        qdrant_items = candidate_items
        selected_cutoff = cutoff
        selected_end_at = end_at
        time_scope_expanded = bool(prefer_recent and index > 0)
        if cutoff is not None and prefer_recent:
            qdrant_mode = "qdrant_recent" if index == 0 else "qdrant_recent_extended"
        if not prefer_recent or index > 0 or len(candidate_items) >= _MIN_RECENT_RESULTS:
            break

    if qdrant_items:
        try:
            qdrant_items = _attach_article_citations(
                session,
                query=normalized_query,
                items=qdrant_items,
            )
        except Exception as exc:  # pragma: no cover
            logger.warning("qa.attach_article_citations_failed", error=str(exc))
        qdrant_items = filter_displayable_latest_news_items(
            qdrant_items,
            query=normalized_query,
            requested_countries=effective_countries,
        )
        if not qdrant_items:
            qdrant_mode = "qdrant"
        else:
            return QARetrievalResult(
                query=normalized_query,
                retrieval_mode=qdrant_mode,
                used_fallback=False,
                items=qdrant_items,
                time_scope=_build_time_scope(
                    base_scope=requested_time_scope,
                    requested_recent=prefer_recent,
                    cutoff=selected_cutoff,
                    end_at=selected_end_at,
                    expanded=time_scope_expanded,
                ),
            )

    heuristic_items: list[QARetrievalItem] = []
    heuristic_mode = "heuristic_fallback" if qdrant_failed else "heuristic"
    selected_cutoff = None
    selected_end_at = None
    time_scope_expanded = False
    for index, (cutoff, end_at) in enumerate(time_windows):
        candidate_items = _retrieve_with_heuristics(
            session,
            query=normalized_query,
            countries=effective_countries,
            limit=limit,
            cutoff=cutoff,
            end_at=end_at,
            prefer_recent=prefer_recent,
            locked_event_ids=locked_event_ids,
        )
        if not candidate_items:
            continue
        heuristic_items = candidate_items
        selected_cutoff = cutoff
        selected_end_at = end_at
        time_scope_expanded = bool(prefer_recent and index > 0)
        if cutoff is not None and prefer_recent:
            heuristic_mode = (
                "heuristic_recent_fallback" if index == 0 else "heuristic_recent_extended_fallback"
            )
        if not prefer_recent or index > 0 or len(candidate_items) >= _MIN_RECENT_RESULTS:
            break

    if heuristic_items:
        try:
            heuristic_items = _attach_article_citations(
                session,
                query=normalized_query,
                items=heuristic_items,
            )
        except Exception as exc:  # pragma: no cover
            logger.warning("qa.attach_article_citations_failed", error=str(exc))
        heuristic_items = filter_displayable_latest_news_items(
            heuristic_items,
            query=normalized_query,
            requested_countries=effective_countries,
        )
        if heuristic_items:
            return QARetrievalResult(
                query=normalized_query,
                retrieval_mode=heuristic_mode,
                used_fallback=True,
                items=heuristic_items,
                time_scope=_build_time_scope(
                    base_scope=requested_time_scope,
                    requested_recent=prefer_recent,
                    cutoff=selected_cutoff,
                    end_at=selected_end_at,
                    expanded=time_scope_expanded,
                ),
            )

    return QARetrievalResult(
        query=normalized_query,
        retrieval_mode="none",
        used_fallback=qdrant_failed,
        items=[],
        time_scope=_build_time_scope(
            base_scope=requested_time_scope,
            requested_recent=prefer_recent,
            cutoff=time_windows[0][0] if prefer_recent and time_windows else None,
            end_at=time_windows[0][1] if prefer_recent and time_windows else None,
            expanded=False,
        ),
    )


def _heuristic_answer(query: str, items: list[QARetrievalItem]) -> str:
    if not items:
        return "当前未检索到相关政策事件。"

    visible_query = " ".join(str(query or "").split())
    visible_query = visible_query.split("历史记忆上下文：", 1)[0].strip()
    lead = (
        f"围绕“{visible_query}”检索到 {len(items)} 个相关事件。"
        if visible_query
        else f"检索到 {len(items)} 个相关事件。"
    )
    details = []
    for index, item in enumerate(items[:3], start=1):
        summary = item.summary_zh or item.summary_en or "暂无摘要"
        issuer = f"{item.issuing_body}：" if item.issuing_body else ""
        suffix = " 该事件存在知识库冲突待复核。" if item.knowledge_conflict else ""
        citation = ""
        if item.article_citations:
            top_citation = item.article_citations[0]
            source_name = top_citation.source_name or "来源文章"
            citation = f" 参考来源：{source_name}。"
        details.append(f"[{index}] {issuer}{summary}{suffix}{citation}".strip())
    return " ".join([lead, *details]).strip()


def _build_llm_payload(
    *,
    query: str,
    countries: list[CountryCode],
    items: list[QARetrievalItem],
    time_scope: QATimeScope | None = None,
) -> dict[str, object]:
    context: list[dict[str, object]] = []
    for event_index, item in enumerate(items[:_MAX_CONTEXT_EVENTS], start=1):
        event_ref = f"E{event_index}"
        citations: list[dict[str, object]] = []
        for citation_index, citation in enumerate(item.article_citations, start=1):
            citations.append(
                {
                    "citation_ref": f"{event_ref}-S{citation_index}",
                    "article_id": str(citation.article_id),
                    "title": citation.title,
                    "source_name": citation.source_name,
                    "published_at": (
                        citation.published_at.isoformat() if citation.published_at else None
                    ),
                    "url": citation.url,
                    "snippet": citation.snippet,
                }
            )
        context.append(
            {
                "event_ref": event_ref,
                "event_id": str(item.event_id),
                "score": item.score,
                "countries": [country.value for country in item.countries],
                "policy_type": item.policy_type.value if item.policy_type else None,
                "impact_rating": item.impact_rating.value if item.impact_rating else None,
                "current_state": item.current_state.value if item.current_state else None,
                "effective_date": item.effective_date.isoformat() if item.effective_date else None,
                "summary_zh": item.summary_zh,
                "summary_en": item.summary_en,
                "issuing_body": item.issuing_body,
                "knowledge_conflict": item.knowledge_conflict,
                "source_snippets": citations,
            }
        )

    return {
        "query": query,
        "countries": [country.value for country in countries],
        "current_date": datetime.now(UTC).date().isoformat(),
        "time_scope": time_scope.to_dict() if time_scope is not None else None,
        "context": context,
        "instructions": {
            "language": "zh-CN",
            "citation_style": "[E1-S1]",
            "mention_conflicts": True,
            "time_scope_rule": (
                "用户提到最近/近期/latest/recent或明确时间范围时，严格按time_scope过滤；"
                "若expanded为true，说明已从默认窗口扩展；回答中需明确说明时间范围。"
                "current_date 是当前日期；例如近30天表示 [cutoff, current_date]，"
                "不是 [cutoff, 证据中的某个日期]。"
            ),
        },
    }


def _normalize_answer_text(value: object) -> str | None:
    text = _normalize_text(value)
    if len(text) < 12:
        return None
    return text


def _resolve_llm_answer(
    *,
    query: str,
    countries: list[CountryCode],
    items: list[QARetrievalItem],
    time_scope: QATimeScope | None = None,
) -> tuple[str | None, str | None, dict[str, object]]:
    settings = get_settings()
    if not settings.llm_api_key or not items:
        return None, None, {}

    client = LLMClient()
    try:
        response = client.rag_qa(
            _build_llm_payload(
                query=query,
                countries=countries,
                items=items,
                time_scope=time_scope,
            )
        )
    except NotImplementedError:
        logger.info("qa.rag_provider_unavailable", provider=settings.llm_provider)
        return None, None, dict(getattr(client, "last_call_metadata", {}) or {})
    except Exception as exc:  # pragma: no cover
        logger.warning("qa.rag_provider_failed", provider=settings.llm_provider, error=str(exc))
        return None, None, dict(getattr(client, "last_call_metadata", {}) or {})

    if not isinstance(response, dict):
        logger.warning("qa.rag_provider_invalid_payload", provider=settings.llm_provider)
        return None, None, dict(getattr(client, "last_call_metadata", {}) or {})

    metadata = dict(getattr(client, "last_call_metadata", {}) or {})
    provider_name = (
        str(metadata.get("provider") or settings.llm_provider).strip() or settings.llm_provider
    )
    answer = _normalize_answer_text(response.get("answer"))
    if answer is None:
        logger.info("qa.rag_provider_answer_rejected", provider=provider_name)
        return None, provider_name, metadata

    return answer, provider_name, metadata


def _citation_count(items: list[QARetrievalItem]) -> int:
    return sum(len(item.article_citations) for item in items)


def _last_llm_error(metadata: dict[str, object]) -> str | None:
    attempts = metadata.get("attempts")
    if isinstance(attempts, list):
        for entry in reversed(attempts):
            if isinstance(entry, dict):
                error = _normalize_text(entry.get("error") or entry.get("outcome"))
                if error:
                    return error
    return None


def _safe_rollback(session: Session) -> None:
    rollback = getattr(session, "rollback", None)
    if callable(rollback):
        rollback()


def _persist_qa_query_log(
    session: Session,
    *,
    query: str,
    countries: list[CountryCode],
    provider: str,
    used_llm: bool,
    retrieval_mode: str,
    used_retrieval_fallback: bool,
    used_answer_fallback: bool,
    citations: list[QARetrievalItem],
    answer: str,
    latency_ms: int,
    llm_metadata: dict[str, object],
    details_context: dict[str, object] | None = None,
) -> None:
    try:
        session.add(
            QAQueryLog(
                query_text=query,
                countries=[country.value for country in countries],
                provider=provider,
                used_llm=used_llm,
                retrieval_mode=retrieval_mode,
                used_retrieval_fallback=used_retrieval_fallback,
                used_answer_fallback=used_answer_fallback,
                success=True,
                citation_count=_citation_count(citations),
                answer_length=len(answer),
                latency_ms=max(0, latency_ms),
                top_event_id=citations[0].event_id if citations else None,
                error_message=_last_llm_error(llm_metadata) if used_answer_fallback else None,
                details={
                    "llm_metadata": llm_metadata,
                    "citation_event_ids": [str(item.event_id) for item in citations],
                    **dict(details_context or {}),
                },
            )
        )
        session.commit()
    except Exception as exc:  # pragma: no cover
        _safe_rollback(session)
        logger.warning("qa.query_log_persist_failed", error=str(exc))


def answer_policy_question(
    session: Session,
    *,
    query: str,
    countries: list[CountryCode] | None = None,
    limit: int = 3,
    log_query: str | None = None,
    details_context: dict[str, object] | None = None,
) -> QAAnswerResult:
    started_at = time.perf_counter()
    effective_countries = list(countries or [])
    retrieval = retrieve_policy_context(
        session,
        query=query,
        countries=effective_countries,
        limit=limit,
        details_context=details_context,
    )

    heuristic_answer = _heuristic_answer(retrieval.query, retrieval.items)
    llm_answer, llm_provider, llm_metadata = _resolve_llm_answer(
        query=retrieval.query,
        countries=effective_countries,
        items=retrieval.items,
        time_scope=retrieval.time_scope,
    )

    used_llm = llm_answer is not None
    used_answer_fallback = (
        bool(retrieval.items) and not used_llm and bool(get_settings().llm_api_key)
    )
    answer = llm_answer or heuristic_answer
    provider = llm_provider if used_llm and llm_provider else "heuristic"
    citation_count = _citation_count(retrieval.items)
    latency_ms = max(0, int((time.perf_counter() - started_at) * 1000))
    status = "fallback" if retrieval.used_fallback or used_answer_fallback else "success"

    record_qa_request(
        provider=provider,
        retrieval_mode=retrieval.retrieval_mode,
        used_llm=used_llm,
        status=status,
        duration_seconds=latency_ms / 1000,
        citation_count=citation_count,
    )
    _persist_qa_query_log(
        session,
        query=log_query or retrieval.query,
        countries=effective_countries,
        provider=provider,
        used_llm=used_llm,
        retrieval_mode=retrieval.retrieval_mode,
        used_retrieval_fallback=retrieval.used_fallback,
        used_answer_fallback=used_answer_fallback,
        citations=retrieval.items,
        answer=answer,
        latency_ms=latency_ms,
        llm_metadata=llm_metadata,
        details_context=details_context,
    )
    return QAAnswerResult(
        query=retrieval.query,
        answer=answer,
        provider=provider,
        used_llm=used_llm,
        retrieval_mode=retrieval.retrieval_mode,
        used_fallback=bool(retrieval.used_fallback or used_answer_fallback),
        used_retrieval_fallback=retrieval.used_fallback,
        used_answer_fallback=used_answer_fallback,
        citation_count=citation_count,
        citations=retrieval.items,
        time_scope=retrieval.time_scope,
    )


def _coerce_logged_countries(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value:
        normalized = _normalize_text(item).upper()
        if normalized:
            result.append(normalized)
    return result


def get_qa_usage_summary(
    session: Session,
    *,
    days: int = 7,
    end_date: date | None = None,
    country: CountryCode | None = None,
) -> QAUsageSummary:
    effective_days = max(1, days)
    effective_end_date = end_date or datetime.now(UTC).date()
    start_date = effective_end_date - timedelta(days=effective_days - 1)
    start_dt = datetime.combine(start_date, dt_time.min, tzinfo=UTC)
    end_dt = datetime.combine(effective_end_date + timedelta(days=1), dt_time.min, tzinfo=UTC)

    stmt = (
        sa.select(QAQueryLog)
        .where(QAQueryLog.created_at >= start_dt)
        .where(QAQueryLog.created_at < end_dt)
        .order_by(QAQueryLog.created_at.asc())
    )
    rows = list(session.scalars(stmt).all())
    if country is not None:
        rows = [
            row
            for row in rows
            if country.value in _coerce_logged_countries(getattr(row, "countries", []))
        ]

    provider_counter: Counter[str] = Counter()
    retrieval_mode_counter: Counter[str] = Counter()
    daily_points: dict[date, dict[str, int]] = {
        start_date + timedelta(days=offset): {
            "request_count": 0,
            "llm_count": 0,
            "retrieval_fallback_count": 0,
            "answer_fallback_count": 0,
            "success_count": 0,
        }
        for offset in range(effective_days)
    }

    total_requests = 0
    successful_requests = 0
    llm_requests = 0
    retrieval_fallback_requests = 0
    answer_fallback_requests = 0
    citation_total = 0
    latency_total = 0

    for row in rows:
        total_requests += 1
        provider_name = _normalize_text(getattr(row, "provider", None)) or "unknown"
        retrieval_mode = _normalize_text(getattr(row, "retrieval_mode", None)) or "unknown"
        provider_counter[provider_name] += 1
        retrieval_mode_counter[retrieval_mode] += 1
        if bool(getattr(row, "success", False)):
            successful_requests += 1
        if bool(getattr(row, "used_llm", False)):
            llm_requests += 1
        if bool(getattr(row, "used_retrieval_fallback", False)):
            retrieval_fallback_requests += 1
        if bool(getattr(row, "used_answer_fallback", False)):
            answer_fallback_requests += 1

        citation_total += int(getattr(row, "citation_count", 0) or 0)
        latency_total += int(getattr(row, "latency_ms", 0) or 0)

        bucket_date = row.created_at.astimezone(UTC).date() if row.created_at else start_date
        bucket = daily_points.setdefault(
            bucket_date,
            {
                "request_count": 0,
                "llm_count": 0,
                "retrieval_fallback_count": 0,
                "answer_fallback_count": 0,
                "success_count": 0,
            },
        )
        bucket["request_count"] += 1
        if bool(getattr(row, "used_llm", False)):
            bucket["llm_count"] += 1
        if bool(getattr(row, "used_retrieval_fallback", False)):
            bucket["retrieval_fallback_count"] += 1
        if bool(getattr(row, "used_answer_fallback", False)):
            bucket["answer_fallback_count"] += 1
        if bool(getattr(row, "success", False)):
            bucket["success_count"] += 1

    denominator = total_requests or 1
    return QAUsageSummary(
        days=effective_days,
        start_date=start_date,
        end_date=effective_end_date,
        total_requests=total_requests,
        successful_requests=successful_requests,
        llm_requests=llm_requests,
        heuristic_requests=max(0, total_requests - llm_requests),
        retrieval_fallback_requests=retrieval_fallback_requests,
        answer_fallback_requests=answer_fallback_requests,
        average_citation_count=round(citation_total / denominator, 2) if total_requests else 0.0,
        average_latency_ms=round(latency_total / denominator, 2) if total_requests else 0.0,
        by_provider=[
            QAUsageProviderSummary(provider=provider, count=count)
            for provider, count in sorted(
                provider_counter.items(),
                key=lambda item: (-item[1], item[0]),
            )
        ],
        by_retrieval_mode=[
            QAUsageRetrievalModeSummary(retrieval_mode=mode, count=count)
            for mode, count in sorted(
                retrieval_mode_counter.items(),
                key=lambda item: (-item[1], item[0]),
            )
        ],
        daily_usage=[
            QAUsageTrendPoint(date=point_date, **daily_points[point_date])
            for point_date in sorted(daily_points)
            if start_date <= point_date <= effective_end_date
        ],
    )


def list_recent_qa_traces(
    session: Session,
    *,
    limit: int = 20,
    offset: int = 0,
    provider: str | None = None,
    country: CountryCode | None = None,
    skill: str | None = None,
    channel: str | None = None,
    fallback_only: bool = False,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
) -> list[QARecentTrace]:
    return list_recent_qa_traces_window(
        session,
        limit=limit,
        offset=offset,
        provider=provider,
        country=country,
        skill=skill,
        channel=channel,
        fallback_only=fallback_only,
        start_at=start_at,
        end_at=end_at,
    ).traces


def list_recent_qa_traces_window(
    session: Session,
    *,
    limit: int = 20,
    offset: int = 0,
    provider: str | None = None,
    country: CountryCode | None = None,
    skill: str | None = None,
    channel: str | None = None,
    fallback_only: bool = False,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
) -> QARecentTraceWindow:
    base_stmt = sa.select(QAQueryLog).order_by(QAQueryLog.created_at.desc(), QAQueryLog.id.desc())
    if start_at is not None:
        base_stmt = base_stmt.where(QAQueryLog.created_at >= start_at)
    if end_at is not None:
        base_stmt = base_stmt.where(QAQueryLog.created_at <= end_at)

    filtered: list[QARecentTrace] = []
    batch_size = max(_RECENT_QA_TRACES_BATCH_SIZE, limit + offset, 1)
    target_count = limit + offset
    scanned_rows = 0
    raw_offset = 0
    truncated = False

    while scanned_rows < _RECENT_QA_TRACES_MAX_SCAN_ROWS:
        stmt = base_stmt.limit(batch_size).offset(raw_offset)
        rows = list(session.scalars(stmt).all())
        if not rows:
            break
        raw_offset += len(rows)
        scanned_rows += len(rows)
        for row in rows:
            raw_details = dict(getattr(row, "details", {}) or {})
            details = _sanitize_public_qa_details(raw_details)
            agent_trace = dict(details.get("agent_trace") or {})
            countries = list(getattr(row, "countries", []) or [])
            if provider and str(getattr(row, "provider", "") or "") != provider:
                continue
            if country and country.value not in countries:
                continue
            if skill and str(agent_trace.get("selected_skill") or "") != skill:
                continue
            if channel and str(agent_trace.get("channel") or "") != channel:
                continue
            if fallback_only and not (
                bool(getattr(row, "used_retrieval_fallback", False))
                or bool(getattr(row, "used_answer_fallback", False))
            ):
                continue
            filtered.append(
                QARecentTrace(
                    id=row.id,
                    created_at=row.created_at,
                    query_text=row.query_text,
                    countries=countries,
                    provider=row.provider,
                    used_llm=bool(row.used_llm),
                    retrieval_mode=row.retrieval_mode,
                    used_retrieval_fallback=bool(row.used_retrieval_fallback),
                    used_answer_fallback=bool(row.used_answer_fallback),
                    success=bool(row.success),
                    citation_count=int(row.citation_count or 0),
                    latency_ms=int(row.latency_ms or 0),
                    top_event_id=row.top_event_id,
                    error_message=row.error_message,
                    details=details,
                    agent_trace=agent_trace,
                )
            )
            if len(filtered) >= target_count:
                window_traces = filtered[offset : offset + limit]
                return QARecentTraceWindow(
                    traces=window_traces,
                    meta=QARecentTraceWindowMeta(
                        limit=limit,
                        offset=offset,
                        scanned_rows=scanned_rows,
                        max_scan_rows=_RECENT_QA_TRACES_MAX_SCAN_ROWS,
                        batch_size=batch_size,
                        matched_count=len(filtered),
                        returned_count=len(window_traces),
                        truncated=False,
                    ),
                )
        if len(rows) < batch_size:
            break
    if scanned_rows >= _RECENT_QA_TRACES_MAX_SCAN_ROWS:
        truncated = True
    window_traces = filtered[offset : offset + limit]
    return QARecentTraceWindow(
        traces=window_traces,
        meta=QARecentTraceWindowMeta(
            limit=limit,
            offset=offset,
            scanned_rows=scanned_rows,
            max_scan_rows=_RECENT_QA_TRACES_MAX_SCAN_ROWS,
            batch_size=batch_size,
            matched_count=len(filtered),
            returned_count=len(window_traces),
            truncated=truncated,
        ),
    )


def find_qa_trace_by_lark_reply(
    session: Session,
    *,
    reply_message_id: str,
    reply_chat_id: str,
    channel: str | None = None,
) -> QARecentTrace | None:
    normalized_reply_message_id = str(reply_message_id or "").strip()
    normalized_reply_chat_id = str(reply_chat_id or "").strip()
    if normalized_reply_message_id == "" or normalized_reply_chat_id == "":
        return None
    stmt = sa.select(QAQueryLog).order_by(QAQueryLog.created_at.desc(), QAQueryLog.id.desc())
    rows = list(session.scalars(stmt).all())
    for row in rows:
        details = dict(getattr(row, "details", {}) or {})
        agent_trace = dict(details.get("agent_trace") or {})
        if channel and str(agent_trace.get("channel") or "") != channel:
            continue
        lark_context = dict(details.get("lark_context") or {})
        if str(lark_context.get("reply_message_id") or "").strip() != normalized_reply_message_id:
            continue
        if str(lark_context.get("reply_chat_id") or "").strip() != normalized_reply_chat_id:
            continue
        return QARecentTrace(
            id=row.id,
            created_at=row.created_at,
            query_text=row.query_text,
            countries=list(getattr(row, "countries", []) or []),
            provider=row.provider,
            used_llm=bool(row.used_llm),
            retrieval_mode=row.retrieval_mode,
            used_retrieval_fallback=bool(row.used_retrieval_fallback),
            used_answer_fallback=bool(row.used_answer_fallback),
            success=bool(row.success),
            citation_count=int(row.citation_count or 0),
            latency_ms=int(row.latency_ms or 0),
            top_event_id=row.top_event_id,
            error_message=row.error_message,
            details=details,
            agent_trace=agent_trace,
        )
    return None


def attach_lark_reply_context_to_latest_qa_trace(
    session: Session,
    *,
    query_text: str,
    source_message_id: str,
    source_chat_id: str,
    reply_message_id: str,
    reply_chat_id: str,
    followup_binding: dict[str, object] | None = None,
) -> bool:
    normalized_query_text = str(query_text or "").strip()
    normalized_source_message_id = str(source_message_id or "").strip()
    normalized_source_chat_id = str(source_chat_id or "").strip()
    normalized_reply_message_id = str(reply_message_id or "").strip()
    normalized_reply_chat_id = str(reply_chat_id or "").strip()
    if (
        normalized_query_text == ""
        or normalized_source_message_id == ""
        or normalized_source_chat_id == ""
        or normalized_reply_message_id == ""
        or normalized_reply_chat_id == ""
    ):
        return False
    stmt = (
        sa.select(QAQueryLog)
        .where(QAQueryLog.query_text == normalized_query_text)
        .order_by(QAQueryLog.created_at.desc(), QAQueryLog.id.desc())
        .limit(20)
    )
    rows = list(session.scalars(stmt).all())
    for row in rows:
        details = dict(getattr(row, "details", {}) or {})
        lark_context = dict(details.get("lark_context") or {})
        if str(lark_context.get("source_message_id") or "").strip() != normalized_source_message_id:
            continue
        if str(lark_context.get("source_chat_id") or "").strip() != normalized_source_chat_id:
            continue
        updated_lark_context = {
            **lark_context,
            "reply_message_id": normalized_reply_message_id,
            "reply_chat_id": normalized_reply_chat_id,
        }
        row.details = {
            **details,
            "lark_context": updated_lark_context,
            **(
                {"followup_binding": dict(followup_binding or {})}
                if isinstance(followup_binding, dict) and followup_binding
                else {}
            ),
        }
        try:
            session.add(row)
            session.commit()
        except Exception:  # pragma: no cover
            _safe_rollback(session)
            return False
        return True
    return False


__all__ = [
    "QAAnswerResult",
    "QAArticleCitation",
    "QARecentTrace",
    "QARecentTraceWindow",
    "QARecentTraceWindowMeta",
    "attach_lark_reply_context_to_latest_qa_trace",
    "QARetrievalItem",
    "QARetrievalResult",
    "QAUsageSummary",
    "answer_policy_question",
    "find_qa_trace_by_lark_reply",
    "filter_displayable_latest_news_items",
    "get_qa_usage_summary",
    "list_recent_qa_traces",
    "list_recent_qa_traces_window",
    "retrieve_policy_context",
]
