"""Filter fixes Task 1 (approved by Omar 20 Nov 2026): a held or flagged report is never the
second witness of a push; a flagged report never starts or upgrades a push; quick confirm and
create_incident never publish the reporter's raw text or words the moderator hid."""

import re

import pytest
from fastapi.testclient import TestClient
from test_fast_alert_followup import decide, kinds
from test_fast_alert_gate import alerts, links, report
from test_unverified_moderation import incidents, post

from cheqworld.main import create_app


@pytest.fixture
def both(fa):
    return fa.model_copy(update={"unverified_display_enabled": True})


@pytest.fixture
def ug(fa):
    return fa.model_copy(update={"unverified_display_enabled": True,
                                 "fast_alerts_enabled": False})


def flag_sikh(monkeypatch):
    """Screening stand-in: reports mentioning 'sikh' are FLAGGED (shown + please check)."""
    async def screen(conn, s, cfg, **kw):
        return ["flag_sensitive:sikh"] if "sikh" in kw["text"].lower() else []
    monkeypatch.setattr("cheqworld.ingestion.pipeline.screen_report", screen)


def event_ids_in_groups(s) -> set[str]:
    return {link["event_id"] for link in links(s)}


def test_held_report_is_never_a_witness(both):
    """Review Focus 1: held fire report from A + clean fire report from B -> no push."""
    report(both, "Forest fire near the houses, danga ho raha hai", ip="10.0.0.1")
    report(both, "Forest fire spreading near the houses", lat=30.501, ip="10.0.0.2")
    assert kinds(both) == []
    assert all(a["pushed"] is False for a in alerts(both))
    [group] = alerts(both)                 # only B's display group
    assert group["report_count"] == 1


def test_flagged_report_is_never_a_witness(both, monkeypatch):
    flag_sikh(monkeypatch)
    report(both, "Forest fire near the gurudwara, sikh yatri ghabraye", ip="10.0.0.1")
    report(both, "Forest fire spreading near the houses", lat=30.501, ip="10.0.0.2")
    assert kinds(both) == []
    assert all(a["pushed"] is False for a in alerts(both))
    assert len(event_ids_in_groups(both)) == 2          # flagged reports ARE shown


def test_flagged_report_never_triggers_a_push(both, monkeypatch):
    flag_sikh(monkeypatch)
    report(both, "Flash flood in the river, sikh yatri phanse", ip="10.0.0.1")
    [group] = alerts(both)
    assert group["pushed"] is False and kinds(both) == []


PHONE_REPORT = "Landslide near the village, call 9876543210 for help"


def test_quick_confirm_without_title_uses_system_title(ug):
    report(ug, PHONE_REPORT)
    [g] = alerts(ug)
    res = post(ug, f"/v1/review/unverified/{g['id']}/confirm", {"basis": "saw_myself"})
    assert res.status_code == 200, res.text
    [inc] = incidents(ug)
    assert not re.search(r"\d{5}", inc["title"]) and "Landslide" in inc["title"]
    assert "9876543210" not in (inc["summary"] or "")


def test_quick_confirm_keeps_hidden_text_hidden(ug):
    report(ug, "Landslide near the village, my cousin Ramesh saw it, road blocked")
    [g] = alerts(ug)
    assert post(ug, f"/v1/review/unverified/{g['id']}/hide-text").status_code == 200
    assert post(ug, f"/v1/review/unverified/{g['id']}/confirm",
                {"basis": "saw_myself"}).status_code == 200
    [inc] = incidents(ug)
    assert "Ramesh" not in (inc["summary"] or "") and "Ramesh" not in inc["title"]


def test_decide_create_incident_default_title_is_clean(fa):
    rid = report(fa, PHONE_REPORT)
    with TestClient(create_app(fa)) as client:
        decide(client, fa, rid, decision="create_incident", confirmed_categories=["landslide"])
    [inc] = incidents(fa)
    assert "9876543210" not in inc["title"] and "Landslide" in inc["title"]
