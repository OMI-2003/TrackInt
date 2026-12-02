"""Part E Task 2 (Omar 20 Nov 2026): "Behind the scenes" - for any report, the steps the backend
took and what came out of each, built only from what is already stored. Moderator login."""

import pytest
from apiutil import MOD
from fastapi.testclient import TestClient
from test_fast_alert_gate import report
from test_feed_part_a import ingest_items, official, sql
from test_risk import NOW, satellite, usgs_quake

from cheqworld.main import create_app


@pytest.fixture
def ug(fa):
    return fa.model_copy(update={"unverified_display_enabled": True,
                                 "fast_alerts_enabled": False})


def trace(s, rid, headers=MOD):
    with TestClient(create_app(s)) as client:
        return client.get(f"/v1/reports/{rid}/trace", headers=headers)


def steps(s, rid):
    res = trace(s, rid)
    assert res.status_code == 200, res.text
    return {st["key"]: st for st in res.json()["steps"]}, res.json()


def test_clean_report_trace(ug):
    rid = report(ug, "Landslide near the village, road blocked")
    by_key, body = steps(ug, rid)
    assert body["processing"] is False and body["event_id"]
    assert list(by_key) == ["saved", "language", "timing", "hazard", "place", "filter",
                            "duplicate", "severity", "shown", "push"]
    assert by_key["hazard"]["ok"] is True and "landslide" in by_key["hazard"]["detail"]
    assert by_key["filter"]["ok"] is True and "passed" in by_key["filter"]["detail"]
    assert by_key["shown"]["ok"] is True and "UNVERIFIED" in by_key["shown"]["detail"]
    assert by_key["push"]["ok"] is False and "switched off" in by_key["push"]["detail"]
    assert by_key["place"]["ok"] is True and "inside Uttarakhand" in by_key["place"]["detail"]


def test_held_report_trace_names_the_word(ug):
    rid = report(ug, "Flash flood in the river, chutiya prashasan")
    by_key, _ = steps(ug, rid)
    assert by_key["filter"]["ok"] is False and "chutiya" in by_key["filter"]["detail"]
    assert by_key["shown"]["ok"] is False and "held" in by_key["shown"]["detail"]


def test_second_report_joins_the_group(ug):
    report(ug, "Landslide near the village, road blocked", ip="10.0.0.1")
    rid = report(ug, "Landslide here, boulders on the road", lat=30.501, ip="10.0.0.2")
    by_key, _ = steps(ug, rid)
    assert "same event" in by_key["duplicate"]["detail"]
    assert "2 reports" in by_key["shown"]["detail"]


def test_outside_uttarakhand(ug):
    rid = report(ug, "Flood in the colony, water everywhere", lat=28.5, lon=77.5)
    by_key, _ = steps(ug, rid)
    assert by_key["place"]["ok"] is False and "outside" in by_key["place"]["detail"]


def test_document_report_shows_file_reading(ug):
    with TestClient(create_app(ug)) as client:
        res = client.post("/v1/reports", data={"report_type": "document", "lat": "30.5",
                                                "lon": "79.5", "accuracy_m": "20"},
                          files={"file": ("note.txt", b"Landslide near Gauchar, road blocked",
                                          "text/plain")},
                          headers={"X-Forwarded-For": "10.0.0.5"})
        assert res.status_code == 202, res.text
    from apiutil import drain_worker
    drain_worker(ug)
    by_key, _ = steps(ug, res.json()["report_id"])
    assert by_key["files_read"]["ok"] is True and "document" in by_key["files_read"]["detail"]


def test_not_processed_yet(ug):
    with TestClient(create_app(ug)) as client:
        rid = client.post("/v1/reports", data={"report_type": "text",
                                               "text": "Landslide near the village"},
                          headers={"X-Forwarded-For": "10.0.0.6"}).json()["report_id"]
    by_key, body = steps(ug, rid)
    assert body["processing"] is True and list(by_key) == ["saved"]


def test_reporter_text_is_returned_as_plain_data(ug):
    rid = report(ug, "Landslide <img src=x onerror=alert(1)> road blocked")
    res = trace(ug, rid)
    assert res.status_code == 200 and res.headers["content-type"].startswith("application/json")


