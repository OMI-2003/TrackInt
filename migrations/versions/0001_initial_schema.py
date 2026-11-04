"""Initial PostgreSQL + PostGIS schema (replaces the MongoDB collections).

Revision ID: 0001
Revises:
Create Date: 2026-11-03

Written out explicitly (not generated from the live models) so this migration never changes
when src/cheqworld/db/tables.py evolves. tests/test_db_migrations.py checks they stay in sync.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from cheqworld.db.types import GeogPoint

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIMING = "('PRE','LIVE','POST','UNCLEAR')"
STATES = ("('candidate','preliminary','verified','updated','corrected','resolved','expired',"
          "'retracted')")
SOURCE_TYPES = ("('official_agency','recognized_org','publisher','satellite','user_report',"
                "'unverified_social')")
REPORT_TYPES = "('text','photo','voice','video','document','feed_item')"
EMPTY_ARRAY = sa.text("'{}'::text[]")
EMPTY_JSON = sa.text("'{}'::jsonb")


def ts(name, nullable=True, **kw):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable, **kw)


def arr(name):
    return sa.Column(name, ARRAY(sa.Text), nullable=False, server_default=EMPTY_ARRAY)


def flag(name, default="false"):
    return sa.Column(name, sa.Boolean, nullable=False, server_default=sa.text(default))


def source_cols():
    return [sa.Column("source_id", sa.Text, nullable=False),
            sa.Column("source_name", sa.Text, nullable=False),
            sa.Column("source_type", sa.Text, nullable=False),
            sa.Column("source_attribution", sa.Text),
            sa.Column("source_url", sa.Text),
            sa.Column("source_licence", sa.Text)]


def pk(table):
    return sa.PrimaryKeyConstraint("id", name=f"pk_{table}")


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")

    op.create_table(
        "sources",
        sa.Column("id", sa.Text, nullable=False),
        ts("last_success_at"), ts("last_error_at"), sa.Column("last_error", sa.Text),
        ts("last_mock_run_at"), ts("last_import_at"), sa.Column("last_import_file", sa.Text),
        sa.Column("last_summary", JSONB),
        ts("verified_at"), sa.Column("verified_by", sa.Text),
        sa.Column("verification_evidence", sa.Text),
        pk("sources"),
    )

    op.create_table(
        "raw_items",
        sa.Column("id", sa.Text, nullable=False),
        *source_cols(),
        sa.Column("report_type", sa.Text, nullable=False),
        sa.Column("external_id", sa.Text),
        sa.Column("original_text", sa.Text),
        sa.Column("original_url", sa.Text),
        sa.Column("submitted_location", GeogPoint()),
        sa.Column("location_accuracy_m", sa.Float),
        sa.Column("place_text", sa.Text),
        ts("received_at", nullable=False), ts("retrieved_at"), ts("published_at"),
        ts("event_time"), ts("event_time_end"), ts("effective_at"), ts("onset_at"),
        ts("expires_at"),
        sa.Column("reporter_timing_hint", sa.Text),
        sa.Column("language_hint", sa.Text),
        sa.Column("raw_payload", sa.Text),
        sa.Column("content_hash", sa.Text, nullable=False),
        flag("is_mock"),
        sa.Column("extra", JSONB, nullable=False, server_default=EMPTY_JSON),
        pk("raw_items"),
        sa.CheckConstraint(f"source_type IN {SOURCE_TYPES}", name="ck_raw_items_source_type"),
        sa.CheckConstraint(f"report_type IN {REPORT_TYPES}", name="ck_raw_items_report_type"),
        sa.CheckConstraint(f"reporter_timing_hint IS NULL OR reporter_timing_hint IN {TIMING}",
                           name="ck_raw_items_timing_hint"),
    )
    op.create_index("ix_raw_items_content_hash", "raw_items", ["content_hash"])
    op.create_index("ix_raw_items_received_at", "raw_items", ["received_at"])
    op.create_index("uq_raw_items_source_external_id", "raw_items",
                    ["source_id", "external_id", "is_mock"], unique=True,
                    postgresql_where=sa.text("external_id IS NOT NULL"))

    op.create_table(
        "media_files",
        sa.Column("id", sa.Text, nullable=False),
        sa.Column("raw_item_id", sa.Text, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("stored_path", sa.Text, nullable=False),
        sa.Column("sha256", sa.Text, nullable=False),
        sa.Column("size_bytes", sa.BigInteger, nullable=False),
        sa.Column("content_type", sa.Text),
        sa.Column("original_filename", sa.Text),
        sa.Column("extraction_status", sa.Text),
        sa.Column("extraction_method", sa.Text),
        sa.Column("extraction_text", sa.Text),
        sa.Column("extraction_confidence", sa.Float),
        sa.Column("extraction_message", sa.Text),
        pk("media_files"),
        sa.ForeignKeyConstraint(["raw_item_id"], ["raw_items.id"], ondelete="CASCADE",
                                name="fk_media_files_raw_item_id_raw_items"),
        sa.UniqueConstraint("raw_item_id", "position",
                            name="uq_media_files_raw_item_id_position"),
    )

    op.create_table(
        "incidents",
        sa.Column("id", sa.Text, nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("summary", sa.Text),
        arr("categories"),
        sa.Column("timing", sa.Text, nullable=False),
        sa.Column("location", GeogPoint()),
        sa.Column("place_name", sa.Text),
        sa.Column("state", sa.Text, nullable=False),
        sa.Column("verification_basis", sa.Text),
        flag("published"),
        sa.Column("publish_label", sa.Text),
        ts("published_at"),
        sa.Column("published_by", sa.Text),
        sa.Column("created_by", sa.Text, nullable=False),
        ts("created_at", nullable=False), ts("updated_at", nullable=False),
        flag("is_mock"),
        pk("incidents"),
        sa.CheckConstraint(f"timing IN {TIMING}", name="ck_incidents_timing"),
        sa.CheckConstraint(f"state IN {STATES}", name="ck_incidents_state"),
    )
    op.create_index("ix_incidents_location", "incidents", ["location"], postgresql_using="gist")
    op.create_index("ix_incidents_state_published", "incidents", ["state", "published"])

    op.create_table(
        "events",
        sa.Column("id", sa.Text, nullable=False),
        sa.Column("raw_item_id", sa.Text, nullable=False),
        sa.Column("report_type", sa.Text, nullable=False),
        flag("is_mock"),
        sa.Column("text_cleaned", sa.Text, nullable=False),
        sa.Column("analysis_text", sa.Text, nullable=False),
        sa.Column("script", sa.Text, nullable=False),
        sa.Column("language_code", sa.Text),
        sa.Column("language_method", sa.Text),
        sa.Column("language_confidence", sa.Text),
        sa.Column("language_note", sa.Text),
        sa.Column("location", GeogPoint()),
        sa.Column("location_accuracy_m", sa.Float),
        sa.Column("location_method", sa.Text, nullable=False),
        sa.Column("location_quality", sa.Text, nullable=False),
        sa.Column("location_place_text", sa.Text),
        sa.Column("area_description", sa.Text),
        sa.Column("timing_classification", sa.Text, nullable=False),
        sa.Column("timing_confidence", sa.Text, nullable=False),
        arr("timing_reasons"),
        sa.Column("content_hash", sa.Text, nullable=False),
        sa.Column("duplicate_of", sa.Text),
        sa.Column("duplicate_method", sa.Text),
        sa.Column("duplicate_similarity", sa.Float),
        flag("duplicate_independent", "true"),
        flag("high_impact"),
        sa.Column("review_required", sa.Boolean, nullable=False),
        arr("review_reasons"),
        sa.Column("review_priority", sa.Text, nullable=False),
        sa.Column("review_decision", sa.Text),
        sa.Column("review_decided_by", sa.Text),
        ts("review_decided_at"),
        sa.Column("incident_id", sa.Text),
        sa.Column("pipeline_version", sa.Text, nullable=False),
        sa.Column("taxonomy_version", sa.Text, nullable=False),
        sa.Column("model_versions", JSONB, nullable=False, server_default=EMPTY_JSON),
        ts("processed_at", nullable=False),
        sa.Column("extra", JSONB, nullable=False, server_default=EMPTY_JSON),
        ts("created_at", nullable=False, server_default=sa.text("now()")),
        pk("events"),
        sa.ForeignKeyConstraint(["raw_item_id"], ["raw_items.id"], ondelete="CASCADE",
                                name="fk_events_raw_item_id_raw_items"),
        sa.ForeignKeyConstraint(["duplicate_of"], ["events.id"], ondelete="SET NULL",
                                name="fk_events_duplicate_of_events"),
        sa.ForeignKeyConstraint(["incident_id"], ["incidents.id"], ondelete="SET NULL",
                                name="fk_events_incident_id_incidents"),
        sa.UniqueConstraint("raw_item_id", name="uq_events_raw_item_id"),
        sa.CheckConstraint(f"timing_classification IN {TIMING}", name="ck_events_timing"),
    )
    op.create_index("ix_events_location", "events", ["location"], postgresql_using="gist")
    op.create_index("ix_events_content_hash", "events", ["content_hash"])
    op.create_index("ix_events_timing_classification", "events", ["timing_classification"])
    op.create_index("ix_events_review_required", "events", ["review_required"])
    op.create_index("ix_events_incident_id", "events", ["incident_id"])
    op.create_index("ix_events_created_at", "events", ["created_at"])

    op.create_table(
        "event_categories",
        sa.Column("event_id", sa.Text, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("label", sa.Text, nullable=False),
        sa.Column("group_name", sa.Text),
        sa.Column("score", sa.Float, nullable=False),
        sa.Column("method", sa.Text, nullable=False),
        sa.Column("model_version", sa.Text),
        arr("matched_terms"),
        sa.PrimaryKeyConstraint("event_id", "position", name="pk_event_categories"),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE",
                                name="fk_event_categories_event_id_events"),
    )
    op.create_index("ix_event_categories_label", "event_categories", ["label"])

    op.create_table(
        "event_signals",
        sa.Column("event_id", sa.Text, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("code", sa.Text, nullable=False),
        sa.Column("severity", sa.Text, nullable=False),
        sa.Column("message", sa.Text, nullable=False),
        sa.PrimaryKeyConstraint("event_id", "position", name="pk_event_signals"),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE",
                                name="fk_event_signals_event_id_events"),
    )

    op.create_table(
        "places",
        sa.Column("id", sa.Text, nullable=False),
        sa.Column("place_key", sa.Text, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        arr("alt_names"),
        arr("names_lower"),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("location", GeogPoint(), nullable=False),
        sa.Column("district", sa.Text),
        *source_cols(),
        flag("is_mock"),
        pk("places"),
        sa.UniqueConstraint("place_key", name="uq_places_place_key"),
    )
    op.create_index("ix_places_location", "places", ["location"], postgresql_using="gist")
    op.create_index("ix_places_names_lower", "places", ["names_lower"], postgresql_using="gin")

    op.create_table(
        "event_place_candidates",
        sa.Column("event_id", sa.Text, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("place_id", sa.Text, nullable=False),
        sa.PrimaryKeyConstraint("event_id", "position", name="pk_event_place_candidates"),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE",
                                name="fk_event_place_candidates_event_id_events"),
        sa.ForeignKeyConstraint(["place_id"], ["places.id"], ondelete="CASCADE",
                                name="fk_event_place_candidates_place_id_places"),
    )

    op.create_table(
        "facilities",
        sa.Column("id", sa.Text, nullable=False),
        sa.Column("facility_key", sa.Text, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("name_hi", sa.Text),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("location", GeogPoint(), nullable=False),
        sa.Column("address", sa.Text),
        sa.Column("phone", sa.Text),
        sa.Column("website", sa.Text),
        *source_cols(),
        ts("source_retrieved_at"),
        sa.Column("osm_id", sa.Text),
        arr("verified_attributes"),
        sa.Column("notes", sa.Text),
        flag("is_mock"),
        pk("facilities"),
        sa.UniqueConstraint("facility_key", name="uq_facilities_facility_key"),
    )
    op.create_index("ix_facilities_location", "facilities", ["location"],
                    postgresql_using="gist")
    op.create_index("ix_facilities_kind", "facilities", ["kind"])

    op.create_table(
        "incident_evidence",
        sa.Column("id", sa.Text, nullable=False),
        sa.Column("incident_id", sa.Text, nullable=False),
        sa.Column("event_id", sa.Text, nullable=False),
        sa.Column("stance", sa.Text, nullable=False),
        sa.Column("independent", sa.Boolean, nullable=False),
        sa.Column("added_by", sa.Text, nullable=False),
        ts("added_at", nullable=False),
        sa.Column("note", sa.Text),
        pk("incident_evidence"),
        sa.ForeignKeyConstraint(["incident_id"], ["incidents.id"], ondelete="CASCADE",
                                name="fk_incident_evidence_incident_id_incidents"),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE",
                                name="fk_incident_evidence_event_id_events"),
        sa.UniqueConstraint("incident_id", "event_id",
                            name="uq_incident_evidence_incident_id_event_id"),
        sa.CheckConstraint("stance IN ('supports','contradicts','context')",
                           name="ck_incident_evidence_stance"),
    )

    op.create_table(
        "incident_state_changes",
        sa.Column("id", sa.Text, nullable=False),
        sa.Column("incident_id", sa.Text, nullable=False),
        sa.Column("from_state", sa.Text),
        sa.Column("to_state", sa.Text, nullable=False),
        sa.Column("actor_id", sa.Text, nullable=False),
        sa.Column("actor_role", sa.Text, nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        ts("at", nullable=False),
        pk("incident_state_changes"),
        sa.ForeignKeyConstraint(["incident_id"], ["incidents.id"], ondelete="CASCADE",
                                name="fk_incident_state_changes_incident_id_incidents"),
    )
    op.create_index("ix_incident_state_changes_incident_at", "incident_state_changes",
                    ["incident_id", "at"])

    op.create_table(
        "review_tasks",
        sa.Column("id", sa.Text, nullable=False),
        sa.Column("event_id", sa.Text, nullable=False),
        arr("reasons"),
        sa.Column("priority", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("assigned_to", sa.Text),
        sa.Column("decision", sa.Text),
        sa.Column("decision_notes", sa.Text),
        sa.Column("decided_by", sa.Text),
        ts("decided_at"),
        ts("created_at", nullable=False),
        flag("is_mock"),
        pk("review_tasks"),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE",
                                name="fk_review_tasks_event_id_events"),
        sa.CheckConstraint("status IN ('pending','in_review','needs_info','done')",
                           name="ck_review_tasks_status"),
        sa.CheckConstraint("priority IN ('high','normal','low')",
                           name="ck_review_tasks_priority"),
    )
    op.create_index("ix_review_tasks_queue", "review_tasks", ["status", "priority", "created_at"])
    op.create_index("ix_review_tasks_event_id", "review_tasks", ["event_id"])

    op.create_table(
        "evaluation_examples",
        sa.Column("id", sa.Text, nullable=False),
        sa.Column("event_id", sa.Text, nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("language", sa.Text),
        arr("suggested_categories"),
        arr("moderator_categories"),
        sa.Column("suggested_timing", sa.Text, nullable=False),
        sa.Column("moderator_timing", sa.Text, nullable=False),
        sa.Column("decision", sa.Text, nullable=False),
        sa.Column("reviewed_by", sa.Text, nullable=False),
        ts("reviewed_at", nullable=False),
        flag("is_mock"),
        pk("evaluation_examples"),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE",
                                name="fk_evaluation_examples_event_id_events"),
    )

    op.create_table(
        "audit_log",
        sa.Column("id", sa.Text, nullable=False),
        ts("at", nullable=False),
        sa.Column("actor_id", sa.Text, nullable=False),
        sa.Column("actor_role", sa.Text, nullable=False),
        sa.Column("action", sa.Text, nullable=False),
        sa.Column("target_type", sa.Text, nullable=False),
        sa.Column("target_id", sa.Text, nullable=False),
        sa.Column("details", JSONB, nullable=False, server_default=EMPTY_JSON),
        pk("audit_log"),
    )
    op.create_index("ix_audit_log_target_at", "audit_log", ["target_id", "at"])

    op.create_table(
        "jobs",
        sa.Column("id", sa.Text, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("triggered_by", sa.Text, nullable=False),
        ts("started_at", nullable=False),
        ts("finished_at"),
        sa.Column("summary", JSONB, nullable=False, server_default=EMPTY_JSON),
        sa.Column("error", sa.Text),
        pk("jobs"),
    )
    op.create_index("ix_jobs_name_started_at", "jobs", ["name", "started_at"])

    op.create_table(
        "notifications",
        sa.Column("id", sa.Text, nullable=False),
        sa.Column("incident_id", sa.Text, nullable=False),
        sa.Column("channel", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("message_title", sa.Text, nullable=False),
        sa.Column("message_body", sa.Text, nullable=False),
        ts("created_at", nullable=False),
        flag("is_mock"),
        pk("notifications"),
        sa.ForeignKeyConstraint(["incident_id"], ["incidents.id"], ondelete="CASCADE",
                                name="fk_notifications_incident_id_incidents"),
    )


def downgrade() -> None:
    for table in ("notifications", "jobs", "audit_log", "evaluation_examples", "review_tasks",
                  "incident_state_changes", "incident_evidence", "facilities",
                  "event_place_candidates", "places", "event_signals", "event_categories",
                  "events", "incidents", "media_files", "raw_items", "sources"):
        op.drop_table(table)
    # The postgis extension is left installed on purpose (it may be shared by other schemas).
