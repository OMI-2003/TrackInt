"""Unverified group lifetime and consistency (Part A, approved by Omar 19 Nov 2026): hidden after
6 h without a decision (counted from the latest report), counts follow the moderator's
per-report decisions, only pushed groups push or raise district risk."""

import asyncio

import pytest
from apiutil import MOD
from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_fast_alert_followup import decide, kinds
from test_fast_alert_gate import alerts, report
from test_review_queue_grouping import age_all_tasks, close_noise, tasks

from cheqworld.config_files import load_alert_rules
from cheqworld.core.timeutil import utcnow
from cheqworld.fast_alerts import groups
from cheqworld.main import create_app
from cheqworld.risk.service import district_risk


@pytest.fixture
def ug(fa):
    return fa.model_copy(update={"unverified_display_enabled": True,
                                 "fast_alerts_enabled": False})


@pytest.fixture
def both(fa):
    return fa.model_copy(update={"unverified_display_enabled": True})


def _age_group(s, *, created_h: float, last_h: float) -> None:
    async def go(conn):
        await conn.execute(text(
            "UPDATE fast_alerts SET created_at = now() - make_interval(secs => :c), "
            "last_report_at = now() - make_interval(secs => :l)"),
            {"c": created_h * 3600, "l": last_h * 3600})
    asyncio.run(run(s, go))


def _expire(s) -> int:
    rules = load_alert_rules(s.config_dir)
    return asyncio.run(run(s, lambda c: groups.expire_stale(c, s, rules, utcnow())))


def _counts(s, group_id):
    return asyncio.run(run(s, lambda c: groups.public_counts(c, group_id)))


def test_stays_until_six_hours(ug):
    report(ug, "Landslide near the village, road blocked")
    _age_group(ug, created_h=5.98, last_h=5.98)
    assert _expire(ug) == 0 and alerts(ug)[0]["status"] == "active"


def test_hidden_after_six_hours_without_push(ug):
    report(ug, "Landslide near the village, road blocked")
    _age_group(ug, created_h=6.02, last_h=6.02)
    assert _expire(ug) == 1
    assert alerts(ug)[0]["status"] == "expired" and kinds(ug) == []


def test_six_hours_count_from_the_latest_report(ug):
    report(ug, "Landslide near the village, road blocked")
    _age_group(ug, created_h=7, last_h=2)
    assert _expire(ug) == 0


def test_switch_off_never_expires(fa):
    report(fa, "Flash flood in the river")          # pushed fast alert, switch off
    _age_group(fa, created_h=9, last_h=9)
    assert _expire(fa) == 0 and alerts(fa)[0]["status"] == "active"


def test_rejecting_one_report_shrinks_public_counts(ug):
    rids = [report(ug, "Landslide near the village, road blocked", ip="10.0.0.1"),
            report(ug, "Landslide here, boulders on the road", lat=30.502, ip="10.0.0.2"),
            report(ug, "Landslide blocking the road now", lat=30.503, ip="10.0.0.3")]
    [g] = alerts(ug)
    assert _counts(ug, g["id"]) == (3, 3)
    with TestClient(create_app(ug)) as client:
        decide(client, ug, rids[2], decision="reject", notes="old photo")
    assert _counts(ug, g["id"]) == (2, 2)
    assert alerts(ug)[0]["status"] == "active"


def test_rejecting_all_cancels_display_only_without_push(ug):
    rid = report(ug, "Landslide near the village, road blocked")
    with TestClient(create_app(ug)) as client:
        decide(client, ug, rid, decision="reject", notes="not real")
    assert alerts(ug)[0]["status"] == "cancelled" and kinds(ug) == []


def test_rejecting_pushed_group_still_sends_cancelled(both):
    rid = report(both, "Flash flood in the river, water rising fast")
    with TestClient(create_app(both)) as client:
        decide(client, both, rid, decision="reject", notes="old video")
    assert alerts(both)[0]["status"] == "cancelled"
    assert kinds(both) == ["fast_alert", "fast_alert_cancelled"]


def test_publishing_linked_incident_confirms_display_only_without_push(ug):
    rid = report(ug, "Landslide near the village, road blocked")
    with TestClient(create_app(ug)) as client:
        inc = decide(client, ug, rid, decision="create_incident", title="Landslide",
                     confirmed_categories=["landslide"])["incident_id"]
        client.post(f"/v1/incidents/{inc}/publish", headers=MOD)
    [g] = alerts(ug)
    assert (g["status"], g["incident_id"]) == ("confirmed", inc) and kinds(ug) == []


def test_publishing_confirms_an_expired_group(ug):
    rid = report(ug, "Landslide near the village, road blocked")
    _age_group(ug, created_h=7, last_h=7)
    _expire(ug)
    with TestClient(create_app(ug)) as client:
        inc = decide(client, ug, rid, decision="create_incident", title="Landslide",
                     confirmed_categories=["landslide"])["incident_id"]
        client.post(f"/v1/incidents/{inc}/publish", headers=MOD)
    assert alerts(ug)[0]["status"] == "confirmed"


def test_auto_close_works_for_display_only_noise(ug):
    report(ug, "Heavy rain on the road since morning", ip="10.0.0.1")
    report(ug, "Heavy rain on the road since morning", ip="10.0.0.2")   # exact copy: low
    age_all_tasks(ug, 7)
    assert close_noise(ug) == 1
    [closed] = tasks(ug, status="done")
    assert (closed["decision"], closed["decided_by"]) == ("acknowledge", "system")
    assert alerts(ug)[0]["status"] == "active"           # the first report is still open


def test_auto_close_never_touches_pushed_groups(both):
    report(both, "Flash flood in the river", ip="10.0.0.1")
    report(both, "Flash flood in the river", ip="10.0.0.2")             # copy, pushed group
    age_all_tasks(both, 7)
    assert close_noise(both) == 0


def test_display_only_group_does_not_raise_district_risk(ug):
    report(ug, "Landslide near the village, road blocked")
    rules = load_alert_rules(ug.config_dir)
    from cheqworld.config_files import load_sources
    risk = asyncio.run(run(ug, lambda c: district_risk(c, ug, rules,
                                                       load_sources(ug.config_dir))))
    chamoli = next(d for d in risk["districts"] if d["district"] == "Chamoli")
    assert all(r["kind"] != "unverified_report" for r in chamoli["reasons"])


def test_unconfirmed_escalation_only_for_pushed(ug):
    from cheqworld.fast_alerts.followup import escalate_unconfirmed
    report(ug, "Landslide near the village, road blocked")
    _age_group(ug, created_h=4, last_h=4)
    rules = load_alert_rules(ug.config_dir)
    n = asyncio.run(run(ug, lambda c: escalate_unconfirmed(c, ug, rules, utcnow())))
    assert n == 0

