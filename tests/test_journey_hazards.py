"""Known hazards for the journey planner (2 Dec 2026): which ones a suggested route goes around
(road-blocking categories from reports) and which are only shown (everything else, and every
official warning, satellite fire, quake and news item). Built from the public map's own items,
so report places are the public ones (rounded to about 1 km)."""

import asyncio
import math

import pytest

from cheqworld.config import Settings
from cheqworld.config_files import load_routing_rules
from cheqworld.core.geo import haversine_m
from cheqworld.journeys import hazards as hz

ROUTING = load_routing_rules(Settings(_env_file=None).config_dir)
ORIGIN, DEST = (30.3245, 78.0322), (30.1086, 78.2676)


def item(kind, cats, lat=30.2, lon=78.15, *, source_kind=None, timing="LIVE", district="Tehri"):
    return {"kind": kind, "source_kind": source_kind, "id": f"{kind}-{cats[0]}",
            "title": f"{cats[0]} near X", "label": "LABEL", "categories": cats,
            "timing": timing, "district": district, "place_name": "X",
            "location": None if lat is None else {"type": "Point", "coordinates": [lon, lat]}}


def test_confirmed_landslide_is_routed_around_with_margin():
    h = hz.hazard_from_item(item("moderated_incident", ["landslide"]), ROUTING)
    assert h.route_around and h.confirmed
    assert h.radius_m == 500 + 1000
    lon, lat = h.area[0]
    assert haversine_m(30.2, 78.15, lat, lon) == pytest.approx(1500, rel=0.02)
    assert h.area[0] == h.area[-1] and len(h.area) == 13      # closed 12-sided ring


def test_unverified_road_blockage_is_routed_around_but_not_confirmed():
    h = hz.hazard_from_item(item("unverified_report", ["road_blockage"]), ROUTING)
    assert h.route_around and not h.confirmed


def test_one_road_blocking_category_among_several_is_enough():
    h = hz.hazard_from_item(item("moderated_incident", ["heavy_rain", "landslide"]), ROUTING)
    assert h.route_around


@pytest.mark.parametrize("kind,cats,source_kind", [
    ("moderated_incident", ["fire"], None),
    ("moderated_incident", ["earthquake"], None),
    ("api_suggestion", ["landslide"], "official_warning"),
    ("api_suggestion", ["fire"], "satellite_fire"),
    ("api_suggestion", ["earthquake"], "earthquake"),
    ("api_suggestion", ["landslide"], "news"),
])
def test_everything_else_is_warn_only(kind, cats, source_kind):
    h = hz.hazard_from_item(item(kind, cats, source_kind=source_kind), ROUTING)
    assert not h.route_around and h.area is None


def test_past_events_are_never_hazards():
    assert hz.hazard_from_item(item("moderated_incident", ["landslide"], timing="POST"),
                               ROUTING) is None


def test_district_only_warning_has_no_point():
    h = hz.hazard_from_item(item("api_suggestion", ["heavy_rain"], lat=None,
                                 source_kind="official_warning"), ROUTING)
    assert h.lat is None and h.area is None and h.official


def hazard(cat="landslide", lat=30.2, lon=78.15, confirmed=True):
    kind = "moderated_incident" if confirmed else "unverified_report"
    return hz.hazard_from_item(item(kind, [cat], lat, lon), ROUTING)


def test_exclusion_set_without_unverified():
    sure, unsure = hazard(), hazard(lat=30.25, lon=78.1, confirmed=False)
    both = hz.exclusion_set([sure, unsure], include_unverified=True, origin=ORIGIN, dest=DEST,
                            max_perimeter_m=ROUTING.max_exclude_perimeter_m)
    only = hz.exclusion_set([sure, unsure], include_unverified=False, origin=ORIGIN, dest=DEST,
                            max_perimeter_m=ROUTING.max_exclude_perimeter_m)
    assert [h.id for h in both.used] == [sure.id, unsure.id]
    assert [h.id for h in only.used] == [sure.id] and len(only.rings) == 1


