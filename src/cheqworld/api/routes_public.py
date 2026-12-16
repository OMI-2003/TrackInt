"""Public read endpoints for the website: alerts, nearby help, place lookup, routes, sources."""

from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select, text

from cheqworld.alerts.categories import category_list
from cheqworld.alerts.page import Gone, NotFound, alert_page
from cheqworld.alerts.service import current_alerts
from cheqworld.api.deps import DB, Registry, Rules, SettingsDep
from cheqworld.config_files import load_taxonomy
from cheqworld.core.text import nfc
from cheqworld.db import mock_clause, repo
from cheqworld.db import tables as t
from cheqworld.geo.boundaries import coverage_area
from cheqworld.geo.facilities import FACILITY_KINDS, nearby_facilities
from cheqworld.geo.routing import (
    ROUTE_NOTICE,
    NoRouteFound,
    RoutingUnavailable,
    hazards_near_route,
    osrm_routes,
    waypoint_warnings,
)
from cheqworld.risk.service import district_at, district_risk
from cheqworld.sources.service import source_statuses

router = APIRouter(prefix="/v1", tags=["public"])


Level = Literal["low", "moderate", "high", "critical"]
TopicId = Literal["weather", "land", "fire", "traffic", "infrastructure", "health", "security",
                  "other"]
Lang = Literal["en", "hi"]


@router.get("/alerts", summary="Current alerts with source freshness and coverage notice")
async def alerts(engine: DB, settings: SettingsDep, rules: Rules, registry: Registry,
                 lat: float | None = Query(None, ge=-90, le=90,
                                           description="With lon: distance + nearest first"),
                 lon: float | None = Query(None, ge=-180, le=180),
                 min_severity: Level | None = Query(
                     None, description="Only this level and above (the 'Alerts' tab = high)"),
                 topic: TopicId | None = Query(None, description="One of the 8 topics"),
                 lang: Lang | None = Query(
                     None, description="en or hi: one language (default: as before)")):
    if (lat is None) != (lon is None):
        raise HTTPException(422, "Give both lat and lon, or neither.")
    async with engine.connect() as conn:
        return await current_alerts(conn, settings, rules, registry, lat=lat, lon=lon,
                                    min_severity=min_severity, topic=topic, lang=lang)


@router.get("/alerts/{alert_id}", summary="One public alert with its timeline (any kind)")
async def alert_detail(alert_id: str, engine: DB, settings: SettingsDep, rules: Rules,
                       registry: Registry, lang: Lang | None = Query(None)):
    async with engine.connect() as conn:
        try:
            return await alert_page(conn, settings, rules, registry,
                                    load_taxonomy(settings.config_dir), alert_id, lang)
        except NotFound:
            raise HTTPException(404, "Alert not found.") from None
        except Gone:
            text = rules.unverified["gone_text"]
            raise HTTPException(410, text["hi"] if lang == "hi" else text["en"]) from None


@router.get("/sources", summary="Status and freshness of every data source")
async def sources(engine: DB, settings: SettingsDep, registry: Registry):
    async with engine.connect() as conn:
        return await source_statuses(conn, settings, registry)


@router.get("/categories", summary="Every category and topic, with English and Hindi names")
async def categories(settings: SettingsDep, rules: Rules):
    """The categories a report or alert can have (an item may have several, the most serious
    leads), each with its topic, names (en, hi) and default seriousness `level`; plus the 8
    topics and `max_per_item`. Built from the config files: a new category appears here
    without code changes."""
    return category_list(rules, load_taxonomy(settings.config_dir))


@router.get("/map/coverage", summary="Uttarakhand border and districts for the map")
async def map_coverage(engine: DB):
    """The area this service covers: the Uttarakhand border and its districts (EN/HI names) as
    simplified GeoJSON, the same lines the backend checks reports against (OpenStreetMap,
    approximate, not the official Survey of India lines). Reports inside are shown; within
    `border_margin_m` of the border a moderator decides first; outside are not shown. Show
    `attribution`. `state` is null when no boundaries are loaded."""
    async with engine.connect() as conn:
        return await coverage_area(conn)


