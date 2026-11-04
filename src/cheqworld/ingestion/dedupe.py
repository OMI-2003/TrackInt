"""Duplicate detection: exact content hash, then near-duplicate text within time/space window.

The spatial filter uses PostGIS `ST_DWithin` on the events.location geography (GiST index).
An optional semantic-similarity model can be plugged in later (models_ai.register); it is
disabled until a specific pretrained model is approved and downloaded.
"""

from datetime import datetime, timedelta

from sqlalchemy import func, select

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
) -> DuplicateInfo:
    e = t.events
    exact = (await conn.execute(
        select(e.c.id, e.c.duplicate_of)
        .where(e.c.content_hash == content_hash, e.c.is_mock.is_(is_mock))
        .order_by(e.c.created_at).limit(1)
    )).mappings().first()
    if exact:
        return DuplicateInfo(duplicate_of=_root(exact), method="exact_hash", similarity=1.0,
                             independent=False)

    if len(cleaned_text) < 20:  # too short for meaningful text similarity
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
