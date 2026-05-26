"""runtime source crawl state

Revision ID: 20260521_01_runtime_source_crawl_state
Revises: 20260518_01_runtime_crawl_ingest_constraints
Create Date: 2026-05-21 00:00:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260521_01_runtime_source_crawl_state"
down_revision = "20260518_01_runtime_crawl_ingest_constraints"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "runtime_sources",
        sa.Column("crawl_state_json", sa.Text(), nullable=False, server_default="{}"),
        schema="policy_runtime",
    )


def downgrade() -> None:
    op.drop_column("runtime_sources", "crawl_state_json", schema="policy_runtime")
