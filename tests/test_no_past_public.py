"""Bug audit 30 Nov 2026, must-fix 2 (CLAUDE.md hard rule 2: only present and future calamities
are shown to the public). A past event (timing POST) cannot be published, a group cannot be
confirmed as "over", and an incident that was published with POST timing anyway (e.g. before
this fix) stays out of every public view. Made-up districts (test_boundaries): "Chamoli" =
lon 79..80, lat 30..31."""

import asyncio

import pytest
from apiutil import MOD, run_db
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_fast_alert_followup import decide, kinds
from test_fast_alert_gate import _rows, alerts, report

from cheqworld.auth import SYSTEM_ACTOR
from cheqworld.config_files import load_alert_rules
from cheqworld.core.enums import EventTiming, LifecycleState
from cheqworld.db import repo
from cheqworld.db import tables as t
from cheqworld.geo.routing import hazards_near_route
from cheqworld.main import create_app
from cheqworld.review import unverified
from cheqworld.review.service import Conflict
from cheqworld.schemas.common import GeoPoint
from cheqworld.schemas.records import Incident

OVER = "This event is over"


def incident_pushes(s, incident_id: str) -> list[dict]:
    q = select(t.notifications).where(t.notifications.c.incident_id == incident_id)
    return asyncio.run(run_db(s, lambda c: _rows(c, q)))


def past_incident(s, *, published: bool) -> str:
    """A past (POST) incident where the test reports are; 'published' = made before the
    POST check existed (none in Omar's demo database)."""
    inc = Incident(title="Old flood", timing=EventTiming.POST, categories=["flood"],
                   location=GeoPoint.from_latlon(30.5, 79.5), state=LifecycleState.VERIFIED,
                   published=published, publish_label="Verified" if published else None,
                   created_by="mod1")
    asyncio.run(run_db(s, lambda c: repo.insert_incident(c, inc)))
    return inc.id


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


# ---- Review fixes (30 Nov 2026): no push about a past event, even one published before the fix
# (Omar's demo database has none; a teammate's copy might).

def test_no_push_when_an_old_published_past_incident_changes(fa):
    past = published_incident(fa, "Old landslide", EventTiming.POST, lat=30.5)
    with TestClient(create_app(fa)) as client:
        res = client.post(f"/v1/incidents/{past}/transition", headers=MOD,
                          json={"to_state": "updated", "reason": "more news came in"})
        assert res.status_code == 200, res.text
    assert incident_pushes(fa, past) == []


@pytest.mark.parametrize("published", [True, False])
def test_a_report_linked_to_a_past_incident_ends_its_alert_cancelled(fa, published):
    """2nd review 30 Nov: a past event is never CONFIRMED, so (every alert ends CONFIRMED or
    CANCELLED, Omar 17 Nov) its alert ends CANCELLED like after a reject, once nothing else of
    it is open. Before, it stayed UNVERIFIED and could not be cleared."""
    past = past_incident(fa, published=published)
    rid = report(fa, "Flash flood in the river near the school")
    with TestClient(create_app(fa)) as client:
        decide(client, fa, rid, decision="link_to_incident", incident_id=past)
    assert alerts(fa)[0]["status"] == "cancelled"
    assert kinds(fa) == ["fast_alert", "fast_alert_cancelled"]     # never CONFIRMED
    assert incident_pushes(fa, past) == []


def test_the_alert_waits_while_another_report_is_open(fa):
    past = past_incident(fa, published=True)
    first = report(fa, "Flash flood in the river near the school", ip="10.0.0.1")
    report(fa, "Flood water entering houses", lat=30.51, ip="10.0.0.2")   # joins the alert
    with TestClient(create_app(fa)) as client:
        decide(client, fa, first, decision="link_to_incident", incident_id=past)
    assert alerts(fa)[0]["status"] == "active"


def test_group_confirm_never_reuses_a_past_incident(fa):
    """The open reports make a new, current incident (a past one is never published)."""
    past = past_incident(fa, published=True)
    first = report(fa, "Flash flood in the river near the school", ip="10.0.0.1")
    report(fa, "Flood water entering houses", lat=30.51, ip="10.0.0.2")   # joins the alert
    with TestClient(create_app(fa)) as client:
        decide(client, fa, first, decision="link_to_incident", incident_id=past)
        [group] = client.get("/v1/review/unverified", headers=MOD).json()
        res = client.post(f"/v1/review/unverified/{group['id']}/confirm", headers=MOD,
                          json={"basis": "saw_myself"})
        assert res.status_code == 200, res.text
        inc = res.json()["incident_id"]
        ids = [a["id"] for a in client.get("/v1/alerts").json()["alerts"]]
    assert inc != past and inc in ids and past not in ids
    assert incident_pushes(fa, past) == []
    assert alerts(fa)[0]["status"] == "confirmed"


def test_verify_and_publish_refuses_a_past_incident(fa):
    """Last line of defence for rule 2 in the one-step confirm (no API path reaches it today)."""
    past = past_incident(fa, published=False)
    rules = load_alert_rules(fa.config_dir)
    with pytest.raises(Conflict, match=OVER):
        asyncio.run(run_db(fa, lambda c: unverified._verify_and_publish(
            c, rules, past, SYSTEM_ACTOR, basis="saw_myself", note=None)))
