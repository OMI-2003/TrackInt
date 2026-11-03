from datetime import UTC, datetime

from cheqworld.core.geo import haversine_m, in_bbox, point_to_polyline_m
from cheqworld.geo.facilities import rank_facilities
from cheqworld.geo.osm_import import facility_kind, parse_features
from cheqworld.geo.routing import flag_hazards
from cheqworld.ingestion.dedupe import best_near_duplicate
from cheqworld.ingestion.location import match_places


def test_haversine_dehradun_rishikesh():
    d = haversine_m(30.3165, 78.0322, 30.0869, 78.2676)
    assert 33_000 < d < 36_000


def test_bbox():
    assert in_bbox(30.3, 78.0)
    assert not in_bbox(28.6, 77.2)  # Delhi


def test_point_to_polyline():
    line = [[78.0, 30.0], [78.1, 30.0]]
    assert point_to_polyline_m(30.0, 78.05, line) < 1
    assert 1_000 < point_to_polyline_m(30.01, 78.05, line) < 1_200


def test_flag_hazards_within_buffer():
    line = [[78.0, 30.0], [78.1, 30.0]]
    hazards = [{"id": "near", "point": {"coordinates": [78.05, 30.005]}},
               {"id": "far", "point": {"coordinates": [78.05, 30.2]}}]
    assert [h["id"] for h in flag_hazards(line, hazards, 2_000)] == ["near"]


def test_rank_facilities_kind_then_distance_then_verified():
    rows = [
        {"_id": 1, "kind": "police", "distance_m": 100},
        {"_id": 2, "kind": "hospital", "distance_m": 900},
        {"_id": 3, "kind": "hospital", "distance_m": 700, "verified_attributes": ["phone"]},
        {"_id": 4, "kind": "hospital", "distance_m": 600},
    ]
    ranked = rank_facilities(rows, ["hospital", "police"])
    # Hospitals first; all three are in the 500-1000 m band, so the verified one leads.
    assert [r["_id"] for r in ranked] == [3, 4, 2, 1]
    assert all("rank_reason" in r for r in ranked)


def test_osm_kind_mapping():
    assert facility_kind({"amenity": "hospital"}) == "hospital"
    assert facility_kind({"emergency": "assembly_point"}) == "assembly_point"
    assert facility_kind({"amenity": "cafe"}) is None


def test_parse_features_filters_and_maps():
    data = {"features": [
        {"id": "node/1", "geometry": {"type": "Point", "coordinates": [78.03, 30.31]},
         "properties": {"amenity": "hospital", "name": "Test Hospital", "name:hi": "टेस्ट"}},
        {"id": "node/2", "geometry": {"type": "Point", "coordinates": [77.2, 28.6]},
         "properties": {"amenity": "hospital", "name": "Outside"}},
        {"id": "node/3", "geometry": {"type": "Point", "coordinates": [79.56, 30.55]},
         "properties": {"place": "town", "name": "Joshimath", "name:hi": "जोशीमठ"}},
    ]}
    facilities, places = parse_features(data, datetime(2026, 11, 3, tzinfo=UTC))
    assert [f.name for f in facilities] == ["Test Hospital"]
    assert facilities[0].osm_id == "node/1" and facilities[0].source.licence == "ODbL-1.0"
    assert "joshimath" in places[0].names_lower and len(places[0].names_lower) == 2


def test_match_places_hindi_and_english():
    places = [
        {"_id": "a", "name": "Joshimath", "names_lower": ["joshimath", "जोशीमठ"],
         "location": {"type": "Point", "coordinates": [79.565, 30.555]}},
        {"_id": "b", "name": "Almora", "names_lower": ["almora"],
         "location": {"type": "Point", "coordinates": [79.659, 29.597]}},
    ]
    assert [p.name for p in match_places("जोशीमठ में भूस्खलन", places)] == ["Joshimath"]
    assert [p.name for p in match_places("smoke above ALMORA", places)] == ["Almora"]
    assert match_places("Almoral", places) == []  # word boundary


def test_best_near_duplicate():
    cands = [{"_id": "e1", "text": {"cleaned": "Landslide blocks highway near Joshimath"}},
             {"_id": "e2", "text": {"cleaned": "Forest fire above Almora"}}]
    match = best_near_duplicate("Landslide blocks highway near Joshimath!", cands, 0.85)
    assert match and match[0] == "e1"
    assert best_near_duplicate("Bridge damaged in Pithoragarh", cands, 0.85) is None
