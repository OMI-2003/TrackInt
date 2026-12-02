"""Work queue operations and the worker loop, against a throwaway PostgreSQL database."""

import asyncio
from datetime import timedelta

import pytest
from dbutil import truncate_all
from sqlalchemy import func, select, update

from cheqworld.config import Settings
from cheqworld.core.enums import ReportType, SourceType
from cheqworld.core.hashing import content_hash
from cheqworld.core.timeutil import utcnow
from cheqworld.db import create_engine, repo
from cheqworld.db import tables as t
from cheqworld.ingestion.pipeline import PipelineContext
from cheqworld.jobs import queue
from cheqworld.jobs.worker import PermanentJobError, run_forever, run_once
from cheqworld.schemas.common import SourceRef, Timestamps
from cheqworld.schemas.records import RawItem

pytestmark = pytest.mark.anyio

q = t.work_queue
COMMUNITY = SourceRef(id="community", name="Community report", type=SourceType.USER_REPORT)


@pytest.fixture
async def ctx(pg_url, taxonomy):
    await truncate_all(pg_url)
    settings = Settings(_env_file=None, database_url=pg_url, worker_poll_seconds=0.05)
    engine = create_engine(settings)
    yield PipelineContext(engine=engine, settings=settings, taxonomy=taxonomy)
    await engine.dispose()


async def add(ctx, kind="test", **kw) -> str:
    async with ctx.engine.begin() as conn:
        return await queue.enqueue(conn, kind, **kw)


async def claim(ctx, worker="w1"):
    async with ctx.engine.begin() as conn:
        return await queue.claim_next(conn, worker)


async def row(ctx, job_id):
    async with ctx.engine.connect() as conn:
        return (await conn.execute(select(q).where(q.c.id == job_id))).mappings().one()


async def seconds_until_run(ctx, job_id) -> float:
    async with ctx.engine.connect() as conn:
        return (await conn.execute(select(func.extract("epoch", q.c.run_after - func.now()))
                                   .where(q.c.id == job_id))).scalar_one()


async def test_enqueue_twice_for_one_report_adds_one_job(ctx):
    raw = RawItem(source=COMMUNITY, report_type=ReportType.TEXT, original_text="x",
                  timestamps=Timestamps(received_at=utcnow()),
                  content_hash=content_hash("x", [], None))
    async with ctx.engine.begin() as conn:
        await repo.insert_raw_item(conn, raw)
    first = await add(ctx, "process_report", raw_item_id=raw.id)
    second = await add(ctx, "process_report", raw_item_id=raw.id)
    assert first is not None and second is None


async def test_claims_oldest_ready_job_and_skips_future_ones(ctx):
    later = await add(ctx, delay=timedelta(hours=1))
    first = await add(ctx)
    second = await add(ctx)
    job = await claim(ctx)
    assert job["id"] == first and job["status"] == "running" and job["attempts"] == 1
    assert job["locked_by"] == "w1" and job["locked_at"] is not None
    assert (await claim(ctx))["id"] == second
    assert await claim(ctx) is None  # only the future job is left
    assert (await row(ctx, later))["status"] == "queued"


async def test_two_workers_never_get_the_same_job(ctx):
    only = await add(ctx)
    async with ctx.engine.begin() as c1, ctx.engine.begin() as c2:
        a = await queue.claim_next(c1, "w1")  # c1 still holds its lock
        b = await queue.claim_next(c2, "w2")
    assert a["id"] == only and b is None

    ids = [await add(ctx) for _ in range(8)]

    async def racer(name):
        async with ctx.engine.begin() as conn:
            return await queue.claim_next(conn, name)

    claimed = await asyncio.gather(*(racer(f"w{i}") for i in range(8)))
    assert sorted(j["id"] for j in claimed) == sorted(ids)


async def test_complete_marks_succeeded(ctx):
    await add(ctx)
    job = await claim(ctx)
    async with ctx.engine.begin() as conn:
        assert await queue.complete(conn, job) is True
    done = await row(ctx, job["id"])
    assert done["status"] == "succeeded" and done["finished_at"] is not None


