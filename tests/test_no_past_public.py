"""Bug audit 30 Nov 2026, must-fix 2 (CLAUDE.md hard rule 2: only present and future calamities
are shown to the public). A past event (timing POST) cannot be published, a group cannot be
confirmed as "over", and an incident that was published with POST timing anyway (e.g. before
this fix) stays out of every public view. Made-up districts (test_boundaries): "Chamoli" =
lon 79..80, lat 30..31."""

import asyncio

from apiutil import MOD, run_db
from fastapi.testclient import TestClient
from test_fast_alert_followup import decide
from test_fast_alert_gate import report

from cheqworld.config_files import load_alert_rules
from cheqworld.core.enums import EventTiming, LifecycleState
from cheqworld.db import repo
from cheqworld.geo.routing import hazards_near_route
from cheqworld.main import create_app
from cheqworld.schemas.common import GeoPoint
from cheqworld.schemas.records import Incident

OVER = "This event is over"


def published_incident(s, title: str, timing: EventTiming, lat: float, lon: float = 79.5) -> str:
    inc = Incident(title=title, timing=timing, categories=["landslide"],
                   location=GeoPoint.from_latlon(lat, lon), state=LifecycleState.VERIFIED,
                   published=True, publish_label="Verified", created_by="mod1")
    asyncio.run(run_db(s, lambda c: repo.insert_incident(c, inc)))
    return inc.id


def test_publish_refuses_a_past_incident(fa):
    rid = report(fa, "Landslide near the village, road blocked")
    with TestClient(create_app(fa)) as client:
        inc = decide(client, fa, rid, decision="create_incident", title="Old landslide",
                     confirmed_categories=["landslide"], timing_override="POST")["incident_id"]
        res = client.post(f"/v1/incidents/{inc}/publish", headers=MOD)
        assert res.status_code == 409 and OVER in res.json()["detail"]
        assert client.get(f"/v1/incidents/{inc}", headers=MOD).json()["published"] is False
        assert all(a["id"] != inc for a in client.get("/v1/alerts").json()["alerts"])


def test_group_confirm_refuses_past_timing_and_writes_nothing(fa):
    report(fa, "Flash flood in the river near the school")
    with TestClient(create_app(fa)) as client:
        [group] = client.get("/v1/review/unverified", headers=MOD).json()
        res = client.post(f"/v1/review/unverified/{group['id']}/confirm", headers=MOD,
                          json={"basis": "saw_myself", "timing": "POST"})
        assert res.status_code == 409 and OVER in res.json()["detail"]
        assert client.get("/v1/incidents", headers=MOD).json() == []
        [after] = client.get("/v1/review/unverified", headers=MOD).json()
        assert after["status"] == "active"


def test_a_published_past_incident_stays_out_of_every_public_view(fa):
    past = published_incident(fa, "Old landslide", EventTiming.POST, lat=30.5)
    live = published_incident(fa, "Landslide now", EventTiming.LIVE, lat=30.501)
    with TestClient(create_app(fa)) as client:
        ids = [a["id"] for a in client.get("/v1/alerts").json()["alerts"]]
        assert live in ids and past not in ids
        assert client.get(f"/v1/alerts/{past}").status_code == 410
        assert client.get(f"/v1/alerts/{live}").status_code == 200
        chamoli = next(d for d in client.get("/v1/risk/districts").json()["districts"]
                       if d["district"] == "Chamoli")
    assert [r["text"] for r in chamoli["reasons"] if r["kind"] == "incident"] == [
        "Verified incident: Landslide now"]
    rules = load_alert_rules(fa.config_dir)
    line = [[79.4, 30.5], [79.6, 30.5]]            # passes both incidents within 200 m
    hazards = asyncio.run(run_db(fa, lambda c: hazards_near_route(c, fa, rules, line)))
    assert [h["id"] for h in hazards if h["kind"] == "moderated_incident"] == [live]
