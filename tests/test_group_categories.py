"""UNVERIFIED alerts keep a list of categories (Omar 1 Dec 2026, migration 0013).

Until a moderator sets them, the reports add up ("road blocked" + "landslide" = both, the most
serious leads); once a moderator set them nothing automatic changes them. Push follow-ups name
the hazard people were warned about. A vague report keeps the topic its reporter chose. Topic
filters match an item when any of its categories is in the topic."""

import asyncio

from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update
from test_fast_alert_gate import alerts, report
from test_no_past_public import published_incident

from cheqworld.auth import SYSTEM_ACTOR
from cheqworld.config_files import load_alert_rules
from cheqworld.core.enums import EventTiming
from cheqworld.db import tables as t
from cheqworld.fast_alerts import followup
from cheqworld.main import create_app


def _ug(fa):
    return fa.model_copy(update={"unverified_display_enabled": True,
                                 "fast_alerts_enabled": False})


def _sql(s, sql: str, **params) -> None:
    async def go(conn):
        await conn.execute(text(sql), params)
    asyncio.run(run(s, go))


def _feed(s, **params) -> list[dict]:
    with TestClient(create_app(s)) as client:
        return client.get("/v1/alerts", params=params).json()["alerts"]


def test_new_group_keeps_the_reports_categories(fa):
    s = _ug(fa)
    report(s, "Landslide near the village, road blocked")
    [g] = alerts(s)
    assert g["categories"] == ["landslide", "road_blockage"]
    assert (g["hazard"], g["topic"], g["categories_by_moderator"]) == ("landslide", "land", False)
    [item] = _feed(s)
    assert item["categories"] == ["landslide", "road_blockage"]


def test_joining_reports_add_up_until_a_moderator_sets_them(fa):
    s = _ug(fa)
    report(s, "Road blocked near the village, long jam", ip="10.0.0.1")
    [g] = alerts(s)
    assert g["categories"] == ["road_blockage"]
    report(s, "Landslide near the village, road blocked", lat=30.501, ip="10.0.0.2")
    [g] = alerts(s)
    assert g["categories"] == ["landslide", "road_blockage"]
    assert (g["hazard"], g["topic"]) == ("landslide", "land")
    [item] = _feed(s)
    assert item["title"].startswith("UNVERIFIED") and "Landslide" in item["title"]


def test_moderator_set_categories_never_change_by_themselves(fa):
    s = _ug(fa)
    report(s, "Road blocked near the village, long jam", ip="10.0.0.1")
    [g] = alerts(s)
    _sql(s, "UPDATE fast_alerts SET categories_by_moderator = true WHERE id = :g", g=g["id"])
    report(s, "Landslide near the village, road blocked", lat=30.501, ip="10.0.0.2")
    [g2] = alerts(s)
    assert (g2["categories"], g2["hazard"]) == (["road_blockage"], "road_blockage")


def test_at_most_four_least_serious_drop_off(fa):
    s = _ug(fa)
    report(s, "Heavy rain and fog, road blocked near the village", ip="10.0.0.1")
    report(s, "Cloudburst, flood and landslide near the village", lat=30.501, ip="10.0.0.2")
    groups = alerts(s)
    cats = next(g["categories"] for g in groups if "cloudburst" in g["categories"]
                or "flood" in g["categories"])
    assert len(cats) <= 4
    assert "fog" not in cats or len(cats) < 4          # the least serious go first


def test_reporter_topic_kept_for_other_only_groups(fa):
    s = _ug(fa).model_copy(update={"screening_enabled": False})
    report(s, "Something strange happening here", extra={"topic": "health"})
    [g] = alerts(s)
    assert (g["categories"], g["topic"]) == (["other"], "health")
    assert [a["topic"]["id"] for a in _feed(s, topic="health")] == ["health"]


def test_public_topic_filter_matches_any_category(fa):
    s = _ug(fa)
    report(s, "Landslide near the village, road blocked")
    inc = published_incident(s, "Flood and bridge washed away", EventTiming.LIVE, 30.7)
    _sql(s, "UPDATE incidents SET categories = ARRAY['flood','infrastructure_outage'] "
            "WHERE id = :i", i=inc)
    kinds = lambda **p: sorted(a["kind"] for a in _feed(s, **p))  # noqa: E731
    assert kinds(topic="traffic") == ["unverified_report"]
    assert kinds(topic="land") == ["unverified_report"]
    assert kinds(topic="infrastructure") == ["moderated_incident"]
    assert kinds(topic="weather") == ["moderated_incident"]
    assert kinds(topic="fire") == []


