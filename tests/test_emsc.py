"""EMSC earthquake connector (11 Dec 2026): parsing, distance filter, errors, and the same quake
from USGS and EMSC becoming ONE pin (the later one is a hidden duplicate). No network."""

from datetime import UTC, datetime

import httpx
import pytest
from dbutil import truncate_all

from cheqworld.config import Settings
from cheqworld.config_files import load_sources
from cheqworld.connectors.base import ConnectorError
from cheqworld.connectors.emsc import EmscConnector, parse_emsc, query_url
from cheqworld.connectors.registry import CONNECTORS, sources_of_kind
from cheqworld.db import create_engine, repo
from cheqworld.ingestion.pipeline import PipelineContext
from cheqworld.jobs.runner import run_connector

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


def feature(unid="20261211_0000001", lon=78.70, lat=30.95, mag=4.2, depth=10.0,
            region="GARHWAL, INDIA", auth="NDI", time="2026-12-11T11:00:00.0Z"):
    return {"type": "Feature", "id": unid,
            "geometry": {"type": "Point", "coordinates": [lon, lat, -depth]},
            "properties": {"unid": unid, "time": time, "lat": lat, "lon": lon, "depth": depth,
                           "mag": mag, "magtype": "mb", "flynn_region": region, "auth": auth,
                           "evtype": "ke", "lastupdate": "2026-12-11T11:20:00Z"}}


def test_real_format_is_parsed_into_our_own_text():
    [item] = parse_emsc({"features": [feature()]}, NOW, is_mock=False)
    assert item.external_id == "20261211_0000001"
    assert item.original_text == ("M4.2 earthquake - GARHWAL, INDIA. Depth 10 km. "
                                  "EMSC solution by NDI.")
    assert item.timestamps.event_time == datetime(2026, 12, 11, 11, 0, tzinfo=UTC)
    assert item.source.id == "emsc_earthquakes" and item.source.type == "recognized_org"
    assert "EMSC" in item.source.attribution
    assert item.extra["magnitude"] == 4.2 and item.extra["depth_km"] == 10.0
    assert item.original_url == "https://www.seismicportal.eu/eventdetails.html?unid=20261211_0000001"


def test_only_quakes_near_uttarakhand_are_kept():
    data = {"features": [feature("uk"), feature("nepal", lon=80.52, lat=29.55),
                         feature("japan", lon=142.5, lat=38.1)]}
    assert [i.external_id for i in parse_emsc(data, NOW, is_mock=False)] == ["uk", "nepal"]


def test_query_asks_only_for_the_area_and_recent_days():
    url = query_url(NOW)
    assert "format=json" in url and "lat=30.07" in url and "lon=79.09" in url
    assert "maxradius=2.7" in url and "starttime=2026-12-10" in url and "minmag=2.5" in url


@pytest.mark.anyio
async def test_feed_problems_become_clear_errors():
    def handler(req):
        return httpx.Response(503, text="busy")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ConnectorError, match="EMSC returned HTTP 503"):
            await EmscConnector().fetch_live(client, Settings(_env_file=None), NOW)


@pytest.mark.anyio
async def test_no_quakes_is_an_empty_answer_not_an_error():
    # FDSN answers 204 No Content when nothing matches.
    async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda req: httpx.Response(204))) as client:
        assert await EmscConnector().fetch_live(client, Settings(_env_file=None), NOW) == []


def test_registered_as_an_earthquake_source():
    assert "emsc_earthquakes" in CONNECTORS
    assert set(sources_of_kind("earthquake")) == {"usgs_earthquakes", "emsc_earthquakes"}


@pytest.fixture
async def ctx(pg_url, taxonomy):
    await truncate_all(pg_url)
    settings = Settings(_env_file=None, database_url=pg_url, mock_mode=True)
    engine = create_engine(settings)
    yield PipelineContext(engine=engine, settings=settings, taxonomy=taxonomy)
    await engine.dispose()


