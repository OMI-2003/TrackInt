"""Known hazards for the journey planner (2 Dec 2026).

Built from the public map's own items (`current_alerts`), so a route sees exactly what the
public sees: report places are already rounded to about 1 km and feed items carry their public
titles only. A hazard is ROUTED AROUND only when it comes from a report (moderator-confirmed or
UNVERIFIED) and one of its categories can block a road (config/routing.yaml); everything else -
and every official warning, satellite fire, earthquake and news item - is only shown."""

import math
from dataclasses import dataclass, field
from typing import Any

from cheqworld.alerts.service import current_alerts
from cheqworld.config import Settings
from cheqworld.config_files import AlertRules, RoutingRules
from cheqworld.core.geo import point_to_polyline_m

REPORT_KINDS = {"moderated_incident": True, "unverified_report": False}   # kind -> confirmed
SIDES = 12
EARTH_M_PER_DEG_LAT = 111_320.0


@dataclass
class Hazard:
    id: str
    kind: str                 # moderated_incident / unverified_report / api_suggestion
    source_kind: str | None   # api suggestions: official_warning, satellite_fire, earthquake...
    categories: list[str]
    label: str
    title: str
    district: str | None
    place_name: str | None
    lat: float | None
    lon: float | None
    confirmed: bool
    official: bool
    route_around: bool
    radius_m: int = 0
    area: list[list[float]] | None = None


@dataclass
class Exclusions:
    rings: list[list[list[float]]] = field(default_factory=list)
    used: list[Hazard] = field(default_factory=list)
    inside_start: list[Hazard] = field(default_factory=list)
    inside_end: list[Hazard] = field(default_factory=list)
    dropped: list[Hazard] = field(default_factory=list)


def circle_polygon(lat: float, lon: float, radius_m: float,
                   sides: int = SIDES) -> list[list[float]]:
    """A closed ring of `sides` points around (lat, lon), [[lon, lat], ...]."""
    dlat = radius_m / EARTH_M_PER_DEG_LAT
    dlon = radius_m / (EARTH_M_PER_DEG_LAT * math.cos(math.radians(lat)))
    ring = [[round(lon + dlon * math.cos(2 * math.pi * k / sides), 6),
             round(lat + dlat * math.sin(2 * math.pi * k / sides), 6)] for k in range(sides)]
    return [*ring, ring[0]]


def _perimeter(radius_m: float) -> float:
    return 2 * SIDES * radius_m * math.sin(math.pi / SIDES)


def hazard_from_item(item: dict[str, Any], routing: RoutingRules) -> Hazard | None:
    """One public map item -> a Hazard; None for past events (never routed or shown)."""
    if str(item.get("timing") or "") == "POST":
        return None
    point = item.get("location")   # GeoJSON dict (reports) or GeoPoint (API suggestions)
    if point is None:
        lon, lat = None, None
    else:
        lon, lat = point["coordinates"] if isinstance(point, dict) else point.coordinates
    kind = str(item["kind"])
    cats = list(item.get("categories") or [])
    from_report = kind in REPORT_KINDS
    radius = max((routing.route_around[c] for c in cats if c in routing.route_around),
                 default=0)
    route_around = from_report and radius > 0 and lat is not None
    h = Hazard(id=str(item["id"]), kind=kind, source_kind=item.get("source_kind"),
               categories=cats, label=str(item.get("label") or ""),
               title=str(item.get("title") or ""), district=item.get("district"),
               place_name=item.get("place_name"), lat=lat, lon=lon,
               confirmed=REPORT_KINDS.get(kind, False),
               official=item.get("source_kind") == "official_warning",
               route_around=route_around)
    if route_around:
        h.radius_m = radius + routing.rounding_margin_m
        h.area = circle_polygon(lat, lon, h.radius_m)
    return h


async def known_hazards(conn, settings: Settings, rules: AlertRules, registry: dict,
                        routing: RoutingRules, *, lang: str | None = None) -> list[Hazard]:
    """Every hazard on the public map right now (same filters as the map)."""
    feed = await current_alerts(conn, settings, rules, registry, limit=500, lang=lang)
    return [h for h in (hazard_from_item(i, routing) for i in feed["alerts"]) if h]


def _covers(h: Hazard, point: tuple[float, float]) -> bool:
    from cheqworld.core.geo import haversine_m
    return haversine_m(h.lat, h.lon, point[0], point[1]) <= h.radius_m


def exclusion_set(hazards: list[Hazard], *, include_unverified: bool,
                  origin: tuple[float, float], dest: tuple[float, float],
                  max_perimeter_m: float, max_vertices: int = 100,
                  near: list[list[float]] | None = None) -> Exclusions:
    """The areas a suggested route must avoid. An area holding the start or end is never
    excluded (the trip cannot avoid it; the caller warns instead). Over Valhalla's limits (total
    border length, total corner points) the areas farthest from `near` (the direct route; else
    the straight trip line) are dropped first and only shown."""
    out = Exclusions()
    line = near or [[origin[1], origin[0]], [dest[1], dest[0]]]
    chosen = []
    for h in hazards:
        if not h.route_around or (not h.confirmed and not include_unverified):
            continue
        at_start, at_end = _covers(h, origin), _covers(h, dest)
        if at_start:
            out.inside_start.append(h)
        if at_end:
            out.inside_end.append(h)
        if not (at_start or at_end):
            chosen.append(h)
    chosen.sort(key=lambda h: point_to_polyline_m(h.lat, h.lon, line))
    total, corners = 0.0, 0
    for h in chosen:
        size = _perimeter(h.radius_m)
        if total + size > max_perimeter_m or corners + len(h.area) > max_vertices:
            out.dropped.append(h)
            continue
        total += size
        corners += len(h.area)
        out.used.append(h)
        out.rings.append(h.area)
    out.used.sort(key=lambda h: hazards.index(h))
    out.rings = [h.area for h in out.used]
    return out
