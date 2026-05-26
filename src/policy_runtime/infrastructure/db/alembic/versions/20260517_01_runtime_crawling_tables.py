"""runtime crawling tables

Revision ID: 20260517_01_runtime_crawling_tables
Revises: 20260516_01_notification_tables
Create Date: 2026-05-17 00:00:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260517_01_runtime_crawling_tables"
down_revision = "20260516_01_notification_tables"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE alembic_version ALTER COLUMN version_num TYPE TEXT")
    op.execute("CREATE SCHEMA IF NOT EXISTS policy_runtime")
    op.create_table(
        "runtime_sources",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("base_url", sa.Text(), nullable=False),
        sa.Column("country", sa.Text(), nullable=False, server_default=""),
        sa.Column("source_tier", sa.Text(), nullable=False, server_default=""),
        sa.Column("crawl_method", sa.Text(), nullable=False),
        sa.Column("crawl_interval_hours", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("crawl_config_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("last_crawl_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_crawled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_crawl_status", sa.Text(), nullable=False, server_default=""),
        sa.Column("last_crawl_error", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        schema="policy_runtime",
    )
    op.create_table(
        "runtime_crawl_runs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("source_id", sa.String(length=36), nullable=False),
        sa.Column("run_token", sa.Text(), nullable=False, server_default=""),
        sa.Column("trigger", sa.Text(), nullable=False, server_default="manual"),
        sa.Column("status", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("attempt_no", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fetched_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duplicate_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=False, server_default=""),
        sa.Column("payload_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["source_id"], ["policy_runtime.runtime_sources.id"]),
        schema="policy_runtime",
    )
    op.create_table(
        "runtime_raw_contents",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("source_id", sa.String(length=36), nullable=False),
        sa.Column("crawl_run_id", sa.String(length=36), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("canonical_url", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False, server_default=""),
        sa.Column("body_hash", sa.Text(), nullable=False, server_default=""),
        sa.Column("raw_html", sa.Text(), nullable=False, server_default=""),
        sa.Column("title", sa.Text(), nullable=False, server_default=""),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("collected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("crawl_metadata_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["source_id"], ["policy_runtime.runtime_sources.id"]),
        sa.ForeignKeyConstraint(["crawl_run_id"], ["policy_runtime.runtime_crawl_runs.id"]),
        schema="policy_runtime",
    )
    op.create_table(
        "runtime_articles",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("raw_content_id", sa.String(length=36), nullable=False),
        sa.Column("source_id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.Text(), nullable=False, server_default=""),
        sa.Column("clean_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("author", sa.Text(), nullable=False, server_default=""),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("language", sa.Text(), nullable=False, server_default=""),
        sa.Column("country_hints_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("semantic_keywords_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("is_relevant", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("relevance_label", sa.Text(), nullable=False, server_default=""),
        sa.Column("normalization_metadata_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["raw_content_id"], ["policy_runtime.runtime_raw_contents.id"]),
        sa.ForeignKeyConstraint(["source_id"], ["policy_runtime.runtime_sources.id"]),
        schema="policy_runtime",
    )
    op.create_table(
        "runtime_dispatch_leases",
        sa.Column("lease_key", sa.Text(), primary_key=True),
        sa.Column("owner", sa.Text(), nullable=False),
        sa.Column("acquired_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False, server_default="{}"),
        schema="policy_runtime",
    )
    op.create_index(
        "ix_runtime_crawl_runs_source_started_at",
        "runtime_crawl_runs",
        ["source_id", "started_at"],
        schema="policy_runtime",
    )
    op.create_index(
        "ix_runtime_raw_contents_source_canonical_url",
        "runtime_raw_contents",
        ["source_id", "canonical_url"],
        schema="policy_runtime",
    )
    op.create_index(
        "ix_runtime_articles_source_published_at",
        "runtime_articles",
        ["source_id", "published_at"],
        schema="policy_runtime",
    )
    op.create_index(
        "ix_runtime_dispatch_leases_expires_at",
        "runtime_dispatch_leases",
        ["expires_at"],
        schema="policy_runtime",
    )


def downgrade() -> None:
    op.drop_index(
        "ix_runtime_dispatch_leases_expires_at",
        table_name="runtime_dispatch_leases",
        schema="policy_runtime",
    )
    op.drop_index(
        "ix_runtime_articles_source_published_at",
        table_name="runtime_articles",
        schema="policy_runtime",
    )
    op.drop_index(
        "ix_runtime_raw_contents_source_canonical_url",
        table_name="runtime_raw_contents",
        schema="policy_runtime",
    )
    op.drop_index(
        "ix_runtime_crawl_runs_source_started_at",
        table_name="runtime_crawl_runs",
        schema="policy_runtime",
    )
    op.drop_table("runtime_dispatch_leases", schema="policy_runtime")
    op.drop_table("runtime_articles", schema="policy_runtime")
    op.drop_table("runtime_raw_contents", schema="policy_runtime")
    op.drop_table("runtime_crawl_runs", schema="policy_runtime")
    op.drop_table("runtime_sources", schema="policy_runtime")
