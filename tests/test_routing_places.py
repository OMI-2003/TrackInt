"""Place search covers every place (Omar, 16 Dec 2026: "it's not covering every single place,
why??"). R1: temples, lakes, peaks, stations, bus stands, airports... from OpenStreetMap, for
SEARCH ONLY (a report is never placed on a temple named "Shiv Mandir"). R2: no duplicates (an
OSM shape is exported twice; two objects for one hospital). R4: towns, stations and airports
outside Uttarakhand (Delhi, Chandigarh) for trips from there, search only."""

import asyncio
import json
from datetime import UTC, datetime

import pytest
from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_boundaries import AS_OF, ctx, loaded, osm_point  # noqa: F401  (fixtures)

from cheqworld.config import Settings
from cheqworld.config_files import load_place_rules
from cheqworld.db import repo
from cheqworld.db import tables as t
from cheqworld.geo.osm_import import parse_features
from cheqworld.main import create_app
from cheqworld.schemas.common import GeoPoint, SourceRef
from cheqworld.schemas.records import Facility, Place

CONFIG = Settings(_env_file=None).config_dir
RULES = load_place_rules(CONFIG)
WHEN = datetime(2026, 11, 12, tzinfo=UTC)
OSM = SourceRef(id="osm_geofabrik", name="OpenStreetMap", type="recognized_org")


def feat(osm_id, lat, lon, geometry="Point", **tags):
    coords = {"Point": [lon, lat],
              "LineString": [[lon, lat], [lon + .001, lat], [lon, lat + .001], [lon, lat]],
              "MultiPolygon": [[[[lon, lat], [lon + .001, lat], [lon, lat + .001],
                                 [lon, lat]]]]}[geometry]
    return {"type": "Feature", "id": osm_id, "properties": tags,
            "geometry": {"type": geometry, "coordinates": coords}}


def parsed(*features):
    return parse_features({"features": list(features)}, WHEN, RULES)


# ------------------------------------------------------------------ R1: landmark kinds
@pytest.mark.parametrize(("tags", "kind"), [
    ({"amenity": "place_of_worship", "religion": "hindu"}, "temple"),
    ({"amenity": "place_of_worship"}, "temple"),
    ({"amenity": "place_of_worship", "religion": "sikh"}, "gurudwara"),
    ({"amenity": "place_of_worship", "religion": "muslim"}, "mosque"),
    ({"amenity": "place_of_worship", "religion": "christian"}, "church"),
    ({"railway": "station"}, "railway_station"),
    ({"railway": "halt"}, "railway_station"),
    ({"amenity": "bus_station"}, "bus_station"),
    ({"aeroway": "aerodrome"}, "airport"),
    ({"aeroway": "helipad"}, "helipad"),
    ({"natural": "peak"}, "peak"),
    ({"mountain_pass": "yes"}, "pass"),
    ({"natural": "glacier"}, "glacier"),
    ({"natural": "water", "water": "lake"}, "lake"),
    ({"natural": "water"}, "lake"),
    ({"waterway": "waterfall"}, "waterfall"),
    ({"waterway": "dam"}, "dam"),
    ({"natural": "cave_entrance", "tourism": "attraction"}, "cave"),
    ({"leisure": "nature_reserve", "boundary": "national_park"}, "national_park"),
    ({"leisure": "park"}, "park"),
    ({"tourism": "camp_site"}, "campsite"),
    ({"tourism": "viewpoint"}, "viewpoint"),
    ({"historic": "fort"}, "heritage"),
    ({"tourism": "attraction"}, "attraction"),
])
def test_landmarks_get_a_kind_and_are_search_only(tags, kind):
    _, places = parsed(feat("n1", 30.73, 79.07, name="Some Name", **tags))
    assert [(p.kind, p.search_only) for p in places] == [(kind, True)]


def test_towns_and_villages_stay_for_reports_too():
    _, places = parsed(feat("n1", 30.55, 79.56, place="town", name="Joshimath"))
    assert [(p.kind, p.search_only) for p in places] == [("town", False)]


