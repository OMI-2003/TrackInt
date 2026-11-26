"""Moderator hint chips (Omar 26 Nov 2026): what else the backend knows about a community
report - official warning, fire/quake nearby, news, several people, sender history. Hints only
explain; they never verify, publish or reorder. Made-up districts (test_boundaries):
"Chamoli" = lon 79..80, lat 30..31; reports default to lat 30.5, lon 79.5."""

import asyncio
from datetime import timedelta

import pytest
from apiutil import event_id_for
from apiutil import run_db as run
from test_fast_alert_gate import report
from test_risk import CHAMOLI_BOX, NOW, cap_xml, satellite, usgs_quake

from cheqworld.config_files import load_alert_rules, load_sources, load_taxonomy
from cheqworld.connectors.sachet import cap_to_raw_item, parse_cap
from cheqworld.connectors.usgs import parse_usgs
from cheqworld.core.enums import ReportType, SourceType
from cheqworld.db import create_engine
from cheqworld.ingestion.pipeline import PipelineContext, ingest
from cheqworld.review.hints import hints_for_events
from cheqworld.schemas.common import GeoPoint, SourceRef, Timestamps
from cheqworld.schemas.records import RawItem

LANDSLIDE = "Landslide near the village, road blocked"
FIRE = "Forest fire near the village, smoke everywhere"
QUAKE = "Earthquake felt here, strong shaking"


@pytest.fixture
def s(fa):
    return fa.model_copy(update={"fast_alerts_enabled": False})


def feed(s, *items):
    async def go():
        engine = create_engine(s)
        try:
            ctx = PipelineContext(engine=engine, settings=s, taxonomy=load_taxonomy(s.config_dir))
            for raw in items:
                await ingest(ctx, raw)
        finally:
            await engine.dispose()
    asyncio.run(go())


def warning(severity="Severe", box=CHAMOLI_BOX, ident="W1", expired=False,
            district="Chamoli district, Uttarakhand"):
    xml = cap_xml(ident, severity, box, district)
    if expired:
        xml = xml.replace((NOW + timedelta(hours=12)).isoformat(),
                          (NOW - timedelta(minutes=5)).isoformat())
    return cap_to_raw_item(parse_cap(xml), xml, NOW, is_mock=False)


def news(text, lat, lon, key="n1"):
    return RawItem(source=SourceRef(id="gdelt", name="GDELT", type=SourceType.PUBLISHER),
                   report_type=ReportType.FEED_ITEM, external_id=key, original_text=text,
                   submitted_location=GeoPoint.from_latlon(lat, lon),
                   timestamps=Timestamps(received_at=NOW, retrieved_at=NOW), content_hash=key)


def hints(s, report_id):
    eid = event_id_for(s, report_id)
    rules, registry = load_alert_rules(s.config_dir), load_sources(s.config_dir)
    out = asyncio.run(run(s, lambda c: hints_for_events(c, rules, registry, [eid])))
    return out.get(eid, [])


def codes(s, report_id):
    return {h["code"] for h in hints(s, report_id)}


def test_official_warning_for_a_related_hazard(s):
    feed(s, warning())                                   # heavy rain over "Chamoli"
    rid = report(s, LANDSLIDE)                            # landslide inside the warning area
    [h] = [h for h in hints(s, rid) if h["code"] == "official_warning"]
    assert h["text"] and h["text_hi"] and h["count"] == 1
    assert h["items"][0]["event_id"]


@pytest.mark.parametrize("kind", ["expired", "elsewhere", "unrelated"])
def test_no_official_warning_hint(s, kind):
    if kind == "expired":
        feed(s, warning(expired=True))
    elif kind == "elsewhere":
        feed(s, warning(box="30.3,78.2 30.3,78.7 30.7,78.7 30.7,78.2 30.3,78.2",
                        district="Dehradun district, Uttarakhand"))
    else:
        feed(s, warning())
    rid = report(s, "Accident on the highway, two cars" if kind == "unrelated" else LANDSLIDE)
    assert "official_warning" not in codes(s, rid)


def test_satellite_fire_nearby_only_when_close(s):
    feed(s, satellite(30.52, 79.5))                      # ~2 km from the report
    rid = report(s, FIRE)
    assert "satellite_fire_nearby" in codes(s, rid)
    far = report(s, FIRE, lat=30.7, ip="10.0.0.9")       # ~22 km away
    assert "satellite_fire_nearby" not in codes(s, far)


