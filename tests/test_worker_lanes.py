"""Part E Task 0 (Omar approved 23 Nov 2026, from the optimization analysis): a citizen report
never waits behind a slow feed poll (two lanes), every feed poll has a time limit, the AI model
is loaded when the worker starts, and a database outage does not flood the log."""

import asyncio
import logging
import time

import pytest
from dbutil import truncate_all

from cheqworld.config import Settings
from cheqworld.db import create_engine
from cheqworld.ingestion.pipeline import PipelineContext
from cheqworld.jobs import queue, worker
from cheqworld.jobs.worker import run_forever

pytestmark = pytest.mark.anyio

POLL, REPORT = "poll_source", "process_report"


@pytest.fixture
async def ctx(pg_url, taxonomy):
    await truncate_all(pg_url)
    settings = Settings(_env_file=None, database_url=pg_url, worker_poll_seconds=0.05,
                        scheduler_enabled=False, category_model_enabled=False)
    engine = create_engine(settings)
    yield PipelineContext(engine=engine, settings=settings, taxonomy=taxonomy)
    await engine.dispose()


async def add(ctx, kind, **kw):
    async with ctx.engine.begin() as conn:
        return await queue.enqueue(conn, kind, **kw)


async def status_of(ctx, job_id):
    from sqlalchemy import select

    from cheqworld.db import tables as t
    async with ctx.engine.connect() as conn:
        return (await conn.execute(select(t.work_queue.c.status, t.work_queue.c.last_error)
                                   .where(t.work_queue.c.id == job_id))).first()


async def test_claim_next_kind_filters(ctx):
    await add(ctx, POLL, payload={"source_id": "usgs"})
    await add(ctx, REPORT)
    async with ctx.engine.begin() as conn:
        polls = await queue.claim_next(conn, "w", kinds=frozenset({POLL}))
        none_left = await queue.claim_next(conn, "w", kinds=frozenset({POLL}))
        other = await queue.claim_next(conn, "w", exclude=frozenset({POLL}))
    assert polls["kind"] == POLL and none_left is None and other["kind"] == REPORT


async def test_report_does_not_wait_behind_a_slow_poll(ctx):
    stop, finished = asyncio.Event(), {}

    async def slow_poll(_ctx, job):
        await asyncio.sleep(2)
        finished["poll"] = time.monotonic()
        if "report" in finished:
            stop.set()

    async def report(_ctx, job):
        finished["report"] = time.monotonic()
        if "poll" in finished:
            stop.set()

    await add(ctx, POLL, payload={"source_id": "gdelt"})
    await asyncio.sleep(0.05)
    await add(ctx, REPORT)
    await asyncio.wait_for(run_forever(ctx, handlers={POLL: slow_poll, REPORT: report},
                                       stop=stop), timeout=15)
    assert finished["report"] < finished["poll"]


async def test_poll_time_limit(ctx):
    ctx.settings = ctx.settings.model_copy(update={"poll_time_limit_s": 0.3})
    stop, done = asyncio.Event(), []

    async def hanging_poll(_ctx, job):
        await asyncio.sleep(5)

    async def report(_ctx, job):
        done.append(job["id"])

    poll_id = await add(ctx, POLL, payload={"source_id": "gdelt"})

    async def stop_when_failed():
        while True:
            row = await status_of(ctx, poll_id)
            if row.status == "failed" and done:
                stop.set()
                return
            await asyncio.sleep(0.1)

    await add(ctx, REPORT)
    await asyncio.wait_for(asyncio.gather(
        run_forever(ctx, handlers={POLL: hanging_poll, REPORT: report}, stop=stop),
        stop_when_failed()), timeout=15)
    row = await status_of(ctx, poll_id)
    assert row.status == "failed" and "took longer than" in row.last_error and done


async def test_model_preloaded_at_start(ctx, monkeypatch):
    calls = []
    monkeypatch.setattr("cheqworld.jobs.worker.get_category_model",
                        lambda s: calls.append(1) or object())
    ctx.settings = ctx.settings.model_copy(update={"category_model_enabled": True})
    stop = asyncio.Event()
    asyncio.get_running_loop().call_later(0.5, stop.set)
    await asyncio.wait_for(run_forever(ctx, handlers={}, stop=stop), timeout=10)
    assert calls == [1]


async def test_model_preload_off_or_failing_never_stops_the_worker(ctx, monkeypatch):
    calls = []
    monkeypatch.setattr("cheqworld.jobs.worker.get_category_model",
                        lambda s: calls.append(1))
    stop = asyncio.Event()
    asyncio.get_running_loop().call_later(0.3, stop.set)
    await asyncio.wait_for(run_forever(ctx, handlers={}, stop=stop), timeout=10)
    assert calls == []                                     # switched off: not loaded

    def broken(_s):
        raise RuntimeError("model files missing")
    monkeypatch.setattr("cheqworld.jobs.worker.get_category_model", broken)
    ctx.settings = ctx.settings.model_copy(update={"category_model_enabled": True})
    stop = asyncio.Event()
    asyncio.get_running_loop().call_later(0.3, stop.set)
    await asyncio.wait_for(run_forever(ctx, handlers={}, stop=stop), timeout=10)