@router.get("/conditions", summary="Forecast advisories: heavy rain, snow, wind, rising rivers")
async def forecast_conditions(engine: DB, settings: SettingsDep,
                              lang: str | None = Query(None, pattern="^(en|hi)$"),
                              district: str | None = Query(None, max_length=60)):
    """Forecast advisories (11 Dec 2026) from weather and river MODELS (Open-Meteo, Copernicus
    GloFAS), turned into `watch` / `warning` by fixed rules (config/conditions.yaml): IMD rain
    categories, snow, wind gusts, river flow against its own 30-day median. Each advisory gives
    its number, threshold, place (district HQ, hill town or river point), time window and
    source. A forecast, not an official warning, not checked by a moderator; show `notice`
    (no advisory does not mean safe) and each source's `attribution`. Only for sources in
    SOURCES_USE_PERMITTED; a run older than its limit is `stale` and gives no advisories."""
    from cheqworld.conditions.service import conditions
    async with engine.connect() as conn:
        return await conditions(conn, settings, lang, district)


@router.get("/risk/districts", summary="Rule-based risk level for every Uttarakhand district")
async def risk_districts(engine: DB, settings: SettingsDep, rules: Rules, registry: Registry,
                         lang: str | None = Query(None, pattern="^(en|hi)$",
                                                  description="en (default) or hi")):
    async with engine.connect() as conn:
        return await district_risk(conn, settings, rules, registry, lang)


@router.get("/risk/point", summary="Risk level of the district containing a point")
async def risk_point(engine: DB, settings: SettingsDep, rules: Rules, registry: Registry,
                     lat: float = Query(..., ge=-90, le=90),
                     lon: float = Query(..., ge=-180, le=180)):
    async with engine.connect() as conn:
        name = await district_at(conn, lat, lon)
        risk = await district_risk(conn, settings, rules, registry)
    district = next((d for d in risk["districts"] if d["district"] == name), None)
    return {"generated_at": risk["generated_at"], "notice": risk["notice"],
            "warnings": risk["warnings"], "district": district,
            "note": None if district else "This point is outside Uttarakhand (or the district "
                                          "boundaries are not loaded); no risk level."}


@router.get("/facilities/nearby", summary="Nearby hospitals, police, fire, shelters (response)")
async def facilities_nearby(
    engine: DB, settings: SettingsDep, rules: Rules,
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
    kinds: str | None = Query(None,
                              description=f"Comma list of: {', '.join(sorted(FACILITY_KINDS))}"),
    radius_m: float = Query(20_000, gt=0, le=100_000),
    limit: int = Query(10, ge=1, le=50),
):
    kind_list = [k.strip() for k in kinds.split(",")] if kinds else None
    if kind_list and (unknown := set(kind_list) - FACILITY_KINDS):
        raise HTTPException(422, f"Unknown facility kinds: {sorted(unknown)}")
    async with engine.connect() as conn:
        results = await nearby_facilities(conn, lat=lat, lon=lon, kinds=kind_list,
                                          radius_m=radius_m, limit=limit,
                                          mock_mode=settings.mock_mode)
    return {"notice": rules.facility_notice, "count": len(results), "facilities": results}