def test_needs_login_and_known_id(ug):
    rid = report(ug, "Landslide near the village, road blocked")
    assert trace(ug, rid, headers={}).status_code == 401
    assert trace(ug, "nope").status_code == 404


def test_ai_agreement_wording(ug, monkeypatch):
    """Review (re-graded): a low AI score was shown as 'AI agrees 0.4'."""
    from conftest import AgreeingModel
    rid = report(ug, "Landslide near the village, road blocked")
    assert "AI agrees 0.95" in steps(ug, rid)[0]["hazard"]["detail"]
    monkeypatch.setattr("cheqworld.ingestion.pipeline.get_category_model",
                        lambda _s: AgreeingModel(score=0.4))
    rid2 = report(ug, "Landslide near the bridge, debris", lat=30.9, lon=79.9, ip="10.0.0.9")
    detail = steps(ug, rid2)[0]["hazard"]["detail"]
    assert "AI not sure (0.40)" in detail and "AI agrees 0.40" not in detail


def test_trace_speaks_plain_english(ug):
    """Omar 23 Nov: the trace showed internal words ('script heuristic', 'timestamps: ...',
    'group of 1 reports', UTC). It is shown to the team, so it must read plainly."""
    rid = report(ug, "Landslide near the village, road blocked")
    by_key, _ = steps(ug, rid)
    assert "IST" in by_key["saved"]["detail"] and "UTC" not in by_key["saved"]["detail"]
    assert by_key["language"]["detail"] == "English"
    assert "the reporter chose 'happening now'" in by_key["timing"]["detail"]
    assert "timestamps:" not in by_key["timing"]["detail"]
    assert by_key["place"]["detail"].startswith("phone GPS")
    assert "(1 report)" in by_key["shown"]["detail"]


# ------------------------------------------------ feed items (Step 1 real data, Omar 23 Nov 2026)
# An NDMA warning or a NASA fire is not a citizen report: the trace must say why it is or is not
# on the public map, and must not talk about the report filter, pushes or "the reporter".

@pytest.fixture
def feeds(ug):
    return ug.model_copy(update={"sources_use_permitted": "sachet,nasa_firms"})


def feed_trace(s, raw):
    ingest_items(s, [raw])
    return steps(s, raw.id)[0]


def test_official_warning_trace_is_shown(feeds):
    st = feed_trace(feeds, official())
    assert st["shown"]["ok"] is True and "official warning" in st["shown"]["detail"]
    assert "only citizen reports" in st["filter"]["detail"]
    assert st["push"]["detail"].startswith("no push") and "citizen" in st["push"]["detail"]
    assert all("reporter" not in s["detail"] for s in st.values())


def test_satellite_trace_is_shown_as_not_ground_confirmed(feeds):
    st = feed_trace(feeds, satellite(30.5, 79.4))
    assert st["shown"]["ok"] is True
    assert "satellite fire, not ground-confirmed" in st["shown"]["detail"]   # 2 Dec 2026


def test_feed_not_permitted_says_why(feeds):
    off = feeds.model_copy(update={"sources_use_permitted": ""})
    st = feed_trace(off, official())
    assert st["shown"]["ok"] is False and "not switched on" in st["shown"]["detail"]


def test_outside_satellite_trace_says_why(feeds):
    st = feed_trace(feeds, satellite(28.5, 77.5))   # Meerut square: outside Uttarakhand
    assert st["shown"]["ok"] is False
    assert st["shown"]["detail"] == "not shown: outside Uttarakhand"


def test_expired_warning_trace_says_why(feeds):
    raw = official()
    ingest_items(feeds, [raw])
    sql(feeds, "update raw_items set expires_at = now() - interval '1 hour' where id = :i",
        i=raw.id)
    st = steps(feeds, raw.id)[0]
    assert st["shown"]["ok"] is False and st["shown"]["detail"].startswith("not shown: expired")
    assert "IST" in st["shown"]["detail"]


def test_satellite_waiting_for_moderator_trace(feeds):
    """2 Dec 2026 (B): a fire waiting for its moderator is already on the map as a suggestion."""
    raw = satellite(30.5, 79.4)
    ingest_items(feeds, [raw])
    sql(feeds, "update events set review_required = true where raw_item_id = :i", i=raw.id)
    st = steps(feeds, raw.id)[0]
    assert st["shown"]["detail"] == ("on the map as an API suggestion (satellite fire, "
                                     "not ground-confirmed)")


