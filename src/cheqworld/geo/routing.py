"""Route guidance (response feature): self-hosted OSRM + PostGIS hazard overlay.

OSRM stays a separate routing service; PostGIS only checks which known hazards lie within
ROUTE_HAZARD_BUFFER_M of the returned route line. A route is NEVER labelled safe. If OSRM is
not configured the API says so (HTTP 503).
"""

from typing import Any

import httpx
from sqlalchemy import func, select

from cheqworld.alerts.service import active_published_incidents, displayable_feed_filter
from cheqworld.config import Settings
from cheqworld.config_files import AlertRules
from cheqworld.db import Conn, repo
from cheqworld.db import tables as t
from cheqworld.db.types import geog_linestring

ROUTE_NOTICE = (
    "Route geometry from OSRM on OpenStreetMap data. Hazard flags come only from moderator-"
    "published incidents and permitted official/satellite items currently in CheqWorld. "
    "No flag does NOT mean the route is safe; road conditions may have changed. Check source "
    "freshness and official advisories before travelling."
)


class RoutingUnavailable(RuntimeError):
    pass


async def osrm_routes(settings: Settings, origin: tuple[float, float],
                      dest: tuple[float, float], alternatives: bool = True) -> list[dict]:
    if not settings.osrm_url:
        raise RoutingUnavailable("Routing is not configured (self-hosted OSRM not yet approved).")
    (olat, olon), (dlat, dlon) = origin, dest
    url = f"{settings.osrm_url.rstrip('/')}/route/v1/driving/{olon},{olat};{dlon},{dlat}"
    params = {"overview": "full", "geometries": "geojson",
              "alternatives": "true" if alternatives else "false"}
    try:
        async with httpx.AsyncClient(timeout=settings.http_timeout_s) as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPError as exc:
        raise RoutingUnavailable(f"OSRM request failed: {exc.__class__.__name__}") from exc
    if data.get("code") != "Ok":
        raise RoutingUnavailable(f"OSRM returned {data.get('code')}: {data.get('message')}")
    return data.get("routes", [])


async def hazards_near_route(conn: Conn, settings: Settings, rules: AlertRules,
                             coords: list[list[float]]) -> list[dict[str, Any]]:
    """Known hazards within the buffer of the route line, nearest first (PostGIS)."""
    line = geog_linestring(coords)
    buffer_m = settings.route_hazard_buffer_m
    hazards: list[dict[str, Any]] = []

    i = t.incidents
    inc_dist = func.ST_Distance(i.c.location, line).label("distance_m")
    q = (select(i.c.id, inc_dist)
         .where(active_published_incidents(settings), i.c.location.isnot(None),
                func.ST_DWithin(i.c.location, line, buffer_m)))
    dist_by_id = {r.id: float(r.distance_m) for r in await conn.execute(q)}
    for inc in await repo.load_incidents(conn, select(i).where(i.c.id.in_(list(dist_by_id)))):
        hazards.append({"kind": "moderated_incident", "id": inc.id, "title": inc.title,
                        "label": inc.publish_label, "categories": inc.categories,
                        "point": inc.location, "is_mock": inc.is_mock,
                        "distance_from_route_m": round(dist_by_id[inc.id])})

    e = t.events
    ev_dist = func.ST_Distance(e.c.location, line).label("distance_m")
    q = (select(e.c.id, ev_dist)
         .join(t.raw_items, t.raw_items.c.id == e.c.raw_item_id)
         .where(displayable_feed_filter(settings, rules), e.c.location.isnot(None),
                func.ST_DWithin(e.c.location, line, buffer_m)))
    dist_by_id = {r.id: float(r.distance_m) for r in await conn.execute(q)}
    for ev in await repo.load_events(conn,
                                     repo.events_select().where(e.c.id.in_(list(dist_by_id)))):
        hazards.append({"kind": ev.source.type, "id": ev.id, "title": ev.text.cleaned[:200],
                        "source": ev.source.name,
                        "categories": [c.label for c in ev.categories],
                        "point": ev.location.point, "is_mock": ev.is_mock,
                        "distance_from_route_m": round(dist_by_id[ev.id])})

    return sorted(hazards, key=lambda h: h["distance_from_route_m"])
