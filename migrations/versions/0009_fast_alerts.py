"""Fast UNVERIFIED alerts from community reports, and an 'urgent' review priority.

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-17

Approved by Omar 17 Nov 2026 (docs/superpowers/specs/2026-11-17-fast-alerts-design.md).
Written out explicitly (not generated from the live models), like 0001-0008.
notifications now records fast-alert messages too: exactly one of incident_id / fast_alert_id.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from cheqworld.db.types import GeogPoint

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def ts(name: str, nullable: bool = True) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "fast_alerts",
        sa.Column("id", sa.Text, nullable=False),
        sa.Column("hazard", sa.Text, nullable=False),
        sa.Column("trigger_rule", sa.Text, nullable=False),
        sa.Column("district", sa.Text),
        sa.Column("location", GeogPoint(), nullable=False),
        sa.Column("place_name", sa.Text),
        sa.Column("radius_m", sa.Float, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("report_count", sa.Integer, nullable=False, server_default=sa.text("1")),
        sa.Column("trigger_sender", sa.Text, nullable=False),
        sa.Column("incident_id", sa.Text),
        ts("created_at", nullable=False),
        ts("resolved_at"),
        sa.Column("resolved_by", sa.Text),
        sa.Column("is_mock", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fast_alerts")),
        sa.ForeignKeyConstraint(["incident_id"], ["incidents.id"], ondelete="SET NULL",
                                name=op.f("fk_fast_alerts_incident_id_incidents")),
        sa.CheckConstraint("trigger_rule IN ('single_report','two_reports')",
                           name=op.f("ck_fast_alerts_trigger_rule")),
        sa.CheckConstraint("status IN ('active','confirmed','cancelled')",
                           name=op.f("ck_fast_alerts_status")),
    )
    op.create_index(op.f("ix_fast_alerts_status_created_at"), "fast_alerts",
                    ["status", "created_at"])
    op.create_table(
        "fast_alert_events",
        sa.Column("fast_alert_id", sa.Text, nullable=False),
        sa.Column("event_id", sa.Text, nullable=False),
        sa.Column("sender_key", sa.Text, nullable=False),
        ts("added_at", nullable=False),
        sa.PrimaryKeyConstraint("fast_alert_id", "event_id", name=op.f("pk_fast_alert_events")),
        sa.ForeignKeyConstraint(["fast_alert_id"], ["fast_alerts.id"], ondelete="CASCADE",
                                name=op.f("fk_fast_alert_events_fast_alert_id_fast_alerts")),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE",
                                name=op.f("fk_fast_alert_events_event_id_events")),
        sa.UniqueConstraint("event_id", name=op.f("uq_fast_alert_events_event_id")),
    )

    op.alter_column("notifications", "incident_id", nullable=True)
    op.add_column("notifications", sa.Column("fast_alert_id", sa.Text))
    op.add_column("notifications", sa.Column("kind", sa.Text, nullable=False,
                                             server_default=sa.text("'incident'")))
    op.create_foreign_key(op.f("fk_notifications_fast_alert_id_fast_alerts"), "notifications",
                          "fast_alerts", ["fast_alert_id"], ["id"], ondelete="CASCADE")
    op.create_check_constraint(op.f("ck_notifications_one_target"), "notifications",
                               "(incident_id IS NULL) <> (fast_alert_id IS NULL)")

    op.drop_constraint(op.f("ck_review_tasks_priority"), "review_tasks", type_="check")
    op.create_check_constraint(op.f("ck_review_tasks_priority"), "review_tasks",
                               "priority IN ('urgent','high','normal','low')")


def downgrade() -> None:
    op.execute("UPDATE review_tasks SET priority = 'high' WHERE priority = 'urgent'")
    op.execute("UPDATE events SET review_priority = 'high' WHERE review_priority = 'urgent'")
    op.drop_constraint(op.f("ck_review_tasks_priority"), "review_tasks", type_="check")
    op.create_check_constraint(op.f("ck_review_tasks_priority"), "review_tasks",
                               "priority IN ('high','normal','low')")

    op.execute("DELETE FROM notifications WHERE fast_alert_id IS NOT NULL")
    op.drop_constraint(op.f("ck_notifications_one_target"), "notifications", type_="check")
    op.drop_constraint(op.f("fk_notifications_fast_alert_id_fast_alerts"), "notifications",
                       type_="foreignkey")
    op.drop_column("notifications", "kind")
    op.drop_column("notifications", "fast_alert_id")
    op.alter_column("notifications", "incident_id", nullable=False)

    op.drop_table("fast_alert_events")
    op.drop_index(op.f("ix_fast_alerts_status_created_at"), table_name="fast_alerts")
    op.drop_table("fast_alerts")
