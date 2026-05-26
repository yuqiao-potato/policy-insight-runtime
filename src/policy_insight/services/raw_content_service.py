from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urljoin
from uuid import UUID

import sqlalchemy as sa
from bs4 import BeautifulSoup
from sqlalchemy.orm import Session

from policy_insight.domain.events import RAW_CONTENT_CREATED
from policy_insight.models.content import RawContent
from policy_insight.services.hash_service import (
    compute_body_hash,
    compute_content_hash,
    normalize_url_for_hash,
)
from policy_insight.services.outbox_service import enqueue_outbox_event


@dataclass(slots=True)
class RawContentIngestResult:
    raw_content: RawContent
    created: bool
    content_hash: str
    canonical_url: str
    body_hash: str
    title: str | None
    published_at: datetime | None
    metadata: dict[str, Any]


def get_raw_content(session: Session, raw_content_id: UUID) -> RawContent | None:
    return session.get(RawContent, raw_content_id)


def _extract_canonical_href(raw_html: str) -> str | None:
    if "<" not in raw_html or ">" not in raw_html:
        return None
    soup = BeautifulSoup(raw_html, "html.parser")
    for tag in soup.find_all("link"):
        rel_value = tag.get("rel")
        rel_tokens = rel_value if isinstance(rel_value, list) else [rel_value]
        if any(isinstance(token, str) and token.lower() == "canonical" for token in rel_tokens):
            href = tag.get("href")
            if isinstance(href, str) and href.strip():
                return href.strip()
    for attrs in ({"property": "og:url"}, {"name": "og:url"}):
        tag = soup.find("meta", attrs=attrs)
        if tag and tag.get("content"):
            return str(tag["content"]).strip()
    return None


def extract_canonical_url(raw_html: str, url: str) -> str:
    normalized_url = normalize_url_for_hash(url)
    canonical_href = _extract_canonical_href(raw_html)
    if canonical_href is None:
        return normalized_url
    return normalize_url_for_hash(urljoin(normalized_url, canonical_href))


def _sanitize_text(value: str | None) -> str | None:
    if value is None:
        return None
    return value.replace("\x00", "")


def _sanitize_metadata_value(value: Any) -> Any:
    if isinstance(value, str):
        return _sanitize_text(value)
    if isinstance(value, list):
        return [_sanitize_metadata_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _sanitize_metadata_value(item) for key, item in value.items()}
    return value


def _build_crawl_metadata(
    *,
    title: str | None,
    published_at: datetime | None,
    metadata: dict[str, Any] | None,
) -> dict[str, Any]:
    normalized_metadata = _sanitize_metadata_value(dict(metadata or {}))
    if isinstance(title, str) and title.strip():
        normalized_metadata["title"] = title.strip()
    if published_at is not None:
        normalized_metadata["published_at"] = published_at.isoformat()
    return normalized_metadata


def _metadata_value_is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, dict)):
        return len(value) == 0
    return False


def _merge_missing_crawl_metadata(
    existing_metadata: dict[str, Any],
    incoming_metadata: dict[str, Any],
) -> dict[str, Any]:
    merged = dict(existing_metadata)
    for key, value in incoming_metadata.items():
        if _metadata_value_is_missing(merged.get(key)) and not _metadata_value_is_missing(value):
            merged[key] = value
    return merged


def ingest_raw_content(
    session: Session,
    *,
    source_id,
    url: str,
    raw_html: str,
    collected_at: datetime | None = None,
    title: str | None = None,
    published_at: datetime | None = None,
    metadata: dict[str, Any] | None = None,
) -> RawContentIngestResult:
    collected_at = collected_at or datetime.now(UTC)
    sanitized_raw_html = _sanitize_text(raw_html) or ""
    sanitized_title = _sanitize_text(title)
    crawl_metadata = _build_crawl_metadata(
        title=sanitized_title,
        published_at=published_at,
        metadata=metadata,
    )
    canonical_url = extract_canonical_url(sanitized_raw_html, url)
    body_hash = compute_body_hash(sanitized_raw_html)
    content_hash = compute_content_hash(url=canonical_url, body=sanitized_raw_html)
    existing = session.scalar(sa.select(RawContent).where(RawContent.content_hash == content_hash))
    if existing is None:
        body_hash_match = session.scalar(
            sa.select(RawContent)
            .where(RawContent.source_id == source_id)
            .where(RawContent.body_hash == body_hash)
            .order_by(RawContent.created_at.desc())
            .limit(1)
        )
        existing_canonical_url = normalize_url_for_hash(
            getattr(body_hash_match, "canonical_url", None) or getattr(body_hash_match, "url", None)
        ) if body_hash_match is not None else None
        if body_hash_match is not None and existing_canonical_url == canonical_url:
            existing = body_hash_match
    if existing is not None:
        merged_metadata = _merge_missing_crawl_metadata(
            dict(existing.crawl_metadata)
            if isinstance(getattr(existing, "crawl_metadata", None), dict)
            else {},
            crawl_metadata,
        )
        if merged_metadata != getattr(existing, "crawl_metadata", None):
            existing.crawl_metadata = merged_metadata
        return RawContentIngestResult(
            raw_content=existing,
            created=False,
            content_hash=content_hash,
            canonical_url=canonical_url,
            body_hash=body_hash,
            title=sanitized_title,
            published_at=published_at,
            metadata=merged_metadata,
        )

    raw_content = RawContent(
        source_id=source_id,
        url=canonical_url,
        canonical_url=canonical_url,
        raw_html=sanitized_raw_html,
        crawl_metadata=crawl_metadata,
        body_hash=body_hash,
        content_hash=content_hash,
        collected_at=collected_at,
    )
    session.add(raw_content)
    session.flush()

    enqueue_outbox_event(
        session,
        aggregate_type="raw_content",
        aggregate_id=raw_content.id,
        event_name=RAW_CONTENT_CREATED,
        payload={
            "raw_content_id": str(raw_content.id),
            "source_id": str(source_id),
            "url": canonical_url,
        },
        idempotency_key=f"raw_content:{raw_content.id}:{RAW_CONTENT_CREATED}",
    )
    return RawContentIngestResult(
        raw_content=raw_content,
        created=True,
        content_hash=content_hash,
        canonical_url=canonical_url,
        body_hash=body_hash,
        title=sanitized_title,
        published_at=published_at,
        metadata=crawl_metadata,
    )
