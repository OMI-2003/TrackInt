"""Fast-alert gate (approved by Omar 17 Nov 2026): which community reports trigger an early,
labelled UNVERIFIED alert. Reports go through the real API, worker and pipeline; the category
model is replaced by a fake whose scores the test chooses. Districts are the made-up squares
of test_boundaries ("Dehradun" lon 78-79, "Chamoli" lon 79-80, lat 30-31)."""

import asyncio

from apiutil import MOD, drain_worker, event_id_for
from apiutil import run_db as run
from conftest import AgreeingModel
from fastapi.testclient import TestClient
from sqlalchemy import select

from cheqworld.config_files import load_alert_rules
from cheqworld.db import create_engine
from cheqworld.db import tables as t
from cheqworld.fast_alerts import gate
from cheqworld.main import create_app
from cheqworld.review.service import get_event


def report(s, text, *, lat=30.5, lon=79.5, acc=20, timing="LIVE", ip="10.0.0.1",
           extra=None, reporter=None) -> str:
    data = {"report_type": "text", "text": text}
    headers = {"X-Forwarded-For": ip}
    if reporter is not None:                       # reporter rewards (30 Nov 2026)
        headers["X-Reporter-Id"] = reporter
    if lat is not None:
        data.update(lat=str(lat), lon=str(lon))
    if acc is not None:
        data["accuracy_m"] = str(acc)
    if timing:
        data["timing_hint"] = timing
    data.update(extra or {})
    with TestClient(create_app(s)) as client:
        res = client.post("/v1/reports", data=data, headers=headers)
        assert res.status_code == 202, res.text
        rid = res.json()["report_id"]
    drain_worker(s)
    return rid


def alerts(s) -> list[dict]:
    return asyncio.run(run(s, lambda c: _rows(c, select(t.fast_alerts))))


def links(s) -> list[dict]:
    return asyncio.run(run(s, lambda c: _rows(c, select(t.fast_alert_events))))


def fast_notifications(s) -> list[dict]:
    q = select(t.notifications).where(t.notifications.c.fast_alert_id.isnot(None))
    return asyncio.run(run(s, lambda c: _rows(c, q)))


async def _rows(conn, q):
    return [dict(r) for r in (await conn.execute(q)).mappings()]


def task_of(s, rid) -> dict:
    with TestClient(create_app(s)) as client:
        event = client.get(f"/v1/events/{event_id_for(s, rid)}", headers=MOD).json()["event"]
        tasks = client.get("/v1/review/tasks", headers=MOD).json()
    return next(x for x in tasks if x["id"] == event["review"]["task_id"])


def test_single_report_flood_with_gps_alerts(fa):
    rid = report(fa, "Flash flood in the river, water rising fast")
    [alert] = alerts(fa)
    assert (alert["status"], alert["hazard"], alert["trigger_rule"]) == (
        "active", "flood", "single_report")
    assert alert["radius_m"] == 5000 and alert["report_count"] == 1
    assert alert["district"] == "Chamoli"
    task = task_of(fa, rid)
    assert task["priority"] == "urgent" and "fast_alert_sent" in task["reasons"]
    [note] = fast_notifications(fa)
    assert note["kind"] == "fast_alert"
    assert note["message_title"].startswith("UNVERIFIED: Flood")
    assert "असत्यापित" in note["message_title"] and "112" in note["message_body"]
    assert note["status"] == "not_sent_channel_disabled"


def test_no_model_agreement_no_alert(fa, monkeypatch):
    monkeypatch.setattr("cheqworld.ingestion.pipeline.get_category_model",
                        lambda _s: AgreeingModel(score=0.4))
    report(fa, "Flash flood in the river")
    assert alerts(fa) == []


def test_model_off_no_single_report_alert(fa, monkeypatch):
    monkeypatch.setattr("cheqworld.ingestion.pipeline.get_category_model", lambda _s: None)
    report(fa, "Flash flood in the river")
    assert alerts(fa) == []


def test_unknown_gps_accuracy_blocks(fa):
    report(fa, "Flash flood in the river", acc=None)
    assert alerts(fa) == []


def test_poor_gps_accuracy_blocks(fa):
    report(fa, "Flash flood in the river", acc=2500)
    assert alerts(fa) == []


def test_place_name_only_no_alert(fa):
    report(fa, "Flash flood in the river near Chamoli", lat=None, acc=None)
    assert alerts(fa) == []


def test_outside_uttarakhand_no_alert(fa):
    report(fa, "Flash flood in the river", lat=28.5, lon=77.5)
    assert alerts(fa) == []


def test_not_live_no_alert(fa):
    report(fa, "Flash flood in the river", timing="POST")
    assert alerts(fa) == []


def test_spam_report_no_alert(fa):
    report(fa, "Flash flood! http://a.example http://b.example http://c.example "
               "http://d.example")
    assert alerts(fa) == []


