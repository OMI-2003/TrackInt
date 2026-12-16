"""Plan a journey (Omar, 2 Dec 2026): "my work should be to suggest the best possible way around;
now it's their wish to continue with their wish." 16 Dec 2026: "2 routes, one fast and one keeping
the alerts in mind"; travel by car, bike (motorbike / scooter) or on foot.

The traveller always gets a choice, never an order:
- the FASTEST route for the travel mode, with every known hazard on it, and
- the route with the FEWEST KNOWN HAZARDS (never called "safe"): the candidate with the lowest
  hazard score among the fastest, the engine's alternatives and routes asked with avoid areas
  (step-down: every avoidable hazard -> road-blocking reports -> confirmed road blocks only).
  When no other route has fewer known hazards, one route is returned ("Fastest and fewest").
Nothing is treated as true: an avoided UNVERIFIED report is only a suggestion. Valhalla does the
avoiding; without it car and bike fall back to OSRM (hazards only listed). Trips are not stored.
"""

import math
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text

from cheqworld.config import Settings
from cheqworld.config_files import AlertRules, FewerHazardsRules, RoutingRules
from cheqworld.core.geo import haversine_m, point_to_polyline_m
from cheqworld.db import Conn
from cheqworld.geo.routing import (
    FAR_FROM_ROAD_M,
    MAX_SNAP_M,
    NoRouteFound,
    RoutingUnavailable,
    osrm_routes,
)
from cheqworld.journeys.hazards import (
    REPORT_KINDS,
    SIDES,
    Exclusions,
    Hazard,
    exclusion_set,
    known_hazards,
)
from cheqworld.journeys.valhalla import TripTooLong, valhalla_routes, valhalla_walk

Point = tuple[float, float]   # (lat, lon)
SAME_ROAD_M = 150.0           # two routes this close everywhere are the same road
MAX_NAMED = 3


SAMPLE_M = 1_000.0


def sample_points(coords: list[list[float]], step_m: float = SAMPLE_M) -> list[list[float]]:
    """About one point every `step_m` along the line (interpolated on long straight parts),
    always with the first and last point."""
    if not coords:
        return []
    out, carry = [coords[0]], 0.0
    for (x0, y0), (x1, y1) in zip(coords, coords[1:], strict=False):
        seg = haversine_m(y0, x0, y1, x1)
        pos = step_m - carry
        while pos <= seg:
            f = pos / seg
            out.append([x0 + (x1 - x0) * f, y0 + (y1 - y0) * f])
            pos += step_m
        carry = (carry + seg) % step_m if seg else carry
    if out[-1] != coords[-1]:
        out.append(coords[-1])
    return out


async def route_districts(conn: Conn, coords: list[list[float]]) -> list[tuple[str, float]]:
    """Districts the route runs through with their share of its length (0..1), from about one
    sample point per km (live check 2 Dec 2026: cutting the full line took 54 s)."""
    pts = sample_points(coords)
    if not pts:
        return []
    rows = (await conn.execute(text("""
        SELECT b.name, count(*) AS n FROM admin_boundaries b
        JOIN unnest(CAST(:lons AS float8[]), CAST(:lats AS float8[])) AS p(lon, lat)
          ON ST_Covers(b.area::geometry, ST_SetSRID(ST_MakePoint(p.lon, p.lat), 4326))
        WHERE b.admin_level = 5 GROUP BY b.name
    """), {"lons": [p[0] for p in pts], "lats": [p[1] for p in pts]})).all()
    total = sum(int(r.n) for r in rows) or 1
    return [(r.name, int(r.n) / total) for r in rows]


async def _district_names(conn: Conn, names: set[str], lang: str | None) -> dict[str, str]:
    """District names in the page language (Hindi from the boundaries' name:hi)."""
    if lang != "hi" or not names:
        return {}
    rows = (await conn.execute(text(
        "SELECT name, name_hi FROM admin_boundaries WHERE admin_level = 5 AND name = ANY(:n)"),
        {"n": sorted(names)})).all()
    return {r.name: r.name_hi for r in rows if r.name_hi}


