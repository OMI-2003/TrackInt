"""Part A foundations: unverified groups, severity, basis chip, public incident updates.

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-19

Approved by Omar 19 Nov 2026 (docs/superpowers/specs/2026-11-19-part-a-foundations-design.md).
fast_alerts rows become "unverified groups": every usable report forms or joins one; only those
passing the fast-alert gate are pushed. Existing rows were all pushed (pushed = true).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SEVERITIES = "('low','moderate','high','critical')"
BASIS = "('saw_myself','called_officials','official_warning','several_reports')"


def ts(name: str, nullable: bool = True) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def _replace_check(table: str, name: str, condition: str) -> None:
    op.drop_constraint(op.f(f"ck_{table}_{name}"), table, type_="check")
    op.create_check_constraint(op.f(f"ck_{table}_{name}"), table, condition)


def upgrade() -> None:
    op.add_column("fast_alerts", sa.Column("severity", sa.Text))
    op.add_column("fast_alerts", sa.Column("topic", sa.Text))
    op.add_column("fast_alerts", sa.Column("public_text", sa.Text))
    op.add_column("fast_alerts", sa.Column("text_hidden", sa.Boolean, nullable=False,
                                           server_default=sa.text("false")))
    op.add_column("fast_alerts", sa.Column("pushed", sa.Boolean, nullable=False,
                                           server_default=sa.text("true")))
    op.add_column("fast_alerts", ts("last_report_at"))
    op.execute("UPDATE fast_alerts SET last_report_at = created_at")
    _replace_check("fast_alerts", "trigger_rule",
                   "trigger_rule IN ('single_report','two_reports','display_only')")
    _replace_check("fast_alerts", "status",
                   "status IN ('active','confirmed','cancelled','expired')")

    op.add_column("incidents", sa.Column("severity", sa.Text))
    op.add_column("incidents", sa.Column("severity_source", sa.Text))
    op.add_column("incidents", sa.Column("verification_basis_code", sa.Text))
    op.create_check_constraint(op.f("ck_incidents_severity"), "incidents",
                               f"severity IS NULL OR severity IN {SEVERITIES}")
    op.create_check_constraint(
        op.f("ck_incidents_severity_source"), "incidents",
        "severity_source IS NULL OR severity_source IN ('suggested','confirmed')")
    op.create_check_constraint(
        op.f("ck_incidents_verification_basis_code"), "incidents",
        f"verification_basis_code IS NULL OR verification_basis_code IN {BASIS}")
    # Incidents made before Part A: severity suggested from their categories, the same default
    # lists as config/alert_rules.yaml -> severity.defaults on 20 Nov 2026 (no escalation).
    op.execute(
        "UPDATE incidents SET severity_source = 'suggested', severity = CASE "
        "WHEN categories && ARRAY['landslide','flood','cloudburst','snow_avalanche','earthquake',"
        "'fire','accident','medical_emergency','wildlife_attack','dam_break'] THEN 'high' "
        "WHEN categories && ARRAY['heavy_rain','thunderstorm_lightning','road_blockage',"
        "'infrastructure_outage','crime','protest','fog'] THEN 'moderate' ELSE 'low' END "
        "WHERE severity IS NULL")
    op.create_check_constraint(op.f("ck_fast_alerts_severity"), "fast_alerts",
                               f"severity IS NULL OR severity IN {SEVERITIES}")

    # Filter fixes (20 Nov 2026): why a report was rejected; only fake/abusive count toward
    # holding a sender's new reports.
    op.add_column("events", sa.Column("reject_reason", sa.Text))
    op.create_check_constraint(
        op.f("ck_events_reject_reason"), "events",
        "reject_reason IS NULL OR reject_reason IN "
        "('fake','abusive','outside_area','old','duplicate','other')")

    op.create_table(
        "incident_updates",
        sa.Column("id", sa.Text, nullable=False),
        sa.Column("incident_id", sa.Text, nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("text_hi", sa.Text),
        sa.Column("created_by", sa.Text, nullable=False),
        ts("created_at", nullable=False),
        sa.Column("is_mock", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_incident_updates")),
        sa.ForeignKeyConstraint(["incident_id"], ["incidents.id"], ondelete="CASCADE",
                                name=op.f("fk_incident_updates_incident_id_incidents")),
    )


def downgrade() -> None:
    op.drop_table("incident_updates")
    op.drop_constraint(op.f("ck_events_reject_reason"), "events", type_="check")
    op.drop_constraint(op.f("ck_fast_alerts_severity"), "fast_alerts", type_="check")
    op.drop_column("events", "reject_reason")
    for name in ("verification_basis_code", "severity_source", "severity"):
        op.drop_constraint(op.f(f"ck_incidents_{name}"), "incidents", type_="check")
        op.drop_column("incidents", name)
    # Groups that were never pushed did not exist before 0011: remove them.
    op.execute("DELETE FROM fast_alerts WHERE trigger_rule = 'display_only'")
    op.execute("UPDATE fast_alerts SET status = 'active' WHERE status = 'expired'")
    _replace_check("fast_alerts", "status", "status IN ('active','confirmed','cancelled')")
    _replace_check("fast_alerts", "trigger_rule",
                   "trigger_rule IN ('single_report','two_reports')")
    for name in ("last_report_at", "pushed", "text_hidden", "public_text", "topic", "severity"):
        op.drop_column("fast_alerts", name)
