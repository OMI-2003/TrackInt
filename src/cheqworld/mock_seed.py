"""Clearly-labelled MOCK data for local development (is_mock=True everywhere).

Town coordinates are approximate and for testing only. Facilities are fictional ("MOCK ...").
"""

from sqlalchemy import delete, update

from cheqworld.core.enums import EventTiming, ReportType, SourceType
from cheqworld.core.hashing import content_hash
from cheqworld.core.text import nfc
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Engine, repo
from cheqworld.db import tables as t
from cheqworld.ingestion.pipeline import PipelineContext, ingest
from cheqworld.schemas.common import GeoPoint, SourceRef, Timestamps
from cheqworld.schemas.records import Facility, Place, RawItem

MOCK_SOURCE = SourceRef(id="mock", name="MOCK development data", type=SourceType.RECOGNIZED_ORG,
                        attribution="Fictional test data - not real")
MOCK_COMMUNITY = SourceRef(id="community", name="MOCK community report",
                           type=SourceType.USER_REPORT, attribution="Fictional test data")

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

FACILITIES = [
    ("MOCK District Hospital A", "hospital", 30.3200, 78.0400, ["phone"]),
    ("MOCK Community Health Centre B", "clinic", 30.3050, 78.0200, []),
    ("MOCK Police Station C", "police", 30.3250, 78.0450, ["phone"]),
    ("MOCK Fire Station D", "fire_station", 30.3100, 78.0500, []),
    ("MOCK Relief Shelter E", "shelter", 30.5600, 79.5600, []),
    ("MOCK Hospital F", "hospital", 30.5500, 79.5700, []),
    ("MOCK Police Post G", "police", 30.2900, 78.9850, []),
]

REPORTS = [
    ("Landslide on the road near Joshimath right now, vehicles stranded. मलबा आया है।",
     None, EventTiming.LIVE),
    ("रुद्रप्रयाग में अभी भारी बारिश हो रही है, सड़क बंद है", None, None),
    ("Smoke seen on the hill above Almora", (29.6050, 79.6600), None),
    ("Road reopened yesterday after the flood near Haridwar", None, None),
    ("Something happened near Nainital and Dehradun", None, None),
]


async def seed(ctx: PipelineContext) -> dict[str, int]:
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
        await repo.upsert_places(conn, places)
        await repo.upsert_facilities(conn, facilities)

    created = 0
    for report_text, latlon, hint in REPORTS:
        text = f"[MOCK] {report_text}"
        h = content_hash(text, [], None)
        async with ctx.engine.connect() as conn:
            if await repo.raw_exists_with_hash(conn, h, is_mock=True):
                continue
        raw = RawItem(
            source=MOCK_COMMUNITY, report_type=ReportType.TEXT, original_text=text,
            submitted_location=GeoPoint.from_latlon(*latlon) if latlon else None,
            location_accuracy_m=50 if latlon else None,
            timestamps=Timestamps(received_at=now), reporter_timing_hint=hint,
            content_hash=h, is_mock=True,
        )
        await ingest(ctx, raw)
        created += 1
    return {"places": len(places), "facilities": len(facilities), "reports": created}


async def clear(engine: Engine) -> dict[str, int]:
    """Delete every mock record. Child rows (events, tasks, evidence, history, notifications,
    categories, media rows) are removed by ON DELETE CASCADE."""
    counts = {}
    async with engine.begin() as conn:
        for table in (t.incidents, t.raw_items, t.facilities, t.places):
            res = await conn.execute(delete(table).where(table.c.is_mock.is_(True)))
            counts[table.name] = res.rowcount
        await conn.execute(update(t.sources).values(last_mock_run_at=None))
    return counts
