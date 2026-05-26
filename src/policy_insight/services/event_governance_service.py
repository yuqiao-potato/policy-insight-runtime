from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from policy_insight.domain.enums import ImpactRating, RelevanceLabel, SourceTier
from policy_insight.models.content import CleanedArticle, RawContent
from policy_insight.models.event import EventSource, PolicyEvent
from policy_insight.models.source import Source
from policy_insight.services.manual_audit_service import record_manual_operation
from policy_insight.services.relevance_service import analyze_relevance

KNOWN_FALSE_POSITIVE_TITLES = {
    "approved operators",
    "complaint portal",
    "fct lottery regulation office",
    "federal republic of nigeria",
    "gaming categories",
    "guidelines and policies",
}
KNOWN_FALSE_POSITIVE_PATH_PARTS = (
    "/complaint-portal",
    "/dgs-notes",
    "/enabling-laws",
    "/guidelines-and-policies",
    "/licensing-and-permit-categories",
    "/list-of-approved-gaming-operators",
)
KNOWN_FALSE_POSITIVE_DOMAINS = {
    "lro.abj.gov.ng",
}
FALSE_POSITIVE_REVIEW_REASON = "ops_soft_deleted_false_positive_inventory"
FALSE_POSITIVE_AUDIT_OPERATION = "ops.event_governance.false_positive_cleanup"
EXPLICIT_NON_GAMBLING_TERMS = (
    "与博彩监管无关",
    "不涉及博彩监管变化",
    "不涉及博彩",
    "未见任何赌博政策",
    "no gambling policy action",
    "unrelated to gambling regulation",
)
INFORMATIONAL_GAMBLING_TERMS = (
    "bet",
    "betting",
    "bettor",
    "bettors",
    "gaming",
    "gambling",
    "casino",
    "lottery",
    "sports betting",
    "博彩",
    "赌博",
    "彩票",
    "赌场",
    "michezo ya kubahatisha",
)
INFORMATIONAL_NOISE_TERMS = (
    "market analysis",
    "market outlook",
    "growth engine",
    "operator insights",
    "consumer trend",
    "lifestyle",
    "viewing centre",
    "viewing center",
    "local sports",
    "global football",
    "premier league",
    "weekend viewing",
    "weekend spikes",
    "sports content",
    "brand growth",
    "market growth",
    "增长引擎",
    "市场分析",
    "生活方式",
)
POLICY_ACTION_TERMS = (
    "announced",
    "announcement",
    "directive",
    "notice",
    "law",
    "bill",
    "regulator",
    "regulatory",
    "policy",
    "licensing",
    "license",
    "licence",
    "tax rate",
    "levy",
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
    "penalty",
    "approval",
    "approved",
    "requirements",
    "公告",
    "通知",
    "监管",
    "法案",
    "牌照",
    "税率",
    "处罚",
    "限制",
    "要求",
)


@dataclass(slots=True)
class EventGovernanceCandidate:
    event_id: str
    current_state: str | None
    title: str | None
    source_url: str | None
    source_name: str | None
    source_count: int
    policy_type: str | None
    impact_rating: str | None
    degraded_processing: bool
    knowledge_conflict: bool
    single_source_high_impact: bool
    heuristic_reason: str
    applied: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class EventGovernanceCleanupResult:
    dry_run: bool
    matched_count: int
    applied_count: int
    candidates: list[EventGovernanceCandidate] = field(default_factory=list)
    executed_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def to_dict(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "matched_count": self.matched_count,
            "applied_count": self.applied_count,
            "candidates": [item.to_dict() for item in self.candidates],
            "executed_at": self.executed_at.astimezone(UTC).isoformat(),
        }


def _enum_value(value: object) -> str | None:
    if value is None:
        return None
    return value.value if hasattr(value, "value") else str(value)


def _validation_payload(event: PolicyEvent) -> dict[str, Any]:
    if isinstance(event.validation_result, dict):
        return dict(event.validation_result)
    return {}


def _validation_warnings(event: PolicyEvent) -> set[str]:
    warnings = _validation_payload(event).get("warnings")
    if not isinstance(warnings, list):
        return set()
    return {str(item).strip() for item in warnings if str(item).strip()}


def _append_review_reason(event: PolicyEvent, reason: str) -> None:
    payload = _validation_payload(event)
    reasons = payload.get("review_reasons")
    normalized = (
        [str(item).strip() for item in reasons if str(item).strip()]
        if isinstance(reasons, list)
        else []
    )
    if reason not in normalized:
        normalized.append(reason)
    payload["review_reasons"] = normalized
    event.validation_result = payload


