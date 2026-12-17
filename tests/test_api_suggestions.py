"""API suggestions (Omar 2 Dec 2026): every permitted API item inside Uttarakhand shows at once
on the public map as an "API suggestion" - fires (before a moderator checks them), earthquakes,
official warnings and news with ONE clear place - until a moderator confirms, takes it down, or
24 hours pass (official warnings: until their own expiry)."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from test_feed_part_a import ingest_items, official
from test_place_matching_pipeline import place
from test_risk import NOW, firms_fire, usgs_quake

from cheqworld.connectors.usgs import parse_usgs
from cheqworld.core.enums import ReportType, SourceType
from cheqworld.db import repo
from cheqworld.db import tables as t
from cheqworld.main import create_app
from cheqworld.schemas.common import SourceRef, Timestamps
from cheqworld.schemas.records import RawItem

ALL = "sachet,nasa_firms,usgs_earthquakes,gdelt"


@pytest.fixture
def sg(fa):
    s = fa.model_copy(update={"unverified_display_enabled": True, "fast_alerts_enabled": False,
                              "sources_use_permitted": ALL})
    asyncio.run(run(s, lambda c: repo.upsert_places(c, [
        place(21, "Gauchar", "town", 30.28, 79.16, "Chamoli"),
        place(22, "Joshimath", "town", 30.55, 79.56, "Chamoli")])))
    return s


def news(key: str, words: str, hours_ago: float = 0) -> RawItem:
    when = datetime.now(UTC) - timedelta(hours=hours_ago)
    return RawItem(source=SourceRef(id="gdelt", name="GDELT", type=SourceType.PUBLISHER),
                   report_type=ReportType.FEED_ITEM, external_id=key, original_text=words,
                   timestamps=Timestamps(received_at=when, retrieved_at=when), content_hash=key)


def sql(s, statement, **params):
    async def go(conn):
        await conn.execute(text(statement), params)
    asyncio.run(run(s, go))


def feed(s) -> list[dict]:
    with TestClient(create_app(s)) as client:
        res = client.get("/v1/alerts")
    assert res.status_code == 200, res.text
    return res.json()["alerts"]


def kinds(s) -> list[tuple[str, str | None]]:
    return sorted((a["kind"], a.get("source_kind")) for a in feed(s))


def event_ids(s, source_id: str) -> list[str]:
    async def go(conn):
        e, r = t.events, t.raw_items
        return list((await conn.execute(select(e.c.id).join(r, r.c.id == e.c.raw_item_id)
                                        .where(r.c.source_id == source_id))).scalars())
    return asyncio.run(run(s, go))


def age(s, source_id: str, hours: float) -> None:
    sql(s, "UPDATE raw_items SET received_at = now() - make_interval(secs => :h), "
           "retrieved_at = now() - make_interval(secs => :h) WHERE source_id = :src",
        h=hours * 3600, src=source_id)


def test_fire_inside_shows_before_review(sg):
    ingest_items(sg, [firms_fire(30.5, 79.5)])
    assert kinds(sg) == [("api_suggestion", "satellite_fire")]


def test_fire_leaves_after_24_hours(sg):
    ingest_items(sg, [firms_fire(30.5, 79.5)])
    age(sg, "nasa_firms", 24.1)
    assert kinds(sg) == []


def test_news_with_one_place_shows_with_unclear_time(sg):
    ingest_items(sg, [news("n1", "Landslide near Gauchar, houses damaged")])
    [item] = feed(sg)
    assert (item["kind"], item["source_kind"]) == ("api_suggestion", "news")
    assert "Gauchar" in item["title"] and "houses damaged" not in item["title"]


def test_news_with_two_places_or_none_never_shows(sg):
    ingest_items(sg, [news("n2", "Landslide between Gauchar and Joshimath"),
                      news("n3", "Landslide somewhere in the hills")])
    assert kinds(sg) == []


def test_news_past_never_shows(sg):
    ingest_items(sg, [news("n4", "Last year's landslide near Gauchar killed 3 people in 2024")])
    assert kinds(sg) == []


def test_official_warning_stays_until_its_expiry(sg):
    ingest_items(sg, [official()])
    age(sg, "sachet", 30)                                  # older than 24 h, still in force
    sql(sg, "UPDATE raw_items SET expires_at = now() + interval '1 day' WHERE source_id='sachet'")
    assert kinds(sg) == [("api_suggestion", "official_warning")]
    sql(sg, "UPDATE raw_items SET expires_at = now() - interval '1 minute' "
            "WHERE source_id='sachet'")
    assert kinds(sg) == []


def test_moderator_close_removes_it_and_confirm_replaces_it(sg):
    ingest_items(sg, [firms_fire(30.5, 79.5), firms_fire(30.1, 78.6)])
    assert len(feed(sg)) == 2
    first, second = event_ids(sg, "nasa_firms")
    sql(sg, "UPDATE events SET review_decision = 'reject' WHERE id = :e", e=first)
    assert len(feed(sg)) == 1
    sql(sg, "UPDATE events SET review_decision = 'acknowledge', review_decided_by = 'mod1' "
            "WHERE id = :e", e=second)
    assert feed(sg) == []


def test_not_permitted_source_never_shows(sg):
    s = sg.model_copy(update={"sources_use_permitted": "sachet"})
    ingest_items(s, [firms_fire(30.5, 79.5), news("n5", "Landslide near Gauchar")])
    assert kinds(s) == []


def test_quake_inside_shows(sg):
    [raw] = parse_usgs({"features": [usgs_quake(4.6, 79.3, 30.4, "us9")]}, NOW, is_mock=False)
    ingest_items(sg, [raw])
    assert kinds(sg) == [("api_suggestion", "earthquake")]


# ------------------------------------------------------------- the public pin (Task 2)
def page(s, alert_id, **params):
    with TestClient(create_app(s)) as client:
        return client.get(f"/v1/alerts/{alert_id}", params=params)


def test_pin_has_kind_source_label_and_end_time(sg):
    ingest_items(sg, [firms_fire(30.5, 79.5)])
    with TestClient(create_app(sg)) as client:
        [en] = client.get("/v1/alerts", params={"lang": "en"}).json()["alerts"]
        [hi] = client.get("/v1/alerts", params={"lang": "hi"}).json()["alerts"]
    assert en["label"].startswith("UNVERIFIED - satellite fire detection")   # 16 Dec 2026
    assert "not checked by a moderator" in en["label"] and "असत्यापित" in hi["label"]
    received = datetime.fromisoformat(en["timestamps"]["received_at"])
    assert datetime.fromisoformat(en["ends_at"]) - received == timedelta(hours=24)
    assert en["source"]["id"] == "nasa_firms" and en["title"].startswith("Fire near")
    assert en["updated_by_moderator"] is False and en["summary"] is None


def test_news_page_never_shows_the_article(sg):
    ingest_items(sg, [news("n6", "Landslide near Gauchar, houses damaged badly")])
    [item] = feed(sg)
    body = page(sg, item["id"]).json()
    assert body["source_kind"] == "news" and body["description"] is None
    assert "houses damaged" not in str(body)


def test_severity_rules(sg):
    [raw] = parse_usgs({"features": [usgs_quake(5.2, 79.3, 30.4, "us8")]}, NOW, is_mock=False)
    ingest_items(sg, [raw, news("n7", "Landslide near Gauchar")])
    by = {a["source_kind"]: a for a in feed(sg)}
    from cheqworld.alerts.severity import for_earthquake
    from cheqworld.config_files import load_alert_rules
    assert by["earthquake"]["severity"]["level"] == for_earthquake(
        load_alert_rules(sg.config_dir), 5.2)
    assert by["news"]["severity"]["level"] == "moderate"        # landslide is high: capped


def test_moderator_update_shows_on_the_pin(sg):
    ingest_items(sg, [firms_fire(30.5, 79.5)])
    [item] = feed(sg)
    sql(sg, """UPDATE events SET extra = extra || jsonb_build_object('suggestion',
               jsonb_build_object('title', 'Forest fire above Gopeshwar',
                                  'summary', 'Forest staff on the way.', 'severity', 'high',
                                  'categories', jsonb_build_array('fire')))
               WHERE id = :e""", e=item["id"])
    [pin] = feed(sg)
    assert (pin["title"], pin["summary"], pin["severity"]) == (
        "Forest fire above Gopeshwar", "Forest staff on the way.",
        {"level": "high", "source": "confirmed"})
    assert pin["updated_by_moderator"] is True and pin["kind"] == "api_suggestion"


# ------------------------------------------------------ review fixes (2 Dec 2026)
def test_fire_near_the_border_waits_for_the_moderator(sg):
    """Review I1: a fire within 1 km of the state line may be outside Uttarakhand: it is not
    shown at once (the map's tip says a moderator decides those first)."""
    ingest_items(sg, [firms_fire(30.996, 79.5)])            # ~0.4 km from the line at 31.0
    assert kinds(sg) == []


def test_news_pin_has_no_article_link(sg):
    """Review I4: an article URL usually carries the headline words: never public for news."""
    item = news("n8", "Landslide near Gauchar").model_copy(update={
        "original_url": "https://example.in/landslide-near-gauchar-five-houses-damaged"})
    ingest_items(sg, [item])
    [pin] = feed(sg)
    assert pin["original_url"] is None and "houses-damaged" not in str(pin)
    assert "houses-damaged" not in str(page(sg, pin["id"]).json())


def test_only_configured_sources_become_suggestions(sg):
    """Review I5: which source makes which pin is config (api_suggestions.source_kinds), not
    the source type: another recognized organisation is not shown as an 'earthquake'."""
    s = sg.model_copy(update={"sources_use_permitted": ALL + ",openweather"})
    other = RawItem(source=SourceRef(id="openweather", name="OpenWeather",
                                     type=SourceType.RECOGNIZED_ORG),
                    report_type=ReportType.FEED_ITEM, external_id="ow1",
                    original_text="Heavy rain expected near Gauchar",
                    submitted_location=None,
                    timestamps=Timestamps(received_at=NOW, retrieved_at=NOW), content_hash="ow1")
    ingest_items(s, [other])
    assert kinds(s) == []
    from cheqworld.config_files import load_alert_rules
    assert load_alert_rules(sg.config_dir).api_suggestions["source_kinds"] == {
        "sachet": "official_warning", "nasa_firms": "satellite_fire",
        "usgs_earthquakes": "earthquake", "emsc_earthquakes": "earthquake",
        "gdacs": "disaster_alert", "gdelt": "news",   # EMSC + GDACS added 11 Dec 2026
        "imd_district_warning": "official_warning"}   # IMD district warnings 14 Dec 2026


# ----------------------------------- Hindi titles (bug E, browser check 14 Dec 2026)
def test_system_titles_in_hindi_typed_titles_kept():
    """'Heavy rain near Kaloth', 'Fire near Uttarkashi' stayed English with lang=hi. A title the
    system made (hazard + place) is rebuilt in Hindi; a title the moderator typed is kept."""
    from cheqworld.config import Settings
    from cheqworld.config_files import load_alert_rules
    from cheqworld.review.service import default_title, localized_title

    rules = load_alert_rules(Settings(_env_file=None).config_dir)
    assert default_title(rules, ["heavy_rain"], "Kaloth") == "Heavy rain near Kaloth"
    assert default_title(rules, ["heavy_rain"], "Kaloth", "hi") == "Kaloth के पास भारी बारिश"
    assert localized_title(rules, "Heavy rain near Kaloth", ["heavy_rain"], "hi") == \
        "Kaloth के पास भारी बारिश"
    assert localized_title(rules, "Heavy rain near Kaloth", ["heavy_rain"], "en") == \
        "Heavy rain near Kaloth"
    assert localized_title(rules, "Road washed away at km 12", ["heavy_rain"], "hi") == \
        "Road washed away at km 12"


def test_news_pin_title_in_hindi(sg):
    ingest_items(sg, [news("n-hi", "Forest fire near Gauchar spreading, villagers worried")])
    with TestClient(create_app(sg)) as client:
        hi = client.get("/v1/alerts?lang=hi").json()["alerts"]
    assert [a["title"] for a in hi if a.get("source_kind") == "news"] == ["Gauchar के पास आग"]


def test_place_names_in_titles_are_plain(fa):
    """Fix M: 'Wild animal attack near Haridwār' - OSM marks dropped in titles too."""
    s = fa.model_copy(update={"unverified_display_enabled": True, "fast_alerts_enabled": False,
                              "sources_use_permitted": ALL})
    asyncio.run(run(s, lambda c: repo.upsert_places(c, [
        place(31, "Haridwār", "city", 30.28, 79.16, "Chamoli")])))
    ingest_items(s, [news("n-plain", "Leopard attack near Haridwār, villagers scared")])
    titles = [a["title"] for a in feed(s) if a.get("source_kind") == "news"]
    assert titles and all("ā" not in t for t in titles) and "Haridwar" in titles[0], titles
