"""Incidents created from phone-GPS reports get the nearest place name (fixed 18 Nov 2026), so
the app can say "near Joshimath" instead of nothing."""

import asyncio

from apiutil import MOD, drain_worker, event_id_for
from apiutil import run_db as run
from fastapi.testclient import TestClient
from test_place_matching_pipeline import place

from cheqworld.db import repo
from cheqworld.main import create_app


def incident_from(settings, data) -> dict:
    with TestClient(create_app(settings)) as client:
        rid = client.post("/v1/reports", data={"report_type": "text", **data}).json()["report_id"]
        drain_worker(settings)
        tid = client.get(f"/v1/events/{event_id_for(settings, rid)}",
                         headers=MOD).json()["event"]["review"]["task_id"]
        client.post(f"/v1/review/tasks/{tid}/claim", headers=MOD)
        inc = client.post(f"/v1/review/tasks/{tid}/decision", headers=MOD, json={
            "decision": "create_incident", "title": "Landslide", "timing_override": "LIVE",
            "confirmed_categories": ["landslide"]}).json()["incident_id"]
        return client.get(f"/v1/incidents/{inc}", headers=MOD).json()


def _places(settings):
    asyncio.run(run(settings, lambda c: repo.upsert_places(c, [
        place(10, "Joshimath", "town", 30.555, 79.565, "Chamoli"),
        place(11, "Almora", "town", 29.597, 79.659, "Almora")])))


def test_gps_incident_gets_nearest_place(settings):
    _places(settings)
    inc = incident_from(settings, {"text": "Landslide on the road", "lat": "30.56",
                                   "lon": "79.57", "accuracy_m": "20"})
    assert inc["place_name"] == "Joshimath"


def test_named_place_kept(settings):
    _places(settings)
    inc = incident_from(settings, {"text": "Landslide on the road near Almora"})
    assert inc["place_name"] == "Almora"


def test_no_place_within_10km_stays_empty(settings):
    _places(settings)
    inc = incident_from(settings, {"text": "Landslide on the road", "lat": "30.9",
                                   "lon": "78.1", "accuracy_m": "20"})
    assert inc["place_name"] is None


import pytest  # noqa: E402


@pytest.mark.parametrize("lat, lon, expected", [(29.946, 78.165, "Haridwar"),
                                                 (30.151, 78.779, "Pauri")])
def test_place_name_follows_the_moderators_location(settings, lat, lon, expected):
    """Review 18 Nov: a two-town report placed by the moderator gets the name of the place the
    moderator chose, not an arbitrary one of the matched names."""
    asyncio.run(run(settings, lambda c: repo.upsert_places(c, [
        place(20, "Haridwar", "town", 29.945, 78.164, "Haridwar"),
        place(21, "Pauri", "town", 30.152, 78.78, "Pauri Garhwal")])))
    with TestClient(create_app(settings)) as client:
        rid = client.post("/v1/reports", data={
            "report_type": "text", "text": "Crowd crush risk at Pauri and Haridwar"}
        ).json()["report_id"]
        drain_worker(settings)
        tid = client.get(f"/v1/events/{event_id_for(settings, rid)}",
                         headers=MOD).json()["event"]["review"]["task_id"]
        client.post(f"/v1/review/tasks/{tid}/claim", headers=MOD)
        inc = client.post(f"/v1/review/tasks/{tid}/decision", headers=MOD, json={
            "decision": "create_incident", "title": "Crowd", "timing_override": "LIVE",
            "confirmed_categories": ["other"], "location_lat": lat,
            "location_lon": lon}).json()["incident_id"]
        assert client.get(f"/v1/incidents/{inc}", headers=MOD).json()["place_name"] == expected


def test_real_incident_never_gets_mock_name(settings):
    from cheqworld.schemas.common import GeoPoint as GP
    from cheqworld.schemas.records import Place

    mock_town = Place(place_key="mock:Fake", name="MOCK Fake Town", names_lower=["mock fake town"],
                      kind="town", location=GP.from_latlon(30.56, 79.57), district="Chamoli",
                      source=place(1, "x", "town", 0, 0, "x").source, is_mock=True)
    asyncio.run(run(settings, lambda c: repo.upsert_places(c, [mock_town])))
    inc = incident_from(settings, {"text": "Landslide on the road", "lat": "30.56",
                                   "lon": "79.57", "accuracy_m": "20"})
    assert inc["place_name"] is None
