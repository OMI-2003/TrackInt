"""OSM state/district boundaries: import, inside / outside / near-border check, FIRMS border reason.

Uses small made-up squares (not real borders) so every distance is easy to reason about:
  "Uttarakhand" = lon 78..80, lat 29..31 (districts: Dehradun west half, Chamoli east half)
  "Uttar Pradesh" = lon 76..80, lat 27..29 (district Meerut = lon 77..78, lat 28..29)
"""

import json
from datetime import UTC, datetime, timedelta

import pytest
from dbutil import truncate_all
from sqlalchemy import func, select

from cheqworld.config import Settings
from cheqworld.connectors.firms import parse_firms_csv
from cheqworld.db import create_engine, repo
from cheqworld.db import tables as t
from cheqworld.geo.boundaries import (
    BORDER_REASON,
    check_point,
    import_boundaries,
    multipolygon_ewkt,
    osm_object_id,
    parse_boundaries,
    read_geojson,
)
from cheqworld.ingestion.pipeline import PipelineContext, ingest

AS_OF = datetime(2026, 11, 12, 21, 13, 18, tzinfo=UTC)


def square(lon0, lat0, lon1, lat1):
    return {"type": "Polygon",
            "coordinates": [[[lon0, lat0], [lon1, lat0], [lon1, lat1], [lon0, lat1], [lon0, lat0]]]}


def feature(rel_id, level, name, geometry, **props):
    return {"type": "Feature", "id": f"a{2 * rel_id + 1}", "geometry": geometry,
            "properties": {"boundary": "administrative", "admin_level": str(level), "name": name,
                           **props}}


FEATURES = [
    feature(9987086, 4, "Uttarakhand", square(78, 29, 80, 31), **{
        "ISO3166-2": "IN-UK", "name:en": "Uttarakhand", "name:hi": "उत्तराखण्ड"}),
    feature(1942587, 4, "Uttar Pradesh", square(76, 27, 80, 29), **{"ISO3166-2": "IN-UP"}),
    feature(374983, 5, "Dehradun", square(78, 30, 79, 31), **{"name:hi": "देहरादून"}),
    feature(374984, 5, "Chamoli district", square(79, 30, 80, 31)),
    feature(1000001, 5, "Meerut", square(77, 28, 78, 29)),
    feature(1000002, 6, "Dehradun tehsil", square(78, 30, 78.5, 30.5)),  # level 6: skipped
    {"type": "Feature", "id": "w55", "geometry": {"type": "LineString", "coordinates": []},
     "properties": {"boundary": "administrative", "admin_level": "4"}},  # not an area: skipped
]


def write_seq(path, features):
    path.write_text("".join("\x1e" + json.dumps(f) + "\n" for f in features), encoding="utf-8")
    return path


# ------------------------------------------------------------------ pure functions

def test_osm_ids_keep_the_real_object_id():
    assert osm_object_id("a19974173") == "osm:relation:9987086"
    assert osm_object_id("a200") == "osm:way:100"
    assert osm_object_id("r42") == "osm:relation:42"
    with pytest.raises(ValueError):
        osm_object_id("n1")


def test_polygon_becomes_multipolygon_ewkt():
    assert multipolygon_ewkt(square(0, 0, 1, 1)) == \
        "SRID=4326;MULTIPOLYGON(((0.0 0.0, 1.0 0.0, 1.0 1.0, 0.0 1.0, 0.0 0.0)))"
    with pytest.raises(ValueError):
        multipolygon_ewkt({"type": "LineString", "coordinates": []})


def test_only_named_states_and_districts_are_kept():
    found = {b.name: b for b in parse_boundaries(FEATURES)}
    assert set(found) == {"Uttarakhand", "Uttar Pradesh", "Dehradun", "Chamoli", "Meerut"}
    assert found["Uttarakhand"].iso_code == "IN-UK" and found["Uttarakhand"].admin_level == 4
    assert found["Dehradun"].name_hi == "देहरादून" and found["Dehradun"].iso_code is None
    assert found["Chamoli"].id == "osm:relation:374984"  # " district" suffix dropped


def test_reads_geojson_sequence_and_feature_collection(tmp_path):
    seq = write_seq(tmp_path / "a.geojsonseq", FEATURES)
    coll = tmp_path / "b.geojson"
    coll.write_text(json.dumps({"type": "FeatureCollection", "features": FEATURES}))
    assert read_geojson(seq) == read_geojson(coll) == FEATURES


# ------------------------------------------------------------------ database

