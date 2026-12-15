"""Part A config (approved by Omar 19 Nov 2026): switch, 8 topics, severity defaults, risk
bands and English + Hindi texts in config/alert_rules.yaml and config/taxonomy.yaml."""

from cheqworld.alerts.i18n import LANGS, pick
from cheqworld.config import Settings

TOPICS = {"weather", "land", "fire", "traffic", "infrastructure", "health", "security", "other"}
LEVELS = ("low", "moderate", "high", "critical")


def test_every_category_has_a_known_topic(taxonomy):
    assert {t.id for t in taxonomy.topics} == TOPICS
    for c in taxonomy.categories:
        assert taxonomy.topic_of(c.id) in TOPICS, c.id
    assert taxonomy.topic_of(taxonomy.fallback) == "other"


def test_fog_is_weather(taxonomy):
    fog = taxonomy.get("fog")
    assert fog is not None and not fog.high_impact
    assert taxonomy.topic_of("fog") == "weather"
    assert "dense fog" in fog.keywords_en and "कोहरा" in fog.keywords_hi


def test_topic_of_unknown_is_other(taxonomy):
    assert taxonomy.topic_of("no_such_category") == "other"


def test_severity_defaults_cover_every_category(rules, taxonomy):
    defaults = rules.severity["defaults"]
    assert set(defaults) == set(LEVELS)
    seen = [cid for level in LEVELS for cid in defaults[level]]
    assert sorted(seen) == sorted({c.id for c in taxonomy.categories} | {taxonomy.fallback})
    assert "landslide" in defaults["high"] and "fog" in defaults["moderate"]


def _texts(node):
    if isinstance(node, dict) and set(node) >= {"en", "hi"}:
        yield node
    elif isinstance(node, dict):
        for v in node.values():
            yield from _texts(v)
    elif isinstance(node, list):
        for v in node:
            yield from _texts(v)


def test_every_text_has_en_and_hi(rules, taxonomy):
    groups = [rules.unverified["timeline_texts"], rules.unverified["gone_text"],
              rules.basis_chips, rules.risk_score["reason_texts"], rules.risk_score["bands"],
              rules.severity["names"]]
    found = [t for g in groups for t in _texts(g)]
    assert len(found) >= 25
    for t in found:
        assert t["en"].strip() and t["hi"].strip()
    for topic in taxonomy.topics:
        assert topic.names["en"].strip() and topic.names["hi"].strip()
    assert set(rules.basis_chips) == {"saw_myself", "called_officials", "official_warning",
                                      "several_reports"}


def test_bands_cover_0_to_100(rules):
    bands = rules.risk_score["bands"]
    # 3 colours only (Omar 15 Dec 2026): Red, Orange, Green
    assert [b["id"] for b in bands] == ["green", "orange", "red"]
    assert [b["max"] for b in bands] == [24, 59, 100]


def test_hide_after_six_hours(rules):
    assert rules.unverified["hide_after_hours"] == 6
    assert rules.unverified["show_timing"] == ["PRE", "LIVE", "UNCLEAR"]


def test_pick_falls_back_to_en():
    assert LANGS == ("en", "hi")
    assert pick({"en": "Flood", "hi": "बाढ़"}, "hi") == "बाढ़"
    assert pick({"en": "Flood", "hi": "बाढ़"}, "xx") == "Flood"
    assert pick({"en": "Flood"}, "hi") == "Flood"


def test_switch_defaults_off():
    assert Settings(_env_file=None).unverified_display_enabled is False
