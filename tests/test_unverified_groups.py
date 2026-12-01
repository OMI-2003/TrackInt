"""Unverified groups (Part A, approved by Omar 19 Nov 2026): every usable community report
creates or joins one group = one public pin; only reports passing the fast-alert gate push.
Reports go through the real API, worker and pipeline. Districts are the made-up squares of
test_boundaries ("Dehradun" lon 78-79, "Chamoli" lon 79-80, lat 30-31)."""

import asyncio

import pytest
from apiutil import drain_worker, event_id_for
from apiutil import run_db as run
from sqlalchemy import update
from test_fast_alert_gate import alerts, fast_notifications, links, report, task_of
from test_place_matching_pipeline import place

from cheqworld.config_files import load_alert_rules, load_taxonomy
from cheqworld.db import create_engine, repo
from cheqworld.db import tables as t
from cheqworld.fast_alerts import groups
from cheqworld.review.service import get_event


@pytest.fixture
def ug(fa):
    """Show-at-once on, push (fast alerts) off."""
    return fa.model_copy(update={"unverified_display_enabled": True,
                                 "fast_alerts_enabled": False})


@pytest.fixture
def both(fa):
    return fa.model_copy(update={"unverified_display_enabled": True})


def _set_status(s, group_id, status):
    async def go(conn):
        await conn.execute(update(t.fast_alerts).where(t.fast_alerts.c.id == group_id)
                           .values(status=status))
    asyncio.run(run(s, go))


def test_switch_off_makes_no_group(fa):
    off = fa.model_copy(update={"fast_alerts_enabled": False})
    report(off, "Landslide near the village, road blocked")
    assert alerts(off) == []


def test_gps_report_inside_makes_one_display_only_group(ug):
    report(ug, "Landslide near the village, call 9876543210 for help")
    [g] = alerts(ug)
    assert (g["status"], g["trigger_rule"], g["pushed"]) == ("active", "display_only", False)
    assert (g["severity"], g["topic"], g["hazard"]) == ("high", "land", "landslide")
    assert g["district"] == "Chamoli" and g["report_count"] == 1
    assert "9876543210" not in g["public_text"] and "[…]" in g["public_text"]
    assert g["last_report_at"] is not None and g["location"] is not None
    assert fast_notifications(ug) == []


def test_post_timing_waits_for_moderator(ug):
    report(ug, "Landslide yesterday near the village", timing="POST")
    assert alerts(ug) == []


def test_spam_report_not_shown(ug):
    report(ug, "Landslide! http://a.example http://b.example http://c.example http://d.example")
    assert alerts(ug) == []


def test_outside_uttarakhand_not_shown(ug):
    report(ug, "Landslide near the village", lat=28.5, lon=77.5)
    assert alerts(ug) == []


def test_ambiguous_place_not_shown(ug):
    places = [place(11, "Rampur", "village", 30.2, 79.2, "Chamoli"),
              place(12, "Rampur", "village", 30.8, 78.4, "Dehradun")]
    asyncio.run(run(ug, lambda c: repo.upsert_places(c, places)))
    report(ug, "Landslide near Rampur", lat=None, acc=None)
    assert alerts(ug) == []


def test_single_place_name_match_is_shown_with_its_district(ug):
    asyncio.run(run(ug, lambda c: repo.upsert_places(
        c, [place(13, "Gauchar", "town", 30.28, 79.16, "Chamoli")])))
    report(ug, "Landslide near Gauchar, road blocked", lat=None, acc=None)
    [g] = alerts(ug)
    assert (g["district"], g["place_name"]) == ("Chamoli", "Gauchar")


def test_same_event_report_joins_the_group(ug):
    report(ug, "Landslide near the village, road blocked", ip="10.0.0.1")
    report(ug, "Landslide here, boulders on the road", lat=30.502, ip="10.0.0.2")
    [g] = alerts(ug)
    assert g["report_count"] == 2 and len(links(ug)) == 2


def test_exact_copy_joins_the_group(ug):
    report(ug, "Landslide near the village, road blocked", ip="10.0.0.1")
    report(ug, "Landslide near the village, road blocked", ip="10.0.0.2")
    [g] = alerts(ug)
    assert g["report_count"] == 2


def test_gate_upgrades_the_same_group_to_pushed(both):
    report(both, "Flash flood in the river, water rising fast")
    [g] = alerts(both)
    assert (g["pushed"], g["trigger_rule"], g["radius_m"]) == (True, "single_report", 5000)
    assert len(fast_notifications(both)) == 1


def test_display_only_groups_do_not_use_up_the_brakes(both):
    for n in range(4):   # 4 small reports in Chamoli, far apart: display-only groups
        report(both, f"Heavy rain on road number {n}", lat=30.1 + n * 0.2, lon=79.1,
               ip=f"10.0.2.{n}")
    report(both, "Flash flood in the river", lat=30.9, lon=79.9, ip="10.0.2.9")
    assert sum(g["pushed"] for g in alerts(both)) == 1


