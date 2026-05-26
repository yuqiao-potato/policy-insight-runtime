"""notification schema bridge

Revision ID: 20260522_01_notification_schema_bridge
Revises: 20260521_01_runtime_source_crawl_state
Create Date: 2026-05-22 00:00:00.000000
"""

from __future__ import annotations

from alembic import op


revision = "20260522_01_notification_schema_bridge"
down_revision = "20260521_01_runtime_source_crawl_state"
branch_labels = None
depends_on = None
NOTIFICATION_SCHEMA = "policy_insight"
LEGACY_NOTIFICATION_SCHEMA = "public"


def upgrade() -> None:
    op.execute(f"CREATE SCHEMA IF NOT EXISTS {NOTIFICATION_SCHEMA}")
    op.execute(
        f"""
        DO $$
        BEGIN
          IF to_regclass('{LEGACY_NOTIFICATION_SCHEMA}.notification_sends') IS NOT NULL THEN
            IF to_regclass('{NOTIFICATION_SCHEMA}.notification_sends') IS NOT NULL THEN
              RAISE EXCEPTION 'notification_sends exists in both {LEGACY_NOTIFICATION_SCHEMA} and {NOTIFICATION_SCHEMA}';
            END IF;
            ALTER TABLE public.notification_sends SET SCHEMA policy_insight;
          END IF;
        END $$;
        """
    )
    op.execute(
        f"""
        DO $$
        BEGIN
          IF to_regclass('{LEGACY_NOTIFICATION_SCHEMA}.notification_receipt_states') IS NOT NULL THEN
            IF to_regclass('{NOTIFICATION_SCHEMA}.notification_receipt_states') IS NOT NULL THEN
              RAISE EXCEPTION 'notification_receipt_states exists in both {LEGACY_NOTIFICATION_SCHEMA} and {NOTIFICATION_SCHEMA}';
            END IF;
            ALTER TABLE public.notification_receipt_states SET SCHEMA policy_insight;
          END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
          IF to_regclass('{NOTIFICATION_SCHEMA}.notification_receipt_states') IS NOT NULL THEN
            IF to_regclass('{LEGACY_NOTIFICATION_SCHEMA}.notification_receipt_states') IS NOT NULL THEN
              RAISE EXCEPTION 'notification_receipt_states exists in both {LEGACY_NOTIFICATION_SCHEMA} and {NOTIFICATION_SCHEMA}';
            END IF;
            ALTER TABLE policy_insight.notification_receipt_states SET SCHEMA public;
          END IF;
        END $$;
        """
    )
    op.execute(
        f"""
        DO $$
        BEGIN
          IF to_regclass('{NOTIFICATION_SCHEMA}.notification_sends') IS NOT NULL THEN
            IF to_regclass('{LEGACY_NOTIFICATION_SCHEMA}.notification_sends') IS NOT NULL THEN
              RAISE EXCEPTION 'notification_sends exists in both {LEGACY_NOTIFICATION_SCHEMA} and {NOTIFICATION_SCHEMA}';
            END IF;
            ALTER TABLE policy_insight.notification_sends SET SCHEMA public;
          END IF;
        END $$;
        """
    )