@pytest.mark.parametrize("tags", [
    {"natural": "water", "water": "river"},          # a river polygon: no single point
    {"amenity": "cafe"},                             # not a landmark kind
    {"amenity": "place_of_worship", "name": "Temple"},   # a word, not a name
    {"natural": "glacier", "name": "Glacier"},
    {"aeroway": "helipad", "name": "HELIPAD"},
])
def test_rivers_other_things_and_generic_names_are_skipped(tags):
    tags = {"name": "Some Name", **tags}
    assert parsed(feat("n1", 30.73, 79.07, **tags))[1] == []


def test_hindi_name_is_kept_for_search():
    _, [p] = parsed(feat("n1", 30.74, 79.07, amenity="place_of_worship",
                         name="Kedarnath Mandir", **{"name:hi": "केदारनाथ मंदिर"}))
    assert "केदारनाथ मंदिर" in p.names_lower


# ------------------------------------------------------------------ R2: outline + area copy
def test_a_closed_shape_exported_twice_is_kept_once():
    """osmium writes a closed way as w<id> (outline) AND a<2*id> (area): one hospital, not two."""
    facilities, places = parsed(
        feat("w82889387", 29.38, 79.45, "LineString", natural="water", name="Naini Lake"),
        feat("a165778774", 29.38, 79.45, "MultiPolygon", natural="water", name="Naini Lake"),
        feat("w500", 30.3, 78.0, "LineString", amenity="hospital", name="City Hospital"),
        feat("a1000", 30.3, 78.0, "MultiPolygon", amenity="hospital", name="City Hospital"),
        feat("w77", 30.4, 78.1, "LineString", waterway="dam", name="Asan Barrage"),  # line only
    )
    assert [p.place_key for p in places] == ["osm:a165778774", "osm:w77"]
    assert [f.facility_key for f in facilities] == ["osm:a1000"]


# ------------------------------------------------------------------ import (database)
OSM_FILE = {"type": "FeatureCollection", "features": [
    osm_point("n1", 30.5, 79.5, amenity="place_of_worship", name="Kedar Temple"),  # inside
    osm_point("n2", 28.5, 77.0, amenity="place_of_worship", name="Far Temple"),    # outside
    osm_point("n3", 28.6, 77.2, place="city", name="Delhi"),                       # outside city
    osm_point("n4", 28.6, 77.3, railway="station", name="Anand Vihar"),            # outside
    osm_point("n5", 28.5, 77.5, place="village", name="UP Village"),               # outside
    osm_point("n6", 30.5, 78.5, place="village", name="West Village"),             # inside
]}


@pytest.mark.anyio
async def test_import_keeps_landmarks_and_towns_outside_for_search_only(ctx, loaded,  # noqa: F811
                                                                        tmp_path):
    from cheqworld.geo.osm_import import import_geojson

    path = tmp_path / "osm.geojson"
    path.write_text(json.dumps(OSM_FILE), encoding="utf-8")
    await import_geojson(ctx.engine, path, AS_OF)
    async with ctx.engine.connect() as conn:
        rows = {r.name: (r.kind, r.search_only) for r in await conn.execute(
            select(t.places.c.name, t.places.c.kind, t.places.c.search_only))}
    assert rows == {"Kedar Temple": ("temple", True), "Delhi": ("city", True),
                    "Anand Vihar": ("railway_station", True),
                    "West Village": ("village", False)}


@pytest.mark.anyio
async def test_import_removes_stored_outline_copies(ctx, loaded, tmp_path):  # noqa: F811
    from cheqworld.geo.osm_import import import_geojson

    old = Facility(facility_key="osm:w500", name="City Hospital", kind="hospital",
                   location=GeoPoint.from_latlon(30.3, 78.0), source=OSM)
    async with ctx.engine.begin() as conn:
        await repo.upsert_facilities(conn, [old])
    path = tmp_path / "osm.geojson"
    path.write_text(json.dumps({"features": [
        feat("a1000", 30.3, 78.0, "MultiPolygon", amenity="hospital", name="City Hospital"),
        feat("w501", 30.31, 78.0, "LineString", amenity="clinic", name="Line Clinic")]}),
        encoding="utf-8")
    result = await import_geojson(ctx.engine, path, AS_OF)
    async with ctx.engine.connect() as conn:
        keys = sorted((await conn.execute(select(t.facilities.c.facility_key))).scalars())
    assert keys == ["osm:a1000", "osm:w501"] and result["outline_copies_removed"] == 1


