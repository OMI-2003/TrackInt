"""Relational schema (SQLAlchemy Core). Alembic migrations in `migrations/` create these tables;
`tests/test_db_migrations.py` checks that the migrations and this file stay in sync.

JSONB is used only for flexible/provider-specific data: raw_items.extra, events.extra,
events.model_versions, jobs.summary, sources.last_summary, audit_log.details, work_queue.payload.
"""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from cheqworld.db.types import GeogArea, GeogPoint

metadata = MetaData(naming_convention={
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
})

# not_true = "Not true (honest mistake)", added 30 Nov 2026: costs no reward points.
REJECT_REASONS = "('fake','abusive','not_true','outside_area','old','duplicate','other')"
TIMING = "('PRE','LIVE','POST','UNCLEAR')"
BORDER_CHECKS = "('unchecked','inside','outside','near_border')"
SEVERITIES = "('low','moderate','high','critical')"
BASIS = "('saw_myself','called_officials','official_warning','several_reports')"
STATES = ("('candidate','preliminary','verified','updated','corrected','resolved','expired',"
          "'retracted')")
SOURCE_TYPES = ("('official_agency','recognized_org','publisher','satellite','user_report',"
                "'unverified_social')")
REPORT_TYPES = "('text','photo','voice','video','document','feed_item')"


def ts(name: str, nullable: bool = True, **kw) -> Column:
    return Column(name, DateTime(timezone=True), nullable=nullable, **kw)


def text_array(name: str) -> Column:
    return Column(name, ARRAY(Text), nullable=False, server_default=text("'{}'::text[]"))


def source_columns(prefix: str = "source") -> list[Column]:
    return [
        Column(f"{prefix}_id", Text, nullable=False),
        Column(f"{prefix}_name", Text, nullable=False),
        Column(f"{prefix}_type", Text, nullable=False),
        Column(f"{prefix}_attribution", Text),
        Column(f"{prefix}_url", Text),
        Column(f"{prefix}_licence", Text),
    ]


# ---------------------------------------------------------------- sources (runtime state)
sources = Table(
    "sources", metadata,
    Column("id", Text, primary_key=True),
    ts("last_success_at"),
    ts("last_error_at"),
    Column("last_error", Text),
    ts("last_mock_run_at"),
    ts("last_import_at"),
    Column("last_import_file", Text),
    Column("last_summary", JSONB),
    ts("verified_at"),
    Column("verified_by", Text),
    Column("verification_evidence", Text),
)