@pytest.fixture
async def ctx(pg_url, taxonomy):
    await truncate_all(pg_url)
    settings = Settings(_env_file=None, database_url=pg_url, mock_mode=False)
    engine = create_engine(settings)
    yield PipelineContext(engine=engine, settings=settings, taxonomy=taxonomy)
    await engine.dispose()


@pytest.fixture
async def loaded(ctx, tmp_path):
    return await import_boundaries(ctx.engine, write_seq(tmp_path / "b.geojsonseq", FEATURES),
                                   AS_OF)


@pytest.mark.anyio
async def test_import_links_districts_to_their_state(ctx, loaded):
    assert loaded == {"states": 2, "stored": 5, "data_as_of": AS_OF.isoformat(),
                      "districts_per_state": {"Uttar Pradesh": 1, "Uttarakhand": 2}}


@pytest.mark.anyio
async def test_import_replaces_old_boundaries_and_refuses_a_wrong_file(ctx, loaded, tmp_path):
    again = await import_boundaries(ctx.engine, write_seq(tmp_path / "c", FEATURES))
    assert again["stored"] == 5 and again["data_as_of"] is None
    without_state = write_seq(tmp_path / "d", FEATURES[1:])
    with pytest.raises(ValueError, match="IN-UK"):
        await import_boundaries(ctx.engine, without_state)
    async with ctx.engine.connect() as conn:  # the refused file changed nothing
        assert (await conn.execute(select(func.count()).select_from(t.admin_boundaries))
                ).scalar_one() == 5


@pytest.mark.anyio
@pytest.mark.parametrize("lat, lon, status, district", [
    (30.5, 78.5, "inside", "Dehradun"),
    (30.5, 79.5, "inside", "Chamoli"),
    (29.5, 79.0, "inside", None),        # inside the state, in no loaded district
    (28.5, 77.5, "outside", None),       # "Meerut", UP
    (29.003, 79.0, "near_border", None),  # ~330 m inside the line
    (28.997, 79.0, "near_border", None),  # ~330 m outside
])
async def test_point_check(ctx, loaded, lat, lon, status, district):
    async with ctx.engine.connect() as conn:
        result = await check_point(conn, lat, lon)
    assert result.status == status and result.district == district


@pytest.mark.anyio
async def test_margin_grows_with_location_accuracy(ctx, loaded):
    async with ctx.engine.connect() as conn:  # ~5.5 km inside the line
        assert (await check_point(conn, 29.05, 79.0)).status == "inside"
        assert (await check_point(conn, 29.05, 79.0, margin_m=10_000)).status == "near_border"


@pytest.mark.anyio
async def test_no_boundaries_loaded_means_no_answer(ctx):
    async with ctx.engine.connect() as conn:
        assert await check_point(conn, 30.5, 78.5) is None


async def ingest_fire(ctx, lat, lon):
    now = datetime.now(UTC)
    when = now - timedelta(hours=2)
    csv = ("latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,instrument,"
           "confidence,version,bright_ti5,frp,daynight\n"
           f"{lat},{lon},330.1,0.39,0.36,{when:%Y-%m-%d},{when:%H%M},N,VIIRS,n,2.0NRT,"
           "290.2,5.1,D\n")
    [raw] = parse_firms_csv(csv, "VIIRS_SNPP_NRT", now, is_mock=False)
    event = await ingest(ctx, raw)
    async with ctx.engine.connect() as conn:  # what was stored, not just what was returned
        return await repo.get_event(conn, event.id)


@pytest.mark.anyio
async def test_fire_clearly_inside_needs_no_border_check(ctx, loaded):
    event = await ingest_fire(ctx, 30.5, 78.5)
    assert event.location.border_check == "inside" and event.location.district == "Dehradun"
    assert event.location.quality == "approximate"
    assert BORDER_REASON not in event.review.reasons and not event.review.required


@pytest.mark.anyio
async def test_fire_clearly_outside_is_marked_outside(ctx, loaded):
    event = await ingest_fire(ctx, 28.5, 77.5)
    assert event.location.border_check == "outside" and event.location.district is None
    assert event.location.quality == "outside_coverage"
    assert event.review.reasons == ["outside_coverage"]


@pytest.mark.anyio
async def test_fire_near_the_border_still_goes_to_a_moderator(ctx, loaded):
    event = await ingest_fire(ctx, 29.003, 79.0)
    assert event.location.border_check == "near_border"
    assert event.review.required and event.review.reasons == [BORDER_REASON]


@pytest.mark.anyio
async def test_without_boundaries_fires_keep_the_border_reason(ctx):
    event = await ingest_fire(ctx, 30.5, 78.5)
    assert event.location.border_check == "unchecked" and event.location.district is None
    assert event.review.reasons == [BORDER_REASON]
