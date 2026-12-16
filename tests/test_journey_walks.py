"""Treks (Omar, 16 Dec 2026: routing must cover every place). Kedarnath, Yamunotri, Hemkund Sahib:
the car route ends at the trailhead (Gaurikund), then a WALKING part on the mapped path. Valhalla
gives the path (costing "pedestrian"); the walking time uses config/routing.yaml walk.speed_kmh
(mountain paths climb: Valhalla's flat 5 km/h is far too fast). Hazards near the path are listed,
never "routed around" on foot. The engines are faked here."""

import asyncio

import pytest
from apiutil import run_db as run
from test_journeys_api import ROUTING, Fake, item, plan, s  # noqa: F401  (s: fixture)

from cheqworld.db import repo
from cheqworld.geo.routing import NoRouteFound, RoutingUnavailable
from cheqworld.journeys import service
from cheqworld.schemas.common import GeoPoint, SourceRef
from cheqworld.schemas.records import Place

ROAD_END = (30.11, 78.27)                 # the last point of DIRECT (lat, lon)
TEMPLE = {"lat": 30.11, "lon": 78.40}     # 12.5 km east of the road end, on foot only
PATH = [[78.27, 30.11], [78.33, 30.12], [78.37, 30.11], [78.40, 30.11]]
OSM = SourceRef(id="osm_geofabrik", name="OpenStreetMap", type="recognized_org")


class Walks:
    def __init__(self, monkeypatch, answer=None, *, km=14.0):
        self.calls = []

        async def walk(settings, origin, dest, *, max_hiking_difficulty=1, client=None):
            self.difficulty = max_hiking_difficulty
            self.calls.append((origin, dest))
            if isinstance(answer, Exception):
                raise answer
            coords = answer if answer is not None else PATH
            return {"distance_m": km * 1000.0, "duration_s": km * 720.0, "coords": coords}
        monkeypatch.setattr(service, "valhalla_walk", walk)


@pytest.fixture
def trailhead(s):  # noqa: F811
    gaurikund = Place(place_key="osm:g1", name="Gaurikund", kind="village",
                      names_lower=["gaurikund", "गौरीकुंड"], alt_names=["गौरीकुंड"],
                      location=GeoPoint.from_latlon(30.112, 78.272), district="Rudraprayag",
                      source=OSM)
    temple = Place(place_key="osm:t1", name="Gaurikund Temple", kind="temple",
                   names_lower=["gaurikund temple"], search_only=True,
                   location=GeoPoint.from_latlon(30.1101, 78.2701), source=OSM)

    async def seed(conn):
        await repo.upsert_places(conn, [gaurikund, temple])
    asyncio.run(run(s, seed))
    return s


def test_a_destination_off_the_road_gets_a_walking_part(trailhead, monkeypatch):
    Fake(monkeypatch)
    walks = Walks(monkeypatch)
    body = plan(trailhead, destination=TEMPLE).json()
    [walk] = body["walks"]
    assert walks.calls == [(ROAD_END, (TEMPLE["lat"], TEMPLE["lon"]))]
    assert walk["part"] == "end" and walk["distance_m"] == 14000
    # 14 km at 2-3 km/h (config), not Valhalla's 2.8 h
    assert walk["time_estimate"] == {"min_s": 16800, "max_s": 25200}
    assert walk["road_point"] == {"lat": 30.11, "lon": 78.27}
    assert walk["road_place"] == "Gaurikund"              # a village, never the temple
    assert walk["geometry"] == {"type": "LineString", "coordinates": PATH}
    assert "Gaurikund" in walk["text"] and "14.0 km" in walk["text"]
    assert "5-7 h" in walk["text"]
    # the old "about X km from the nearest mapped road" warning is replaced by the walk
    assert not any("destination is about" in w for w in body["warnings"])


def test_a_start_off_the_road_gets_a_walking_part_too(trailhead, monkeypatch):
    Fake(monkeypatch)
    hut = {"lat": 30.40, "lon": 78.03}                   # ~9 km north of the road start
    walks = Walks(monkeypatch, [[78.03, 30.40], [78.03, 30.32]], km=10.0)
    body = plan(trailhead, origin=hut).json()
    assert [w["part"] for w in body["walks"]] == ["start"]
    assert walks.calls == [((30.40, 78.03), (30.32, 78.03))]


def test_near_the_road_there_is_no_walk(trailhead, monkeypatch):
    Fake(monkeypatch)
    walks = Walks(monkeypatch)
    body = plan(trailhead).json()
    assert body["walks"] == [] and walks.calls == []


@pytest.mark.parametrize("error", [NoRouteFound("no path"), RoutingUnavailable("down")])
def test_no_mapped_path_keeps_the_old_warning(trailhead, monkeypatch, error):
    Fake(monkeypatch)
    Walks(monkeypatch, error)
    body = plan(trailhead, destination=TEMPLE).json()
    assert body["walks"] == []
    assert any("destination is about 12.5 km from the nearest mapped road" in w
               for w in body["warnings"])


