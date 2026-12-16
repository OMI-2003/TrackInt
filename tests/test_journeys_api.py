"""POST /v1/journeys (Omar, 2 Dec 2026): "suggest the best possible way around; then it's
their wish". A suggested route around road-blocking reports (step-down: confirmed + UNVERIFIED,
then confirmed only, then "no known way around") and always the direct fastest road with every
hazard on it. Valhalla, hazards and districts are faked here; the real pieces have own tests."""

import asyncio

import pytest
from apiutil import run_db as run
from fastapi.testclient import TestClient
from test_api_suggestions import sg  # noqa: F401  (fixture: map shows API suggestions)

from cheqworld.config import Settings
from cheqworld.config_files import load_routing_rules
from cheqworld.db import repo
from cheqworld.geo.routing import NoRouteFound, RoutingUnavailable
from cheqworld.journeys import hazards as hz
from cheqworld.journeys import service
from cheqworld.main import create_app
from cheqworld.schemas.common import GeoPoint, SourceRef
from cheqworld.schemas.records import Place

ROUTING = load_routing_rules(Settings(_env_file=None).config_dir)
START, END = {"lat": 30.32, "lon": 78.03}, {"lat": 30.11, "lon": 78.27}
DIRECT = [[78.03, 30.32], [78.15, 30.2], [78.27, 30.11]]
DETOUR = [[78.03, 30.32], [78.40, 30.35], [78.27, 30.11]]
OTHER = [[78.03, 30.32], [78.0, 30.1], [78.27, 30.11]]


def route(coords, km, minutes):
    return {"distance_m": km * 1000.0, "duration_s": minutes * 60.0, "coords": coords}


def item(kind, cats, lat, lon, *, source_kind=None, title=None, district="Tehri Garhwal"):
    return {"kind": kind, "source_kind": source_kind, "id": f"{kind}-{cats[0]}-{lat}",
            "title": title or f"{cats[0].replace('_', ' ').title()} near Tapovan",
            "label": "LABEL", "categories": cats, "timing": "LIVE", "district": district,
            "place_name": "Tapovan",
            "location": None if lat is None else {"type": "Point", "coordinates": [lon, lat]}}


CONFIRMED_SLIDE = item("moderated_incident", ["landslide"], 30.2, 78.15)
UNVERIFIED_BLOCK = item("unverified_report", ["road_blockage"], 30.35, 78.40,
                        title="Road blocked near Kirtinagar")
FIRE = item("api_suggestion", ["fire"], 30.21, 78.16, source_kind="satellite_fire",
            title="Fire near Tapovan")
RAIN_WARNING = item("api_suggestion", ["heavy_rain"], None, None, source_kind="official_warning",
                    title="Orange alert: heavy rain in Tehri Garhwal")


class Fake:
    """Fake engines: `with_exclusions(n_rings)` decides what Valhalla answers."""

    def __init__(self, monkeypatch, items=(), *, with_exclusions=None, valhalla_up=True,
                 osrm_up=True, districts=(("Tehri Garhwal", 1.0),), direct_extra=(),
                 real_hazards=False):
        self.calls = []
        self.items = list(items)

        async def valhalla(settings, origin, dest, *, exclude=(), alternates=2, client=None):
            self.calls.append(list(exclude))
            if not valhalla_up or not settings.valhalla_url:
                raise RoutingUnavailable("down")
            if not exclude:
                return [route(DIRECT, 40, 60), *direct_extra]
            answer = with_exclusions(len(exclude)) if with_exclusions else [route(DETOUR, 52, 80)]
            if answer is None:
                raise NoRouteFound("no path")
            if answer == "down":
                raise RoutingUnavailable("error 176 / timeout")
            return answer

        async def osrm(settings, origin, dest, alternatives=True, client=None):
            if not osrm_up:
                raise RoutingUnavailable("down")
            return {"routes": [{"distance": 40000.0, "duration": 3600.0,
                                "geometry": {"type": "LineString", "coordinates": DIRECT}}],
                    "waypoints": [{"distance": 5.0}, {"distance": 5.0}]}

        async def hazards(conn, settings, rules, registry, routing, *, lang=None):
            return [h for h in (hz.hazard_from_item(i, routing) for i in self.items) if h]

        async def districts_of(conn, coords):
            return list(districts)

        async def no_walk(settings, origin, dest, *, client=None):
            raise NoRouteFound("no mapped path")   # treks have their own tests (walks)

        monkeypatch.setattr(service, "valhalla_routes", valhalla)
        monkeypatch.setattr(service, "valhalla_walk", no_walk)
        monkeypatch.setattr(service, "osrm_routes", osrm)
        if not real_hazards:
            monkeypatch.setattr(service, "known_hazards", hazards)
        monkeypatch.setattr(service, "route_districts", districts_of)