def _time(route: dict, districts: list[tuple[str, float]], routing: RoutingRules,
          mode: str = "car") -> dict[str, int]:
    """Time range for the travel mode, weighted by the route's share in hill districts. No
    district data = treated as hills (most roads here are; better too long than too short).
    Car / bike: engine time x factor; walk: distance / walking speed (16 Dec 2026)."""
    m = routing.modes[mode]
    hill = sum(share for name, share in districts if name in routing.hill_districts) \
        if districts else 1.0
    if m.speed_kmh_hill and m.speed_kmh_plains:
        km = route["distance_m"] / 1000.0

        def hours(i: int) -> float:
            return km * (hill / m.speed_kmh_hill[i] + (1 - hill) / m.speed_kmh_plains[i])
        lo, hi = hours(1) * 3600, hours(0) * 3600            # fast speed = shortest time
    else:
        fh, fp = m.time_factor_hill, m.time_factor_plains
        lo = route["duration_s"] * (hill * fh[0] + (1 - hill) * fp[0])
        hi = route["duration_s"] * (hill * fh[1] + (1 - hill) * fp[1])
    return {"min_s": int(round(lo / 60) * 60), "max_s": int(round(hi / 60) * 60)}


def _along_m(coords: list[list[float]], lat: float, lon: float) -> int:
    """Rough distance from the start along the route to the point nearest the hazard."""
    best, run, best_run = float("inf"), 0.0, 0.0
    for i, (x, y) in enumerate(coords):
        if i:
            px, py = coords[i - 1]
            run += haversine_m(py, px, y, x)
        d = haversine_m(lat, lon, y, x)
        if d < best:
            best, best_run = d, run
    return int(round(best_run))


def _name(h: Hazard, routing: RoutingRules, lang: str) -> str:
    key = {"moderated_incident": "labels_confirmed",
           "unverified_report": "labels_unverified"}.get(h.kind)
    if key is None:
        return h.title
    label = routing.text(key, lang)
    # A title that already says it ("UNVERIFIED: ...") gets no second label (bug C, 14 Dec 2026).
    return h.title if label.casefold() in h.title.casefold() else f"{h.title} ({label})"


def _names(hazards: list[Hazard], routing: RoutingRules, lang: str) -> str:
    return ", ".join(_name(h, routing, lang) for h in hazards[:MAX_NAMED])


def _box(coords: list[list[float]], margin_m: float) -> tuple[float, float, float, float]:
    """Bounding box of a route widened by `margin_m` (degrees; generous in longitude)."""
    dlat = margin_m / 111_320.0
    dlon = dlat * 1.3          # cos(latitude) >= 0.77 in and around Uttarakhand
    lons, lats = [c[0] for c in coords], [c[1] for c in coords]
    return (min(lons) - dlon, min(lats) - dlat, max(lons) + dlon, max(lats) + dlat)


def _in_box(h: Hazard, box: tuple[float, float, float, float]) -> bool:
    """Cheap first check (review 2 Dec 2026): a long hill route has ~7,600 points, so hazards
    far from it are skipped before any distance is measured."""
    return h.lat is not None and box[0] <= h.lon <= box[2] and box[1] <= h.lat <= box[3]


BOX_MARGIN_M = 5_000.0


def _on_route(h: Hazard, coords: list[list[float]], settings: Settings,
              box: tuple[float, float, float, float] | None = None) -> float | None:
    if h.lat is None or (box is not None and not _in_box(h, box)):
        return None
    d = point_to_polyline_m(h.lat, h.lon, coords)
    return d if d <= max(settings.route_hazard_buffer_m, h.radius_m) else None


# The avoid polygon's corners lie on the circle, its edges at r x cos(pi/12): a road Valhalla
# was allowed to use just outside the polygon must not count as entering it (review #8).
APOTHEM = math.cos(math.pi / SIDES)


