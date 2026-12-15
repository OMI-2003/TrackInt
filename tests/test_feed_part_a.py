"""Feed additions (Part A, approved by Omar 19 Nov 2026): severity, risk, topic and distance on
every item; filters min_severity / topic / lat+lon; one language with lang=en|hi. Without
`lang` the existing texts stay exactly as before (frontend guide stays valid)."""

import asyncio

import pytest
from apiutil import run_db as run
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_fast_alert_followup import decide
from test_fast_alert_gate import report
from test_risk import CHAMOLI_BOX, NOW, cap_xml, satellite

from cheqworld.config_files import load_alert_rules, load_taxonomy
from cheqworld.connectors.sachet import cap_to_raw_item, parse_cap
from cheqworld.db import create_engine
from cheqworld.ingestion.pipeline import PipelineContext, ingest
from cheqworld.main import create_app


@pytest.fixture
def ug(fa):
    return fa.model_copy(update={"unverified_display_enabled": True,
                                 "fast_alerts_enabled": False,
                                 "sources_use_permitted": "sachet,nasa_firms"})


def ingest_items(s, items):
    async def go():
        engine = create_engine(s)
        try:
            ctx = PipelineContext(engine=engine, settings=s,
                                  taxonomy=load_taxonomy(s.config_dir))
            for raw in items:
                await ingest(ctx, raw)
        finally:
            await engine.dispose()
    asyncio.run(go())


def official(identifier="w1", severity="Severe", polygon=True):
    xml = cap_xml(identifier, severity, CHAMOLI_BOX, "Chamoli")
    if not polygon:   # only a district name: an area, no point
        xml = xml.replace(f"<polygon>{CHAMOLI_BOX}</polygon>", "")
    return cap_to_raw_item(parse_cap(xml), xml, NOW, is_mock=False)


def sql(s, statement, **params):
    async def go(conn):
        await conn.execute(text(statement), params)
    asyncio.run(run(s, go))


def get(s, **params):
    with TestClient(create_app(s)) as client:
        return client.get("/v1/alerts", params=params)


def items(s, **params):
    res = get(s, **params)
    assert res.status_code == 200, res.text
    return res.json()["alerts"]


# Since 2 Dec 2026 API items are kind "api_suggestion" with a source_kind (Omar's API
# suggestions); the older names here mean that source kind.
OLD_KINDS = {"official_warning": "official_warning", "satellite_detection": "satellite_fire"}


def is_kind(a, kind):
    return a["kind"] == kind or (a["kind"] == "api_suggestion"
                                 and a.get("source_kind") == OLD_KINDS.get(kind))


def by_kind(alerts, kind):
    return [a for a in alerts if is_kind(a, kind)]


def test_every_item_has_severity_risk_topic(ug):
    report(ug, "Landslide near the village, road blocked")
    ingest_items(ug, [official(), satellite(30.5, 79.4)])
    alerts = items(ug)
    assert {a["kind"] for a in alerts} >= {"unverified_report", "api_suggestion"}
    assert {a.get("source_kind") for a in alerts} >= {"official_warning", "satellite_fire"}
    for a in alerts:
        assert set(a["severity"]) == {"level", "source"}
        assert set(a["risk"]) == {"score", "band", "band_name", "reasons"}
        assert set(a["topic"]) == {"id", "name"}
        assert a["distance_m"] is None
    [u] = by_kind(alerts, "unverified_report")
    assert u["severity"] == {"level": "high", "source": "suggested"}
    assert u["topic"] == {"id": "land", "name": "Landslide & earthquake"}
    assert u["risk"]["score"] == 50
    [w] = by_kind(alerts, "official_warning")
    assert w["severity"]["level"] == "high" and w["risk"]["score"] == 70
    [f] = by_kind(alerts, "satellite_detection")
    assert (f["severity"]["level"], f["topic"]["id"]) == ("moderate", "fire")