@pytest.fixture
def s(settings):
    return settings.model_copy(update={"valhalla_url": "http://valhalla.test",
                                       "osrm_url": "http://osrm.test"})


def plan(s, origin=START, destination=END, **extra):
    with TestClient(create_app(s)) as client:
        return client.post("/v1/journeys", json={"origin": origin, "destination": destination,
                                                 **extra})


def kinds(body):
    return [r["kind"] for r in body["routes"]]


def titles(hazards):
    return [h["title"] for h in hazards]


def test_no_hazards_gives_one_clear_suggested_route(s, monkeypatch):
    Fake(monkeypatch)
    res = plan(s)
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok" and body["engine"] == "valhalla"
    assert kinds(body) == ["suggested"]
    r = body["routes"][0]
    assert r["hazards_on_route"] == [] and r["hazards_avoided"] == []
    assert r["why"] == ROUTING.text("why_clear", "en")
    assert r["geometry"] == {"type": "LineString", "coordinates": DIRECT}
    assert "112" in body["notice"] and "safe route" not in res.text.lower()


def test_confirmed_landslide_on_the_road_gives_suggested_and_fastest(s, monkeypatch):
    fake = Fake(monkeypatch, [CONFIRMED_SLIDE])
    body = plan(s).json()
    assert kinds(body) == ["suggested", "fastest"]
    sugg, fast = body["routes"]
    assert sugg["geometry"]["coordinates"] == DETOUR
    assert titles(sugg["hazards_avoided"]) == ["Landslide near Tapovan"]
    assert sugg["hazards_avoided"][0]["confirmed"] is True
    assert "Landslide near Tapovan" in sugg["why"] and "min longer" in sugg["why"]
    assert titles(fast["hazards_on_route"]) == ["Landslide near Tapovan"]
    assert fast["hazards_on_route"][0]["distance_from_start_m"] > 0
    assert "Your choice" in fast["why"]
    assert len(fake.calls[1]) == 1                       # one area excluded


def test_hazard_away_from_the_road_changes_nothing(s, monkeypatch):
    Fake(monkeypatch, [item("moderated_incident", ["landslide"], 30.9, 79.5)])
    assert kinds(plan(s).json()) == ["suggested"]


def test_warn_only_hazards_are_listed_not_avoided(s, monkeypatch):
    fake = Fake(monkeypatch, [FIRE])
    body = plan(s).json()
    assert kinds(body) == ["suggested"] and len(fake.calls) == 1
    assert titles(body["routes"][0]["hazards_on_route"]) == ["Fire near Tapovan"]
    assert "Passes" in body["routes"][0]["why"]


def test_step_down_to_confirmed_only(s, monkeypatch):
    def answer(n_rings):
        return None if n_rings == 2 else [route(DETOUR, 52, 80)]
    Fake(monkeypatch, [CONFIRMED_SLIDE, UNVERIFIED_BLOCK], with_exclusions=answer)
    body = plan(s).json()
    assert body["status"] == "ok" and kinds(body) == ["suggested", "fastest"]
    sugg = body["routes"][0]
    assert titles(sugg["hazards_avoided"]) == ["Landslide near Tapovan"]
    assert "Road blocked near Kirtinagar" in titles(sugg["hazards_on_route"])
    assert any("Road blocked near Kirtinagar" in w for w in body["warnings"])


