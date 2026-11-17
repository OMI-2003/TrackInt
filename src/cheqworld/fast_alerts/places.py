"""Small lookups shared by the fast-alert code."""

from sqlalchemy import func, select

from cheqworld.db import Conn
from cheqworld.db import tables as t
from cheqworld.db.types import geog_point
from cheqworld.schemas.common import GeoPoint

SETTLEMENTS = ("city", "town", "village", "hamlet", "suburb", "locality")


async def nearest_place(conn: Conn, point: GeoPoint, max_m: float = 10_000) -> str | None:
    """Name of the nearest settlement within max_m (real map data before MOCK towns)."""
    p = t.places
    here = geog_point(point.lat, point.lon)
    return (await conn.execute(
        select(p.c.name)
        .where(p.c.kind.in_(SETTLEMENTS), func.ST_DWithin(p.c.location, here, max_m))
        .order_by(p.c.is_mock, func.ST_Distance(p.c.location, here))
        .limit(1))).scalar_one_or_none()


async def sender_key(conn: Conn, raw_item_id: str) -> str:
    """The report's anonymous sender (keyed hash), or 'raw:<id>' when none is stored (MOCK
    samples, or older than the sender-hash retention): then the report counts as its own."""
    rs = t.report_senders
    found = (await conn.execute(select(rs.c.sender_hash).where(
        rs.c.raw_item_id == raw_item_id))).scalar_one_or_none()
    return found or f"raw:{raw_item_id}"
