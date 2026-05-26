from __future__ import annotations

from datetime import datetime
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from policy_insight.db.base import SCHEMA_NAME, Base
from policy_insight.db.types import (
    article_state_enum,
    country_code_enum,
    policy_type_enum,
    relevance_label_enum,
    source_tier_enum,
)


class RawContent(Base):
    __tablename__ = "raw_contents"

    id: Mapped[str] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    source_id: Mapped[str] = mapped_column(
        UUID(as_uuid=True), sa.ForeignKey(f"{SCHEMA_NAME}.sources.id"), nullable=False
    )
    url: Mapped[str] = mapped_column(sa.Text, nullable=False)
    canonical_url: Mapped[str | None] = mapped_column(sa.Text)
    raw_html: Mapped[str] = mapped_column(sa.Text, nullable=False)
    crawl_metadata: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        server_default=sa.text("'{}'::jsonb"),
    )
    body_hash: Mapped[str | None] = mapped_column(sa.String(64))
    content_hash: Mapped[str] = mapped_column(sa.String(64), nullable=False, unique=True)
    collected_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )


class CleanedArticle(Base):
    __tablename__ = "cleaned_articles"

    id: Mapped[str] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    raw_content_id: Mapped[str] = mapped_column(
        UUID(as_uuid=True),
        sa.ForeignKey(f"{SCHEMA_NAME}.raw_contents.id"),
        nullable=False,
        unique=True,
    )
    source_id: Mapped[str] = mapped_column(
        UUID(as_uuid=True), sa.ForeignKey(f"{SCHEMA_NAME}.sources.id"), nullable=False
    )
    source_tier = mapped_column(source_tier_enum, nullable=False)
    title: Mapped[str | None] = mapped_column(sa.Text)
    clean_text: Mapped[str] = mapped_column(sa.Text, nullable=False)
    author: Mapped[str | None] = mapped_column(sa.Text)
    published_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    is_relevant: Mapped[bool | None] = mapped_column(sa.Boolean)
    relevance_label = mapped_column(relevance_label_enum, nullable=True)
    countries: Mapped[list] = mapped_column(
        ARRAY(country_code_enum),
        nullable=False,
        server_default=sa.text(f"ARRAY[]::{SCHEMA_NAME}.country_code[]"),
    )
    event_type_hint = mapped_column(policy_type_enum, nullable=True)
    semantic_summary: Mapped[str | None] = mapped_column(sa.Text)
    semantic_keywords: Mapped[list[str]] = mapped_column(
        ARRAY(sa.Text()),
        nullable=False,
        server_default=sa.text("ARRAY[]::text[]"),
    )
    embedding_vector_id: Mapped[str | None] = mapped_column(sa.Text)
    current_state = mapped_column(
        article_state_enum,
        nullable=False,
        server_default=sa.text(f"'{'raw_queued'}'::{SCHEMA_NAME}.article_state"),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )
