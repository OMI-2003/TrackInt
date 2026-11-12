"""SACHET follows NDMA's integration guide: ETag / If-None-Match, 304, no repeated downloads.

A simulated SACHET server (httpx MockTransport) behaves as the guide describes and records every
request, so the tests can count what is downloaded. No network.
"""

from datetime import timedelta

import httpx
import pytest
from dbutil import truncate_all
from sqlalchemy import func, select
from test_cap import T0, cap_xml

from cheqworld.config import Settings
from cheqworld.config_files import load_sources
from cheqworld.connectors.sachet import cap_identifier, parse_rss_links
from cheqworld.db import create_engine
from cheqworld.db import tables as t
from cheqworld.ingestion.pipeline import PipelineContext
from cheqworld.jobs import runner

pytestmark = pytest.mark.anyio

BASE = "https://sachet.example.invalid/cap_public_website"
FEED = f"{BASE}/rss/rss_uttarakhand.xml"


def doc_url(identifier: str) -> str:
    return f"{BASE}/FetchXMLFile?identifier={identifier}"


class FakeSachet:
    """Serves the feed with an ETag (304 when If-None-Match matches) and CAP documents."""

    def __init__(self):
        self.listed: list[str] = []
        self.etag = '"v1"'
        self.failing: set[str] = set()
        self.requests: list[tuple[str, str | None]] = []  # (what, If-None-Match sent)

    def rss(self) -> str:
        items = "".join(f"<item><title>{i}</title><link>{doc_url(i)}</link></item>"
                        for i in self.listed)
        return (f'<?xml version="1.0"?><rss version="2.0"><channel><title>SACHET</title>'
                f"<link>https://sachet.example.invalid/</link>{items}</channel></rss>")

    def __call__(self, request: httpx.Request) -> httpx.Response:
        sent_etag = request.headers.get("If-None-Match")
        if request.url.path.endswith("rss_uttarakhand.xml"):
            self.requests.append(("feed", sent_etag))
            if sent_etag == self.etag:
                return httpx.Response(304)
            return httpx.Response(200, text=self.rss(), headers={"ETag": self.etag})
        identifier = request.url.params.get("identifier")
        self.requests.append((f"doc:{identifier}", sent_etag))
        if identifier in self.failing or identifier not in self.listed:
            return httpx.Response(500, text="error")
        sent = T0 + timedelta(minutes=self.listed.index(identifier))
        return httpx.Response(200, text=cap_xml(identifier, sent=sent),
                              headers={"ETag": f'"{identifier}-1"'})


@pytest.fixture
def sachet(monkeypatch):
    server = FakeSachet()
    real_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient",
                        lambda **kw: real_client(transport=httpx.MockTransport(server), **kw))
    return server


@pytest.fixture
async def ctx(pg_url, taxonomy):
    await truncate_all(pg_url)
    settings = Settings(_env_file=None, database_url=pg_url, mock_mode=False,
                        sources_enabled="sachet", sachet_feed_url=FEED)
    engine = create_engine(settings)
    yield PipelineContext(engine=engine, settings=settings, taxonomy=taxonomy)
    await engine.dispose()


async def poll(ctx, server) -> tuple[dict, list]:
    server.requests.clear()
    result = await runner.run_connector(ctx, load_sources(ctx.settings.config_dir), "sachet",
                                        mock=False, triggered_by="test")
    return result, list(server.requests)


async def cached_etag(ctx) -> str | None:
    async with ctx.engine.connect() as conn:
        return (await conn.execute(select(t.http_cache.c.etag)
                                   .where(t.http_cache.c.url == FEED))).scalar()


async def stored(ctx) -> int:
    async with ctx.engine.connect() as conn:
        return (await conn.execute(select(func.count()).select_from(t.raw_items))).scalar_one()


async def test_first_poll_downloads_feed_and_documents_and_keeps_etag(ctx, sachet):
    sachet.listed = ["A1", "A2"]
    result, requests = await poll(ctx, sachet)
    assert requests == [("feed", None), ("doc:A1", None), ("doc:A2", None)]
    assert result["new"] == 2 and await stored(ctx) == 2
    assert await cached_etag(ctx) == '"v1"'


async def test_unchanged_feed_is_304_and_nothing_is_downloaded(ctx, sachet):
    sachet.listed = ["A1", "A2"]
    await poll(ctx, sachet)
    result, requests = await poll(ctx, sachet)
    assert requests == [("feed", '"v1"')]  # sends its ETag, gets 304, stops
    assert result["fetched"] == 0 and await stored(ctx) == 2


async def test_changed_feed_downloads_only_new_documents(ctx, sachet):
    sachet.listed = ["A1", "A2"]
    await poll(ctx, sachet)
    sachet.listed, sachet.etag = ["A1", "A2", "A3"], '"v2"'
    result, requests = await poll(ctx, sachet)
    assert requests == [("feed", '"v1"'), ("doc:A3", None)]  # A1, A2 never requested again
    assert result["new"] == 1 and await cached_etag(ctx) == '"v2"'


async def test_failed_document_keeps_old_etag_so_it_is_tried_again(ctx, sachet):
    sachet.listed = ["A1"]
    await poll(ctx, sachet)
    sachet.listed, sachet.etag, sachet.failing = ["A1", "A2"], '"v2"', {"A2"}
    result, _ = await poll(ctx, sachet)
    assert result["new"] == 0 and await cached_etag(ctx) == '"v1"'  # not v2: A2 is missing

    sachet.failing = set()
    result, requests = await poll(ctx, sachet)
    assert requests == [("feed", '"v1"'), ("doc:A2", None)]  # changed feed -> A2 fetched
    assert result["new"] == 1 and await cached_etag(ctx) == '"v2"'


async def test_storage_failure_never_saves_the_etag(ctx, sachet, monkeypatch):
    sachet.listed = ["A1"]

    async def broken_ingest(*args, **kwargs):
        raise RuntimeError("database hiccup")
    monkeypatch.setattr(runner, "ingest", broken_ingest)
    with pytest.raises(RuntimeError):
        await poll(ctx, sachet)
    assert await cached_etag(ctx) is None  # next poll downloads the feed again


def test_feed_links_and_identifiers():
    server = FakeSachet()
    server.listed = ["XYZ123"]
    assert parse_rss_links(server.rss()) == [doc_url("XYZ123")]  # channel link ignored
    assert cap_identifier(doc_url("XYZ123")) == "XYZ123"
    assert cap_identifier("https://sachet.example.invalid/") is None
