"""Categories on UNVERIFIED alerts: a list per group, who set it, and the hazard of the push.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-01

Approved by Omar 1 Dec 2026 (docs/superpowers/specs/2026-12-01-categories-design.md). A group
(one UNVERIFIED alert) may have several categories; the most serious leads (`hazard`, `topic`).
`categories_by_moderator`: once a moderator set them, nothing automatic changes them.
`pushed_hazard`: the hazard named in the push, so follow-ups match what people were warned
about. Only adds columns: old rows mean `[hazard]`, not set by a moderator, no push hazard.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("fast_alerts", sa.Column("categories", postgresql.ARRAY(sa.Text()),
                                           nullable=True))
    op.add_column("fast_alerts", sa.Column("categories_by_moderator", sa.Boolean(),
                                           server_default=sa.text("false"), nullable=False))
    op.add_column("fast_alerts", sa.Column("pushed_hazard", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("fast_alerts", "pushed_hazard")
    op.drop_column("fast_alerts", "categories_by_moderator")
    op.drop_column("fast_alerts", "categories")
