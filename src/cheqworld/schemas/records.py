"""Stored records: raw items, normalised events, incidents, review tasks, audit, facilities."""

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from cheqworld.core.enums import (
    EventTiming,
    JobStatus,
    LifecycleState,
    ReportType,
    ReviewDecision,
    ReviewStatus,
)
from cheqworld.core.timeutil import utcnow
from cheqworld.schemas.common import Doc, GeoPoint, Model, Signal, SourceRef, Timestamps


class ExtractionResult(Model):
    status: Literal["ok", "low_confidence", "not_configured", "unsupported", "failed"]
    method: str | None = None
    text: str | None = None
    confidence: float | None = None
    message: str | None = None


class MediaRef(Model):
    kind: ReportType
    stored_path: str  # relative to the media store root (Local-Tools/media-store)
    sha256: str
    size_bytes: int
    content_type: str | None = None
    original_filename: str | None = None
    extraction: ExtractionResult | None = None


class RawItem(Doc):
    """Original content exactly as received. Never modified after insert."""

    source: SourceRef
    report_type: ReportType
    external_id: str | None = None  # provider id (CAP identifier, URL, ...)
    original_text: str | None = None
    original_url: str | None = None
    media: list[MediaRef] = Field(default_factory=list)
    submitted_location: GeoPoint | None = None
    location_accuracy_m: float | None = None
    place_text: str | None = None
    timestamps: Timestamps
    reporter_timing_hint: EventTiming | None = None
    language_hint: str | None = None
    raw_payload: str | None = None
    content_hash: str
    is_mock: bool = False
    extra: dict[str, Any] = Field(default_factory=dict)


class EventText(Model):
    original: str | None
    cleaned: str
    analysis_text: str  # cleaned text + any extracted (OCR/STT/doc) text
    script: str
    language: dict[str, Any]


class PlaceCandidate(Model):
    place_id: str
    name: str
    point: GeoPoint
    district: str | None = None


class LocationInfo(Model):
    point: GeoPoint | None = None
    accuracy_m: float | None = None
    method: Literal["submitted_gps", "feed", "feed_area", "gazetteer", "moderator", "none"] = "none"
    # "area": an official warning for named districts / the whole state (no single point).
    quality: Literal["good", "approximate", "area", "ambiguous", "missing",
                     "outside_coverage"] = "missing"
    place_text: str | None = None
    area_description: str | None = None
    candidates: list[PlaceCandidate] = Field(default_factory=list)
    # From the OSM boundaries (geo/boundaries.py): the district that contains the point, and
    # where the point is relative to the Uttarakhand border ("unchecked" = no boundaries loaded).
    district: str | None = None
    border_check: Literal["unchecked", "inside", "outside", "near_border"] = "unchecked"


class TimingResult(Model):
    classification: EventTiming
    confidence: Literal["high", "medium", "low"]
    reasons: list[str]


class CategorySuggestion(Model):
    label: str
    group: str | None = None
    score: float
    # source_code: the source's own hazard code (IMD warnings, 14 Dec 2026), never guessed;
    # picture_model: recognised in the photo / video by the picture model (15 Dec 2026)
    method: Literal["keyword_rules", "model", "source_code", "picture_model"] = "keyword_rules"
    model_version: str | None = None
    matched_terms: list[str] = Field(default_factory=list)


class DuplicateInfo(Model):
    duplicate_of: str | None = None
    method: Literal["exact_hash", "near_text", "nearby_detection", "same_quake",
                    "semantic_model"] | None = None
    similarity: float | None = None
    independent: bool = True  # duplicates/copies never count as independent corroboration


class QualityAssessment(Model):
    signals: list[Signal] = Field(default_factory=list)
    high_impact: bool = False


class ReviewState(Model):
    required: bool
    reasons: list[str] = Field(default_factory=list)
    priority: Literal["urgent", "high", "normal", "low"] = "normal"
    task_id: str | None = None
    decision: ReviewDecision | None = None
    decided_by: str | None = None
    decided_at: datetime | None = None


class ProcessingInfo(Model):
    pipeline_version: str
    taxonomy_version: str
    model_versions: dict[str, str] = Field(default_factory=dict)
    processed_at: datetime


