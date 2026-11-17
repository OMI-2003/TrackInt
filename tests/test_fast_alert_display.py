"""Fast alerts in the public feed and the district risk level (approved by Omar 17 Nov 2026:
an unverified alert raises a district to MEDIUM at most)."""

import asyncio

from apiutil import MOD, event_id_for
from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_fast_alert_gate import report

from cheqworld.main import create_app


def sql(s, statement: str) -> None:
    async def go(conn):
        await conn.execute(text(statement))
    asyncio.run(run(s, go))


def feed(s) -> list[dict]:
    with TestClient(create_app(s)) as client:
        return [a for a in client.get("/v1/alerts").json()["alerts"]
                if a["kind"] == "unverified_report"]


def district(s, name) -> dict:
    with TestClient(create_app(s)) as client:
        body = client.get("/v1/risk/districts").json()
    return next(d for d in body["districts"] if d["district"] == name)


def test_active_alert_in_feed(fa):
    report(fa, "Flash flood in the river")
    [item] = feed(fa)
    assert item["label"].startswith("UNVERIFIED - reported by 1 person(s)")
    assert "असत्यापित" in item["label"]
    assert (item["hazard"], item["radius_m"], item["report_count"]) == ("flood", 5000, 1)
    assert item["categories"] == ["flood"] and item["is_mock"] is False
    assert item["location"]["coordinates"] == [79.5, 30.5]


def test_stale_label_after_3h(fa):
    report(fa, "Flash flood in the river")
    sql(fa, "UPDATE fast_alerts SET created_at = now() - interval '4 hours'")
    [item] = feed(fa)
    assert item["label"].startswith("UNVERIFIED - still unconfirmed after 4 hours")
    assert item["unconfirmed_hours"] == 4


def test_resolved_alert_leaves_feed(fa):
    report(fa, "Flash flood in the river")
    sql(fa, "UPDATE fast_alerts SET status = 'cancelled'")
    assert feed(fa) == []


def test_unverified_report_is_at_most_medium(fa):
    report(fa, "Flash flood in the river", lat=30.5, lon=79.5, ip="10.0.0.1")
    chamoli = district(fa, "Chamoli")
    assert chamoli["level"] == "medium"
    [reason] = chamoli["reasons"]
    assert reason["kind"] == "unverified_report"
    assert reason["text"] == "Unverified report: Flood (1 report(s)), being checked"

    # A verified serious incident elsewhere in the district makes it HIGH - from the incident.
    rid = report(fa, "Heavy rain and water on the road", lat=30.2, lon=79.2, ip="10.0.0.2")
    with TestClient(create_app(fa)) as client:
        event = client.get(f"/v1/events/{event_id_for(fa, rid)}", headers=MOD).json()["event"]
        tid = event["review"]["task_id"]
        client.post(f"/v1/review/tasks/{tid}/claim", headers=MOD)
        inc = client.post(f"/v1/review/tasks/{tid}/decision", headers=MOD, json={
            "decision": "create_incident", "title": "Flooded road", "timing_override": "LIVE",
            "confirmed_categories": ["flood"]}).json()["incident_id"]
        client.post(f"/v1/incidents/{inc}/publish", headers=MOD)
        client.post(f"/v1/incidents/{inc}/transition", headers=MOD, json={
            "to_state": "verified", "reason": "checked",
            "verification_basis": "Called the control room."})
    chamoli = district(fa, "Chamoli")
    assert chamoli["level"] == "high"
    assert chamoli["reasons"][0]["kind"] == "incident"
    assert {r["kind"]: r["level"] for r in chamoli["reasons"]}["unverified_report"] == "medium"


def test_old_alert_leaves_risk_window(fa):
    report(fa, "Flash flood in the river")
    sql(fa, "UPDATE fast_alerts SET created_at = now() - interval '25 hours'")
    assert district(fa, "Chamoli")["level"] == "low"
    assert feed(fa)[0]["label"].startswith("UNVERIFIED - still unconfirmed")


def test_mock_fast_alerts_hidden_without_mock_mode(fa):
    report(fa, "Flash flood in the river")
    sql(fa, "UPDATE fast_alerts SET is_mock = true")
    assert feed(fa) == [] and district(fa, "Chamoli")["level"] == "low"
    shown = fa.model_copy(update={"mock_mode": True})
    [item] = feed(shown)
    assert item["label"].startswith("MOCK DATA - NOT A REAL ALERT. UNVERIFIED")
    assert district(shown, "Chamoli")["level"] == "medium"
