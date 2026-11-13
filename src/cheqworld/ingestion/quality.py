"""Rule-based source/evidence quality signals and the review decision (doc section D).

These are review signals, never a truth score. Model output never lowers review requirements.
"""

from datetime import datetime, timedelta

from cheqworld.config_files import Taxonomy
from cheqworld.core.enums import EventTiming, SourceType
from cheqworld.schemas.common import Signal, SourceRef, Timestamps
from cheqworld.schemas.records import (
    CategorySuggestion,
    DuplicateInfo,
    LocationInfo,
    MediaRef,
    QualityAssessment,
    ReviewState,
    TimingResult,
)

CLOCK_TOLERANCE = timedelta(minutes=15)

# Sources whose items may be displayed (labelled) without moderator review, if permitted.
AUTHORITATIVE_TYPES = {SourceType.OFFICIAL_AGENCY, SourceType.SATELLITE}


def assess(
    *,
    source: SourceRef,
    timestamps: Timestamps,
    timing: TimingResult,
    location: LocationInfo,
    categories: list[CategorySuggestion],
    duplicate: DuplicateInfo,
    media: list[MediaRef],
    field_problems: list[str],
    taxonomy: Taxonomy,
    now: datetime,
    post_after_hours: float,
    source_review_reasons: list[str] | None = None,
    priority_hint: str | None = None,
    review_outside_coverage: bool = True,
) -> tuple[QualityAssessment, ReviewState]:
    """source_review_reasons: a connector may ADD review reasons (never remove any).
    priority_hint "low": the provider itself marked the item low confidence.
    review_outside_coverage False: an item outside the coverage area is flagged but not sent to
    a moderator (satellite detections clearly outside Uttarakhand)."""
    signals: list[Signal] = []
    review_reasons: list[str] = []
    authoritative = source.type in AUTHORITATIVE_TYPES

    # --- Source provenance ---
    if source.type == SourceType.USER_REPORT:
        review_reasons.append("community_report_requires_review")
    elif not authoritative:
        signals.append(Signal(code="non_authoritative_source",
                              message=f"Source type '{source.type}' is not authoritative."))
        review_reasons.append("non_authoritative_source")
    if source.type == SourceType.SATELLITE:
        signals.append(Signal(code="satellite_detection", severity="info",
                              message="Satellite detection - not ground confirmation."))

    # --- Required fields ---
    for problem in field_problems:
        signals.append(Signal(code="field_problem", message=problem))
    if field_problems:
        review_reasons.append("missing_or_invalid_fields")

    # --- Timing ---
    if timing.classification == EventTiming.UNCLEAR:
        review_reasons.append("timing_unclear")

    # --- Temporal consistency ---
    if timestamps.event_time and timestamps.event_time > timestamps.received_at + CLOCK_TOLERANCE \
            and timing.classification != EventTiming.PRE:
        signals.append(Signal(code="temporal_inconsistency",
                              message="Claimed event time is after the report was received."))
        review_reasons.append("temporal_inconsistency")
    if timestamps.published_at and timestamps.retrieved_at and \
            timestamps.published_at > timestamps.retrieved_at + CLOCK_TOLERANCE:
        signals.append(Signal(code="temporal_inconsistency",
                              message="Published time is after retrieval time."))
        review_reasons.append("temporal_inconsistency")
    post_window = timedelta(hours=post_after_hours)
    if timestamps.published_at and now - timestamps.published_at > post_window:
        signals.append(Signal(code="stale_item", severity="info",
                              message="Item was published more than the post-event window ago."))

    # --- Geographic consistency ---
    if location.quality == "missing":
        signals.append(Signal(code="location_missing", message="No usable location."))
        review_reasons.append("location_missing")
    elif location.quality == "ambiguous":
        signals.append(Signal(code="location_ambiguous",
                              message="Place name matches several locations."))
        review_reasons.append("location_ambiguous")
    elif location.quality == "outside_coverage":
        signals.append(Signal(code="outside_coverage",
                              message="Location is outside the Uttarakhand coverage area."))
        if review_outside_coverage:
            review_reasons.append("outside_coverage")

    # --- Impact ---
    high_impact = any(taxonomy.is_high_impact(c.label) for c in categories)
    if high_impact and not authoritative:
        review_reasons.append("high_impact_category")

    # --- Duplicates / independence ---
    if duplicate.duplicate_of:
        signals.append(Signal(code="possible_duplicate", severity="info",
                              message=f"Possible duplicate of {duplicate.duplicate_of} "
                                      f"({duplicate.method}); not independent corroboration."))

    # --- Media ---
    for m in media:
        if not m.extraction or m.extraction.status != "ok":
            signals.append(Signal(code="media_not_processed", severity="info",
                                  message=f"{m.kind} attachment not machine-processed; "
                                          "moderator must view the original."))

    # --- Reasons the source itself asks for (e.g. satellite detection, border not checked) ---
    review_reasons.extend(source_review_reasons or [])

    reasons = list(dict.fromkeys(review_reasons))  # de-duplicate, keep order
    priority = "high" if high_impact else ("low" if duplicate.duplicate_of else "normal")
    if priority_hint == "low":
        priority = "low"
    return (
        QualityAssessment(signals=signals, high_impact=high_impact),
        ReviewState(required=bool(reasons), reasons=reasons, priority=priority),
    )