def test_min_severity_high_is_the_alerts_tab(ug):
    report(ug, "Landslide near the village, road blocked", ip="10.0.0.1")
    report(ug, "Heavy rain since morning", lat=30.9, lon=79.9, ip="10.0.0.2")
    levels = [a["severity"]["level"] for a in items(ug, min_severity="high")]
    assert levels == ["high"]
    assert len(items(ug)) == 2


def test_topic_filter(ug):
    report(ug, "Landslide near the village, road blocked")
    ingest_items(ug, [satellite(30.5, 79.4)])
    assert [a["topic"]["id"] for a in items(ug, topic="fire")] == ["fire"]


def test_nearest_first_and_items_without_a_point_last(ug):
    """Review Focus 4: an official warning with only an area gets distance None, sorted last."""
    report(ug, "Landslide far away near the pass", lat=30.95, lon=79.95, ip="10.0.0.1")
    report(ug, "Landslide right here, road blocked", lat=30.11, lon=79.11, ip="10.0.0.2")
    ingest_items(ug, [official(polygon=False)])
    alerts = items(ug, lat=30.1, lon=79.1)
    dists = [a["distance_m"] for a in alerts]
    assert dists[0] < dists[1] and dists[-1] is None
    assert alerts[-1]["source_kind"] == "official_warning"


def test_unverified_text_is_cleaned_and_can_be_hidden(ug):
    report(ug, "Landslide near the village, call 9876543210")
    [u] = by_kind(items(ug), "unverified_report")
    assert "9876543210" not in u["text"] and "[…]" in u["text"]
    sql(ug, "UPDATE fast_alerts SET text_hidden = true")
    [u] = by_kind(items(ug), "unverified_report")
    assert u["text"] is None


def test_counts_follow_rejections(ug):
    rids = [report(ug, "Landslide near the village, road blocked", ip="10.0.0.1"),
            report(ug, "Landslide here, boulders on the road", lat=30.502, ip="10.0.0.2")]
    with TestClient(create_app(ug)) as client:
        decide(client, ug, rids[1], decision="reject", notes="old photo")
    [u] = by_kind(items(ug), "unverified_report")
    assert (u["report_count"], u["people_count"]) == (1, 1)


@pytest.mark.parametrize("status", ["expired", "confirmed", "cancelled"])
def test_only_active_groups_are_listed(ug, status):
    report(ug, "Landslide near the village, road blocked")
    sql(ug, "UPDATE fast_alerts SET status = :st", st=status)
    assert by_kind(items(ug), "unverified_report") == []


def test_stale_active_group_is_hidden_at_once(ug):
    report(ug, "Landslide near the village, road blocked")
    sql(ug, "UPDATE fast_alerts SET last_report_at = now() - interval '6 hours 1 minute'")
    assert by_kind(items(ug), "unverified_report") == []


def test_confirmed_group_shows_only_as_its_incident(ug):
    rid = report(ug, "Landslide near the village, road blocked")
    with TestClient(create_app(ug)) as client:
        inc = decide(client, ug, rid, decision="create_incident", title="Landslide",
                     confirmed_categories=["landslide"])["incident_id"]
        client.post(f"/v1/incidents/{inc}/publish", headers={"X-API-Key":
                                                             "test-moderator-key-123"})
    alerts = items(ug)
    assert [a["kind"] for a in alerts] == ["moderated_incident"]
    assert alerts[0]["severity"] == {"level": "high", "source": "suggested"}


def test_lang_hi_one_language(ug):
    report(ug, "Landslide near the village, road blocked")
    body = get(ug, lang="hi").json()
    [u] = by_kind(body["alerts"], "unverified_report")
    assert u["title"].startswith("असत्यापित") and " / " not in u["title"]
    # fix G (same words); one person = score 50 = orange "Moderate" since 3 colours (15 Dec 2026)
    assert u["severity"]["level"] == "high" and u["risk"]["band_name"] == "मध्यम जोखिम"
    assert u["topic"]["name"] == "भूस्खलन और भूकंप"
    en = by_kind(items(ug, lang="en"), "unverified_report")[0]
    assert en["title"].startswith("UNVERIFIED: Landslide") and " / " not in en["title"]