def _article_scope_text(article: CleanedArticle) -> str:
    parts = [article.title, article.semantic_summary, article.clean_text]
    return "\n".join(str(part).strip() for part in parts if isinstance(part, str) and part.strip())


def _contains_any_term(text: str, terms: tuple[str, ...]) -> bool:
    normalized = text.lower()
    for term in terms:
        token = term.lower().strip()
        if not token:
            continue
        if token.isascii() and re.fullmatch(r"[a-z0-9 ]+", token):
            pattern = rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])"
            if re.search(pattern, normalized) is not None:
                return True
            continue
        if token in normalized:
            return True
    return False


def _url_host(value: str | None) -> str:
    if not value:
        return ""
    return urlparse(value).netloc.lower()


def _url_path(value: str | None) -> str:
    if not value:
        return ""
    return urlparse(value).path.lower()


def _heuristic_false_positive_reason(
    *,
    event: PolicyEvent,
    article: CleanedArticle,
    raw_content: RawContent,
    source: Source,
    event_source: EventSource,
) -> str | None:
    title = (article.title or "").strip().lower()
    url = str(raw_content.canonical_url or raw_content.url or "").strip()
    path = _url_path(url)
    host = _url_host(url)
    state = _enum_value(event.current_state)
    warnings = _validation_warnings(event)

    if (
        title in KNOWN_FALSE_POSITIVE_TITLES
        or host in KNOWN_FALSE_POSITIVE_DOMAINS
        and any(part in path for part in KNOWN_FALSE_POSITIVE_PATH_PARTS)
    ):
        return "known_static_inventory_page"

    summary_text = "\n".join(
        part.strip()
        for part in (
            str(event.summary_zh or ""),
            str(event.summary_en or ""),
            article.semantic_summary or "",
            article.clean_text or "",
        )
        if part and str(part).strip()
    ).lower()
    if any(term in summary_text for term in EXPLICIT_NON_GAMBLING_TERMS):
        return "explicit_non_gambling_event"

    article_text = _article_scope_text(article).lower()
    if (
        int(event.source_count or 0) <= 1
        and source.source_tier in {SourceTier.T2, SourceTier.T3, SourceTier.T4}
        and bool(event.degraded_processing or event.knowledge_conflict)
        and _contains_any_term(article_text, INFORMATIONAL_GAMBLING_TERMS)
        and _contains_any_term(article_text, INFORMATIONAL_NOISE_TERMS)
        and not _contains_any_term(article_text, POLICY_ACTION_TERMS)
    ):
        return "informational_gambling_feature_event"

    relevance = analyze_relevance(
        text=_article_scope_text(article),
        source_tier=event_source.source_tier or SourceTier.T3,
        fallback_country=None,
        use_llm=False,
    )
    if relevance.label == RelevanceLabel.NO and not relevance.is_relevant:
        if state == "validation_failed":
            return "irrelevant_validation_failed_event"
        if (
            int(event.source_count or 0) <= 1
            and (
                bool(event.degraded_processing)
                or bool(event.knowledge_conflict)
                or "single_source_high_impact" in warnings
            )
        ):
            return "irrelevant_single_source_blocker"
        if int(event.source_count or 0) <= 1 and (
            event_source.source_tier in {SourceTier.T2, SourceTier.T3, SourceTier.T4}
            or _enum_value(event.policy_type) == "other"
            or _enum_value(event.impact_rating) == "low"
        ):
            return "irrelevant_single_source_event"
    return None


def _candidate_matches_filters(
    event: PolicyEvent,
    *,
    state: object | None,
    impact_rating: ImpactRating | str | None,
    max_source_count: int | None,
) -> bool:
    if state is not None and _enum_value(event.current_state) != _enum_value(state):
        return False
    if impact_rating is not None and _enum_value(event.impact_rating) != _enum_value(impact_rating):
        return False
    if max_source_count is not None and int(event.source_count or 0) > max_source_count:
        return False
    return True


def _fetch_active_event_rows(
    session: Session,
    *,
    limit: int | None = None,
) -> list[tuple[PolicyEvent, CleanedArticle, RawContent, Source, EventSource]]:
    stmt = (
        sa.select(PolicyEvent, CleanedArticle, RawContent, Source, EventSource)
        .join(EventSource, EventSource.event_id == PolicyEvent.id)
        .join(CleanedArticle, CleanedArticle.id == EventSource.article_id)
        .join(RawContent, RawContent.id == CleanedArticle.raw_content_id)
        .join(Source, Source.id == EventSource.source_id)
        .where(PolicyEvent.deleted_at.is_(None))
        .order_by(PolicyEvent.updated_at.desc(), PolicyEvent.created_at.desc())
    )
    if limit is not None and limit > 0:
        stmt = stmt.limit(limit)
    return list(session.execute(stmt).all())


