"""legacy policy insight baseline bridge

Revision ID: 20260507_000012
Revises:
Create Date: 2026-05-18 00:00:00.000000
"""

from __future__ import annotations


revision = "20260507_000012"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Bridge legacy database baseline into the runtime-owned Alembic chain."""


def downgrade() -> None:
    """Legacy bridge revision is a no-op."""