def test_no_way_around(s, monkeypatch):
    Fake(monkeypatch, [CONFIRMED_SLIDE], with_exclusions=lambda n: None)
    body = plan(s).json()
    assert body["status"] == "no_way_around" and kinds(body) == ["fastest"]
    assert body["message"] == ROUTING.text("no_way_around", "en",
                                           hazards="Landslide near Tapovan (CONFIRMED)")


def test_start_inside_a_hazard_area_is_not_excluded(s, monkeypatch):
    at_start = item("moderated_incident", ["landslide"], 30.322, 78.031)
    fake = Fake(monkeypatch, [at_start])
    body = plan(s).json()
    assert all(c == [] for c in fake.calls)
    assert body["warnings"] == [ROUTING.text("start_inside", "en",
                                             hazards="Landslide near Tapovan (CONFIRMED)")]


def test_official_district_warning(s, monkeypatch):
    Fake(monkeypatch, [RAIN_WARNING])
    body = plan(s).json()
    assert [w["title"] for w in body["district_warnings"]] == [
        "Orange alert: heavy rain in Tehri Garhwal"]
    assert kinds(body) == ["suggested"]


def test_district_wide_warning_with_a_map_point_is_listed(s, monkeypatch):
    """Browser check 14 Dec 2026: IMD district warnings carry the district's centre point, so
    the planner looked for them ON the road and never listed them. An official warning for a
    district the route passes is listed once, wherever its point is."""
    imd = item("api_suggestion", ["fog"], 30.47, 78.48, source_kind="official_warning",
               title="IMD Yellow warning: Fog - Tehri Garhwal")
    elsewhere = item("api_suggestion", ["fog"], 30.5, 79.6, source_kind="official_warning",
                     title="IMD Yellow warning: Fog - Chamoli", district="Chamoli")
    Fake(monkeypatch, [imd, elsewhere])
    body = plan(s).json()
    assert [w["title"] for w in body["district_warnings"]] == [
        "IMD Yellow warning: Fog - Tehri Garhwal"]


def test_imd_warning_without_a_district_names_the_route_district(s, monkeypatch, tmp_path):
    """Bug A (browser check 14 Dec 2026): 'Official warning for : IMD Yellow warning ...' - IMD
    pins carry no district, they matched the route only through their title. The line now names
    the matched route district, in English and in Hindi."""
    from test_risk import seed

    seed(s, tmp_path, [])                         # test boundaries: Dehradun has a Hindi name
    imd = item("api_suggestion", ["fog"], 30.3, 78.1, source_kind="official_warning",
               title="IMD Yellow warning: Fog - Dehradun", district=None)
    imd["place_name"] = "Dehradun"
    Fake(monkeypatch, [imd], districts=(("Dehradun", 1.0),))
    en = plan(s).json()["district_warnings"]
    hi = plan(s, lang="hi").json()["district_warnings"]
    assert en[0]["district"] == "Dehradun"
    assert en[0]["text"] == "Official warning for Dehradun: IMD Yellow warning: Fog - Dehradun"
    assert hi[0]["text"].startswith("देहरादून के लिए सरकारी चेतावनी: ")


def test_why_text_says_unverified_once(s, monkeypatch):
    """Bug C: 'Passes UNVERIFIED: Heavy rain reported near Rishikesh (UNVERIFIED).'"""
    rain = item("unverified_report", ["heavy_rain"], 30.2, 78.15,
                title="UNVERIFIED: Heavy rain reported near Rishikesh")
    Fake(monkeypatch, [rain])
    why = plan(s).json()["routes"][0]["why"]
    assert why.count("UNVERIFIED") == 1, why
    assert why.startswith("Passes UNVERIFIED: Heavy rain reported near Rishikesh.")
    rain_hi = dict(rain, title="असत्यापित: ऋषिकेश के पास भारी बारिश की सूचना")
    Fake(monkeypatch, [rain_hi])
    why_hi = plan(s, lang="hi").json()["routes"][0]["why"]
    assert why_hi.count("असत्यापित") == 1, why_hi


