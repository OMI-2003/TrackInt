"""State and district boundaries (OpenStreetMap) + the district / border result on each event.

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-13

Written out explicitly (not generated from the live models), like 0001-0005.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from cheqworld.db.types import GeogArea

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BORDER_CHECKS = "('unchecked','inside','outside','near_border')"


def upgrade() -> None:
    op.create_table(
        "admin_boundaries",
        sa.Column("id", sa.Text, nullable=False),
        sa.Column("admin_level", sa.Integer, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("name_hi", sa.Text),
        sa.Column("iso_code", sa.Text),
        sa.Column("state_name", sa.Text),
        sa.Column("area", GeogArea(), nullable=False),
        sa.Column("attribution", sa.Text, nullable=False),
        sa.Column("licence", sa.Text, nullable=False),
        sa.Column("data_as_of", sa.DateTime(timezone=True)),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_admin_boundaries")),
        sa.CheckConstraint("admin_level IN (4, 5)",
                           name=op.f("ck_admin_boundaries_admin_level")),
    )
    op.create_index("ix_admin_boundaries_area", "admin_boundaries", ["area"],
                    postgresql_using="gist")
    op.create_index("ix_admin_boundaries_iso_code", "admin_boundaries", ["iso_code"])

    op.add_column("events", sa.Column("location_district", sa.Text))
    op.add_column("events", sa.Column("location_border_check", sa.Text, nullable=False,
                                      server_default=sa.text("'unchecked'")))
    op.create_check_constraint(op.f("ck_events_border_check"), "events",
                               f"location_border_check IN {BORDER_CHECKS}")


def downgrade() -> None:
    op.drop_constraint(op.f("ck_events_border_check"), "events", type_="check")
    op.drop_column("events", "location_border_check")
    op.drop_column("events", "location_district")
    op.drop_index("ix_admin_boundaries_iso_code", table_name="admin_boundaries")
    op.drop_index("ix_admin_boundaries_area", table_name="admin_boundaries")
    op.drop_table("admin_boundaries")
