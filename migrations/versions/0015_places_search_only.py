"""Places for search only: places.search_only.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-16

Place search covers every place (Omar, 16 Dec 2026): temples, lakes, peaks, stations, airports
and towns outside Uttarakhand are loaded for the journey planner's place search only. A report
is never placed on them and alert titles never name them. Existing rows: false (unchanged).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("places", sa.Column("search_only", sa.Boolean(),
                                      server_default=sa.text("false"), nullable=False))


def downgrade() -> None:
    op.drop_column("places", "search_only")
