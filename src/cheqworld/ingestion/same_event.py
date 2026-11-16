"""'Possibly the same event' links between reports (step 8C, no model).

Two reports are linked when they are close in place (DUPLICATE_RADIUS_M, 5 km) and time
(DUPLICATE_WINDOW_HOURS, 48 h) AND share a hazard category (keyword rules or the category
model). Tested 16 Nov 2026 against a multilingual embedding model (multilingual-e5-small): the
model added nothing over place + time + shared category, so no model is used (docs/MODELS.md).

Advisory only: the link is shown to moderators (event.extra["possible_same_events"] and an info
signal). Nothing is hidden, merged, counted as corroboration or published because of it.
"""

from datetime import datetime, timedelta

from sqlalchemy import func, select

from cheqworld.core.enums import SourceType
from cheqworld.db import Conn
from cheqworld.db import tables as t
from cheqworld.db.types import geog_point
from cheqworld.schemas.common import GeoPoint

# Reports from people and news. Official warnings are linked as CAP chains and satellite
# detections are grouped by place and time already.
LINKABLE_SOURCES = (SourceType.USER_REPORT.value, SourceType.PUBLISHER.value,
                    SourceType.UNVERIFIED_SOCIAL.value)
MAX_LINKS = 5


async def find_possible_same_events(conn: Conn, *, point: GeoPoint, received_at: datetime,
                                    labels: set[str], is_mock: bool, window_hours: float,
                                    radius_m: float) -> list[dict]:
    """Earlier events near `point` within the window that share a hazard category, newest
    first (at most MAX_LINKS). Only original events are linked, never their duplicates."""
    if not labels:
        return []
    e, r, c = t.events, t.raw_items, t.event_categories
    here = geog_point(point.lat, point.lon)
    rows = await conn.execute(
        select(e.c.id, r.c.received_at,
               func.array_agg(func.distinct(c.c.label)).label("shared"),
               func.ST_Distance(e.c.location, here).label("distance_m"))
        .join(r, r.c.id == e.c.raw_item_id)
        .join(c, c.c.event_id == e.c.id)
        .where(e.c.is_mock.is_(is_mock), e.c.duplicate_of.is_(None),
               r.c.source_type.in_(LINKABLE_SOURCES),
               r.c.received_at >= received_at - timedelta(hours=window_hours),
               r.c.received_at <= received_at,
               func.ST_DWithin(e.c.location, here, radius_m),
               c.c.label.in_(sorted(labels)))
        .group_by(e.c.id, r.c.received_at, e.c.location)
        .order_by(r.c.received_at.desc())
        .limit(MAX_LINKS))
    return [{"event_id": row.id, "shared_categories": sorted(row.shared),
             "distance_m": round(float(row.distance_m)),
             "hours_apart": round((received_at - row.received_at).total_seconds() / 3600, 1)}
            for row in rows]
