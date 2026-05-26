from __future__ import annotations

from uuid import UUID

import sqlalchemy as sa
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from policy_insight.domain.enums import CountryCode
from policy_insight.models.source import Source
from policy_insight.schemas.source import SourceCreate


def list_sources(
    session: Session,
    *,
    active_only: bool | None = None,
    country: CountryCode | None = None,
) -> list[Source]:
    stmt = sa.select(Source).order_by(Source.source_tier, Source.name)
    if active_only is not None:
        stmt = stmt.where(Source.is_active.is_(active_only))
    if country:
        stmt = stmt.where(Source.country == country)
    return list(session.scalars(stmt).all())


def get_source(session: Session, source_id: UUID) -> Source:
    source = session.get(Source, source_id)
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source not found")
    return source


def get_source_by_base_url(session: Session, base_url: str) -> Source | None:
    return session.scalar(sa.select(Source).where(Source.base_url == base_url))


def get_source_by_name(session: Session, name: str) -> Source | None:
    return session.scalar(sa.select(Source).where(Source.name == name))


def create_source(session: Session, payload: SourceCreate) -> Source:
    source, created, _ = upsert_source(session, payload, overwrite_existing=False)
    if not created:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Source with the same base_url already exists",
        )
    session.commit()
    session.refresh(source)
    return source


def upsert_source(
    session: Session,
    payload: SourceCreate,
    *,
    overwrite_existing: bool,
) -> tuple[Source, bool, bool]:
    existing = get_source_by_base_url(session, str(payload.base_url))
    if existing is None:
        existing = get_source_by_name(session, payload.name)
    if existing is None:
        source = Source(
            name=payload.name,
            base_url=str(payload.base_url),
            source_tier=payload.source_tier,
            weight=payload.weight,
            country=payload.country,
            crawl_method=payload.crawl_method,
            crawl_interval_hours=payload.crawl_interval_hours,
            crawl_config=payload.crawl_config,
            media_group=payload.media_group,
            is_active=payload.is_active,
        )
        session.add(source)
        session.flush()
        return source, True, False

    if not overwrite_existing:
        return existing, False, False

    existing.name = payload.name
    existing.base_url = str(payload.base_url)
    existing.source_tier = payload.source_tier
    existing.weight = payload.weight
    existing.country = payload.country
    existing.crawl_method = payload.crawl_method
    existing.crawl_interval_hours = payload.crawl_interval_hours
    existing.crawl_config = payload.crawl_config
    existing.media_group = payload.media_group
    existing.is_active = payload.is_active
    session.add(existing)
    session.flush()
    return existing, False, True


def update_source_status(session: Session, source_id: UUID, *, is_active: bool) -> Source:
    source = get_source(session, source_id)
    source.is_active = is_active
    session.add(source)
    session.commit()
    session.refresh(source)
    return source
