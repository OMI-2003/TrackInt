"""Safe intake: who sent which community report (as a keyed hash only) and blocked senders.

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-16

Written out explicitly (not generated from the live models), like 0001-0007.
Kept apart from raw_items (originals are never modified): rows older than
SENDER_HASH_RETENTION_DAYS are deleted by the worker.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "report_senders",
        sa.Column("raw_item_id", sa.Text, nullable=False),
        sa.Column("sender_hash", sa.Text, nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("raw_item_id", name=op.f("pk_report_senders")),
        sa.ForeignKeyConstraint(["raw_item_id"], ["raw_items.id"], ondelete="CASCADE",
                                name=op.f("fk_report_senders_raw_item_id_raw_items")),
    )
    op.create_index(op.f("ix_report_senders_sender_hash_received_at"), "report_senders",
                    ["sender_hash", "received_at"])
    op.create_table(
        "blocked_senders",
        sa.Column("sender_hash", sa.Text, nullable=False),
        sa.Column("blocked_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.Text),
        sa.Column("blocked_by", sa.Text, nullable=False),
        sa.Column("from_report_id", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("sender_hash", name=op.f("pk_blocked_senders")),
    )


def downgrade() -> None:
    op.drop_table("blocked_senders")
    op.drop_index(op.f("ix_report_senders_sender_hash_received_at"), table_name="report_senders")
    op.drop_table("report_senders")
