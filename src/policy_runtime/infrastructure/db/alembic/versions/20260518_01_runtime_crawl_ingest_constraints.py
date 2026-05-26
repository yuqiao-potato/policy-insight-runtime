"""runtime crawl ingest constraints

Revision ID: 20260518_01_runtime_crawl_ingest_constraints
Revises: 20260517_01_runtime_crawling_tables
Create Date: 2026-05-18 00:00:00.000000
"""

from __future__ import annotations

from alembic import op


revision = "20260518_01_runtime_crawl_ingest_constraints"
down_revision = "20260517_01_runtime_crawling_tables"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_runtime_raw_contents_source_canonical_hash",
        "runtime_raw_contents",
        ["source_id", "canonical_url", "content_hash"],
        schema="policy_runtime",
    )
    op.create_unique_constraint(
        "uq_runtime_articles_raw_content_id",
        "runtime_articles",
        ["raw_content_id"],
        schema="policy_runtime",
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_runtime_articles_raw_content_id",
        "runtime_articles",
        schema="policy_runtime",
        type_="unique",
    )
    op.drop_constraint(
        "uq_runtime_raw_contents_source_canonical_hash",
        "runtime_raw_contents",
        schema="policy_runtime",
        type_="unique",
    )
