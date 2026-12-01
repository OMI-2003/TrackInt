"""Moderator APIs for categories (Omar 1 Dec 2026): every list carries `categories`; confirm
takes the moderator's ticked categories (several, the most serious leads) and stores them for
every report; categories can be changed before confirming (UNVERIFIED alert) and after (live
alert); a typed title is kept, a system title follows."""

import asyncio

from apiutil import MOD
from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from test_confirm_task import news_task
from test_fast_alert_gate import alerts, report
from test_unverified_moderation import incidents, three

from cheqworld.db import tables as t
from cheqworld.main import create_app

GOOD = {"basis": "called_officials"}


def _ug(fa):
    return fa.model_copy(update={"unverified_display_enabled": True,
                                 "fast_alerts_enabled": False})


def _tasks_only(fa):
    return fa.model_copy(update={"unverified_display_enabled": False,
                                 "fast_alerts_enabled": False})


def call(s, method, path, json=None, params=None):
    with TestClient(create_app(s)) as client:
        return client.request(method, path, json=json, params=params, headers=MOD)


def _rows(s, query) -> list[dict]:
    async def go(conn):
        return [dict(r) for r in (await conn.execute(query)).mappings()]
    return asyncio.run(run(s, go))


def _feed(s) -> list[dict]:
    with TestClient(create_app(s)) as client:
        return client.get("/v1/alerts").json()["alerts"]


def test_every_list_carries_categories(fa):
    s = _ug(fa)
    report(s, "Landslide near the village, road blocked")
    [g] = call(s, "GET", "/v1/review/unverified").json()
    assert g["categories"] == ["landslide", "road_blockage"]
    assert g["categories_by_moderator"] is False
    [task] = call(s, "GET", "/v1/review/tasks").json()
    assert task["categories"] == ["landslide", "road_blockage"]
    grouped = call(s, "GET", "/v1/review/tasks", params={"grouped": "true"}).json()
    assert grouped[0]["categories"] == ["landslide", "road_blockage"]
    [now] = call(s, "GET", "/v1/review/now").json()
    assert now["group"]["categories"] == ["landslide", "road_blockage"]
    off = _tasks_only(fa)
    report(off, "Forest fire near the school", lat=30.7, ip="10.0.0.9")
    now_items = call(off, "GET", "/v1/review/now").json()
    task_cards = [x for x in now_items if x["kind"] == "task"]
    assert any(x["task"]["categories"] == ["fire"] for x in task_cards)


def test_confirm_with_categories_stores_them_ordered(fa):
    s = _ug(fa)
    three(s)
    [g] = alerts(s)
    res = call(s, "POST", f"/v1/review/unverified/{g['id']}/confirm",
               {**GOOD, "categories": ["road_blockage", "landslide", "other"]})
    assert res.status_code == 200, res.text
    [inc] = incidents(s)
    assert inc["categories"] == ["landslide", "road_blockage"]
    assert inc["title"].startswith("Landslide")
    [g2] = alerts(s)
    assert (g2["categories"], g2["hazard"], g2["categories_by_moderator"]) == (
        ["landslide", "road_blockage"], "landslide", True)
    [item] = _feed(s)
    assert item["categories"] == ["landslide", "road_blockage"]


def test_task_confirm_with_categories(fa):
    s = fa.model_copy(update={"fast_alerts_enabled": False})
    task = news_task(s)
    res = call(s, "POST", f"/v1/review/tasks/{task['id']}/confirm",
               {**GOOD, "timing": "LIVE", "categories": ["infrastructure_outage", "flood"]})
    assert res.status_code == 200, res.text
    [inc] = incidents(s)
    assert inc["categories"] == ["flood", "infrastructure_outage"]


def test_confirm_checks_categories(fa):
    s = _ug(fa)
    three(s)
    [g] = alerts(s)
    for bad, words in ((["tsunami"], "Unknown category"), ([], "at least one"),
                       (["flood", "fire", "fog", "accident", "crime"], "At most 4")):
        res = call(s, "POST", f"/v1/review/unverified/{g['id']}/confirm",
                   {**GOOD, "categories": bad})
        assert res.status_code == 422 and words in res.text, res.text
    assert incidents(s) == []


