"""Real SACHET warnings (Uttarakhand feed, 12 Nov 2026; the feed declares itself public domain).

Official warnings name districts (LGD codes and/or names), not map shapes. Expected districts
below were checked against each warning's own headline.
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from dbutil import truncate_all
from sqlalchemy import select

from cheqworld.config import Settings
from cheqworld.connectors.sachet import affected_area, cap_to_raw_item, parse_cap
from cheqworld.db import create_engine, repo
from cheqworld.db import tables as t
from cheqworld.geo.districts import DISTRICTS, districts_from_lgd, districts_named_in
from cheqworld.ingestion.pipeline import PipelineContext, ingest

FIXTURES = Path(__file__).parent / "fixtures"
EIGHT = ["Almora", "Bageshwar", "Chamoli", "Champawat", "Nainital", "Pithoragarh", "Rudraprayag",
         "Uttarkashi"]


def real(name: str) -> str:
    return (FIXTURES / f"sachet_cap_{name}.xml").read_text()


@pytest.mark.parametrize("fixture, districts", [
    ("lgd_codes", EIGHT),  # LGD codes 45,51,54,57,48,53,46,47 + headline names the same 8
    ("district_names", ["Almora", "Bageshwar", "Chamoli", "Champawat", "Nainital",
                        "Pauri Garhwal", "Pithoragarh", "Rudraprayag", "Tehri Garhwal",
                        "Uttarkashi"]),  # names only, incl. the spelling "Bageshwer"
    ("alert_isolated", ["Bageshwar", "Chamoli", "Pithoragarh", "Rudraprayag", "Tehri Garhwal",
                        "Uttarkashi"]),  # no areaDesc; districts named in the headline
])
def test_real_warnings_give_their_districts(fixture, districts):
    area = affected_area(parse_cap(real(fixture)))
    assert area["affected_districts"] == districts and area["area_scope"] == "districts"


def test_lgd_codes_are_read_from_the_cap_area():
    assert sorted(parse_cap(real("lgd_codes"))["district_codes"]) == \
        ["45", "46", "47", "48", "51", "53", "54", "57"]


def test_only_verified_lgd_codes_are_trusted():
    names, unused = districts_from_lgd(["45", "57", "49", "99", "45"])
    assert names == ["Almora", "Uttarkashi"]
    assert unused == ["49", "99"]  # 49 (Dehradun?) not yet verified; 99 unknown
    assert len(DISTRICTS) == 13 and {d.lgd_code for d in DISTRICTS if d.lgd_verified} == \
        {"45", "46", "47", "48", "51", "53", "54", "57"}


def test_district_names_in_english_and_hindi():
    hindi = "अगले 24 घंटो में अल्मोड़ा, बागेश्वर, चमोली,चम्पावत में कहीं-कहीं गर्जन"
    assert districts_named_in(hindi) == ["Almora", "Bageshwar", "Chamoli", "Champawat"]
    assert districts_named_in("Rain over Dehra Dun and US Nagar") == \
        ["Dehradun", "Udham Singh Nagar"]
    assert districts_named_in("Garhwal region, Kumaon hills") == []  # regions, not districts


@pytest.mark.parametrize("area_desc, scope", [
    ("hills of Uttarakhand", "state"),
    ("At isolated places", None),  # no usable area: still goes to review
])
def test_state_wide_and_unknown_areas(area_desc, scope):
    cap = {"area_description": area_desc, "text": "Thunderstorm with Lightning",
           "district_codes": []}
    area = affected_area(cap)
    assert area["area_scope"] == scope and area["affected_districts"] == []


@pytest.fixture
async def ctx(pg_url, taxonomy):
    await truncate_all(pg_url)
    settings = Settings(_env_file=None, database_url=pg_url)
    engine = create_engine(settings)
    yield PipelineContext(engine=engine, settings=settings, taxonomy=taxonomy)
    await engine.dispose()


@pytest.mark.anyio
async def test_real_warning_through_the_pipeline(ctx):
    xml = real("lgd_codes")
    raw = cap_to_raw_item(parse_cap(xml), xml, datetime.now(UTC), is_mock=False)
    event = await ingest(ctx, raw)
    assert event.location.quality == "area" and event.location.method == "feed_area"
    assert event.location.area_description == ", ".join(EIGHT) + " (Uttarakhand)"
    assert not any(r.startswith("location") for r in event.review.reasons)
    assert "thunderstorm_lightning" in [c.label for c in event.categories]
    assert event.timing.classification == "POST"  # expired on 3 Nov 2026
    async with ctx.engine.connect() as conn:
        stored = await repo.get_event(conn, event.id)
        cap_row = (await conn.execute(select(t.cap_messages))).mappings().one()
    assert stored.location.quality == "area" and cap_row["msg_type"] == "Update"
