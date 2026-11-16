"""OSRM routing client and /v1/routes (no network: a fake OSRM answers via httpx.MockTransport)."""

import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from cheqworld.api import routes_public
from cheqworld.config import Settings
from cheqworld.geo import routing
from cheqworld.geo.routing import (
    NoRouteFound,
    RoutingUnavailable,
    osrm_routes,
    waypoint_warnings,
)
from cheqworld.main import create_app

OSRM = "http://osrm.test:5000"
DEHRADUN = (30.3245, 78.0322)
RISHIKESH = (30.1086, 78.2676)

# Shape of a real OSRM 6.0 answer (Dehradun -> Rishikesh, 16 Nov 2026), geometry shortened.
OK_BODY = {
    "code": "Ok",
    "routes": [{"distance": 42213.4, "duration": 2580.1, "weight": 2580.1,
                "geometry": {"type": "LineString",
                             "coordinates": [[78.0322, 30.3245], [78.15, 30.2],
                                             [78.2676, 30.1086]]},
                "legs": []}],
    "waypoints": [{"name": "Rajpur Road", "location": [78.0322, 30.3245], "distance": 3.2},
                  {"name": "", "location": [78.2676, 30.1086], "distance": 2400.0}],
}


def fake_client(status=200, body=None, seen=None, exc=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if exc:
            raise exc
        return httpx.Response(status, json=body if body is not None else OK_BODY)
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def run(coro):
    return asyncio.run(coro)


def osrm_settings() -> Settings:
    return Settings(osrm_url=OSRM)


def test_request_uses_lon_lat_order_and_returns_routes():
    seen: list[httpx.Request] = []
    found = run(osrm_routes(osrm_settings(), DEHRADUN, RISHIKESH, client=fake_client(seen=seen)))
    [req] = seen
    assert req.url.path == "/route/v1/driving/78.0322,30.3245;78.2676,30.1086"
    assert req.url.params["geometries"] == "geojson" and req.url.params["overview"] == "full"
    assert found["routes"][0]["distance"] == 42213.4 and len(found["waypoints"]) == 2


def test_not_configured_is_unavailable():
    with pytest.raises(RoutingUnavailable, match="not configured"):
        run(osrm_routes(Settings(osrm_url=""), DEHRADUN, RISHIKESH))


@pytest.mark.parametrize("code", ["NoRoute", "NoSegment"])
def test_no_route_is_reported_as_no_route(code):
    client = fake_client(400, {"code": code, "message": "Impossible route"})
    with pytest.raises(NoRouteFound, match=code):
        run(osrm_routes(osrm_settings(), DEHRADUN, (35.0, 90.0), client=client))


def test_point_far_outside_the_map_is_no_route():
    # Real OSRM behaviour: a destination in Mumbai was snapped 1,131.7 km to an Uttarakhand road.
    body = {**OK_BODY, "waypoints": [OK_BODY["waypoints"][0],
                                     {"name": "", "location": [79.0, 29.5], "distance": 1131700.0}]}
    with pytest.raises(NoRouteFound, match="destination is outside the routing map area"):
        run(osrm_routes(osrm_settings(), DEHRADUN, (19.07, 72.87), client=fake_client(200, body)))


def test_server_errors_and_connection_errors_are_unavailable():
    with pytest.raises(RoutingUnavailable, match="HTTP 500"):
        run(osrm_routes(osrm_settings(), DEHRADUN, RISHIKESH,
                        client=fake_client(500, {"code": "InternalError"})))
    with pytest.raises(RoutingUnavailable, match="ConnectError"):
        run(osrm_routes(osrm_settings(), DEHRADUN, RISHIKESH,
                        client=fake_client(exc=httpx.ConnectError("refused"))))


def test_far_from_road_warning():
    [warning] = waypoint_warnings(OK_BODY["waypoints"])
    assert warning.startswith("The destination is about 2.4 km from the nearest mapped road")
    assert waypoint_warnings([{"distance": 999.0}, {"distance": 0}]) == []


def test_route_notice_never_claims_safety_and_flags_hill_times():
    assert "does NOT mean the route is safe" in routing.ROUTE_NOTICE
    assert "hill areas" in routing.ROUTE_NOTICE


@pytest.fixture
def api_with_fake_osrm(settings, monkeypatch):
    body = {"value": OK_BODY, "status": 200}

    async def fake_osrm_routes(s, origin, dest, alternatives=True):
        return await osrm_routes(s, origin, dest, alternatives,
                                 client=fake_client(body["status"], body["value"]))

    monkeypatch.setattr(routes_public, "osrm_routes", fake_osrm_routes)
    app = create_app(settings.model_copy(update={"osrm_url": OSRM}))
    return app, body


def test_routes_endpoint_returns_route_warnings_and_notice(api_with_fake_osrm):
    app, _ = api_with_fake_osrm
    with TestClient(app) as client:
        res = client.post("/v1/routes", json={
            "origin_lat": DEHRADUN[0], "origin_lon": DEHRADUN[1],
            "dest_lat": RISHIKESH[0], "dest_lon": RISHIKESH[1]})
        assert res.status_code == 200, res.text
        out = res.json()
        [route] = out["routes"]
        assert route["distance_m"] == 42213.4 and route["duration_s"] == 2580.1
        assert route["geometry"]["type"] == "LineString"
        assert route["known_hazards_near_route"] == []
        assert len(out["warnings"]) == 1 and "hill areas" in out["notice"]
        assert any(s["id"] == "osrm" for s in out["sources"])


def test_routes_endpoint_no_route_is_422(api_with_fake_osrm):
    app, body = api_with_fake_osrm
    body.update(status=400, value={"code": "NoSegment", "message": "Could not find a match"})
    with TestClient(app) as client:
        res = client.post("/v1/routes", json={"origin_lat": 30.3, "origin_lon": 78.0,
                                              "dest_lat": 35.0, "dest_lon": 90.0})
        assert res.status_code == 422 and "No road route found" in res.json()["detail"]
