"""Valhalla routing client for the journey planner (no network: a fake Valhalla answers via
httpx.MockTransport). Valhalla can exclude areas, which OSRM cannot (Omar, 2 Dec 2026)."""

import asyncio
import json

import httpx
import pytest

from cheqworld.config import Settings
from cheqworld.geo.routing import NoRouteFound, RoutingUnavailable
from cheqworld.journeys.valhalla import decode_polyline6, valhalla_routes

URL = "http://valhalla.test:8002"


def encode6(points):
    """Test helper: Google polyline encoding with 6 decimals, points as (lat, lon)."""
    out, last = [], (0, 0)
    for lat, lon in points:
        cur = (round(lat * 1e6), round(lon * 1e6))
        for value in (cur[0] - last[0], cur[1] - last[1]):
            value = ~(value << 1) if value < 0 else value << 1
            while value >= 0x20:
                out.append(chr((0x20 | (value & 0x1F)) + 63))
                value >>= 5
            out.append(chr(value + 63))
        last = cur
    return "".join(out)


ROAD = [(30.3245, 78.0322), (30.2, 78.15), (30.1086, 78.2676)]
DETOUR = [(30.3245, 78.0322), (30.25, 78.3), (30.1086, 78.2676)]


def trip(points, km, secs):
    return {"trip": {"status": 0, "summary": {"length": km, "time": secs},
                     "legs": [{"shape": encode6(points), "summary": {"length": km,
                                                                       "time": secs}}]}}


OK = {**trip(ROAD, 42.2, 2550.0), "alternates": [trip(DETOUR, 51.0, 3300.0)]}


def client(status=200, body=None, seen=None, exc=None, raw=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if exc:
            raise exc
        if raw is not None:
            return httpx.Response(status, text=raw)
        return httpx.Response(status, json=OK if body is None else body)
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def settings():
    return Settings(_env_file=None, valhalla_url=URL)


def plan(**kw):
    c = kw.pop("c")
    return asyncio.run(valhalla_routes(settings(), (30.3245, 78.0322), (30.1086, 78.2676),
                                       client=c, **kw))


def test_polyline6_round_trip_gives_lon_lat():
    assert decode_polyline6(encode6(ROAD)) == [[78.0322, 30.3245], [78.15, 30.2],
                                               [78.2676, 30.1086]]


def test_request_and_answer():
    seen = []
    area = [[78.1, 30.1], [78.2, 30.1], [78.2, 30.2], [78.1, 30.1]]
    routes = plan(c=client(seen=seen), exclude=[area], alternates=2)
    body = json.loads(seen[0].content)
    assert str(seen[0].url) == URL + "/route"
    assert body["costing"] == "auto" and body["alternates"] == 2
    assert body["locations"] == [{"lat": 30.3245, "lon": 78.0322},
                                 {"lat": 30.1086, "lon": 78.2676}]
    assert body["exclude_polygons"] == [area]
    assert [r["distance_m"] for r in routes] == [42200.0, 51000.0]
    assert [r["duration_s"] for r in routes] == [2550.0, 3300.0]
    assert routes[0]["coords"][0] == [78.0322, 30.3245]


def test_no_exclusions_sends_no_exclude_key():
    seen = []
    plan(c=client(seen=seen))
    assert "exclude_polygons" not in json.loads(seen[0].content)


@pytest.mark.parametrize("code", [442, 171, 170])
def test_no_route_codes(code):
    with pytest.raises(NoRouteFound):
        plan(c=client(400, {"error_code": code, "error": "No path could be found",
                            "status_code": 400}))


@pytest.mark.parametrize("kw", [{"status": 500, "body": {"error": "boom"}},
                                {"exc": httpx.ConnectError("down")},
                                {"exc": httpx.ReadTimeout("slow")},
                                {"body": {}},
                                {"raw": "<html>proxy error</html>"},
                                {"body": {"trip": {"legs": []}}}])
def test_unusable_answers_mean_unavailable(kw):
    with pytest.raises(RoutingUnavailable):
        plan(c=client(**kw))


def test_not_configured_is_unavailable():
    with pytest.raises(RoutingUnavailable):
        asyncio.run(valhalla_routes(Settings(_env_file=None), (30.3, 78.0), (30.1, 78.2)))


# ------------------------------------------------------------- treks (16 Dec 2026)
def test_walking_path_uses_the_pedestrian_costing():
    from cheqworld.journeys.valhalla import valhalla_walk

    seen = []
    walk = asyncio.run(valhalla_walk(settings(), (30.3245, 78.0322), (30.1086, 78.2676),
                                     client=client(seen=seen, body=trip(ROAD, 14.8, 10656.0))))
    body = json.loads(seen[0].content)
    assert body["costing"] == "pedestrian" and "alternates" not in body
    assert walk["distance_m"] == 14800.0 and walk["coords"][0] == [78.0322, 30.3245]


def test_walking_path_not_found():
    from cheqworld.journeys.valhalla import valhalla_walk

    with pytest.raises(NoRouteFound):
        asyncio.run(valhalla_walk(settings(), (30.3, 78.0), (30.1, 78.2), client=client(
            status=400, body={"error_code": 442, "error": "No path could be found"})))


def test_walking_path_allows_mountain_paths():
    from cheqworld.journeys.valhalla import valhalla_walk

    seen = []
    asyncio.run(valhalla_walk(settings(), (31.08, 78.18), (31.02, 78.17), max_hiking_difficulty=3,
                              client=client(seen=seen, body=trip(ROAD, 9.3, 6700.0))))
    body = json.loads(seen[0].content)
    assert body["costing_options"] == {"pedestrian": {"max_hiking_difficulty": 3}}


# ------------------------------------------------------- travel modes (16 Dec 2026)
def test_costing_and_its_options_are_sent():
    seen = []
    plan(c=client(seen=seen), costing="motorcycle")
    plan(c=client(seen=seen), costing="pedestrian",
         costing_options={"pedestrian": {"max_hiking_difficulty": 3}})
    first, second = (json.loads(r.content) for r in seen)
    assert first["costing"] == "motorcycle" and "costing_options" not in first
    assert second["costing"] == "pedestrian"
    assert second["costing_options"] == {"pedestrian": {"max_hiking_difficulty": 3}}


def test_a_trip_over_the_engine_distance_limit_is_no_route():
    """Valhalla error 154: "Path distance exceeds the max distance limit" (e.g. 250 km on foot)."""
    with pytest.raises(NoRouteFound, match="too long"):
        plan(c=client(400, {"error_code": 154, "error": "Path distance exceeds the max "
                                                         "distance limit", "status_code": 400}))
