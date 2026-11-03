"""Nearby facilities (response feature) - MongoDB $geoNear + transparent ranking rules.

Never invents availability, capacity or response times.
"""

from typing import Any

from cheqworld.db import Database, mock_filter

FACILITY_KINDS = {"hospital", "clinic", "police", "fire_station", "shelter", "pharmacy",
                  "assembly_point"}

DISTANCE_BUCKET_M = 500  # facilities within the same 500 m band are ordered by verified data


def rank_facilities(rows: list[dict[str, Any]], kind_order: list[str] | None) -> list[dict]:
    """Pure ranking rule: requested-kind priority, then distance band, then verified attributes,
    then exact distance. Returns rows with an explanation of the rank."""
    order = {k: i for i, k in enumerate(kind_order or [])}

    def key(r: dict[str, Any]):
        return (
            order.get(r.get("kind"), len(order)),
            int(r["distance_m"] // DISTANCE_BUCKET_M),
            -len(r.get("verified_attributes", [])),
            r["distance_m"],
        )

    ranked = sorted(rows, key=key)
    for i, r in enumerate(ranked, start=1):
        r["rank"] = i
        r["rank_reason"] = (
            f"kind={r.get('kind')}; straight-line {round(r['distance_m'])} m; "
            f"{len(r.get('verified_attributes', []))} verified attribute(s)"
        )
    return ranked


async def nearby_facilities(
    db: Database,
    *,
    lat: float,
    lon: float,
    kinds: list[str] | None,
    radius_m: float,
    limit: int,
    mock_mode: bool,
) -> list[dict[str, Any]]:
    query: dict[str, Any] = dict(mock_filter(mock_mode))
    if kinds:
        query["kind"] = {"$in": kinds}
    pipeline = [
        {"$geoNear": {
            "near": {"type": "Point", "coordinates": [lon, lat]},
            "distanceField": "distance_m",
            "maxDistance": radius_m,
            "query": query,
            "spherical": True,
        }},
        {"$limit": limit * 3},
    ]
    cursor = await db.facilities.aggregate(pipeline)
    rows = await cursor.to_list(None)
    for r in rows:
        r["id"] = r.pop("_id")
        r.setdefault("availability", "unknown")
        r.setdefault("capacity", "unknown")
    return rank_facilities(rows, kinds)[:limit]
