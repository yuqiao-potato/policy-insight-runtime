from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from policy_insight.domain.enums import ArticleState
from policy_insight.integrations.qdrant import PolicyQdrantClient
from policy_insight.models.content import CleanedArticle
from policy_insight.models.event import EventSource, PolicyEvent
from policy_insight.services.vector_service import centroid, embed_text


@dataclass(slots=True)
class QdrantRebuildItemResult:
    requested_count: int
    rebuilt_count: int
    failed_count: int
    rebuilt_ids: list[UUID]
    failed_ids: list[str]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class QdrantRebuildResult:
    target: str
    articles: QdrantRebuildItemResult | None = None
    events: QdrantRebuildItemResult | None = None
    executed_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def to_dict(self) -> dict[str, object]:
        return {
            "target": self.target,
            "articles": self.articles.to_dict() if self.articles is not None else None,
            "events": self.events.to_dict() if self.events is not None else None,
            "executed_at": self.executed_at,
        }


def _to_text_list(values: Iterable[object]) -> list[str]:
    result: list[str] = []
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text and text not in result:
            result.append(text)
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


def _fetch_articles_for_rebuild(
    session: Session,
    *,
    article_ids: list[UUID] | None = None,
    limit: int = 100,
) -> list[CleanedArticle]:
    stmt = sa.select(CleanedArticle).where(CleanedArticle.deleted_at.is_(None))
    if article_ids:
        stmt = stmt.where(CleanedArticle.id.in_(article_ids))
    else:
        stmt = stmt.where(
            CleanedArticle.current_state.in_([ArticleState.MATCHING, ArticleState.MERGED])
        )
    stmt = stmt.order_by(CleanedArticle.updated_at.desc(), CleanedArticle.created_at.desc()).limit(
        max(1, limit)
    )
    return list(session.scalars(stmt).all())


def _fetch_events_for_rebuild(
    session: Session,
    *,
    event_ids: list[UUID] | None = None,
    limit: int = 100,
) -> list[PolicyEvent]:
    stmt = sa.select(PolicyEvent).where(PolicyEvent.deleted_at.is_(None))
    if event_ids:
        stmt = stmt.where(PolicyEvent.id.in_(event_ids))
    stmt = stmt.where(PolicyEvent.source_count > 0)
    stmt = stmt.order_by(PolicyEvent.updated_at.desc(), PolicyEvent.created_at.desc()).limit(
        max(1, limit)
    )
    return list(session.scalars(stmt).all())


def _fetch_articles_for_event(session: Session, event_id: UUID) -> list[CleanedArticle]:
    stmt = (
        sa.select(CleanedArticle)
        .join(EventSource, EventSource.article_id == CleanedArticle.id)
        .where(EventSource.event_id == event_id)
        .where(CleanedArticle.deleted_at.is_(None))
        .order_by(CleanedArticle.created_at.asc())
    )
    return list(session.scalars(stmt).all())


def _article_event_map(session: Session, article_ids: list[UUID]) -> dict[str, str]:
    if not article_ids:
        return {}
    stmt = sa.select(EventSource.article_id, EventSource.event_id).where(
        EventSource.article_id.in_(article_ids)
    )
    mapping: dict[str, str] = {}
    for article_id, event_id in session.execute(stmt).all():
        mapping[str(article_id)] = str(event_id)
    return mapping


def _upsert_article(session: Session, article: CleanedArticle, event_id: str | None) -> None:
    payload = {
        "article_id": str(article.id),
        "event_id": event_id,
        "source_tier": str(article.source_tier) if article.source_tier else None,
        "countries": _to_text_list(article.countries or []),
        "published_at": article.published_at,
    }
    vector = embed_text(_article_semantic_text(article))
    PolicyQdrantClient().upsert_article_vector(str(article.id), vector, payload)
    article.embedding_vector_id = str(article.id)
    session.add(article)


def _upsert_event(session: Session, event: PolicyEvent) -> None:
    articles = _fetch_articles_for_event(session, event.id)
    vectors = [embed_text(_article_semantic_text(article)) for article in articles]
    payload = {
        "event_id": str(event.id),
        "countries": _to_text_list(event.countries or []),
        "policy_type": str(event.policy_type) if event.policy_type else None,
        "created_at": event.first_seen_at or event.created_at,
        "event_fingerprint": event.event_fingerprint,
    }
    PolicyQdrantClient().upsert_event_vector(str(event.id), centroid(vectors), payload)


def _rebuild_articles(
    session: Session,
    *,
    article_ids: list[UUID] | None,
    limit: int,
) -> QdrantRebuildItemResult:
    articles = _fetch_articles_for_rebuild(session, article_ids=article_ids, limit=limit)
    event_map = _article_event_map(session, [article.id for article in articles])
    rebuilt_ids: list[UUID] = []
    failed_ids: list[str] = []

    for article in articles:
        try:
            _upsert_article(session, article, event_map.get(str(article.id)))
        except Exception as exc:  # pragma: no cover
            failed_ids.append(f"{article.id}:{exc}")
            continue
        rebuilt_ids.append(article.id)

    session.commit()
    return QdrantRebuildItemResult(
        requested_count=len(articles),
        rebuilt_count=len(rebuilt_ids),
        failed_count=len(failed_ids),
        rebuilt_ids=rebuilt_ids,
        failed_ids=failed_ids,
    )


def _rebuild_events(
    session: Session,
    *,
    event_ids: list[UUID] | None,
    limit: int,
) -> QdrantRebuildItemResult:
    events = _fetch_events_for_rebuild(session, event_ids=event_ids, limit=limit)
    rebuilt_ids: list[UUID] = []
    failed_ids: list[str] = []

    for event in events:
        try:
            _upsert_event(session, event)
        except Exception as exc:  # pragma: no cover
            failed_ids.append(f"{event.id}:{exc}")
            continue
        rebuilt_ids.append(event.id)

    session.commit()
    return QdrantRebuildItemResult(
        requested_count=len(events),
        rebuilt_count=len(rebuilt_ids),
        failed_count=len(failed_ids),
        rebuilt_ids=rebuilt_ids,
        failed_ids=failed_ids,
    )


def rebuild_qdrant_vectors(
    session: Session,
    *,
    target: Literal["articles", "events", "all"] = "all",
    article_ids: list[UUID] | None = None,
    event_ids: list[UUID] | None = None,
    limit: int = 100,
) -> QdrantRebuildResult:
    articles_result = None
    events_result = None

    if target in {"articles", "all"}:
        articles_result = _rebuild_articles(session, article_ids=article_ids, limit=limit)
    if target in {"events", "all"}:
        events_result = _rebuild_events(session, event_ids=event_ids, limit=limit)

    return QdrantRebuildResult(
        target=target,
        articles=articles_result,
        events=events_result,
        executed_at=datetime.now(UTC),
    )


__all__ = ["QdrantRebuildItemResult", "QdrantRebuildResult", "rebuild_qdrant_vectors"]
