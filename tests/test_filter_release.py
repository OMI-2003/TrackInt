"""Filter fixes Task 5 (Omar 20 Nov 2026): the moderator can RELEASE a held report (shown as
UNVERIFIED, not confirmed, no push), see only flagged reports, and held reports are never
closed automatically."""

import asyncio

import pytest
from apiutil import MOD
from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_fast_alert_followup import kinds
from test_fast_alert_gate import alerts, report
from test_review_queue_grouping import age_all_tasks, close_noise, task_id, tasks

from cheqworld.main import create_app


@pytest.fixture
def ug(fa):
    return fa.model_copy(update={"unverified_display_enabled": True})


def release(s, rid, headers=MOD):
    with TestClient(create_app(s)) as client:
        tid = task_id(s, rid)
        return client.post(f"/v1/review/tasks/{tid}/release", headers=headers)


def reasons_of(s, rid):
    tid = task_id(s, rid)
    return next(t for t in tasks(s, limit=500) if t["id"] == tid)["reasons"]


def test_release_shows_held_report_without_push(ug):
    rid = report(ug, "Flash flood in the river, chutiya prashasan kuch nahi kar raha")
    assert alerts(ug) == []
    res = release(ug, rid)
    assert res.status_code == 200, res.text
    assert res.json()["group_id"]
    rs = reasons_of(ug, rid)
    assert not [r for r in rs if r.startswith("held_")] and "released_by_moderator" in rs
    [group] = alerts(ug)
    assert group["pushed"] is False and kinds(ug) == []


def test_release_twice_conflicts(ug):
    rid = report(ug, "Landslide near the village, chutiya contractor")
    assert release(ug, rid).status_code == 200
    assert release(ug, rid).status_code == 409


def test_release_needs_a_held_report(ug):
    rid = report(ug, "Landslide near the village, road blocked")
    assert release(ug, rid).status_code == 409


def test_released_report_joins_the_existing_group(ug):
    """Review Focus 4: one event, one pin."""
    report(ug, "Landslide near the village, road blocked", ip="10.0.0.1")
    rid = report(ug, "Landslide here, saala road band", lat=30.501, ip="10.0.0.2")
    assert release(ug, rid).status_code == 200
    [group] = alerts(ug)
    assert group["report_count"] == 2


def test_release_needs_login(ug):
    rid = report(ug, "Landslide near the village, chutiya contractor")
    assert release(ug, rid, headers={}).status_code in (401, 403)


def test_flagged_filter_and_order(ug):
    normal = report(ug, "Power cut in the colony since morning", lat=30.1, lon=79.1,
                    ip="10.0.0.1")
    flagged = report(ug, "Power cut in the colony, BJP office also dark", lat=30.2, lon=79.2,
                     ip="10.0.0.2")
    only = tasks(ug, flagged="only")
    assert [t["id"] for t in only] == [task_id(ug, flagged)]
    assert task_id(ug, flagged) not in [t["id"] for t in tasks(ug, flagged="exclude")]
    order = [t["id"] for t in tasks(ug)]
    assert order.index(task_id(ug, flagged)) < order.index(task_id(ug, normal))


def test_flagged_bad_value(ug):
    with TestClient(create_app(ug)) as client:
        assert client.get("/v1/review/tasks", params={"flagged": "bad"},
                          headers=MOD).status_code == 422


def _make_low(s):
    async def go(conn):
        await conn.execute(text("UPDATE review_tasks SET priority = 'low'"))
    asyncio.run(run(s, go))


def test_held_low_priority_report_is_never_auto_closed(ug):
    report(ug, "Power cut in the colony, chutiya bijli vibhag", ip="10.0.0.1")
    _make_low(ug)
    age_all_tasks(ug, 30)
    assert close_noise(ug) == 0


def test_clean_low_priority_report_is_still_auto_closed(ug):
    """Control for the test above: the same report without the abuse word is closed."""
    report(ug, "Power cut in the colony since morning", ip="10.0.0.1")
    _make_low(ug)
    age_all_tasks(ug, 30)
    assert close_noise(ug) == 1
