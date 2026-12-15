"""Affected areas (Omar 15 Dec 2026): a big calamity must show the area it affects, not one dot.
Official district warnings -> the warned districts; every other alert -> a circle sized by its
hazard and severity (config/alert_rules.yaml `affected_area`)."""

import pytest

from cheqworld.alerts.areas import affected_area, district_area
from cheqworld.config import Settings
from cheqworld.config_files import load_alert_rules


@pytest.fixture(scope="module")
def rules():
    return load_alert_rules(Settings(_env_file=None).config_dir)


def item(cats, level, point=True):
    return {"categories": cats, "severity": {"level": level},
            "location": {"type": "Point", "coordinates": [79.5, 30.5]} if point else None}


def test_circle_is_sized_by_hazard_and_severity(rules):
    cfg = rules.raw["affected_area"]
    flood = affected_area(item(["flood"], "moderate"), rules)
    assert flood == {"type": "circle", "radius_m": cfg["radius_km"]["flood"] * 1000}
    big = affected_area(item(["flood"], "critical"), rules)
    assert big["radius_m"] == pytest.approx(flood["radius_m"] * cfg["severity_factor"]["critical"])
    slide = affected_area(item(["landslide", "road_blockage"], "moderate"), rules)
    assert slide["radius_m"] < flood["radius_m"]          # the leading category decides


def test_unknown_hazard_uses_the_default_and_no_point_no_circle(rules):
    cfg = rules.raw["affected_area"]
    assert affected_area(item(["wildlife_attack"], "moderate"), rules)["radius_m"] == \
        cfg.get("radius_km", {}).get("wildlife_attack", cfg["default_km"]) * 1000
    assert affected_area(item(["flood"], "high", point=False), rules) is None


def test_a_district_warning_covers_the_district():
    assert district_area("Almora") == {"type": "districts", "districts": ["Almora"]}
    assert district_area(None) is None
