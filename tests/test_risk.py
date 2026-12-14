"""District risk levels (rules approved by Omar 16 Nov 2026), on made-up district squares:
"Dehradun" = lon 78..79, lat 30..31 and "Chamoli" = lon 79..80, lat 30..31 (test_boundaries).
Warnings, earthquakes, satellite detections and incidents go through the real pipeline/API."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from apiutil import MOD, drain_worker, event_id_for
from apiutil import run_db as _run
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_boundaries import AS_OF, FEATURES, write_seq

from cheqworld.connectors.sachet import cap_to_raw_item, parse_cap
from cheqworld.connectors.usgs import parse_usgs
from cheqworld.core.enums import ReportType, SourceType
from cheqworld.db import create_engine
from cheqworld.geo.boundaries import BORDER_REASON, import_boundaries
from cheqworld.ingestion.pipeline import PipelineContext, ingest
from cheqworld.main import create_app
from cheqworld.schemas.common import GeoPoint, SourceRef, Timestamps
from cheqworld.schemas.records import RawItem

NOW = datetime.now(UTC).replace(microsecond=0)
PERMITTED = "sachet,nasa_firms,usgs_earthquakes"


def cap_xml(identifier: str, severity: str, polygon: str, district: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<alert xmlns="urn:oasis:names:tc:emergency:cap:1.2">
  <identifier>{identifier}</identifier><sender>IMD-Dehradun</sender>
  <sent>{(NOW - timedelta(hours=1)).isoformat()}</sent><status>Actual</status>
  <msgType>Alert</msgType><scope>Public</scope>
  <info><language>en-IN</language><category>Met</category><event>Heavy Rain</event>
    <urgency>Expected</urgency><severity>{severity}</severity><certainty>Likely</certainty>
    <onset>{(NOW - timedelta(hours=1)).isoformat()}</onset>
    <expires>{(NOW + timedelta(hours=12)).isoformat()}</expires>
    <senderName>India Meteorological Department</senderName>
    <headline>Heavy rainfall warning</headline>
    <area><areaDesc>{district}</areaDesc><polygon>{polygon}</polygon></area>
  </info>
</alert>"""


CHAMOLI_BOX = "30.3,79.2 30.3,79.7 30.7,79.7 30.7,79.2 30.3,79.2"


def usgs_quake(mag: float, lon: float, lat: float, eid: str) -> dict:
    ms = int((NOW - timedelta(hours=2)).timestamp() * 1000)
    return {"type": "Feature", "id": eid,
            "properties": {"mag": mag, "place": "test place", "time": ms, "updated": ms,
                           "url": f"https://earthquake.usgs.gov/earthquakes/eventpage/{eid}",
                           "status": "reviewed", "magType": "mb"},
            "geometry": {"type": "Point", "coordinates": [lon, lat, 10.0]}}


def satellite(lat: float, lon: float) -> RawItem:
    src = SourceRef(id="nasa_firms", name="NASA FIRMS (VIIRS)", type=SourceType.SATELLITE)
    return RawItem(source=src, report_type=ReportType.FEED_ITEM, external_id=f"f-{lat}-{lon}",
                   original_text="Satellite fire detection - possible fire, not ground-confirmed",
                   submitted_location=GeoPoint.from_latlon(lat, lon), location_accuracy_m=375,
                   timestamps=Timestamps(received_at=NOW, retrieved_at=NOW,
                                         event_time=NOW - timedelta(hours=1)),
                   content_hash=f"sat-{lat}-{lon}")


def firms_fire(lat: float, lon: float) -> RawItem:
    """A fire as the FIRMS connector sends it: with the border-check request, which inside
    Uttarakhand becomes 'a moderator confirms the fire' (SATELLITE_INSIDE_REVIEW)."""
    return satellite(lat, lon).model_copy(update={"extra": {"review_reasons": [BORDER_REASON]}})


def seed(settings, tmp_path, items) -> None:
    async def go():
        engine = create_engine(settings)
        try:
            await import_boundaries(engine, write_seq(tmp_path / "b.geojsonseq", FEATURES),
                                    AS_OF)
            from cheqworld.config_files import load_taxonomy
            ctx = PipelineContext(engine=engine, settings=settings,
                                  taxonomy=load_taxonomy(settings.config_dir))
            for raw in items:
                await ingest(ctx, raw)
        finally:
            await engine.dispose()
    asyncio.run(go())


