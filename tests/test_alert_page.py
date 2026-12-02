"""Public alert page GET /v1/alerts/{id} (Part A, approved by Omar 19 Nov 2026): any public item
by id, with a public-safe timeline; 404 unknown, 410 no longer shown; never private details."""

import asyncio

import pytest
from apiutil import MOD
from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_fast_alert_followup import decide
from test_fast_alert_gate import alerts, report
from test_feed_part_a import ingest_items, official
from test_risk import satellite

from cheqworld.main import create_app

SECRET_NOTE = "Called my cousin Ramesh at 98xxxx"


@pytest.fixture
def ug(fa):
    return fa.model_copy(update={"unverified_display_enabled": True,
                                 "fast_alerts_enabled": False,
                                 "sources_use_permitted": "sachet,nasa_firms"})


def sql(s, statement, **params):
    async def go(conn):
        await conn.execute(text(statement), params)
    asyncio.run(run(s, go))


def page(s, alert_id, **params):
    with TestClient(create_app(s)) as client:
        return client.get(f"/v1/alerts/{alert_id}", params=params)


def feed_ids(s, kind):
    with TestClient(create_app(s)) as client:
        return [a["id"] for a in client.get("/v1/alerts").json()["alerts"]
                if a["kind"] == kind or a.get("source_kind") == kind]


def publish_incident(s, rid, *, verify=False, code=None):
    with TestClient(create_app(s)) as client:
        inc = decide(client, s, rid, decision="create_incident", title="Landslide blocks road",
                     confirmed_categories=["landslide"])["incident_id"]
        client.post(f"/v1/incidents/{inc}/publish", headers=MOD)
        if verify:
            res = client.post(f"/v1/incidents/{inc}/transition", headers=MOD, json={
                "to_state": "verified", "reason": "confirmed",
                "verification_basis": SECRET_NOTE})
            assert res.status_code == 200, res.text
    if code:
        sql(s, "UPDATE incidents SET verification_basis_code = :c", c=code)
    return inc


def test_unverified_page(ug):
    report(ug, "Landslide near the village, call 9876543210", ip="10.0.0.1")
    report(ug, "Landslide here, boulders on the road", lat=30.502, ip="10.0.0.2")
    [g] = alerts(ug)
    res = page(ug, g["id"])
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["kind"] == "unverified_report" and body["notice"]
    assert "9876543210" not in body["description"] and "[…]" in body["description"]
    texts = [x["text"] for x in body["timeline"]]
    assert texts[-1] == "First report received" and "1 more people reported it" in texts
    lon, lat = body["location"]["coordinates"]
    assert (round(lon, 2), round(lat, 2)) == (lon, lat)
    flat = str(body)
    for private in ("sender", "10.0.0.1", "raw_item", "media", "original_text"):
        assert private not in flat


def test_hidden_text_page(ug):
    report(ug, "Landslide near the village, road blocked")
    [g] = alerts(ug)
    sql(ug, "UPDATE fast_alerts SET text_hidden = true")
    body = page(ug, g["id"]).json()
    assert body["description"] is None and body["text"] is None


def test_incident_page_with_chip_not_note(ug):
    rid = report(ug, "Landslide near the village, road blocked")
    inc = publish_incident(ug, rid, verify=True, code="called_officials")
    body = page(ug, inc).json()
    assert body["kind"] == "moderated_incident"
    texts = [x["text"] for x in body["timeline"]]
    assert "Confirmed by a CheqWorld moderator (Checked with police or officials)" in texts
    assert "First report received" in texts
    assert SECRET_NOTE not in str(body)
    assert body["description"] == "Landslide near the village, road blocked"


def test_legacy_verified_incident(ug):
    rid = report(ug, "Landslide near the village, road blocked")
    inc = publish_incident(ug, rid, verify=True)
    texts = [x["text"] for x in page(ug, inc).json()["timeline"]]
    assert "Verified by a CheqWorld moderator" in texts
    assert SECRET_NOTE not in str(texts)


def test_public_update_on_timeline(ug):
    rid = report(ug, "Landslide near the village, road blocked")
    inc = publish_incident(ug, rid)
    sql(ug, "INSERT INTO incident_updates (id, incident_id, text, text_hi, created_by, "
            "created_at) VALUES ('u1', :i, 'One lane open again', 'एक लेन फिर खुली', 'mod1', "
            "now())", i=inc)
    body = page(ug, inc).json()
    assert body["timeline"][0]["text"] == "Update: One lane open again"
    hi = page(ug, inc, lang="hi").json()
    assert hi["timeline"][0]["text"] == "अपडेट: एक लेन फिर खुली"


def test_confirmed_group_id_opens_the_incident(ug):
    rid = report(ug, "Landslide near the village, road blocked")
    [g] = alerts(ug)
    inc = publish_incident(ug, rid)
    body = page(ug, g["id"]).json()
    assert (body["id"], body["replaced_by"]) == (inc, inc)


@pytest.mark.parametrize("status", ["cancelled", "expired"])
def test_gone_groups(ug, status):
    report(ug, "Landslide near the village, road blocked")
    [g] = alerts(ug)
    sql(ug, "UPDATE fast_alerts SET status = :st", st=status)
    res = page(ug, g["id"])
    assert res.status_code == 410 and res.json()["detail"] == "This alert is no longer shown."


def test_unpublished_incident_is_gone(ug):
    rid = report(ug, "Landslide near the village, road blocked")
    inc = publish_incident(ug, rid)
    with TestClient(create_app(ug)) as client:
        client.post(f"/v1/incidents/{inc}/unpublish", headers=MOD, json={"reason": "duplicate"})
    assert page(ug, inc).status_code == 410


def test_official_and_satellite_pages(ug):
    ingest_items(ug, [official(), satellite(30.5, 79.4)])
    for kind in ("official_warning", "satellite_fire"):   # API suggestions (2 Dec 2026)
        [item_id] = feed_ids(ug, kind)
        body = page(ug, item_id).json()
        assert (body["kind"], body["source_kind"]) == ("api_suggestion", kind)
        assert body["source"]["name"]
        assert body["timeline"] and body["description"]


def test_unknown_and_private_ids_are_404(ug):
    assert page(ug, "0" * 32).status_code == 404
    off = ug.model_copy(update={"unverified_display_enabled": False})
    rid = report(off, "Landslide near the village, road blocked")
    from apiutil import event_id_for
    assert page(off, event_id_for(off, rid)).status_code == 404   # raw reports are private


def test_hindi_timeline(ug):
    report(ug, "Landslide near the village, road blocked")
    [g] = alerts(ug)
    body = page(ug, g["id"], lang="hi").json()
    assert body["timeline"][-1]["text"] == "पहली सूचना मिली"
