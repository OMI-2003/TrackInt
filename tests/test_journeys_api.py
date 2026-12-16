"""POST /v1/journeys (Omar, 2 Dec 2026: "suggest the best possible way around; then it's their
wish"; 16 Dec 2026: "2 routes, one fast and one keeping the alerts in mind", car / bike / walk).
Two routes, the traveller decides: the FASTEST for the mode and the one with the FEWEST KNOWN
HAZARDS (never called safe). Valhalla, hazards and districts are faked here; the real pieces have
own tests."""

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


def item(kind, cats, lat, lon, *, source_kind=None, title=None, district="Tehri Garhwal",
         level=None):
    return {"kind": kind, "severity": None if level is None else {"level": level},
            "source_kind": source_kind, "id": f"{kind}-{cats[0]}-{lat}",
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
    """Fake engines: `with_exclusions(n_rings)` decides what Valhalla answers to a request with
    avoid areas; `districts` is a list of (name, share) or a function of the route's coords."""

    def __init__(self, monkeypatch, items=(), *, with_exclusions=None, valhalla_up=True,
                 osrm_up=True, districts=(("Tehri Garhwal", 1.0),), direct_extra=(),
                 real_hazards=False):
        self.calls = []
        self.costings = []
        self.osrm_calls = 0
        self.items = list(items)

        async def valhalla(settings, origin, dest, *, exclude=(), alternates=2, costing="auto",
                           costing_options=None, client=None):
            self.calls.append(list(exclude))
            self.costings.append((costing, costing_options))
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
            self.osrm_calls += 1
            if not osrm_up:
                raise RoutingUnavailable("down")
            return {"routes": [{"distance": 40000.0, "duration": 3600.0,
                                "geometry": {"type": "LineString", "coordinates": DIRECT}}],
                    "waypoints": [{"distance": 5.0}, {"distance": 5.0}]}

        async def hazards(conn, settings, rules, registry, routing, *, lang=None):
            return [h for h in (hz.hazard_from_item(i, routing) for i in self.items) if h]

        async def districts_of(conn, coords):
            return list(districts(coords) if callable(districts) else districts)

        async def no_walk(settings, origin, dest, **kw):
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


def test_no_hazards_gives_one_route_fastest_and_fewest(s, monkeypatch):
    Fake(monkeypatch)
    res = plan(s)
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok" and body["engine"] == "valhalla" and body["mode"] == "car"
    assert kinds(body) == ["fastest"]
    r = body["routes"][0]
    assert r["fewest_hazards"] is True and r["hazards_count"] == 0
    assert r["name"] == ROUTING.text("fastest_fewest", "en")
    assert r["hazards_on_route"] == [] and r["hazards_avoided"] == []
    assert r["why"] == ROUTING.text("why_clear", "en")
    assert r["geometry"] == {"type": "LineString", "coordinates": DIRECT}
    assert "112" in body["notice"] and "safe route" not in res.text.lower()
    assert "safest" not in res.text.lower()


def test_confirmed_landslide_gives_fastest_and_fewest_hazards(s, monkeypatch):
    fake = Fake(monkeypatch, [CONFIRMED_SLIDE])
    body = plan(s).json()
    assert kinds(body) == ["fastest", "fewer_hazards"]
    fast, fewer = body["routes"]
    assert fast["name"] == ROUTING.text("fastest", "en") and fast["fewest_hazards"] is False
    assert fewer["name"] == ROUTING.text("fewer_hazards", "en") and fewer["fewest_hazards"]
    assert fewer["geometry"]["coordinates"] == DETOUR and fewer["hazards_count"] == 0
    assert titles(fewer["hazards_avoided"]) == ["Landslide near Tapovan"]
    assert fewer["hazards_avoided"][0]["confirmed"] is True
    assert "Landslide near Tapovan" in fewer["why"] and "min longer" in fewer["why"]
    assert titles(fast["hazards_on_route"]) == ["Landslide near Tapovan"]
    assert fast["hazards_count"] == 1
    assert fast["hazards_on_route"][0]["distance_from_start_m"] > 0
    assert "Your choice" in fast["why"]
    assert len(fake.calls[1]) == 1                       # one area excluded


def test_hazard_away_from_the_road_changes_nothing(s, monkeypatch):
    fake = Fake(monkeypatch, [item("moderated_incident", ["landslide"], 30.9, 79.5)])
    assert kinds(plan(s).json()) == ["fastest"] and len(fake.calls) == 1


def test_warn_only_hazards_are_listed_not_avoided(s, monkeypatch):
    news = item("api_suggestion", ["landslide"], 30.2, 78.15, source_kind="news",
                title="Landslide news near Tapovan")
    fake = Fake(monkeypatch, [news, FIRE])         # FIRE is 1.5 km off the road
    body = plan(s).json()
    assert kinds(body) == ["fastest"] and len(fake.calls) == 1
    assert sorted(titles(body["routes"][0]["hazards_on_route"])) == [
        "Fire near Tapovan", "Landslide news near Tapovan"]
    assert "Passes" in body["routes"][0]["why"]


def test_a_satellite_fire_on_the_road_is_avoided(s, monkeypatch):
    on_road = item("api_suggestion", ["fire"], 30.2, 78.15, source_kind="satellite_fire",
                   title="Fire at Tapovan")
    fake = Fake(monkeypatch, [on_road])
    body = plan(s).json()
    assert kinds(body) == ["fastest", "fewer_hazards"]
    assert titles(body["routes"][1]["hazards_avoided"]) == ["Fire at Tapovan"]
    assert len(fake.calls[1]) == 1


def test_any_report_on_the_road_is_avoided_too(s, monkeypatch):
    rain = item("unverified_report", ["heavy_rain"], 30.2, 78.15, title="Heavy rain at Tapovan")
    Fake(monkeypatch, [rain])
    body = plan(s).json()
    assert kinds(body) == ["fastest", "fewer_hazards"]
    assert body["warnings"] == []                    # not a road block: no warning


def test_step_down_to_confirmed_only(s, monkeypatch):
    def answer(n_rings):
        return None if n_rings == 2 else [route(DETOUR, 52, 80)]
    fake = Fake(monkeypatch, [CONFIRMED_SLIDE, UNVERIFIED_BLOCK], with_exclusions=answer)
    body = plan(s).json()
    assert body["status"] == "ok" and kinds(body) == ["fastest", "fewer_hazards"]
    fewer = body["routes"][1]
    assert titles(fewer["hazards_avoided"]) == ["Landslide near Tapovan"]
    assert "Road blocked near Kirtinagar" in titles(fewer["hazards_on_route"])
    assert any("Road blocked near Kirtinagar" in w for w in body["warnings"])
    # all areas (2) -> road blocks (the same 2: not asked again) -> confirmed only (1)
    assert [len(c) for c in fake.calls] == [0, 2, 1]


def test_step_down_from_all_hazards_to_road_blocks(s, monkeypatch):
    fire = item("api_suggestion", ["fire"], 30.25, 78.10, source_kind="satellite_fire",
                title="Fire on the road")
    fake = Fake(monkeypatch, [CONFIRMED_SLIDE, fire],
                with_exclusions=lambda n: None if n == 2 else [route(DETOUR, 52, 80)])
    body = plan(s).json()
    assert [len(c) for c in fake.calls] == [0, 2, 1]
    assert kinds(body) == ["fastest", "fewer_hazards"]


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
    assert kinds(body) == ["fastest"]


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
    assert body["routes"][0]["name"] == ROUTING.text("fastest", "hi")
    assert body["routes"][1]["name"] == ROUTING.text("fewer_hazards", "hi")
    assert "मिनट" in body["routes"][1]["why"]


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


def test_route_names_follow_what_was_found(s, monkeypatch):
    Fake(monkeypatch, [FIRE])
    r = plan(s).json()["routes"][0]
    assert r["kind"] == "fastest" and r["name"] == ROUTING.text("fastest_fewest", "en")
    Fake(monkeypatch, [CONFIRMED_SLIDE])
    names = [r["name"] for r in plan(s).json()["routes"]]
    assert names == [ROUTING.text("fastest", "en"), ROUTING.text("fewer_hazards", "en")]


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


# ------------------------------------------- travel modes + fewest known hazards (16 Dec 2026)

@pytest.mark.parametrize(("mode", "costing"), [("car", "auto"), ("bike", "motorcycle"),
                                               ("walk", "pedestrian")])
def test_the_mode_picks_the_engine_costing(s, monkeypatch, mode, costing):
    fake = Fake(monkeypatch, [CONFIRMED_SLIDE])
    body = plan(s, mode=mode).json()
    assert body["mode"] == mode
    assert {c for c, _ in fake.costings} == {costing}           # every call, detours too
    options = fake.costings[0][1]
    if mode == "walk":       # mountain paths, never alpine routes (same as the trek part)
        assert options == {"pedestrian": {
            "max_hiking_difficulty": ROUTING.walk_max_hiking_difficulty}}


def test_no_mode_means_car_and_an_unknown_mode_is_422(s, monkeypatch):
    Fake(monkeypatch)
    assert plan(s).json()["mode"] == "car"
    assert plan(s, mode="plane").status_code == 422


def test_bike_time_uses_its_own_factors(s, monkeypatch):
    Fake(monkeypatch, districts=(("Chamoli", 1.0),))
    lo, hi = ROUTING.modes["bike"].time_factor_hill
    t = plan(s, mode="bike").json()["routes"][0]["time_estimate"]
    assert (t["min_s"], t["max_s"]) == (round(60 * lo) * 60, round(60 * hi) * 60)


def test_walking_time_comes_from_walking_speed(s, monkeypatch):
    walk = ROUTING.modes["walk"]
    Fake(monkeypatch, districts=(("Haridwar", 1.0),))                 # 40 km on the plains
    t = plan(s, mode="walk").json()["routes"][0]["time_estimate"]
    fast, slow = walk.speed_kmh_plains[1], walk.speed_kmh_plains[0]
    assert (t["min_s"], t["max_s"]) == (round(40 / fast * 60) * 60, round(40 / slow * 60) * 60)
    Fake(monkeypatch, districts=(("Chamoli", 0.5), ("Haridwar", 0.5)))
    t = plan(s, mode="walk").json()["routes"][0]["time_estimate"]
    hill_fast, plain_fast = walk.speed_kmh_hill[1], walk.speed_kmh_plains[1]
    assert t["min_s"] == round((20 / hill_fast + 20 / plain_fast) * 60) * 60


def test_walking_needs_valhalla(s, monkeypatch):
    fake = Fake(monkeypatch, valhalla_up=False)
    res = plan(s, mode="walk")
    assert res.status_code == 503 and fake.osrm_calls == 0


def test_bike_falls_back_to_osrm(s, monkeypatch):
    fake = Fake(monkeypatch, valhalla_up=False)
    body = plan(s, mode="bike").json()
    assert body["engine"] == "osrm" and body["mode"] == "bike" and fake.osrm_calls == 1


def test_a_walk_too_far_is_422_before_asking_the_engine(s, monkeypatch):
    fake = Fake(monkeypatch)
    res = plan(s, origin={"lat": 28.61, "lon": 77.21}, mode="walk")      # Delhi -> Rishikesh
    assert res.status_code == 422 and fake.calls == []
    assert "on foot" in res.json()["detail"]


def test_the_alternative_with_milder_hazards_wins(s, monkeypatch):
    """No avoid areas needed: the engine's own alternative passes only a low-level news item,
    the fastest passes a critical one (weights x severity, config fewer_hazards)."""
    bad = item("api_suggestion", ["landslide"], 30.2, 78.15, source_kind="news",
               title="Big landslide news", level="critical")
    mild = item("api_suggestion", ["landslide"], 30.1, 78.0, source_kind="news",
                title="Small landslide news", level="low")
    fake = Fake(monkeypatch, [bad, mild], direct_extra=[route(OTHER, 45, 70)])
    body = plan(s).json()
    assert kinds(body) == ["fastest", "fewer_hazards"] and len(fake.calls) == 1
    fewer = body["routes"][1]
    assert fewer["geometry"]["coordinates"] == OTHER
    assert titles(fewer["hazards_on_route"]) == ["Small landslide news"]
    assert fewer["why"] == ROUTING.text("why_avoids", "en", hazards="Big landslide news",
                                        minutes="13")                    # 91 - 78 min (hills)


def test_a_much_slower_route_is_not_offered(s, monkeypatch):
    news = item("api_suggestion", ["landslide"], 30.2, 78.15, source_kind="news")
    slow = 60 * ROUTING.fewer_hazards.max_extra_time + 1
    Fake(monkeypatch, [news], direct_extra=[route(OTHER, 45, slow)])
    assert kinds(plan(s).json()) == ["fastest"]


def test_a_road_block_lifts_the_time_limit(s, monkeypatch):
    slow = 60 * ROUTING.fewer_hazards.max_extra_time + 30
    Fake(monkeypatch, [CONFIRMED_SLIDE], with_exclusions=lambda n: [route(DETOUR, 90, slow)])
    body = plan(s).json()
    assert kinds(body) == ["fastest", "fewer_hazards"] and body["status"] == "ok"


def test_a_route_that_stays_out_of_a_warned_district_has_fewer_hazards(s, monkeypatch):
    """A route that stays out of a warned district has fewer known hazards."""
    def districts(coords):
        return [("Tehri Garhwal", 1.0)] if coords == DIRECT else [("Haridwar", 1.0)]
    Fake(monkeypatch, [RAIN_WARNING], districts=districts,
         direct_extra=[route(OTHER, 45, 70)])
    body = plan(s).json()
    assert kinds(body) == ["fastest", "fewer_hazards"]
    fewer = body["routes"][1]
    assert fewer["geometry"]["coordinates"] == OTHER and fewer["hazards_avoided"] == []
    # 70 min on the plains is not longer than 60 min x 1.3 in the hills: no "0 min longer"
    assert fewer["why"] == ROUTING.text("why_fewer_short", "en")


def test_a_district_warning_counts_once_for_every_route_in_that_district(s, monkeypatch):
    """Live check 16 Dec 2026 (Rishikesh -> Mussoorie): a fog warning for Dehradun, where the
    trip starts and ends; a 125 km detour spending less of its length in Dehradun was offered
    as "fewest known hazards". A district warning covers the whole district: any route that
    enters it gets it once, however long it stays."""
    def districts(coords):
        return [("Tehri Garhwal", 1.0)] if coords == DIRECT else [("Tehri Garhwal", 0.2),
                                                                  ("Haridwar", 0.8)]
    Fake(monkeypatch, [RAIN_WARNING], districts=districts, direct_extra=[route(OTHER, 45, 70)])
    assert kinds(plan(s).json()) == ["fastest"]


def test_fewer_hazards_why_names_the_extra_minutes(s, monkeypatch):
    def districts(coords):
        return [("Tehri Garhwal", 1.0)] if coords == DIRECT else [("Chamoli", 1.0)]
    other_warning = dict(RAIN_WARNING, id="w2", title="Yellow alert: rain in Tehri Garhwal")
    Fake(monkeypatch, [RAIN_WARNING, other_warning], districts=districts,
         direct_extra=[route(OTHER, 45, 70)])
    fewer = plan(s).json()["routes"][1]
    assert fewer["why"] == ROUTING.text("why_fewer", "en", minutes="13")   # 91 - 78 min


def test_the_same_road_is_offered_once(s, monkeypatch):
    """A news item 1.96 km from the fastest line (listed) and 2.06 km from an engine alternative
    70 m away (not listed): fewer hazards on paper, but the same road."""
    news = item("api_suggestion", ["landslide"], 30.2135, 78.1635, source_kind="news")
    almost = [[78.03, 30.32], [78.1493, 30.1993], [78.27, 30.11]]
    Fake(monkeypatch, [news], direct_extra=[route(almost, 40.1, 61)])
    body = plan(s).json()
    assert kinds(body) == ["fastest"] and body["routes"][0]["hazards_count"] == 1


# ------------------------------------------------------------- review fixes (16 Dec 2026)

def test_a_way_around_a_confirmed_block_wins_over_district_warnings(s, monkeypatch):
    """Review #1: a detour around a CONFIRMED landslide that enters districts under official
    warnings scored higher than the blocked road; the answer said "No known way around"."""
    warnings = [dict(RAIN_WARNING, id=f"w{k}", district=d, title=f"Red alert: rain in {d}",
                     severity={"level": "critical"})
                for k, d in enumerate(("Chamoli", "Rudraprayag", "Pauri Garhwal", "Almora"))]

    def districts(coords):
        return [("Tehri Garhwal", 1.0)] if coords == DIRECT else [
            ("Chamoli", 0.25), ("Rudraprayag", 0.25), ("Pauri Garhwal", 0.25), ("Almora", 0.25)]
    Fake(monkeypatch, [CONFIRMED_SLIDE, *warnings], districts=districts)
    body = plan(s).json()
    assert body["status"] == "ok" and kinds(body) == ["fastest", "fewer_hazards"]
    assert body["routes"][1]["geometry"]["coordinates"] == DETOUR


def test_the_step_down_goes_on_while_a_confirmed_block_is_still_passed(s, monkeypatch):
    def answer(n_rings):        # all areas: a route that still crosses the slide
        return [route(DIRECT, 41, 61)] if n_rings == 2 else [route(DETOUR, 52, 80)]
    fire = item("api_suggestion", ["fire"], 30.25, 78.10, source_kind="satellite_fire")
    fake = Fake(monkeypatch, [CONFIRMED_SLIDE, fire], with_exclusions=answer)
    body = plan(s).json()
    assert [len(c) for c in fake.calls] == [0, 2, 1]
    assert body["status"] == "ok" and body["routes"][-1]["geometry"]["coordinates"] == DETOUR


def test_a_block_around_the_start_is_a_warning_not_no_way_around(s, monkeypatch):
    """Review #2: the trip cannot avoid an area it starts in."""
    at_start = item("moderated_incident", ["landslide"], 30.322, 78.031)
    Fake(monkeypatch, [at_start])
    body = plan(s).json()
    assert body["status"] == "ok" and "message" not in body
    assert body["warnings"] == [ROUTING.text("start_inside", "en",
                                             hazards="Landslide near Tapovan (CONFIRMED)")]


def test_a_district_warning_is_never_avoided_inside_its_district(s, monkeypatch):
    """Review #3: 'Avoids IMD Orange warning: Fog - Tehri Garhwal' on a route that is all in
    Tehri Garhwal (the warning's map pin is near the fastest road only)."""
    imd = item("api_suggestion", ["fog"], 30.21, 78.14, source_kind="official_warning",
               title="IMD Orange warning: Fog - Tehri Garhwal")
    Fake(monkeypatch, [CONFIRMED_SLIDE, imd])
    fewer = plan(s).json()["routes"][1]
    assert titles(fewer["hazards_avoided"]) == ["Landslide near Tapovan"]
    assert "Fog" not in fewer["why"]


def test_fewest_is_only_claimed_after_a_real_comparison(s, monkeypatch, settings):
    """Review #4: with the OSRM fallback, Valhalla failing later or a quieter route rejected as
    too slow, the single route is just "Fastest"."""
    osrm = settings.model_copy(update={"valhalla_url": "", "osrm_url": "http://osrm.test"})
    Fake(monkeypatch, [CONFIRMED_SLIDE])
    r = plan(osrm).json()["routes"][0]
    assert r["fewest_hazards"] is False and r["name"] == ROUTING.text("fastest", "en")
    Fake(monkeypatch, [CONFIRMED_SLIDE], with_exclusions=lambda n: "down")
    assert plan(s).json()["routes"][0]["fewest_hazards"] is False
    news = item("api_suggestion", ["landslide"], 30.2, 78.15, source_kind="news")
    slow = 60 * ROUTING.fewer_hazards.max_extra_time + 1
    Fake(monkeypatch, [news], direct_extra=[route(OTHER, 45, slow)])
    assert plan(s).json()["routes"][0]["fewest_hazards"] is False
    Fake(monkeypatch)
    assert plan(s).json()["routes"][0]["fewest_hazards"] is True


def test_the_hazard_count_includes_district_warnings(s, monkeypatch):
    """Review #5: a route in a district under an official warning never shows 'No known
    hazards'."""
    Fake(monkeypatch, [RAIN_WARNING])
    r = plan(s).json()["routes"][0]
    assert r["hazards_on_route"] == [] and r["hazards_count"] == 1


def test_far_away_areas_do_not_make_a_too_many_areas_warning(s, monkeypatch):
    """Review #7: in fire season the pool holds many fires; only areas on the route are named."""
    far = [item("api_suggestion", ["fire"], 30.9 + k * 0.01, 79.5, source_kind="satellite_fire",
                title=f"Far fire {k}") for k in range(12)]
    Fake(monkeypatch, [CONFIRMED_SLIDE, *far])
    assert not any("Far fire" in w for w in plan(s).json()["warnings"])


def test_too_long_for_the_engine_is_said_in_the_page_language(s, monkeypatch):
    """Review #9: Valhalla's distance limit (error 154) came back in English only."""
    from cheqworld.journeys.valhalla import TripTooLong

    Fake(monkeypatch)

    async def too_long(*a, **k):
        raise TripTooLong("too long")
    monkeypatch.setattr(service, "valhalla_routes", too_long)
    res = plan(s, lang="hi", mode="walk")
    assert res.status_code == 422
    assert res.json()["detail"] == ROUTING.text("too_long", "hi")


def test_a_route_with_only_district_warnings_says_so(s, monkeypatch):
    """Live check 16 Dec 2026: the chip said '2 known hazards' (IMD fog warnings for the
    districts) while the card said 'No known hazards on this road right now'."""
    Fake(monkeypatch, [RAIN_WARNING])
    assert plan(s).json()["routes"][0]["why"] == ROUTING.text("why_district", "en")
    assert plan(s, lang="hi").json()["routes"][0]["why"] == ROUTING.text("why_district", "hi")
