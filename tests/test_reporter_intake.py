"""Reporter rewards, Task 1 (Omar 30 Nov 2026): the app sends a random reporter ID with every
report (header X-Reporter-Id); the backend keeps only a keyed hash of it, long-term, and never
refuses a report because the ID is missing or bad."""

import asyncio
from datetime import timedelta

import pytest
from apiutil import run_db
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_fast_alert_followup import decide
from test_fast_alert_gate import report

from cheqworld import intake
from cheqworld.core.timeutil import utcnow
from cheqworld.db import tables as t
from cheqworld.main import create_app

RID = "3f6b2a10-9c1e-4b7a-8d2e-55aa01c0ffee"


def rows(s, table):
    async def go(conn):
        return [dict(r) for r in (await conn.execute(select(table))).mappings()]
    return asyncio.run(run_db(s, go))


def test_report_with_reporter_id_stores_only_hash(fa):
    rid = report(fa, "Landslide near the village, road blocked", reporter=RID)
    [who] = rows(fa, t.reporters)
    [link] = rows(fa, t.report_reporters)
    assert link["raw_item_id"] == rid and link["reporter_hash"] == who["reporter_hash"]
    assert who["reporter_hash"] != RID and RID not in str(who) + str(link)
    assert who["account_id"] is None
    # Different from the IP sender hash (another prefix), so the two cannot be joined.
    [sender] = rows(fa, t.report_senders)
    assert sender["sender_hash"] != who["reporter_hash"]


def test_same_reporter_two_reports_one_profile(fa):
    report(fa, "Landslide near the village, road blocked", reporter=RID)
    first = rows(fa, t.reporters)[0]
    report(fa, "Flash flood in the river near the school", lat=30.7, reporter=RID,
           ip="10.0.0.2")
    [who] = rows(fa, t.reporters)
    assert len(rows(fa, t.report_reporters)) == 2
    assert who["first_seen_at"] == first["first_seen_at"]
    assert who["last_seen_at"] > first["last_seen_at"]


@pytest.mark.parametrize("bad", ["short", "x" * 200, "bad id with spaces!!", ""])
def test_bad_reporter_id_is_ignored(fa, bad):
    report(fa, "Landslide near the village, road blocked", reporter=bad)   # still 202
    assert rows(fa, t.reporters) == [] and rows(fa, t.report_reporters) == []


def test_valid_reporter_id():
    assert intake.valid_reporter_id(RID) == RID
    assert intake.valid_reporter_id("  " + RID + " ") == RID
    assert intake.valid_reporter_id(None) is None
    assert intake.valid_reporter_id("a" * 15) is None
    assert intake.valid_reporter_id("a" * 16) == "a" * 16


def test_repeat_report_no_second_link(fa):
    data = {"report_type": "text", "text": "Landslide near the village, road blocked"}
    with TestClient(create_app(fa)) as client:
        for _ in range(2):
            res = client.post("/v1/reports", data=data,
                              headers={"X-Forwarded-For": "10.0.0.1", "X-Reporter-Id": RID})
            assert res.status_code in (200, 202), res.text
    assert len(rows(fa, t.report_reporters)) == 1


def test_sender_cleanup_keeps_reporter_links(fa):
    report(fa, "Landslide near the village, road blocked", reporter=RID)
    later = utcnow() + timedelta(days=31)
    asyncio.run(run_db(fa, lambda c: intake.cleanup(c, fa, later)))
    assert rows(fa, t.report_senders) == []                     # IP hash gone after 30 days
    assert len(rows(fa, t.report_reporters)) == 1 and len(rows(fa, t.reporters)) == 1


def test_not_true_reason_accepted(fa):
    rid = report(fa, "Forest fire near the village, smoke everywhere", reporter=RID)
    with TestClient(create_app(fa)) as client:
        decide(client, fa, rid, decision="reject", reject_reason="not_true")
    [ev] = rows(fa, t.events)
    assert ev["reject_reason"] == "not_true"


def test_cors_allows_reporter_header(fa):
    s = fa.model_copy(update={"cors_origins": "http://localhost:5173"})
    with TestClient(create_app(s)) as client:
        res = client.options("/v1/reports", headers={
            "Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-reporter-id"})
    assert res.status_code == 200
    assert "x-reporter-id" in res.headers["access-control-allow-headers"].lower()