def test_official_warning_on_the_road_is_not_listed_twice(s, monkeypatch):
    on_road = item("api_suggestion", ["heavy_rain"], 30.2, 78.15,
                   source_kind="official_warning", title="Heavy rain warning at Tapovan")
    Fake(monkeypatch, [on_road])
    body = plan(s).json()
    on = [h["title"] for r in body["routes"] for h in r["hazards_on_route"]]
    assert on.count("Heavy rain warning at Tapovan") >= 1
    assert body["district_warnings"] == []


def test_valhalla_off_falls_back_to_osrm(settings, monkeypatch):
    Fake(monkeypatch, [CONFIRMED_SLIDE])
    s = settings.model_copy(update={"valhalla_url": "", "osrm_url": "http://osrm.test"})
    body = plan(s).json()
    assert body["engine"] == "osrm" and kinds(body) == ["fastest"]
    assert ROUTING.text("fallback", "en") in body["warnings"]
    assert titles(body["routes"][0]["hazards_on_route"]) == ["Landslide near Tapovan"]


def test_valhalla_down_falls_back_to_osrm(s, monkeypatch):
    Fake(monkeypatch, valhalla_up=False)
    assert plan(s).json()["engine"] == "osrm"


def test_both_engines_down_is_503(s, monkeypatch):
    Fake(monkeypatch, valhalla_up=False, osrm_up=False)
    assert plan(s).status_code == 503


def test_no_road_route_is_422(s, monkeypatch):
    Fake(monkeypatch)

    async def none(*a, **k):
        raise NoRouteFound("no road")
    monkeypatch.setattr(service, "valhalla_routes", none)
    assert plan(s).status_code == 422


def test_place_ids(s, monkeypatch):
    Fake(monkeypatch)
    osm = SourceRef(id="osm_geofabrik", name="OpenStreetMap", type="recognized_org")
    p = Place(place_key="osm:7", name="Tapovan", names_lower=["tapovan"], kind="village",
              location=GeoPoint.from_latlon(30.321, 78.031), district="Dehradun", source=osm)
    asyncio.run(run(s, lambda c: repo.upsert_places(c, [p])))
    pid = asyncio.run(run(s, lambda c: repo_place_id(c)))
    assert plan(s, origin={"place_id": f"place:{pid}"}).status_code == 200
    assert plan(s, origin={"place_id": "place:nope"}).status_code == 422
    assert plan(s, origin={"lat": 30.1}).status_code == 422


async def repo_place_id(conn):
    from sqlalchemy import select

    from cheqworld.db import tables as t
    return (await conn.execute(select(t.places.c.id))).scalar_one()


def test_time_ranges_follow_hill_and_plains(s, monkeypatch):
    Fake(monkeypatch, districts=(("Haridwar", 1.0),))
    t = plan(s).json()["routes"][0]["time_estimate"]
    assert (t["min_s"], t["max_s"]) == (3600, 4320)               # 60 min x 1.0-1.2
    Fake(monkeypatch, districts=(("Chamoli", 1.0),))
    t = plan(s).json()["routes"][0]["time_estimate"]
    assert (t["min_s"], t["max_s"]) == (4680, 6480)               # 60 min x 1.3-1.8


def test_hindi(s, monkeypatch):
    Fake(monkeypatch, [CONFIRMED_SLIDE])
    body = plan(s, lang="hi").json()
    assert body["notice"] == ROUTING.text("notice", "hi")
    assert body["routes"][0]["name"] == ROUTING.text("suggested", "hi")


def test_route_districts_from_boundaries(settings, tmp_path):
    from test_boundaries import FEATURES, write_seq

    from cheqworld.db import create_engine
    from cheqworld.geo.boundaries import import_boundaries

    async def go():
        engine = create_engine(settings)
        try:
            await import_boundaries(engine, write_seq(tmp_path / "b.seq", FEATURES))
            async with engine.connect() as conn:
                return await service.route_districts(conn, [[78.2, 30.5], [79.8, 30.5]])
        finally:
            await engine.dispose()
    shares = dict(asyncio.run(go()))
    assert set(shares) == {"Dehradun", "Chamoli"}
    assert shares["Dehradun"] == pytest.approx(0.5, abs=0.05)


