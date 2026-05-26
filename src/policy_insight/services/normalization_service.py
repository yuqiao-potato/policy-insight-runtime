from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from policy_insight.core.config import get_settings
from policy_insight.core.logging import get_logger
from policy_insight.domain.enums import ArticleState, EntityType, EventState, MatchType, SourceTier
from policy_insight.domain.events import (
    POLICY_EVENT_CREATED,
    POLICY_EVENT_MERGED,
    POLICY_EVENT_NEEDS_REANALYSIS,
)
from policy_insight.integrations.llm import LLMClient
from policy_insight.integrations.qdrant import PolicyQdrantClient
from policy_insight.models.content import CleanedArticle, RawContent
from policy_insight.models.event import EventSource, PolicyEvent
from policy_insight.services.bitable_sync_request_service import enqueue_bitable_sync_request
from policy_insight.services.country_lock_service import normalization_country_lock
from policy_insight.services.outbox_service import enqueue_outbox_event
from policy_insight.services.state_transition_service import record_state_transition
from policy_insight.services.vector_service import (
    centroid,
    cosine_similarity,
    embed_text,
    jaccard_similarity,
    tokenize,
)

logger = get_logger(__name__)

SOURCE_TIER_RANK = {
    SourceTier.T1: 4,
    SourceTier.T2: 3,
    SourceTier.T3: 2,
    SourceTier.T4: 1,
}
SOURCE_TIER_WEIGHT = {
    SourceTier.T1: Decimal("1.0"),
    SourceTier.T2: Decimal("0.7"),
    SourceTier.T3: Decimal("0.4"),
    SourceTier.T4: Decimal("0.2"),
}


@dataclass(slots=True)
class CandidateEvent:
    event: PolicyEvent
    score: float
    origin: str


@dataclass(slots=True)
class NormalizationResult:
    article_id: str
    event_id: str
    action: str
    match_type: str
    candidate_score: float | None
    needs_analysis: bool
    needs_reanalysis: bool


def _coerce_source_tier(value: SourceTier | str | None) -> SourceTier | None:
    if value is None:
        return None
    if isinstance(value, SourceTier):
        return value
    return SourceTier(value)


def _source_tier_rank(value: SourceTier | str | None) -> int:
    tier = _coerce_source_tier(value)
    if tier is None:
        return 0
    return SOURCE_TIER_RANK[tier]


def _best_source_tier(values: Iterable[SourceTier | str | None]) -> SourceTier | None:
    tier_values = [_coerce_source_tier(value) for value in values if value is not None]
    if not tier_values:
        return None
    return max(tier_values, key=_source_tier_rank)


def _to_text_list(values: Iterable[object]) -> list[str]:
    result: list[str] = []
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text and text not in result:
            result.append(text)
    return result


def _unique_values(values: Iterable[object]) -> list[object]:
    result: list[object] = []
    seen: set[str] = set()
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(value)
    return result


def _article_semantic_text(article: CleanedArticle) -> str:
    parts: list[str] = []
    if article.semantic_summary:
        parts.append(article.semantic_summary.strip())
    if article.semantic_keywords:
        parts.append("keywords: " + ", ".join(_to_text_list(article.semantic_keywords)))
    if article.countries:
        parts.append("countries: " + ", ".join(_to_text_list(article.countries)))
    if article.event_type_hint:
        parts.append(f"policy_type: {article.event_type_hint}")
    if not parts and article.clean_text:
        parts.append(article.clean_text[:300])
    return " | ".join(parts)


def _event_semantic_text(event: PolicyEvent) -> str:
    if event.event_fingerprint:
        return event.event_fingerprint

    parts: list[str] = []
    if event.summary_zh:
        parts.append(event.summary_zh.strip())
    elif event.summary_en:
        parts.append(event.summary_en.strip())
    if event.countries:
        parts.append("countries: " + ", ".join(_to_text_list(event.countries)))
    if event.policy_type:
        parts.append(f"policy_type: {event.policy_type}")
    return " | ".join(parts)


def _merge_countries(existing: Iterable[object], incoming: Iterable[object]) -> list[object]:
    return _unique_values([*existing, *incoming])


def _policy_types_compatible(article: CleanedArticle, event: PolicyEvent) -> bool:
    return (
        article.event_type_hint is None
        or event.policy_type is None
        or (str(article.event_type_hint) == str(event.policy_type))
    )


