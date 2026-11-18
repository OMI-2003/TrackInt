"""Every fast alert ends with CONFIRMED or CANCELLED after the moderator decides (approved by
Omar 17 Nov 2026). Reports and decisions go through the real API."""

from apiutil import MOD, event_id_for
from fastapi.testclient import TestClient
from test_fast_alert_gate import alerts, fast_notifications, report

from cheqworld.main import create_app


def task_id(client, s, rid) -> str:
    event = client.get(f"/v1/events/{event_id_for(s, rid)}", headers=MOD).json()["event"]
    return event["review"]["task_id"]


def decide(client, s, rid, **body) -> dict:
    tid = task_id(client, s, rid)
    client.post(f"/v1/review/tasks/{tid}/claim", headers=MOD)
    res = client.post(f"/v1/review/tasks/{tid}/decision", headers=MOD, json=body)
    assert res.status_code == 200, res.text
    return res.json()


def kinds(s) -> list[str]:
    return sorted(n["kind"] for n in fast_notifications(s))


def test_publish_confirms_alert(fa):
    rid = report(fa, "Flash flood in the river")
    with TestClient(create_app(fa)) as client:
        inc = decide(client, fa, rid, decision="create_incident", title="Flood",
                     confirmed_categories=["flood"])["incident_id"]
        assert alerts(fa)[0]["status"] == "active"      # not public yet: no confirmation
        client.post(f"/v1/incidents/{inc}/publish", headers=MOD)
    [alert] = alerts(fa)
    assert (alert["status"], alert["incident_id"], alert["resolved_by"]) == (
        "confirmed", inc, "mod1")
    assert kinds(fa) == ["fast_alert", "fast_alert_confirmed"]
    confirmed = next(n for n in fast_notifications(fa) if n["kind"] == "fast_alert_confirmed")
    assert confirmed["message_title"].startswith("CONFIRMED: Flood")


def test_reject_cancels_alert(fa):
    rid = report(fa, "Flash flood in the river")
    with TestClient(create_app(fa)) as client:
        decide(client, fa, rid, decision="reject", notes="old video")
    [alert] = alerts(fa)
    assert alert["status"] == "cancelled" and alert["resolved_by"] == "mod1"
    assert kinds(fa) == ["fast_alert", "fast_alert_cancelled"]
    cancelled = next(n for n in fast_notifications(fa) if n["kind"] == "fast_alert_cancelled")
    assert cancelled["message_title"].startswith("CANCELLED: Flood")


def test_acknowledge_cancels_alert(fa):
    rid = report(fa, "Flash flood in the river")
    with TestClient(create_app(fa)) as client:
        decide(client, fa, rid, decision="acknowledge", notes="no incident")
    assert alerts(fa)[0]["status"] == "cancelled"


def test_link_then_publish_confirms(fa):
    first = report(fa, "Landslide blocks the highway", lat=30.1, lon=79.1, ip="10.0.0.1")
    second = report(fa, "Flash flood in the river", lat=30.9, lon=79.9, ip="10.0.0.2")
    with TestClient(create_app(fa)) as client:
        inc = decide(client, fa, first, decision="create_incident", title="Landslide",
                     confirmed_categories=["landslide"])["incident_id"]
        client.post(f"/v1/incidents/{inc}/publish", headers=MOD)
        decide(client, fa, second, decision="link_to_incident", incident_id=inc)
    assert sorted(a["status"] for a in alerts(fa)) == ["confirmed", "confirmed"]


def test_cancel_waits_for_every_event(fa):
    first = report(fa, "Flash flood in the river", ip="10.0.0.1")
    report(fa, "Flood water entering houses", lat=30.51, ip="10.0.0.2")   # joins the alert
    with TestClient(create_app(fa)) as client:
        decide(client, fa, first, decision="reject", notes="not sure")
    assert alerts(fa)[0]["status"] == "active"           # the second report is still pending


def test_no_alert_no_followup(fa):
    rid = report(fa, "Heavy rain in the valley")          # not a fast-alert type
    with TestClient(create_app(fa)) as client:
        decide(client, fa, rid, decision="reject", notes="x")
    assert alerts(fa) == [] and fast_notifications(fa) == []


def test_reopened_rejected_report_published_reconfirms(fa):
    """A report first rejected (alert CANCELLED) but later proven true and published: the
    people who got 'cancelled' must hear 'confirmed' (review 17 Nov)."""
    rid = report(fa, "Flash flood in the river")
    with TestClient(create_app(fa)) as client:
        decide(client, fa, rid, decision="reject", notes="looked like an old video")
        assert alerts(fa)[0]["status"] == "cancelled"
        tid = task_id(client, fa, rid)
        assert client.post(f"/v1/review/tasks/{tid}/reopen", headers=MOD).status_code == 200
        inc = decide(client, fa, rid, decision="create_incident", title="Flood",
                     confirmed_categories=["flood"])["incident_id"]
        client.post(f"/v1/incidents/{inc}/publish", headers=MOD)
    [alert] = alerts(fa)
    assert alert["status"] == "confirmed" and alert["incident_id"] == inc
    assert kinds(fa) == ["fast_alert", "fast_alert_cancelled", "fast_alert_confirmed"]