@pytest.mark.parametrize("mag, shown", [(4.1, True), (2.6, False)])
def test_earthquake_nearby(s, mag, shown):
    [raw] = parse_usgs({"features": [usgs_quake(mag, 79.9, 30.6, f"us{mag}")]}, NOW,
                       is_mock=False)                     # ~40 km away
    feed(s, raw)
    rid = report(s, QUAKE)
    assert ("earthquake_nearby" in codes(s, rid)) is shown


def test_in_the_news(s):
    feed(s, news("Landslide blocks road near Joshimath villages", 30.55, 79.55))
    rid = report(s, LANDSLIDE)
    assert "in_the_news" in codes(s, rid)


def test_several_people(s):
    first = report(s, LANDSLIDE, ip="10.0.0.1")
    assert "several_people" not in codes(s, first)
    second = report(s, "Landslide here, boulders on the road", lat=30.502, ip="10.0.0.2")
    [h] = [h for h in hints(s, second) if h["code"] == "several_people"]
    assert h["count"] == 2
    # Review I1: the FIRST report (the card a bundle shows) also counts later reporters.
    [h] = [h for h in hints(s, first) if h["code"] == "several_people"]
    assert h["count"] == 2


def test_sender_history_counts_only(s):
    """Omar: every moderator sees it, counts only - never who the sender is."""
    from fastapi.testclient import TestClient
    from test_fast_alert_followup import decide

    from cheqworld.main import create_app
    first = report(s, LANDSLIDE, ip="10.0.0.5")
    assert "sender_history" not in codes(s, first)         # nothing earlier yet
    with TestClient(create_app(s)) as client:
        decide(client, s, first, decision="reject", reject_reason="fake")
    second = report(s, "Road blocked again near the bridge", lat=30.6, ip="10.0.0.5")
    [h] = [h for h in hints(s, second) if h["code"] == "sender_history"]
    assert "0 confirmed" in h["text"] and "1 fake or abusive" in h["text"]
    assert h["items"] == [] and "10.0.0.5" not in str(h)


def test_honest_rejections_do_not_count_against_the_sender(s):
    """Review I3: only fake/abusive count against a sender (as in the report filter)."""
    from fastapi.testclient import TestClient
    from test_fast_alert_followup import decide

    from cheqworld.main import create_app
    first = report(s, LANDSLIDE, ip="10.0.0.6")
    with TestClient(create_app(s)) as client:
        decide(client, s, first, decision="reject", reject_reason="duplicate")
    second = report(s, "Road blocked again near the bridge", lat=30.6, ip="10.0.0.6")
    [h] = [h for h in hints(s, second) if h["code"] == "sender_history"]
    assert "0 fake or abusive" in h["text"]


def test_no_sender_chip_while_earlier_reports_wait(s):
    """Review minor: '0 confirmed · 0 fake' tells the moderator nothing."""
    report(s, LANDSLIDE, ip="10.0.0.7")
    second = report(s, "Road blocked again near the bridge", lat=30.6, ip="10.0.0.7")
    assert "sender_history" not in codes(s, second)


def test_report_without_location_does_not_break(s):
    feed(s, warning(), satellite(30.52, 79.5))
    rid = report(s, LANDSLIDE, lat=None, acc=None)
    assert not codes(s, rid) & {"official_warning", "satellite_fire_nearby", "in_the_news"}


def test_feed_items_get_no_hints(s):
    feed(s, warning(), news("Landslide blocks road near Joshimath", 30.55, 79.55))
    report(s, LANDSLIDE)
    rules, registry = load_alert_rules(s.config_dir), load_sources(s.config_dir)

    async def go(conn):
        from sqlalchemy import text
        ids = list((await conn.execute(text(
            "SELECT e.id FROM events e JOIN raw_items r ON r.id = e.raw_item_id "
            "WHERE r.source_id <> 'community'"))).scalars())
        return ids, await hints_for_events(conn, rules, registry, ids)
    ids, out = asyncio.run(run(s, go))
    assert ids and all(not out.get(i) for i in ids)


