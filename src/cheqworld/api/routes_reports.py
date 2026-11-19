"""Public community-report submission (text, photo, voice, video, document).

Submitting stores the original and queues it; the background worker processes it
(see ingestion/report_job.py). Safe-intake rules (per-sender limits, blocks, file checks, disk
guard, spam signals) are in intake.py. Admins can block the sender of a report.
"""

from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from cheqworld import intake
from cheqworld.api.deps import DB, Ctx
from cheqworld.auth import Actor, AdminActor
from cheqworld.core import audit
from cheqworld.core.enums import EventTiming, ReportType, SourceType
from cheqworld.core.hashing import content_hash
from cheqworld.core.timeutil import to_utc, utcnow
from cheqworld.db import repo
from cheqworld.db import tables as t
from cheqworld.ingestion.report_job import PROCESS_REPORT
from cheqworld.jobs import queue
from cheqworld.schemas.common import GeoPoint, SourceRef, Timestamps
from cheqworld.schemas.records import RawItem
from cheqworld.storage.local import UploadRejected, save_upload

router = APIRouter(prefix="/v1", tags=["reports"])

COMMUNITY_SOURCE = SourceRef(id="community", name="Community report",
                             type=SourceType.USER_REPORT,
                             attribution="Submitted by a CheqWorld user (unverified)")

SUBMIT_MESSAGE = ("Thank you. Your report has been received and will be reviewed by a moderator "
                  "before anything is published. This service is not an emergency line - "
                  "in an emergency call 112.")

REPEAT_MESSAGE = ("We already received this report from you. Thank you - there is no need to send "
                  "it again. In an emergency call 112.")

STATUS_MESSAGES = {
    "received": "Received and waiting to be processed.",
    "processing": "Being processed.",
    "processed": "Processed. A moderator reviews it before anything is published.",
    "failed": "Could not be processed automatically. The original is kept for moderators.",
}


@router.post("/reports", status_code=status.HTTP_202_ACCEPTED,
             summary="Submit a community report (multipart form)")
async def submit_report(
    request: Request,
    ctx: Ctx,
    report_type: ReportType = Form(..., description="text | photo | voice | video | document"),
    text: str | None = Form(None, description="Description / caption"),
    lat: float | None = Form(None, ge=-90, le=90),
    lon: float | None = Form(None, ge=-180, le=180),
    accuracy_m: float | None = Form(None, ge=0),
    place_text: str | None = Form(None, max_length=300, description="Place name as typed"),
    event_time: datetime | None = Form(None, description="When it happened (ISO-8601)"),
    timing_hint: EventTiming | None = Form(None, description="PRE | LIVE | POST | UNCLEAR"),
    language_hint: str | None = Form(None, max_length=10),
    topic: Literal["weather", "land", "fire", "traffic", "infrastructure", "health", "security",
                   "other"] | None = Form(None, description="Reporter's topic (one of the 8)"),
    title: str | None = Form(None, max_length=120, description="Reporter's short title"),
    file: UploadFile | None = File(None),
):
    s = ctx.settings
    if report_type == ReportType.FEED_ITEM:
        raise HTTPException(422, "feed_item is reserved for connectors.")
    if report_type == ReportType.TEXT and not (text and text.strip()):
        raise HTTPException(422, "Text reports need non-empty text.")
    if report_type != ReportType.TEXT and file is None:
        raise HTTPException(422, f"{report_type} reports need an attached file.")
    if text and len(text) > s.max_text_chars:
        raise HTTPException(422, f"Text longer than {s.max_text_chars} characters.")
    if (lat is None) != (lon is None):
        raise HTTPException(422, "Provide both lat and lon, or neither.")

    now = utcnow()
    sender = intake.sender_hash(intake.client_ip(request, s), s)
    try:
        async with ctx.engine.connect() as conn:  # before saving any file
            await intake.check_sender(conn, s, sender, now)
        if file is not None and report_type != ReportType.TEXT:
            intake.check_disk(s)
    except intake.IntakeRefused as exc:
        headers = {"Retry-After": str(exc.retry_after_s)} if exc.retry_after_s else None
        raise HTTPException(exc.status, exc.message, headers=headers) from exc

    extra: dict = {}
    event_time_utc = None
    if event_time:
        event_time_utc, assumed = to_utc(event_time)
        if assumed:
            extra["event_time_tz_assumed"] = "Asia/Kolkata"

    media = []
    if file is not None and report_type != ReportType.TEXT:
        try:
            ref = await save_upload(file, report_type, s.media_dir,
                                    intake.max_upload_bytes(s, report_type))
        except UploadRejected as exc:
            raise HTTPException(422, str(exc)) from exc
        media.append(ref)  # text is read from the file later, by the background worker

    # Part A (19 Nov 2026): hints for the moderator; never change the categories.
    hint = {k: v for k, v in (("topic", topic), ("title", (title or "").strip() or None)) if v}
    if hint:
        extra["reporter_hint"] = hint

    if spam := intake.spam_signals(text, s):
        extra.update(review_reasons=spam, review_priority="low")

    raw = RawItem(
        source=COMMUNITY_SOURCE,
        report_type=report_type,
        original_text=text,
        media=media,
        submitted_location=GeoPoint.from_latlon(lat, lon) if lat is not None else None,
        location_accuracy_m=accuracy_m,
        place_text=place_text,
        timestamps=Timestamps(received_at=now, event_time=event_time_utc),
        reporter_timing_hint=timing_hint,
        language_hint=language_hint,
        content_hash=content_hash(text, [m.sha256 for m in media], None),
        is_mock=False,
        extra=extra,
    )
    # The original, its sender hash and its processing job are stored together: all or nothing.
    async with ctx.engine.begin() as conn:
        if earlier := await intake.recent_repeat(conn, sender, raw.content_hash, now):
            # The same report again from the same sender: nothing new to review.
            return JSONResponse({"report_id": earlier, "status": "already_received",
                                 "message": REPEAT_MESSAGE})
        await repo.insert_raw_item(conn, raw)
        await intake.record_sender(conn, raw.id, sender, now)
        await queue.enqueue(conn, PROCESS_REPORT, raw_item_id=raw.id)
    return {"report_id": raw.id, "status": "received", "message": SUBMIT_MESSAGE}