def _counts(h: Hazard, distance: float, settings: Settings) -> bool:
    """Does a hazard listed along a route count for its score? An avoid area counts only when
    the route enters it (a route that skirts it has avoided it); anything else within the
    listing distance."""
    return distance <= (h.radius_m * APOTHEM if h.avoid else settings.route_hazard_buffer_m)


def _weight(h: Hazard, fewer: FewerHazardsRules) -> float:
    key = h.kind if h.kind in REPORT_KINDS else (h.source_kind or "other")
    base = fewer.weights.get(key, fewer.weights.get("other", 1.0))
    if h.verified and h.kind not in REPORT_KINDS:   # verified feed item (16 Dec 2026)
        base *= fewer.verified_factor
    return base * fewer.severity.get(h.severity or "", 1.0)


def _district_of(h: Hazard, names: set[str]) -> str | None:
    """The route district an official warning is for. IMD pins carry no district: the route
    district named in the title / place (bug A, browser check 14 Dec 2026)."""
    if h.district in names:
        return h.district
    words = f"{h.title} {h.place_name or ''}"
    return next((d for d in sorted(names) if d in words), None)


@dataclass
class _Scored:
    route: dict
    near: list[tuple[float, Hazard]]      # listed along the route (distance, hazard)
    counted: list[Hazard]                 # count for the score
    blocking: list[Hazard]                # road-blocking reports on the road (not at the ends)
    score: float
    in_district: list[Hazard]             # official warnings for districts it enters (unlisted)
    entered: set[str]                     # districts it enters

    @property
    def rank(self) -> tuple[bool, float]:
        """Lower is better: passing a CONFIRMED road block first (review #1), then the score."""
        return (any(h.confirmed for h in self.blocking), round(self.score, 6))


