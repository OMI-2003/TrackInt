"""Valhalla routing client (journey planner, 2 Dec 2026).

Valhalla is a free, open-source routing engine run in Docker next to OSRM. Unlike OSRM, every
request can EXCLUDE areas (`exclude_polygons`), which is how a suggested route goes around a
reported landslide. Switched by VALHALLA_URL (empty = off). Errors map to the same exceptions as
the OSRM client: RoutingUnavailable (HTTP 503 / fall back) and NoRouteFound (HTTP 422)."""

from typing import Any

import httpx

from cheqworld.config import Settings
from cheqworld.geo.routing import NoRouteFound, RoutingUnavailable

# Valhalla error codes that mean "the request was fine but there is no road route".
NO_ROUTE_CODES = {170, 171, 442}  # locations not found / no road nearby / no path
TOO_LONG_CODE = 154               # "Path distance exceeds the max distance limit" (per costing)


class TripTooLong(NoRouteFound):
    """Longer than the engine allows for this travel mode (the planner words it EN / HI)."""


def decode_polyline6(shape: str) -> list[list[float]]:
    """Valhalla's shape (Google polyline, 6 decimals) -> [[lon, lat], ...]."""
    coords, index, lat, lon = [], 0, 0, 0
    while index < len(shape):
        deltas = []
        for _ in range(2):
            result, shift = 0, 0
            while True:
                b = ord(shape[index]) - 63
                index += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            deltas.append(~(result >> 1) if result & 1 else result >> 1)
        lat += deltas[0]
        lon += deltas[1]
        coords.append([lon / 1e6, lat / 1e6])
    return coords


def _route(trip: dict[str, Any]) -> dict[str, Any]:
    summary, legs = trip["summary"], trip["legs"]
    if not legs:
        raise KeyError("no legs")
    coords: list[list[float]] = []
    for leg in legs:
        part = decode_polyline6(leg["shape"])
        coords.extend(part[1:] if coords else part)
    return {"distance_m": round(float(summary["length"]) * 1000, 1),
            "duration_s": float(summary["time"]), "coords": coords}


async def valhalla_routes(settings: Settings, origin: tuple[float, float],
                          dest: tuple[float, float], *,
                          exclude: list[list[list[float]]] | tuple = (),
                          alternates: int = 2, costing: str = "auto",
                          costing_options: dict[str, Any] | None = None,
                          client: httpx.AsyncClient | None = None) -> list[dict[str, Any]]:
    """Routes from `origin` to `dest` ((lat, lon) each) for one travel mode (`costing`: auto,
    motorcycle, pedestrian) that avoid every `exclude` ring ([[lon, lat], ...]).
    Returns [{distance_m, duration_s, coords}], main route first."""
    if not settings.valhalla_url:
        raise RoutingUnavailable("Route-around is not configured (VALHALLA_URL is empty).")
    body: dict[str, Any] = {
        "locations": [{"lat": origin[0], "lon": origin[1]}, {"lat": dest[0], "lon": dest[1]}],
        "costing": costing, "alternates": alternates,
        "directions_options": {"units": "kilometers"}, "directions_type": "none"}
    if costing_options:
        body["costing_options"] = costing_options
    if exclude:
        body["exclude_polygons"] = [list(ring) for ring in exclude]
    data = await _post(settings, body, client)
    try:
        routes = [_route(data["trip"])]
        routes += [_route(alt["trip"]) for alt in data.get("alternates", [])]
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        raise RoutingUnavailable("Valhalla answered without a usable route.") from exc
    return routes


async def valhalla_walk(settings: Settings, origin: tuple[float, float],
                        dest: tuple[float, float], *, max_hiking_difficulty: int = 1,
                        client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """The walking path between a road point and a place off the road (treks, 16 Dec 2026:
    Gaurikund -> Kedarnath). Costing "pedestrian" on OSM paths. Returns {distance_m, duration_s,
    coords}; Valhalla's duration assumes flat ground (the planner uses its own walking speed)."""
    if not settings.valhalla_url:
        raise RoutingUnavailable("Route-around is not configured (VALHALLA_URL is empty).")
    body = {"locations": [{"lat": origin[0], "lon": origin[1]},
                          {"lat": dest[0], "lon": dest[1]}],
            "costing": "pedestrian", "directions_options": {"units": "kilometers"},
            "directions_type": "none",
            # OSM sac_scale: 1 hiking, 2 mountain, 3 demanding mountain; 4-6 alpine routes
            "costing_options": {"pedestrian": {"max_hiking_difficulty": max_hiking_difficulty}}}
    data = await _post(settings, body, client)
    try:
        return _route(data["trip"])
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        raise RoutingUnavailable("Valhalla answered without a usable path.") from exc


async def _post(settings: Settings, body: dict[str, Any],
                client: httpx.AsyncClient | None) -> dict[str, Any]:
    own_client = client is None
    client = client or httpx.AsyncClient(timeout=settings.http_timeout_s)
    try:
        resp = await client.post(f"{settings.valhalla_url.rstrip('/')}/route", json=body)
        data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise RoutingUnavailable(f"Valhalla request failed: {exc.__class__.__name__}") from exc
    finally:
        if own_client:
            await client.aclose()
    if not isinstance(data, dict):
        raise RoutingUnavailable("Valhalla answered without a route.")
    if data.get("error_code") in NO_ROUTE_CODES:
        raise NoRouteFound("No road route found. Both points must be on or near a road inside "
                           "the Uttarakhand map area.")
    if data.get("error_code") == TOO_LONG_CODE:
        raise TripTooLong("The trip is too long for the route engine in this travel mode.")
    if resp.status_code != 200:
        raise RoutingUnavailable(f"Valhalla returned HTTP {resp.status_code}.")
    return data
