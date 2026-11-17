"""Findings of the whole-branch review of fast alerts (17 Nov 2026), each pinned by a test."""

import asyncio

from apiutil import MOD, event_id_for
from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import text
from starlette.requests import Request
from test_fast_alert_gate import alerts, report
from test_review_queue_grouping import age_all_tasks, close_noise, task_id, tasks

from cheqworld import intake
from cheqworld.main import create_app


def decide(client, s, rid, **body):
    tid = task_id(s, rid)
    client.post(f"/v1/review/tasks/{tid}/claim", headers=MOD)
    res = client.post(f"/v1/review/tasks/{tid}/decision", headers=MOD, json=body)
    assert res.status_code == 200, res.text
    return res.json()


def feed(s):
    with TestClient(create_app(s)) as client:
        return [a for a in client.get("/v1/alerts").json()["alerts"]
                if a["kind"] == "unverified_report"]


# 1. An alert must never hang: an incident that is closed without being published cancels it.
def _incident_then(fa, to_state):
    rid = report(fa, "Flash flood in the river")
    with TestClient(create_app(fa)) as client:
        inc = decide(client, fa, rid, decision="create_incident", title="Flood",
                     confirmed_categories=["flood"])["incident_id"]
        res = client.post(f"/v1/incidents/{inc}/transition", headers=MOD,
                          json={"to_state": to_state, "reason": "turned out false"})
        assert res.status_code == 200, res.text


def test_retracted_unpublished_incident_cancels_alert(fa):
    _incident_then(fa, "retracted")
    assert alerts(fa)[0]["status"] == "cancelled" and feed(fa) == []


def test_expired_unpublished_incident_cancels_alert(fa):
    _incident_then(fa, "expired")
    assert alerts(fa)[0]["status"] == "cancelled"


# 2. "Reported by N person(s)" counts people, not reports.
def test_one_person_reporting_three_times_counts_once(fa):
    report(fa, "Flash flood in the river", ip="10.0.0.1")
    report(fa, "Flood water rising more", lat=30.501, ip="10.0.0.1")
    report(fa, "Flood now in the market", lat=30.502, ip="10.0.0.1")
    [alert] = alerts(fa)
    assert alert["report_count"] == 3
    [item] = feed(fa)
    assert item["people_count"] == 1
    assert item["label"].startswith("UNVERIFIED - reported by 1 person(s)")


# 3. The second witness must itself be a clean, usable report.
def test_rejected_report_is_not_a_second_witness(fa):
    first = report(fa, "Big fire in the forest above the village", ip="10.0.0.1")
    with TestClient(create_app(fa)) as client:
        decide(client, fa, first, decision="reject", notes="prank")
    report(fa, "Forest fire near the houses", lat=30.51, ip="10.0.0.2")
    assert alerts(fa) == []


def test_typed_place_report_is_not_a_second_witness(fa):
    from cheqworld.db import repo
    from cheqworld.schemas.common import GeoPoint, SourceRef
    from cheqworld.schemas.records import Place

    osm = SourceRef(id="osm_geofabrik", name="OpenStreetMap", type="recognized_org")
    place = Place(place_key="osm:9", name="Chamoli", names_lower=["chamoli"], kind="town",
                  location=GeoPoint.from_latlon(30.5, 79.5), district="Chamoli", source=osm)
    asyncio.run(run(fa, lambda c: repo.upsert_places(c, [place])))
    report(fa, "Big fire in the forest above the village", lat=None, acc=None,
           extra={"place_text": "Chamoli"}, ip="10.0.0.1")
    report(fa, "Forest fire near the houses", ip="10.0.0.2")
    assert alerts(fa) == []


# 4. A fault in the fast track never stops the report reaching the moderator.
def test_gate_error_keeps_the_careful_track(fa, monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("PostGIS hiccup")
    monkeypatch.setattr("cheqworld.fast_alerts.gate.nearest_place", boom)
    rid = report(fa, "Flash flood in the river")
    assert event_id_for(fa, rid) is not None
    assert task_id(fa, rid) in {t["id"] for t in tasks(fa)}
    assert alerts(fa) == []


# 5. The public feed never shows the reporter's exact GPS position.
def test_feed_location_is_coarsened(fa):
    report(fa, "Flash flood in the river", lat=30.51234, lon=79.54567)
    [item] = feed(fa)
    assert item["location"]["coordinates"] == [79.55, 30.51]


# 6. Behind our proxy, a forged leading X-Forwarded-For entry does not change the sender.
def _request(xff: str) -> Request:
    return Request({"type": "http", "client": ("127.0.0.1", 1),
                    "headers": [(b"x-forwarded-for", xff.encode())]})


def test_forged_forwarded_for_does_not_change_sender(settings):
    s = settings.model_copy(update={"trust_proxy_headers": True})
    assert intake.client_ip(_request("6.6.6.6, 10.0.0.1"), s) == "10.0.0.1"
    assert intake.client_ip(_request("10.0.0.1"), s) == "10.0.0.1"


# 10. Unclear place/time and sensitive reports always reach a person.
def test_auto_close_keeps_unclear_and_sensitive(fa):
    report(fa, "Protest march blocking the road", ip="10.0.0.1")
    report(fa, "Protest march blocking the road", ip="10.0.0.2")          # copy: low priority
    report(fa, "Win money http://a.example http://b.example http://c.example http://d.x",
           lat=None, acc=None, ip="10.0.0.3")                             # spam, no place
    report(fa, "Something odd happened", lat=None, acc=None, timing=None, ip="10.0.0.4")

    async def lower(conn):  # the vague one is normal priority; make it low to test the rule
        await conn.execute(text("UPDATE review_tasks SET priority = 'low'"))
    asyncio.run(run(fa, lower))
    age_all_tasks(fa, 7)
    assert close_noise(fa) == 1                                            # only the spam
    [closed] = tasks(fa, status="done")
    assert closed["decided_by"] == "system"


# Design: "Every automatic action recorded" - a brake that holds an alert back is visible.
def test_held_back_alert_is_recorded_for_the_moderator(fa):
    from sqlalchemy import select

    from cheqworld.db import tables as t

    spots = [(30.1, 79.1), (30.1, 79.5), (30.5, 79.1), (30.9, 79.9)]
    rids = [report(fa, f"Landslide on road number {n}", lat=lat, lon=lon, ip=f"10.0.1.{n}")
            for n, (lat, lon) in enumerate(spots)]
    held = next(x for x in tasks(fa) if x["id"] == task_id(fa, rids[3]))
    assert "fast_alert_held_back" in held["reasons"] and held["priority"] == "high"
    q = select(t.audit_log.c.action).where(t.audit_log.c.action == "fast_alert.held_back")
    assert len(asyncio.run(run(fa, lambda c: _all(c, q)))) == 1


async def _all(conn, q):
    return list((await conn.execute(q)).scalars())


# Design: "no decision within 3 h -> the moderator card is escalated".
def test_unconfirmed_after_3h_escalates_the_card(fa):
    from cheqworld.config_files import load_alert_rules
    from cheqworld.core.timeutil import utcnow
    from cheqworld.fast_alerts.followup import escalate_unconfirmed

    rid = report(fa, "Flash flood in the river")
    rules = load_alert_rules(fa.config_dir)
    assert asyncio.run(run(fa, lambda c: escalate_unconfirmed(c, fa, rules, utcnow()))) == 0

    async def age(conn):
        await conn.execute(text("UPDATE fast_alerts SET created_at = now() - interval '4 hours'"))
    asyncio.run(run(fa, age))
    assert asyncio.run(run(fa, lambda c: escalate_unconfirmed(c, fa, rules, utcnow()))) == 1
    assert asyncio.run(run(fa, lambda c: escalate_unconfirmed(c, fa, rules, utcnow()))) == 0
    card = next(x for x in tasks(fa) if x["id"] == task_id(fa, rid))
    assert "fast_alert_unconfirmed_3h" in card["reasons"]
