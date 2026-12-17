"""Ingestion pipeline (flowchart): save original -> normalise -> extract text -> timing route ->
categories -> duplicate & location matching -> common quality checks -> review / display rules.
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import timedelta

from cheqworld import PIPELINE_VERSION
from cheqworld.alerts.verification import is_verified_source, needs_border_decision
from cheqworld.auth import SYSTEM_ACTOR
from cheqworld.classification.keywords import suggest_categories
from cheqworld.classification.zero_shot import (
    MODEL_NAME,
    get_category_model,
    merge_model_suggestion,
)
from cheqworld.config import Settings
from cheqworld.config_files import Taxonomy, load_alert_rules, load_place_rules, load_screening
from cheqworld.connectors.registry import sources_of_kind
from cheqworld.core import audit
from cheqworld.core.enums import EventTiming, ReportType, SourceType
from cheqworld.core.geo import haversine_m
from cheqworld.core.text import detect_script, guess_language, normalize_text
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn, Engine, repo
from cheqworld.fast_alerts.gate import consider as consider_fast_alert
from cheqworld.fast_alerts.groups import track as track_unverified
from cheqworld.geo.boundaries import BORDER_REASON, INSIDE_CONFIRM_REASON
from cheqworld.ingestion.cap import is_cap_message, link_cap_message
from cheqworld.ingestion.dedupe import find_duplicate, find_nearby_detection, find_same_quake
from cheqworld.ingestion.location import resolve_location
from cheqworld.ingestion.quality import assess
from cheqworld.ingestion.same_event import LINKABLE_SOURCES, find_possible_same_events
from cheqworld.ingestion.timing import classify_timing
from cheqworld.schemas.common import Signal
from cheqworld.schemas.records import (
    CategorySuggestion,
    Event,
    EventText,
    ProcessingInfo,
    RawItem,
    ReviewTask,
)
from cheqworld.screening.rules import FILTER_ERROR
from cheqworld.screening.service import screen as screen_report

log = logging.getLogger(__name__)


@dataclass
class PipelineContext:
    engine: Engine
    settings: Settings
    taxonomy: Taxonomy


def check_required_fields(raw: RawItem) -> list[str]:
    problems: list[str] = []
    has_text = bool(raw.original_text and raw.original_text.strip())
    if not has_text and not raw.media:
        problems.append("Report has neither text nor media.")
    if raw.report_type == ReportType.FEED_ITEM:
        if not raw.external_id:
            problems.append("Feed item has no provider identifier.")
        if raw.timestamps.retrieved_at is None:
            problems.append("Feed item has no retrieval time.")
    if raw.extra.get("event_time_tz_assumed"):
        problems.append("Event time had no timezone; Asia/Kolkata was assumed.")
    return problems



PICTURE_METHOD = "picture_model"
PICTURE_ONLY_FLAG = "flag_picture_only"
PICTURE_TIME_HOLD = "held_picture_time"
PICTURE_OLD_HOLD = "held_picture_old"
PHOTO_FAR = "photo_taken_far"
PHOTO_LOCATION_FLAG = "flag_photo_location"
PHOTO_OLD = "photo_old"


def add_picture_category(categories: list[CategorySuggestion], picture: dict,
                         taxonomy) -> list[CategorySuggestion]:
    """The picture model's sure label joins the categories (15 Dec 2026), like the text model's
    suggestion: once, never a label the taxonomy does not know, and it replaces "other"."""
    label = picture["label"]
    group = next((c.group for c in taxonomy.categories if c.id == label), None)
    if group is None or label in {c.label for c in categories}:
        return categories
    from cheqworld.extraction.pictures import METHOD, MODEL_NAME

    real = [c for c in categories if c.label != taxonomy.fallback]
    return [*real, CategorySuggestion(label=label, group=group, score=picture["score"],
                                      method=METHOD, model_version=MODEL_NAME)]


def photo_check_reasons(photo: dict | None, raw: RawItem, rules) -> list[str]:
    """Hints from the photo's own GPS and time (15 Dec 2026; config `photo_checks`)."""
    if not photo:
        return []
    from cheqworld.extraction.photo_meta import photo_settings, taken_when

    cfg = photo_settings(rules)
    out = []
    point = raw.submitted_location
    if photo.get("lat") is not None and point and not photo.get("location_used"):
        lon, lat = point.coordinates
        if haversine_m(lat, lon, photo["lat"], photo["lon"]) > cfg["far_km"] * 1000:
            out.append(PHOTO_FAR)
    taken = taken_when(photo, raw.timestamps.received_at)
    if taken is not None and taken < raw.timestamps.received_at - timedelta(days=cfg["old_days"]):
        out.append(PHOTO_OLD)
    return out


