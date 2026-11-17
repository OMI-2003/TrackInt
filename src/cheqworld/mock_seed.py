"""Clearly-labelled MOCK data for local development and the local demo (is_mock=True everywhere).

Town coordinates are approximate and for testing only. Facilities are fictional ("MOCK ...").
Every report text starts with "[MOCK]" and every incident title with "[MOCK]".

`seed` loads:
- MOCK towns and facilities (only while no real OpenStreetMap data is imported);
- text reports, processed straight away by the normal pipeline (categories, timing, place,
  "possibly the same event", review reasons);
- photo / scanned PDF / voice / video reports, queued for the background worker exactly like an
  upload (so OCR and speech-to-text run on them);
- optionally (`with_incidents`) two sample incidents, reviewed and published by the clearly
  named sample account `MOCK_ACTOR`, so the district risk levels show HIGH and MEDIUM:
  Chamoli HIGH (verified landslide) and Rudraprayag MEDIUM (preliminary heavy rain).

`clear` deletes every MOCK record (and MOCK files no real report uses). Real data is never
touched.
"""

import hashlib
import shutil
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, select, update

from cheqworld.auth import Actor
from cheqworld.config import PROJECT_ROOT, Settings
from cheqworld.config_files import load_alert_rules
from cheqworld.core.enums import (
    EventTiming,
    LifecycleState,
    ReportType,
    ReviewDecision,
    Role,
    SourceType,
)
from cheqworld.core.hashing import content_hash
from cheqworld.core.text import nfc
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Engine, repo
from cheqworld.db import tables as t
from cheqworld.ingestion.pipeline import PipelineContext, ingest
from cheqworld.ingestion.report_job import PROCESS_REPORT
from cheqworld.intake import spam_signals
from cheqworld.jobs import queue
from cheqworld.review import service as review
from cheqworld.schemas.common import GeoPoint, SourceRef, Timestamps
from cheqworld.schemas.records import Facility, MediaRef, Place, RawItem

MOCK_SOURCE = SourceRef(id="mock", name="MOCK development data", type=SourceType.RECOGNIZED_ORG,
                        attribution="Fictional test data - not real")
MOCK_COMMUNITY = SourceRef(id="community", name="MOCK community report",
                           type=SourceType.USER_REPORT, attribution="Fictional test data")
# Shown in the audit trail and incident history for the sample incidents (never a real login).
MOCK_ACTOR = Actor(id="MOCK-sample-data", role=Role.MODERATOR, kind="human")

SAMPLE_FILES = PROJECT_ROOT / "tests" / "fixtures"

# (name, Hindi name, district, lat, lon) - approximate coordinates
TOWNS = [
    ("Dehradun", "देहरादून", "Dehradun", 30.3165, 78.0322),
    ("Rishikesh", "ऋषिकेश", "Dehradun", 30.0869, 78.2676),
    ("Haridwar", "हरिद्वार", "Haridwar", 29.9457, 78.1642),
    ("Joshimath", "जोशीमठ", "Chamoli", 30.5550, 79.5650),
    ("Gopeshwar", "गोपेश्वर", "Chamoli", 30.4046, 79.3206),
    ("Rudraprayag", "रुद्रप्रयाग", "Rudraprayag", 30.2844, 78.9811),
    ("Uttarkashi", "उत्तरकाशी", "Uttarkashi", 30.7268, 78.4354),
    ("Nainital", "नैनीताल", "Nainital", 29.3803, 79.4636),
    ("Haldwani", "हल्द्वानी", "Nainital", 29.2183, 79.5130),
    ("Almora", "अल्मोड़ा", "Almora", 29.5971, 79.6591),
    ("Pithoragarh", "पिथौरागढ़", "Pithoragarh", 29.5829, 80.2182),
]
TOWN = {name: (lat, lon) for name, _, _, lat, lon in TOWNS}

FACILITIES = [
    ("MOCK District Hospital A", "hospital", 30.3200, 78.0400, ["phone"]),
    ("MOCK Community Health Centre B", "clinic", 30.3050, 78.0200, []),
    ("MOCK Police Station C", "police", 30.3250, 78.0450, ["phone"]),
    ("MOCK Fire Station D", "fire_station", 30.3100, 78.0500, []),
    ("MOCK Relief Shelter E", "shelter", 30.5600, 79.5600, []),
    ("MOCK Hospital F", "hospital", 30.5500, 79.5700, []),
    ("MOCK Police Post G", "police", 30.2900, 78.9850, []),
]


@dataclass(frozen=True)
class SampleReport:
    text: str | None
    latlon: tuple[float, float] | None = None
    hint: EventTiming | None = None
    file: str | None = None            # path under tests/fixtures; queued for the worker
    kind: ReportType = ReportType.TEXT
    incident: str | None = None         # key in SAMPLE_INCIDENTS