def test_a_very_long_walk_is_not_offered(trailhead, monkeypatch):
    Fake(monkeypatch)
    Walks(monkeypatch, km=60.0)                         # more than walk.max_km
    body = plan(trailhead, destination=TEMPLE).json()
    assert body["walks"] == []
    assert any("destination is about" in w for w in body["warnings"])


def test_a_path_that_stops_short_says_so(trailhead, monkeypatch):
    Fake(monkeypatch)
    Walks(monkeypatch, PATH[:3], km=10.0)               # ends ~2.9 km before the temple
    body = plan(trailhead, destination=TEMPLE).json()
    assert len(body["walks"]) == 1
    assert any("path ends about 2.9 km before the destination" in w for w in body["warnings"])


def test_hazards_near_the_path_are_listed_on_the_walk(trailhead, monkeypatch):
    slide = item("unverified_report", ["landslide"], 30.11, 78.37,
                 title="Landslide on the path")
    Fake(monkeypatch, [slide])
    Walks(monkeypatch)
    body = plan(trailhead, destination=TEMPLE).json()
    assert [h["title"] for h in body["walks"][0]["hazards_on_walk"]] == [
        "Landslide on the path"]


def test_no_walk_with_the_osrm_fallback(trailhead, monkeypatch):
    Fake(monkeypatch, valhalla_up=False)
    walks = Walks(monkeypatch)
    body = plan(trailhead, destination=TEMPLE).json()
    assert body["engine"] == "osrm" and body["walks"] == [] and walks.calls == []


def test_walk_text_in_hindi(trailhead, monkeypatch):
    Fake(monkeypatch)
    Walks(monkeypatch)
    walk = plan(trailhead, destination=TEMPLE, lang="hi").json()["walks"][0]
    assert "पैदल" in walk["text"] and "गौरीकुंड" in walk["text"]


def test_walk_settings_are_in_the_config():
    assert ROUTING.walk_speed_kmh == (2.0, 3.0)
    assert ROUTING.walk_min_gap_m == 1000 and ROUTING.walk_max_km == 40


def test_demo_finds_the_region_road_map(tmp_path):
    """R4 (16 Dec 2026): OSRM's files are region.osrm* (Uttarakhand + Delhi / Chandigarh)."""
    from cheqworld.config import Settings
    from cheqworld.demo import osrm_data_present

    local = Settings(_env_file=None, local_tools_dir=tmp_path)
    (tmp_path / "osrm").mkdir()
    assert not osrm_data_present(local)
    (tmp_path / "osrm" / "region.osrm.mldgr").write_bytes(b"x")
    assert osrm_data_present(local)


# ------------------------------------------------------------------ review fixes (16 Dec 2026)
def test_mountain_paths_are_allowed_up_to_the_configured_difficulty(trailhead, monkeypatch):
    """Review #1: Valhalla's default (1 = easy hiking) skips real Himalayan paths (Sankri ->
    Kedarkantha: 19 km detour instead of 9.3 km). Alpine routes (4-6) stay out."""
    Fake(monkeypatch)
    walks = Walks(monkeypatch)
    plan(trailhead, destination=TEMPLE)
    assert walks.difficulty == ROUTING.walk_max_hiking_difficulty == 3


def test_both_ends_off_the_road_give_two_walks(trailhead, monkeypatch):
    Fake(monkeypatch)
    Walks(monkeypatch)
    body = plan(trailhead, origin={"lat": 30.40, "lon": 78.03}, destination=TEMPLE).json()
    assert [w["part"] for w in body["walks"]] == ["start", "end"]


def test_no_walk_is_tried_when_valhalla_failed(trailhead, monkeypatch):
    """Review #7: Valhalla down on the second call: don't wait for it twice more."""
    from test_journeys_api import CONFIRMED_SLIDE

    Fake(monkeypatch, [CONFIRMED_SLIDE], with_exclusions=lambda n: "down")
    walks = Walks(monkeypatch)
    body = plan(trailhead, destination=TEMPLE).json()
    assert body["walks"] == [] and walks.calls == []
    assert any("destination is about" in w for w in body["warnings"])


def test_walk_mode_has_no_separate_walking_part(trailhead, monkeypatch):
    """16 Dec 2026: in walk mode the whole route is already on foot (Valhalla pedestrian)."""
    Fake(monkeypatch)
    walks = Walks(monkeypatch)
    body = plan(trailhead, destination=TEMPLE, mode="walk").json()
    assert body["walks"] == [] and walks.calls == []
    assert any("destination is about" in w for w in body["warnings"])


def test_bike_trips_get_the_walking_part_too(trailhead, monkeypatch):
    Fake(monkeypatch)
    Walks(monkeypatch)
    assert len(plan(trailhead, destination=TEMPLE, mode="bike").json()["walks"]) == 1


@pytest.mark.parametrize(("km", "words"), [(1.5, "30-45 min"), (0.4, "10 min"),
                                           (14.0, "5-7 h"), (3.5, "1-2 h"), (2.9, "60-85 min")])
def test_walking_time_words(km, words):
    t = service._walk_time(km * 1000, ROUTING)
    assert service._time_words(t, ROUTING, "en") == words
