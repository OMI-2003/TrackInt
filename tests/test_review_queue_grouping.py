"""Lighter moderator queue (approved by Omar 17 Nov 2026): urgent first, same-event bundles,
one decision for a bundle, low-priority noise closed automatically (kept, reopenable)."""

import asyncio
from datetime import timedelta

from apiutil import MOD, event_id_for
from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_fast_alert_gate import report

from cheqworld.config_files import load_alert_rules
from cheqworld.core.timeutil import utcnow
from cheqworld.fast_alerts.queue_tools import auto_close_noise
from cheqworld.main import create_app

SPAM = "Win money now http://a.example http://b.example http://c.example http://d.example"


def tasks(s, **params) -> list[dict]:
    with TestClient(create_app(s)) as client:
        res = client.get("/v1/review/tasks", headers=MOD, params=params)
        assert res.status_code == 200, res.text
        return res.json()


def task_id(s, rid) -> str:
    with TestClient(create_app(s)) as client:
        return client.get(f"/v1/events/{event_id_for(s, rid)}",
                          headers=MOD).json()["event"]["review"]["task_id"]


def three_landslide_reports(s) -> list[str]:
    return [report(s, "Landslide blocks the road", lat=30.50, ip="10.0.0.1", timing=None),
            report(s, "Big landslide, debris on road", lat=30.51, ip="10.0.0.2", timing=None),
            report(s, "Landslide near the bridge", lat=30.52, ip="10.0.0.3", timing=None)]


def close_noise(s, now=None) -> int:
    rules = load_alert_rules(s.config_dir)
    return asyncio.run(run(s, lambda c: auto_close_noise(c, s, rules, now or utcnow())))


def age_all_tasks(s, hours: int) -> None:
    async def go(conn):
        await conn.execute(text(
            f"UPDATE review_tasks SET created_at = now() - interval '{hours} hours'"))
    asyncio.run(run(s, go))


def test_urgent_sorted_first(fa):
    report(fa, "Heavy rain in the valley", lat=30.1, lon=79.1, ip="10.0.0.1")
    flood = report(fa, "Flash flood in the river", lat=30.9, lon=79.9, ip="10.0.0.2")
    first = tasks(fa)[0]
    assert first["priority"] == "urgent" and first["id"] == task_id(fa, flood)


def test_grouped_view_bundles_same_event(settings):
    ids = three_landslide_reports(settings)
    report(settings, "Landslide far away", lat=30.9, lon=79.9, ip="10.0.0.4", timing=None)
    assert len(tasks(settings)) == 4
    cards = tasks(settings, grouped="true")
    assert len(cards) == 2
    bundle = next(c for c in cards if c["report_count"] == 3)
    assert {bundle["id"], *bundle["related_task_ids"]} == {task_id(settings, r) for r in ids}
    assert cards[0] is bundle or cards[0]["report_count"] == 3   # bigger bundle first


def test_apply_to_related_creates_one_incident(settings):
    ids = three_landslide_reports(settings)
    card = tasks(settings, grouped="true")[0]
    with TestClient(create_app(settings)) as client:
        res = client.post(f"/v1/review/tasks/{card['id']}/decision", headers=MOD, json={
            "decision": "create_incident", "title": "Landslide", "timing_override": "LIVE",
            "confirmed_categories": ["landslide"], "apply_to_related": True})
        assert res.status_code == 200, res.text
        incident = client.get(f"/v1/incidents/{res.json()['incident_id']}", headers=MOD).json()
    assert len(incident["evidence"]) == 3
    assert sorted(res.json()["related_decided"]) == sorted(card["related_task_ids"])
    assert tasks(settings) == []
    assert len(ids) == 3


def test_apply_to_related_reject_all(settings):
    three_landslide_reports(settings)
    card = tasks(settings, grouped="true")[0]
    with TestClient(create_app(settings)) as client:
        res = client.post(f"/v1/review/tasks/{card['id']}/decision", headers=MOD, json={
            "decision": "reject", "notes": "hoax", "apply_to_related": True})
        assert res.status_code == 200, res.text
    assert tasks(settings) == []
    assert {t["decision"] for t in tasks(settings, status="done")} == {"reject"}


