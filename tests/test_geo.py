from datetime import UTC, datetime

from cheqworld.core.geo import haversine_m, in_bbox, point_to_polyline_m
from cheqworld.geo.facilities import rank_facilities
from cheqworld.geo.osm_import import facility_kind, parse_features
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


def test_rank_facilities_kind_then_distance_then_verified():
    rows = [
        {"id": 1, "kind": "police", "distance_m": 100},
        {"id": 2, "kind": "hospital", "distance_m": 900},
        {"id": 3, "kind": "hospital", "distance_m": 700, "verified_attributes": ["phone"]},
        {"id": 4, "kind": "hospital", "distance_m": 600},
    ]
    ranked = rank_facilities(rows, ["hospital", "police"])
    # Hospitals first; all three are in the 500-1000 m band, so the verified one leads.
    assert [r["id"] for r in ranked] == [3, 4, 2, 1]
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
    assert facilities[0].facility_key == "osm:node/1" and places[0].place_key == "osm:node/3"
    assert "joshimath" in places[0].names_lower and len(places[0].names_lower) == 2


def test_match_places_hindi_and_english():
    places = [
        {"id": "a", "name": "Joshimath", "names_lower": ["joshimath", "जोशीमठ"],
         "location": {"type": "Point", "coordinates": [79.565, 30.555]}},
        {"id": "b", "name": "Almora", "names_lower": ["almora"],
         "location": {"type": "Point", "coordinates": [79.659, 29.597]}},
    ]
    assert [p.name for p in match_places("जोशीमठ में भूस्खलन", places)] == ["Joshimath"]
    assert [p.name for p in match_places("smoke above ALMORA", places)] == ["Almora"]
    assert match_places("Almoral", places) == []  # word boundary


def test_best_near_duplicate():
    cands = [{"id": "e1", "text_cleaned": "Landslide blocks highway near Joshimath"},
             {"id": "e2", "text_cleaned": "Forest fire above Almora"}]
    match = best_near_duplicate("Landslide blocks highway near Joshimath!", cands, 0.85)
    assert match and match[0] == "e1"
    assert best_near_duplicate("Bridge damaged in Pithoragarh", cands, 0.85) is None


# Place matching fixes (Omar, 18 Nov 2026): everyday words are not places; bigger places win.
def _p(pid, name, kind, lat=30.0, lon=78.0, alt=(), district="X"):
    names = [name.casefold(), *[a for a in alt]]
    return {"id": pid, "name": name, "names_lower": names, "kind": kind,
            "location": {"type": "Point", "coordinates": [lon, lat]}, "district": district}


RISHIKESH = _p("r", "Rishikesh", "town", 30.109, 78.292, district="Dehradun")
GHAT = _p("g", "Ghat", "village", 29.5, 80.126, district="Champawat")
MAT = _p("m", "Mat", "hamlet", 29.64, 79.67, district="Almora")
GAYA = _p("y", "Gaya", "hamlet", 29.93, 79.24, district="Almora")
RAIN = _p("n", "Rain", "village", 30.2, 78.9)
DEHRADUN = _p("d", "Dehradun", "city", 30.326, 78.044, district="Dehradun")
HALDWANI_HAMLET = _p("h2", "Haldwani", "hamlet", 29.85, 80.19, district="Pithoragarh")


def _rules():
    from cheqworld.config import PROJECT_ROOT
    from cheqworld.config_files import load_place_rules
    return load_place_rules(PROJECT_ROOT / "config")


def names(text, places):
    return sorted(p.name for p in match_places(text, places, _rules()))


def test_ignore_word_alone_is_not_a_place():
    assert names("Flood near the ghat, do not go", [GHAT]) == []
    assert names("Heavy rain expected tomorrow", [RAIN]) == []


def test_ignore_words_hindi():
    hindi_band = _p("b", "Band", "hamlet", alt=("बंद",))
    assert names("सड़क बंद है", [hindi_band]) == []


def test_longer_names_still_match():
    nainital = _p("nt", "Nainital", "town", alt=("नैनीताल",))
    assert names("Landslide near Nainital", [nainital]) == ["Nainital"]
    assert names("नैनीताल में बारिश", [nainital]) == ["Nainital"]


def test_town_beats_hamlet():
    assert names("Rishikesh mein pani bahut badh gaya hai, ghat par mat jao",
                 [RISHIKESH, GHAT, MAT, GAYA]) == ["Rishikesh"]
    haldwani_city = _p("h1", "Haldwani", "city", 29.214, 79.528, district="Nainital")
    assert names("Bus accident near Haldwani", [haldwani_city, HALDWANI_HAMLET]) == ["Haldwani"]


def test_two_towns_stay_ambiguous():
    assert names("Something happened near Rishikesh and Dehradun",
                 [RISHIKESH, DEHRADUN]) == ["Dehradun", "Rishikesh"]


def test_without_rules_nothing_changes():
    assert sorted(p.name for p in match_places("ghat", [GHAT])) == ["Ghat"]



def test_village_in_named_district_stays_for_the_moderator():
    """Review 18 Nov: 'Dharali village in Uttarkashi district' must not jump to Uttarkashi town
    (48 km away); the village is in the town's district, so both stay (place unclear)."""
    uttarkashi = _p("u", "Uttarkashi", "town", 30.727, 78.435, district="Uttarkashi")
    dharali = _p("dh", "Dharali", "village", 31.04, 78.79, district="Uttarkashi")
    assert names("Flash flood at Dharali village in Uttarkashi district",
                 [uttarkashi, dharali]) == ["Dharali", "Uttarkashi"]


def test_more_everyday_words_ignored():
    road_closed = _p("rc", "Road Closed", "locality", district="Tehri Garhwal")
    gira = _p("gi", "Gira", "hamlet", district="Chamoli")
    nala = _p("na", "Nala", "hamlet", district="Almora")
    assert names("Road closed near the ghat", [road_closed]) == []
    assert names("Ghar gira, bahut barish", [gira]) == []
    assert names("Nala overflowing near school", [nala]) == []


def test_longest_name_wins():
    """'Har ki Pauri' (a ghat in Haridwar) must not also match the town Pauri, 62 km away."""
    har_ki_pauri = _p("hkp", "Har Ki Pauri", "suburb", 29.956, 78.171, district="Haridwar")
    pauri = _p("pa", "Pauri", "town", 30.152, 78.78, district="Pauri Garhwal")
    haridwar = _p("hw", "Haridwar", "town", 29.945, 78.164, district="Haridwar")
    assert names("Crowd at Har ki Pauri ghat, Haridwar",
                 [har_ki_pauri, pauri, haridwar]) == ["Har Ki Pauri", "Haridwar"]


def test_short_name_also_mentioned_on_its_own_is_kept():
    """Review 18 Nov: 'between Haldwani and Chhoti Haldwani' names BOTH places."""
    haldwani = _p("h1", "Haldwani", "city", 29.214, 79.528, district="Nainital")
    chhoti = _p("ch", "Chhoti Haldwani", "village", 29.3, 79.4, district="Nainital")
    assert names("Road cut between Haldwani and Chhoti Haldwani",
                 [haldwani, chhoti]) == ["Chhoti Haldwani", "Haldwani"]
    assert names("Flood in Chhoti Haldwani", [haldwani, chhoti]) == ["Chhoti Haldwani"]
