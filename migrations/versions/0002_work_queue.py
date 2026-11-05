"""Background work queue for the worker process.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-05

Written out explicitly (not generated from the live models), like 0001.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

WORK_STATUSES = "('queued','running','succeeded','failed','dead')"


def ts(name, nullable=True, **kw):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable, **kw)


def upgrade() -> None:
    op.create_table(
        "work_queue",
        sa.Column("id", sa.Text, nullable=False),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("raw_item_id", sa.Text),
        sa.Column("payload", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.Text, nullable=False, server_default=sa.text("'queued'")),
        sa.Column("attempts", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("max_attempts", sa.Integer, nullable=False, server_default=sa.text("5")),
        ts("run_after", nullable=False, server_default=sa.text("now()")),
        sa.Column("locked_by", sa.Text),
        ts("locked_at"),
        sa.Column("last_error", sa.Text),
        ts("created_at", nullable=False, server_default=sa.text("now()")),
        ts("updated_at", nullable=False, server_default=sa.text("now()")),
        ts("finished_at"),
        sa.PrimaryKeyConstraint("id", name="pk_work_queue"),
        sa.ForeignKeyConstraint(["raw_item_id"], ["raw_items.id"], ondelete="CASCADE",
                                name="fk_work_queue_raw_item_id_raw_items"),
        # op.f(): the name is final. A plain string gets the naming convention's "ck_<table>_"
        # prefix added again (the doubled ck_*_ck_* names that 0001 produced).
        sa.CheckConstraint(f"status IN {WORK_STATUSES}", name=op.f("ck_work_queue_status")),
        sa.CheckConstraint("attempts >= 0 AND max_attempts >= 1",
                           name=op.f("ck_work_queue_attempts")),
    )
    op.create_index("ix_work_queue_ready", "work_queue", ["run_after"],
                    postgresql_where=sa.text("status = 'queued'"))
    op.create_index("uq_work_queue_kind_raw_item_id", "work_queue", ["kind", "raw_item_id"],
                    unique=True, postgresql_where=sa.text("raw_item_id IS NOT NULL"))


def downgrade() -> None:
    op.drop_table("work_queue")
