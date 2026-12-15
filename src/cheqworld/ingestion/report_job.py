"""Background processing of a submitted community report (work_queue kind `process_report`).

The upload stores the original and queues this job in one transaction; the worker then reads
text from attachments and runs the ingestion pipeline. Safe to repeat: a report that already
has an event is left alone.
"""

import asyncio
from typing import Any

from cheqworld.config_files import load_alert_rules
from cheqworld.db import repo
from cheqworld.extraction.extractors import extract_text
from cheqworld.extraction.photo_meta import fresh, photo_meta_for, photo_settings
from cheqworld.extraction.pictures import analyse_pictures
from cheqworld.ingestion.pipeline import PipelineContext, process_raw_item
from cheqworld.jobs.worker import PermanentJobError
from cheqworld.schemas.common import GeoPoint

PROCESS_REPORT = "process_report"


async def process_report_job(ctx: PipelineContext, job: dict[str, Any]) -> None:
    raw_id = job["raw_item_id"]
    if raw_id is None:
        raise PermanentJobError("process_report job has no raw_item_id.")
    async with ctx.engine.connect() as conn:
        raw = await repo.get_raw_item(conn, raw_id)
        already_done = await repo.event_id_for_raw_item(conn, raw_id) is not None
    if raw is None:
        raise PermanentJobError(f"Report {raw_id} no longer exists.")
    if already_done:
        return

    for media in raw.media:  # slow file reading/parsing happens here, not in the upload
        if media.extraction is None:
            media.extraction = await asyncio.to_thread(extract_text, media,
                                                       ctx.settings.media_dir, ctx.settings)

    # Picture model (15 Dec 2026): what the photo / video shows; None when off or no picture.
    picture = await asyncio.to_thread(analyse_pictures, raw.media, ctx.settings.media_dir,
                                      ctx.settings)
    # The photo's own GPS and time (15 Dec 2026). No location sent: the photo's GPS is used for
    # processing (the stored original is never changed).
    photo = await asyncio.to_thread(photo_meta_for, raw.media, ctx.settings.media_dir)
    old_days = photo_settings(load_alert_rules(ctx.settings.config_dir))["old_days"]
    if (photo and raw.submitted_location is None and photo.get("lat") is not None
            and fresh(photo, raw.timestamps.received_at, old_days)):
        raw = raw.model_copy(update={
            "submitted_location": GeoPoint.from_latlon(photo["lat"], photo["lon"]),
            "location_accuracy_m": None})
        photo = {**photo, "location_used": True}

    async with ctx.engine.begin() as conn:
        if await repo.event_id_for_raw_item(conn, raw_id) is not None:
            return  # another run finished first
        await repo.save_media_extraction(conn, raw)
        await process_raw_item(conn, ctx, raw, picture=picture, photo=photo)
