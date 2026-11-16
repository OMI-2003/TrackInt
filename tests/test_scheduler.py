"""Source polling runs in the worker: scheduling, the advisory lock, polls and failures.

GDELT is enabled with its live fetch replaced by the bundled fixture, so nothing goes online.
"""

import asyncio

import pytest
from dbutil import truncate_all
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from cheqworld.config import Settings
from cheqworld.config_files import load_sources
from cheqworld.connectors.base import ConnectorError
from cheqworld.connectors.gdelt import GdeltConnector
from cheqworld.db import create_engine, repo
from cheqworld.db import tables as t
from cheqworld.ingestion.pipeline import PipelineContext
from cheqworld.jobs.scheduler import SCHEDULER_LOCK_ID, schedule_due_sources
from cheqworld.jobs.worker import run_forever, run_once
from cheqworld.main import create_app

pytestmark = pytest.mark.anyio

w = t.work_queue
REGISTRY = load_sources(Settings(_env_file=None).config_dir)


def settings_for(pg_url: str, **extra) -> Settings:
    return Settings(_env_file=None, database_url=pg_url, sources_enabled="gdelt",
                    scheduler_enabled=True, scheduler_tick_seconds=1,
                    worker_poll_seconds=0.05, **extra)


@pytest.fixture
async def ctx(pg_url, taxonomy):
    await truncate_all(pg_url)
    settings = settings_for(pg_url)
    engine = create_engine(settings)
    yield PipelineContext(engine=engine, settings=settings, taxonomy=taxonomy)
    await engine.dispose()


@pytest.fixture
def offline_gdelt(monkeypatch):
    """Live GDELT fetch returns the bundled fixture (no network)."""
    async def fake_live(self, client, settings, now, state=None):
        return self.fetch_mock(settings, now)
    monkeypatch.setattr(GdeltConnector, "fetch_live", fake_live)


async def scalar(ctx, query):
    async with ctx.engine.connect() as conn:
        return (await conn.execute(query)).scalar_one()


async def test_only_enabled_due_sources_are_queued_once(ctx):
    assert await schedule_due_sources(ctx, REGISTRY) == ["gdelt"]  # sachet/firms not enabled
    assert await schedule_due_sources(ctx, REGISTRY) == []  # already queued: not again
    job = await scalar(ctx, select(w.c.payload["source_id"].astext).where(
        w.c.kind == "poll_source"))
    assert job == "gdelt"
    assert await scalar(ctx, select(w.c.max_attempts)) == 1  # no quick retries


async def test_scheduling_is_skipped_while_another_worker_holds_the_lock(ctx):
    async with ctx.engine.connect() as other:
        await other.execute(select(func.pg_advisory_lock(SCHEDULER_LOCK_ID)))
        try:
            assert await schedule_due_sources(ctx, REGISTRY) == []
        finally:
            await other.execute(select(func.pg_advisory_unlock(SCHEDULER_LOCK_ID)))
    assert await schedule_due_sources(ctx, REGISTRY) == ["gdelt"]


async def test_poll_job_ingests_items_and_waits_for_next_interval(ctx, offline_gdelt):
    await schedule_due_sources(ctx, REGISTRY)
    result = await run_once(ctx, "w1")
    assert result["kind"] == "poll_source" and result["status"] == "succeeded"
    assert await scalar(ctx, select(func.count()).select_from(t.raw_items)) == 2
    run = await scalar(ctx, select(t.jobs.c.status).where(t.jobs.c.name == "connector:gdelt"))
    assert run == "succeeded"
    async with ctx.engine.connect() as conn:
        assert (await repo.source_runtime(conn, "gdelt"))["last_success_at"] is not None
    assert await schedule_due_sources(ctx, REGISTRY) == []  # next poll only after 60 min


async def test_failed_poll_is_recorded_and_not_retried_quickly(ctx, monkeypatch):
    async def down(self, client, settings, now, state=None):
        raise ConnectorError("GDELT returned HTTP 503")
    monkeypatch.setattr(GdeltConnector, "fetch_live", down)

    await schedule_due_sources(ctx, REGISTRY)
    result = await run_once(ctx, "w1")
    assert result["status"] == "failed"
    assert "regular interval" in result["last_error"] and "HTTP 503" in result["last_error"]
    async with ctx.engine.connect() as conn:
        assert "HTTP 503" in (await repo.source_runtime(conn, "gdelt"))["last_error"]
    assert await schedule_due_sources(ctx, REGISTRY) == []  # waits for the interval
    assert await run_once(ctx, "w1") is None


async def test_source_disabled_after_queueing_is_not_polled(ctx, offline_gdelt):
    await schedule_due_sources(ctx, REGISTRY)
    ctx.settings.sources_enabled = ""  # e.g. an operator switched it off meanwhile
    result = await run_once(ctx, "w1")
    assert result["status"] == "failed" and "disabled" in result["last_error"]
    assert await scalar(ctx, select(func.count()).select_from(t.raw_items)) == 0


async def test_running_worker_schedules_and_polls_by_itself(ctx, offline_gdelt):
    stop = asyncio.Event()

    async def stop_when_polled():
        while not await scalar(ctx, select(func.count()).select_from(t.raw_items)):
            await asyncio.sleep(0.1)
        stop.set()

    await asyncio.wait_for(asyncio.gather(run_forever(ctx, stop=stop), stop_when_polled()),
                           timeout=20)
    assert await scalar(ctx, select(w.c.status).where(w.c.kind == "poll_source")) == "succeeded"


def test_api_process_never_polls(pg_url, offline_gdelt):
    asyncio.run(truncate_all(pg_url))
    settings = settings_for(pg_url)  # scheduling on and a source due: the API must still not poll
    with TestClient(create_app(settings)) as client:
        assert client.get("/health/ready").status_code == 200
        asyncio.run(asyncio.sleep(0.5))

    async def counts():
        engine = create_engine(settings)
        try:
            async with engine.connect() as conn:
                return [(await conn.execute(select(func.count()).select_from(x))).scalar_one()
                        for x in (w, t.jobs, t.raw_items)]
        finally:
            await engine.dispose()
    assert asyncio.run(counts()) == [0, 0, 0]
