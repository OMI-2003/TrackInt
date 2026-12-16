"""Small lookups shared by the fast-alert code."""

from sqlalchemy import func, select

from cheqworld.db import Conn
from cheqworld.db import tables as t
from cheqworld.db.types import geog_point
from cheqworld.schemas.common import GeoPoint

SETTLEMENTS = ("city", "town", "village", "hamlet", "suburb", "locality")


async def nearest_place(conn: Conn, point: GeoPoint, max_m: float = 10_000,
                        include_mock: bool = False) -> str | None:
    """Name of the nearest settlement within max_m. MOCK towns only for MOCK items (a real
    incident never gets a fictional place name); real map data first."""
    p = t.places
    here = geog_point(point.lat, point.lon)
    real_only = [] if include_mock else [p.c.is_mock.is_(False)]
    from cheqworld.journeys.places import plain_name

    name = (await conn.execute(
        select(p.c.name)
        .where(p.c.kind.in_(SETTLEMENTS), p.c.search_only.is_(False),
               func.ST_DWithin(p.c.location, here, max_m), *real_only)
        .order_by(p.c.is_mock, func.ST_Distance(p.c.location, here))
        .limit(1))).scalar_one_or_none()
    return plain_name(name) if name else None    # no OSM marks in titles (fix M, 14 Dec 2026)


UNKNOWN_SENDER = "unknown"


async def sender_key(conn: Conn, raw_item_id: str) -> str:
    """The report's anonymous sender (keyed hash). When none is stored: MOCK samples count as
    their own sender ('raw:<id>'); a real report gets the shared key 'unknown', so it can never
    be an independent second witness and shares one brake with every other unknown sender."""
    rs, r = t.report_senders, t.raw_items
    found = (await conn.execute(select(rs.c.sender_hash).where(
        rs.c.raw_item_id == raw_item_id))).scalar_one_or_none()
    if found:
        return found
    is_mock = (await conn.execute(select(r.c.is_mock).where(r.c.id == raw_item_id))
               ).scalar_one_or_none()
    return f"raw:{raw_item_id}" if is_mock else UNKNOWN_SENDER