def picture_only_reasons(categories: list[CategorySuggestion], timing: EventTiming,
                         taxonomy, old_photo: bool = False) -> list[str]:
    """Omar 15 Dec 2026 ("Careful"): a report whose hazard comes only from the picture is shown
    only when the reporter said it is happening now or expected (an old forwarded disaster photo
    must not look current); it is flagged, so it never pushes on its own and never counts as a
    witness, and the moderator sees "Please check: photo only". Without that time it is held."""
    named = [c for c in categories if c.label != taxonomy.fallback]
    if not named or any(c.method != PICTURE_METHOD for c in named):
        return []
    if old_photo:   # the photo itself says it was taken days before the report
        return [PICTURE_OLD_HOLD]
    return [PICTURE_ONLY_FLAG] if timing in (EventTiming.LIVE, EventTiming.PRE) \
        else [PICTURE_TIME_HOLD]


def source_categories(raw, taxonomy) -> list[CategorySuggestion] | None:
    """Categories a source states itself (IMD warning codes, bug B 14 Dec 2026): used as they
    are, never guessed from the text and never by the AI model. None = the source gives none."""
    stated = (raw.extra or {}).get("source_categories")
    if stated is None:
        return None
    groups = {c.id: c.group for c in taxonomy.categories}
    known = [c for c in stated if c in groups]
    if not known:
        return [CategorySuggestion(label=taxonomy.fallback, group=None, score=0.0,
                                   method="source_code")]
    return [CategorySuggestion(label=c, group=groups[c], score=1.0, method="source_code",
                               matched_terms=[]) for c in known]

async def ingest(ctx: PipelineContext, raw: RawItem) -> Event:
    """Store the original (step 1) and process it, in ONE transaction: either both the raw item
    and its event exist, or neither does."""
    async with ctx.engine.begin() as conn:
        await repo.insert_raw_item(conn, raw)
        event = await process_raw_item(conn, ctx, raw)
        if is_cap_message(raw):  # official warning: link Update/Cancel into its chain
            await link_cap_message(conn, raw)
        return event


