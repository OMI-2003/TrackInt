"""Part E Task 0 (Omar 23 Nov 2026): news (GDELT) and satellite (NASA FIRMS) review items have
their own "Background" view and are closed automatically after 48 h (kept, reopenable), so the
moderator's queue is not buried (on 20 Nov: 110 of 112 waiting items were news/satellite)."""

import asyncio
from datetime import UTC, datetime

import pytest
from apiutil import MOD
from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_fast_alert_gate import report

from cheqworld.config_files import load_alert_rules, load_taxonomy
from cheqworld.core.enums import ReportType, SourceType
from cheqworld.core.timeutil import utcnow
from cheqworld.db import create_engine
from cheqworld.fast_alerts.queue_tools import tidy_background
from cheqworld.ingestion.pipeline import PipelineContext, ingest
from cheqworld.main import create_app
from cheqworld.schemas.common import SourceRef, Timestamps
from cheqworld.schemas.records import RawItem


def add_news(s, key="n1", text_="Flood warning issued for Chamoli villages"):
    async def go():
        engine = create_engine(s)
        try:
            ctx = PipelineContext(engine=engine, settings=s, taxonomy=load_taxonomy(s.config_dir))
            now = datetime.now(UTC)
            await ingest(ctx, RawItem(
                source=SourceRef(id="gdelt", name="GDELT", type=SourceType.PUBLISHER),
                report_type=ReportType.FEED_ITEM, external_id=key, original_text=text_,
                timestamps=Timestamps(received_at=now, retrieved_at=now), content_hash=key))
        finally:
            await engine.dispose()
    asyncio.run(go())


def sql(s, stmt):
    async def go(conn):
        await conn.execute(text(stmt))
    asyncio.run(run(s, go))


def tasks(s, **params):
    with TestClient(create_app(s)) as client:
        res = client.get("/v1/review/tasks", params=params, headers=MOD)
        return res


def tidy(s):
    rules = load_alert_rules(s.config_dir)
    return asyncio.run(run(s, lambda c: tidy_background(c, s, rules, utcnow())))


def test_background_filter(fa):
    add_news(fa)
    report(fa, "Landslide near the village, road blocked")
    only = tasks(fa, background="only").json()
    rest = tasks(fa, background="exclude").json()
    assert len(only) == 1 and len(rest) == 1 and only[0]["id"] != rest[0]["id"]
    assert len(tasks(fa).json()) == 2
    assert tasks(fa, background="bad").status_code == 422


def test_background_tasks_tidied_after_48h(fa):
    add_news(fa, "old")
    add_news(fa, "new", "Heavy rain alert for Dehradun district")
    report(fa, "Landslide near the village, road blocked")
    sql(fa, "UPDATE review_tasks SET created_at = now() - interval '49 hours'")
    sql(fa, "UPDATE review_tasks t SET created_at = now() - interval '47 hours' FROM events e "
            "JOIN raw_items r ON r.id = e.raw_item_id WHERE e.id = t.event_id "
            "AND r.external_id = 'new'")
    assert tidy(fa) == 1
    done = tasks(fa, status="done", decided_by="system").json()
    assert len(done) == 1 and done[0]["decision"] == "acknowledge"
    assert done[0]["decision_notes"] == "auto-closed: background item older than 48 h"
    assert len(tasks(fa, background="only").json()) == 1        # the 47 h one is still waiting
    assert len(tasks(fa, background="exclude").json()) == 1     # community report kept
    with TestClient(create_app(fa)) as client:
        assert client.post(f"/v1/review/tasks/{done[0]['id']}/reopen",
                           headers=MOD).status_code == 200


def test_background_settings():
    from cheqworld.config import Settings
    rules = load_alert_rules(Settings(_env_file=None).config_dir)
    q = rules.review_queue
    assert (q["background_sources"], q["background_close_after_hours"]) == (
        ["gdelt", "nasa_firms"], 48)
    # one-tap close (Omar 26 Nov 2026); since API suggestions (2 Dec 2026) only items older
    # than 24 h, which are already off the public map (review I3)
    assert q["bulk_close_hours"] == [24, 48]


@pytest.mark.parametrize(("size", "rotated"), [(6_000_000, True), (1000, False)])
def test_demo_start_caps_big_logs(tmp_path, size, rotated):
    from cheqworld.demo import _prepare_log
    log = tmp_path / "worker.log"
    log.write_bytes(b"x" * size)
    _prepare_log(log, max_bytes=5_000_000)
    old = tmp_path / "worker.log.1"
    assert old.exists() is rotated
    assert (not log.exists() or log.stat().st_size < 5_000_000) if rotated else \
        log.stat().st_size == size
