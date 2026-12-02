"""Route guidance (response feature): self-hosted OSRM + PostGIS hazard overlay.

OSRM stays a separate routing service; PostGIS only checks which known hazards lie within
ROUTE_HAZARD_BUFFER_M of the returned route line. A route is NEVER labelled safe. If OSRM is
not configured the API says so (HTTP 503).
"""

from typing import Any

import httpx
from sqlalchemy import func, select

from cheqworld.alerts.items import suggestion_item
from cheqworld.alerts.service import active_published_incidents, displayable_feed_filter
from cheqworld.config import Settings
from cheqworld.config_files import AlertRules, load_taxonomy
from cheqworld.core.geo import coarse_point, point_to_polyline_m
from cheqworld.db import Conn, repo
from cheqworld.db import tables as t
from cheqworld.db.types import geog_linestring

ROUTE_NOTICE = (
    "Route geometry from OSRM on OpenStreetMap data. Hazard flags come only from moderator-"
    "published incidents and permitted official/satellite items currently in CheqWorld. "
    "No flag does NOT mean the route is safe; road conditions may have changed. Check source "
    "freshness and official advisories before travelling. Travel times are estimates from road "
    "type and speed limits only: in hill areas real driving usually takes much longer."
)

# OSRM answers HTTP 400 with these codes when the request is fine but no route exists.
NO_ROUTE_CODES = {"NoRoute", "NoSegment", "NoMatch", "InvalidValue"}
# A start/end point further than this from the nearest road gets a warning in the response.
FAR_FROM_ROAD_M = 1_000.0
# OSRM snaps any point to the nearest road, even one 1,000 km away (e.g. a point in Mumbai snaps
# into Uttarakhand). Further than this from a mapped road = outside the map area: no route.
MAX_SNAP_M = 25_000.0


class RoutingUnavailable(RuntimeError):
    """The routing service is not configured or not reachable (HTTP 503)."""


class NoRouteFound(ValueError):
    """OSRM is running but found no road route between the points (HTTP 422)."""


async def osrm_routes(settings: Settings, origin: tuple[float, float],
                      dest: tuple[float, float], alternatives: bool = True,
                      client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """Ask OSRM for car routes. Returns {"routes": [...], "waypoints": [...]}."""
    if not settings.osrm_url:
        raise RoutingUnavailable("Routing is not configured (self-hosted OSRM not running).")
    (olat, olon), (dlat, dlon) = origin, dest
    url = f"{settings.osrm_url.rstrip('/')}/route/v1/driving/{olon},{olat};{dlon},{dlat}"
    params = {"overview": "full", "geometries": "geojson",
              "alternatives": "true" if alternatives else "false"}
    own_client = client is None
    client = client or httpx.AsyncClient(timeout=settings.http_timeout_s)
    try:
        resp = await client.get(url, params=params)
        data = resp.json() if resp.headers.get("content-type", "").startswith(
            "application/json") else {}
    except (httpx.HTTPError, ValueError) as exc:
        raise RoutingUnavailable(f"OSRM request failed: {exc.__class__.__name__}") from exc
    finally:
        if own_client:
            await client.aclose()
    code = data.get("code")
    if code in NO_ROUTE_CODES:
        raise NoRouteFound(f"No road route found ({code}). Both points must be on or near a road "
                           "inside the Uttarakhand map area.")
    if resp.status_code != 200 or code != "Ok":
        raise RoutingUnavailable(f"OSRM returned HTTP {resp.status_code}, code {code}")
    waypoints = data.get("waypoints", [])
    for label, wp in zip(("origin", "destination"), waypoints, strict=False):
        if float(wp.get("distance") or 0.0) > MAX_SNAP_M:
            raise NoRouteFound(f"No road route found: the {label} is outside the routing map "
                               f"area (more than {MAX_SNAP_M / 1000:.0f} km from any mapped road "
                               "in and around Uttarakhand).")
    return {"routes": data.get("routes", []), "waypoints": waypoints}


def waypoint_warnings(waypoints: list[dict]) -> list[str]:
    """Warn when OSRM had to move a start/end point far to reach the nearest road."""
    warnings = []
    for label, wp in zip(("origin", "destination"), waypoints, strict=False):
        moved = float(wp.get("distance") or 0.0)
        if moved > FAR_FROM_ROAD_M:
            warnings.append(f"The {label} is about {moved / 1000:.1f} km from the nearest mapped "
                            "road; the route starts/ends at that road point.")
    return warnings


# Rounding a place to about 1 km moves it at most ~0.8 km: incidents are first looked up this
# much wider, then checked and measured from the rounded point (see hazards_near_route).
ROUNDING_MARGIN_M = 1_000


async def hazards_near_route(conn: Conn, settings: Settings, rules: AlertRules,
                             coords: list[list[float]]) -> list[dict[str, Any]]:
    """Known hazards within the buffer of the route line, nearest first (PostGIS)."""
    line = geog_linestring(coords)
    buffer_m = settings.route_hazard_buffer_m
    hazards: list[dict[str, Any]] = []

    # Incidents: "near the route?" and the distance both use the place rounded to about 1 km,
    # exactly as the public sees it, so repeated route queries can never pin down a reporter's
    # exact place (bug audit 30 Nov 2026; one rounding, in Python, for every public output).
    i = t.incidents
    q = (select(i.c.id)
         .where(active_published_incidents(settings), i.c.location.isnot(None),
                func.ST_DWithin(i.c.location, line, buffer_m + ROUNDING_MARGIN_M)))
    ids = list((await conn.execute(q)).scalars())
    for inc in await repo.load_incidents(conn, select(i).where(i.c.id.in_(ids))):
        point = coarse_point(inc.location)
        lon, lat = point["coordinates"]
        distance = point_to_polyline_m(lat, lon, coords)
        if distance > buffer_m:
            continue
        hazards.append({"kind": "moderated_incident", "id": inc.id, "title": inc.title,
                        "label": inc.publish_label, "categories": inc.categories,
                        "point": point, "is_mock": inc.is_mock,
                        "distance_from_route_m": round(distance)})

    e = t.events
    ev_dist = func.ST_Distance(e.c.location, line).label("distance_m")
    q = (select(e.c.id, ev_dist)
         .join(t.raw_items, t.raw_items.c.id == e.c.raw_item_id)
         .where(displayable_feed_filter(settings, rules), e.c.location.isnot(None),
                func.ST_DWithin(e.c.location, line, buffer_m)))
    dist_by_id = {r.id: float(r.distance_m) for r in await conn.execute(q)}
    for ev in await repo.load_events(conn,
                                     repo.events_select().where(e.c.id.in_(list(dist_by_id)))):
        # The public pin's own title and categories (news: never the article's words).
        pin = suggestion_item(ev, rules, load_taxonomy(settings.config_dir), None)
        hazards.append({"kind": ev.source.type, "id": ev.id, "title": pin["title"],
                        "source": ev.source.name,
                        "categories": pin["categories"],
                        "point": ev.location.point, "is_mock": ev.is_mock,
                        "distance_from_route_m": round(dist_by_id[ev.id])})

    return sorted(hazards, key=lambda h: h["distance_from_route_m"])