def _country_overlap(article: CleanedArticle, event: PolicyEvent) -> bool:
    article_countries = set(_to_text_list(article.countries or []))
    event_countries = set(_to_text_list(event.countries or []))
    if not article_countries or not event_countries:
        return False
    return bool(article_countries & event_countries)


def _keyword_overlap(article: CleanedArticle, event: PolicyEvent) -> float:
    article_keywords = set(_to_text_list(article.semantic_keywords or []))
    event_tokens = set(tokenize(_event_semantic_text(event)))
    return jaccard_similarity(article_keywords, event_tokens)


def _summary_similarity(article: CleanedArticle, event: PolicyEvent) -> float:
    article_summary = article.semantic_summary or article.clean_text[:300]
    event_summary = _event_semantic_text(event)
    return cosine_similarity(embed_text(article_summary), embed_text(event_summary))


def _heuristic_match_signal(
    *,
    candidate_score: float,
    summary_similarity: float,
    keyword_overlap: float,
) -> bool:
    return (
        (candidate_score >= 0.72 and summary_similarity >= 0.55)
        or summary_similarity >= 0.68
        or keyword_overlap >= 0.20
    )


def _confirm_match(article: CleanedArticle, candidate: CandidateEvent) -> bool:
    if not _country_overlap(article, candidate.event):
        return False
    if not _policy_types_compatible(article, candidate.event):
        return False

    summary_similarity = _summary_similarity(article, candidate.event)
    keyword_overlap = _keyword_overlap(article, candidate.event)
    return _heuristic_match_signal(
        candidate_score=candidate.score,
        summary_similarity=summary_similarity,
        keyword_overlap=keyword_overlap,
    )


def _build_event_match_payload(
    article: CleanedArticle,
    candidate: CandidateEvent,
    *,
    heuristic_match: bool,
    summary_similarity: float,
    keyword_overlap: float,
) -> dict[str, Any]:
    event = candidate.event
    return {
        "article": {
            "id": str(article.id) if article.id is not None else None,
            "title": article.title,
            "published_at": (
                article.published_at.isoformat() if article.published_at is not None else None
            ),
            "countries": _to_text_list(article.countries or []),
            "policy_type": (
                str(article.event_type_hint) if article.event_type_hint is not None else None
            ),
            "semantic_summary": article.semantic_summary,
            "semantic_keywords": _to_text_list(article.semantic_keywords or []),
            "clean_text": article.clean_text[:1600],
        },
        "event": {
            "id": str(event.id) if event.id is not None else None,
            "countries": _to_text_list(event.countries or []),
            "policy_type": str(event.policy_type) if event.policy_type is not None else None,
            "summary_zh": event.summary_zh,
            "summary_en": event.summary_en,
            "event_fingerprint": event.event_fingerprint,
            "source_count": event.source_count,
            "first_seen_at": (
                event.first_seen_at.isoformat() if event.first_seen_at is not None else None
            ),
        },
        "candidate": {
            "score": round(float(candidate.score), 4),
            "origin": candidate.origin,
        },
        "signals": {
            "country_overlap": True,
            "policy_type_compatible": True,
            "heuristic_match": heuristic_match,
            "summary_similarity": round(float(summary_similarity), 4),
            "keyword_overlap": round(float(keyword_overlap), 4),
        },
    }


def _coerce_match_decision(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "yes", "match"}:
            return True
        if normalized in {"false", "no", "not_match"}:
            return False
    return None