def test_followups_name_the_hazard_people_were_warned_about(fa):
    report(fa, "Flash flood in the river")                     # pushed fast alert
    [g] = alerts(fa)
    assert (g["pushed"], g["pushed_hazard"]) == (True, "flood")
    _sql(fa, "UPDATE fast_alerts SET hazard = 'heavy_rain', categories = ARRAY['heavy_rain'] "
             "WHERE id = :g", g=g["id"])
    rules = load_alert_rules(fa.config_dir)
    asyncio.run(run(fa, lambda c: followup._resolve(c, rules, g["id"], "cancelled",
                                                    SYSTEM_ACTOR)))

    async def last(conn):
        return (await conn.execute(select(t.notifications.c.message_title)
                .where(t.notifications.c.kind == "fast_alert_cancelled"))).scalar_one()
    title = asyncio.run(run(fa, last))
    assert "Flood" in title and "Heavy rain" not in title

    from cheqworld.notifications.deliver import message_for

    async def built(conn):
        row = (await conn.execute(select(t.notifications)
               .where(t.notifications.c.kind == "fast_alert_cancelled"))).mappings().one()
        return await message_for(conn, fa, dict(row))
    msg = asyncio.run(run(fa, built))
    assert "Flood" in msg.title_en and "बाढ़" in msg.title_hi


def test_gate_never_rewrites_moderator_categories(fa):
    both = fa.model_copy(update={"unverified_display_enabled": True})
    report(both, "Flash flood in the river", timing="PRE", ip="10.0.0.1")   # shown, no push
    [g] = alerts(both)
    assert g["pushed"] is False

    async def moderator_says_rain(conn):
        await conn.execute(update(t.fast_alerts).where(t.fast_alerts.c.id == g["id"]).values(
            categories=["heavy_rain"], hazard="heavy_rain", topic="weather",
            categories_by_moderator=True))
    asyncio.run(run(both, moderator_says_rain))
    report(both, "Flood water rising fast in the river", lat=30.501, ip="10.0.0.2")
    rows = alerts(both)
    mine = next(r for r in rows if r["id"] == g["id"])
    assert (mine["categories"], mine["hazard"]) == (["heavy_rain"], "heavy_rain")
    assert mine["pushed"] is False                 # the moderator ruled flood out: no push


# ------------------------------------------------ review fixes (2 Dec 2026)
def test_public_items_always_lead_with_the_most_serious(fa):
    """Review I1: incidents from before (or made through the generic API) may store an
    unordered list; the public item still leads with the most serious, without 'other'."""
    s = _ug(fa)
    inc = published_incident(s, "Road blocked by a slide", EventTiming.LIVE, 30.7)
    _sql(s, "UPDATE incidents SET categories = ARRAY['road_blockage','other','landslide'] "
            "WHERE id = :i", i=inc)
    [item] = _feed(s)
    assert item["categories"] == ["landslide", "road_blockage"]
    assert item["topic"]["id"] == "land"


def test_generic_decision_stores_an_ordered_list(fa):
    from apiutil import MOD
    s = _ug(fa).model_copy(update={"unverified_display_enabled": False})
    report(s, "Landslide near the village, road blocked")

    async def task_id(conn):
        return (await conn.execute(select(t.review_tasks.c.id))).scalar_one()
    tid = asyncio.run(run(s, task_id))
    with TestClient(create_app(s)) as client:
        res = client.post(f"/v1/review/tasks/{tid}/decision", headers=MOD, json={
            "decision": "create_incident", "notes": "ok",
            "confirmed_categories": ["road_blockage", "other", "landslide"]})
    assert res.status_code == 200, res.text

    async def cats(conn):
        return (await conn.execute(select(t.incidents.c.categories))).scalar_one()
    assert asyncio.run(run(s, cats)) == ["landslide", "road_blockage"]


def test_a_report_read_just_before_the_moderator_saved_cannot_overwrite(fa, monkeypatch):
    """Review I2: a worker that read the group just before the moderator's "Change category"
    must not write its stale list over the moderator's choice."""
    from cheqworld.fast_alerts import groups
    s = _ug(fa)
    report(s, "Road blocked near the village, long jam", ip="10.0.0.1")
    [g] = alerts(s)
    stale = dict(g)                                   # what the worker read (flag still false)
    _sql(s, "UPDATE fast_alerts SET categories = ARRAY['infrastructure_outage'], "
            "hazard = 'infrastructure_outage', categories_by_moderator = true WHERE id = :g",
         g=g["id"])

    async def stale_partner(conn, event):
        return stale
    monkeypatch.setattr(groups, "_partner_group", stale_partner)
    report(s, "Landslide near the village, road blocked", lat=30.501, ip="10.0.0.2")
    [g2] = alerts(s)
    assert (g2["categories"], g2["hazard"]) == (["infrastructure_outage"], "infrastructure_outage")
    assert g2["last_report_at"] > g["last_report_at"]  # the report still joined the group