# What each sample shows is in docs/DEMO.md ("What the sample data shows").
REPORTS = [
    # Chamoli: the same landslide reported twice (English, then Hindi) -> "possibly the same
    # event"; the first becomes a verified, published incident -> Chamoli HIGH.
    SampleReport("Landslide on the Badrinath highway near Joshimath right now, vehicles "
                 "stranded. मलबा आया है।", (30.5550, 79.5650), EventTiming.LIVE,
                 incident="chamoli_landslide"),
    SampleReport("जोशीमठ के पास अभी भूस्खलन हुआ है, बद्रीनाथ राजमार्ग बंद है", (30.5600, 79.5700)),
    # Rudraprayag: preliminary published incident -> MEDIUM.
    SampleReport("रुद्रप्रयाग में अभी भारी बारिश हो रही है, सड़क बंद है", None,
                 incident="rudraprayag_rain"),
    SampleReport("Flash flood in the river near Uttarkashi, water entering shops right now",
                 (30.7268, 78.4354), EventTiming.LIVE),
    SampleReport("Smoke seen on the hill above Almora, looks like a forest fire",
                 (29.6050, 79.6600)),
    SampleReport("Bus accident near Haldwani, people injured, ambulance needed", None,
                 EventTiming.LIVE),
    SampleReport("Rishikesh mein pani bahut badh gaya hai, ghat par mat jao"),  # Hinglish
    SampleReport("Heavy rain expected tomorrow in Dehradun, schools may close", None,
                 EventTiming.PRE),
    SampleReport("Road reopened yesterday after the flood near Haridwar"),      # POST
    SampleReport("Something happened near Nainital and Dehradun"),             # unclear place
    SampleReport("Win money now http://a.example http://b.example http://c.example "
                 "http://d.example"),                                        # link spam
    # Files: read by the background worker (OCR, PDF, speech-to-text), then checked.
    SampleReport(None, (30.5560, 79.5660), file="ocr/hindi.png", kind=ReportType.PHOTO),
    SampleReport("Notice received at the tehsil office", (30.5570, 79.5640),
                 file="ocr/notice_scanned.pdf", kind=ReportType.DOCUMENT),
    SampleReport(None, (30.5540, 79.5630), file="voice/hindi_landslide.m4a",
                 kind=ReportType.VOICE),
    SampleReport(None, (30.5530, 79.5680), file="voice/english_landslide.m4a",
                 kind=ReportType.VOICE),
    SampleReport("Video from the valley", (30.4046, 79.3206),
                 file="voice/hindi_cloudburst_video.mp4", kind=ReportType.VIDEO),
]

SAMPLE_INCIDENTS = {
    "chamoli_landslide": {
        "title": "[MOCK] Landslide blocks Badrinath highway near Joshimath",
        "categories": ["landslide"], "town": "Joshimath",
        "verify": "MOCK sample: pretend call to the Chamoli district control room.",
    },
    "rudraprayag_rain": {
        "title": "[MOCK] Heavy rain, road closed in Rudraprayag",
        "categories": ["heavy_rain"], "town": "Rudraprayag", "verify": None,
    },
}


def _store_file(src: Path, media_dir: Path, kind: ReportType) -> MediaRef:
    """Copy a sample file into the media store the same way an upload is stored."""
    data = src.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    now = utcnow()
    final = media_dir / f"{now:%Y}" / f"{now:%m}" / f"{sha}{src.suffix.lower()}"
    if not final.exists():
        final.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, final)
    return MediaRef(kind=kind, stored_path=str(final.relative_to(media_dir)), sha256=sha,
                    size_bytes=len(data), original_filename=f"MOCK-{src.name}")


def _raw(sample: SampleReport, media: list[MediaRef], now, settings: Settings) -> RawItem:
    text = f"[MOCK] {sample.text}" if sample.text else None
    extra: dict = {}
    if spam := spam_signals(text, settings):
        extra.update(review_reasons=spam, review_priority="low")
    return RawItem(
        source=MOCK_COMMUNITY, report_type=sample.kind, original_text=text, media=media,
        submitted_location=GeoPoint.from_latlon(*sample.latlon) if sample.latlon else None,
        location_accuracy_m=50 if sample.latlon else None,
        timestamps=Timestamps(received_at=now), reporter_timing_hint=sample.hint,
        content_hash=content_hash(text, [m.sha256 for m in media], None), is_mock=True,
        extra=extra,
    )