def test_no_lang_keeps_todays_bilingual_texts(ug):
    report(ug, "Landslide near the village, road blocked")
    [u] = by_kind(items(ug), "unverified_report")
    assert "UNVERIFIED" in u["label"] and "असत्यापित" in u["label"]


def test_mock_prefix_kept_in_hindi(ug):
    """Review Focus 3: a MOCK item's label starts with the MOCK prefix in every language."""
    mock = ug.model_copy(update={"mock_mode": True})
    report(mock, "Landslide near the village, road blocked")
    sql(mock, "UPDATE fast_alerts SET is_mock = true")
    prefix = load_alert_rules(mock.config_dir).mock_label_prefix
    [u] = by_kind(items(mock, lang="hi"), "unverified_report")
    assert u["label"].startswith(prefix)


@pytest.mark.parametrize("params", [{"lang": "fr"}, {"min_severity": "extreme"},
                                    {"topic": "space"}, {"lat": "30.1"}])
def test_bad_parameters_refused(ug, params):
    assert get(ug, **params).status_code == 422


# ------------------------------------- real data in the demo (Step 1, Omar 23 Nov 2026)
# The demo Mac switches on SACHET / FIRMS / USGS display. These pin what must never reach the
# public feed or alert page, whatever is stored: items waiting for review, expired warnings,
# and sample data once MOCK_MODE is off.

def alert_page(s, alert_id, **params):
    with TestClient(create_app(s)) as client:
        return client.get(f"/v1/alerts/{alert_id}", params=params)


def shown_id(s, kind):
    [eid] = [a["id"] for a in items(s) if is_kind(a, kind)]
    return eid


def test_feed_item_waiting_for_review_is_shown_until_a_decision(ug):
    """Omar 2 Dec 2026 (B): an API item is shown at once as a suggestion, also while its review
    task waits; a moderator's decision takes it off."""
    ingest_items(ug, [satellite(30.5, 79.4)])
    eid = shown_id(ug, "satellite_detection")
    sql(ug, "UPDATE events SET review_required = true WHERE id = :i", i=eid)
    assert len(by_kind(items(ug), "satellite_detection")) == 1
    sql(ug, "UPDATE events SET review_decision = 'reject' WHERE id = :i", i=eid)
    assert by_kind(items(ug), "satellite_detection") == []
    assert alert_page(ug, eid).status_code in (404, 410)


def test_expired_official_warning_is_not_public(ug):
    ingest_items(ug, [official()])
    eid = shown_id(ug, "official_warning")
    sql(ug, "UPDATE raw_items SET expires_at = now() - interval '1 hour' "
            "WHERE id = (SELECT raw_item_id FROM events WHERE id = :i)", i=eid)
    assert by_kind(items(ug), "official_warning") == []
    assert alert_page(ug, eid).status_code in (404, 410)


def test_mock_feed_item_hidden_without_mock_mode(ug):
    off = ug.model_copy(update={"mock_mode": False})
    ingest_items(off, [official()])
    eid = shown_id(off, "official_warning")
    sql(off, "UPDATE events SET is_mock = true WHERE id = :i", i=eid)
    assert by_kind(items(off), "official_warning") == []
    assert alert_page(off, eid).status_code in (404, 410)


def test_official_warning_hindi_label(ug):
    ingest_items(ug, [official()])
    eid = shown_id(ug, "official_warning")
    body = alert_page(ug, eid, lang="hi").json()
    assert "सरकारी चेतावनी" in body["label"]
    assert "सरकारी चेतावनी" in by_kind(items(ug, lang="hi"), "official_warning")[0]["label"]


def test_every_alert_with_a_place_has_an_affected_area(ug):
    """Omar 15 Dec 2026: the area an alert affects, for the map (circle or districts)."""
    report(ug, "Landslide near the village, road blocked")
    [u] = by_kind(get(ug).json()["alerts"], "unverified_report")
    assert u["affected_area"]["type"] == "circle" and u["affected_area"]["radius_m"] > 0
