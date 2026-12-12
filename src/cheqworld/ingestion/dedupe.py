"""Duplicate detection: exact content hash, then near-duplicate text within time/space window.

The spatial filter uses PostGIS `ST_DWithin` on the events.location geography (GiST index).
An optional semantic-similarity model can be plugged in later (models_ai.register); it is
disabled until a specific pretrained model is approved and downloaded.
"""

from datetime import datetime, timedelta

from sqlalchemy import exists, func, or_, select

from cheqworld.core.text import jaccard, shingles
from cheqworld.db import Conn
from cheqworld.db import tables as t
from cheqworld.db.types import geog_point
from cheqworld.schemas.common import GeoPoint
from cheqworld.schemas.records import DuplicateInfo


def best_near_duplicate(
    text: str, candidates: list[dict], threshold: float
) -> tuple[str, float] | None:
    """Pure function: return (event_id, similarity) of the most similar candidate >= threshold.

    Candidates are dicts with "id" and "text_cleaned".
    """
    mine = shingles(text)
    best: tuple[str, float] | None = None
    for cand in candidates:
        sim = jaccard(mine, shingles(cand.get("text_cleaned") or ""))
        if sim >= threshold and (best is None or sim > best[1]):
            best = (cand["id"], sim)
    return best


# Satellite detections: one fire often lights several neighbouring pixels (VIIRS ~375 m) and is
# seen again by the next satellite pass. Detections of the same source this close in space and
# time are grouped under the first one.
DETECTION_GROUP_RADIUS_M = 1_000
DETECTION_GROUP_HOURS = 3
# The same quake from two agencies (USGS, EMSC; 11 Dec 2026): origin times differ by seconds and
# epicentres by a few km; real aftershocks come from the same agency and stay separate items.
SAME_QUAKE_RADIUS_M = 100_000
SAME_QUAKE_SECONDS = 120
SAME_QUAKE_MAG_DIFF = 0.5


def _root(row) -> str:
    return row["duplicate_of"] or row["id"]


async def find_duplicate(
    conn: Conn,
    *,
    content_hash: str,
    cleaned_text: str,
    point: GeoPoint | None,
    received_at: datetime,
    is_mock: bool,
    window_hours: float,
    radius_m: float,
    threshold: float,
    compare_text: bool = True,
) -> DuplicateInfo:
    """compare_text=False: exact copies only (e.g. satellite detections, whose generated texts all
    read alike; those are grouped by find_nearby_detection instead)."""
    e = t.events
    exact = (await conn.execute(
        select(e.c.id, e.c.duplicate_of)
        .where(e.c.content_hash == content_hash, e.c.is_mock.is_(is_mock))
        .order_by(e.c.created_at).limit(1)
    )).mappings().first()
    if exact:
        return DuplicateInfo(duplicate_of=_root(exact), method="exact_hash", similarity=1.0,
                             independent=False)

    if not compare_text or len(cleaned_text) < 20:  # too short for text similarity
        return DuplicateInfo()

    query = (
        select(e.c.id, e.c.text_cleaned, e.c.duplicate_of)
        .join(t.raw_items, t.raw_items.c.id == e.c.raw_item_id)
        .where(e.c.is_mock.is_(is_mock),
               t.raw_items.c.received_at >= received_at - timedelta(hours=window_hours))
        .order_by(t.raw_items.c.received_at.desc())
        .limit(300)
    )
    if point:
        query = query.where(func.ST_DWithin(e.c.location, geog_point(point.lat, point.lon),
                                            radius_m))
    candidates = [dict(r) for r in (await conn.execute(query)).mappings()]
    match = best_near_duplicate(cleaned_text, candidates, threshold)
    if match:
        source_row = next(c for c in candidates if c["id"] == match[0])
        return DuplicateInfo(duplicate_of=_root(source_row), method="near_text",
                             similarity=round(match[1], 3), independent=False)
    return DuplicateInfo()


async def find_nearby_detection(
    conn: Conn,
    *,
    source_id: str,
    point: GeoPoint,
    event_time: datetime,
    is_mock: bool,
    radius_m: float = DETECTION_GROUP_RADIUS_M,
    window_hours: float = DETECTION_GROUP_HOURS,
) -> DuplicateInfo:
    """Earlier detection from the same source within radius_m and window_hours, if any."""
    e, r = t.events, t.raw_items
    window = timedelta(hours=window_hours)
    row = (await conn.execute(
        select(e.c.id, e.c.duplicate_of)
        .join(r, r.c.id == e.c.raw_item_id)
        .where(r.c.source_id == source_id, e.c.is_mock.is_(is_mock),
               r.c.event_time.between(event_time - window, event_time + window),
               func.ST_DWithin(e.c.location, geog_point(point.lat, point.lon), radius_m))
        .order_by(r.c.event_time, e.c.id).limit(1)
    )).mappings().first()
    if not row:
        return DuplicateInfo()
    return DuplicateInfo(duplicate_of=_root(row), method="nearby_detection", independent=False)


async def find_same_quake(
    conn: Conn,
    *,
    source_id: str,
    quake_sources: list[str],
    point: GeoPoint,
    event_time: datetime,
    is_mock: bool,
    magnitude: float | None = None,
) -> DuplicateInfo:
    """The same earthquake already stored from ANOTHER earthquake agency, if any (review
    11 Dec 2026): magnitudes within SAME_QUAKE_MAG_DIFF (an aftershock is its own quake), the
    closest in time first, and each agency gives a quake at most one copy. The caller passes
    only agencies with the same public-display permission, so a shown copy is never hidden
    behind one that may not be shown."""
    others = [s for s in quake_sources if s != source_id]
    if not others:
        return DuplicateInfo()
    e, r = t.events, t.raw_items
    e2, r2 = t.events.alias("copy_e"), t.raw_items.alias("copy_r")
    window = timedelta(seconds=SAME_QUAKE_SECONDS)
    mag = e.c.extra["magnitude"].as_float()
    conds = [r.c.source_id.in_(others), e.c.is_mock.is_(is_mock),
             r.c.event_time.between(event_time - window, event_time + window),
             func.ST_DWithin(e.c.location, geog_point(point.lat, point.lon),
                             SAME_QUAKE_RADIUS_M),
             ~exists().where(e2.c.duplicate_of == e.c.id, r2.c.id == e2.c.raw_item_id,
                             r2.c.source_id == source_id)]
    if magnitude is not None:
        conds.append(or_(mag.is_(None),
                         func.abs(mag - float(magnitude)) <= SAME_QUAKE_MAG_DIFF))
    row = (await conn.execute(
        select(e.c.id, e.c.duplicate_of)
        .join(r, r.c.id == e.c.raw_item_id)
        .where(*conds)
        .order_by(func.abs(func.extract("epoch", r.c.event_time - event_time)), e.c.id)
        .limit(1)
    )).mappings().first()
    if not row:
        return DuplicateInfo()
    return DuplicateInfo(duplicate_of=_root(row), method="same_quake", independent=False)
