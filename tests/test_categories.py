"""Category rules (Omar 1 Dec 2026): a report or alert may have several categories; the most
serious one leads (title, icon, topic); `other` only when nothing else fits; at most 4. The
public list of categories comes from the config files, never from code."""

import pytest
from fastapi.testclient import TestClient

from cheqworld.alerts.categories import (
    MAX_CATEGORIES,
    CategoryError,
    category_list,
    check_categories,
    order_categories,
    topics_of,
)
from cheqworld.main import create_app
from cheqworld.review.service import default_title


def test_order_puts_the_most_serious_first(rules, taxonomy):
    assert order_categories(rules, taxonomy, ["road_blockage", "landslide"]) == [
        "landslide", "road_blockage"]
    # ties (both high) keep the given order
    assert order_categories(rules, taxonomy, ["accident", "medical_emergency"]) == [
        "accident", "medical_emergency"]


def test_other_only_when_alone(rules, taxonomy):
    assert order_categories(rules, taxonomy, ["other", "fire"]) == ["fire"]
    assert order_categories(rules, taxonomy, ["other"]) == ["other"]
    assert order_categories(rules, taxonomy, []) == []


def test_duplicates_dropped(rules, taxonomy):
    assert order_categories(rules, taxonomy, ["flood", "flood", "heavy_rain"]) == [
        "flood", "heavy_rain"]


def test_check_rejects_empty_unknown_and_too_many(taxonomy):
    assert check_categories(taxonomy, None) is None
    assert check_categories(taxonomy, ["flood", "other"]) == ["flood", "other"]
    with pytest.raises(CategoryError, match="Choose at least one category"):
        check_categories(taxonomy, [])
    with pytest.raises(CategoryError, match="Unknown category 'tsunami'"):
        check_categories(taxonomy, ["flood", "tsunami"])
    five = ["flood", "landslide", "fire", "accident", "fog"]
    assert MAX_CATEGORIES == 4
    with pytest.raises(CategoryError, match="At most 4 categories"):
        check_categories(taxonomy, five)
    # duplicates do not count twice
    assert check_categories(taxonomy, ["flood", "flood", "fire", "fog", "accident"]) == [
        "flood", "fire", "fog", "accident"]


def test_category_list_has_every_category_with_both_names(rules, taxonomy):
    body = category_list(rules, taxonomy)
    ids = [c["id"] for c in body["categories"]]
    # 18 -> 24: six IMD weather categories (Omar 14 Dec 2026, taxonomy r7)
    assert len(ids) == 24 and "other" in ids and ids[-1] == "other"
    topic_ids = {t["id"] for t in body["topics"]}
    assert len(topic_ids) == 8
    for c in body["categories"]:
        assert c["topic"] in topic_ids
        assert c["names"]["en"] and c["names"]["hi"]
        assert c["level"] in ("critical", "high", "moderate", "low")
    landslide = next(c for c in body["categories"] if c["id"] == "landslide")
    assert (landslide["topic"], landslide["level"], landslide["names"]["en"]) == (
        "land", "high", "Landslide")
    assert all(t["names"]["en"] and t["names"]["hi"] for t in body["topics"])
    assert (body["fallback"], body["max_per_item"]) == ("other", 4)


def test_topics_of(taxonomy):
    assert topics_of(taxonomy, ["landslide", "road_blockage"]) == {"land", "traffic"}
    assert topics_of(taxonomy, ["other"]) == {"other"}


def test_public_categories_endpoint(settings, rules, taxonomy):
    with TestClient(create_app(settings)) as client:
        res = client.get("/v1/categories")                 # no login
    assert res.status_code == 200
    assert res.json() == category_list(rules, taxonomy)


def test_default_title_uses_the_leading_category(rules):
    title = default_title(rules, ["road_blockage", "landslide"], "Kimoli")
    assert title.startswith("Landslide") and "Kimoli" in title
