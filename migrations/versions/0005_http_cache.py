"""ETag cache for provider feeds (SACHET integration guide: If-None-Match / 304).

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-12

Written out explicitly (not generated from the live models), like 0001-0004.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "http_cache",
        sa.Column("url", sa.Text, nullable=False),
        sa.Column("etag", sa.Text),
        sa.Column("last_status", sa.Integer),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("url", name=op.f("pk_http_cache")),
    )


def downgrade() -> None:
    op.drop_table("http_cache")