async def process_raw_item(conn: Conn, ctx: PipelineContext, raw: RawItem,
                           picture: dict | None = None, photo: dict | None = None) -> Event:
    """`picture`: the picture model's result for the report's photo / video; `photo`: the
    photo's own GPS and time (report_job.py, 15 Dec 2026)."""
    s, now = ctx.settings, utcnow()

    cleaned = normalize_text(raw.original_text or "")
    extracted = [m.extraction.text for m in raw.media
                 if m.extraction and m.extraction.status == "ok" and m.extraction.text]
    analysis_text = "\n".join(t for t in [cleaned, *extracted] if t)
    script = detect_script(analysis_text)

    timing = classify_timing(
        timestamps=raw.timestamps,
        text=analysis_text,
        reporter_hint=raw.reporter_timing_hint,
        now=now,
        live_window_hours=s.live_window_hours,
        post_after_hours=s.post_after_hours,
    )
    coded = source_categories(raw, ctx.taxonomy)
    categories = coded if coded is not None else suggest_categories(analysis_text, ctx.taxonomy)
    # Advisory model suggestion (step 8B): shown with the categories, but the rules below
    # (review, priority, high impact) only ever use the keyword categories.
    rule_categories = categories
    model_versions: dict[str, str] = {}
    model_scores: dict[str, float] = {}
    model_top: list[dict] = []
    if coded is None and (model := get_category_model(s)) is not None and analysis_text.strip():
        scores = await asyncio.to_thread(model.scores, analysis_text)
        # The model's own opinion before anyone decides (Omar 1 Dec 2026): its 3 best labels of
        # ALL labels, no threshold, keywords ignored - so its accuracy can be checked later.
        model_top = [{"label": k, "score": round(float(v), 3)} for k, v in
                     sorted(scores.items(), key=lambda kv: -kv[1])[:3]]
        categories = merge_model_suggestion(categories, scores, ctx.taxonomy,
                                            s.category_model_threshold)
        model_versions["category_suggestion"] = MODEL_NAME
        # The model's own opinion on every label shown (the fast-alert gate checks agreement).
        model_scores = {c.label: round(float(scores[c.label]), 3)
                        for c in categories if c.label in scores}
    if picture is not None:
        model_versions["picture"] = picture["model"]
        if coded is None and picture.get("sure"):
            # What the photo / video shows counts like the text model's suggestion (15 Dec 2026):
            # the report is no longer "no hazard"; review rules keep using keyword categories.
            categories = add_picture_category(categories, picture, ctx.taxonomy)
    location = await resolve_location(conn, raw, analysis_text, s.mock_mode,
                                      load_place_rules(s.config_dir))
    satellite = raw.source.type == SourceType.SATELLITE
    duplicate = await find_duplicate(
        conn,
        content_hash=raw.content_hash,
        cleaned_text=cleaned,
        point=location.point,
        received_at=raw.timestamps.received_at,
        is_mock=raw.is_mock,
        window_hours=s.duplicate_window_hours,
        radius_m=s.duplicate_radius_m,
        threshold=s.near_duplicate_threshold,
        # Satellite and quake texts are made from numbers by one template: two different
        # quakes read almost alike, so only the place/time checks apply (review 11 Dec 2026).
        compare_text=not satellite and raw.source.id not in sources_of_kind("earthquake"),
    )
    if (not duplicate.duplicate_of and satellite
            and location.point and raw.timestamps.event_time):
        duplicate = await find_nearby_detection(
            conn, source_id=raw.source.id, point=location.point,
            event_time=raw.timestamps.event_time, is_mock=raw.is_mock)
    quake_sources = sources_of_kind("earthquake")
    if (not duplicate.duplicate_of and raw.source.id in quake_sources
            and location.point and raw.timestamps.event_time):
        # Only agencies with the same display permission (review 11 Dec 2026): a copy that may
        # be shown is never hidden behind one that may not.
        shown = raw.source.id in s.permitted_source_ids
        same_permission = [q for q in quake_sources if (q in s.permitted_source_ids) == shown]
        duplicate = await find_same_quake(
            conn, source_id=raw.source.id, quake_sources=same_permission,
            point=location.point, event_time=raw.timestamps.event_time, is_mock=raw.is_mock,
            magnitude=raw.extra.get("magnitude"))
    # The first detection of a group carries the source's review request; later pixels of the
    # same fire are never displayed on their own (duplicates are hidden), so they add no task.
    source_reasons = [] if duplicate.method == "nearby_detection" \
        else list(raw.extra.get("review_reasons") or [])
    if location.border_check in {"inside", "outside"} and BORDER_REASON in source_reasons:
        # The boundary check settled the border question.
        source_reasons = [r for r in source_reasons if r != BORDER_REASON]
        if location.border_check == "inside" and s.satellite_inside_review:
            source_reasons.append(INSIDE_CONFIRM_REASON)
    # Satellite detections clearly outside Uttarakhand are stored but need no moderator (MVP
    # covers Uttarakhand only); they are never displayed (alerts/service.py).
    review_outside = not (satellite and location.border_check == "outside")
    quality, review = assess(
        source=raw.source,
        timestamps=raw.timestamps,
        timing=timing,
        location=location,
        categories=rule_categories,
        duplicate=duplicate,
        media=raw.media,
        field_problems=check_required_fields(raw),
        taxonomy=ctx.taxonomy,
        now=now,
        post_after_hours=s.post_after_hours,
        source_review_reasons=source_reasons,
        review_outside_coverage=review_outside,
        priority_hint=raw.extra.get("review_priority"),
    )

    if duplicate.method == "same_quake":
        # The other agency's copy of a quake already waiting for (or decided by) a moderator:
        # linked to it, never a second task or pin (11 Dec 2026).
        review = review.model_copy(update={"required": False, "reasons": []})

    # Report filter (approved 19 Nov 2026): suspicious community reports are HELD for the
    # moderator - never shown at once, never pushed; the task keeps its priority.
    # Fail safe (20 Nov 2026): if the filter itself fails (broken screening.yaml, a bug, a
    # database error), the report is HELD and still reaches the moderator - never lost.
    held: list[str] = []
    if raw.source.type == SourceType.USER_REPORT:
        try:
            async with conn.begin_nested():   # a database error must not spoil the transaction
                held = await screen_report(
                    conn, s, load_screening(s.config_dir), raw_item_id=raw.id,
                    text=analysis_text, categories=[c.label for c in categories],
                    fallback=ctx.taxonomy.fallback, model=model,
                    # The hazard exemption is for hazard WORDS (review C2, 15 Dec 2026): a
                    # category from the picture never softens the filter for the text.
                    high_impact=any(ctx.taxonomy.is_high_impact(c.label) for c in categories
                                    if c.method != PICTURE_METHOD),
                    duplicate_of=duplicate.duplicate_of)
        except Exception:  # noqa: BLE001
            log.exception("Report filter failed for raw item %s; report held", raw.id)
            held = [FILTER_ERROR]
        photo_reasons = photo_check_reasons(photo, raw, load_alert_rules(s.config_dir))
        if photo and photo.get("location_used"):
            # Review I1: shown, but never a witness, never in "N people", never a push alone.
            held.append(PHOTO_LOCATION_FLAG)
            quality.signals.append(Signal(
                code="location_from_photo", severity="info",
                message="No location was sent: the place comes from the photo's own GPS. "
                        "A moderator checks it."))
        review.reasons = list(review.reasons) + [r for r in photo_reasons
                                                 if r not in review.reasons]
        held += picture_only_reasons(categories, timing.classification, ctx.taxonomy,
                                     old_photo=PHOTO_OLD in photo_reasons)
        if held:
            review.reasons = list(review.reasons) + [r for r in held if r not in review.reasons]

    # Advisory "possibly the same event" links (place + time + shared hazard type, no model).
    same_events: list[dict] = []
    if (not duplicate.duplicate_of and location.point
            and str(raw.source.type) in LINKABLE_SOURCES):
        same_events = await find_possible_same_events(
            conn, point=location.point, received_at=raw.timestamps.received_at,
            labels={c.label for c in categories} - {ctx.taxonomy.fallback},
            is_mock=raw.is_mock, window_hours=s.duplicate_window_hours,
            radius_m=s.duplicate_radius_m)
        if same_events:
            quality.signals.append(Signal(
                code="possible_same_event", severity="info",
                message=f"Possibly the same event as {len(same_events)} earlier report(s) "
                        f"within {s.duplicate_window_hours:g} h and "
                        f"{s.duplicate_radius_m / 1000:g} km with the same hazard type. "
                        "A moderator decides."))

    event = Event(
        raw_item_id=raw.id,
        source=raw.source,
        report_type=raw.report_type,
        external_id=raw.external_id,
        original_url=raw.original_url,
        is_mock=raw.is_mock,
        text=EventText(original=raw.original_text, cleaned=cleaned, analysis_text=analysis_text,
                       script=script, language=guess_language(script, raw.language_hint)),
        timestamps=raw.timestamps,
        location=location,
        timing=timing,
        categories=categories,
        content_hash=raw.content_hash,
        duplicate=duplicate,
        quality=quality,
        review=review,
        media=raw.media,
        processing=ProcessingInfo(pipeline_version=PIPELINE_VERSION,
                                  taxonomy_version=ctx.taxonomy.version, processed_at=now,
                                  model_versions=model_versions),
        extra={**{k: v for k, v in raw.extra.items() if k != "raw_xml"},
               **({"possible_same_events": same_events} if same_events else {}),
               **({"category_model_scores": model_scores} if model_scores else {}),
               **({"category_model_top": model_top} if model_top else {}),
               **({"picture_model": picture} if picture is not None else {}),
               **({"photo_meta": photo} if photo else {})},
    )

    task: ReviewTask | None = None
    # Verified sources (IMD, SACHET, USGS, EMSC; Omar 16 Dec 2026) never wait for the moderator:
    # their reasons stay on the event (and in the audit line) but no task is made - unless the
    # point is near the state line, which the map shows only after a moderator decides (I1).
    no_check = is_verified_source(load_alert_rules(s.config_dir), raw.source.id) \
        and not needs_border_decision(raw.source.type, location.border_check)
    if review.required and not no_check:
        task = ReviewTask(event_id=event.id, reasons=review.reasons, priority=review.priority,
                          is_mock=raw.is_mock)
        event.review.task_id = task.id

    await repo.insert_event(conn, event)
    if task:
        await repo.insert_review_task(conn, task)
    if (s.fast_alerts_enabled or s.unverified_display_enabled) \
            and raw.source.type == SourceType.USER_REPORT:
        # Part A: every usable report is shown at once in a group (fast_alerts/groups.py);
        # early UNVERIFIED push for urgent dangers (fast_alerts/gate.py); same transaction.
        # A fault here must never stop the report reaching the moderator: savepoint + log.
        try:
            async with conn.begin_nested():
                rules = load_alert_rules(s.config_dir)
                await track_unverified(conn, s, rules, ctx.taxonomy, event)
                await consider_fast_alert(conn, s, rules, event)
        except Exception:  # noqa: BLE001
            log.exception("Fast-alert check failed for event %s; report goes to review as usual",
                          event.id)
    if held:
        await audit.record(conn, SYSTEM_ACTOR, "event.held", "event", event.id,
                           reasons=",".join(held))
    await audit.record(conn, SYSTEM_ACTOR, "event.created", "event", event.id,
                       raw_item_id=raw.id, timing=timing.classification,
                       review_required=review.required, review_reasons=review.reasons)
    return event