# ---------------------------------------------------------------- raw items (originals)
raw_items = Table(
    "raw_items", metadata,
    Column("id", Text, primary_key=True),
    *source_columns(),
    Column("report_type", Text, nullable=False),
    Column("external_id", Text),
    Column("original_text", Text),
    Column("original_url", Text),
    Column("submitted_location", GeogPoint()),
    Column("location_accuracy_m", Float),
    Column("place_text", Text),
    ts("received_at", nullable=False),
    ts("retrieved_at"),
    ts("published_at"),
    ts("event_time"),
    ts("event_time_end"),
    ts("effective_at"),
    ts("onset_at"),
    ts("expires_at"),
    Column("reporter_timing_hint", Text),
    Column("language_hint", Text),
    Column("raw_payload", Text),
    Column("content_hash", Text, nullable=False),
    Column("is_mock", Boolean, nullable=False, server_default=text("false")),
    Column("extra", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    CheckConstraint(f"source_type IN {SOURCE_TYPES}", name="source_type"),
    CheckConstraint(f"report_type IN {REPORT_TYPES}", name="report_type"),
    CheckConstraint(f"reporter_timing_hint IS NULL OR reporter_timing_hint IN {TIMING}",
                    name="timing_hint"),
)
Index("ix_raw_items_content_hash", raw_items.c.content_hash)
Index("ix_raw_items_received_at", raw_items.c.received_at)
Index("uq_raw_items_source_external_id", raw_items.c.source_id, raw_items.c.external_id,
      raw_items.c.is_mock, unique=True, postgresql_where=raw_items.c.external_id.isnot(None))

media_files = Table(
    "media_files", metadata,
    Column("id", Text, primary_key=True),
    Column("raw_item_id", Text, ForeignKey("raw_items.id", ondelete="CASCADE"), nullable=False),
    Column("position", Integer, nullable=False),
    Column("kind", Text, nullable=False),
    Column("stored_path", Text, nullable=False),
    Column("sha256", Text, nullable=False),
    Column("size_bytes", BigInteger, nullable=False),
    Column("content_type", Text),
    Column("original_filename", Text),
    Column("extraction_status", Text),
    Column("extraction_method", Text),
    Column("extraction_text", Text),
    Column("extraction_confidence", Float),
    Column("extraction_message", Text),
    UniqueConstraint("raw_item_id", "position"),
)

# ---------------------------------------------------------------- incidents
incidents = Table(
    "incidents", metadata,
    Column("id", Text, primary_key=True),
    Column("title", Text, nullable=False),
    Column("summary", Text),
    text_array("categories"),
    Column("timing", Text, nullable=False),
    Column("location", GeogPoint()),
    Column("place_name", Text),
    Column("state", Text, nullable=False),
    Column("verification_basis", Text),
    Column("published", Boolean, nullable=False, server_default=text("false")),
    Column("publish_label", Text),
    ts("published_at"),
    Column("published_by", Text),
    Column("created_by", Text, nullable=False),
    ts("created_at", nullable=False),
    ts("updated_at", nullable=False),
    Column("is_mock", Boolean, nullable=False, server_default=text("false")),
    # Part A (19 Nov 2026): severity (rules suggest, moderator confirms) and the quick reason
    # chip of the human check (only the chip is public; verification_basis stays private).
    Column("severity", Text),
    Column("severity_source", Text),
    Column("verification_basis_code", Text),
    CheckConstraint(f"timing IN {TIMING}", name="timing"),
    CheckConstraint(f"state IN {STATES}", name="state"),
    CheckConstraint(f"severity IS NULL OR severity IN {SEVERITIES}", name="severity"),
    CheckConstraint("severity_source IS NULL OR severity_source IN ('suggested','confirmed')",
                    name="severity_source"),
    CheckConstraint(f"verification_basis_code IS NULL OR verification_basis_code IN {BASIS}",
                    name="verification_basis_code"),
)

incident_updates = Table(
    "incident_updates", metadata,
    Column("id", Text, primary_key=True),
    Column("incident_id", Text, ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False),
    Column("text", Text, nullable=False),
    Column("text_hi", Text),
    Column("created_by", Text, nullable=False),
    ts("created_at", nullable=False),
    Column("is_mock", Boolean, nullable=False, server_default=text("false")),
)
Index("ix_incidents_location", incidents.c.location, postgresql_using="gist")
Index("ix_incidents_state_published", incidents.c.state, incidents.c.published)

# ---------------------------------------------------------------- events (normalised)
events = Table(
    "events", metadata,
    Column("id", Text, primary_key=True),
    Column("raw_item_id", Text, ForeignKey("raw_items.id", ondelete="CASCADE"), nullable=False,
           unique=True),
    Column("report_type", Text, nullable=False),
    Column("is_mock", Boolean, nullable=False, server_default=text("false")),
    Column("text_cleaned", Text, nullable=False),
    Column("analysis_text", Text, nullable=False),
    Column("script", Text, nullable=False),
    Column("language_code", Text),
    Column("language_method", Text),
    Column("language_confidence", Text),
    Column("language_note", Text),
    Column("location", GeogPoint()),
    Column("location_accuracy_m", Float),
    Column("location_method", Text, nullable=False),
    Column("location_quality", Text, nullable=False),
    Column("location_place_text", Text),
    Column("area_description", Text),
    Column("location_district", Text),
    Column("location_border_check", Text, nullable=False, server_default=text("'unchecked'")),
    Column("timing_classification", Text, nullable=False),
    Column("timing_confidence", Text, nullable=False),
    text_array("timing_reasons"),
    Column("content_hash", Text, nullable=False),
    Column("duplicate_of", Text, ForeignKey("events.id", ondelete="SET NULL")),
    Column("duplicate_method", Text),
    Column("duplicate_similarity", Float),
    Column("duplicate_independent", Boolean, nullable=False, server_default=text("true")),
    Column("high_impact", Boolean, nullable=False, server_default=text("false")),
    Column("review_required", Boolean, nullable=False),
    text_array("review_reasons"),
    Column("review_priority", Text, nullable=False),
    Column("review_decision", Text),
    Column("review_decided_by", Text),
    ts("review_decided_at"),
    # Why a moderator rejected it (20 Nov 2026); only fake/abusive count toward sender history.
    Column("reject_reason", Text),
    Column("incident_id", Text, ForeignKey("incidents.id", ondelete="SET NULL")),
    Column("pipeline_version", Text, nullable=False),
    Column("taxonomy_version", Text, nullable=False),
    Column("model_versions", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    ts("processed_at", nullable=False),
    Column("extra", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    ts("created_at", nullable=False, server_default=text("now()")),
    CheckConstraint(f"timing_classification IN {TIMING}", name="timing"),
    CheckConstraint(f"location_border_check IN {BORDER_CHECKS}", name="border_check"),
    CheckConstraint(f"reject_reason IS NULL OR reject_reason IN {REJECT_REASONS}",
                    name="reject_reason"),
)
Index("ix_events_location", events.c.location, postgresql_using="gist")
Index("ix_events_content_hash", events.c.content_hash)
Index("ix_events_timing_classification", events.c.timing_classification)
Index("ix_events_review_required", events.c.review_required)
Index("ix_events_incident_id", events.c.incident_id)
Index("ix_events_created_at", events.c.created_at)

event_categories = Table(
    "event_categories", metadata,
    Column("event_id", Text, ForeignKey("events.id", ondelete="CASCADE"), nullable=False),
    Column("position", Integer, nullable=False),
    Column("label", Text, nullable=False),
    Column("group_name", Text),
    Column("score", Float, nullable=False),
    Column("method", Text, nullable=False),
    Column("model_version", Text),
    text_array("matched_terms"),
    PrimaryKeyConstraint("event_id", "position"),
)
Index("ix_event_categories_label", event_categories.c.label)

event_signals = Table(
    "event_signals", metadata,
    Column("event_id", Text, ForeignKey("events.id", ondelete="CASCADE"), nullable=False),
    Column("position", Integer, nullable=False),
    Column("code", Text, nullable=False),
    Column("severity", Text, nullable=False),
    Column("message", Text, nullable=False),
    PrimaryKeyConstraint("event_id", "position"),
)

# ---------------------------------------------------------------- gazetteer and facilities
places = Table(
    "places", metadata,
    Column("id", Text, primary_key=True),
    Column("place_key", Text, nullable=False, unique=True),  # "osm:<id>" or "mock:<name>"
    Column("name", Text, nullable=False),
    text_array("alt_names"),
    text_array("names_lower"),
    Column("kind", Text, nullable=False),
    Column("location", GeogPoint(), nullable=False),
    Column("district", Text),
    *source_columns(),
    Column("is_mock", Boolean, nullable=False, server_default=text("false")),
    # 16 Dec 2026: landmarks and towns outside Uttarakhand, for place search only (never used to
    # place a report or to name an alert).
    Column("search_only", Boolean, nullable=False, server_default=text("false")),
)
Index("ix_places_location", places.c.location, postgresql_using="gist")
Index("ix_places_names_lower", places.c.names_lower, postgresql_using="gin")

event_place_candidates = Table(
    "event_place_candidates", metadata,
    Column("event_id", Text, ForeignKey("events.id", ondelete="CASCADE"), nullable=False),
    Column("position", Integer, nullable=False),
    Column("place_id", Text, ForeignKey("places.id", ondelete="CASCADE"), nullable=False),
    PrimaryKeyConstraint("event_id", "position"),
)

facilities = Table(
    "facilities", metadata,
    Column("id", Text, primary_key=True),
    Column("facility_key", Text, nullable=False, unique=True),  # "osm:<id>" or "mock:<name>"
    Column("name", Text, nullable=False),
    Column("name_hi", Text),
    Column("kind", Text, nullable=False),
    Column("location", GeogPoint(), nullable=False),
    Column("address", Text),
    Column("phone", Text),
    Column("website", Text),
    *source_columns(),
    ts("source_retrieved_at"),
    Column("osm_id", Text),
    text_array("verified_attributes"),
    Column("notes", Text),
    Column("is_mock", Boolean, nullable=False, server_default=text("false")),
)
Index("ix_facilities_location", facilities.c.location, postgresql_using="gist")
Index("ix_facilities_kind", facilities.c.kind)

# ---------------------------------------------------------------- incident children
incident_evidence = Table(
    "incident_evidence", metadata,
    Column("id", Text, primary_key=True),
    Column("incident_id", Text, ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False),
    Column("event_id", Text, ForeignKey("events.id", ondelete="CASCADE"), nullable=False),
    Column("stance", Text, nullable=False),
    Column("independent", Boolean, nullable=False),
    Column("added_by", Text, nullable=False),
    ts("added_at", nullable=False),
    Column("note", Text),
    UniqueConstraint("incident_id", "event_id"),
    CheckConstraint("stance IN ('supports','contradicts','context')", name="stance"),
)

incident_state_changes = Table(
    "incident_state_changes", metadata,
    Column("id", Text, primary_key=True),
    Column("incident_id", Text, ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False),
    Column("from_state", Text),
    Column("to_state", Text, nullable=False),
    Column("actor_id", Text, nullable=False),
    Column("actor_role", Text, nullable=False),
    Column("reason", Text, nullable=False),
    ts("at", nullable=False),
)
Index("ix_incident_state_changes_incident_at", incident_state_changes.c.incident_id,
      incident_state_changes.c.at)

# ---------------------------------------------------------------- review and evaluation
review_tasks = Table(
    "review_tasks", metadata,
    Column("id", Text, primary_key=True),
    Column("event_id", Text, ForeignKey("events.id", ondelete="CASCADE"), nullable=False),
    text_array("reasons"),
    Column("priority", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("assigned_to", Text),
    Column("decision", Text),
    Column("decision_notes", Text),
    Column("decided_by", Text),
    ts("decided_at"),
    ts("created_at", nullable=False),
    Column("is_mock", Boolean, nullable=False, server_default=text("false")),
    CheckConstraint("status IN ('pending','in_review','needs_info','done')", name="status"),
    CheckConstraint("priority IN ('urgent','high','normal','low')", name="priority"),
)
Index("ix_review_tasks_queue", review_tasks.c.status, review_tasks.c.priority,
      review_tasks.c.created_at)
Index("ix_review_tasks_event_id", review_tasks.c.event_id)

evaluation_examples = Table(
    "evaluation_examples", metadata,
    Column("id", Text, primary_key=True),
    Column("event_id", Text, ForeignKey("events.id", ondelete="CASCADE"), nullable=False),
    Column("text", Text, nullable=False),
    Column("language", Text),
    text_array("suggested_categories"),
    text_array("moderator_categories"),
    Column("suggested_timing", Text, nullable=False),
    Column("moderator_timing", Text, nullable=False),
    Column("decision", Text, nullable=False),
    Column("reviewed_by", Text, nullable=False),
    ts("reviewed_at", nullable=False),
    Column("is_mock", Boolean, nullable=False, server_default=text("false")),
)

# ---------------------------------------------------------------- audit, jobs, notifications
audit_log = Table(
    "audit_log", metadata,
    Column("id", Text, primary_key=True),
    ts("at", nullable=False),
    Column("actor_id", Text, nullable=False),
    Column("actor_role", Text, nullable=False),
    Column("action", Text, nullable=False),
    Column("target_type", Text, nullable=False),
    Column("target_id", Text, nullable=False),
    Column("details", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
)
Index("ix_audit_log_target_at", audit_log.c.target_id, audit_log.c.at)

jobs = Table(
    "jobs", metadata,
    Column("id", Text, primary_key=True),
    Column("name", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("triggered_by", Text, nullable=False),
    ts("started_at", nullable=False),
    ts("finished_at"),
    Column("summary", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("error", Text),
)
Index("ix_jobs_name_started_at", jobs.c.name, jobs.c.started_at)

# Fast UNVERIFIED alerts (approved 17 Nov 2026): an early heads-up from community reports,
# always resolved later by a moderator decision (confirmed / cancelled).
fast_alerts = Table(
    "fast_alerts", metadata,
    Column("id", Text, primary_key=True),
    Column("hazard", Text, nullable=False),
    Column("trigger_rule", Text, nullable=False),
    Column("district", Text),
    Column("location", GeogPoint(), nullable=False),
    Column("place_name", Text),
    Column("radius_m", Float, nullable=False),
    Column("status", Text, nullable=False),
    Column("report_count", Integer, nullable=False, server_default=text("1")),
    Column("trigger_sender", Text, nullable=False),
    Column("incident_id", Text, ForeignKey("incidents.id", ondelete="SET NULL")),
    ts("created_at", nullable=False),
    ts("resolved_at"),
    Column("resolved_by", Text),
    Column("is_mock", Boolean, nullable=False, server_default=text("false")),
    # Part A (19 Nov 2026): every usable report forms or joins a group ("unverified group").
    Column("severity", Text),
    Column("topic", Text),
    Column("public_text", Text),
    Column("text_hidden", Boolean, nullable=False, server_default=text("false")),
    Column("pushed", Boolean, nullable=False, server_default=text("true")),
    # Categories (Omar 1 Dec 2026, migration 0013): the group's list (NULL = [hazard]), whether
    # a moderator set it (then nothing automatic changes it), the hazard named in the push.
    Column("categories", ARRAY(Text)),
    Column("categories_by_moderator", Boolean, nullable=False, server_default=text("false")),
    Column("pushed_hazard", Text),
    ts("last_report_at"),
    CheckConstraint("trigger_rule IN ('single_report','two_reports','display_only')",
                    name="trigger_rule"),
    CheckConstraint("status IN ('active','confirmed','cancelled','expired')", name="status"),
    CheckConstraint("severity IS NULL OR severity IN ('low','moderate','high','critical')",
                    name="severity"),
)
Index("ix_fast_alerts_status_created_at", fast_alerts.c.status, fast_alerts.c.created_at)

fast_alert_events = Table(
    "fast_alert_events", metadata,
    Column("fast_alert_id", Text, ForeignKey("fast_alerts.id", ondelete="CASCADE"),
           primary_key=True),
    Column("event_id", Text, ForeignKey("events.id", ondelete="CASCADE"), primary_key=True),
    Column("sender_key", Text, nullable=False),   # who sent it: "reported by N people"
    ts("added_at", nullable=False),
    UniqueConstraint("event_id", name="uq_fast_alert_events_event_id"),
)

notifications = Table(
    "notifications", metadata,
    Column("id", Text, primary_key=True),
    Column("incident_id", Text, ForeignKey("incidents.id", ondelete="CASCADE")),
    Column("fast_alert_id", Text, ForeignKey("fast_alerts.id", ondelete="CASCADE")),
    Column("kind", Text, nullable=False, server_default=text("'incident'")),
    Column("channel", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("message_title", Text, nullable=False),
    Column("message_body", Text, nullable=False),
    ts("created_at", nullable=False),
    Column("is_mock", Boolean, nullable=False, server_default=text("false")),
    # One target, except TEST messages (cheqworld push-test), which have none.
    CheckConstraint("(kind = 'test' AND incident_id IS NULL AND fast_alert_id IS NULL) OR "
                    "((incident_id IS NULL) <> (fast_alert_id IS NULL))", name="one_target"),
)

# Devices signed up for push (step 9C). No name, no location: the Firebase token is the address
# and the proof of ownership; districts decide what the device receives.
push_subscriptions = Table(
    "push_subscriptions", metadata,
    Column("id", Text, primary_key=True),
    Column("token", Text, nullable=False, unique=True),
    Column("platform", Text, nullable=False),
    text_array("districts"),
    Column("language", Text, nullable=False, server_default=text("'both'")),
    Column("sender_hash", Text),
    ts("created_at", nullable=False),
    ts("last_seen_at", nullable=False),
    Column("failure_count", Integer, nullable=False, server_default=text("0")),
    ts("disabled_at"),
    Column("disabled_reason", Text),
    CheckConstraint("platform IN ('web','android','ios')", name="platform"),
    CheckConstraint("language IN ('en','hi','both')", name="language"),
)
Index("ix_push_subscriptions_districts", push_subscriptions.c.districts,
      postgresql_using="gin")

push_deliveries = Table(
    "push_deliveries", metadata,
    Column("notification_id", Text, ForeignKey("notifications.id", ondelete="CASCADE"),
           primary_key=True),
    Column("subscription_id", Text, ForeignKey("push_subscriptions.id", ondelete="CASCADE"),
           primary_key=True),
    Column("status", Text, nullable=False),
    Column("error", Text),
    ts("attempted_at", nullable=False),
    CheckConstraint("status IN ('sent','failed','gone')", name="status"),
)

# ---------------------------------------------------------------- background work queue
# Work for the background worker (claimed with SELECT ... FOR UPDATE SKIP LOCKED).
# queued -> running -> succeeded. On an error the job returns to queued with a later run_after,
# until max_attempts is reached (dead). failed = an error that retrying cannot fix.
# Not the same as `jobs`, which is the run log of connector executions.
WORK_STATUSES = "('queued','running','succeeded','failed','dead')"

work_queue = Table(
    "work_queue", metadata,
    Column("id", Text, primary_key=True),
    Column("kind", Text, nullable=False),
    Column("raw_item_id", Text, ForeignKey("raw_items.id", ondelete="CASCADE")),
    Column("payload", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("status", Text, nullable=False, server_default=text("'queued'")),
    Column("attempts", Integer, nullable=False, server_default=text("0")),
    Column("max_attempts", Integer, nullable=False, server_default=text("5")),
    ts("run_after", nullable=False, server_default=text("now()")),
    Column("locked_by", Text),
    ts("locked_at"),
    Column("last_error", Text),
    ts("created_at", nullable=False, server_default=text("now()")),
    ts("updated_at", nullable=False, server_default=text("now()")),
    ts("finished_at"),
    CheckConstraint(f"status IN {WORK_STATUSES}", name="status"),
    CheckConstraint("attempts >= 0 AND max_attempts >= 1", name="attempts"),
)
Index("ix_work_queue_ready", work_queue.c.run_after,
      postgresql_where=work_queue.c.status == "queued")
Index("uq_work_queue_kind_raw_item_id", work_queue.c.kind, work_queue.c.raw_item_id,
      unique=True, postgresql_where=work_queue.c.raw_item_id.isnot(None))

# ---------------------------------------------------------------- official CAP warning chains
# One row per CAP message (official warnings such as SACHET). Alert -> Update(s) -> Cancel form a
# chain (thread_key = sender,identifier of its first message). Only a message that is neither
# superseded nor withdrawn, and is not itself a Cancel, may ever be displayed (ingestion/cap.py).
CAP_MSG_TYPES = "('Alert','Update','Cancel','Ack','Error')"

cap_messages = Table(
    "cap_messages", metadata,
    Column("raw_item_id", Text, ForeignKey("raw_items.id", ondelete="CASCADE"),
           primary_key=True),
    Column("sender", Text, nullable=False),
    Column("identifier", Text, nullable=False),
    ts("sent_at"),
    Column("msg_type", Text, nullable=False),
    Column("thread_key", Text, nullable=False),
    Column("superseded_by", Text, ForeignKey("raw_items.id", ondelete="SET NULL")),
    Column("withdrawn", Boolean, nullable=False, server_default=text("false")),
    Column("area", GeogArea()),
    ts("created_at", nullable=False, server_default=text("now()")),
    UniqueConstraint("sender", "identifier"),
    CheckConstraint(f"msg_type IN {CAP_MSG_TYPES}", name="msg_type"),
)
Index("ix_cap_messages_thread_key", cap_messages.c.thread_key)
Index("ix_cap_messages_area", cap_messages.c.area, postgresql_using="gist")

cap_references = Table(
    "cap_references", metadata,
    Column("raw_item_id", Text, ForeignKey("cap_messages.raw_item_id", ondelete="CASCADE"),
           nullable=False),
    Column("position", Integer, nullable=False),
    Column("ref_sender", Text, nullable=False),
    Column("ref_identifier", Text, nullable=False),
    ts("ref_sent_at"),
    PrimaryKeyConstraint("raw_item_id", "position"),
)
Index("ix_cap_references_target", cap_references.c.ref_sender, cap_references.c.ref_identifier)

# ---------------------------------------------------------------- provider HTTP caching
# ETag per provider URL, sent back as If-None-Match (required by the SACHET integration guide).
# Saved only after a fetch has been fully stored, so a 304 never hides unstored items.
http_cache = Table(
    "http_cache", metadata,
    Column("url", Text, primary_key=True),
    Column("etag", Text),
    Column("last_status", Integer),
    ts("checked_at", nullable=False, server_default=text("now()")),
)

# ---------------------------------------------------------------- safe intake
# Who sent which community report, only as a keyed hash of the sender's IP (intake.py). Kept
# apart from raw_items so originals stay unmodified; rows are deleted after
# SENDER_HASH_RETENTION_DAYS by the worker.
report_senders = Table(
    "report_senders", metadata,
    Column("raw_item_id", Text, ForeignKey("raw_items.id", ondelete="CASCADE"),
           primary_key=True),
    Column("sender_hash", Text, nullable=False),
    ts("received_at", nullable=False),
)
Index("ix_report_senders_sender_hash_received_at", report_senders.c.sender_hash,
      report_senders.c.received_at)

# Reporter rewards (Omar 30 Nov 2026): a profile without login. Only a keyed hash of the random
# reporter ID the app sends (X-Reporter-Id) is stored, long-term; account_id is for a later
# login. Points are worked out from the moderator's decisions (review/rewards.py).
reporters = Table(
    "reporters", metadata,
    Column("reporter_hash", Text, primary_key=True),
    ts("first_seen_at", nullable=False),
    ts("last_seen_at", nullable=False),
    Column("account_id", Text),
)

report_reporters = Table(
    "report_reporters", metadata,
    Column("raw_item_id", Text, ForeignKey("raw_items.id", ondelete="CASCADE"),
           primary_key=True),
    Column("reporter_hash", Text, ForeignKey("reporters.reporter_hash", ondelete="CASCADE"),
           nullable=False),
    ts("received_at", nullable=False),
)
Index("ix_report_reporters_reporter_hash_received_at", report_reporters.c.reporter_hash,
      report_reporters.c.received_at)

blocked_senders = Table(
    "blocked_senders", metadata,
    Column("sender_hash", Text, primary_key=True),
    ts("blocked_until", nullable=False),
    Column("reason", Text),
    Column("blocked_by", Text, nullable=False),
    Column("from_report_id", Text),
    ts("created_at", nullable=False, server_default=text("now()")),
)

# ---------------------------------------------------------------- staff accounts
# Moderators and admins. Passwords only as scrypt hashes (staff.py), session tokens only as
# SHA-256 hashes. Accounts are disabled, never deleted, so audit entries keep their meaning.
staff_users = Table(
    "staff_users", metadata,
    Column("id", Text, primary_key=True),
    Column("username", Text, nullable=False, unique=True),
    Column("display_name", Text, nullable=False),
    Column("role", Text, nullable=False),
    Column("password_hash", Text, nullable=False),
    Column("is_active", Boolean, nullable=False, server_default=text("true")),
    Column("failed_logins", Integer, nullable=False, server_default=text("0")),
    ts("locked_until"),
    ts("last_login_at"),
    ts("password_changed_at", nullable=False, server_default=text("now()")),
    ts("created_at", nullable=False, server_default=text("now()")),
    CheckConstraint("role IN ('moderator','admin')", name="role"),
)

staff_sessions = Table(
    "staff_sessions", metadata,
    Column("id", Text, primary_key=True),
    Column("user_id", Text, ForeignKey("staff_users.id", ondelete="CASCADE"), nullable=False,
           index=True),
    Column("token_hash", Text, nullable=False, unique=True),
    ts("created_at", nullable=False, server_default=text("now()")),
    ts("expires_at", nullable=False),
    ts("revoked_at"),
)

# ---------------------------------------------------------------- state / district boundaries
# OpenStreetMap administrative boundaries: admin_level 4 = state, 5 = district. Approximate
# (not Survey of India); used to tell inside / outside / near the Uttarakhand border.
admin_boundaries = Table(
    "admin_boundaries", metadata,
    Column("id", Text, primary_key=True),  # e.g. "osm:relation:9987086"
    Column("admin_level", Integer, nullable=False),
    Column("name", Text, nullable=False),
    Column("name_hi", Text),
    Column("iso_code", Text),    # states only, e.g. "IN-UK"
    Column("state_name", Text),  # districts only: the state that contains it
    Column("area", GeogArea(), nullable=False),
    Column("attribution", Text, nullable=False),
    Column("licence", Text, nullable=False),
    ts("data_as_of"),
    ts("imported_at", nullable=False, server_default=text("now()")),
    CheckConstraint("admin_level IN (4, 5)", name="admin_level"),
)
Index("ix_admin_boundaries_area", admin_boundaries.c.area, postgresql_using="gist")
Index("ix_admin_boundaries_iso_code", admin_boundaries.c.iso_code)

# ---------------------------------------------------------------- forecast facts (11 Dec 2026)
# Numbers from forecast / model sources (Open-Meteo, GloFAS) for config/conditions.yaml places.
# One row in fact_runs per fetch keeps the provider's raw answer (payload), so every advisory can
# be re-derived; runs older than 30 days are deleted with their facts (worker housekeeping).
fact_runs = Table(
    "fact_runs", metadata,
    Column("id", Text, primary_key=True),
    Column("source_id", Text, nullable=False),
    ts("fetched_at", nullable=False),
    Column("is_mock", Boolean, nullable=False, server_default=text("false")),
    Column("payload", JSONB, nullable=False),
    Column("fact_count", Integer, nullable=False, server_default=text("0")),
)
Index("ix_fact_runs_source_latest", fact_runs.c.source_id, fact_runs.c.is_mock,
      fact_runs.c.fetched_at)

facts = Table(
    "facts", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("run_id", Text, ForeignKey("fact_runs.id", ondelete="CASCADE"), nullable=False,
           index=True),
    Column("source_id", Text, nullable=False),
    Column("kind", Text, nullable=False),
    Column("place_key", Text, nullable=False),
    Column("value", Float, nullable=False),
    Column("unit", Text, nullable=False),
    ts("window_start", nullable=False),
    ts("window_end", nullable=False),
    Column("extra", JSONB),
    Column("is_mock", Boolean, nullable=False, server_default=text("false")),
)