def levels(client) -> dict[str, str]:
    body = client.get("/v1/risk/districts").json()
    return {d["district"]: d["level"] for d in body["districts"]}


@pytest.fixture
def permitted(settings):
    return settings.model_copy(update={"sources_use_permitted": PERMITTED})


def test_nothing_known_is_low_and_never_safe(permitted, tmp_path):
    seed(permitted, tmp_path, [])
    with TestClient(create_app(permitted)) as client:
        body = client.get("/v1/risk/districts").json()
    assert {d["district"]: d["level"] for d in body["districts"]} == {
        "Chamoli": "low", "Dehradun": "low"}
    assert all("does NOT mean the area is safe" in d["summary"] for d in body["districts"])
    assert "never mean an area or route is safe" in body["notice"]
    assert body["warnings"]  # SACHET has never been fetched here: stale warning shown


@pytest.mark.parametrize("severity, expected", [("Severe", "high"), ("Extreme", "high"),
                                                 ("Moderate", "medium"), ("Minor", "low")])
def test_official_warning_severity(permitted, tmp_path, severity, expected):
    xml = cap_xml("W1", severity, CHAMOLI_BOX, "Chamoli district, Uttarakhand")
    seed(permitted, tmp_path, [cap_to_raw_item(parse_cap(xml), xml, NOW, is_mock=False)])
    with TestClient(create_app(permitted)) as client:
        assert levels(client) == {"Chamoli": expected, "Dehradun": "low"}


def test_official_warnings_not_permitted_are_not_counted(settings, tmp_path):
    xml = cap_xml("W1", "Severe", CHAMOLI_BOX, "Chamoli district, Uttarakhand")
    seed(settings, tmp_path, [cap_to_raw_item(parse_cap(xml), xml, NOW, is_mock=False)])
    with TestClient(create_app(settings)) as client:
        body = client.get("/v1/risk/districts").json()
    assert {d["level"] for d in body["districts"]} == {"low"}
    assert "not permitted for display" in body["warnings"][0]


@pytest.mark.parametrize("mag, expected", [(5.2, "high"), (4.4, "medium"), (3.6, "low")])
def test_earthquake_near_districts(permitted, tmp_path, mag, expected):
    # Epicentre inside "Dehradun"; "Chamoli" starts about 48 km east (within 100 km).
    [raw] = parse_usgs({"features": [usgs_quake(mag, 78.55, 30.5, "us1")]}, NOW, is_mock=False)
    seed(permitted, tmp_path, [raw])
    with TestClient(create_app(permitted)) as client:
        assert levels(client) == {"Chamoli": expected, "Dehradun": expected}
        if expected != "low":
            [reason] = client.get("/v1/risk/districts").json()["districts"][0]["reasons"]
            assert "reported by USGS, not verified" in reason["text"]


def decide_fires(settings, **values) -> None:
    """Set the moderator outcome on every seeded fire (as the review step stores it)."""
    sets = ", ".join(f"{k} = :{k}" for k in values)

    async def go(conn):
        await conn.execute(text(f"update events set {sets} where raw_item_id in "
                                "(select id from raw_items where source_id = 'nasa_firms')"),
                           values)
    asyncio.run(_run(settings, go))


def chamoli(client) -> dict:
    body = client.get("/v1/risk/districts").json()
    return next(d for d in body["districts"] if d["district"] == "Chamoli")


def test_fire_waiting_for_a_moderator_is_not_counted(permitted, tmp_path):
    # I3 (Omar 25 Nov 2026, option a): the public risk list matches the map - a fire inside
    # Uttarakhand that nobody has checked yet does not raise the district.
    seed(permitted, tmp_path, [firms_fire(30.5, 79.5)])
    with TestClient(create_app(permitted)) as client:
        assert chamoli(client)["level"] == "low"


def test_fire_checked_by_a_moderator_is_medium(permitted, tmp_path):
    seed(permitted, tmp_path, [firms_fire(30.5, 79.5)])
    decide_fires(permitted, review_decision="acknowledge", review_decided_by="omar")
    with TestClient(create_app(permitted)) as client:
        d = chamoli(client)
    assert d["level"] == "medium" and "not ground-confirmed" in d["summary"]