def test_area_around_the_start_or_end_is_not_excluded():
    at_start = hazard(lat=ORIGIN[0] + 0.005, lon=ORIGIN[1])          # ~550 m from the start
    at_end = hazard(cat="flood", lat=DEST[0], lon=DEST[1] + 0.005)
    ex = hz.exclusion_set([at_start, at_end, hazard()], include_unverified=True, origin=ORIGIN,
                          dest=DEST, max_perimeter_m=ROUTING.max_exclude_perimeter_m)
    assert ex.inside_start == [at_start] and ex.inside_end == [at_end]
    assert len(ex.rings) == 1


def test_trip_inside_one_area_excludes_nothing():
    near = (ORIGIN[0] + 0.004, ORIGIN[1] + 0.004)
    h = hazard(lat=ORIGIN[0] + 0.002, lon=ORIGIN[1] + 0.002)
    ex = hz.exclusion_set([h], include_unverified=True, origin=ORIGIN, dest=near,
                          max_perimeter_m=ROUTING.max_exclude_perimeter_m)
    assert ex.rings == [] and ex.inside_start == [h] and ex.inside_end == [h]


def test_too_many_areas_keeps_the_nearest_to_the_trip():
    near = hazard(lat=30.2, lon=78.15)                                  # on the straight line
    far = hazard(cat="flood", lat=30.9, lon=79.5)
    one = 2 * 12 * 1500 * math.sin(math.pi / 12)                        # one ring's border
    ex = hz.exclusion_set([far, near], include_unverified=True, origin=ORIGIN, dest=DEST,
                          max_perimeter_m=one * 1.5)
    assert ex.used == [near] and ex.dropped == [far]


def test_warn_only_hazards_never_become_areas():
    fire = hz.hazard_from_item(item("moderated_incident", ["fire"]), ROUTING)
    ex = hz.exclusion_set([fire], include_unverified=True, origin=ORIGIN, dest=DEST,
                          max_perimeter_m=ROUTING.max_exclude_perimeter_m)
    assert ex.rings == [] and ex.used == []


def test_known_hazards_reads_the_public_map(monkeypatch):
    seen = {}

    async def fake_alerts(conn, settings, rules, registry, limit=200, **kw):
        seen["lang"] = kw.get("lang")
        return {"alerts": [item("moderated_incident", ["landslide"]),
                           item("moderated_incident", ["landslide"], timing="POST"),
                           item("api_suggestion", ["fire"], source_kind="satellite_fire")]}
    monkeypatch.setattr(hz, "current_alerts", fake_alerts)
    found = asyncio.run(hz.known_hazards(None, Settings(_env_file=None), None, {}, ROUTING,
                                         lang="hi"))
    assert [h.route_around for h in found] == [True, False] and seen["lang"] == "hi"


def test_valhalla_vertex_limit_keeps_the_areas_nearest_the_route():
    """Review 2 Dec 2026: Valhalla refuses more than 100 corner points of avoid areas (error
    176); each area has 13, so at most 7 fit. The nearest to the route are kept."""
    many = [hazard(lat=30.2 + k * 0.05, lon=78.15 + k * 0.05) for k in range(10)]
    route = [[78.03, 30.32], [78.15, 30.2], [78.27, 30.11]]
    ex = hz.exclusion_set(many, include_unverified=True, origin=ORIGIN, dest=DEST,
                          max_perimeter_m=10**9, max_vertices=100, near=route)
    assert len(ex.used) == 7 and sum(len(r) for r in ex.rings) <= 100
    assert many[0] in ex.used and many[9] in ex.dropped


def test_vertex_limit_is_in_config():
    assert ROUTING.max_exclude_vertices == 100


def test_feed_items_with_a_geopoint_location_work():
    """Live check 2 Dec 2026: API suggestion items carry a GeoPoint object, not a dict."""
    from cheqworld.schemas.common import GeoPoint

    it = item("api_suggestion", ["fire"], source_kind="satellite_fire")
    it["location"] = GeoPoint.from_latlon(30.2, 78.15)
    h = hz.hazard_from_item(it, ROUTING)
    assert (h.lat, h.lon) == (30.2, 78.15)
