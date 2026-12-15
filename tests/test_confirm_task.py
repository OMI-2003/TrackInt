"""Confirm and publish for single review tasks (Omar 26 Nov 2026, Option A of 25 Nov): one
moderator action turns a task (fire, quake, news, report) into a Verified, published incident
with the reason chip. A source never verifies by itself; held reports must be released first."""

import asyncio

import pytest
from apiutil import MOD
from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from test_fast_alert_gate import report
from test_review_background import add_news

from cheqworld.db import tables as t
from cheqworld.main import create_app

NEWS = "Flood warning issued for Chamoli villages"


@pytest.fixture
def ug(fa):
    return fa.model_copy(update={"fast_alerts_enabled": False})


def rows(s, table, **where):
    async def go(conn):
        q = select(table)
        for k, v in where.items():
            q = q.where(table.c[k] == v)
        return [dict(r) for r in (await conn.execute(q)).mappings()]
    return asyncio.run(run(s, go))


def pending(s) -> list[dict]:
    return [r for r in rows(s, t.review_tasks) if r["status"] == "pending"]


def news_task(s) -> dict:
    add_news(s, text_=NEWS)
    [task] = pending(s)
    return task


def confirm(s, task_id, body=None, headers=MOD):
    with TestClient(create_app(s)) as client:
        return client.post(f"/v1/review/tasks/{task_id}/confirm",
                           json=body if body is not None else {}, headers=headers)


def feed(s):
    with TestClient(create_app(s)) as client:
        return client.get("/v1/alerts").json()["alerts"]


GOOD = {"basis": "called_officials", "timing": "LIVE", "note": "SDM office confirmed",
        "summary": "Flood water on the road near Chamoli; avoid the area."}


def test_confirm_news_task_in_one_call(ug):
    task = news_task(ug)
    res = confirm(ug, task["id"], {**GOOD, "severity": "high"})
    assert res.status_code == 200, res.text
    [inc] = rows(ug, t.incidents)
    assert res.json() == {"task_id": task["id"], "incident_id": inc["id"]}
    assert (inc["state"], inc["published"], inc["verification_basis_code"],
            inc["severity"], inc["severity_source"]) == (
        "verified", True, "called_officials", "high", "confirmed")
    assert inc["summary"] == GOOD["summary"]
    [done] = rows(ug, t.review_tasks, id=task["id"])
    assert (done["status"], done["decision"]) == ("done", "create_incident")
    [item] = [a for a in feed(ug) if a["id"] == inc["id"]]
    assert item["kind"] == "moderated_incident" and item["state"] == "verified"
    assert any(r["action"] == "review.task_confirmed" for r in rows(ug, t.audit_log))


def test_summary_never_copied_from_the_item(ug):
    """News words come from a publisher: only the moderator's own summary is public."""
    task = news_task(ug)
    body = {k: v for k, v in GOOD.items() if k != "summary"}
    assert confirm(ug, task["id"], body).status_code == 200
    [inc] = rows(ug, t.incidents)
    assert not inc["summary"]


def test_note_stays_private(ug):
    task = news_task(ug)
    confirm(ug, task["id"], GOOD)
    assert "SDM office" not in str(feed(ug))


def test_second_confirm_refused(ug):
    task = news_task(ug)
    assert confirm(ug, task["id"], GOOD).status_code == 200
    again = confirm(ug, task["id"], GOOD)
    assert again.status_code == 409, again.text
    assert len(rows(ug, t.incidents)) == 1


def test_held_task_refused(ug):
    report(ug, "saala harami, landslide near the village, road blocked")
    [task] = pending(ug)
    assert any(r.startswith("held_") for r in task["reasons"]), task["reasons"]
    res = confirm(ug, task["id"], GOOD)
    assert res.status_code == 409 and "Release" in res.json()["detail"]
    assert rows(ug, t.incidents) == []


def test_unclear_timing_needs_timing(ug):
    task = news_task(ug)
    async def unclear(conn):
        await conn.execute(text("UPDATE events SET timing_classification = 'UNCLEAR'"))
    asyncio.run(run(ug, unclear))
    body = {k: v for k, v in GOOD.items() if k != "timing"}
    res = confirm(ug, task["id"], body)
    assert res.status_code == 409 and "timing" in res.json()["detail"]
    assert rows(ug, t.incidents) == [] and len(pending(ug)) == 1


def test_report_task_keeps_its_place(ug):
    """A community report confirmed from its own card gets its place and categories."""
    report(ug, "Landslide near the village, road blocked")
    [task] = pending(ug)
    assert confirm(ug, task["id"], {"basis": "saw_myself"}).status_code == 200
    [inc] = rows(ug, t.incidents)
    assert inc["published"] and inc["state"] == "verified"
    assert "landslide" in inc["categories"]


def test_bad_input_unknown_task_and_login(ug):
    task = news_task(ug)
    assert confirm(ug, task["id"], {"basis": "satellite_says_so"}).status_code == 422
    assert confirm(ug, "0" * 32, GOOD).status_code == 404
    assert confirm(ug, task["id"], GOOD, headers={}).status_code == 401
    assert rows(ug, t.incidents) == []


def page_of(s, alert_id):
    with TestClient(create_app(s)) as client:
        return client.get(f"/v1/alerts/{alert_id}").json()


def sql(s, stmt):
    async def go(conn):
        await conn.execute(text(stmt))
    asyncio.run(run(s, go))


def test_alert_page_never_shows_the_publishers_words(ug):
    """Review C1: without a summary, the alert page must not fall back to the news text."""
    task = news_task(ug)
    body = {k: v for k, v in GOOD.items() if k != "summary"}
    inc_id = confirm(ug, task["id"], body).json()["incident_id"]
    assert NEWS not in str(page_of(ug, inc_id))
    assert page_of(ug, inc_id)["description"] is None


def test_report_in_an_alert_group_is_confirmed_from_the_group(ug):
    """Review I2: a report that is part of an UNVERIFIED group is confirmed with its group."""
    s = ug.model_copy(update={"unverified_display_enabled": True})
    report(s, "Landslide near the village, road blocked")
    [task] = pending(s)
    res = confirm(s, task["id"], {"basis": "saw_myself"})
    assert res.status_code == 409 and "On the map tab" in res.json()["detail"]
    assert rows(s, t.incidents) == []


def test_past_events_are_not_published(ug):
    """Review I3 (Omar: show only present + future calamities)."""
    task = news_task(ug)
    res = confirm(ug, task["id"], {**GOOD, "timing": "POST"})
    assert res.status_code == 409 and "over" in res.json()["detail"]
    assert rows(ug, t.incidents) == []


def test_severity_counts_as_confirmed(ug):
    """Review M4: a Verified incident's severity was checked by the moderator."""
    task = news_task(ug)
    confirm(ug, task["id"], GOOD)
    [inc] = rows(ug, t.incidents)
    assert inc["severity_source"] == "confirmed"


def test_outside_uttarakhand_is_refused(ug):
    """Review M5: incidents skip the feed's coverage filter, so refuse here."""
    task = news_task(ug)
    sql(ug, "UPDATE events SET location_quality = 'outside_coverage'")
    res = confirm(ug, task["id"], GOOD)
    assert res.status_code == 409 and "outside" in res.json()["detail"]
    assert rows(ug, t.incidents) == []
