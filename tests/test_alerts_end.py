"""Confirmed alerts end (Omar, 1 Dec 2026): a live alert ends by itself after 24 h without
activity (setting `confirmed_alerts.end_after_hours_without_activity`), or the moderator ends
it (Mark as over = resolved, Take down = retracted). Before, a confirmed alert never left the
public map."""

import asyncio
from dataclasses import replace

from apiutil import MOD
from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from test_fast_alert_gate import alerts
from test_no_past_public import published_incident
from test_unverified_moderation import post, three, ug  # noqa: F401 - fixture

from cheqworld.config_files import AlertRules, load_alert_rules
from cheqworld.core.enums import EventTiming
from cheqworld.core.timeutil import utcnow
from cheqworld.db import tables as t
from cheqworld.main import create_app
from cheqworld.review import service

REASON = "No activity for 24 h: ended by itself"


def _sql(s, sql: str, **params) -> None:
    async def go(conn):
        await conn.execute(text(sql), params)
    asyncio.run(run(s, go))


def _age_incident(s, incident_id: str, hours: float) -> None:
    _sql(s, "UPDATE incidents SET updated_at = now() - make_interval(secs => :h) "
            "WHERE id = :i", h=hours * 3600, i=incident_id)


def _end(s, rules: AlertRules | None = None) -> list[str]:
    rules = rules or load_alert_rules(s.config_dir)
    return asyncio.run(run(s, lambda c: service.end_quiet_incidents(c, s, rules, utcnow())))


def _rows(s, query) -> list[dict]:
    async def go(conn):
        return [dict(r) for r in (await conn.execute(query)).mappings()]
    return asyncio.run(run(s, go))


def _state(s, incident_id: str) -> str:
    [row] = _rows(s, select(t.incidents.c.state).where(t.incidents.c.id == incident_id))
    return row["state"]


def _public_ids(s) -> list[str]:
    with TestClient(create_app(s)) as client:
        return [a["id"] for a in client.get("/v1/alerts").json()["alerts"]]


def test_setting_is_24_hours():
    from cheqworld.config import Settings
    rules = load_alert_rules(Settings().config_dir)
    assert rules.confirmed_alerts["end_after_hours_without_activity"] == 24


def test_live_alert_stays_before_24_hours(fa):
    inc = published_incident(fa, "Landslide on the road", EventTiming.LIVE, 30.5)
    _age_incident(fa, inc, 23.9)
    assert _end(fa) == [] and _state(fa, inc) == "verified"
    assert inc in _public_ids(fa)


def test_quiet_alert_ends_after_24_hours_without_push(fa):
    inc = published_incident(fa, "Landslide on the road", EventTiming.LIVE, 30.5)
    _age_incident(fa, inc, 24.1)
    before = len(_rows(fa, select(t.notifications)))
    assert _end(fa) == [inc]
    assert _state(fa, inc) == "expired" and inc not in _public_ids(fa)
    [change] = _rows(fa, select(t.incident_state_changes)
                     .where(t.incident_state_changes.c.incident_id == inc))
    assert (change["to_state"], change["actor_id"], change["reason"]) == (
        "expired", "system", REASON)
    assert _rows(fa, select(t.audit_log).where(t.audit_log.c.target_id == inc,
                                                t.audit_log.c.action == "incident.expired_quietly"))
    assert len(_rows(fa, select(t.notifications))) == before        # no push about it
    assert _end(fa) == []                                            # only once


def test_a_public_update_keeps_it_alive(fa):
    inc = published_incident(fa, "Landslide on the road", EventTiming.LIVE, 30.5)
    _age_incident(fa, inc, 30)
    _sql(fa, "INSERT INTO incident_updates (id, incident_id, text, created_by, created_at) "
             "VALUES ('u1', :i, 'One lane open again', 'mod1', now() - interval '2 hours')", i=inc)
    assert _end(fa) == [] and _state(fa, inc) == "verified"


def test_a_new_report_in_its_group_keeps_it_alive(ug):  # noqa: F811
    three(ug)
    [g] = alerts(ug)
    res = post(ug, f"/v1/review/unverified/{g['id']}/confirm", {"basis": "called_officials"})
    inc = res.json()["incident_id"]
    _age_incident(ug, inc, 30)
    _sql(ug, "UPDATE fast_alerts SET last_report_at = now() - interval '1 hour' WHERE id = :g",
         g=g["id"])
    assert _end(ug) == [] and _state(ug, inc) == "verified"
    _sql(ug, "UPDATE fast_alerts SET last_report_at = now() - interval '25 hours' WHERE id = :g",
         g=g["id"])
    _sql(ug, "UPDATE incident_updates SET created_at = now() - interval '25 hours'")
    assert _end(ug) == [inc]