def test_mock_feed_item_with_mock_mode_off_says_why(feeds):
    off = feeds.model_copy(update={"mock_mode": False})
    raw = official()
    ingest_items(off, [raw])
    sql(off, "update events set is_mock = true where raw_item_id = :i", i=raw.id)
    st = steps(off, raw.id)[0]
    assert st["shown"]["detail"] == "not shown: sample data is switched off (MOCK_MODE)"


def test_feed_trace_speaks_plain_english(feeds):
    """Live check 23 Nov (real data): the panel said 'feed_item', 'GPS accuracy' for a satellite
    pixel, 'Language: mul' and 'note: text wording suggests ['PRE']'."""
    fire = feed_trace(feeds, satellite(30.5, 79.4))
    assert "feed_item" not in fire["saved"]["detail"]
    assert fire["saved"]["detail"].startswith("item from NASA FIRMS")
    assert "GPS" not in fire["place"]["detail"]
    assert "position accuracy 375 m" in fire["place"]["detail"]
    warning = feed_trace(feeds, official())
    assert "note:" not in warning["timing"]["detail"]
    assert "timestamps" not in warning["timing"]["detail"]
    assert "the source's valid time" in warning["timing"]["detail"]


def test_several_languages_word():
    from cheqworld.review.trace import LANGUAGES
    assert LANGUAGES["mul"] == "several languages"



# ------------------------------------------------ final review fixes (23 Nov 2026)

def decided_fire(s, **values):
    raw = satellite(30.5, 79.4)
    ingest_items(s, [raw])
    sets = ", ".join(f"{k} = :{k}" for k in values)
    sql(s, f"update events set review_required = true, {sets} where raw_item_id = :i",
        i=raw.id, **values)
    return steps(s, raw.id)[0]["shown"]


def test_rejected_fire_is_not_waiting(feeds):
    shown = decided_fire(feeds, review_decision="reject", review_decided_by="omar")
    assert shown["detail"] == "not shown: rejected by a moderator"


def test_tidied_fire_is_not_waiting(feeds):
    shown = decided_fire(feeds, review_decision="acknowledge", review_decided_by="system")
    assert shown["detail"] == "not shown: closed after 48 h without a decision"


def test_moderator_acknowledged_fire(feeds):
    shown = decided_fire(feeds, review_decision="acknowledge", review_decided_by="omar")
    assert shown["detail"] == "not shown: a moderator marked it as seen"


def test_fire_made_into_incident(feeds):
    shown = decided_fire(feeds, review_decision="create_incident", review_decided_by="omar")
    assert shown["detail"] == ("not shown on its own: a moderator made it part of an incident "
                               "(the incident is what the public sees)")


def test_earthquake_trace_uses_feed_words(feeds):
    from cheqworld.connectors.usgs import parse_usgs
    [raw] = parse_usgs({"features": [usgs_quake(4.6, 78.55, 30.5, "us9")]}, NOW, is_mock=False)
    feeds = feeds.model_copy(update={"sources_use_permitted": "sachet,nasa_firms,usgs_earthquakes"})
    st = feed_trace(feeds, raw)
    assert st["saved"]["detail"].startswith("item from ")
    assert st["filter"]["detail"] == "not used: only citizen reports are checked"
    # API suggestions (2 Dec 2026): a quake inside Uttarakhand is on the map at once
    assert st["shown"]["detail"] == "on the map as an API suggestion (earthquake)"
    assert "no usable place or time" not in st["shown"]["detail"]
    assert st["push"]["detail"] == "no push: only citizen-report alerts can push today"
    assert "GPS" not in st["place"]["detail"]


def test_feed_severity_matches_the_public_card(feeds):
    from cheqworld.alerts.severity import for_satellite
    from cheqworld.config_files import load_alert_rules
    rules = load_alert_rules(feeds.config_dir)
    st = feed_trace(feeds, satellite(30.5, 79.4))
    assert st["severity"]["detail"].startswith(for_satellite(rules) + " ")
