"""NASA FIRMS: satellite fire detections are hints for moderators, never ground truth.

A simulated FIRMS server (httpx MockTransport) records every request. No network.
"""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from dbutil import truncate_all
from sqlalchemy import func, select

from cheqworld.config import Settings
from cheqworld.config_files import load_sources
from cheqworld.connectors.base import ConnectorError
from cheqworld.connectors.firms import (
    BORDER_REASON,
    FirmsConnector,
    explain_failure,
    is_low_confidence,
    parse_firms_csv,
)
from cheqworld.db import create_engine, repo
from cheqworld.db import tables as t
from cheqworld.geo.districts import DISTRICT_HQ, DISTRICTS, nearest_district
from cheqworld.ingestion.pipeline import PipelineContext, ingest
from cheqworld.ingestion.quality import assess
from cheqworld.jobs import runner

KEY = "testkey0123456789abcdef0123456789"
HEADER = ("latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,instrument,"
          "confidence,version,bright_ti5,frp,daynight")


def row(lat: float, lon: float, when: datetime, confidence: str = "n", sat: str = "N") -> str:
    return (f"{lat},{lon},330.1,0.39,0.36,{when:%Y-%m-%d},{when:%H%M},{sat},VIIRS,"
            f"{confidence},2.0NRT,290.2,5.1,D")


def csv_text(*rows: str) -> str:
    return "\n".join([HEADER, *rows]) + "\n"


# ------------------------------------------------------------------ pure functions

def test_every_district_has_a_headquarters_point():
    assert set(DISTRICT_HQ) == {d.name for d in DISTRICTS}


def test_nearest_district_is_a_hint_with_distance():
    assert nearest_district(29.597, 79.659) == ("Almora", 0.0)
    name, km = nearest_district(30.73, 78.45)  # near Uttarkashi town
    assert name == "Uttarkashi" and km < 3
    name, km = nearest_district(29.96, 77.55)  # Saharanpur (UP), inside the rough rectangle
    assert km > 40  # far from every district HQ: a moderator must check the border


@pytest.mark.parametrize("value, low", [
    ("l", True), ("n", False), ("h", False), ("L", True),
    ("25", True), ("30", False), ("90", False), ("", False),
])
def test_low_confidence(value, low):
    assert is_low_confidence(value) is low


@pytest.mark.parametrize("status, body, expected", [
    (200, "Invalid MAP_KEY.", "rejected the MAP_KEY"),
    (403, "", "rejected the MAP_KEY"),
    (429, "", "rate limit"),
    (200, "Exceeding allowed transaction limit.", "rate limit"),
    (400, "Invalid source", "FIRMS_SOURCES"),
    (500, "oops", "HTTP 500"),
])
def test_failures_are_explained_in_one_line(status, body, expected):
    message = explain_failure("VIIRS_SNPP_NRT", None if status == 200 else status, body)
    assert expected in message and "\n" not in message


def test_detections_carry_hints_and_ask_for_review(now):
    when = now - timedelta(hours=2)
    items = parse_firms_csv(csv_text(row(30.73, 78.45, when, "h"), row(29.96, 77.55, when, "l")),
                            "VIIRS_SNPP_NRT", now, is_mock=False)
    uttarkashi, saharanpur = items
    assert uttarkashi.extra["nearest_district"] == "Uttarkashi"
    assert uttarkashi.place_text.startswith("Nearest district HQ: Uttarkashi")
    assert all(i.extra["review_reasons"] == [BORDER_REASON] for i in items)
    assert uttarkashi.extra["review_priority"] is None
    assert saharanpur.extra["low_confidence"] and saharanpur.extra["review_priority"] == "low"
    assert all("not ground-confirmed" in i.original_text.lower() for i in items)


