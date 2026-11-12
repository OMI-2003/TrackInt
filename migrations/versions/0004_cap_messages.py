"""Official CAP warning chains (Alert -> Update -> Cancel) and their areas.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-12

Written out explicitly (not generated from the live models), like 0001-0003.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from cheqworld.db.types import GeogArea

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CAP_MSG_TYPES = "('Alert','Update','Cancel','Ack','Error')"


def ts(name, nullable=True, **kw):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable, **kw)


def upgrade() -> None:
    op.create_table(
        "cap_messages",
        sa.Column("raw_item_id", sa.Text, nullable=False),
        sa.Column("sender", sa.Text, nullable=False),
        sa.Column("identifier", sa.Text, nullable=False),
        ts("sent_at"),
        sa.Column("msg_type", sa.Text, nullable=False),
        sa.Column("thread_key", sa.Text, nullable=False),
        sa.Column("superseded_by", sa.Text),
        sa.Column("withdrawn", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("area", GeogArea()),
        ts("created_at", nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("raw_item_id", name=op.f("pk_cap_messages")),
        sa.ForeignKeyConstraint(["raw_item_id"], ["raw_items.id"], ondelete="CASCADE",
                                name=op.f("fk_cap_messages_raw_item_id_raw_items")),
        sa.ForeignKeyConstraint(["superseded_by"], ["raw_items.id"], ondelete="SET NULL",
                                name=op.f("fk_cap_messages_superseded_by_raw_items")),
        sa.UniqueConstraint("sender", "identifier",
                            name=op.f("uq_cap_messages_sender_identifier")),
        sa.CheckConstraint(f"msg_type IN {CAP_MSG_TYPES}", name=op.f("ck_cap_messages_msg_type")),
    )
    op.create_index("ix_cap_messages_thread_key", "cap_messages", ["thread_key"])
    op.create_index("ix_cap_messages_area", "cap_messages", ["area"], postgresql_using="gist")

    op.create_table(
        "cap_references",
        sa.Column("raw_item_id", sa.Text, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("ref_sender", sa.Text, nullable=False),
        sa.Column("ref_identifier", sa.Text, nullable=False),
        ts("ref_sent_at"),
        sa.PrimaryKeyConstraint("raw_item_id", "position", name=op.f("pk_cap_references")),
        sa.ForeignKeyConstraint(["raw_item_id"], ["cap_messages.raw_item_id"], ondelete="CASCADE",
                                name=op.f("fk_cap_references_raw_item_id_cap_messages")),
    )
    op.create_index("ix_cap_references_target", "cap_references",
                    ["ref_sender", "ref_identifier"])


def downgrade() -> None:
    op.drop_table("cap_references")
    op.drop_table("cap_messages")
