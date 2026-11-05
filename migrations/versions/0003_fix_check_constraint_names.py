"""Rename the check constraints that 0001 created with a doubled prefix.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-05

0001 passed full names (e.g. "ck_raw_items_source_type") through the naming convention, which
added "ck_<table>_" again: "ck_raw_items_ck_raw_items_source_type". Only the names change; the
rules themselves are untouched. 0001 stays as it is because databases already ran it.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (table, short name): renamed from ck_<table>_ck_<table>_<short> to ck_<table>_<short>
CONSTRAINTS = [
    ("events", "timing"),
    ("incident_evidence", "stance"),
    ("incidents", "state"),
    ("incidents", "timing"),
    ("raw_items", "report_type"),
    ("raw_items", "source_type"),
    ("raw_items", "timing_hint"),
    ("review_tasks", "priority"),
    ("review_tasks", "status"),
]


def _rename(table: str, old: str, new: str) -> None:
    op.execute(f'ALTER TABLE "{table}" RENAME CONSTRAINT "{old}" TO "{new}"')


def upgrade() -> None:
    for table, short in CONSTRAINTS:
        _rename(table, f"ck_{table}_ck_{table}_{short}", f"ck_{table}_{short}")


def downgrade() -> None:
    for table, short in CONSTRAINTS:
        _rename(table, f"ck_{table}_{short}", f"ck_{table}_ck_{table}_{short}")
