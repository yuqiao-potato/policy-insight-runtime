"""notification tables

Revision ID: 20260516_01_notification_tables
Revises: 
Create Date: 2026-05-16 00:00:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260516_01_notification_tables"
down_revision = "20260507_000012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "notification_sends",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("notification_id", sa.String(length=36), nullable=False),
        sa.Column("notification_key", sa.Text(), nullable=False),
        sa.Column("notification_type", sa.Text(), nullable=False, server_default="manual"),
        sa.Column(
            "requires_receipt",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("importance_reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("body_payload_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("group_receive_id", sa.Text(), nullable=False),
        sa.Column("group_receive_id_type", sa.Text(), nullable=False, server_default="chat_id"),
        sa.Column("group_message_id", sa.Text(), nullable=True),
        sa.Column("delivery_status", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("receipt_status", sa.Text(), nullable=False, server_default="not_required"),
        sa.Column("trace_id", sa.Text(), nullable=False, server_default=""),
        sa.Column("source_kind", sa.Text(), nullable=False, server_default=""),
        sa.Column("source_ref", sa.Text(), nullable=False, server_default=""),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "notification_receipt_states",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("notification_send_id", sa.String(length=36), nullable=False),
        sa.Column("notification_id", sa.String(length=36), nullable=False),
        sa.Column("notification_key", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("user_name", sa.Text(), nullable=False, server_default=""),
        sa.Column("receive_id_type", sa.Text(), nullable=False, server_default="open_id"),
        sa.Column("message_id", sa.Text(), nullable=True),
        sa.Column("state", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("receipt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("remind_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_reminded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "uq_notification_sends_notification_id",
        "notification_sends",
        ["notification_id"],
        unique=True,
    )
    op.create_index(
        "uq_notification_receipt_states_send_user",
        "notification_receipt_states",
        ["notification_send_id", "user_id"],
        unique=True,
    )
    op.create_index(
        "ix_notification_receipt_states_state_updated_at",
        "notification_receipt_states",
        ["state", "updated_at"],
    )
    op.create_index(
        "ix_notification_sends_key_created_at",
        "notification_sends",
        ["notification_key", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_notification_sends_key_created_at", table_name="notification_sends")
    op.drop_index(
        "ix_notification_receipt_states_state_updated_at",
        table_name="notification_receipt_states",
    )
    op.drop_index(
        "uq_notification_receipt_states_send_user",
        table_name="notification_receipt_states",
    )
    op.drop_index("uq_notification_sends_notification_id", table_name="notification_sends")
    op.drop_table("notification_receipt_states")
    op.drop_table("notification_sends")