def test_reused_incident_gets_the_moderator_categories(fa):
    s = _ug(fa)
    three(s)
    [g] = alerts(s)
    # A member report is already linked to a live incident (made from its task earlier).
    task_id = _rows(s, select(t.review_tasks.c.id))[0]["id"]
    made = call(s, "POST", f"/v1/review/tasks/{task_id}/decision",
                {"decision": "create_incident", "notes": "first", "title": "Big slide at Kimoli",
                 "confirmed_categories": ["landslide"]})
    assert made.status_code == 200, made.text
    res = call(s, "POST", f"/v1/review/unverified/{g['id']}/confirm",
               {**GOOD, "categories": ["landslide", "road_blockage"]})
    assert res.status_code == 200, res.text
    [inc] = incidents(s)
    assert inc["categories"] == ["landslide", "road_blockage"]
    assert inc["title"] == "Big slide at Kimoli"                 # a typed title stays


def test_every_report_of_the_group_gets_your_categories_in_evaluation(fa):
    s = _ug(fa)
    three(s)
    [g] = alerts(s)
    call(s, "POST", f"/v1/review/unverified/{g['id']}/confirm",
         {**GOOD, "categories": ["landslide", "road_blockage"]})
    examples = _rows(s, select(t.evaluation_examples.c.moderator_categories))
    assert len(examples) == 3
    assert all(e["moderator_categories"] == ["landslide", "road_blockage"] for e in examples)


def test_change_group_categories(fa):
    s = _ug(fa)
    report(s, "Flash flood in the river")
    [g] = alerts(s)
    res = call(s, "POST", f"/v1/review/unverified/{g['id']}/categories",
               {"categories": ["heavy_rain"]})
    assert res.status_code == 200, res.text
    [g2] = alerts(s)
    assert (g2["categories"], g2["hazard"], g2["topic"], g2["categories_by_moderator"]) == (
        ["heavy_rain"], "heavy_rain", "weather", True)
    assert g2["severity"] == "moderate"                          # suggested again
    [item] = _feed(s)
    assert "Heavy rain" in item["title"] and "Flood" not in item["title"]
    audit = _rows(s, select(t.audit_log).where(
        t.audit_log.c.action == "unverified.categories_changed"))
    assert len(audit) == 1
    assert _rows(s, select(t.notifications)) == []                # never a push
    bad = call(s, "POST", f"/v1/review/unverified/{g['id']}/categories", {"categories": []})
    assert bad.status_code == 422
    call(s, "POST", f"/v1/review/unverified/{g['id']}/confirm", GOOD)
    late = call(s, "POST", f"/v1/review/unverified/{g['id']}/categories",
                {"categories": ["flood"]})
    assert late.status_code == 409                                # confirmed: change the alert


def test_change_live_alert_categories_rewrites_the_system_title(fa):
    s = _ug(fa)
    three(s)
    [g] = alerts(s)
    inc = call(s, "POST", f"/v1/review/unverified/{g['id']}/confirm", GOOD).json()["incident_id"]
    before = incidents(s)[0]
    assert before["title"].startswith("Landslide near ")
    place = before["title"].removeprefix("Landslide near ")
    res = call(s, "POST", f"/v1/incidents/{inc}/details", {"categories": ["flood"]})
    assert res.status_code == 200, res.text
    [after] = incidents(s)
    assert (after["categories"], after["title"]) == (["flood"], f"Flood near {place}")
    assert after["updated_at"] > before["updated_at"]            # counts as activity
    [live] = call(s, "GET", "/v1/review/live").json()
    assert live["categories"] == ["flood"]


def test_change_live_alert_categories_keeps_a_typed_title(fa):
    s = _ug(fa)
    three(s)
    [g] = alerts(s)
    inc = call(s, "POST", f"/v1/review/unverified/{g['id']}/confirm",
               {**GOOD, "title": "Road to Kimoli closed by a slide"}).json()["incident_id"]
    call(s, "POST", f"/v1/incidents/{inc}/details", {"categories": ["road_blockage"]})
    [after] = incidents(s)
    assert after["title"] == "Road to Kimoli closed by a slide"
    assert after["categories"] == ["road_blockage"]
    bad = call(s, "POST", f"/v1/incidents/{inc}/details", {"categories": ["tsunami"]})
    assert bad.status_code == 422


def test_sql_sanity_group_column_defaults(fa):
    s = _ug(fa)
    report(s, "Landslide near the village, road blocked")

    async def go(conn):
        return (await conn.execute(text(
            "SELECT categories_by_moderator, pushed_hazard FROM fast_alerts"))).one()
    assert tuple(asyncio.run(run(s, go))) == (False, None)
