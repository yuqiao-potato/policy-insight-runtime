from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from policy_runtime.infrastructure.db.base import Base


class RuntimeSourceModel(Base):
    __tablename__ = "runtime_sources"
    __table_args__ = {"schema": "policy_runtime"}

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(Text, nullable=False)
    base_url: Mapped[str] = mapped_column(Text, nullable=False)
    country: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_tier: Mapped[str] = mapped_column(Text, nullable=False, default="")
    crawl_method: Mapped[str] = mapped_column(Text, nullable=False)
    crawl_interval_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    crawl_config_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    crawl_state_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_crawl_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_crawled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_crawl_status: Mapped[str] = mapped_column(Text, nullable=False, default="")
    last_crawl_error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class RuntimeCrawlRunModel(Base):
    __tablename__ = "runtime_crawl_runs"
    __table_args__ = {"schema": "policy_runtime"}

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    source_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("policy_runtime.runtime_sources.id"), nullable=False
    )
    run_token: Mapped[str] = mapped_column(Text, nullable=False, default="")
    trigger: Mapped[str] = mapped_column(Text, nullable=False, default="manual")
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetched_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicate_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class RuntimeRawContentModel(Base):
    __tablename__ = "runtime_raw_contents"
    __table_args__ = (
        UniqueConstraint(
            "source_id",
            "canonical_url",
            "content_hash",
            name="uq_runtime_raw_contents_source_canonical_hash",
        ),
        {"schema": "policy_runtime"},
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    source_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("policy_runtime.runtime_sources.id"), nullable=False
    )
    crawl_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("policy_runtime.runtime_crawl_runs.id"), nullable=False
    )
    url: Mapped[str] = mapped_column(Text, nullable=False)
    canonical_url: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False, default="")
    body_hash: Mapped[str] = mapped_column(Text, nullable=False, default="")
    raw_html: Mapped[str] = mapped_column(Text, nullable=False, default="")
    title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    collected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    crawl_metadata_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class RuntimeArticleModel(Base):
    __tablename__ = "runtime_articles"
    __table_args__ = (
        UniqueConstraint("raw_content_id", name="uq_runtime_articles_raw_content_id"),
        {"schema": "policy_runtime"},
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    raw_content_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("policy_runtime.runtime_raw_contents.id"), nullable=False
    )
    source_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("policy_runtime.runtime_sources.id"), nullable=False
    )
    title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    clean_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    author: Mapped[str] = mapped_column(Text, nullable=False, default="")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    language: Mapped[str] = mapped_column(Text, nullable=False, default="")
    country_hints_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    semantic_keywords_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    is_relevant: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    relevance_label: Mapped[str] = mapped_column(Text, nullable=False, default="")
    normalization_metadata_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class RuntimeDispatchLeaseModel(Base):
    __tablename__ = "runtime_dispatch_leases"
    __table_args__ = {"schema": "policy_runtime"}

    lease_key: Mapped[str] = mapped_column(Text, primary_key=True)
    owner: Mapped[str] = mapped_column(Text, nullable=False)
    acquired_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