async def test_database_down_backs_off_and_logs_once(ctx, monkeypatch, caplog):
    ctx.settings = ctx.settings.model_copy(update={"worker_poll_seconds": 2,
                                                   "worker_max_backoff_s": 60})
    stop, waits, failures = asyncio.Event(), [], {"n": 0}

    async def flaky(_ctx, _wid, _handlers=None, **_kw):
        if failures["n"] < 10:
            failures["n"] += 1
            raise OSError("Connect call failed ('127.0.0.1', 5432)")
        stop.set()
        return None

    async def pause(_stop, seconds):
        waits.append(seconds)

    monkeypatch.setattr(worker, "run_once", flaky)
    monkeypatch.setattr(worker, "_pause", pause)
    with caplog.at_level(logging.INFO, logger="cheqworld.jobs.worker"):
        await asyncio.wait_for(run_forever(ctx, handlers={}, stop=stop), timeout=10)
    work = [w for w in waits if w > 0.06]
    assert work[:4] == [4, 8, 16, 32] and max(work) == 60
    tracebacks = [r for r in caplog.records if r.exc_info]
    assert len(tracebacks) == 1
    assert any("recovered" in r.getMessage() for r in caplog.records)


# ---- Final review fixes (23 Nov 2026) ----

async def test_timeout_inside_a_report_job_is_retried_not_called_a_poll(ctx):
    """Review I2: only a feed poll can hit the poll time limit; any other TimeoutError is an
    ordinary error and the job is tried again."""
    stop = asyncio.Event()

    async def report(_ctx, job):
        stop.set()
        raise TimeoutError("socket read timed out")

    job_id = await add(ctx, REPORT)
    await asyncio.wait_for(run_forever(ctx, handlers={REPORT: report}, stop=stop), timeout=10)
    row = await status_of(ctx, job_id)
    assert row.status == "queued" and "Poll took longer" not in (row.last_error or "")


async def test_poll_stopped_by_time_limit_is_recorded_for_the_scheduler(ctx, monkeypatch):
    """Review I3: a poll stopped by the time limit records an error on the source, so the
    scheduler waits for the regular interval instead of polling again within a minute."""
    from sqlalchemy import select

    from cheqworld.config_files import load_sources
    from cheqworld.db import repo
    from cheqworld.db import tables as t
    from cheqworld.jobs import runner
    from cheqworld.jobs.scheduler import _is_due

    class Slow:
        uses_fetch_state = False

        async def fetch_live(self, client, settings, now):
            await asyncio.sleep(5)
            return []

    from cheqworld.core.enums import ConnectorState
    monkeypatch.setitem(runner.CONNECTORS, "usgs_earthquakes", Slow())
    monkeypatch.setattr(runner, "connector_state", lambda *a: ConnectorState.LIVE_VERIFIED)
    registry = load_sources(ctx.settings.config_dir)
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(runner.run_connector(ctx, registry, "usgs_earthquakes", mock=False,
                                                    triggered_by="test"), timeout=0.3)
    async with ctx.engine.connect() as conn:
        runtime = await repo.source_runtime(conn, "usgs_earthquakes")
        job = (await conn.execute(select(t.jobs.c.status, t.jobs.c.error)
                                  .where(t.jobs.c.name == "connector:usgs_earthquakes"))).first()
    assert runtime["last_error_at"] is not None and "time limit" in runtime["last_error"]
    assert job.status == "failed" and "time limit" in job.error
    assert _is_due(registry["usgs_earthquakes"], runtime) is False


async def test_database_down_housekeeping_does_not_flood_the_log(ctx, monkeypatch, caplog):
    """Review I4: scheduling and releasing jobs fail too while the database is down; the whole
    outage still writes one traceback."""
    ctx.settings = ctx.settings.model_copy(update={"scheduler_enabled": True,
                                                   "scheduler_tick_seconds": 0})
    stop, failures = asyncio.Event(), {"n": 0}

    async def down(*_a, **_kw):          # the database is down for everything until it is back
        if failures["n"] < 8:
            raise OSError("Connect call failed ('127.0.0.1', 5432)")
        return 0

    async def flaky(_ctx, _wid, _handlers=None, **_kw):
        if failures["n"] < 8:
            failures["n"] += 1
            raise OSError("Connect call failed ('127.0.0.1', 5432)")
        stop.set()
        return None

    async def pause(_stop, seconds):
        await asyncio.sleep(0)

    monkeypatch.setattr(worker, "run_once", flaky)
    monkeypatch.setattr(worker, "_schedule_polls", down)
    monkeypatch.setattr(worker.queue, "release_stale", down)
    monkeypatch.setattr(worker, "_pause", pause)
    with caplog.at_level(logging.INFO, logger="cheqworld.jobs.worker"):
        await asyncio.wait_for(run_forever(ctx, handlers={}, stop=stop), timeout=10)
    assert len([r for r in caplog.records if r.exc_info]) == 1


