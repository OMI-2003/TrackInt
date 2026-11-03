"""Ingestion pipeline (flowchart): save original -> normalise -> extract text -> timing route ->
categories -> duplicate & location matching -> common quality checks -> review / display rules.
"""

from dataclasses import dataclass

from cheqworld import PIPELINE_VERSION
from cheqworld.auth import SYSTEM_ACTOR
from cheqworld.classification.keywords import suggest_categories
from cheqworld.config import Settings
from cheqworld.config_files import Taxonomy
from cheqworld.core import audit
from cheqworld.core.enums import ReportType
from cheqworld.core.text import detect_script, guess_language, normalize_text
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Database
from cheqworld.ingestion.dedupe import find_duplicate
from cheqworld.ingestion.location import resolve_location
from cheqworld.ingestion.quality import assess
from cheqworld.ingestion.timing import classify_timing
from cheqworld.schemas.records import Event, EventText, ProcessingInfo, RawItem, ReviewTask


@dataclass
class PipelineContext:
    db: Database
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


async def store_raw(ctx: PipelineContext, raw: RawItem) -> None:
    """Step 1: save the original content, source and received time before any processing."""
    await ctx.db.raw_items.insert_one(raw.to_doc())


async def process_raw_item(ctx: PipelineContext, raw: RawItem) -> Event:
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
    categories = suggest_categories(analysis_text, ctx.taxonomy)
    location = await resolve_location(ctx.db, raw, analysis_text, s.mock_mode)
    duplicate = await find_duplicate(
        ctx.db,
        content_hash=raw.content_hash,
        cleaned_text=cleaned,
        point=location.point,
        received_at=raw.timestamps.received_at,
        is_mock=raw.is_mock,
        window_hours=s.duplicate_window_hours,
        radius_m=s.duplicate_radius_m,
        threshold=s.near_duplicate_threshold,
    )
    quality, review = assess(
        source=raw.source,
        timestamps=raw.timestamps,
        timing=timing,
        location=location,
        categories=categories,
        duplicate=duplicate,
        media=raw.media,
        field_problems=check_required_fields(raw),
        taxonomy=ctx.taxonomy,
        now=now,
        post_after_hours=s.post_after_hours,
    )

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
                                  taxonomy_version=ctx.taxonomy.version, processed_at=now),
        extra={k: v for k, v in raw.extra.items() if k != "raw_xml"},
    )

    task: ReviewTask | None = None
    if review.required:
        task = ReviewTask(event_id=event.id, reasons=review.reasons, priority=review.priority,
                          is_mock=raw.is_mock)
        event.review.task_id = task.id

    await ctx.db.events.insert_one(event.to_doc())
    if task:
        await ctx.db.review_tasks.insert_one(task.to_doc())
    await audit.record(ctx.db, SYSTEM_ACTOR, "event.created", "event", event.id,
                       raw_item_id=raw.id, timing=timing.classification,
                       review_required=review.required, review_reasons=review.reasons)
    return event
