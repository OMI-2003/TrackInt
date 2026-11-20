"""Filter fixes Task 7 (Omar 20 Nov 2026, B1): a rejection can carry a reason; only rejections
marked `fake` or `abusive` count toward holding a sender's new reports, and a confirmed report
from the same sender clears the earlier ones (shared mobile addresses stay usable)."""

import pytest
from apiutil import MOD
from fastapi.testclient import TestClient
from test_fast_alert_followup import decide, task_id
from test_fast_alert_gate import report, task_of

from cheqworld.main import create_app

IP = "10.0.0.7"


@pytest.fixture
def ug(fa):
    return fa.model_copy(update={"unverified_display_enabled": True})


def send(s, n):
    return report(s, f"Landslide on road number {n}, debris everywhere",
                  lat=30.1 + n * 0.1, lon=79.1, ip=IP)


def reject(s, rid, reason=None):
    body = {"decision": "reject", "notes": "checked"}
    if reason:
        body["reject_reason"] = reason
    with TestClient(create_app(s)) as client:
        decide(client, s, rid, **body)


def held_for_history(s, rid):
    return "held_sender_history" in task_of(s, rid)["reasons"]


def test_two_fake_rejections_hold_the_sender(ug):
    for n in (1, 2):
        reject(ug, send(ug, n), "fake")
    assert held_for_history(ug, send(ug, 3))


def test_fake_and_abusive_both_count(ug):
    reject(ug, send(ug, 1), "fake")
    reject(ug, send(ug, 2), "abusive")
    assert held_for_history(ug, send(ug, 3))


def test_other_reasons_do_not_count(ug):
    reject(ug, send(ug, 1), "outside_area")
    reject(ug, send(ug, 2), "old")
    assert not held_for_history(ug, send(ug, 3))


def test_reject_without_reason_does_not_count(ug):
    reject(ug, send(ug, 1))
    reject(ug, send(ug, 2))
    assert not held_for_history(ug, send(ug, 3))


def test_a_confirmed_report_clears_the_history(ug):
    for n in (1, 2):
        reject(ug, send(ug, n), "fake")
    good = send(ug, 3)
    with TestClient(create_app(ug)) as client:
        decide(client, ug, good, decision="create_incident", confirmed_categories=["landslide"])
    assert not held_for_history(ug, send(ug, 4))


def test_reject_reason_only_with_reject(ug):
    rid = send(ug, 1)
    with TestClient(create_app(ug)) as client:
        tid = task_id(client, ug, rid)
        res = client.post(f"/v1/review/tasks/{tid}/decision", headers=MOD,
                          json={"decision": "acknowledge", "reject_reason": "fake"})
        assert res.status_code == 422
        res = client.post(f"/v1/review/tasks/{tid}/decision", headers=MOD,
                          json={"decision": "reject", "reject_reason": "bad"})
        assert res.status_code == 422