def preview_false_positive_event_cleanup(
    session: Session,
    *,
    heuristic_reason: str | None = None,
    state: object | None = None,
    impact_rating: ImpactRating | str | None = None,
    max_source_count: int | None = None,
    limit: int | None = None,
) -> EventGovernanceCleanupResult:
    seen: set[str] = set()
    candidates: list[EventGovernanceCandidate] = []
    for event, article, raw_content, source, event_source in _fetch_active_event_rows(session):
        event_id = str(event.id)
        if event_id in seen:
            continue
        reason = _heuristic_false_positive_reason(
            event=event,
            article=article,
            raw_content=raw_content,
            source=source,
            event_source=event_source,
        )
        if reason is None:
            continue
        if heuristic_reason is not None and reason != heuristic_reason:
            continue
        if not _candidate_matches_filters(
            event,
            state=state,
            impact_rating=impact_rating,
            max_source_count=max_source_count,
        ):
            continue
        seen.add(event_id)
        warnings = _validation_warnings(event)
        candidates.append(
            EventGovernanceCandidate(
                event_id=event_id,
                current_state=_enum_value(event.current_state),
                title=article.title,
                source_url=str(raw_content.canonical_url or raw_content.url or "").strip() or None,
                source_name=source.name,
                source_count=int(event.source_count or 0),
                policy_type=_enum_value(event.policy_type),
                impact_rating=_enum_value(event.impact_rating),
                degraded_processing=bool(event.degraded_processing),
                knowledge_conflict=bool(event.knowledge_conflict),
                single_source_high_impact="single_source_high_impact" in warnings,
                heuristic_reason=reason,
            )
        )
        if limit is not None and limit > 0 and len(candidates) >= limit:
            break
    return EventGovernanceCleanupResult(
        dry_run=True,
        matched_count=len(candidates),
        applied_count=0,
        candidates=candidates,
    )


def apply_false_positive_event_cleanup(
    session: Session,
    *,
    operator_id: str,
    auth_mode: str = "cli",
    heuristic_reason: str | None = None,
    state: object | None = None,
    impact_rating: ImpactRating | str | None = None,
    max_source_count: int | None = None,
    limit: int | None = None,
) -> EventGovernanceCleanupResult:
    preview = preview_false_positive_event_cleanup(
        session,
        heuristic_reason=heuristic_reason,
        state=state,
        impact_rating=impact_rating,
        max_source_count=max_source_count,
        limit=limit,
    )
    candidate_ids = {UUID(item.event_id): item for item in preview.candidates}
    applied_count = 0
    now = datetime.now(UTC)
    for event_id, candidate in candidate_ids.items():
        event = session.get(PolicyEvent, event_id)
        if event is None or event.deleted_at is not None:
            continue
        event.deleted_at = now
        event.updated_at = now
        _append_review_reason(event, FALSE_POSITIVE_REVIEW_REASON)
        session.add(event)
        session.flush()
        record_manual_operation(
            session,
            operation_type=FALSE_POSITIVE_AUDIT_OPERATION,
            operator_id=operator_id,
            auth_mode=auth_mode,
            resource_type="policy_event",
            resource_id=event.id,
            payload_snapshot={
                "event_id": str(event.id),
                "heuristic_reason": candidate.heuristic_reason,
            },
            result_summary={
                "event_id": str(event.id),
                "action": "soft_delete",
                "heuristic_reason": candidate.heuristic_reason,
                "review_reason": FALSE_POSITIVE_REVIEW_REASON,
            },
        )
        candidate.applied = True
        applied_count += 1
    session.commit()
    return EventGovernanceCleanupResult(
        dry_run=False,
        matched_count=preview.matched_count,
        applied_count=applied_count,
        candidates=preview.candidates,
    )


__all__ = [
    "EventGovernanceCandidate",
    "EventGovernanceCleanupResult",
    "FALSE_POSITIVE_AUDIT_OPERATION",
    "FALSE_POSITIVE_REVIEW_REASON",
    "apply_false_positive_event_cleanup",
    "preview_false_positive_event_cleanup",
]