@pytest.mark.parametrize("decision, by", [
    ("reject", "omar"),                 # the moderator said it is not a fire
    ("acknowledge", "system"),          # closed automatically, nobody checked it
    ("create_incident", "omar"),        # the incident counts on its own (no double count)
    ("link_to_incident", "omar"),
])
def test_rejected_closed_or_merged_fires_are_not_counted(permitted, tmp_path, decision, by):
    seed(permitted, tmp_path, [firms_fire(30.5, 79.5)])
    decide_fires(permitted, review_decision=decision, review_decided_by=by)
    with TestClient(create_app(permitted)) as client:
        assert chamoli(client)["level"] == "low"


def test_fire_needing_no_review_counts_at_once(permitted, tmp_path):
    # SATELLITE_INSIDE_REVIEW=false: the fire is on the map at once, so it counts at once.
    s = permitted.model_copy(update={"satellite_inside_review": False})
    seed(s, tmp_path, [firms_fire(30.5, 79.5)])
    with TestClient(create_app(s)) as client:
        assert chamoli(client)["level"] == "medium"


def test_preliminary_then_verified_incident(settings, tmp_path):
    seed(settings, tmp_path, [])
    with TestClient(create_app(settings)) as client:
        rid = client.post("/v1/reports", data={
            "report_type": "text", "text": "Landslide on the road near the village",
            "lat": "30.5", "lon": "78.5"}).json()["report_id"]
        drain_worker(settings)
        [task] = client.get("/v1/review/tasks", headers=MOD).json()
        client.post(f"/v1/review/tasks/{task['id']}/claim", headers=MOD)
        decided = client.post(f"/v1/review/tasks/{task['id']}/decision", headers=MOD, json={
            "decision": "create_incident", "confirmed_categories": ["landslide"],
            "timing_override": "LIVE", "title": "Landslide near the village"})
        assert decided.status_code == 200, decided.text
        inc = decided.json()["incident_id"]
        assert levels(client)["Dehradun"] == "low"           # not published yet
        client.post(f"/v1/incidents/{inc}/publish", headers=MOD)
        assert levels(client)["Dehradun"] == "medium"        # preliminary
        client.post(f"/v1/incidents/{inc}/transition", headers=MOD, json={
            "to_state": "verified", "reason": "checked",
            "verification_basis": "Called the district control room."})
        body = client.get("/v1/risk/districts").json()
        dehradun = next(d for d in body["districts"] if d["district"] == "Dehradun")
        assert dehradun["level"] == "high"                   # verified + serious category
        assert dehradun["summary"].startswith("High: Verified incident: Landslide")   # fix G
        assert event_id_for(settings, rid)

        point = client.get("/v1/risk/point", params={"lat": 30.5, "lon": 78.5}).json()
        assert point["district"]["district"] == "Dehradun"
        assert point["district"]["level"] == "high"
        outside = client.get("/v1/risk/point", params={"lat": 28.5, "lon": 77.5}).json()
        assert outside["district"] is None and "outside Uttarakhand" in outside["note"]


def test_rules_live_in_the_config_file(rules):
    risk = rules.raw["risk"]
    assert risk["window_hours"] == 24 and risk["earthquake_radius_km"] == 100
    assert risk["official_warning_severity"] == {"Extreme": "high", "Severe": "high",
                                                 "Moderate": "medium"}
    assert asyncio.iscoroutinefunction(_run)


def test_one_word_per_level_everywhere(rules):
    """Fix G (browser check 14 Dec 2026): 'MEDIUM' (District risk), 'MODERATE' (badge) and
    'Some risk' (risk bar) for the same level. One set: Low / Moderate / High / Critical."""
    names = rules.raw["severity"]["names"]
    bands = {b["id"]: b["names"] for b in rules.raw["risk_score"]["bands"]}
    levels = rules.raw["risk"]["levels"]
    for lang in ("en", "hi"):
        risk = " जोखिम" if lang == "hi" else " risk"
        assert bands["green"][lang] == names["low"][lang] + risk
        assert bands["yellow"][lang] == names["moderate"][lang] + risk
        assert bands["orange"][lang] == names["high"][lang] + risk
        assert bands["red"][lang] == names["critical"][lang] + risk
        assert levels["medium"][lang] == names["moderate"][lang]
        assert levels["high"][lang] == names["high"][lang]
    assert names["moderate"] == {"en": "Moderate", "hi": "मध्यम"}