def _coerce_match_confidence(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        score = float(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, min(1.0, score))


def _confirm_candidate_match(article: CleanedArticle, candidate: CandidateEvent) -> bool:
    if not _country_overlap(article, candidate.event):
        return False
    if not _policy_types_compatible(article, candidate.event):
        return False

    summary_similarity = _summary_similarity(article, candidate.event)
    keyword_overlap = _keyword_overlap(article, candidate.event)
    heuristic_match = _heuristic_match_signal(
        candidate_score=candidate.score,
        summary_similarity=summary_similarity,
        keyword_overlap=keyword_overlap,
    )
    settings = get_settings()
    if not settings.llm_api_key:
        return heuristic_match

    try:
        response = LLMClient().event_match(
            _build_event_match_payload(
                article,
                candidate,
                heuristic_match=heuristic_match,
                summary_similarity=summary_similarity,
                keyword_overlap=keyword_overlap,
            )
        )
    except NotImplementedError:
        logger.info(
            "normalization.event_match_provider_unavailable",
            article_id=str(article.id),
            event_id=str(candidate.event.id),
        )
        return heuristic_match
    except Exception as exc:  # pragma: no cover
        logger.warning(
            "normalization.event_match_provider_failed",
            article_id=str(article.id),
            event_id=str(candidate.event.id),
            error=str(exc),
        )
        return heuristic_match

    if not isinstance(response, dict):
        logger.warning(
            "normalization.event_match_invalid_payload",
            article_id=str(article.id),
            event_id=str(candidate.event.id),
        )
        return heuristic_match

    decision = _coerce_match_decision(response.get("is_match"))
    if decision is None:
        logger.warning(
            "normalization.event_match_invalid_decision",
            article_id=str(article.id),
            event_id=str(candidate.event.id),
        )
        return heuristic_match

    confidence = _coerce_match_confidence(response.get("confidence"))
    if decision and confidence is not None and confidence < 0.5 and not heuristic_match:
        logger.info(
            "normalization.event_match_low_confidence_rejected",
            article_id=str(article.id),
            event_id=str(candidate.event.id),
            confidence=confidence,
        )
        return False

    return decision


def _fetch_recent_event_candidates(
    session: Session,
    article: CleanedArticle,
) -> list[PolicyEvent]:
    settings = get_settings()
    cutoff = datetime.now(UTC) - timedelta(days=settings.event_match_window_days)

    stmt = (
        sa.select(PolicyEvent)
        .where(PolicyEvent.deleted_at.is_(None))
        .where(sa.func.coalesce(PolicyEvent.first_seen_at, PolicyEvent.created_at) >= cutoff)
        .order_by(PolicyEvent.created_at.desc())
        .limit(20)
    )
    article_countries = list(article.countries or [])
    if article_countries:
        stmt = stmt.where(PolicyEvent.countries.overlap(article_countries))

    return list(session.scalars(stmt).all())


def _search_candidates(
    session: Session,
    article: CleanedArticle,
    article_vector: list[float],
) -> tuple[list[CandidateEvent], bool]:
    events = _fetch_recent_event_candidates(session, article)
    if not events:
        return [], False

    settings = get_settings()
    cutoff = datetime.now(UTC) - timedelta(days=settings.event_match_window_days)
    qdrant_failed = False

    try:
        qdrant_hits = PolicyQdrantClient().search_candidate_events(
            article_vector,
            filters={
                "countries": list(article.countries or []),
                "created_after": cutoff,
                "allowed_ids": [str(event.id) for event in events],
                "limit": 3,
            },
        )
        if qdrant_hits:
            event_by_id = {str(event.id): event for event in events}
            candidates = [
                CandidateEvent(
                    event=event_by_id[hit["id"]],
                    score=float(hit["score"]),
                    origin="qdrant",
                )
                for hit in qdrant_hits
                if hit["id"] in event_by_id
            ]
            if candidates:
                return candidates, False
    except Exception as exc:  # pragma: no cover
        qdrant_failed = True
        logger.warning(
            "normalization.qdrant_search_failed",
            error=str(exc),
            article_id=str(article.id),
        )

    fallback_candidates = [
        CandidateEvent(
            event=event,
            score=cosine_similarity(article_vector, embed_text(_event_semantic_text(event))),
            origin="fallback",
        )
        for event in events
    ]
    fallback_candidates.sort(key=lambda item: item.score, reverse=True)
    return fallback_candidates[:3], qdrant_failed


def _fetch_event_articles(session: Session, event_id: UUID) -> list[CleanedArticle]:
    stmt = (
        sa.select(CleanedArticle)
        .join(EventSource, EventSource.article_id == CleanedArticle.id)
        .where(EventSource.event_id == event_id)
        .order_by(CleanedArticle.created_at.asc())
    )
    return list(session.scalars(stmt).all())


def _rebuild_event_fingerprint(session: Session, event_id: UUID) -> str:
    articles = _fetch_event_articles(session, event_id)
    summaries = _to_text_list(
        article.semantic_summary for article in articles if article.semantic_summary
    )
    keywords: list[str] = []
    countries: list[str] = []
    policy_type: str | None = None

    for article in articles:
        keywords.extend(
            keyword
            for keyword in _to_text_list(article.semantic_keywords or [])
            if keyword not in keywords
        )
        countries = _merge_countries(countries, article.countries or [])
        if policy_type is None and article.event_type_hint is not None:
            policy_type = str(article.event_type_hint)

    parts: list[str] = []
    if summaries:
        parts.append(" | ".join(summaries[:3]))
    if keywords:
        parts.append("keywords: " + ", ".join(keywords[:8]))
    if countries:
        parts.append("countries: " + ", ".join(countries))
    if policy_type:
        parts.append(f"policy_type: {policy_type}")
    return " | ".join(parts)


def _event_centroid_vector(session: Session, event_id: UUID) -> list[float]:
    article_vectors = [
        embed_text(_article_semantic_text(article))
        for article in _fetch_event_articles(session, event_id)
    ]
    return centroid(article_vectors)


def _calculate_confidence_score(session: Session, event_id: UUID) -> Decimal:
    stmt = sa.select(EventSource.source_id, EventSource.source_tier).where(
        EventSource.event_id == event_id
    )
    seen_source_ids: set[str] = set()
    score = Decimal("0.0")
    for source_id, source_tier in session.execute(stmt).all():
        if str(source_id) in seen_source_ids:
            continue
        seen_source_ids.add(str(source_id))
        score += SOURCE_TIER_WEIGHT[_coerce_source_tier(source_tier) or SourceTier.T4]
    return score.quantize(Decimal("0.01"))


def _upsert_article_vector(article: CleanedArticle, event_id: str | None = None) -> None:
    payload = {
        "article_id": str(article.id),
        "event_id": event_id,
        "source_tier": str(article.source_tier) if article.source_tier else None,
        "countries": _to_text_list(article.countries or []),
        "published_at": article.published_at,
    }
    vector = embed_text(_article_semantic_text(article))
    PolicyQdrantClient().upsert_article_vector(str(article.id), vector, payload)


def _upsert_event_vector(session: Session, event: PolicyEvent) -> None:
    payload = {
        "event_id": str(event.id),
        "countries": _to_text_list(event.countries or []),
        "policy_type": str(event.policy_type) if event.policy_type else None,
        "created_at": event.first_seen_at or event.created_at,
        "event_fingerprint": event.event_fingerprint,
    }
    PolicyQdrantClient().upsert_event_vector(
        str(event.id),
        _event_centroid_vector(session, event.id),
        payload,
    )


def _record_article_merged(session: Session, article: CleanedArticle) -> None:
    current_state = (
        article.current_state.value
        if hasattr(article.current_state, "value")
        else str(article.current_state)
    )
    if current_state == ArticleState.MERGED.value:
        return

    article.current_state = ArticleState.MERGED
    session.add(article)
    session.flush()
    record_state_transition(
        session,
        entity_type=EntityType.ARTICLE,
        entity_id=article.id,
        from_state=current_state,
        to_state=ArticleState.MERGED.value,
        triggered_by="normalization_worker",
        reason="Article linked to policy event",
    )


def _existing_event_for_article(session: Session, article_id: UUID) -> PolicyEvent | None:
    stmt = (
        sa.select(PolicyEvent)
        .join(EventSource, EventSource.event_id == PolicyEvent.id)
        .where(EventSource.article_id == article_id)
    )
    return session.scalar(stmt)


def _existing_event_for_canonical_url(
    session: Session,
    article: CleanedArticle,
) -> PolicyEvent | None:
    raw_content = session.get(RawContent, article.raw_content_id)
    if raw_content is None:
        return None
    canonical_url = str(raw_content.canonical_url or raw_content.url or "").strip()
    if not canonical_url:
        return None

    state_priority = sa.case(
        (PolicyEvent.current_state == EventState.CONFIRMED.value, 0),
        (PolicyEvent.current_state == EventState.NOTIFIED.value, 1),
        (PolicyEvent.current_state == EventState.VALIDATED.value, 2),
        (PolicyEvent.current_state == EventState.NEEDS_REANALYSIS.value, 3),
        (PolicyEvent.current_state == EventState.VALIDATION_FAILED.value, 4),
        else_=9,
    )
    stmt = (
        sa.select(PolicyEvent)
        .join(EventSource, EventSource.event_id == PolicyEvent.id)
        .join(CleanedArticle, CleanedArticle.id == EventSource.article_id)
        .join(RawContent, RawContent.id == CleanedArticle.raw_content_id)
        .where(PolicyEvent.deleted_at.is_(None))
        .where(EventSource.article_id != article.id)
        .where(sa.func.coalesce(RawContent.canonical_url, RawContent.url) == canonical_url)
        .order_by(
            state_priority.asc(),
            sa.func.coalesce(PolicyEvent.first_seen_at, PolicyEvent.created_at).asc(),
            PolicyEvent.created_at.asc(),
        )
        .limit(1)
    )
    return session.scalar(stmt)


def _create_policy_event(
    session: Session,
    article: CleanedArticle,
    fingerprint_text: str,
    *,
    degraded_processing: bool,
) -> PolicyEvent:
    event = PolicyEvent(
        event_fingerprint=fingerprint_text,
        countries=list(article.countries or []),
        policy_type=article.event_type_hint,
        highest_source_tier=article.source_tier,
        source_count=1,
        confidence_score=SOURCE_TIER_WEIGHT[
            _coerce_source_tier(article.source_tier) or SourceTier.T4
        ],
        current_state=EventState.PENDING_ANALYSIS,
        first_seen_at=article.published_at,
        degraded_processing=degraded_processing,
    )
    session.add(event)
    session.flush()

    record_state_transition(
        session,
        entity_type=EntityType.EVENT,
        entity_id=event.id,
        from_state=None,
        to_state=EventState.PENDING_ANALYSIS.value,
        triggered_by="normalization_worker",
        reason="Created new policy event",
    )
    return event


def _attach_article_to_event(
    session: Session,
    *,
    article: CleanedArticle,
    event: PolicyEvent,
    match_type: MatchType,
) -> bool:
    existing_link = session.scalar(
        sa.select(EventSource).where(
            EventSource.event_id == event.id,
            EventSource.article_id == article.id,
        )
    )
    if existing_link is not None:
        return False

    existing_article_link = session.scalar(
        sa.select(EventSource).where(
            EventSource.article_id == article.id,
        )
    )
    if existing_article_link is not None:
        logger.warning(
            "normalization.article_already_linked_to_other_event",
            article_id=str(article.id),
            existing_event_id=str(existing_article_link.event_id),
            target_event_id=str(event.id),
        )
        return False

    session.add(
        EventSource(
            event_id=event.id,
            article_id=article.id,
            source_id=article.source_id,
            source_tier=article.source_tier,
            is_independent=True,
            match_type=match_type,
        )
    )
    session.flush()
    return True


def _refresh_event_derived_fields(
    session: Session,
    event: PolicyEvent,
    *,
    degraded_processing: bool,
) -> None:
    articles = _fetch_event_articles(session, event.id)
    event.countries = _merge_countries(
        [],
        [country for article in articles for country in article.countries or []],
    )
    if event.policy_type is None:
        for article in articles:
            if article.event_type_hint is not None:
                event.policy_type = article.event_type_hint
                break
    event.event_fingerprint = _rebuild_event_fingerprint(session, event.id)
    event.source_count = len(articles)
    event.first_seen_at = min(
        (article.published_at for article in articles if article.published_at is not None),
        default=event.first_seen_at,
    )
    event.highest_source_tier = _best_source_tier(article.source_tier for article in articles)
    event.confidence_score = _calculate_confidence_score(session, event.id)
    event.degraded_processing = bool(event.degraded_processing or degraded_processing)
    session.add(event)
    session.flush()


def normalize_article_record(session: Session, article_id: UUID) -> NormalizationResult:
    settings = get_settings()
    article = session.get(CleanedArticle, article_id)
    if article is None:
        raise ValueError(f"Cleaned article not found: {article_id}")

    existing_event = _existing_event_for_article(session, article.id)
    if existing_event is not None:
        previous_event_state = (
            existing_event.current_state.value
            if hasattr(existing_event.current_state, "value")
            else str(existing_event.current_state)
        )
        _refresh_event_derived_fields(
            session,
            existing_event,
            degraded_processing=False,
        )
        needs_reanalysis = bool(
            article.current_state == ArticleState.MATCHING
            and previous_event_state
            not in {
                EventState.PENDING_ANALYSIS.value,
                EventState.ANALYZING_T1.value,
                EventState.ANALYZING_T2.value,
                EventState.VALIDATING.value,
            }
        )
        if needs_reanalysis:
            existing_event.current_state = EventState.NEEDS_REANALYSIS
            session.add(existing_event)
            session.flush()
            record_state_transition(
                session,
                entity_type=EntityType.EVENT,
                entity_id=existing_event.id,
                from_state=previous_event_state,
                to_state=EventState.NEEDS_REANALYSIS.value,
                triggered_by="normalization_worker",
                reason="Existing linked article was reprocessed with new relevant content",
            )
        try:
            _upsert_event_vector(session, existing_event)
            _upsert_article_vector(article, str(existing_event.id))
        except Exception as exc:  # pragma: no cover
            existing_event.degraded_processing = True
            session.add(existing_event)
            logger.warning(
                "normalization.existing_link_vector_upsert_failed",
                error=str(exc),
                article_id=str(article.id),
                event_id=str(existing_event.id),
            )
        session.commit()
        return NormalizationResult(
            article_id=str(article.id),
            event_id=str(existing_event.id),
            action="already_merged",
            match_type="existing_link",
            candidate_score=None,
            needs_analysis=needs_reanalysis,
            needs_reanalysis=needs_reanalysis,
        )

    article_state = (
        article.current_state.value
        if hasattr(article.current_state, "value")
        else str(article.current_state)
    )
    if article_state != ArticleState.MATCHING.value:
        raise ValueError(
            f"Article {article_id} is not ready for normalization. current_state={article_state}"
        )

    with normalization_country_lock(article.countries or []):
        existing_event = _existing_event_for_article(session, article.id)
        if existing_event is not None:
            return NormalizationResult(
                article_id=str(article.id),
                event_id=str(existing_event.id),
                action="already_merged",
                match_type="existing_link",
                candidate_score=None,
                needs_analysis=False,
                needs_reanalysis=False,
            )

        fingerprint_text = _article_semantic_text(article)

        qdrant_degraded = False
        try:
            article.embedding_vector_id = str(article.id)
            _upsert_article_vector(article)
        except Exception as exc:  # pragma: no cover
            qdrant_degraded = True
            logger.warning(
                "normalization.article_vector_upsert_failed",
                error=str(exc),
                article_id=str(article.id),
            )

        direct_candidate_event = _existing_event_for_canonical_url(session, article)
        top_candidate: CandidateEvent | None = None

        if direct_candidate_event is not None:
            top_candidate = CandidateEvent(
                event=direct_candidate_event,
                score=1.0,
                origin="canonical_url",
            )
            selected_event = top_candidate.event
            selected_match_type = MatchType.AUTO_HIGH_SIMILARITY
        else:
            article_vector = embed_text(fingerprint_text)
            candidates, search_degraded = _search_candidates(session, article, article_vector)
            qdrant_degraded = qdrant_degraded or search_degraded
            top_candidate = candidates[0] if candidates else None

            if top_candidate and top_candidate.score >= settings.event_high_similarity_threshold:
                selected_event = top_candidate.event
                selected_match_type = MatchType.AUTO_HIGH_SIMILARITY
            elif (
                top_candidate
                and top_candidate.score >= settings.event_low_similarity_threshold
                and _confirm_candidate_match(article, top_candidate)
            ):
                selected_event = top_candidate.event
                selected_match_type = MatchType.LLM_CONFIRMED
            else:
                selected_event = _create_policy_event(
                    session,
                    article,
                    fingerprint_text,
                    degraded_processing=qdrant_degraded,
                )
                _attach_article_to_event(
                    session,
                    article=article,
                    event=selected_event,
                    match_type=MatchType.INITIAL_CREATION,
                )
                _record_article_merged(session, article)
                _refresh_event_derived_fields(
                    session,
                    selected_event,
                    degraded_processing=qdrant_degraded,
                )
                enqueue_outbox_event(
                    session,
                    aggregate_type="policy_event",
                    aggregate_id=selected_event.id,
                    event_name=POLICY_EVENT_CREATED,
                    payload={
                        "event_id": str(selected_event.id),
                        "article_id": str(article.id),
                        "match_type": MatchType.INITIAL_CREATION.value,
                    },
                    idempotency_key=f"policy_event:{selected_event.id}:{POLICY_EVENT_CREATED}",
                )
                try:
                    _upsert_event_vector(session, selected_event)
                    _upsert_article_vector(article, str(selected_event.id))
                except Exception as exc:  # pragma: no cover
                    selected_event.degraded_processing = True
                    session.add(selected_event)
                    logger.warning(
                        "normalization.event_vector_upsert_failed",
                        error=str(exc),
                        event_id=str(selected_event.id),
                    )
                session.commit()
                return NormalizationResult(
                    article_id=str(article.id),
                    event_id=str(selected_event.id),
                    action="created",
                    match_type=MatchType.INITIAL_CREATION.value,
                    candidate_score=top_candidate.score if top_candidate else None,
                    needs_analysis=True,
                    needs_reanalysis=False,
                )

        previous_event_state = (
            selected_event.current_state.value
            if hasattr(selected_event.current_state, "value")
            else str(selected_event.current_state)
        )
        previous_highest_tier = _coerce_source_tier(selected_event.highest_source_tier)
        pre_merge_similarity = _summary_similarity(article, selected_event)
        attached = _attach_article_to_event(
            session,
            article=article,
            event=selected_event,
            match_type=selected_match_type,
        )
        if attached:
            selected_event.revision_no = int(selected_event.revision_no) + 1
        _record_article_merged(session, article)
        _refresh_event_derived_fields(
            session,
            selected_event,
            degraded_processing=qdrant_degraded,
        )

        new_highest_tier = _coerce_source_tier(selected_event.highest_source_tier)
        higher_authority_source = _source_tier_rank(new_highest_tier) > _source_tier_rank(
            previous_highest_tier
        )
        new_information = not top_candidate or pre_merge_similarity < 0.95
        reanalysis_eligible = previous_event_state not in {
            EventState.PENDING_ANALYSIS.value,
            EventState.ANALYZING_T1.value,
            EventState.ANALYZING_T2.value,
            EventState.VALIDATING.value,
        }
        needs_reanalysis = bool(
            (higher_authority_source or new_information) and reanalysis_eligible
        )

        if needs_reanalysis:
            selected_event.current_state = EventState.NEEDS_REANALYSIS
            session.add(selected_event)
            session.flush()
            record_state_transition(
                session,
                entity_type=EntityType.EVENT,
                entity_id=selected_event.id,
                from_state=previous_event_state,
                to_state=EventState.NEEDS_REANALYSIS.value,
                triggered_by="normalization_worker",
                reason="New source or new semantic information attached to existing event",
            )

        outbox_event_name = (
            POLICY_EVENT_NEEDS_REANALYSIS if needs_reanalysis else POLICY_EVENT_MERGED
        )
        enqueue_outbox_event(
            session,
            aggregate_type="policy_event",
            aggregate_id=selected_event.id,
            event_name=outbox_event_name,
            payload={
                "event_id": str(selected_event.id),
                "article_id": str(article.id),
                "match_type": selected_match_type.value,
                "candidate_score": (
                    round(float(top_candidate.score), 4) if top_candidate else None
                ),
            },
            idempotency_key=(
                f"policy_event:{selected_event.id}:{outbox_event_name}:{selected_event.revision_no}"
            ),
        )
        if needs_reanalysis:
            enqueue_bitable_sync_request(
                session,
                event_id=selected_event.id,
                trigger_event_name=POLICY_EVENT_NEEDS_REANALYSIS,
                trigger_idempotency_suffix=str(selected_event.revision_no),
                payload={"article_id": str(article.id)},
            )

        try:
            _upsert_event_vector(session, selected_event)
            _upsert_article_vector(article, str(selected_event.id))
        except Exception as exc:  # pragma: no cover
            selected_event.degraded_processing = True
            session.add(selected_event)
            logger.warning(
                "normalization.event_vector_upsert_failed",
                error=str(exc),
                event_id=str(selected_event.id),
            )

        session.commit()
        return NormalizationResult(
            article_id=str(article.id),
            event_id=str(selected_event.id),
            action="merged",
            match_type=selected_match_type.value,
            candidate_score=top_candidate.score if top_candidate else None,
            needs_analysis=True,
            needs_reanalysis=needs_reanalysis,
        )
