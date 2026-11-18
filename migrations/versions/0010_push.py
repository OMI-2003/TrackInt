"""Push notifications (step 9C): signed-up devices and per-device delivery results.

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-18

Approved by Omar 17 Nov 2026 (docs/superpowers/specs/2026-11-17-push-notifications-design.md).
Written out explicitly, like 0001-0009. notifications may now also hold TEST messages
(cheqworld push-test), which have neither an incident nor a fast alert.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ONE_TARGET_OLD = "(incident_id IS NULL) <> (fast_alert_id IS NULL)"
ONE_TARGET_NEW = ("(kind = 'test' AND incident_id IS NULL AND fast_alert_id IS NULL) OR "
                  "((incident_id IS NULL) <> (fast_alert_id IS NULL))")


def ts(name: str, nullable: bool = True) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "push_subscriptions",
        sa.Column("id", sa.Text, nullable=False),
        sa.Column("token", sa.Text, nullable=False),
        sa.Column("platform", sa.Text, nullable=False),
        sa.Column("districts", ARRAY(sa.Text), nullable=False,
                  server_default=sa.text("'{}'::text[]")),
        sa.Column("language", sa.Text, nullable=False, server_default=sa.text("'both'")),
        sa.Column("sender_hash", sa.Text),
        ts("created_at", nullable=False),
        ts("last_seen_at", nullable=False),
        sa.Column("failure_count", sa.Integer, nullable=False, server_default=sa.text("0")),
        ts("disabled_at"),
        sa.Column("disabled_reason", sa.Text),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_push_subscriptions")),
        sa.UniqueConstraint("token", name=op.f("uq_push_subscriptions_token")),
        sa.CheckConstraint("platform IN ('web','android','ios')",
                           name=op.f("ck_push_subscriptions_platform")),
        sa.CheckConstraint("language IN ('en','hi','both')",
                           name=op.f("ck_push_subscriptions_language")),
    )
    op.create_index(op.f("ix_push_subscriptions_districts"), "push_subscriptions",
                    ["districts"], postgresql_using="gin")
    op.create_table(
        "push_deliveries",
        sa.Column("notification_id", sa.Text, nullable=False),
        sa.Column("subscription_id", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("error", sa.Text),
        ts("attempted_at", nullable=False),
        sa.PrimaryKeyConstraint("notification_id", "subscription_id",
                                name=op.f("pk_push_deliveries")),
        sa.ForeignKeyConstraint(["notification_id"], ["notifications.id"], ondelete="CASCADE",
                                name=op.f("fk_push_deliveries_notification_id_notifications")),
        sa.ForeignKeyConstraint(["subscription_id"], ["push_subscriptions.id"],
                                ondelete="CASCADE",
                                name=op.f("fk_push_deliveries_subscription_id_push_subscriptions")),
        sa.CheckConstraint("status IN ('sent','failed','gone')",
                           name=op.f("ck_push_deliveries_status")),
    )
    op.drop_constraint(op.f("ck_notifications_one_target"), "notifications", type_="check")
    op.create_check_constraint(op.f("ck_notifications_one_target"), "notifications",
                               ONE_TARGET_NEW)


def downgrade() -> None:
    op.execute("DELETE FROM notifications WHERE kind = 'test'")
    op.drop_constraint(op.f("ck_notifications_one_target"), "notifications", type_="check")
    op.create_check_constraint(op.f("ck_notifications_one_target"), "notifications",
                               ONE_TARGET_OLD)
    op.drop_table("push_deliveries")
    op.drop_index(op.f("ix_push_subscriptions_districts"), table_name="push_subscriptions")
    op.drop_table("push_subscriptions")
