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
    assert r.time_factor_hill == (1.3, 1.8) and r.time_factor_plains == (1.0, 1.2)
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
    r = rules()
    for low, high in (r.time_factor_hill, r.time_factor_plains):
        assert 1.0 <= low <= high