@pytest.mark.anyio
async def test_same_quake_from_usgs_and_emsc_is_one_pin(ctx):
    registry = load_sources(ctx.settings.config_dir)
    await run_connector(ctx, registry, "usgs_earthquakes", mock=True, triggered_by="test")
    run = await run_connector(ctx, registry, "emsc_earthquakes", mock=True, triggered_by="test")
    assert run["new"] == 2
    async with ctx.engine.connect() as conn:
        events = await repo.load_events(conn, repo.events_select())
    emsc = {e.source.id: e for e in events if e.source.id == "emsc_earthquakes"
            and "Uttarkashi" not in e.text.original}
    usgs_uk = next(e for e in events if e.source.id == "usgs_earthquakes"
                   and "Uttarkashi" in e.text.original)
    emsc_same = next(e for e in events if e.source.id == "emsc_earthquakes"
                     and "GARHWAL" in e.text.original)
    # same quake: a hidden copy, no new pin
    assert emsc_same.duplicate.duplicate_of == usgs_uk.id
    assert not emsc_same.review.required                # and no second moderator task
    assert emsc   # the EMSC-only quake (Nepal border) stays its own item
    [other] = emsc.values()
    assert other.duplicate.duplicate_of is None


# ---------------------------------------------------------------- review fixes (11 Dec 2026)

def _ctx_settings(ctx, **kw):
    return PipelineContext(engine=ctx.engine, settings=ctx.settings.model_copy(update=kw),
                           taxonomy=ctx.taxonomy)


def _usgs(event_id, lat, lon, mag, at):
    from cheqworld.connectors.usgs import parse_usgs
    ms = int(at.timestamp() * 1000)
    return parse_usgs({"features": [{"type": "Feature", "id": event_id,
                                     "properties": {"mag": mag, "place": "near Uttarkashi",
                                                    "time": ms, "updated": ms},
                                     "geometry": {"type": "Point",
                                                  "coordinates": [lon, lat, 10.0]}}]},
                      NOW, is_mock=False)[0]


def _emsc(unid, lat, lon, mag, at):
    return parse_emsc({"features": [feature(unid, lon=lon, lat=lat, mag=mag,
                                            time=at.isoformat())]}, NOW, is_mock=False)[0]


@pytest.mark.anyio
async def test_emsc_first_with_only_usgs_permitted_keeps_the_usgs_pin(ctx):
    from datetime import timedelta

    from cheqworld.ingestion.pipeline import ingest
    c = _ctx_settings(ctx, sources_use_permitted="usgs_earthquakes")
    at = NOW - timedelta(hours=1)
    await ingest(c, _emsc("e1", 30.94, 78.71, 4.2, at))
    usgs = await ingest(c, _usgs("u1", 30.95, 78.70, 4.3, at))
    assert usgs.duplicate.duplicate_of is None     # the permitted copy is never hidden


@pytest.mark.anyio
async def test_an_aftershock_is_not_a_copy_of_the_mainshock(ctx):
    from datetime import timedelta

    from cheqworld.ingestion.pipeline import ingest
    c = _ctx_settings(ctx, sources_use_permitted="usgs_earthquakes,emsc_earthquakes")
    at = NOW - timedelta(hours=1)
    main = await ingest(c, _usgs("u1", 30.95, 78.70, 4.3, at))
    same = await ingest(c, _emsc("e1", 30.94, 78.71, 4.2, at + timedelta(seconds=5)))
    after = await ingest(c, _emsc("e2", 30.96, 78.72, 2.9, at + timedelta(seconds=90)))
    second = await ingest(c, _emsc("e3", 30.95, 78.70, 4.3, at + timedelta(seconds=8)))
    assert same.duplicate.duplicate_of == main.id
    assert after.duplicate.duplicate_of is None and after.review.required   # different size
    assert second.duplicate.duplicate_of is None   # EMSC already has its copy of this quake
