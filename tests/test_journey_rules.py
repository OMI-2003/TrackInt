"""Journey planner rules (config/routing.yaml, 2 Dec 2026): what makes a route go around,
how far, travel-time factors and the EN/HI texts."""

from cheqworld.config import Settings
from cheqworld.config_files import load_routing_rules, load_taxonomy


def rules():
    return load_routing_rules(Settings(_env_file=None).config_dir)


def test_defaults_load():
    r = rules()
    assert r.route_around == {"road_blockage": 500, "landslide": 500, "flood": 500,
                              "cloudburst": 500, "dam_break": 500, "snow_avalanche": 500}
    assert r.rounding_margin_m == 1000
    assert "Chamoli" in r.hill_districts and "Haridwar" not in r.hill_districts
    assert r.modes["car"].time_factor_hill == (1.3, 1.8)
    assert r.modes["car"].time_factor_plains == (1.0, 1.2)
    assert r.max_exclude_perimeter_m >= 100_000


def test_route_around_categories_exist_in_the_taxonomy():
    taxonomy = load_taxonomy(Settings(_env_file=None).config_dir)
    known = {c.id for c in taxonomy.categories}
    assert set(rules().route_around) <= known


def test_every_text_has_english_and_hindi():
    for key, pair in rules().texts.items():
        assert pair.get("en") and pair.get("hi"), key


def test_notice_never_promises_safety():
    notice = rules().texts["notice"]
    assert "112" in notice["en"] and "112" in notice["hi"]
    assert "safe route" not in notice["en"].lower()
    assert "does not mean" in notice["en"]


def test_factor_ranges_are_ordered():
    for name in ("car", "bike"):
        m = rules().modes[name]
        for low, high in (m.time_factor_hill, m.time_factor_plains):
            assert 1.0 <= low <= high


def test_three_travel_modes():
    """Omar 16 Dec 2026: "for now just keep walk, bike or car". Bike = motorbike / scooter."""
    modes = rules().modes
    assert {k: m.costing for k, m in modes.items()} == {
        "car": "auto", "bike": "motorcycle", "walk": "pedestrian"}
    walk = modes["walk"]
    assert walk.time_factor_hill is None
    for slow, fast in (walk.speed_kmh_hill, walk.speed_kmh_plains):
        assert 0 < slow <= fast <= 6
    assert walk.speed_kmh_hill[1] <= walk.speed_kmh_plains[0]       # hills are slower
    assert walk.max_km and modes["car"].max_km is None


def test_fewer_hazards_settings():
    f = rules().fewer_hazards
    assert f.max_extra_time >= 1.5 and f.blocking_extra > max(f.weights.values())
    # a moderator-confirmed report weighs more than an UNVERIFIED one, and news least
    assert f.weights["moderated_incident"] > f.weights["unverified_report"] > f.weights["news"]
    assert f.severity["critical"] > f.severity["high"] > f.severity["moderate"] > \
        f.severity["low"] > 0
    assert set(f.avoid_source_kinds) == {"satellite_fire"}


def test_route_names_never_say_safe():
    for key in ("fastest", "fewer_hazards", "fastest_fewest", "why_fewer", "why_avoids"):
        assert "safe" not in rules().texts[key]["en"].lower()
        assert "सुरक्षित" not in rules().texts[key]["hi"]


def test_verified_feed_item_weighs_more():
    """Omar 16 Dec 2026: Verified alerts (official, measured, 2 sources) weigh more on the
    fewest-known-hazards route than UNVERIFIED feed items; a moderator's alert is unchanged."""
    from cheqworld.journeys.hazards import hazard_from_item
    from cheqworld.journeys.service import _weight

    r = rules()
    assert r.fewer_hazards.verified_factor == 1.5

    def item(kind, source_kind, verification):
        return {"kind": kind, "id": "x", "source_kind": source_kind, "categories": ["fire"],
                "location": {"type": "Point", "coordinates": [79.5, 30.5]},
                "severity": {"level": "moderate"}, "verification": verification}

    fire = hazard_from_item(item("api_suggestion", "satellite_fire", "unverified"), r)
    backed = hazard_from_item(item("api_suggestion", "satellite_fire", "verified"), r)
    assert (fire.verified, backed.verified) == (False, True)
    assert _weight(fire, r.fewer_hazards) == 1.0
    assert _weight(backed, r.fewer_hazards) == 1.5
    incident = hazard_from_item(item("moderated_incident", None, "verified"), r)
    assert _weight(incident, r.fewer_hazards) == 3.0
