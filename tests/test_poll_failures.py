"""A provider sending something that is not XML (NDMA SACHET, 12 Dec 2026: an HTML error page)
must become a clear, RECORDED failure: the job ends 'failed', the source's last error time is
set, and the scheduler waits for the regular interval (before the fix the job stayed 'running'
for ever and SACHET was polled every minute)."""

from datetime import UTC, datetime

import httpx
import pytest
from dbutil import truncate_all
from sqlalchemy import select

from cheqworld.config import Settings
from cheqworld.config_files import load_sources
from cheqworld.connectors.base import ConnectorError
from cheqworld.connectors.registry import CONNECTORS
from cheqworld.connectors.sachet import SachetConnector
from cheqworld.db import create_engine, repo
from cheqworld.db import tables as t
from cheqworld.ingestion.pipeline import PipelineContext
from cheqworld.jobs.runner import run_connector
from cheqworld.jobs.scheduler import _is_due

NOW = datetime(2026, 12, 12, 20, 0, tzinfo=UTC)
HTML = "<html><head><title>500</title></head><body><p>Internal error<br></body></html>"


@pytest.mark.anyio
async def test_sachet_html_page_is_a_clear_connector_error():
    s = Settings(_env_file=None, sachet_feed_url="https://sachet.example/rss.xml")
    async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda req: httpx.Response(200, text=HTML))) as client:
        with pytest.raises(ConnectorError, match="not valid XML"):
            await SachetConnector().fetch_live(client, s, NOW)


@pytest.fixture
async def ctx(pg_url, taxonomy):
    await truncate_all(pg_url)
    settings = Settings(_env_file=None, database_url=pg_url, sources_enabled="usgs_earthquakes")
    engine = create_engine(settings)
    yield PipelineContext(engine=engine, settings=settings, taxonomy=taxonomy)
    await engine.dispose()


@pytest.mark.anyio
async def test_an_unexpected_error_still_ends_the_job_and_is_recorded(ctx, monkeypatch):
    class Boom(Exception):
        pass

    async def broken(*a, **k):
        raise Boom("surprise")
    monkeypatch.setattr(CONNECTORS["usgs_earthquakes"], "fetch_live", broken)
    registry = load_sources(ctx.settings.config_dir)
    with pytest.raises(Boom):
        await run_connector(ctx, registry, "usgs_earthquakes", mock=False, triggered_by="t")
    async with ctx.engine.connect() as conn:
        job = (await conn.execute(select(t.jobs.c.status, t.jobs.c.error))).one()
        runtime = await repo.source_runtime(conn, "usgs_earthquakes")
    assert job.status == "failed" and "Boom: surprise" in job.error
    assert runtime["last_error_at"] is not None and "surprise" in runtime["last_error"]
    assert not _is_due(registry["usgs_earthquakes"], runtime)   # waits for its interval
