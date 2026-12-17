"""Known hazards for the journey planner (2 Dec 2026; avoid areas 16 Dec 2026).

Built from the public map's own items (`current_alerts`), so a route sees exactly what the
public sees: report places are already rounded to about 1 km and feed items carry their public
titles only.
- `route_around`: a report (moderator-confirmed or UNVERIFIED) whose category can BLOCK the road
  (config/routing.yaml route_around).
- `avoid`: a spot the fewest-known-hazards route keeps away from - every road-blocking report,
  any other report and feed spots such as satellite fires (routing.yaml fewer_hazards). Official
  warnings, earthquakes, news and international alerts are never avoid areas (not a spot on a
  road); they only count in a route's hazard score."""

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
    route_around: bool          # can block the road (road-blocking report)
    radius_m: int = 0           # avoid area radius (0 = not an avoid area)
    area: list[list[float]] | None = None
    avoid: bool = False         # an avoid area for the fewest-known-hazards route
    severity: str | None = None  # the map item's level: low / moderate / high / critical
    verified: bool = False       # the map item is Verified (16 Dec 2026)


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
    fewer = routing.fewer_hazards
    source_kind = item.get("source_kind")
    if lat is None:
        avoid_m = 0
    elif route_around:
        avoid_m = radius + routing.rounding_margin_m
    elif from_report:
        avoid_m = fewer.avoid_other_reports_m + routing.rounding_margin_m
    else:                       # feed spots (satellite fires) are exact: no rounding margin
        avoid_m = fewer.avoid_source_kinds.get(str(source_kind), 0)
    severity = item.get("severity")
    level = severity.get("level") if isinstance(severity, dict) else None
    h = Hazard(id=str(item["id"]), kind=kind, source_kind=item.get("source_kind"),
               categories=cats, label=str(item.get("label") or ""),
               title=str(item.get("title") or ""), district=item.get("district"),
               place_name=item.get("place_name"), lat=lat, lon=lon,
               confirmed=REPORT_KINDS.get(kind, False),
               official=item.get("source_kind") == "official_warning",
               route_around=route_around, avoid=avoid_m > 0,
               severity=str(level) if level else None,
               verified=item.get("verification") == "verified")
    if avoid_m > 0:
        h.radius_m = avoid_m
        h.area = circle_polygon(lat, lon, avoid_m)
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
                  near: list[list[float]] | None = None,
                  only_blocking: bool = False) -> Exclusions:
    """The areas a route must avoid: every avoid area, or only road-blocking reports
    (`only_blocking`); UNVERIFIED reports and feed spots only with `include_unverified`. An area
    holding the start or end is never excluded (the trip cannot avoid it; the caller warns
    instead). Over Valhalla's limits (total border length, total corner points) road-blocking
    reports are kept first, then the areas nearest `near` (the fastest route; else the straight
    trip line); the others are dropped and only shown."""
    out = Exclusions()
    line = near or [[origin[1], origin[0]], [dest[1], dest[0]]]
    chosen = []
    for h in hazards:
        if not h.avoid or (only_blocking and not h.route_around) \
                or (not h.confirmed and not include_unverified):
            continue
        at_start, at_end = _covers(h, origin), _covers(h, dest)
        if at_start:
            out.inside_start.append(h)
        if at_end:
            out.inside_end.append(h)
        if not (at_start or at_end):
            chosen.append(h)
    chosen.sort(key=lambda h: (not h.route_around, point_to_polyline_m(h.lat, h.lon, line)))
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
