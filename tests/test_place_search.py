"""Place search for the journey planner (2 Dec 2026): GET /v1/places/search finds villages,
towns and facilities by English, Hindi or a misspelt name, offline, from our own data."""

import asyncio

import pytest
from apiutil import run_db as run
from fastapi.testclient import TestClient

from cheqworld.db import repo
from cheqworld.main import create_app
from cheqworld.schemas.common import GeoPoint, SourceRef
from cheqworld.schemas.records import Facility, Place

OSM = SourceRef(id="osm_geofabrik", name="OpenStreetMap", type="recognized_org")


def place(key, name, kind, lat, lon, district, alt=(), mock=False):
    names = [name, *alt]
    return Place(place_key=f"osm:{key}", name=name, alt_names=list(alt),
                 names_lower=sorted({n.casefold() for n in names}), kind=kind,
                 location=GeoPoint.from_latlon(lat, lon), district=district, source=OSM,
                 is_mock=mock)


@pytest.fixture
def seeded(settings):
    places = [
        place(1, "Joshīmath", "town", 30.555, 79.565, "Chamoli",
              alt=("जोशीमठ", "Joshimath", "Jyotirmath")),
        place(2, "Joshi Gaon", "hamlet", 29.6, 79.6, "Almora"),
        place(3, "Rishikesh", "town", 30.109, 78.292, "Dehradun", alt=("ऋषिकेश",)),
        place(4, "Rishikesh", "hamlet", 29.9, 79.9, "Almora"),
        place(5, "Mocktown", "town", 30.0, 79.0, "Chamoli", mock=True),
    ]
    hospital = Facility(facility_key="osm:h1", name="AIIMS Rishikesh", kind="hospital",
                        location=GeoPoint.from_latlon(30.07, 78.29), source=OSM)

    async def seed(conn):
        await repo.upsert_places(conn, places)
        await repo.upsert_facilities(conn, [hospital])
    asyncio.run(run(settings, seed))
    return settings


def search(settings, q, **params):
    with TestClient(create_app(settings)) as client:
        return client.get("/v1/places/search", params={"q": q, **params})


def names(res):
    return [r["name"] for r in res.json()["results"]]


@pytest.mark.parametrize("q", ["joshimath", "Jyotirmath", "जोशीमठ", "Joshīmath", "JOSHIMATH"])
def test_every_spelling_finds_joshimath_first(seeded, q):
    res = search(seeded, q)
    assert res.status_code == 200
    first = res.json()["results"][0]
    assert first["name"] == "Joshīmath" and first["name_hi"] == "जोशीमठ"
    assert first["kind"] == "town" and first["district"] == "Chamoli"
    assert first["point"] == {"lat": pytest.approx(30.555), "lon": pytest.approx(79.565)}


def test_a_small_typo_still_finds_it(seeded):
    assert names(search(seeded, "josimath"))[0] == "Joshīmath"


def test_prefix_works_and_exact_beats_prefix(seeded):
    assert {"Joshi Gaon", "Joshīmath"} <= set(names(search(seeded, "joshi")))
    assert names(search(seeded, "joshi gaon"))[0] == "Joshi Gaon"


def test_same_name_bigger_place_first(seeded):
    results = search(seeded, "rishikesh").json()["results"]
    towns = [r for r in results if r["name"] == "Rishikesh"]
    assert [r["kind"] for r in towns] == ["town", "hamlet"]


def test_facilities_are_found(seeded):
    results = search(seeded, "aiims").json()["results"]
    assert results[0]["name"] == "AIIMS Rishikesh" and results[0]["kind"] == "hospital"
    assert results[0]["district"] == "Dehradun" or results[0]["district"] is None


def test_mock_places_hidden_without_mock_mode(seeded):
    assert "Mocktown" not in names(search(seeded, "mocktown"))


def test_answer_has_attribution_and_no_internal_fields(seeded):
    body = search(seeded, "rishikesh").json()
    assert "OpenStreetMap" in body["attribution"]
    assert set(body["results"][0]) == {"id", "name", "name_hi", "kind", "district", "point",
                                       "source"}


@pytest.mark.parametrize("q", ["j", "x" * 61])
def test_too_short_or_too_long_is_refused(seeded, q):
    assert search(seeded, q).status_code == 422


def test_limit(seeded):
    assert len(search(seeded, "rishikesh", limit=1).json()["results"]) == 1


def test_full_match_is_not_lost_among_many_similar_names(settings):
    """'ram' starts hundreds of hamlet names; the exact 'Ramnagar' must still come first."""
    many = [place(1000 + i, f"Ramgaon {i}", "hamlet", 29.5, 79.0, "Almora") for i in range(400)]
    many.append(place(99, "Ramnagar", "town", 29.39, 79.13, "Nainital"))
    asyncio.run(run(settings, lambda c: repo.upsert_places(c, many)))
    assert names(search(settings, "ramnagar"))[0] == "Ramnagar"