async def test_housekeeping_ends_quiet_confirmed_alerts(ctx, monkeypatch):
    """Confirmed alerts end (Omar 1 Dec 2026): the hourly housekeeping runs the 24 h end."""
    stop, calls = asyncio.Event(), []

    async def ended(conn, settings, rules, now):
        calls.append(rules.confirmed_alerts["end_after_hours_without_activity"])
        return []

    async def idle(_ctx, _wid, _handlers=None, **_kw):
        stop.set()
        return None

    async def pause(_stop, seconds):
        await asyncio.sleep(0)

    monkeypatch.setattr("cheqworld.review.service.end_quiet_incidents", ended)
    monkeypatch.setattr(worker, "run_once", idle)
    monkeypatch.setattr(worker, "_pause", pause)
    await asyncio.wait_for(run_forever(ctx, handlers={}, stop=stop), timeout=10)
    assert calls == [24]


async def test_housekeeping_closes_items_waiting_over_48h(ctx, monkeypatch):
    """Omar 15 Dec 2026: the housekeeping closes any item still waiting after 48 h."""
    stop, calls = asyncio.Event(), []

    async def closer(conn, settings, rules, now):
        calls.append(rules.review_queue["close_waiting_after_hours"])
        return 0

    async def idle(_ctx, _wid, _handlers=None, **_kw):
        stop.set()
        return None

    async def pause(_stop, seconds):
        await asyncio.sleep(0)

    monkeypatch.setattr("cheqworld.fast_alerts.queue_tools.close_waiting", closer)
    monkeypatch.setattr(worker, "run_once", idle)
    monkeypatch.setattr(worker, "_pause", pause)
    await asyncio.wait_for(run_forever(ctx, handlers={}, stop=stop), timeout=10)
    assert calls == [48]


async def test_housekeeping_deletes_old_finished_jobs(ctx, monkeypatch, caplog):
    """Housekeeping (2 Dec 2026): the hourly run deletes finished jobs older than
    WORK_QUEUE_KEEP_DAYS (14) and logs how many."""
    from sqlalchemy import func, select, update

    from cheqworld.db import tables as t

    w = t.work_queue
    async with ctx.engine.begin() as conn:
        old = await queue.enqueue(conn, "poll_source", payload={"source_id": "x"})
        fresh = await queue.enqueue(conn, "poll_source", payload={"source_id": "y"})
        await conn.execute(update(w).where(w.c.id == old).values(
            status="succeeded", finished_at=func.now() - func.make_interval(0, 0, 0, 15)))
        await conn.execute(update(w).where(w.c.id == fresh).values(
            status="succeeded", finished_at=func.now()))
    stop = asyncio.Event()

    async def idle(_ctx, _wid, _handlers=None, **_kw):
        stop.set()
        return None

    async def pause(_stop, seconds):
        await asyncio.sleep(0)

    monkeypatch.setattr(worker, "run_once", idle)
    monkeypatch.setattr(worker, "_pause", pause)
    with caplog.at_level(logging.INFO, logger="cheqworld.jobs.worker"):
        await asyncio.wait_for(run_forever(ctx, handlers={}, stop=stop), timeout=10)
    async with ctx.engine.connect() as conn:
        left = set((await conn.execute(select(w.c.id))).scalars())
    assert old not in left and fresh in left
    assert any("Removed 1 finished job(s) older than 14 days" in r.getMessage()
               for r in caplog.records)


async def test_a_failing_job_cleanup_does_not_undo_the_other_housekeeping(ctx, monkeypatch,
                                                                          caplog):
    """Review 2 Dec 2026: the job cleanup has its own transaction, so an error there never rolls
    back the moderator-visible hourly steps (here: removing an ended sender block)."""
    from datetime import timedelta

    from sqlalchemy import func, insert, select

    from cheqworld.db import tables as t

    b = t.blocked_senders
    async with ctx.engine.begin() as conn:
        await conn.execute(insert(b).values(sender_hash="ended", blocked_by="omar",
                                            blocked_until=func.now() - timedelta(days=1)))
    stop = asyncio.Event()

    async def broken(conn, keep_days):
        raise RuntimeError("cleanup broke")

    async def idle(_ctx, _wid, _handlers=None, **_kw):
        stop.set()
        return None

    async def pause(_stop, seconds):
        await asyncio.sleep(0)

    monkeypatch.setattr(worker.queue, "cleanup_finished", broken)
    monkeypatch.setattr(worker, "run_once", idle)
    monkeypatch.setattr(worker, "_pause", pause)
    with caplog.at_level(logging.INFO, logger="cheqworld.jobs.worker"):
        await asyncio.wait_for(run_forever(ctx, handlers={}, stop=stop), timeout=10)
    async with ctx.engine.connect() as conn:
        assert (await conn.execute(select(func.count()).select_from(b))).scalar_one() == 0
    assert any("Cleaning old work queue jobs failed" in r.getMessage() for r in caplog.records)
