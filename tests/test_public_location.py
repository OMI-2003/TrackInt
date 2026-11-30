"""Bug audit 30 Nov 2026, must-fix 3 (CLAUDE.md hard rule 3: never expose a reporter's exact
location; public = about 1 km). A confirmed incident takes the first report's exact GPS point:
the public feed, the alert page, route hazards and push messages show it rounded to 2 decimals
(about 1 km); moderators still see the exact point."""

import asyncio

from apiutil import MOD, run_db
from fastapi.testclient import TestClient
from test_fast_alert_gate import report

from cheqworld.config_files import load_alert_rules
from cheqworld.core.enums import EventTiming, LifecycleState
from cheqworld.db import repo
from cheqworld.geo.routing import hazards_near_route
from cheqworld.main import create_app
from cheqworld.notifications.deliver import message_for
from cheqworld.schemas.common import GeoPoint
from cheqworld.schemas.records import Incident


def published_incident(s, lat: float, lon: float) -> str:
    inc = Incident(title="Landslide now", timing=EventTiming.LIVE, categories=["landslide"],
                   location=GeoPoint.from_latlon(lat, lon), state=LifecycleState.VERIFIED,
                   published=True, publish_label="Verified", created_by="mod1")
    asyncio.run(run_db(s, lambda c: repo.insert_incident(c, inc)))
    return inc.id


def test_confirmed_report_is_public_only_to_about_1_km(fa):
    report(fa, "Flash flood in the river near the school", lat=30.512345, lon=79.567891)
    with TestClient(create_app(fa)) as client:
        [group] = client.get("/v1/review/unverified", headers=MOD).json()
        res = client.post(f"/v1/review/unverified/{group['id']}/confirm", headers=MOD,
                          json={"basis": "saw_myself"})
        assert res.status_code == 200, res.text
        inc = res.json()["incident_id"]
        [item] = [a for a in client.get("/v1/alerts").json()["alerts"] if a["id"] == inc]
        page = client.get(f"/v1/alerts/{inc}").json()
        exact = client.get(f"/v1/incidents/{inc}", headers=MOD).json()["location"]
    assert item["location"]["coordinates"] == [79.57, 30.51]
    assert page["location"]["coordinates"] == [79.57, 30.51]
    assert exact["coordinates"] == [79.567891, 30.512345]      # moderators: exact


def test_route_hazards_use_the_rounded_point(fa):
    inc = published_incident(fa, 30.5134, 79.5)        # rounded: 30.51 -> ~1.11 km from line
    rules = load_alert_rules(fa.config_dir)
    line = [[79.4, 30.5], [79.6, 30.5]]
    hazards = asyncio.run(run_db(fa, lambda c: hazards_near_route(c, fa, rules, line)))
    [h] = [h for h in hazards if h["id"] == inc]
    assert h["point"]["coordinates"] == [79.5, 30.51]
    # From the rounded point (0.01 degree of latitude), not the exact one (~1.49 km).
    assert 1100 < h["distance_from_route_m"] < 1120


def test_incident_push_uses_the_rounded_point(fa):
    inc = published_incident(fa, 30.512345, 79.567891)
    row = {"kind": "incident", "fast_alert_id": None, "incident_id": inc,
           "message_title": "Verified: Landslide now", "message_body": "body", "is_mock": False}
    msg = asyncio.run(run_db(fa, lambda c: message_for(c, fa, row)))
    assert (msg.lat, msg.lon) == (30.51, 79.57)
    assert msg.district == "Chamoli"                   # the district still comes from the
                                                       # exact point (never shown itself)


def test_route_point_and_distance_agree_on_a_halfway_value(fa):
    """Found while fixing: SQL and Python round 30.005 differently (30.01 vs 30.0), which gave a
    point ON the route with a distance of 1.1 km. One rounding (Python) for both."""
    inc = published_incident(fa, 30.005, 79.5)
    rules = load_alert_rules(fa.config_dir)
    line = [[79.4, 30.0], [79.6, 30.0]]
    hazards = asyncio.run(run_db(fa, lambda c: hazards_near_route(c, fa, rules, line)))
    [h] = [h for h in hazards if h["id"] == inc]
    lon, lat = h["point"]["coordinates"]
    assert lat == 30.0 and h["distance_from_route_m"] < 10
