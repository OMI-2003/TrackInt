"""Part E Task 1 (Omar 20 Nov 2026, E2): the moderator detail screen shows this anonymous
sender's history - reports sent, rejected (by reason), confirmed, held now, blocked - with no
IP address or sender code in the answer. Admin only."""

from apiutil import ADMIN_KEY, MOD, event_id_for
from fastapi.testclient import TestClient
from test_fast_alert_followup import decide
from test_fast_alert_gate import report

from cheqworld.main import create_app

ADMIN = {"X-API-Key": ADMIN_KEY}
IP = "10.0.0.7"


def send(s, n, ip=IP, text=None):
    return report(s, text or f"Landslide on road number {n}, debris everywhere",
                  lat=30.1 + n * 0.1, lon=79.1, ip=ip)


def summary(s, rid, headers=ADMIN):
    with TestClient(create_app(s)) as client:
        return client.get(f"/v1/events/{event_id_for(s, rid)}/sender", headers=headers)


def test_sender_history_counts(fa):
    first, second, third = send(fa, 1), send(fa, 2), send(fa, 3)
    send(fa, 4, ip="10.0.0.99")                                   # someone else
    with TestClient(create_app(fa)) as client:
        decide(client, fa, first, decision="reject", reject_reason="fake", notes="x")
        decide(client, fa, second, decision="create_incident",
               confirmed_categories=["landslide"])
    res = summary(fa, third)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["reports"] == 3 and body["confirmed"] == 1 and body["days"] == 30
    assert body["rejected"]["fake"] == 1 and body["rejected"]["abusive"] == 0
    assert body["blocked_until"] is None
    assert "sender_hash" not in res.text and "10.0.0." not in res.text


def test_held_now_and_blocked(fa):
    held = send(fa, 1, text="Flash flood in the river, chutiya prashasan")
    with TestClient(create_app(fa)) as client:
        assert client.post(f"/v1/reports/{held}/block-sender", json={"reason": "abuse"},
                           headers=ADMIN).status_code == 200
    body = summary(fa, held).json()
    assert body["held_now"] == 1 and body["blocked_until"]


def test_admin_only(fa):
    rid = send(fa, 1)
    assert summary(fa, rid, headers=MOD).status_code == 403
    assert summary(fa, rid, headers={}).status_code == 401


def test_unknown_event(fa):
    with TestClient(create_app(fa)) as client:
        assert client.get("/v1/events/nope/sender", headers=ADMIN).status_code == 404
