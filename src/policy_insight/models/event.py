from __future__ import annotations

from datetime import date, datetime
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from policy_insight.db.base import SCHEMA_NAME, Base
from policy_insight.db.types import (
    country_code_enum,
    event_state_enum,
    impact_rating_enum,
    knowledge_value_type_enum,
    match_type_enum,
    policy_type_enum,
    processing_tier_enum,
    source_tier_enum,
)


class PolicyEvent(Base):
    __tablename__ = "policy_events"

    id: Mapped[str] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    event_fingerprint: Mapped[str | None] = mapped_column(sa.Text)
    revision_no: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, server_default=sa.text("1")
    )
    countries: Mapped[list] = mapped_column(
        ARRAY(country_code_enum),
        nullable=False,
        server_default=sa.text(f"ARRAY[]::{SCHEMA_NAME}.country_code[]"),
    )
    policy_type = mapped_column(policy_type_enum, nullable=True)
    summary_zh: Mapped[str | None] = mapped_column(sa.Text)
    summary_en: Mapped[str | None] = mapped_column(sa.Text)
    impact_rating = mapped_column(impact_rating_enum, nullable=True)
    original_rating = mapped_column(impact_rating_enum, nullable=True)
    rating_reason: Mapped[str | None] = mapped_column(sa.Text)
    key_values: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")
    )
    effective_date: Mapped[date | None] = mapped_column(sa.Date)
    issuing_body: Mapped[str | None] = mapped_column(sa.Text)
    source_discrepancies: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")
    )
    action_items: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")
    )
    impact_analysis: Mapped[str | None] = mapped_column(sa.Text)
    risk_assessment: Mapped[str | None] = mapped_column(sa.Text)
    processing_tier = mapped_column(processing_tier_enum, nullable=True)
    degraded_processing: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("false")
    )
    current_state = mapped_column(
        event_state_enum,
        nullable=False,
        server_default=sa.text(f"'{'pending_analysis'}'::{SCHEMA_NAME}.event_state"),
    )
    validation_result: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")
    )
    confidence_score: Mapped[float | None] = mapped_column(sa.Numeric(6, 2))
    highest_source_tier = mapped_column(source_tier_enum, nullable=True)
    knowledge_conflict: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("false")
    )
    knowledge_conflict_detail: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")
    )
    lark_record_id: Mapped[str | None] = mapped_column(sa.Text)
    source_count: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, server_default=sa.text("0")
    )
    first_seen_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )


class EventSource(Base):
    __tablename__ = "event_sources"
    __table_args__ = (
        sa.UniqueConstraint("event_id", "article_id", name="uq_event_sources_event_article"),
        sa.UniqueConstraint("article_id", name="uq_event_sources_article_id"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    event_id: Mapped[str] = mapped_column(
        UUID(as_uuid=True), sa.ForeignKey(f"{SCHEMA_NAME}.policy_events.id"), nullable=False
    )
    article_id: Mapped[str] = mapped_column(
        UUID(as_uuid=True), sa.ForeignKey(f"{SCHEMA_NAME}.cleaned_articles.id"), nullable=False
    )
    source_id: Mapped[str] = mapped_column(
        UUID(as_uuid=True), sa.ForeignKey(f"{SCHEMA_NAME}.sources.id"), nullable=False
    )
    source_tier = mapped_column(source_tier_enum, nullable=False)
    is_independent: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("true")
    )
    match_type = mapped_column(match_type_enum, nullable=False)
    added_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )


class KnowledgeBase(Base):
    __tablename__ = "knowledge_base"
    __table_args__ = (
        sa.UniqueConstraint("country", "topic", name="uq_knowledge_base_country_topic"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    country = mapped_column(country_code_enum, nullable=False)
    topic: Mapped[str] = mapped_column(sa.Text, nullable=False)
    current_value: Mapped[str] = mapped_column(sa.Text, nullable=False)
    value_type = mapped_column(knowledge_value_type_enum, nullable=False)
    effective_date: Mapped[date | None] = mapped_column(sa.Date)
    source_event_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=True), sa.ForeignKey(f"{SCHEMA_NAME}.policy_events.id")
    )
    is_confirmed: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("false")
    )
    confirmed_by: Mapped[str | None] = mapped_column(sa.Text)
    confirmed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    previous_value: Mapped[str | None] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )
