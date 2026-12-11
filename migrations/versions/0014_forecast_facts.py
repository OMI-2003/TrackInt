"""Forecast facts: fact_runs (raw provider answer per fetch) and facts (numbers per place).

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-11

Forecast advisories (11 Dec 2026; idea from TraQint's cell_facts, credit A. Chakraborty):
Open-Meteo rain / snow / gusts and GloFAS river discharge for the places in
config/conditions.yaml. Only adds two new tables; nothing existing changes.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "fact_runs",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_mock", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("fact_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.create_index("ix_fact_runs_source_latest", "fact_runs",
                    ["source_id", "is_mock", "fetched_at"])
    op.create_table(
        "facts",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.Text(), sa.ForeignKey("fact_runs.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("place_key", sa.Text(), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("unit", sa.Text(), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("extra", postgresql.JSONB(), nullable=True),
        sa.Column("is_mock", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.create_index("ix_facts_run_id", "facts", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_facts_run_id", table_name="facts")
    op.drop_table("facts")
    op.drop_index("ix_fact_runs_source_latest", table_name="fact_runs")
    op.drop_table("fact_runs")
