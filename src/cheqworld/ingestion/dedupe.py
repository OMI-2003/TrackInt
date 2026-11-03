"""Duplicate detection: exact content hash, then near-duplicate text within time/space window.

An optional semantic-similarity model can be plugged in later (models_ai.interfaces); it is
disabled until a specific pretrained model is approved and downloaded.
"""

from datetime import datetime, timedelta

from cheqworld.core.geo import EARTH_RADIUS_M
from cheqworld.core.text import jaccard, shingles
from cheqworld.db import Database
from cheqworld.schemas.common import GeoPoint
from cheqworld.schemas.records import DuplicateInfo


def best_near_duplicate(
    text: str, candidates: list[dict], threshold: float
) -> tuple[str, float] | None:
    """Pure function: return (event_id, similarity) of the most similar candidate >= threshold."""
    mine = shingles(text)
    best: tuple[str, float] | None = None
    for cand in candidates:
        sim = jaccard(mine, shingles(cand.get("text", {}).get("cleaned", "")))
        if sim >= threshold and (best is None or sim > best[1]):
            best = (cand["_id"], sim)
    return best


def _root(doc: dict) -> str:
    return (doc.get("duplicate") or {}).get("duplicate_of") or doc["_id"]


async def find_duplicate(
    db: Database,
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
    exact = await db.events.find_one({"content_hash": content_hash, "is_mock": is_mock})
    if exact:
        return DuplicateInfo(duplicate_of=_root(exact), method="exact_hash", similarity=1.0,
                             independent=False)

    if len(cleaned_text) < 20:  # too short for meaningful text similarity
        return DuplicateInfo()

    query: dict = {
        "is_mock": is_mock,
        "timestamps.received_at": {"$gte": received_at - timedelta(hours=window_hours)},
    }
    if point:
        query["location.point"] = {
            "$geoWithin": {"$centerSphere": [point.coordinates, radius_m / EARTH_RADIUS_M]}
        }
    projection = {"text.cleaned": 1, "duplicate": 1}
    candidates = await db.events.find(query, projection).limit(300).to_list(None)
    match = best_near_duplicate(cleaned_text, candidates, threshold)
    if match:
        source_doc = next(c for c in candidates if c["_id"] == match[0])
        return DuplicateInfo(duplicate_of=_root(source_doc), method="near_text",
                             similarity=round(match[1], 3), independent=False)
    return DuplicateInfo()
