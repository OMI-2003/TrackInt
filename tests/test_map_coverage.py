"""Uttarakhand on the map (Omar, 1 Dec 2026): `GET /v1/map/coverage` gives the state border and
its districts, the same lines the backend checks reports against (OpenStreetMap, simplified)."""

from fastapi.testclient import TestClient

from cheqworld.main import create_app


def coverage(s):
    with TestClient(create_app(s)) as client:
        return client.get("/v1/map/coverage")


def test_coverage_has_the_state_and_only_its_districts(fa):
    res = coverage(fa)
    assert res.status_code == 200, res.text
    body = res.json()
    state = body["state"]
    assert (state["name"], state["name_hi"]) == ("Uttarakhand", "उत्तराखण्ड")
    assert state["bbox"] == [78, 29, 80, 31]
    assert state["geometry"]["type"] in ("Polygon", "MultiPolygon")
    districts = {d["name"]: d for d in body["districts"]}
    assert set(districts) == {"Dehradun", "Chamoli"}           # never a neighbour's (Meerut)
    assert districts["Dehradun"]["name_hi"] == "देहरादून"
    assert districts["Chamoli"]["geometry"]["type"] in ("Polygon", "MultiPolygon")
    assert (body["attribution"], body["licence"]) == (
        "(c) OpenStreetMap contributors", "ODbL-1.0")
    assert body["border_margin_m"] == 1000
    assert body["notice"]["en"] and body["notice"]["hi"]


def test_coverage_without_boundaries(settings):
    body = coverage(settings).json()
    assert body["state"] is None and body["districts"] == []


def test_coverage_is_public(fa):
    assert coverage(fa).status_code == 200                    # no login header sent
