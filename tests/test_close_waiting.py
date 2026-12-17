"""Omar 15 Dec 2026: any moderator item still waiting after 48 h is closed by the system
(decision "acknowledge", kept, reopenable, never verified, no points). Kept waiting: items whose
own end time is still ahead (a valid IMD warning stays on the map), held reports (a person always
looks at them) and reports of a pushed UNVERIFIED group. Design:
docs/superpowers/specs/2026-12-15-close-waiting-48h-design.md."""

import asyncio
from datetime import UTC, datetime, timedelta

from apiutil import MOD
from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_fast_alert_gate import report

from cheqworld.config_files import load_alert_rules, load_taxonomy
from cheqworld.core.enums import ReportType, SourceType
from cheqworld.core.timeutil import utcnow
from cheqworld.db import create_engine
from cheqworld.fast_alerts.queue_tools import close_waiting
from cheqworld.ingestion.pipeline import PipelineContext, ingest
from cheqworld.main import create_app
from cheqworld.schemas.common import SourceRef, Timestamps
from cheqworld.schemas.records import RawItem

NOTE = "auto-closed: waiting longer than 48 h"


# A feed that is NOT a verified source: since 16 Dec 2026 IMD / SACHET / USGS / EMSC items get no
# review task at all (verified at once), so they can never wait.
def add_feed(s, key, text_, *, source="test_feed", kind=SourceType.RECOGNIZED_ORG,
             expires_at=None):
    async def go():
        engine = create_engine(s)
        try:
            ctx = PipelineContext(engine=engine, settings=s, taxonomy=load_taxonomy(s.config_dir))
            now = datetime.now(UTC)
            await ingest(ctx, RawItem(
                source=SourceRef(id=source, name=source, type=kind),
                report_type=ReportType.FEED_ITEM, external_id=key, original_text=text_,
                timestamps=Timestamps(received_at=now, retrieved_at=now, expires_at=expires_at),
                content_hash=key))
        finally:
            await engine.dispose()
    asyncio.run(go())


def sql(s, stmt, **params):
    async def go(conn):
        res = await conn.execute(text(stmt), params)
        return res.all() if res.returns_rows else None
    return asyncio.run(run(s, go))


def age(s, hours, *, external_id=None, raw_id=None):
    """Make the review task of one item `hours` old."""
    where = "r.external_id = :k" if external_id else "r.id = :k"
    sql(s, "UPDATE review_tasks t SET created_at = now() - make_interval(hours => :h) "
           "FROM events e JOIN raw_items r ON r.id = e.raw_item_id "
           f"WHERE e.id = t.event_id AND {where}", h=hours, k=external_id or raw_id)


def status(s, *, external_id=None, raw_id=None):
    where = "r.external_id = :k" if external_id else "r.id = :k"
    rows = sql(s, "SELECT t.status, t.decision, t.decided_by, t.decision_notes, t.id "
                  "FROM review_tasks t JOIN events e ON e.id = t.event_id "
                  f"JOIN raw_items r ON r.id = e.raw_item_id WHERE {where}",
               k=external_id or raw_id)
    assert len(rows) == 1
    return rows[0]


def close(s, now=None):
    rules = load_alert_rules(s.config_dir)
    return asyncio.run(run(s, lambda c: close_waiting(c, s, rules, now or utcnow())))


def test_setting_is_48_hours():
    from cheqworld.config import Settings
    rules = load_alert_rules(Settings(_env_file=None).config_dir)
    assert rules.review_queue["close_waiting_after_hours"] == 48


def test_item_waiting_over_48h_is_closed_and_can_be_reopened(fa):
    add_feed(fa, "old", "Earthquake of magnitude 4.1 near Uttarkashi")
    add_feed(fa, "new", "Earthquake of magnitude 3.9 near Chamoli")
    age(fa, 49, external_id="old")
    age(fa, 47, external_id="new")
    assert close(fa) == 1
    done = status(fa, external_id="old")
    assert (done.status, done.decision, done.decided_by, done.decision_notes) == (
        "done", "acknowledge", "system", NOTE)
    assert status(fa, external_id="new").status == "pending"
    audit = sql(fa, "SELECT count(*) FROM audit_log WHERE action = 'review.auto_closed' "
                    "AND target_id = :t", t=done.id)
    assert audit[0][0] == 1
    with TestClient(create_app(fa)) as client:
        assert client.post(f"/v1/review/tasks/{done.id}/reopen", headers=MOD).status_code == 200
    assert status(fa, external_id="old").status == "pending"
    # Review I1: a reopened item gets another 48 h before the system may close it again.
    assert close(fa) == 0
    assert status(fa, external_id="old").status == "pending"
    close(fa, now=utcnow() + timedelta(hours=49))      # 48 h after the reopen: closed again
    assert status(fa, external_id="old").decision == "acknowledge"


def test_warning_still_in_force_waits_until_its_end_time(fa):
    ends = datetime.now(UTC) + timedelta(hours=20)
    add_feed(fa, "imd", "Yellow warning: Cold Wave - Uttarkashi", expires_at=ends)
    age(fa, 49, external_id="imd")
    assert close(fa) == 0
    assert status(fa, external_id="imd").status == "pending"
    assert close(fa, now=ends + timedelta(minutes=1)) == 1
    assert status(fa, external_id="imd").decision == "acknowledge"


