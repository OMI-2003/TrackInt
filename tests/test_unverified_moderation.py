"""Moderator API for unverified groups (Part A, approved by Omar 19 Nov 2026): list, one-call
confirm (Verified + published + CONFIRMED push only if pushed), reject, hide/show text, public
updates, severity/summary edits. Everything audited; login required."""

import asyncio

import pytest
from apiutil import MOD
from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from test_fast_alert_followup import decide, kinds
from test_fast_alert_gate import alerts, report

from cheqworld.db import tables as t
from cheqworld.main import create_app


@pytest.fixture
def ug(fa):
    return fa.model_copy(update={"unverified_display_enabled": True,
                                 "fast_alerts_enabled": False})


@pytest.fixture
def both(fa):
    return fa.model_copy(update={"unverified_display_enabled": True})


def three(s):
    return [report(s, "Landslide near the village, road blocked", ip="10.0.0.1"),
            report(s, "Landslide here, boulders on the road", lat=30.502, ip="10.0.0.2"),
            report(s, "Landslide blocking the road now", lat=30.503, ip="10.0.0.3")]


def post(s, path, json=None, headers=MOD):
    with TestClient(create_app(s)) as client:
        return client.post(path, json=json or {}, headers=headers)


def get(s, path, **params):
    with TestClient(create_app(s)) as client:
        return client.get(path, params=params, headers=MOD)


def incidents(s):
    async def go(conn):
        return [dict(r) for r in (await conn.execute(select(t.incidents))).mappings()]
    return asyncio.run(run(s, go))


def open_tasks(s):
    async def go(conn):
        return (await conn.execute(text(
            "SELECT count(*) FROM review_tasks WHERE status <> 'done'"))).scalar_one()
    return asyncio.run(run(s, go))


def feed(s):
    with TestClient(create_app(s)) as client:
        return client.get("/v1/alerts").json()["alerts"]


def test_list_groups_with_their_reports(ug):
    three(ug)
    [g] = get(ug, "/v1/review/unverified").json()
    assert (g["status"], g["report_count"], g["people_count"], g["pushed"]) == (
        "active", 3, 3, False)
    assert len(g["reports"]) == 3 and all(r["task_id"] for r in g["reports"])
    assert g["reports"][0]["original_text"].startswith("Landslide near the village")


def test_confirm_in_one_call(ug):
    three(ug)
    [g] = alerts(ug)
    res = post(ug, f"/v1/review/unverified/{g['id']}/confirm",
               {"basis": "called_officials", "note": "SDM office confirmed"})
    assert res.status_code == 200, res.text
    [inc] = incidents(ug)
    assert (res.json()["incident_id"], inc["state"], inc["published"]) == (
        inc["id"], "verified", True)
    assert (inc["verification_basis_code"], inc["severity"], inc["severity_source"]) == (
        "called_officials", "high", "confirmed")
    assert "SDM office confirmed" in inc["verification_basis"]
    assert inc["summary"] == "Landslide near the village, road blocked"
    assert open_tasks(ug) == 0
    [g2] = alerts(ug)
    assert (g2["status"], g2["incident_id"]) == ("confirmed", inc["id"])
    [item] = feed(ug)
    assert item["kind"] == "moderated_incident"
    assert item["severity"] == {"level": "high", "source": "confirmed"}
    assert kinds(ug) == []                                  # display-only: no push


def test_confirm_pushed_group_sends_confirmed(both):
    report(both, "Flash flood in the river, water rising fast")
    [g] = alerts(both)
    assert post(both, f"/v1/review/unverified/{g['id']}/confirm",
                {"basis": "saw_myself"}).status_code == 200
    assert kinds(both) == ["fast_alert", "fast_alert_confirmed"]


def test_second_confirm_is_refused(ug):
    """Review Focus 5: a double tap or two moderators never make two incidents."""
    report(ug, "Landslide near the village, road blocked")
    [g] = alerts(ug)
    assert post(ug, f"/v1/review/unverified/{g['id']}/confirm",
                {"basis": "saw_myself"}).status_code == 200
    assert post(ug, f"/v1/review/unverified/{g['id']}/confirm",
                {"basis": "saw_myself"}).status_code == 409
    assert len(incidents(ug)) == 1


def test_confirm_reuses_an_incident_a_member_is_linked_to(ug):
    rids = three(ug)
    with TestClient(create_app(ug)) as client:
        inc = decide(client, ug, rids[0], decision="create_incident", title="Landslide",
                     confirmed_categories=["landslide"])["incident_id"]
    [g] = alerts(ug)
    res = post(ug, f"/v1/review/unverified/{g['id']}/confirm", {"basis": "several_reports"})
    assert res.status_code == 200, res.text
    assert res.json()["incident_id"] == inc and len(incidents(ug)) == 1
    assert open_tasks(ug) == 0