async def _make_incident(ctx: PipelineContext, rules, task_id: str, key: str) -> str:
    spec = SAMPLE_INCIDENTS[key]
    async with ctx.engine.begin() as conn:
        await review.claim_task(conn, task_id, MOCK_ACTOR)
        result = await review.decide(
            conn, rules, task_id, MOCK_ACTOR, decision=ReviewDecision.CREATE_INCIDENT,
            notes="MOCK sample data", incident_id=None, stance="supports", title=spec["title"],
            timing_override=EventTiming.LIVE, confirmed_categories=spec["categories"],
            location_override=GeoPoint.from_latlon(*TOWN[spec["town"]]))
        incident_id = result["incident_id"]
        if spec["verify"]:
            await review.transition(conn, rules, incident_id, MOCK_ACTOR,
                                    to_state=LifecycleState.VERIFIED, reason="MOCK sample",
                                    verification_basis=spec["verify"])
        await review.publish(conn, rules, incident_id, MOCK_ACTOR)
    return incident_id


async def _has_real(conn, table) -> bool:
    return (await conn.execute(select(table.c.id).where(table.c.is_mock.is_(False)).limit(1))
            ).first() is not None


async def seed(ctx: PipelineContext, with_incidents: bool = False) -> dict[str, int]:
    now = utcnow()
    places = [
        Place(place_key=f"mock:{name}", name=name, alt_names=[name_hi],
              names_lower=[name.casefold(), nfc(name_hi).casefold()], kind="town",
              location=GeoPoint.from_latlon(lat, lon), district=district, source=MOCK_SOURCE,
              is_mock=True)
        for name, name_hi, district, lat, lon in TOWNS
    ]
    facilities = [
        Facility(facility_key=f"mock:{name}", name=name, kind=kind,
                 location=GeoPoint.from_latlon(lat, lon),
                 phone="000-MOCK" if "phone" in verified else None, source=MOCK_SOURCE,
                 verified_attributes=verified, notes="Fictional facility.", is_mock=True)
        for name, kind, lat, lon, verified in FACILITIES
    ]
    async with ctx.engine.begin() as conn:
        # Once real OpenStreetMap places/facilities are imported, MOCK copies at approximate
        # coordinates would only make place names look ambiguous ("two Rishikesh"), so they
        # are added only to an empty gazetteer (new install, tests).
        if await _has_real(conn, t.places):
            places = []
        if await _has_real(conn, t.facilities):
            facilities = []
        await repo.upsert_places(conn, places)
        await repo.upsert_facilities(conn, facilities)

    rules = load_alert_rules(ctx.settings.config_dir) if with_incidents else None
    counts = {"places": len(places), "facilities": len(facilities), "reports": 0,
              "files_queued": 0, "incidents": 0}
    for sample in REPORTS:
        media = [_store_file(SAMPLE_FILES / sample.file, ctx.settings.media_dir, sample.kind)] \
            if sample.file else []
        raw = _raw(sample, media, now, ctx.settings)
        async with ctx.engine.connect() as conn:
            if await repo.raw_exists_with_hash(conn, raw.content_hash, is_mock=True):
                continue
        if media:  # like an upload: stored now, read and checked by the background worker
            async with ctx.engine.begin() as conn:
                await repo.insert_raw_item(conn, raw)
                await queue.enqueue(conn, PROCESS_REPORT, raw_item_id=raw.id)
            counts["files_queued"] += 1
        else:
            event = await ingest(ctx, raw)
            if with_incidents and sample.incident and event.review.task_id:
                await _make_incident(ctx, rules, event.review.task_id, sample.incident)
                counts["incidents"] += 1
        counts["reports"] += 1
    return counts


async def clear(engine: Engine, media_dir: Path | None = None) -> dict[str, int]:
    """Delete every mock record. Child rows (events, tasks, evidence, history, notifications,
    categories, media rows, queued jobs) are removed by ON DELETE CASCADE. Sample files in the
    media store are deleted too, unless a real report uses the same file."""
    counts = {}
    async with engine.begin() as conn:
        m, r = t.media_files, t.raw_items
        mock_paths = set((await conn.execute(
            select(m.c.stored_path).join(r, r.c.id == m.c.raw_item_id)
            .where(r.c.is_mock.is_(True)))).scalars())
        for table in (t.incidents, t.raw_items, t.facilities, t.places):
            res = await conn.execute(delete(table).where(table.c.is_mock.is_(True)))
            counts[table.name] = res.rowcount
        await conn.execute(update(t.sources).values(last_mock_run_at=None))
        still_used = set((await conn.execute(
            select(m.c.stored_path).where(m.c.stored_path.in_(mock_paths)))).scalars()) \
            if mock_paths else set()
    removed = 0
    if media_dir is not None:
        root = media_dir.resolve()
        for rel in mock_paths - still_used:
            path = (root / rel).resolve()
            if path.is_relative_to(root) and path.is_file():
                path.unlink()
                removed += 1
    counts["media_files_deleted"] = removed
    return counts