def test_held_report_keeps_waiting(fa):
    rid = report(fa, "Landslide near the village, road blocked")
    sql(fa, "UPDATE fast_alerts SET pushed = false")   # only the held rule may keep it
    sql(fa, "UPDATE review_tasks SET reasons = array_append(reasons, 'held_abuse')")
    age(fa, 49, raw_id=rid)
    assert close(fa) == 0
    assert status(fa, raw_id=rid).status == "pending"


def test_community_report_closed_ends_its_group_without_points(fa):
    rid = report(fa, "Landslide near the village, road blocked", reporter="reporter-close-0001")
    sql(fa, "UPDATE fast_alerts SET pushed = false")
    sql(fa, "UPDATE review_tasks SET reasons = array_append(reasons, 'flag_chain_message')")
    age(fa, 49, raw_id=rid)
    assert close(fa) == 1
    assert status(fa, raw_id=rid).decision == "acknowledge"
    assert [r[0] for r in sql(fa, "SELECT status FROM fast_alerts")] == ["cancelled"]
    event_id = sql(fa, "SELECT id FROM events WHERE raw_item_id = :r", r=rid)[0][0]
    with TestClient(create_app(fa)) as client:
        profile = client.get(f"/v1/events/{event_id}/reporter", headers=MOD).json()
    assert profile["points"] == 0


def test_reports_of_one_group_close_together_when_the_newest_is_48h_old(fa):
    """Omar 15 Dec 2026: an item with duplicates is never closed alone - the set closes together
    once its newest item is 48 h old, so the public "N people reported" count never drops."""
    ug = fa.model_copy(update={"unverified_display_enabled": True, "fast_alerts_enabled": False})
    old = report(ug, "Landslide near the village, road blocked", ip="10.0.0.1")
    new = report(ug, "Landslide here, boulders on the road", lat=30.502, ip="10.0.0.2")
    groups = sql(ug, "SELECT fast_alert_id, count(*) FROM fast_alert_events GROUP BY 1")
    assert [g[1] for g in groups] == [2]                    # both in one UNVERIFIED alert
    assert sql(ug, "SELECT pushed FROM fast_alerts") == [(False,)]
    # Only the shared alert may tie them here (the link rule has its own test below).
    sql(ug, "UPDATE events SET extra = extra - 'possible_same_events'")
    age(ug, 49, raw_id=old)
    age(ug, 10, raw_id=new)
    assert close(ug) == 0
    assert status(ug, raw_id=old).status == "pending"
    age(ug, 49, raw_id=new)
    assert close(ug) == 2
    assert status(ug, raw_id=old).decision == status(ug, raw_id=new).decision == "acknowledge"


def test_unrelated_recent_report_does_not_stop_other_closes(fa):
    """Review C1 (15 Dec 2026): a fresh report in its OWN alert is no duplicate of anything else -
    an old, unrelated item must still close."""
    ug = fa.model_copy(update={"unverified_display_enabled": True, "fast_alerts_enabled": False})
    add_feed(ug, "quake", "Earthquake of magnitude 4.1 near Uttarkashi")
    fresh = report(ug, "Landslide near the village, road blocked")
    assert len(sql(ug, "SELECT 1 FROM fast_alert_events")) == 1     # the report's own alert
    age(ug, 49, external_id="quake")
    age(ug, 1, raw_id=fresh)
    assert close(ug) == 1
    assert status(ug, external_id="quake").decision == "acknowledge"
    assert status(ug, raw_id=fresh).status == "pending"


def test_linked_same_event_items_close_together(fa):
    """The same quake from two sources (possible_same_events link, either direction)."""
    add_feed(fa, "emsc", "Earthquake of magnitude 4.1 near Uttarkashi")
    add_feed(fa, "usgs", "Earthquake of magnitude 4.0 near Uttarkashi", source="test_feed_2")
    sql(fa, "UPDATE events e SET extra = e.extra || jsonb_build_object('possible_same_events', "
            "jsonb_build_array(jsonb_build_object('event_id', o.id))) FROM raw_items r, events o "
            "JOIN raw_items ro ON ro.id = o.raw_item_id "
            "WHERE r.id = e.raw_item_id AND r.external_id = 'usgs' AND ro.external_id = 'emsc'")
    age(fa, 49, external_id="emsc")
    age(fa, 10, external_id="usgs")
    assert close(fa) == 0                                  # older one: its newer twin waits
    age(fa, 10, external_id="emsc")
    age(fa, 49, external_id="usgs")
    assert close(fa) == 0                                  # link read the other way too
    age(fa, 49, external_id="emsc")
    assert close(fa) == 2


def test_report_of_a_pushed_group_keeps_waiting(fa):
    rid = report(fa, "Landslide near the village, road blocked")
    sql(fa, "UPDATE fast_alerts SET pushed = true")
    age(fa, 49, raw_id=rid)
    assert close(fa) == 0
    assert status(fa, raw_id=rid).status == "pending"