def _like_prefix(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return escaped + "%"


@router.get("/geo/resolve", summary="Resolve a place name using the gazetteer")
async def resolve_place(engine: DB, settings: SettingsDep,
                        q: str = Query(..., min_length=2, max_length=100),
                        limit: int = Query(10, le=50)):
    p = t.places
    name_match = text("EXISTS (SELECT 1 FROM unnest(places.names_lower) AS n "
                      "WHERE n LIKE :prefix ESCAPE '\\')") \
        .bindparams(prefix=_like_prefix(nfc(q.strip()).casefold()))
    query = (select(p).where(name_match, mock_clause(p.c.is_mock, settings.mock_mode))
             .order_by(p.c.name).limit(limit))
    async with engine.connect() as conn:
        rows = (await conn.execute(query)).mappings().all()
    candidates = []
    for r in rows:
        place = {k: v for k, v in r.items() if not k.startswith("source_")}
        place["source"] = repo.source_from(r)
        candidates.append(place)
    return {
        "query": q,
        "ambiguous": len(candidates) > 1,
        "candidates": candidates,
        "note": "Candidates come from the local gazetteer; verify before relying on them.",
    }


@router.get("/places/search", summary="Find a place or facility by name (journey planner)")
async def place_search(engine: DB, settings: SettingsDep,
                       q: str = Query(..., min_length=2, max_length=60),
                       limit: int = Query(8, ge=1, le=20)):
    """Villages, towns, facilities and landmarks (temples, lakes, peaks, stations, airports...)
    in Uttarakhand, plus towns, stations and airports on the way from Delhi / Chandigarh / western
    UP, by English, Hindi or a slightly misspelt name, from our own OpenStreetMap data (no
    outside service). The same place is shown once."""
    from cheqworld.journeys.places import ATTRIBUTION, search_places

    async with engine.connect() as conn:
        results = await search_places(conn, q, limit=limit, mock_mode=settings.mock_mode)
    return {"query": q, "results": results, "attribution": ATTRIBUTION}


class JourneyPoint(BaseModel):
    """A start or end: a map point (lat, lon) or a place from /v1/places/search (place_id)."""
    lat: float | None = Field(None, ge=-90, le=90)
    lon: float | None = Field(None, ge=-180, le=180)
    place_id: str | None = Field(None, max_length=80)

    @model_validator(mode="after")
    def _one_kind(self):
        if self.place_id is None and (self.lat is None or self.lon is None):
            raise ValueError("Give lat and lon, or a place_id from /v1/places/search.")
        return self


class JourneyIn(BaseModel):
    origin: JourneyPoint
    destination: JourneyPoint
    lang: Literal["en", "hi"] = "en"
    # 16 Dec 2026: bike = motorbike / scooter; walk = on foot (mountain paths, Valhalla only)
    mode: Literal["car", "bike", "walk"] = "car"


async def _journey_point(conn, p: JourneyPoint) -> tuple[float, float]:
    if p.place_id is None:
        return (p.lat, p.lon)
    what, _, pid = p.place_id.partition(":")
    table = {"place": "places", "facility": "facilities"}.get(what)   # fixed names only
    row = None if table is None else (await conn.execute(text(
        f"SELECT ST_Y(location::geometry), ST_X(location::geometry) FROM {table} "
        "WHERE id = :id"), {"id": pid})).first()
    if row is None:
        raise HTTPException(422, f"Unknown place_id {p.place_id!r}.")
    return (float(row[0]), float(row[1]))


@router.post("/journeys", summary="Plan a journey: fastest + fewest known hazards (car/bike/walk)")
async def journeys(body: JourneyIn, engine: DB, settings: SettingsDep, rules: Rules,
                   registry: Registry):
    """The FASTEST route for the travel mode and the route with the FEWEST KNOWN HAZARDS (one
    route when they are the same): the traveller decides (Omar, 2 + 16 Dec 2026). Never says a
    road is safe."""
    from cheqworld.config_files import load_routing_rules
    from cheqworld.journeys.service import plan_journey

    routing = load_routing_rules(settings.config_dir)
    async with engine.connect() as conn:
        origin = await _journey_point(conn, body.origin)
        dest = await _journey_point(conn, body.destination)
        try:
            result = await plan_journey(conn, settings, rules, registry, routing, origin, dest,
                                        body.lang, body.mode)
        except NoRouteFound as exc:
            raise HTTPException(422, str(exc)) from exc
        except RoutingUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        result["sources"] = await source_statuses(conn, settings, registry)
    return result


class RouteIn(BaseModel):
    origin_lat: float = Field(..., ge=-90, le=90)
    origin_lon: float = Field(..., ge=-180, le=180)
    dest_lat: float = Field(..., ge=-90, le=90)
    dest_lon: float = Field(..., ge=-180, le=180)
    alternatives: bool = True


@router.post("/routes", summary="Route guidance with known-hazard overlay (needs OSRM)")
async def routes(body: RouteIn, engine: DB, settings: SettingsDep, rules: Rules,
                 registry: Registry):
    try:
        found = await osrm_routes(settings, (body.origin_lat, body.origin_lon),
                                  (body.dest_lat, body.dest_lon), body.alternatives)
    except NoRouteFound as exc:
        raise HTTPException(422, str(exc)) from exc
    except RoutingUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    out = []
    async with engine.connect() as conn:
        for r in found["routes"]:
            coords = r["geometry"]["coordinates"]
            out.append({
                "distance_m": r.get("distance"),
                "duration_s": r.get("duration"),
                "geometry": r["geometry"],
                "known_hazards_near_route": await hazards_near_route(conn, settings, rules,
                                                                     coords),
            })
        statuses = await source_statuses(conn, settings, registry)
    return {"notice": ROUTE_NOTICE, "warnings": waypoint_warnings(found["waypoints"]),
            "sources": statuses, "routes": out}