def test_priority_hint_lowers_priority_and_source_reasons_are_added(taxonomy, now):
    from cheqworld.classification.keywords import suggest_categories
    from cheqworld.core.enums import EventTiming, SourceType
    from cheqworld.schemas.common import GeoPoint, SourceRef, Timestamps
    from cheqworld.schemas.records import DuplicateInfo, LocationInfo, TimingResult

    def run(priority_hint, duplicate=None):
        return assess(
            source=SourceRef(id="nasa_firms", name="x", type=SourceType.SATELLITE),
            timestamps=Timestamps(received_at=now),
            timing=TimingResult(classification=EventTiming.LIVE, confidence="high", reasons=[]),
            location=LocationInfo(point=GeoPoint.from_latlon(30.3, 78.0), quality="approximate"),
            categories=suggest_categories("possible fire", taxonomy),
            duplicate=duplicate or DuplicateInfo(), media=[], field_problems=[],
            taxonomy=taxonomy, now=now, post_after_hours=72,
            source_review_reasons=[BORDER_REASON], priority_hint=priority_hint)

    _, review = run(None)
    assert review.required and review.reasons == [BORDER_REASON] and review.priority == "high"
    _, review = run("low")
    assert review.required and review.priority == "low"
    # Unchanged rule: a high-impact duplicate keeps high priority.
    _, review = run(None, DuplicateInfo(duplicate_of="ev_1", method="near_text"))
    assert review.priority == "high"


# ------------------------------------------------------------------ simulated FIRMS server

class FakeFirms:
    def __init__(self):
        self.responses: dict[str, httpx.Response] = {}
        self.default = csv_text()
        self.products: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.split("/")  # /api/area/csv/<key>/<product>/<bbox>/<days>
        product = parts[-3]
        self.products.append(product)
        return self.responses.get(product, httpx.Response(200, text=self.default))


@pytest.fixture
def firms(monkeypatch):
    server = FakeFirms()
    real_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient",
                        lambda **kw: real_client(transport=httpx.MockTransport(server), **kw))
    return server


def live_settings(**kw) -> Settings:
    return Settings(_env_file=None, mock_mode=False, firms_map_key=KEY, **kw)


async def fetch(settings: Settings):
    async with httpx.AsyncClient() as client:
        return await FirmsConnector().fetch_live(client, settings, datetime.now(UTC))


@pytest.mark.anyio
async def test_all_three_viirs_satellites_are_asked(firms):
    now = datetime.now(UTC)
    firms.default = csv_text(row(30.73, 78.45, now - timedelta(hours=1)))
    items = await fetch(live_settings())
    assert firms.products == ["VIIRS_SNPP_NRT", "VIIRS_NOAA20_NRT", "VIIRS_NOAA21_NRT"]
    assert len(items) == 3 and len({i.external_id for i in items}) == 3


@pytest.mark.anyio
@pytest.mark.parametrize("response, expected", [
    (httpx.Response(200, text="Invalid MAP_KEY."), "rejected the MAP_KEY"),
    (httpx.Response(429, text="Too many"), "rate limit"),
    (httpx.Response(500, text="error"), "HTTP 500"),
])
async def test_errors_never_show_the_key(firms, response, expected):
    firms.responses["VIIRS_NOAA20_NRT"] = response
    with pytest.raises(ConnectorError) as err:
        await fetch(live_settings())
    assert expected in str(err.value) and KEY not in str(err.value)


@pytest.mark.anyio
async def test_missing_key_is_reported_without_any_request(firms):
    with pytest.raises(ConnectorError, match="FIRMS_MAP_KEY is not set"):
        await FirmsConnector().fetch_live(None, Settings(_env_file=None, mock_mode=False),
                                          datetime.now(UTC))
    assert firms.products == []


# ------------------------------------------------------------------ through the pipeline

@pytest.fixture
async def ctx(pg_url, taxonomy):
    await truncate_all(pg_url)
    settings = Settings(_env_file=None, database_url=pg_url, mock_mode=False)
    engine = create_engine(settings)
    yield PipelineContext(engine=engine, settings=settings, taxonomy=taxonomy)
    await engine.dispose()


async def ingest_rows(ctx, *rows: str, product: str = "VIIRS_SNPP_NRT"):
    now = datetime.now(UTC)
    return [await ingest(ctx, raw)
            for raw in parse_firms_csv(csv_text(*rows), product, now, is_mock=False)]