async def test_retry_waits_longer_each_time(ctx):
    job_id = await add(ctx)
    waits = []
    for attempt in (1, 2):
        job = await claim(ctx)
        assert job["attempts"] == attempt
        async with ctx.engine.begin() as conn:
            assert await queue.fail(conn, job, "network down") == "queued"
        waits.append(await seconds_until_run(ctx, job_id))
        async with ctx.engine.begin() as conn:  # make it ready again for the next round
            await conn.execute(update(q).where(q.c.id == job_id).values(run_after=func.now()))
    assert 25 < waits[0] <= 30 and 55 < waits[1] <= 60
    failed = await row(ctx, job_id)
    assert failed["last_error"] == "network down" and failed["locked_by"] is None


async def test_job_is_dead_after_max_attempts(ctx):
    job_id = await add(ctx, max_attempts=2)
    for expected in ("queued", "dead"):
        job = await claim(ctx)
        async with ctx.engine.begin() as conn:
            assert await queue.fail(conn, job, "still failing") == expected
            await conn.execute(update(q).where(q.c.id == job_id).values(run_after=func.now()))
    dead = await row(ctx, job_id)
    assert dead["status"] == "dead" and dead["attempts"] == 2 and dead["finished_at"]
    assert await claim(ctx) is None


async def test_permanent_error_fails_without_retry(ctx):
    await add(ctx)
    job = await claim(ctx)
    async with ctx.engine.begin() as conn:
        assert await queue.fail(conn, job, "bad input", retryable=False) == "failed"
    assert (await row(ctx, job["id"]))["status"] == "failed"


async def test_abandoned_job_is_released_and_old_claim_is_ignored(ctx):
    job_id = await add(ctx)
    job = await claim(ctx)
    async with ctx.engine.begin() as conn:
        await conn.execute(update(q).where(q.c.id == job_id)
                           .values(locked_at=func.now() - timedelta(minutes=30)))
        assert await queue.release_stale(conn, timedelta(minutes=10)) == 1
    released = await row(ctx, job_id)
    assert released["status"] == "queued" and released["locked_by"] is None
    assert "lease expired" in released["last_error"]

    again = await claim(ctx, "w2")  # another worker picks it up
    async with ctx.engine.begin() as conn:
        assert await queue.complete(conn, job) is False  # the crashed worker's claim is void
        assert await queue.complete(conn, again) is True


async def test_run_once_runs_handler_and_records_outcomes(ctx):
    seen = []

    async def ok(_ctx, job):
        seen.append(job["payload"]["n"])

    async def broken(_ctx, job):
        raise RuntimeError("provider timeout")

    async def invalid(_ctx, job):
        raise PermanentJobError("payload is missing 'url'")

    handlers = {"ok": ok, "broken": broken, "invalid": invalid}
    await add(ctx, "ok", payload={"n": 7})
    assert (await run_once(ctx, "w1", handlers))["status"] == "succeeded" and seen == [7]

    await add(ctx, "broken")
    result = await run_once(ctx, "w1", handlers)
    assert result["status"] == "queued" and "RuntimeError: provider timeout" in result["last_error"]

    await add(ctx, "invalid")
    assert (await run_once(ctx, "w1", handlers))["status"] == "failed"

    await add(ctx, "no_such_kind")
    result = await run_once(ctx, "w1", handlers)
    assert result["status"] == "failed" and "No handler" in result["last_error"]

    assert await run_once(ctx, "w1", handlers) is None  # broken job waits for its retry


async def test_run_forever_processes_jobs_then_stops(ctx):
    stop = asyncio.Event()
    done = []

    async def handler(_ctx, job):
        done.append(job["id"])
        if len(done) == 3:
            stop.set()

    ids = [await add(ctx, "work") for _ in range(3)]
    await asyncio.wait_for(run_forever(ctx, handlers={"work": handler}, stop=stop), timeout=10)
    assert sorted(done) == sorted(ids)


