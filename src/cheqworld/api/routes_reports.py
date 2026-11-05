"""Public community-report submission (text, photo, voice, video, document).

Submitting stores the original and queues it; the background worker processes it
(see ingestion/report_job.py).
"""

from datetime import datetime

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status
from sqlalchemy import select

from cheqworld.api.deps import DB, Ctx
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

STATUS_MESSAGES = {
    "received": "Received and waiting to be processed.",
    "processing": "Being processed.",
    "processed": "Processed. A moderator reviews it before anything is published.",
    "failed": "Could not be processed automatically. The original is kept for moderators.",
}


@router.post("/reports", status_code=status.HTTP_202_ACCEPTED,
             summary="Submit a community report (multipart form)")
async def submit_report(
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
    extra: dict = {}
    event_time_utc = None
    if event_time:
        event_time_utc, assumed = to_utc(event_time)
        if assumed:
            extra["event_time_tz_assumed"] = "Asia/Kolkata"

    media = []
    if file is not None and report_type != ReportType.TEXT:
        try:
            ref = await save_upload(file, report_type, s.media_dir, s.max_upload_mb * 1024 * 1024)
        except UploadRejected as exc:
            raise HTTPException(422, str(exc)) from exc
        media.append(ref)  # text is read from the file later, by the background worker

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
    # The original and its processing job are stored together: both or neither.
    async with ctx.engine.begin() as conn:
        await repo.insert_raw_item(conn, raw)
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