async def task_count(ctx) -> int:
    async with ctx.engine.connect() as conn:
        return (await conn.execute(select(func.count()).select_from(t.review_tasks))).scalar_one()


@pytest.mark.anyio
async def test_one_fire_many_pixels_is_one_review_task(ctx):
    when = datetime.now(UTC) - timedelta(hours=2)
    first, second, third = await ingest_rows(
        ctx,
        row(30.7300, 78.4500, when),
        row(30.7330, 78.4520, when),  # neighbouring pixel, ~400 m away
        row(30.7300, 78.4560, when + timedelta(minutes=50), sat="1"),  # next pass, ~600 m
    )
    assert first.review.required and first.review.reasons == [BORDER_REASON]
    for later in (second, third):
        assert later.duplicate.method == "nearby_detection"
        assert later.duplicate.duplicate_of == first.id and not later.review.required
    assert await task_count(ctx) == 1
    async with ctx.engine.connect() as conn:
        stored = await repo.get_event(conn, third.id)
    assert stored.duplicate.method == "nearby_detection"


@pytest.mark.anyio
async def test_far_apart_or_hours_apart_are_separate_fires(ctx):
    when = datetime.now(UTC) - timedelta(hours=6)
    events = await ingest_rows(
        ctx,
        row(30.7300, 78.4500, when),
        row(30.7300, 78.4700, when),  # ~1.9 km east
        row(30.7300, 78.4500, when + timedelta(hours=4)),  # same spot, 4 hours later
    )
    assert all(e.duplicate.duplicate_of is None for e in events)
    assert await task_count(ctx) == 3


@pytest.mark.anyio
async def test_low_confidence_detection_is_low_priority(ctx):
    when = datetime.now(UTC) - timedelta(hours=1)
    (event,) = await ingest_rows(ctx, row(29.96, 77.55, when, confidence="l"))
    assert event.review.required and event.review.priority == "low"
    assert event.location.place_text.startswith("Nearest district HQ: ")


@pytest.mark.anyio
async def test_live_run_stores_each_detection_once(ctx, firms):
    when = datetime.now(UTC) - timedelta(hours=1)
    firms.default = csv_text(row(30.73, 78.45, when), row(29.38, 79.46, when))
    settings = ctx.settings.model_copy(update={
        "firms_map_key": KEY, "sources_enabled": "nasa_firms", "firms_sources": "VIIRS_SNPP_NRT"})
    ctx = PipelineContext(engine=ctx.engine, settings=settings, taxonomy=ctx.taxonomy)
    sources = load_sources(settings.config_dir)
    first = await runner.run_connector(ctx, sources, "nasa_firms", mock=False, triggered_by="test")
    again = await runner.run_connector(ctx, sources, "nasa_firms", mock=False, triggered_by="test")
    assert first["new"] == 2 and again["new"] == 0  # hourly polls never store a detection twice
    assert await task_count(ctx) == 2


@pytest.mark.anyio
async def test_each_product_waits_longer_but_all_three_fit_the_poll_limit():
    """Browser check 14 Dec 2026: FIRMS sometimes needs more than the shared 20 s (ReadTimeout).
    Each product request waits up to 35 s; three products still fit the 120 s poll limit."""
    from cheqworld.connectors.firms import READ_WAIT_S, FirmsConnector

    seen = []

    def answer(request):
        seen.append(request.extensions["timeout"])
        return httpx.Response(200, text="latitude,longitude\n")

    s = Settings(_env_file=None, firms_map_key="test-key")
    async with httpx.AsyncClient(transport=httpx.MockTransport(answer), timeout=20) as client:
        await FirmsConnector().fetch_live(client, s, datetime.now(UTC))
    products = [p for p in s.firms_sources.split(",") if p.strip()]
    assert len(seen) == len(products) and all(t["read"] == READ_WAIT_S == 35 for t in seen)
    assert READ_WAIT_S * len(products) < s.poll_time_limit_s