async def test_queue_stats(ctx):
    await add(ctx)
    await add(ctx)
    await add(ctx, delay=timedelta(hours=1))
    job = await claim(ctx)
    async with ctx.engine.begin() as conn:
        await queue.complete(conn, job)
        stats = await queue.queue_stats(conn)
    assert stats["counts"] == {"queued": 2, "running": 0, "succeeded": 1, "failed": 0, "dead": 0}
    assert stats["oldest_ready_age_s"] is not None and stats["oldest_ready_age_s"] >= 0


async def test_expected_retry_logged_without_traceback(ctx, caplog):
    """'Some devices failed, retrying those' is normal: a warning line, no error traceback."""
    import logging

    from cheqworld.jobs.worker import RetryLater, run_once

    async def handler(c, job):
        raise RetryLater("push partly_sent: retrying failed devices only")
    job_id = await add(ctx, kind="later")
    with caplog.at_level(logging.WARNING, logger="cheqworld.jobs.worker"):
        done = await run_once(ctx, "w1", {"later": handler})
    assert done["status"] == "queued" and (await row(ctx, job_id))["status"] == "queued"
    [rec] = [r for r in caplog.records if r.name == "cheqworld.jobs.worker"]
    assert rec.levelname == "WARNING" and rec.exc_info is None


# ------------------------------------------------- housekeeping (2 Dec 2026, queue-housekeeping)

async def finished_job(ctx, kind: str, status: str, age: timedelta, *,
                       finished_at_null: bool = False) -> str:
    """A job that ended `age` ago with `status` (finished_at NULL = aged by updated_at only)."""
    job_id = await add(ctx, kind)
    ended = func.now() - age
    async with ctx.engine.begin() as conn:
        await conn.execute(update(q).where(q.c.id == job_id).values(
            status=status, attempts=1, updated_at=ended,
            finished_at=None if finished_at_null else ended))
    return job_id


async def test_recent_failures_counts_last_24_hours_and_splits_feeds(ctx):
    await finished_job(ctx, "poll_source", "failed", timedelta(hours=23))
    await finished_job(ctx, "poll_source", "dead", timedelta(hours=2))
    await finished_job(ctx, "process_report", "failed", timedelta(hours=23))
    await finished_job(ctx, "poll_source", "failed", timedelta(hours=25))   # too old
    await finished_job(ctx, "poll_source", "succeeded", timedelta(hours=1))  # not a failure
    async with ctx.engine.connect() as conn:
        assert await queue.recent_failures(conn) == {"feed_checks": 2, "reports_and_push": 1}


async def test_cleanup_finished_removes_only_old_finished_jobs(ctx):
    old, young = timedelta(days=15), timedelta(days=13)
    gone = [await finished_job(ctx, "poll_source", "succeeded", old),
            await finished_job(ctx, "poll_source", "failed", old),
            await finished_job(ctx, "poll_source", "dead", old, finished_at_null=True),
            await finished_job(ctx, "send_notification", "failed", old),
            await finished_job(ctx, "process_report", "succeeded", old)]
    kept = [await finished_job(ctx, "process_report", "failed", old),   # reporter's status
            await finished_job(ctx, "process_report", "dead", old),
            await finished_job(ctx, "poll_source", "succeeded", young)]
    waiting = await add(ctx, "poll_source")
    running = await add(ctx, "poll_source")
    async with ctx.engine.begin() as conn:
        await conn.execute(update(q).where(q.c.id == waiting).values(
            run_after=func.now() - old, updated_at=func.now() - old))
        await conn.execute(update(q).where(q.c.id == running).values(
            status="running", locked_by="w1", locked_at=func.now() - old,
            updated_at=func.now() - old))
        assert await queue.cleanup_finished(conn, keep_days=14) == len(gone)
        left = set((await conn.execute(select(q.c.id))).scalars())
    assert left == {*kept, waiting, running}


def test_work_queue_keep_days_setting():
    from pydantic import ValidationError

    assert Settings(_env_file=None).work_queue_keep_days == 14
    with pytest.raises(ValidationError):
        Settings(_env_file=None, work_queue_keep_days=0)
