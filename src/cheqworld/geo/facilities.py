"""Nearby facilities (response feature) - PostGIS distance search + transparent ranking rules.

Never invents availability, capacity or response times.
"""

from typing import Any

from sqlalchemy import func, select

from cheqworld.db import Conn, mock_clause, repo
from cheqworld.db import tables as t
from cheqworld.db.types import geog_point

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
    conn: Conn,
    *,
    lat: float,
    lon: float,
    kinds: list[str] | None,
    radius_m: float,
    limit: int,
    mock_mode: bool,
) -> list[dict[str, Any]]:
    """PostGIS: ST_DWithin (GiST index) + ST_Distance on geography -> metres on the spheroid."""
    f = t.facilities
    here = geog_point(lat, lon)
    distance = func.ST_Distance(f.c.location, here).label("distance_m")
    query = (select(f, distance)
             .where(func.ST_DWithin(f.c.location, here, radius_m),
                    mock_clause(f.c.is_mock, mock_mode))
             .order_by(distance)
             .limit(limit * 3))
    if kinds:
        query = query.where(f.c.kind.in_(kinds))
    rows = []
    for r in (await conn.execute(query)).mappings():
        fac = repo.facility_from(r).model_dump()
        fac["distance_m"] = float(r["distance_m"])
        fac["availability"] = "unknown"
        fac["capacity"] = "unknown"
        rows.append(fac)
    return rank_facilities(rows, kinds)[:limit]