class Event(Doc):
    """Normalised event produced from one RawItem by the ingestion pipeline."""

    raw_item_id: str
    source: SourceRef
    report_type: ReportType
    external_id: str | None = None
    original_url: str | None = None
    is_mock: bool = False
    text: EventText
    timestamps: Timestamps
    location: LocationInfo
    timing: TimingResult
    categories: list[CategorySuggestion] = Field(default_factory=list)
    content_hash: str
    duplicate: DuplicateInfo = Field(default_factory=DuplicateInfo)
    quality: QualityAssessment = Field(default_factory=QualityAssessment)
    review: ReviewState
    media: list[MediaRef] = Field(default_factory=list)
    incident_id: str | None = None
    processing: ProcessingInfo
    extra: dict[str, Any] = Field(default_factory=dict)


class EvidenceLink(Model):
    event_id: str
    stance: Literal["supports", "contradicts", "context"] = "supports"
    independent: bool = True
    added_by: str
    added_at: datetime
    note: str | None = None


class StateChange(Model):
    from_state: LifecycleState | None
    to_state: LifecycleState
    actor_id: str
    actor_role: str
    reason: str
    at: datetime


class Incident(Doc):
    """A moderator-managed incident. Claims (events) and evidence links are kept separately."""

    title: str
    summary: str | None = None
    categories: list[str] = Field(default_factory=list)
    timing: EventTiming
    location: GeoPoint | None = None
    place_name: str | None = None
    state: LifecycleState = LifecycleState.CANDIDATE
    evidence: list[EvidenceLink] = Field(default_factory=list)
    history: list[StateChange] = Field(default_factory=list)
    verification_basis: str | None = None
    # Part A (19 Nov 2026): severity (rules suggest, moderator confirms); public basis chip.
    severity: Literal["low", "moderate", "high", "critical"] | None = None
    severity_source: Literal["suggested", "confirmed"] | None = None
    verification_basis_code: str | None = None
    published: bool = False
    publish_label: str | None = None
    published_at: datetime | None = None
    published_by: str | None = None
    created_by: str
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    is_mock: bool = False


class ReviewTask(Doc):
    event_id: str
    reasons: list[str]
    priority: Literal["urgent", "high", "normal", "low"] = "normal"
    status: ReviewStatus = ReviewStatus.PENDING
    assigned_to: str | None = None
    decision: ReviewDecision | None = None
    decision_notes: str | None = None
    decided_by: str | None = None
    decided_at: datetime | None = None
    created_at: datetime = Field(default_factory=utcnow)
    is_mock: bool = False


class EvaluationExample(Doc):
    """Moderator-reviewed outcome kept as an EVALUATION example only (never used for training)."""

    event_id: str
    text: str
    language: str | None
    suggested_categories: list[str]
    moderator_categories: list[str]
    suggested_timing: EventTiming
    moderator_timing: EventTiming
    decision: ReviewDecision
    reviewed_by: str
    reviewed_at: datetime
    is_mock: bool = False


class AuditEntry(Doc):
    at: datetime = Field(default_factory=utcnow)
    actor_id: str
    actor_role: str
    action: str
    target_type: str
    target_id: str
    details: dict[str, Any] = Field(default_factory=dict)


class Facility(Doc):
    facility_key: str  # stable upsert key: "osm:<id>" or "mock:<name>"
    name: str
    name_hi: str | None = None
    kind: str  # hospital, clinic, police, fire_station, shelter, pharmacy, ...
    location: GeoPoint
    address: str | None = None
    phone: str | None = None
    website: str | None = None
    source: SourceRef
    source_retrieved_at: datetime | None = None
    osm_id: str | None = None
    verified_attributes: list[str] = Field(default_factory=list)
    notes: str | None = None
    is_mock: bool = False


class Place(Doc):
    """Gazetteer entry used for rule-based place-name resolution."""

    place_key: str  # stable upsert key: "osm:<id>" or "mock:<name>"
    name: str
    alt_names: list[str] = Field(default_factory=list)
    names_lower: list[str] = Field(default_factory=list)
    kind: str  # city, town, village, hamlet, locality; landmarks: temple, lake, peak...
    location: GeoPoint
    district: str | None = None
    source: SourceRef
    is_mock: bool = False
    # Place search only (16 Dec 2026): landmarks and towns outside Uttarakhand. Never used to
    # place a report or to name an alert.
    search_only: bool = False


class JobRecord(Doc):
    name: str
    status: JobStatus = JobStatus.RUNNING
    triggered_by: str
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None
    summary: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class NotificationRecord(Doc):
    incident_id: str
    channel: str
    status: Literal["sent", "partly_sent", "failed", "no_recipients",
                    "not_sent_channel_disabled", "mock_logged"]
    message_title: str
    message_body: str
    created_at: datetime = Field(default_factory=utcnow)
    is_mock: bool = False