def test_rules_live_in_the_config_file(s):
    rules = load_alert_rules(s.config_dir).moderator_hints
    by_code = {r["code"]: r for r in rules["rules"]}
    assert by_code["official_warning"]["source_types"] == ["official_agency"]
    assert by_code["satellite_fire_nearby"]["radius_km"] == 5
    assert "landslide" in rules["related_hazards"]["heavy_rain"]


def test_sample_data_never_matches_real_reports(s):
    mock_fire = satellite(30.52, 79.5).model_copy(update={"is_mock": True})
    feed(s.model_copy(update={"mock_mode": True}), mock_fire)
    rid = report(s, FIRE)
    assert "satellite_fire_nearby" not in codes(s, rid)


# ------------------------------------------------------------------- Task 2: API + page

def api(s, path, **params):
    from apiutil import MOD
    from fastapi.testclient import TestClient

    from cheqworld.main import create_app
    with TestClient(create_app(s)) as client:
        res = client.get(path, params=params, headers=MOD)
        assert res.status_code == 200, res.text
        return res.json()


def test_queue_cards_carry_hints(s):
    feed(s, warning(), news("Landslide blocks road near Joshimath", 30.55, 79.55))
    rid = report(s, LANDSLIDE)
    eid = event_id_for(s, rid)
    tasks = api(s, "/v1/review/tasks", limit=50)
    [mine] = [t for t in tasks if t["event_id"] == eid]
    assert {"official_warning", "in_the_news"} <= {h["code"] for h in mine["hints"]}
    assert all("hints" in t for t in tasks)
    assert all(t["hints"] == [] for t in tasks if t["event_id"] != eid)   # feed items
    grouped = api(s, "/v1/review/tasks", grouped=True, limit=50)
    [card] = [t for t in grouped if t["event_id"] == eid]
    assert "official_warning" in {h["code"] for h in card["hints"]}


def test_event_detail_and_alert_groups_carry_hints(s):
    shown = s.model_copy(update={"unverified_display_enabled": True})
    feed(shown, warning())
    rid = report(shown, LANDSLIDE)
    detail = api(shown, f"/v1/events/{event_id_for(shown, rid)}")
    assert "official_warning" in {h["code"] for h in detail["hints"]}
    [group] = api(shown, "/v1/review/unverified")
    assert "official_warning" in {h["code"] for h in group["hints"]}


def test_old_confirmed_groups_get_no_hints(s):
    """Review I2: hints are for deciding; confirmed groups (which grow forever) skip them."""
    shown = s.model_copy(update={"unverified_display_enabled": True})
    feed(shown, warning())
    report(shown, LANDSLIDE)
    [g] = api(shown, "/v1/review/unverified")
    from apiutil import MOD
    from fastapi.testclient import TestClient

    from cheqworld.main import create_app
    with TestClient(create_app(shown)) as client:
        res = client.post(f"/v1/review/unverified/{g['id']}/confirm", headers=MOD,
                          json={"basis": "official_warning"})
        assert res.status_code == 200, res.text
    [done] = api(shown, "/v1/review/unverified", status="confirmed")
    assert done["hints"] == []


def test_hints_are_capped_per_request(s, monkeypatch):
    """Review I2: at most max_cards community reports get hints per request."""
    rules = load_alert_rules(s.config_dir)
    monkeypatch.setitem(rules.raw["moderator_hints"], "max_cards", 1)
    a = event_id_for(s, report(s, LANDSLIDE, ip="10.0.0.1"))
    b = event_id_for(s, report(s, FIRE, lat=30.7, ip="10.0.0.2"))
    registry = load_sources(s.config_dir)
    out = asyncio.run(run(s, lambda c: hints_for_events(c, rules, registry, [a, b])))
    assert set(out) == {a}


def test_warning_issued_long_after_the_report_does_not_match(s):
    """Review minor: an old waiting report is not 'confirmed' by a much later warning."""
    rid = report(s, LANDSLIDE)
    sql_old = "UPDATE raw_items SET received_at = received_at - interval '3 days', " \
              "event_time = NULL WHERE source_id = 'community'"
    asyncio.run(run(s, lambda c: c.exec_driver_sql(sql_old)))
    feed(s, warning())
    assert "official_warning" not in codes(s, rid)