def test_ended_or_unpublished_incidents_are_left_alone(fa):
    over = published_incident(fa, "Landslide on the road", EventTiming.LIVE, 30.5)
    hidden = published_incident(fa, "Flood near the bridge", EventTiming.LIVE, 30.6)
    _sql(fa, "UPDATE incidents SET state = 'resolved' WHERE id = :i", i=over)
    _sql(fa, "UPDATE incidents SET published = false WHERE id = :i", i=hidden)
    _age_incident(fa, over, 48)
    _age_incident(fa, hidden, 48)
    assert _end(fa) == []
    assert (_state(fa, over), _state(fa, hidden)) == ("resolved", "verified")


def test_setting_is_read_from_the_rules(fa):
    inc = published_incident(fa, "Landslide on the road", EventTiming.LIVE, 30.5)
    _age_incident(fa, inc, 3)
    rules = load_alert_rules(fa.config_dir)
    short = replace(rules, raw={**rules.raw, "confirmed_alerts": {
        "end_after_hours_without_activity": 2}})
    assert _end(fa) == []
    assert _end(fa, short) == [inc]
    [change] = _rows(fa, select(t.incident_state_changes)
                     .where(t.incident_state_changes.c.incident_id == inc))
    assert change["reason"] == "No activity for 2 h: ended by itself"


def test_moderator_can_mark_an_alert_over_or_take_it_down(fa):
    over = published_incident(fa, "Landslide on the road", EventTiming.LIVE, 30.5)
    wrong = published_incident(fa, "Flood near the bridge", EventTiming.LIVE, 30.6)
    with TestClient(create_app(fa)) as client:
        r1 = client.post(f"/v1/incidents/{over}/transition",
                         json={"to_state": "resolved", "reason": "Road open again"}, headers=MOD)
        r2 = client.post(f"/v1/incidents/{wrong}/transition",
                         json={"to_state": "retracted", "reason": ""}, headers=MOD)
        r3 = client.post(f"/v1/incidents/{wrong}/transition",
                         json={"to_state": "retracted", "reason": "Wrong place"}, headers=MOD)
    assert r1.status_code == 200, r1.text
    assert r2.status_code in (409, 422)                     # a reason is required
    assert r3.status_code == 200, r3.text
    assert _public_ids(fa) == []


# ------------------------------------------------------------- Task 2: the live list
def _live(s, headers=MOD):
    with TestClient(create_app(s)) as client:
        return client.get("/v1/review/live", headers=headers)


def test_live_list_shows_every_live_alert_with_its_end_time(ug):  # noqa: F811
    three(ug)
    [g] = alerts(ug)
    grouped = post(ug, f"/v1/review/unverified/{g['id']}/confirm",
                   {"basis": "called_officials"}).json()["incident_id"]
    lone = published_incident(ug, "Flood near the bridge", EventTiming.LIVE, 30.6)
    res = _live(ug)
    assert res.status_code == 200, res.text
    items = {x["incident_id"]: x for x in res.json()}
    assert set(items) == {grouped, lone}
    assert items[grouped]["group_id"] == g["id"] and items[lone]["group_id"] is None
    assert items[grouped]["report_count"] == 3
    from datetime import datetime, timedelta
    for x in items.values():
        ends = datetime.fromisoformat(x["ends_at"])
        last = datetime.fromisoformat(x["last_activity_at"])
        assert ends - last == timedelta(hours=24)
        assert {"title", "place_name", "severity", "state", "published_at", "is_mock"} <= set(x)


def test_live_list_leaves_out_ended_past_and_mock(fa):
    live = published_incident(fa, "Landslide on the road", EventTiming.LIVE, 30.5)
    over = published_incident(fa, "Flood near the bridge", EventTiming.LIVE, 30.6)
    past = published_incident(fa, "Old flood", EventTiming.POST, 30.7)
    mock = published_incident(fa, "Sample fire", EventTiming.LIVE, 30.8)
    _sql(fa, "UPDATE incidents SET state = 'resolved' WHERE id = :i", i=over)
    _sql(fa, "UPDATE incidents SET is_mock = true WHERE id = :i", i=mock)
    assert [x["incident_id"] for x in _live(fa).json()] == [live]
    assert past and mock


def test_live_list_needs_a_moderator(fa):
    assert _live(fa, headers={}).status_code == 401


def test_a_report_after_the_alert_ended_starts_a_new_unverified_group(ug):  # noqa: F811
    from test_fast_alert_gate import report
    three(ug)
    [g] = alerts(ug)
    inc = post(ug, f"/v1/review/unverified/{g['id']}/confirm",
               {"basis": "called_officials"}).json()["incident_id"]
    res = post(ug, f"/v1/incidents/{inc}/transition",
               {"to_state": "resolved", "reason": "Road open again"})
    assert res.status_code == 200, res.text
    report(ug, "Landslide again near the village, road blocked", lat=30.501, ip="10.0.0.9")
    groups = {a["id"]: a for a in alerts(ug)}
    assert len(groups) == 2 and groups[g["id"]]["status"] == "confirmed"
    [new] = [a for a in groups.values() if a["id"] != g["id"]]
    assert new["status"] == "active" and new["incident_id"] is None
    with TestClient(create_app(ug)) as client:
        kinds = [a["kind"] for a in client.get("/v1/alerts").json()["alerts"]]
    assert kinds == ["unverified_report"]
