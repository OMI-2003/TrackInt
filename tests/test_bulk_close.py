"""Clear old Background items in one tap (Omar 26 Nov 2026): News / Satellite fires / Both,
older than 24 / 48 h (2 Dec 2026) (no "close all"), count first, then close. Closed items are
'acknowledge' by the moderator, audited and reopenable; nothing else is ever touched."""

import pytest
from apiutil import MOD
from fastapi.testclient import TestClient
from test_fast_alert_gate import report
from test_moderator_hints import LANDSLIDE, feed
from test_needs_me_now import sql
from test_review_background import add_news
from test_risk import firms_fire

from cheqworld.main import create_app

URL = "/v1/review/background/close"


@pytest.fixture
def s(fa):
    return fa.model_copy(update={"fast_alerts_enabled": False})


def call(s, method, path, json=None, headers=MOD):
    with TestClient(create_app(s)) as client:
        return client.request(method, path, json=json, headers=headers)


def tasks(s):
    with TestClient(create_app(s)) as client:
        res = client.get("/v1/review/tasks", params={"status": "done", "limit": 100},
                         headers=MOD)
        assert res.status_code == 200, res.text
        return res.json()


def pending_sources(s):
    rows = []

    async def go(conn):
        from sqlalchemy import text
        res = await conn.execute(text(
            "SELECT r.source_id FROM review_tasks t JOIN events e ON e.id = t.event_id "
            "JOIN raw_items r ON r.id = e.raw_item_id WHERE t.status = 'pending' "
            "ORDER BY r.source_id"))
        rows.extend(res.scalars())
    import asyncio

    from apiutil import run_db
    asyncio.run(run_db(s, go))
    return rows


def setup_items(s):
    add_news(s, key="old-news")
    feed(s, firms_fire(30.5, 79.5))
    sql(s, "UPDATE review_tasks SET created_at = now() - interval '25 hours'")   # both old
    add_news(s, key="fresh-news", text_="Flood warning for Uttarkashi villages")  # fresh
    report(s, LANDSLIDE)                                                         # a report
    sql(s, "UPDATE review_tasks SET created_at = now() - interval '25 hours' "
           "WHERE event_id IN (SELECT e.id FROM events e JOIN raw_items r "
           "ON r.id = e.raw_item_id WHERE r.source_id = 'community')")          # old report


def test_options_come_from_the_config(s):
    body = call(s, "GET", "/v1/review/background/options").json()
    assert [k["id"] for k in body["kinds"]] == ["news", "satellite"]
    assert body["hours"] == [24, 48]   # 2 Dec 2026: only items already off the map
    assert all(k["label"] and k["label_hi"] for k in body["kinds"])


def test_dry_run_counts_and_changes_nothing(s):
    setup_items(s)
    before = pending_sources(s)
    res = call(s, "POST", URL, {"kinds": ["news", "satellite"], "older_than_hours": 24,
                                "dry_run": True})
    assert res.status_code == 200, res.text
    assert res.json()["count"] == 2
    assert pending_sources(s) == before


def test_close_old_news_only(s):
    setup_items(s)
    res = call(s, "POST", URL, {"kinds": ["news"], "older_than_hours": 24})
    assert res.status_code == 200 and res.json()["count"] == 1
    assert pending_sources(s) == ["community", "gdelt", "nasa_firms"]   # fresh news stays


def test_close_both_never_touches_reports(s):
    setup_items(s)
    assert call(s, "POST", URL, {"kinds": ["news", "satellite"],
                                 "older_than_hours": 24}).json()["count"] == 2
    assert pending_sources(s) == ["community", "gdelt"]


def test_closed_items_are_audited_and_reopenable(s):
    setup_items(s)
    call(s, "POST", URL, {"kinds": ["satellite"], "older_than_hours": 24})
    [fire] = tasks(s)
    assert fire["decision"] == "acknowledge" and "bulk" in fire["decision_notes"]
    assert fire["decided_by"] != "system"
    res = call(s, "POST", f"/v1/review/tasks/{fire['id']}/reopen")
    assert res.status_code == 200, res.text
    assert "nasa_firms" in pending_sources(s)

    async def audit_rows(conn):
        from sqlalchemy import text
        return (await conn.execute(text(
            "SELECT count(*) FROM audit_log WHERE action = 'review.bulk_closed'"))).scalar_one()
    import asyncio

    from apiutil import run_db
    assert asyncio.run(run_db(s, audit_rows)) == 1


@pytest.mark.parametrize("body", [{"kinds": ["news"], "older_than_hours": 1},
                                  {"kinds": ["news"], "older_than_hours": 0},
                                  {"kinds": ["reports"], "older_than_hours": 24},
                                  {"kinds": [], "older_than_hours": 24}])
def test_only_the_offered_choices(s, body):
    assert call(s, "POST", URL, body).status_code == 422


def test_login_required(s):
    assert call(s, "POST", URL, {"kinds": ["news"], "older_than_hours": 24},
                headers={}).status_code == 401


# ------------------------------------------------------------------ review fixes 26 Nov

def test_hidden_sample_items_are_not_counted(s):
    setup_items(s)
    sql(s, "UPDATE review_tasks SET is_mock = true WHERE event_id IN (SELECT e.id FROM events e "
           "JOIN raw_items r ON r.id = e.raw_item_id WHERE r.source_id = 'nasa_firms')")
    body = {"kinds": ["news", "satellite"], "older_than_hours": 24, "dry_run": True}
    assert call(s, "POST", URL, body).json()["count"] == 1               # MOCK_MODE off


def test_held_or_flagged_background_items_are_never_closed(s):
    setup_items(s)
    sql(s, "UPDATE review_tasks SET reasons = reasons || ARRAY['flag_chain:x'] "
           "WHERE event_id IN (SELECT e.id FROM events e JOIN raw_items r "
           "ON r.id = e.raw_item_id WHERE r.source_id = 'nasa_firms')")
    assert call(s, "POST", URL, {"kinds": ["satellite"], "older_than_hours": 24,
                                 "dry_run": True}).json()["count"] == 0


def test_an_item_decided_meanwhile_is_not_overwritten(s, monkeypatch):
    """Review I2: between the selection and the update another decision can land."""
    setup_items(s)
    from cheqworld.core import audit
    real = audit.record
    state = {"first": True}

    async def record(conn, actor, action, *a, **kw):
        if action == "review.bulk_closed" and state["first"]:
            state["first"] = False                     # someone decides the OTHER item now
            from sqlalchemy import text
            await conn.execute(text(
                "UPDATE review_tasks SET status = 'done', decision = 'create_incident' "
                "WHERE status = 'pending' AND event_id IN (SELECT e.id FROM events e JOIN "
                "raw_items r ON r.id = e.raw_item_id WHERE r.source_id IN "
                "('gdelt', 'nasa_firms')) AND created_at < now() - interval '24 hours'"))
        return await real(conn, actor, action, *a, **kw)
    monkeypatch.setattr(audit, "record", record)
    res = call(s, "POST", URL, {"kinds": ["news", "satellite"], "older_than_hours": 24})
    assert res.json()["count"] == 1
    decisions = sorted(t["decision"] for t in tasks(s))
    assert decisions == ["acknowledge", "create_incident"]
