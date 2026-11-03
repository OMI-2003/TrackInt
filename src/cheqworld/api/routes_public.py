"""Public read endpoints for the website: alerts, nearby help, place lookup, routes, sources."""

import re

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from cheqworld.alerts.service import current_alerts
from cheqworld.api.deps import DB, Registry, Rules, SettingsDep, clean
from cheqworld.core.text import nfc
from cheqworld.db import mock_filter
from cheqworld.geo.facilities import FACILITY_KINDS, nearby_facilities
from cheqworld.geo.routing import (
    ROUTE_NOTICE,
    RoutingUnavailable,
    flag_hazards,
    hazards_near,
    osrm_routes,
)
from cheqworld.sources.service import source_statuses

router = APIRouter(prefix="/v1", tags=["public"])


@router.get("/alerts", summary="Current alerts with source freshness and coverage notice")
async def alerts(db: DB, settings: SettingsDep, rules: Rules, registry: Registry):
    return await current_alerts(db, settings, rules, registry)


@router.get("/sources", summary="Status and freshness of every data source")
async def sources(db: DB, settings: SettingsDep, registry: Registry):
    return await source_statuses(db, settings, registry)


@router.get("/facilities/nearby", summary="Nearby hospitals, police, fire, shelters (response)")
async def facilities_nearby(
    db: DB, settings: SettingsDep, rules: Rules,
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
    kinds: str | None = Query(None, description=f"Comma list of: {', '.join(sorted(FACILITY_KINDS))}"),
    radius_m: float = Query(20_000, gt=0, le=100_000),
    limit: int = Query(10, ge=1, le=50),
):
    kind_list = [k.strip() for k in kinds.split(",")] if kinds else None
    if kind_list and (unknown := set(kind_list) - FACILITY_KINDS):
        raise HTTPException(422, f"Unknown facility kinds: {sorted(unknown)}")
    results = await nearby_facilities(db, lat=lat, lon=lon, kinds=kind_list, radius_m=radius_m,
                                      limit=limit, mock_mode=settings.mock_mode)
    return {"notice": rules.facility_notice, "count": len(results), "facilities": results}


@router.get("/geo/resolve", summary="Resolve a place name using the gazetteer")
async def resolve_place(db: DB, settings: SettingsDep,
                        q: str = Query(..., min_length=2, max_length=100),
                        limit: int = Query(10, le=50)):
    pattern = {"$regex": "^" + re.escape(nfc(q.strip()).casefold())}
    query = {"names_lower": pattern, **mock_filter(settings.mock_mode)}
    docs = await db.places.find(query).limit(limit).to_list(None)
    return {
        "query": q,
        "ambiguous": len(docs) > 1,
        "candidates": [clean(d) for d in docs],
        "note": "Candidates come from the local gazetteer; verify before relying on them.",
    }


class RouteIn(BaseModel):
    origin_lat: float = Field(..., ge=-90, le=90)
    origin_lon: float = Field(..., ge=-180, le=180)
    dest_lat: float = Field(..., ge=-90, le=90)
    dest_lon: float = Field(..., ge=-180, le=180)
    alternatives: bool = True


@router.post("/routes", summary="Route guidance with known-hazard overlay (needs OSRM)")
async def routes(body: RouteIn, db: DB, settings: SettingsDep, rules: Rules, registry: Registry):
    try:
        found = await osrm_routes(settings, (body.origin_lat, body.origin_lon),
                                  (body.dest_lat, body.dest_lon), body.alternatives)
    except RoutingUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    out = []
    for r in found:
        coords = r["geometry"]["coordinates"]
        hazards = await hazards_near(db, settings, rules, coords)
        out.append({
            "distance_m": r.get("distance"),
            "duration_s": r.get("duration"),
            "geometry": r["geometry"],
            "known_hazards_near_route": flag_hazards(coords, hazards,
                                                     settings.route_hazard_buffer_m),
        })
    return {"notice": ROUTE_NOTICE, "sources": await source_statuses(db, settings, registry),
            "routes": out}