def test_a_point_far_outside_the_map_is_422(s, monkeypatch):
    Fake(monkeypatch)       # the engine snaps Mumbai onto an Uttarakhand road; we refuse that
    assert plan(s, origin={"lat": 19.07, "lon": 72.87}).status_code == 422


def test_a_point_a_bit_off_the_road_is_a_warning(s, monkeypatch):
    Fake(monkeypatch)
    body = plan(s, origin={"lat": 30.34, "lon": 78.03}).json()        # ~2.2 km from the road
    assert any("origin is about 2.2 km" in w for w in body["warnings"])


# ------------------------------------------------------------- review fixes (2 Dec 2026)

def test_valhalla_failing_on_the_second_call_still_gives_the_fastest_road(s, monkeypatch):
    Fake(monkeypatch, [CONFIRMED_SLIDE], with_exclusions=lambda n: "down")
    res = plan(s)
    assert res.status_code == 200
    body = res.json()
    assert kinds(body) == ["fastest"] and ROUTING.text("fallback", "en") in body["warnings"]
    assert titles(body["routes"][0]["hazards_on_route"]) == ["Landslide near Tapovan"]


def test_a_direct_route_is_not_called_around_hazards(s, monkeypatch):
    Fake(monkeypatch, [FIRE])
    r = plan(s).json()["routes"][0]
    assert r["kind"] == "suggested" and r["name"] == ROUTING.text("suggested_direct", "en")
    Fake(monkeypatch, [CONFIRMED_SLIDE])
    assert plan(s).json()["routes"][0]["name"] == ROUTING.text("suggested", "en")


def test_hazards_far_from_the_route_are_not_measured(s, monkeypatch):
    far = [item("moderated_incident", ["fire"], 29.0 + k * 0.001, 80.5) for k in range(200)]
    Fake(monkeypatch, far)
    calls = []
    real = service.point_to_polyline_m
    monkeypatch.setattr(service, "point_to_polyline_m",
                        lambda *a: calls.append(1) or real(*a))
    assert plan(s).status_code == 200
    assert len(calls) < 20


def test_real_map_items_go_through_the_planner(sg, monkeypatch):  # noqa: F811
    """Live check 2 Dec 2026 found a 500: a real API suggestion carries a GeoPoint. Here the
    hazards come from the real public map (a satellite fire ingested like the connector)."""
    from test_feed_part_a import ingest_items
    from test_risk import firms_fire

    ingest_items(sg, [firms_fire(30.2, 78.15)])
    Fake(monkeypatch, real_hazards=True)
    s = sg.model_copy(update={"valhalla_url": "http://valhalla.test"})
    res = plan(s)
    assert res.status_code == 200, res.text
    on = res.json()["routes"][0]["hazards_on_route"]
    assert [h["source_kind"] for h in on] == ["satellite_fire"]


def test_routes_are_sampled_about_every_km_for_the_district_lookup():
    """Live check 2 Dec 2026: cutting a 7,600-point route against detailed district borders took
    54 s per route. Now ~1 point per km (interpolated on long straight parts) is looked up."""
    dense = [[78.0 + k * 0.0002, 30.3] for k in range(7600)]          # ~146 km, 7,600 points
    pts = service.sample_points(dense, 1000)
    assert 140 <= len(pts) <= 152 and pts[0] == dense[0] and pts[-1] == dense[-1]
    sparse = [[78.2, 30.5], [79.8, 30.5]]                              # 153 km, 2 points
    pts = service.sample_points(sparse, 1000)
    assert 150 <= len(pts) <= 156
    assert all(78.2 <= lon <= 79.8 for lon, _ in pts)


def test_district_lookup_runs_once_per_route(s, monkeypatch):
    Fake(monkeypatch, [CONFIRMED_SLIDE])
    seen = []
    real = service.route_districts

    async def counting(conn, coords):
        seen.append(len(coords))
        return await real(conn, coords)
    monkeypatch.setattr(service, "route_districts", counting)
    assert len(plan(s).json()["routes"]) == 2
    assert len(seen) == 2
