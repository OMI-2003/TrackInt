"""Route guidance (response feature): self-hosted OSRM + hazard overlay from known items.

A route is NEVER labelled safe. If OSRM is not configured the API says so (HTTP 503).
"""

from typing import Any

import httpx

from cheqworld.config import Settings
from cheqworld.config_files import AlertRules
from cheqworld.core.enums import ACTIVE_STATES
from cheqworld.core.geo import bbox_of, point_to_polyline_m
from cheqworld.db import Database, mock_filter
from cheqworld.alerts.service import displayable_feed_query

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


def flag_hazards(coords: list[list[float]], hazards: list[dict], buffer_m: float) -> list[dict]:
    """Pure function: hazards whose point lies within `buffer_m` of the route line."""
    flagged = []
    for h in hazards:
        pt = h.get("point")
        if not pt:
            continue
        lon, lat = pt["coordinates"]
        dist = point_to_polyline_m(lat, lon, coords)
        if dist <= buffer_m:
            flagged.append({**h, "distance_from_route_m": round(dist)})
    return sorted(flagged, key=lambda h: h["distance_from_route_m"])


async def hazards_near(db: Database, settings: Settings, rules: AlertRules,
                       coords: list[list[float]]) -> list[dict]:
    lon_min, lat_min, lon_max, lat_max = bbox_of(coords, pad_m=settings.route_hazard_buffer_m)
    ring = [[lon_min, lat_min], [lon_max, lat_min], [lon_max, lat_max], [lon_min, lat_max],
            [lon_min, lat_min]]
    box = {"$geoWithin": {"$geometry": {"type": "Polygon", "coordinates": [ring]}}}
    hazards: list[dict[str, Any]] = []

    inc_q = {"published": True, "state": {"$in": [s.value for s in ACTIVE_STATES]},
             "location": box, **mock_filter(settings.mock_mode)}
    async for inc in db.incidents.find(inc_q):
        hazards.append({"kind": "moderated_incident", "id": inc["_id"], "title": inc["title"],
                        "label": inc.get("publish_label"), "categories": inc.get("categories"),
                        "point": inc["location"], "is_mock": inc.get("is_mock", False)})

    feed_q = {**displayable_feed_query(settings, rules), "location.point": box}
    async for ev in db.events.find(feed_q):
        hazards.append({"kind": ev["source"]["type"], "id": ev["_id"],
                        "title": ev["text"]["cleaned"][:200], "source": ev["source"]["name"],
                        "categories": [c["label"] for c in ev.get("categories", [])],
                        "point": ev["location"]["point"], "is_mock": ev.get("is_mock", False)})
    return hazards
