"""Severity suggestion and the transparent risk score (Part A, approved by Omar 19 Nov 2026).
Rules suggest a level; the score is the sum of listed factors; never "safe" or "clear"."""

import pytest

from cheqworld.alerts import risk_score, severity


@pytest.mark.parametrize("cats, text, level", [
    (["landslide"], "Landslide near Joshimath", "high"),
    (["landslide", "medical_emergency"], "Landslide, people hurt", "critical"),
    (["landslide"], "Malba gira, 3 log fanse hain", "critical"),
    (["flood"], "बाढ़ में दो लोग लापता", "critical"),
    (["heavy_rain"], "Heavy rain since morning", "moderate"),
    (["fog"], "Dense fog on the bypass", "moderate"),
    (["other"], "Something odd", "low"),
    ([], "No idea", "low"),
    (["road_blockage", "landslide"], "Road blocked by landslide", "high"),
])
def test_suggest_for_report(rules, cats, text, level):
    assert severity.suggest_for_report(rules, cats, text) == level


def test_casualty_words_match_whole_words_only(rules):
    # "dead" inside "deadline" is not a casualty word.
    assert severity.suggest_for_report(rules, ["heavy_rain"], "deadline for road repair") \
        == "moderate"


def test_main_category(rules):
    assert severity.main_category(rules, ["road_blockage", "landslide"]) == "landslide"
    assert severity.main_category(rules, ["heavy_rain", "road_blockage"]) == "heavy_rain"
    assert severity.main_category(rules, []) is None


@pytest.mark.parametrize("cap, level", [("Extreme", "critical"), ("Severe", "high"),
                                        ("Moderate", "moderate"), ("Minor", "low"),
                                        (None, "low"), ("Weird", "low")])
def test_for_cap(rules, cap, level):
    assert severity.for_cap(rules, cap) == level


@pytest.mark.parametrize("mag, level", [(6.1, "critical"), (5.0, "high"), (4.2, "moderate"),
                                        (3.0, "low"), (None, "low")])
def test_for_earthquake(rules, mag, level):
    assert severity.for_earthquake(rules, mag) == level


def test_for_satellite_and_names(rules):
    assert severity.for_satellite(rules) == "moderate"
    assert severity.level_name(rules, "critical", "en") == "Critical"
    assert severity.level_name(rules, "critical", "hi") == "अति गंभीर"


def _points(r):
    return [x["points"] for x in r["reasons"]]


def test_risk_high_unverified_one_person(rules):
    r = risk_score.risk(rules, severity="high", verified=False, official=False, people=1,
                        unconfirmed_hours=0, timing="LIVE")
    # 3 colours (Omar 15 Dec 2026): green 0-24, orange 25-59, red 60-100
    assert (r["score"], r["band"], r["band_name"]) == (50, "orange", "Moderate risk")
    assert _points(r) == [60, -10]
    assert r["reasons"][0]["text"] == "High severity"


def test_risk_high_verified(rules):
    r = risk_score.risk(rules, severity="high", verified=True, official=False, people=1,
                        unconfirmed_hours=0, timing="LIVE")
    assert (r["score"], r["band"], r["band_name"]) == (70, "red", "High risk")
    assert _points(r) == [60, 10]


def test_risk_clamped_at_100(rules):
    r = risk_score.risk(rules, severity="critical", verified=True, official=True, people=1,
                        unconfirmed_hours=0, timing="LIVE")
    assert (r["score"], r["band"]) == (100, "red") and _points(r) == [80, 10, 10]


def test_risk_more_people_and_unconfirmed(rules):
    r = risk_score.risk(rules, severity="high", verified=False, official=False, people=4,
                        unconfirmed_hours=4, timing="LIVE")
    assert r["score"] == 67 and _points(r) == [60, 12, -5]
    assert r["reasons"][1]["text"] == "Reported by 3 more people"
    assert r["reasons"][2]["text"] == "Still unconfirmed after 4 hours"


def test_risk_two_people_no_single_person_penalty(rules):
    r = risk_score.risk(rules, severity="moderate", verified=False, official=False, people=2,
                        unconfirmed_hours=0, timing="LIVE")
    assert r["score"] == 39 and _points(r) == [35, 4] and r["band"] == "orange"


def test_risk_low_post_clamped_at_0(rules):
    r = risk_score.risk(rules, severity="low", verified=False, official=False, people=1,
                        unconfirmed_hours=0, timing="POST")
    assert (r["score"], r["band"], r["band_name"]) == (0, "green", "Low risk")
    assert _points(r) == [15, -10, -20]


def test_risk_in_hindi(rules):
    en = risk_score.risk(rules, severity="high", verified=False, official=False, people=2,
                         unconfirmed_hours=5, timing="LIVE")
    hi = risk_score.risk(rules, severity="high", verified=False, official=False, people=2,
                         unconfirmed_hours=5, timing="LIVE", lang="hi")
    assert hi["score"] == en["score"]
    # fix G (14 Dec 2026): same words as severity; score 59 = orange since the 3 colours (15 Dec)
    assert hi["band_name"] == "मध्यम जोखिम"
    assert hi["reasons"][0]["text"] == "गंभीरता: गंभीर"
    for a, b in zip(en["reasons"], hi["reasons"], strict=True):
        assert a["text"] != b["text"] and b["text"].strip()


@pytest.mark.parametrize("lang", ["en", "hi"])
def test_never_says_safe_or_clear(rules, lang):
    for level in severity.LEVELS:
        for verified in (True, False):
            for timing in ("LIVE", "POST"):
                r = risk_score.risk(rules, severity=level, verified=verified, official=False,
                                    people=1, unconfirmed_hours=0, timing=timing, lang=lang)
                words = " ".join([r["band_name"]] + [x["text"] for x in r["reasons"]]).lower()
                assert "safe" not in words and "clear" not in words
                assert "सुरक्षित" not in words