def test_auto_close_only_low_noise(fa):
    spam = report(fa, SPAM, ip="10.0.0.1")
    report(fa, "Flash flood in the river", ip="10.0.0.2")             # fast alert, urgent
    report(fa, "Flash flood in the river", ip="10.0.0.3")             # exact copy: low, high impact
    assert close_noise(fa) == 0                                       # nothing is 6 h old yet
    age_all_tasks(fa, 7)
    assert close_noise(fa) == 1
    left = {t["id"] for t in tasks(fa)}
    assert task_id(fa, spam) not in left and len(left) == 2
    [closed] = tasks(fa, status="done")
    assert (closed["decision"], closed["decided_by"]) == ("acknowledge", "system")
    assert closed["decision_notes"] == "auto-closed: low priority"


def test_auto_close_needs_the_switch(fa):
    report(fa, SPAM, ip="10.0.0.1")
    age_all_tasks(fa, 7)
    assert close_noise(fa.model_copy(update={"fast_alerts_enabled": False})) == 0


def test_reopen_auto_closed_task(fa):
    spam = report(fa, SPAM, ip="10.0.0.1")
    age_all_tasks(fa, 7)
    close_noise(fa)
    tid = task_id(fa, spam)
    with TestClient(create_app(fa)) as client:
        res = client.post(f"/v1/review/tasks/{tid}/reopen", headers=MOD)
        assert res.status_code == 200, res.text
        assert client.post(f"/v1/review/tasks/{tid}/reopen", headers=MOD).status_code == 409
    [task] = tasks(fa)
    assert task["id"] == tid and task["decision"] is None and task["status"] == "pending"


def test_filter_decided_by_system(fa):
    spam = report(fa, SPAM, ip="10.0.0.1")
    other = report(fa, "Heavy rain in the valley", lat=30.1, lon=79.1, ip="10.0.0.2")
    with TestClient(create_app(fa)) as client:
        client.post(f"/v1/review/tasks/{task_id(fa, other)}/decision", headers=MOD,
                    json={"decision": "reject", "notes": "x"})
    age_all_tasks(fa, 7)
    close_noise(fa, utcnow() + timedelta(minutes=1))
    done = tasks(fa, status="done", decided_by="system")
    assert [t["id"] for t in done] == [task_id(fa, spam)]


def _one_real_one_mock(s) -> tuple[str, str]:
    real = report(s, "Landslide blocks the road", lat=30.1, lon=79.1, ip="10.0.0.1", timing=None)
    mock = report(s, "Flood near the bridge", lat=30.9, lon=79.9, ip="10.0.0.2", timing=None)
    eid = event_id_for(s, mock)

    async def make_mock(conn):
        await conn.execute(text(f"UPDATE events SET is_mock = true WHERE id = '{eid}'"))
        await conn.execute(text(f"UPDATE review_tasks SET is_mock = true WHERE event_id = '{eid}'"))
    asyncio.run(run(s, make_mock))
    return task_id(s, real), task_id(s, mock)


def _event_ids(s, **params):
    with TestClient(create_app(s)) as client:
        return {e["id"] for e in client.get("/v1/events", headers=MOD, params=params).json()}


def test_mock_filter_only_and_exclude(settings):
    s = settings.model_copy(update={"mock_mode": True})
    real, mock = _one_real_one_mock(s)
    assert {t["id"] for t in tasks(s)} == {real, mock}
    assert [t["id"] for t in tasks(s, mock="only")] == [mock]
    assert [t["id"] for t in tasks(s, mock="exclude")] == [real]
    assert len(_event_ids(s, mock="only")) == 1 and len(_event_ids(s, mock="exclude")) == 1
    with TestClient(create_app(s)) as client:
        assert client.get("/v1/review/tasks", headers=MOD,
                          params={"mock": "maybe"}).status_code == 422


def test_mock_only_without_mock_mode_is_empty(settings):
    _one_real_one_mock(settings)                       # settings: MOCK_MODE=false
    assert tasks(settings, mock="only") == []
    assert _event_ids(settings, mock="only") == set()