@router.get("/reports/{report_id}", summary="Processing status of a submitted report")
async def report_status(report_id: str, engine: DB):
    """Only the processing status: the reporter learns nothing about review or other reports."""
    w = t.work_queue
    async with engine.connect() as conn:
        received_at = (await conn.execute(
            select(t.raw_items.c.received_at).where(t.raw_items.c.id == report_id)
        )).scalar_one_or_none()
        if received_at is None:
            raise HTTPException(404, "Report not found")
        processed = await repo.event_id_for_raw_item(conn, report_id) is not None
        job = (await conn.execute(
            select(w.c.status, w.c.attempts)
            .where(w.c.raw_item_id == report_id, w.c.kind == PROCESS_REPORT)
        )).mappings().first()
    if processed:
        status = "processed"
    elif job and job["status"] in {"failed", "dead"}:
        status = "failed"
    elif job and (job["status"] == "running" or job["attempts"] > 0):
        status = "processing"
    else:
        status = "received"
    return {"report_id": report_id, "status": status, "received_at": received_at,
            "message": STATUS_MESSAGES[status]}


# ------------------------------------------------------------------- block a sender (admin)

class BlockIn(BaseModel):
    days: int | None = Field(None, ge=1, le=365, description="Default: SENDER_BLOCK_DAYS (7)")
    reason: str = Field(..., min_length=3, max_length=500)


@router.post("/reports/{report_id}/block-sender",
             summary="Block whoever sent this report from sending more (admin)")
async def block_sender(report_id: str, body: BlockIn, ctx: Ctx, actor: Actor = AdminActor):
    days = body.days or ctx.settings.sender_block_days
    until = utcnow() + timedelta(days=days)
    async with ctx.engine.begin() as conn:
        sender = await intake.sender_of(conn, report_id)
        if sender is None:
            raise HTTPException(404, "No sender is known for this report (not a community "
                                     "report, or older than the sender-hash retention).")
        b = t.blocked_senders
        values = {"blocked_until": until, "reason": body.reason, "blocked_by": actor.id,
                  "from_report_id": report_id}
        await conn.execute(pg_insert(b).values(sender_hash=sender, **values)
                           .on_conflict_do_update(index_elements=[b.c.sender_hash], set_=values))
        await audit.record(conn, actor, "sender.blocked", "raw_item", report_id, days=days,
                           reason=body.reason)
    return {"blocked": True, "until": until,
            "note": "The sender sees a polite 'please wait' message, not the block."}


@router.delete("/reports/{report_id}/block-sender", summary="Unblock this report's sender (admin)")
async def unblock_sender(report_id: str, ctx: Ctx, actor: Actor = AdminActor):
    async with ctx.engine.begin() as conn:
        sender = await intake.sender_of(conn, report_id)
        removed = 0
        if sender is not None:
            removed = (await conn.execute(delete(t.blocked_senders).where(
                t.blocked_senders.c.sender_hash == sender))).rowcount
        if not removed:
            raise HTTPException(404, "This report's sender is not blocked.")
        await audit.record(conn, actor, "sender.unblocked", "raw_item", report_id)
    return {"blocked": False}