def _same_road(a: list[list[float]], b: list[list[float]]) -> bool:
    def inside(x: list[list[float]], y: list[list[float]]) -> bool:
        step = max(1, len(x) // 50)
        return all(point_to_polyline_m(lat, lon, y) <= SAME_ROAD_M for lon, lat in x[::step])
    return inside(a, b) and inside(b, a)


def _hazard_out(h: Hazard, coords: list[list[float]], distance: float | None) -> dict[str, Any]:
    return {"id": h.id, "kind": h.kind, "source_kind": h.source_kind, "label": h.label,
            "title": h.title, "categories": h.categories, "district": h.district,
            "confirmed": h.confirmed, "route_around": h.route_around,
            "avoid_radius_m": h.radius_m or None,
            "point": None if h.lat is None else {"type": "Point",
                                                 "coordinates": [h.lon, h.lat]},
            "distance_from_route_m": None if distance is None else int(round(distance)),
            "distance_from_start_m": None if h.lat is None else _along_m(coords, h.lat, h.lon)}


def _snap_check(routes: list[dict], origin: Point, dest: Point) -> dict[str, str]:
    """Like OSRM: points far from any road get a warning; very far = outside the map.
    Returns {"start" | "end": warning} (a walking part replaces its warning, 16 Dec 2026)."""
    if not routes or not routes[0]["coords"]:
        return {}
    coords = routes[0]["coords"]
    warnings = {}
    for part, label, (lat, lon), (rlon, rlat) in (("start", "origin", origin, coords[0]),
                                                 ("end", "destination", dest, coords[-1])):
        moved = haversine_m(lat, lon, rlat, rlon)
        if moved > MAX_SNAP_M:
            raise NoRouteFound(f"No road route found: the {label} is outside the routing map "
                               "area (far from any mapped road in and around Uttarakhand).")
        if moved > FAR_FROM_ROAD_M:
            warnings[part] = (f"The {label} is about {moved / 1000:.1f} km from the nearest "
                              "mapped road; the route starts/ends at that road point.")
    return warnings


# ------------------------------------------------------------- treks (16 Dec 2026)
ROAD_PLACE_M = 3_000.0


async def _road_place(conn: Conn, lat: float, lon: float, lang: str) -> str | None:
    """Nearest village or town to a road point (a trailhead like Gaurikund), in Hindi when OSM
    has a Hindi name. Never a search-only place (a temple, a city outside Uttarakhand)."""
    from cheqworld.fast_alerts.places import SETTLEMENTS
    from cheqworld.journeys.places import DEVANAGARI, plain_name

    row = (await conn.execute(text("""
        SELECT name, alt_names FROM places
        WHERE NOT search_only AND NOT is_mock AND kind = ANY(:kinds)
          AND ST_DWithin(location, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography, :m)
        ORDER BY ST_Distance(location, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography)
        LIMIT 1"""), {"lat": lat, "lon": lon, "m": ROAD_PLACE_M,
                       "kinds": list(SETTLEMENTS)})).first()
    if row is None:
        return None
    if lang == "hi":
        hindi = next((n for n in (row.alt_names or []) if DEVANAGARI.search(n)), None)
        if hindi:
            return hindi
    return plain_name(row.name)


def _walk_time(distance_m: float, routing: RoutingRules) -> dict[str, int]:
    slow, fast = routing.walk_speed_kmh
    km = distance_m / 1000.0
    return {"min_s": int(round(km / fast * 3600)), "max_s": int(round(km / slow * 3600))}


def _time_words(t: dict[str, int], routing: RoutingRules, lang: str) -> str:
    """"5-7 h" / "30-45 min" (rounded: a walking time is a rough guide)."""
    def up(x: float) -> int:                 # 2.5 -> 3 (round() would give 2)
        return int(x + 0.5)
    if t["max_s"] < 5400:
        a, b = (max(5, up(t[k] / 300) * 5) for k in ("min_s", "max_s"))
        return routing.text("minutes", lang, n=str(a) if a == b else f"{a}-{b}")
    a, b = max(1, up(t["min_s"] / 3600)), max(1, up(t["max_s"] / 3600))
    return routing.text("hours", lang, n=str(a) if a == b else f"{a}-{b}")


async def _walks(conn: Conn, settings: Settings, routing: RoutingRules, hazards: list[Hazard],
                 road: list[list[float]], origin: Point, dest: Point, lang: str,
                 snap: dict[str, str]) -> tuple[list[dict[str, Any]], list[str]]:
    """The walking part at each end that is far from the road (Kedarnath from Gaurikund):
    Valhalla's path on foot, timed with routing.walk_speed_kmh. Hazards near the path are
    listed (never routed around on foot). Returns (walks, warnings); a side without a usable
    path keeps its "km from the nearest mapped road" warning."""
    walks, warnings = [], []
    sides = (("start", origin, (road[0][1], road[0][0])),
             ("end", dest, (road[-1][1], road[-1][0])))
    for part, point, road_pt in sides:
        if haversine_m(*point, *road_pt) <= routing.walk_min_gap_m:
            if part in snap:
                warnings.append(snap[part])
            continue
        a, b = (point, road_pt) if part == "start" else (road_pt, point)
        try:
            path = await valhalla_walk(settings, a, b,
                                       max_hiking_difficulty=routing.walk_max_hiking_difficulty)
        except (NoRouteFound, RoutingUnavailable):
            path = None
        if path is None or not path["coords"] or path["distance_m"] > routing.walk_max_km * 1000:
            if part in snap:
                warnings.append(snap[part])
            continue
        coords = path["coords"]
        reach = coords[0] if part == "start" else coords[-1]
        short = haversine_m(point[0], point[1], reach[1], reach[0])
        if short > routing.walk_min_gap_m:
            warnings.append(routing.text("walk_short", lang, km=f"{short / 1000:.1f}",
                                         label=routing.text(f"walk_label_{part}", lang)))
        t = _walk_time(path["distance_m"], routing)
        place = await _road_place(conn, road_pt[0], road_pt[1], lang)
        box = _box(coords, max(BOX_MARGIN_M, settings.route_hazard_buffer_m))
        near = sorted(((d, h) for h in hazards
                       if (d := _on_route(h, coords, settings, box)) is not None),
                      key=lambda p: _along_m(coords, p[1].lat, p[1].lon))
        walks.append({
            "part": part, "distance_m": int(round(path["distance_m"])), "time_estimate": t,
            "geometry": {"type": "LineString", "coordinates": coords},
            "road_point": {"lat": round(road_pt[0], 6), "lon": round(road_pt[1], 6)},
            "road_place": place,
            "hazards_on_walk": [_hazard_out(h, coords, d) for d, h in near],
            "text": routing.text(f"walk_{part}", lang,
                                 place=place or f"{road_pt[0]:.4f}, {road_pt[1]:.4f}",
                                 km=f"{path['distance_m'] / 1000:.1f}",
                                 time=_time_words(t, routing, lang))})
    return walks, warnings


class _Down:
    """Valhalla failed on a later call (limit error, timeout): keep the routes found so far."""


STEPS = ((True, False), (True, True), (False, True))   # (include_unverified, only_blocking)


async def plan_journey(conn: Conn, settings: Settings, rules: AlertRules, registry: dict,
                       routing: RoutingRules, origin: Point, dest: Point,
                       lang: str = "en", mode: str = "car") -> dict[str, Any]:
    m, fewer = routing.modes[mode], routing.fewer_hazards
    if m.max_km and haversine_m(*origin, *dest) > m.max_km * 1000:
        raise NoRouteFound(routing.text("too_far_on_foot", lang, km=f"{m.max_km:g}"))
    on_foot = m.costing == "pedestrian"
    options = ({"pedestrian": {"max_hiking_difficulty": routing.walk_max_hiking_difficulty}}
               if on_foot else None)

    async def engine_routes(exclude=(), alternates: int = 2) -> list[dict]:
        return await valhalla_routes(settings, origin, dest, exclude=exclude,
                                     alternates=alternates, costing=m.costing,
                                     costing_options=options)

    hazards = await known_hazards(conn, settings, rules, registry, routing, lang=lang)
    warnings: list[str] = []
    status, message = "ok", None
    try:
        direct = await engine_routes()
        engine = "valhalla"
    except TripTooLong:
        raise NoRouteFound(routing.text("too_long", lang)) from None
    except RoutingUnavailable:
        if on_foot:                         # OSRM here is car-only: no walking fallback
            raise RoutingUnavailable(routing.text("walk_needs_engine", lang)) from None
        osrm = await osrm_routes(settings, origin, dest, True)   # 503 if this fails too
        direct = [{"distance_m": float(r.get("distance") or 0.0),
                   "duration_s": float(r.get("duration") or 0.0),
                   "coords": r["geometry"]["coordinates"]} for r in osrm["routes"]]
        engine = "osrm"
    if not direct:
        raise NoRouteFound("No road route found.")
    districts_of: dict[int, list[tuple[str, float]]] = {}
    scored_of: dict[int, _Scored] = {}

    async def districts_for(route: dict) -> list[tuple[str, float]]:
        if id(route) not in districts_of:
            districts_of[id(route)] = await route_districts(conn, route["coords"])
        return districts_of[id(route)]

    def at_an_end(h: Hazard) -> bool:   # the trip cannot avoid it (review #2): warned instead
        return any(haversine_m(h.lat, h.lon, *p) <= h.radius_m for p in (origin, dest))

    async def scored(r: dict) -> _Scored:
        if id(r) in scored_of:
            return scored_of[id(r)]
        box = _box(r["coords"], max(BOX_MARGIN_M, settings.route_hazard_buffer_m))
        near = [(d, h) for h in hazards
                if (d := _on_route(h, r["coords"], settings, box)) is not None]
        counted = [h for d, h in near if _counts(h, d, settings)]
        blocking = [h for h in counted if h.route_around and not at_an_end(h)]
        # Official district warnings cover the whole district: once for a route that enters
        # it, however long it stays (live check 16 Dec 2026: by share, a 125 km detour won).
        entered = {name for name, _ in await districts_for(r)}
        listed = {h.id for _, h in near}
        in_district = [h for h in hazards
                       if h.official and h.id not in listed and _district_of(h, entered)]
        score = (sum(_weight(h, fewer) for h in counted + in_district)
                 + fewer.blocking_extra * len(blocking))
        scored_of[id(r)] = _Scored(r, near, counted, blocking, score, in_district, entered)
        return scored_of[id(r)]

    snap = _snap_check(direct, origin, dest)
    fastest = direct[0]
    candidates = list(direct)
    valhalla_down = tried = False       # failed on a later call: no walking path either
    if engine == "osrm":
        warnings += list(snap.values())
        warnings.append(routing.text("fallback", lang))
    else:
        fbox = _box(fastest["coords"], max(BOX_MARGIN_M, settings.route_hazard_buffer_m))
        big = _box(fastest["coords"], 200_000)
        pool = [h for h in hazards if h.avoid and _in_box(h, big)]
        on_fastest = [h for h in pool
                      if (d := _on_route(h, fastest["coords"], settings, fbox)) is not None
                      and _counts(h, d, settings)]
        if on_fastest:
            near = fastest["coords"][::max(1, len(fastest["coords"]) // 300)]
            asked: list[list[str]] = []
            for i, (unverified, only_blocking) in enumerate(STEPS):
                ex = exclusion_set(pool, include_unverified=unverified,
                                   only_blocking=only_blocking, origin=origin, dest=dest,
                                   max_perimeter_m=routing.max_exclude_perimeter_m,
                                   max_vertices=routing.max_exclude_vertices, near=near)
                if i == 0:
                    for key, group in (("start_inside", ex.inside_start),
                                       ("end_inside", ex.inside_end)):
                        if group:
                            warnings.append(routing.text(key, lang,
                                                         hazards=_names(group, routing, lang)))
                    on_road = [h for h in ex.dropped if h in on_fastest]   # review #7
                    if on_road:
                        warnings.append(routing.text("too_many_areas", lang,
                                                     hazards=_names(on_road, routing, lang)))
                ids = [h.id for h in ex.used]
                if not ex.rings or ids in asked:
                    continue
                asked.append(ids)
                tried = True
                got = await _try(engine_routes, ex)
                if got is _Down:
                    warnings.append(routing.text("fallback", lang))
                    valhalla_down = True
                    break
                if got is not None:
                    candidates.append(got)
                    if not (await scored(got)).rank[0]:   # still a confirmed block: step down
                        break

    scores = [await scored(r) for r in candidates]
    fast = scores[0]
    limit = None if fast.blocking else fewer.max_extra_time * fastest["duration_s"]
    better = [x for x in scores if x is not fast and x.rank < fast.rank]
    usable = [x for x in better if (limit is None or x.route["duration_s"] <= limit)
              and not _same_road(x.route["coords"], fastest["coords"])]
    best = min([fast, *usable], key=lambda x: (*x.rank, x.route["duration_s"]))
    two = best is not fast
    shown = best if two else fast
    # "Fastest and fewest" only after a real comparison (review #4): not with the OSRM
    # fallback, nor when Valhalla failed later, nor when a quieter route was set aside.
    compared = engine == "valhalla" and not valhalla_down and len(usable) == len(better)

    if engine == "valhalla" and not valhalla_down and shown.blocking:
        if any(h.confirmed for h in shown.blocking):
            status = "no_way_around"
            message = routing.text("no_way_around", lang, hazards=_names(
                sorted(shown.blocking, key=lambda h: not h.confirmed), routing, lang))
        elif tried:
            warnings.append(routing.text("unverified_not_avoided", lang,
                                         hazards=_names(shown.blocking, routing, lang)))

    picked = ([("fastest", fast, False), ("fewer_hazards", best, True)] if two
              else [("fastest", fast, compared)])
    out_routes = []
    route_districts_seen: set[str] = set()
    fastest_time = _time(fastest, await districts_for(fastest), routing, mode)
    for kind, x, fewest in picked:
        r = x.route
        districts = await districts_for(r)
        route_districts_seen |= {name for name, _ in districts}
        t = _time(r, districts, routing, mode)
        mine = {h.id for h in x.counted}
        # never "avoids" an official warning for a district it still enters (review #3)
        avoided = ([h for h in fast.counted if h.id not in mine
                    and not (h.official and _district_of(h, x.entered))]
                   if kind == "fewer_hazards" else [])
        gone = {h.id for h in avoided}
        on = sorted(((d, h) for d, h in x.near if h.id not in gone),
                    key=lambda p: _along_m(r["coords"], p[1].lat, p[1].lon))
        on_out = [_hazard_out(h, r["coords"], d) for d, h in on]
        minutes = round((t["min_s"] - fastest_time["min_s"]) / 60)
        if kind == "fewer_hazards":
            key = ("why_avoids" if avoided else "why_fewer") + ("" if minutes > 0 else "_short")
            values = {"minutes": str(minutes)} if minutes > 0 else {}
            if avoided:
                values["hazards"] = _names(avoided, routing, lang)
            why = routing.text(key, lang, **values)
        elif on:
            why = routing.text("why_passes", lang,
                               hazards=_names([h for _, h in on], routing, lang))
        else:
            why = routing.text("why_district" if x.in_district else "why_clear", lang)
        name_key = "fastest_fewest" if kind == "fastest" and fewest else kind
        out_routes.append({"kind": kind, "name": routing.text(name_key, lang),
                           "fewest_hazards": fewest,
                           "distance_m": round(r["distance_m"], 1),
                           "duration_engine_s": round(r["duration_s"]),
                           "time_estimate": t,
                           "geometry": {"type": "LineString", "coordinates": r["coords"]},
                           "hazards_count": len(on_out) + len(x.in_district),
                           "hazards_avoided": [_hazard_out(h, r["coords"], None)
                                               for h in avoided],
                           "hazards_on_route": on_out, "why": why})

    # Official warnings for a district the route passes: listed once. A district-wide warning
    # with a map point (IMD: the district's centre) counts too, unless it is already listed on
    # a route (browser check 14 Dec 2026).
    listed = {h["id"] for r in out_routes for h in r["hazards_on_route"]}
    matched = [(h, d) for h in hazards if h.official and h.id not in listed
               and (d := _district_of(h, route_districts_seen))]
    names = await _district_names(conn, {d for _, d in matched}, lang)
    district_warnings = [
        {"id": h.id, "title": h.title, "label": h.label, "district": d,
         "text": routing.text("district_warning", lang, district=names.get(d, d), title=h.title)}
        for h, d in matched]
    walks: list[dict[str, Any]] = []
    if engine == "valhalla" and (valhalla_down or on_foot):
        warnings[:0] = list(snap.values())     # (with OSRM they were added at the start)
    elif engine == "valhalla":                 # treks: the walking part after car / bike
        walks, walk_warnings = await _walks(conn, settings, routing, hazards, fastest["coords"],
                                            origin, dest, lang, snap)
        warnings[:0] = walk_warnings      # first, as the "far from the road" warning was
    result = {"notice": routing.text("notice", lang), "status": status, "engine": engine,
              "mode": mode, "warnings": warnings, "district_warnings": district_warnings,
              "routes": out_routes, "walks": walks}
    if message:
        result["message"] = message
    return result


async def _try(engine_routes, ex: Exclusions) -> dict | None | type[_Down]:
    try:
        return (await engine_routes(exclude=ex.rings, alternates=1))[0]
    except NoRouteFound:
        return None
    except RoutingUnavailable:
        return _Down
