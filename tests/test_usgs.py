"""USGS earthquake connector: parsing, distance filter, errors, full pipeline (no network)."""

from datetime import UTC, datetime

import httpx
import pytest
from dbutil import truncate_all
from sqlalchemy import select

from cheqworld.config import Settings
from cheqworld.config_files import load_sources
from cheqworld.connectors.base import ConnectorError
from cheqworld.connectors.registry import CONNECTORS
from cheqworld.connectors.usgs import RADIUS_KM, UsgsConnector, parse_usgs
from cheqworld.core.enums import ConnectorState
from cheqworld.db import create_engine, repo
from cheqworld.db import tables as t
from cheqworld.ingestion.pipeline import PipelineContext
from cheqworld.jobs.runner import run_connector
from cheqworld.sources.service import connector_state

NOW = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)
EPOCH_MS = int(datetime(2026, 11, 6, 11, 0, tzinfo=UTC).timestamp() * 1000)


def feature(event_id="us7000abcd", lon=78.70, lat=30.95, depth=10.0, mag=4.3, **props):
    return {"type": "Feature", "id": event_id,
            "properties": {"mag": mag, "place": "35 km NE of Uttarkashi, India",
                           "time": EPOCH_MS, "updated": EPOCH_MS + 60_000,
                           "url": f"https://earthquake.usgs.gov/earthquakes/eventpage/{event_id}",
                           "status": "reviewed", "magType": "mb", "felt": 3, **props},
            "geometry": {"type": "Point", "coordinates": [lon, lat, depth]}}


def test_real_feed_format_is_parsed():
    [item] = parse_usgs({"features": [feature()]}, NOW, is_mock=False)
    assert item.external_id == "us7000abcd"
    assert item.original_text == ("M4.3 earthquake - 35 km NE of Uttarkashi, India. Depth 10 km. "
                                  "USGS status: reviewed.")
    assert item.submitted_location.lat == 30.95 and item.submitted_location.lon == 78.70
    assert item.timestamps.event_time == datetime(2026, 11, 6, 11, 0, tzinfo=UTC)
    assert item.source.type == "recognized_org"
    assert "U.S. Geological Survey" in item.source.attribution
    assert item.original_url.endswith("/us7000abcd")
    assert item.extra["magnitude"] == 4.3 and item.extra["depth_km"] == 10.0
    assert item.extra["usgs_updated"] > item.timestamps.event_time


def test_only_quakes_near_uttarakhand_are_kept():
    data = {"features": [
        feature("in-uk", lon=78.70, lat=30.95),        # Uttarkashi
        feature("in-nepal", lon=80.75, lat=29.27),     # far-western Nepal, ~200 km
        feature("in-delhi", lon=77.21, lat=28.61),     # Delhi, ~250 km
        feature("far-japan", lon=142.5, lat=38.1),     # Japan
        feature("far-kashmir", lon=74.8, lat=34.08),   # Srinagar, ~650 km
    ]}
    kept = [i.external_id for i in parse_usgs(data, NOW, is_mock=False)]
    assert kept == ["in-uk", "in-nepal", "in-delhi"]
    assert RADIUS_KM == 300


def test_incomplete_features_are_skipped_safely():
    data = {"features": [
        {"id": "no-geometry", "properties": {"mag": 3.0}},
        {"id": None, "geometry": {"coordinates": [78.7, 30.9]}, "properties": {}},
        feature("no-mag", mag=None, depth=None),
    ]}
    [item] = parse_usgs(data, NOW, is_mock=False)
    assert item.original_text.startswith("M? earthquake") and "Depth" not in item.original_text


def test_mock_fixture_keeps_two_of_three():
    items = UsgsConnector().fetch_mock(Settings(_env_file=None), NOW)
    assert [i.is_mock for i in items] == [True, True] and len(items) == 2


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.anyio
async def test_live_fetch_reads_the_feed():
    data = {"type": "FeatureCollection", "features": [feature(), feature("far", 142.5, 38.1)]}
    async with _client(lambda req: httpx.Response(200, json=data)) as client:
        items = await UsgsConnector().fetch_live(client, Settings(_env_file=None), NOW)
    assert [i.external_id for i in items] == ["us7000abcd"]


@pytest.mark.anyio
@pytest.mark.parametrize("response, message", [
    (httpx.Response(503, text="Service Unavailable"), "USGS feed returned HTTP 503"),
    (httpx.Response(200, text="<html>maintenance</html>"), "did not return valid GeoJSON"),
])
async def test_feed_problems_become_clear_errors(response, message):
    async with _client(lambda req: response) as client:
        with pytest.raises(ConnectorError, match=message):
            await UsgsConnector().fetch_live(client, Settings(_env_file=None), NOW)


def test_registered_and_off_until_enabled():
    registry = load_sources(Settings(_env_file=None).config_dir)
    assert "usgs_earthquakes" in registry and "usgs_earthquakes" in CONNECTORS
    cfg = registry["usgs_earthquakes"]
    off = Settings(_env_file=None)
    on = Settings(_env_file=None, sources_enabled="usgs_earthquakes")
    assert connector_state(cfg, off, {}) == ConnectorState.DISABLED
    assert connector_state(cfg, on, {}) == ConnectorState.CONFIGURED_UNVERIFIED


@pytest.fixture
async def ctx(pg_url, taxonomy):
    await truncate_all(pg_url)
    settings = Settings(_env_file=None, database_url=pg_url, mock_mode=True)
    engine = create_engine(settings)
    yield PipelineContext(engine=engine, settings=settings, taxonomy=taxonomy)
    await engine.dispose()


@pytest.mark.anyio
async def test_full_pipeline_marks_quakes_high_priority_live_and_reviewed(ctx):
    registry = load_sources(ctx.settings.config_dir)
    first = await run_connector(ctx, registry, "usgs_earthquakes", mock=True, triggered_by="test")
    again = await run_connector(ctx, registry, "usgs_earthquakes", mock=True, triggered_by="test")
    assert (first["new"], first["review_required"]) == (2, 2)
    assert (again["new"], again["skipped_existing"]) == (0, 2)  # same quakes are not stored twice

    async with ctx.engine.connect() as conn:
        events = await repo.load_events(conn, repo.events_select())
        published = (await conn.execute(
            select(t.incidents.c.id).where(t.incidents.c.published))).all()
    by_place = {e.text.original.split(" - ")[1].split(".")[0]: e for e in events}
    uk = by_place["MOCK 35 km NE of Uttarkashi, India"]
    shimla = by_place["MOCK 15 km N of Shimla, India"]
    for event in (uk, shimla):
        assert [c.label for c in event.categories] == ["earthquake"]
        assert event.timing.classification == "LIVE"
        assert event.review.required and event.review.priority == "high"
        assert "non_authoritative_source" in event.review.reasons
    assert uk.location.quality == "approximate"  # inside Uttarakhand
    assert shimla.location.quality == "outside_coverage"  # within 300 km, outside the state
    assert published == []  # never public without a moderator