def test_fire_needs_second_sender(fa):
    report(fa, "Big fire in the forest above the village", ip="10.0.0.1")
    assert alerts(fa) == []
    report(fa, "Fire spreading in the forest now", ip="10.0.0.1")     # same person again
    assert alerts(fa) == []
    report(fa, "Forest fire near the houses", lat=30.51, ip="10.0.0.2")
    [alert] = alerts(fa)
    assert (alert["trigger_rule"], alert["hazard"]) == ("two_reports", "fire")
    assert alert["radius_m"] == 10000 and alert["report_count"] == 2
    assert len(links(fa)) == 2


def test_second_flood_report_joins_group(fa):
    report(fa, "Flash flood in the river", ip="10.0.0.1")
    report(fa, "Flood water entering houses", lat=30.51, ip="10.0.0.2")
    [alert] = alerts(fa)
    assert alert["report_count"] == 2 and len(links(fa)) == 2
    assert len(fast_notifications(fa)) == 1          # no second push for the same event


def test_sender_daily_cap(fa):
    report(fa, "Flash flood in the river", lat=30.1, lon=79.1, ip="10.0.0.9")
    report(fa, "Landslide on the road", lat=30.9, lon=79.9, ip="10.0.0.9")  # far away
    assert len(alerts(fa)) == 1


def test_district_hourly_cap(fa):
    spots = [(30.1, 79.1), (30.1, 79.5), (30.5, 79.1), (30.9, 79.9)]   # > 5 km apart, Chamoli
    for n, (lat, lon) in enumerate(spots):
        report(fa, f"Landslide on road number {n}", lat=lat, lon=lon, ip=f"10.0.1.{n}")
    assert len(alerts(fa)) == 3


def test_reprocessing_is_idempotent(fa):
    rid = report(fa, "Flash flood in the river")
    rules = load_alert_rules(fa.config_dir)
    event_id = event_id_for(fa, rid)

    async def again(conn):
        event = await get_event(conn, event_id)
        return await gate.consider(conn, fa, rules, event)
    assert asyncio.run(run(fa, again)) is None
    assert len(alerts(fa)) == 1 and len(links(fa)) == 1


def test_disabled_changes_nothing(fa):
    off = fa.model_copy(update={"fast_alerts_enabled": False})
    rid = report(off, "Flash flood in the river")
    assert alerts(off) == []
    assert task_of(off, rid)["priority"] == "high"


def test_real_report_without_sender_is_not_a_witness(fa):
    """A real (not MOCK) report with no stored sender cannot be told apart from the first
    reporter, so it never counts as an independent second person (review 17 Nov)."""
    from datetime import UTC, datetime

    from cheqworld.config_files import load_taxonomy
    from cheqworld.core.enums import EventTiming, ReportType, SourceType
    from cheqworld.ingestion.pipeline import PipelineContext, ingest
    from cheqworld.schemas.common import GeoPoint, SourceRef, Timestamps
    from cheqworld.schemas.records import RawItem

    report(fa, "Big fire in the forest above the village", ip="10.0.0.1")

    async def go():
        engine = create_engine(fa)
        try:
            ctx = PipelineContext(engine=engine, settings=fa,
                                  taxonomy=load_taxonomy(fa.config_dir))
            src = SourceRef(id="community", name="c", type=SourceType.USER_REPORT)
            await ingest(ctx, RawItem(
                source=src, report_type=ReportType.TEXT,
                original_text="Forest fire near the houses",
                submitted_location=GeoPoint.from_latlon(30.51, 79.5), location_accuracy_m=20,
                reporter_timing_hint=EventTiming.LIVE,
                timestamps=Timestamps(received_at=datetime.now(UTC)), content_hash="nosender"))
        finally:
            await engine.dispose()
    asyncio.run(go())
    assert alerts(fa) == []


def test_district_lock_is_exclusive(fa):
    """Two workers cannot both pass the per-district brake at the same moment."""
    from sqlalchemy import text as sql

    from cheqworld.fast_alerts.gate import district_lock

    async def go():
        engine = create_engine(fa)
        try:
            async with engine.begin() as a:
                await district_lock(a, "Chamoli")
                async with engine.begin() as b:
                    other = (await b.execute(sql(
                        "SELECT pg_try_advisory_xact_lock(hashtext('fast_alert:Chamoli'))"))
                             ).scalar_one()
                    free = (await b.execute(sql(
                        "SELECT pg_try_advisory_xact_lock(hashtext('fast_alert:Dehradun'))"))
                            ).scalar_one()
            return other, free
        finally:
            await engine.dispose()
    assert asyncio.run(go()) == (False, True)


def test_join_is_rechecked_after_the_lock(fa, monkeypatch):
    """Two reports of one event processed at the same moment: the second must join the first's
    alert (seen only after the lock), not create a second alert and push."""
    real = gate._active_alert_of
    calls = {"n": 0}

    async def first_look_misses(conn, ids):
        calls["n"] += 1
        return None if calls["n"] == 1 else await real(conn, ids)

    report(fa, "Flash flood in the river", ip="10.0.0.1")
    monkeypatch.setattr(gate, "_active_alert_of", first_look_misses)
    report(fa, "Flood water entering houses", lat=30.51, ip="10.0.0.2")
    [alert] = alerts(fa)
    assert alert["report_count"] == 2
