"""Reporter rewards: reporter profiles without login and the reject reason 'not_true'.

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-30

Approved by Omar 30 Nov 2026 (docs/superpowers/specs/2026-11-30-reporter-rewards-design.md).
`reporters` holds only a keyed hash of the random reporter ID the app sends (X-Reporter-Id),
kept long-term; `account_id` is for a later login. `report_reporters` links each community
report to it (not deleted by the 30-day sender cleanup). Points are worked out from the
moderator's decisions, so nothing else is stored.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_REASONS = "('fake','abusive','outside_area','old','duplicate','other')"
NEW_REASONS = "('fake','abusive','not_true','outside_area','old','duplicate','other')"


def ts(name: str, nullable: bool = True) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def _reasons(values: str) -> None:
    op.drop_constraint(op.f("ck_events_reject_reason"), "events", type_="check")
    op.create_check_constraint(op.f("ck_events_reject_reason"), "events",
                               f"reject_reason IS NULL OR reject_reason IN {values}")


def upgrade() -> None:
    op.create_table(
        "reporters",
        sa.Column("reporter_hash", sa.Text, nullable=False),
        ts("first_seen_at", nullable=False),
        ts("last_seen_at", nullable=False),
        sa.Column("account_id", sa.Text),
        sa.PrimaryKeyConstraint("reporter_hash", name=op.f("pk_reporters")),
    )
    op.create_table(
        "report_reporters",
        sa.Column("raw_item_id", sa.Text, nullable=False),
        sa.Column("reporter_hash", sa.Text, nullable=False),
        ts("received_at", nullable=False),
        sa.ForeignKeyConstraint(["raw_item_id"], ["raw_items.id"], ondelete="CASCADE",
                                name=op.f("fk_report_reporters_raw_item_id_raw_items")),
        sa.ForeignKeyConstraint(["reporter_hash"], ["reporters.reporter_hash"],
                                ondelete="CASCADE",
                                name=op.f("fk_report_reporters_reporter_hash_reporters")),
        sa.PrimaryKeyConstraint("raw_item_id", name=op.f("pk_report_reporters")),
    )
    op.create_index("ix_report_reporters_reporter_hash_received_at", "report_reporters",
                    ["reporter_hash", "received_at"])
    _reasons(NEW_REASONS)


def downgrade() -> None:
    op.execute("UPDATE events SET reject_reason = 'other' WHERE reject_reason = 'not_true'")
    _reasons(OLD_REASONS)
    op.drop_index("ix_report_reporters_reporter_hash_received_at", "report_reporters")
    op.drop_table("report_reporters")
    op.drop_table("reporters")