def test_report_matching_an_expired_group_revives_it(ug):
    report(ug, "Landslide near the village, road blocked", ip="10.0.0.1")
    [g] = alerts(ug)
    _set_status(ug, g["id"], "expired")
    report(ug, "Landslide still blocking the road", lat=30.502, ip="10.0.0.2")
    [g2] = alerts(ug)
    assert (g2["id"], g2["status"], g2["report_count"]) == (g["id"], "active", 2)


def test_report_matching_a_confirmed_group_joins_quietly(ug):
    report(ug, "Landslide near the village, road blocked", ip="10.0.0.1")
    [g] = alerts(ug)
    _set_status(ug, g["id"], "confirmed")
    # ... while its incident is live on the map (since 1 Dec 2026 an ended one is not joined)
    from test_no_past_public import published_incident

    from cheqworld.core.enums import EventTiming
    inc = published_incident(ug, "Landslide", EventTiming.LIVE, 30.5)

    async def link(conn):
        await conn.execute(update(t.fast_alerts).where(t.fast_alerts.c.id == g["id"])
                           .values(incident_id=inc))
    asyncio.run(run(ug, link))
    rid = report(ug, "Landslide still blocking the road", lat=30.502, ip="10.0.0.2")
    [g2] = alerts(ug)
    assert (g2["id"], g2["status"], g2["report_count"]) == (g["id"], "confirmed", 2)
    assert "matches_confirmed_incident" in task_of(ug, rid)["reasons"]


def test_concurrent_joins_end_in_one_group(ug, fa):
    """Review Focus 2: two reports of one event tracked at the same moment -> one group."""
    report(ug, "Landslide near the village, road blocked", ip="10.0.0.1")
    off = ug.model_copy(update={"unverified_display_enabled": False})
    r1 = report(off, "Landslide here, boulders on the road", lat=30.502, ip="10.0.0.2")
    r2 = report(off, "Landslide blocking the road now", lat=30.503, ip="10.0.0.3")
    ids = [event_id_for(ug, r1), event_id_for(ug, r2)]
    rules, taxonomy = load_alert_rules(ug.config_dir), load_taxonomy(ug.config_dir)

    async def both_at_once():
        engine = create_engine(ug)
        try:
            async def one(event_id):
                async with engine.begin() as conn:
                    event = await get_event(conn, event_id)
                    return await groups.track(conn, ug, rules, taxonomy, event)
            return await asyncio.gather(*(one(i) for i in ids))
        finally:
            await engine.dispose()
    results = asyncio.run(both_at_once())
    assert {r.reason for r in results} == {"joined"}
    [g] = alerts(ug)
    assert g["report_count"] == 3 and len(links(ug)) == 3


def test_group_of_event(ug):
    rid = report(ug, "Landslide near the village, road blocked")
    [g] = alerts(ug)

    event_id = event_id_for(ug, rid)

    async def go(conn):
        return await groups.group_of_event(conn, event_id)
    assert asyncio.run(run(ug, go)) == g["id"]


def test_tracking_twice_is_idempotent(ug):
    rid = report(ug, "Landslide near the village, road blocked")
    rules, taxonomy = load_alert_rules(ug.config_dir), load_taxonomy(ug.config_dir)

    event_id = event_id_for(ug, rid)

    async def again(conn):
        return await groups.track(conn, ug, rules, taxonomy, await get_event(conn, event_id))
    assert asyncio.run(run(ug, again)) is None
    [g] = alerts(ug)
    assert g["report_count"] == 1
    drain_worker(ug)


def test_reporter_topic_used_only_when_nothing_found(ug):
    # With the report filter on (default), a no-hazard report is held instead (19 Nov).
    ug = ug.model_copy(update={"screening_enabled": False})
    report(ug, "Something strange happening here", extra={"topic": "health"})
    [g] = alerts(ug)
    assert (g["hazard"], g["topic"]) == ("other", "health")



def test_two_first_reports_at_the_same_moment_make_one_group(ug):
    """Filter fixes Task 9 (review minor 10): neither report can see the other when their
    same-event links are worked out; under the district lock the second still finds the first
    report's group (same hazard, nearby, recent) and joins it."""
    off = ug.model_copy(update={"unverified_display_enabled": False})
    r1 = report(off, "Landslide here, boulders on the road", lat=30.502, ip="10.0.0.2")
    r2 = report(off, "Landslide blocking the road now", lat=30.503, ip="10.0.0.3")
    ids = [event_id_for(ug, r1), event_id_for(ug, r2)]
    rules, taxonomy = load_alert_rules(ug.config_dir), load_taxonomy(ug.config_dir)

    async def both_at_once():
        engine = create_engine(ug)
        try:
            async def one(event_id):
                async with engine.begin() as conn:
                    event = await get_event(conn, event_id)
                    event.extra.pop("possible_same_events", None)   # as if first at once
                    event.duplicate.duplicate_of = None
                    return await groups.track(conn, ug, rules, taxonomy, event)
            return await asyncio.gather(*(one(i) for i in ids))
        finally:
            await engine.dispose()
    results = asyncio.run(both_at_once())
    assert sorted(r.reason for r in results) == ["joined", "new"]
    [g] = alerts(ug)
    assert g["report_count"] == 2