# ------------------------------------------------------------------ reports never use landmarks
@pytest.mark.anyio
async def test_a_report_is_never_placed_on_a_search_only_place(ctx):  # noqa: F811
    from cheqworld.ingestion.location import resolve_location
    from cheqworld.schemas.records import RawItem

    temple = Place(place_key="osm:n9", name="Badrinath Temple", kind="temple",
                   names_lower=["badrinath temple"], search_only=True,
                   location=GeoPoint.from_latlon(30.744, 79.491), source=OSM)
    async with ctx.engine.begin() as conn:
        await repo.upsert_places(conn, [temple])
        raw = RawItem.model_validate({
            "source": {"id": "app", "name": "App", "type": "user_report"},
            "report_type": "text", "original_text": "Road blocked near Badrinath Temple",
            "timestamps": {"received_at": datetime.now(UTC).isoformat()}, "content_hash": "x"})
        loc = await resolve_location(conn, raw, raw.original_text, mock_mode=False)
        assert loc.quality == "missing" and loc.point is None
        # control (review 16 Dec): the same place NOT search-only is matched
        await repo.upsert_places(conn, [temple.model_copy(update={"search_only": False})])
        loc = await resolve_location(conn, raw, raw.original_text, mock_mode=False)
    assert loc.quality == "approximate" and loc.point is not None


# ------------------------------------------------------------------ search
def place(key, name, kind, lat, lon, district=None, search_only=False, alt=()):
    return Place(place_key=f"osm:{key}", name=name, alt_names=list(alt),
                 names_lower=sorted({n.casefold() for n in [name, *alt]}), kind=kind,
                 location=GeoPoint.from_latlon(lat, lon), district=district, source=OSM,
                 search_only=search_only)


def hospital(key, name, lat, lon, kind="hospital"):
    return Facility(facility_key=f"osm:{key}", name=name, kind=kind,
                    location=GeoPoint.from_latlon(lat, lon), source=OSM)


@pytest.fixture
def seeded(settings):
    places = [
        place(1, "Kedarnath", "town", 30.735, 79.067, "Rudraprayag"),
        place(2, "Kedarnath Mandir", "temple", 30.7352, 79.0669, "Rudraprayag",
              search_only=True),
        place(3, "Naini Lake", "lake", 29.38, 79.45, "Nainital", search_only=True,
              alt=("नैनी झील",)),
        place(4, "Phata", "hamlet", 30.58, 79.03, "Rudraprayag"),
        place(5, "Delhi", "city", 28.6, 77.2, None, search_only=True),
    ]
    facilities = [
        hospital("h1", "City Hospital", 30.30, 78.00),
        hospital("h2", "City Hospital", 30.3003, 78.0002),     # 37 m away: the same hospital
        hospital("h3", "City Hospital", 30.40, 78.10),         # 14 km away: another one
        hospital("h4", "Phata", 30.5805, 79.0305, kind="clinic"),   # clinic named after it
    ]

    async def seed(conn):
        await repo.upsert_places(conn, places)
        await repo.upsert_facilities(conn, facilities)
    asyncio.run(run(settings, seed))
    return settings


def search(settings, q):
    with TestClient(create_app(settings)) as client:
        return client.get("/v1/places/search", params={"q": q}).json()["results"]


def test_landmarks_are_found_with_their_kind(seeded):
    assert [(r["name"], r["kind"]) for r in search(seeded, "naini lake")] == [
        ("Naini Lake", "lake")]
    assert search(seeded, "नैनी झील")[0]["name"] == "Naini Lake"


def test_town_comes_before_its_temple(seeded):
    assert [r["name"] for r in search(seeded, "kedarnath")] == ["Kedarnath", "Kedarnath Mandir"]


def test_places_outside_uttarakhand_are_found_for_trips(seeded):
    assert search(seeded, "delhi")[0]["name"] == "Delhi"


