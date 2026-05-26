from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from policy_insight.db.base import Base
from policy_insight.db.types import country_code_enum, crawl_method_enum, source_tier_enum


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[str] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(sa.Text, nullable=False)
    base_url: Mapped[str] = mapped_column(sa.Text, nullable=False, unique=True)
    source_tier = mapped_column(source_tier_enum, nullable=False)
    weight: Mapped[Decimal] = mapped_column(sa.Numeric(3, 1), nullable=False)
    country = mapped_column(country_code_enum, nullable=True)
    crawl_method = mapped_column(crawl_method_enum, nullable=False)
    crawl_interval_hours: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    crawl_config: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        server_default=sa.text("'{}'::jsonb"),
    )
    crawl_state: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        server_default=sa.text("'{}'::jsonb"),
    )
    media_group: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        sa.Boolean,
        nullable=False,
        server_default=sa.text("true"),
    )
    last_crawl_started_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    last_crawled_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    last_crawl_status: Mapped[str | None] = mapped_column(sa.Text)
    last_crawl_error: Mapped[str | None] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")
    )