def test_confirm_an_expired_group(ug):
    report(ug, "Landslide near the village, road blocked")
    [g] = alerts(ug)
    asyncio.run(run(ug, lambda c: c.execute(text("UPDATE fast_alerts SET status='expired'"))))
    assert post(ug, f"/v1/review/unverified/{g['id']}/confirm",
                {"basis": "saw_myself"}).status_code == 200
    assert [a["kind"] for a in feed(ug)] == ["moderated_incident"]


def test_unclear_timing_needs_timing(ug):
    report(ug, "Landslide near the village, road blocked", timing="UNCLEAR")
    [g] = alerts(ug)
    res = post(ug, f"/v1/review/unverified/{g['id']}/confirm", {"basis": "saw_myself"})
    assert res.status_code == 409 and "timing" in res.json()["detail"]
    assert post(ug, f"/v1/review/unverified/{g['id']}/confirm",
                {"basis": "saw_myself", "timing": "LIVE"}).status_code == 200


def test_bad_basis_refused(ug):
    report(ug, "Landslide near the village, road blocked")
    [g] = alerts(ug)
    assert post(ug, f"/v1/review/unverified/{g['id']}/confirm",
                {"basis": "a_hunch"}).status_code == 422


def test_reject_the_whole_group(ug):
    three(ug)
    [g] = alerts(ug)
    assert post(ug, f"/v1/review/unverified/{g['id']}/reject",
                {"reason": "old photo from 2023"}).status_code == 200
    assert alerts(ug)[0]["status"] == "cancelled" and open_tasks(ug) == 0
    assert feed(ug) == [] and kinds(ug) == []
    assert post(ug, f"/v1/review/unverified/{g['id']}/reject",
                {"reason": "again"}).status_code == 409


def test_reject_pushed_group_sends_cancelled(both):
    report(both, "Flash flood in the river, water rising fast")
    [g] = alerts(both)
    post(both, f"/v1/review/unverified/{g['id']}/reject", {"reason": "old video"})
    assert kinds(both) == ["fast_alert", "fast_alert_cancelled"]


def test_reject_needs_a_reason(ug):
    report(ug, "Landslide near the village, road blocked")
    [g] = alerts(ug)
    assert post(ug, f"/v1/review/unverified/{g['id']}/reject", {"reason": "x"}).status_code \
        == 422


def test_hide_and_show_text(ug):
    report(ug, "Landslide near the village, road blocked")
    [g] = alerts(ug)
    assert post(ug, f"/v1/review/unverified/{g['id']}/hide-text").status_code == 200
    assert feed(ug)[0]["text"] is None
    assert post(ug, f"/v1/review/unverified/{g['id']}/show-text").status_code == 200
    assert feed(ug)[0]["text"] == "Landslide near the village, road blocked"


def test_public_update_and_details(ug):
    report(ug, "Landslide near the village, road blocked")
    [g] = alerts(ug)
    inc = post(ug, f"/v1/review/unverified/{g['id']}/confirm",
               {"basis": "saw_myself"}).json()["incident_id"]
    res = post(ug, f"/v1/incidents/{inc}/updates", {"text": "One lane open again"})
    assert res.status_code == 200, res.text
    assert post(ug, f"/v1/incidents/{inc}/details",
                {"severity": "moderate", "summary": "Road partly open"}).status_code == 200
    with TestClient(create_app(ug)) as client:
        page = client.get(f"/v1/alerts/{inc}").json()
    assert page["timeline"][0]["text"] == "Update: One lane open again"
    assert page["severity"] == {"level": "moderate", "source": "confirmed"}
    assert page["description"] == "Road partly open"
    assert post(ug, f"/v1/incidents/{inc}/updates", {"text": "ok"}).status_code == 422


def test_create_incident_decision_accepts_severity(ug):
    rid = report(ug, "Landslide near the village, road blocked")
    with TestClient(create_app(ug)) as client:
        inc = decide(client, ug, rid, decision="create_incident", title="Landslide",
                     confirmed_categories=["landslide"], severity="critical",
                     summary="Big slide")["incident_id"]
    [row] = [i for i in incidents(ug) if i["id"] == inc]
    assert (row["severity"], row["severity_source"], row["summary"]) == (
        "critical", "confirmed", "Big slide")


def test_audited(ug):
    report(ug, "Landslide near the village, road blocked")
    [g] = alerts(ug)
    post(ug, f"/v1/review/unverified/{g['id']}/hide-text")
    post(ug, f"/v1/review/unverified/{g['id']}/confirm", {"basis": "saw_myself"})

    async def go(conn):
        return set((await conn.execute(text("SELECT action FROM audit_log"))).scalars())
    actions = asyncio.run(run(ug, go))
    assert {"unverified.text_hidden", "unverified.confirmed"} <= actions


def test_login_required(ug):
    report(ug, "Landslide near the village, road blocked")
    [g] = alerts(ug)
    assert post(ug, f"/v1/review/unverified/{g['id']}/confirm", {"basis": "saw_myself"},
                headers={}).status_code == 401
    with TestClient(create_app(ug)) as client:
        assert client.get("/v1/review/unverified").status_code == 401