def test_the_same_place_twice_is_shown_once(seeded):
    found = [(r["name"], r["kind"]) for r in search(seeded, "city hospital")]
    assert found == [("City Hospital", "hospital"), ("City Hospital", "hospital")]  # 14 km apart


def test_same_name_but_a_different_kind_is_kept(seeded):
    assert sorted(r["kind"] for r in search(seeded, "phata")) == ["clinic", "hamlet"]


@pytest.mark.anyio
async def test_alert_titles_never_name_a_search_only_place(ctx):  # noqa: F811
    """'Fire near Saharanpur' must not come from a town loaded only for trip search."""
    from cheqworld.fast_alerts.places import nearest_place

    outside = Place(place_key="osm:n8", name="Saharanpur", kind="city", search_only=True,
                    names_lower=["saharanpur"], location=GeoPoint.from_latlon(29.97, 77.55),
                    source=OSM)
    async with ctx.engine.begin() as conn:
        await repo.upsert_places(conn, [outside])
        assert await nearest_place(conn, GeoPoint.from_latlon(29.98, 77.56)) is None


# ------------------------------------------------------------------ review fixes (16 Dec 2026)
def test_villages_outside_uttarakhand_are_not_even_parsed():
    """Review #3: without state boundaries every village in the big search box would be stored
    (15,794 of them); outside the Uttarakhand box only `outside_kinds` are kept."""
    _, places = parsed(feat("n1", 28.6, 77.25, place="village", name="Delhi Village"),
                       feat("n2", 28.6, 77.2, place="city", name="Delhi"),
                       feat("n3", 28.6, 77.21, amenity="place_of_worship", name="Delhi Temple"))
    assert [(p.name, p.search_only) for p in places] == [("Delhi", True)]


@pytest.mark.anyio
async def test_an_outline_copy_a_report_uses_is_kept(ctx, loaded, tmp_path):  # noqa: F811
    """Review #2: a stored outline place that a report's place candidates point to stays; an
    unused one is removed. Other keys (osm:n.., mock:..) never break the cleanup."""
    from cheqworld.core.enums import ReportType
    from cheqworld.geo.osm_import import import_geojson
    from cheqworld.ingestion.pipeline import ingest
    from cheqworld.schemas.common import Timestamps
    from cheqworld.schemas.records import RawItem

    used = place("w600", "Testgaon", "village", 30.5, 78.5)
    unused = place("w601", "Othergaon", "village", 30.6, 78.6)
    node = place("n7", "Nodegaon", "village", 30.7, 78.7)
    async with ctx.engine.begin() as conn:
        await repo.upsert_places(conn, [used, unused, node])
    now = datetime.now(UTC)
    await ingest(ctx, RawItem(source=SourceRef(id="app", name="App", type="user_report"),
                              report_type=ReportType.TEXT, content_hash="t1",
                              original_text="Landslide in Testgaon, road blocked",
                              timestamps=Timestamps(received_at=now)))
    path = tmp_path / "osm.geojson"
    path.write_text(json.dumps({"features": [
        feat("a1200", 30.5, 78.5, "MultiPolygon", place="village", name="Testgaon"),
        feat("a1202", 30.6, 78.6, "MultiPolygon", place="village", name="Othergaon")]}),
        encoding="utf-8")
    result = await import_geojson(ctx.engine, path, AS_OF)
    async with ctx.engine.connect() as conn:
        keys = sorted((await conn.execute(select(t.places.c.place_key))).scalars())
        linked = (await conn.execute(select(t.event_place_candidates.c.place_id))).scalars().all()
    assert keys == ["osm:a1200", "osm:a1202", "osm:n7", "osm:w600"]
    assert linked and result["outline_copies_removed"] == 1


def test_towns_are_not_lost_behind_many_landmarks(seeded, monkeypatch):
    """Review #5: only the best CANDIDATES rows are ranked; among equally good matches the ones
    for reports (towns, villages) come before search-only landmarks."""
    from cheqworld.journeys import places as search_module

    monkeypatch.setattr(search_module, "CANDIDATES", 1)
    assert [r["name"] for r in search(seeded, "kedarnath")] == ["Kedarnath"]
