"""IMD district warnings (Omar 14 Dec 2026: "very few alerts on the map"; SACHET down 11 days).

Read from IMD's public map server (WMS GetFeatureInfo per district). Our own text from IMD's
warning codes (config/imd.yaml, from IMD's API reference); one item per district and issue; the
newest issue of a district replaces the older one on the map (CAP chain per district); an
all-clear removes it. No network: a recorded answer (14 Dec 2026, Dehradun) and MockTransport."""

import asyncio
import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from test_api_suggestions import kinds
from test_api_suggestions import sg as sg  # noqa: F401  (fixture used below)
from test_feed_part_a import ingest_items

from cheqworld.config import Settings
from cheqworld.connectors.base import ConnectorError
from cheqworld.connectors.imd import (
    SOURCE_ID,
    ImdWarningsConnector,
    load_imd,
    parse_district,
)
from cheqworld.core.enums import SourceType

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 14, 11, 0, tzinfo=UTC)           # 16:30 IST, after IMD's 10:06 UTC issue
RECORDED = Path(__file__).parent / "fixtures" / "imd_warnings_dehradun_20261214.json"
CFG = load_imd(Settings(_env_file=None).config_dir)
DEHRADUN = next(d for d in CFG["districts"] if d["name"] == "Dehradun")


def recorded() -> dict:
    return json.loads(RECORDED.read_text(encoding="utf-8"))


def answer(district="DEHRADUN", date="2026-12-14", updated="2026-12-14T10:06:16Z", **days):
    """An IMD-shaped answer: days like d1=("12,14,15", 3)."""
    props = {"District": district, "Date": date, "updated_at": updated}
    for n in range(1, 6):
        codes, colour = days.get(f"d{n}", ("1", 4))
        props[f"Day_{n}"], props[f"Day{n}_Color"], props[f"Day{n}_text"] = codes, colour, ""
    square = [[[[77.8, 30.4], [77.9, 30.4], [77.9, 30.6], [77.8, 30.6], [77.8, 30.4]]]]
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "MultiPolygon", "coordinates": square},
         "properties": props},
        {"type": "Feature", "geometry": None, "properties": {"stname": "UTTARAKHAND"}}]}


def test_recorded_dehradun_answer_becomes_one_official_warning():
    item = parse_district(CFG, DEHRADUN, recorded(), NOW, is_mock=False)
    assert item.original_text == (
        "IMD district warning for Dehradun (Yellow): 14 Dec: Cold Wave, Ground Frost, Fog; "
        "15 Dec: Cold Wave, Ground Frost, Fog; 16 Dec: Fog.")
    assert item.source.id == SOURCE_ID and item.source.type == SourceType.OFFICIAL_AGENCY
    assert item.extra["severity"] == "Moderate" and item.extra["colour"] == "Yellow"
    assert item.timestamps.onset_at == datetime(2026, 12, 14, tzinfo=IST)
    assert item.timestamps.expires_at == datetime(2026, 12, 17, tzinfo=IST)
    assert item.timestamps.published_at == datetime(2026, 12, 14, 10, 6, 16, tzinfo=UTC)
    assert item.extra["chain_key"] == "imd:Dehradun"
    assert item.extra["sender"] == CFG["sender"] and item.extra["msg_type"] == "Alert"
    assert (item.submitted_location.lat, item.submitted_location.lon) == (30.4998, 77.8625)
    ring = item.extra["polygons"][0]
    assert len(ring) > 3 and ring[0] == ring[-1]          # IMD's district shape, closed
    assert "safe" not in item.original_text.lower()


def test_same_issue_gives_the_same_id_a_change_a_new_one():
    a = parse_district(CFG, DEHRADUN, answer(d1=("15", 3)), NOW, is_mock=False)
    b = parse_district(CFG, DEHRADUN, answer(d1=("15", 3)), NOW, is_mock=False)
    c = parse_district(CFG, DEHRADUN, answer(d1=("15", 2)), NOW, is_mock=False)
    assert a.external_id == b.external_id != c.external_id


def test_worst_colour_sets_the_severity():
    item = parse_district(CFG, DEHRADUN, answer(d1=("15", 3), d2=("2,4", 2)), NOW, is_mock=False)
    assert item.extra["severity"] == "Severe" and "(Orange)" in item.original_text
    assert "15 Dec: Heavy Rain, Thunderstorm & Lightning, Squall etc" in item.original_text


def test_all_green_is_an_all_clear_that_is_already_over():
    item = parse_district(CFG, DEHRADUN, answer(), NOW, is_mock=False)
    assert item.original_text == "IMD: no district warning for Dehradun."
    assert item.extra["severity"] is None and item.extra["chain_key"] == "imd:Dehradun"
    assert item.timestamps.expires_at <= NOW


def test_days_already_over_are_dropped():
    later = datetime(2026, 12, 15, 12, 0, tzinfo=IST)
    item = parse_district(CFG, DEHRADUN, recorded(), later, is_mock=False)
    assert item.original_text.startswith("IMD district warning for Dehradun (Yellow): 15 Dec:")
    assert item.timestamps.onset_at == datetime(2026, 12, 15, tzinfo=IST)


def test_unknown_code_is_named_by_its_number_unknown_colour_fails():
    item = parse_district(CFG, DEHRADUN, answer(d1=("18", 3)), NOW, is_mock=False)
    assert "14 Dec: IMD warning code 18" in item.original_text
    with pytest.raises(ConnectorError, match="colour"):
        parse_district(CFG, DEHRADUN, answer(d1=("15", 7)), NOW, is_mock=False)


def test_an_answer_for_another_district_is_not_no_warning():
    assert parse_district(CFG, DEHRADUN, answer(district="HARIDWAR"), NOW, is_mock=False) is None


def district_answering_transport(seen: list, fail: bool = False):
    """Answers each request with the district whose point lies in the asked box."""
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if fail:
            return httpx.Response(500, text="err")
        lon1, lat1, lon2, lat2 = (float(v) for v in request.url.params["bbox"].split(","))
        d = next(d for d in CFG["districts"] if lon1 < d["lon"] < lon2 and lat1 < d["lat"] < lat2)
        return httpx.Response(200, json=answer(district=d["imd"][0], d1=("15", 3)))
    return httpx.MockTransport(handler)


@pytest.mark.anyio
async def test_fetch_asks_every_district_once_with_a_long_read_wait():
    seen = []
    transport = district_answering_transport(seen)
    async with httpx.AsyncClient(transport=transport, timeout=20) as client:
        items = await ImdWarningsConnector(pause_s=0).fetch_live(client, Settings(_env_file=None),
                                                                 NOW)
    assert len(seen) == len(items) == 13
    assert {i.extra["chain_key"] for i in items} == {f"imd:{d['name']}" for d in CFG["districts"]}
    assert seen[0].extensions["timeout"]["read"] == 60
    assert seen[0].url.params["query_layers"] == "imd:Warnings_StateDistrict_Merged"


@pytest.mark.anyio
async def test_no_district_answering_is_a_recorded_failure():
    async with httpx.AsyncClient(transport=district_answering_transport([], fail=True)) as client:
        with pytest.raises(ConnectorError, match="IMD"):
            await ImdWarningsConnector(pause_s=0).fetch_live(client, Settings(_env_file=None), NOW)


def test_mock_fixture_is_labelled_mock():
    items = ImdWarningsConnector().fetch_mock(Settings(_env_file=None), NOW)
    assert items and all(i.is_mock and i.source.name.startswith("MOCK") for i in items)


# ------------------------------------------------------------------ on the map (database)
@pytest.fixture
def imd(sg):
    return sg.model_copy(update={"sources_use_permitted": "imd_district_warning"})


CHAMOLI = next(d for d in CFG["districts"] if d["name"] == "Chamoli")  # inside the test square


def live(**days):
    """A Chamoli warning for today (real clock) so it is current on the public map."""
    now = datetime.now(UTC)
    today = now.astimezone(IST).date().isoformat()
    return lambda updated: parse_district(
        CFG, CHAMOLI, answer(district="CHAMOLI", date=today, updated=updated, **days), now,
        is_mock=False)


def test_warning_shows_as_an_official_api_suggestion(imd):
    ingest_items(imd, [live(d1=("15", 3))("2026-12-14T10:00:00Z")])
    assert kinds(imd) == [("api_suggestion", "official_warning")]


def test_newer_issue_replaces_the_older_one_and_all_clear_removes_it(imd):
    ingest_items(imd, [live(d1=("15", 3))("2026-12-14T04:00:00Z")])
    ingest_items(imd, [live(d1=("2", 2))("2026-12-14T10:00:00Z")])
    assert kinds(imd) == [("api_suggestion", "official_warning")]          # one pin, not two
    shown = asyncio.run(_texts(imd))
    assert len(shown) == 1 and "(Orange)" in shown[0]
    ingest_items(imd, [live()("2026-12-14T16:00:00Z")])                  # all green
    assert kinds(imd) == []


def test_not_permitted_imd_never_shows(sg):
    ingest_items(sg, [live(d1=("15", 3))("2026-12-14T10:00:00Z")])
    assert kinds(sg) == []


async def _texts(s) -> list[str]:
    from apiutil import run_db
    from sqlalchemy import select

    from cheqworld.alerts.service import displayable_feed_filter
    from cheqworld.config_files import load_alert_rules
    from cheqworld.db import tables as t

    e, r = t.events, t.raw_items
    rules = load_alert_rules(s.config_dir)

    async def go(conn):
        q = select(r.c.original_text).select_from(e.join(r, r.c.id == e.c.raw_item_id)).where(
            displayable_feed_filter(s, rules))
        return list((await conn.execute(q)).scalars())
    return await run_db(s, go)


# ------------------------------------------------- district risk (browser check 14 Dec 2026)
def test_imd_warning_raises_its_district_risk(settings, tmp_path):
    """Bug 14 Dec: every district had an IMD yellow warning on the map, but District risk said
    'No known alerts' (it read only SACHET). Official sources come from config now."""
    from fastapi.testclient import TestClient
    from test_risk import seed

    from cheqworld.main import create_app

    s = settings.model_copy(update={"sources_use_permitted": "imd_district_warning"})
    seed(s, tmp_path, [live(d1=("12,15", 3))("2026-12-14T10:00:00Z")])
    with TestClient(create_app(s)) as client:
        body = client.get("/v1/risk/districts").json()
    got = {d["district"]: d for d in body["districts"]}
    assert got["Chamoli"]["level"] == "medium" and got["Dehradun"]["level"] == "low"
    assert "Official warning by IMD: Cold Wave, Fog (Moderate)" in got["Chamoli"]["summary"]
    # SACHET is not permitted here, but IMD is: no "official warnings not permitted" notice
    assert not any("not permitted" in w for w in body["warnings"])


def test_short_title_in_english_and_hindi():
    """Browser check 14 Dec: the title was the whole day-by-day text (shown twice on the alert
    page, English in Hindi mode). Now a short title in both languages; the days stay the text."""
    item = parse_district(CFG, DEHRADUN, recorded(), NOW, is_mock=False)
    assert item.extra["titles"] == {
        "en": "IMD Yellow warning: Cold Wave, Ground Frost, Fog - Dehradun",
        "hi": "IMD पीली चेतावनी: शीत लहर, पाला, कोहरा - देहरादून"}


def test_map_pin_uses_the_short_title_in_each_language(imd):
    from fastapi.testclient import TestClient

    from cheqworld.main import create_app

    ingest_items(imd, [live(d1=("15", 2))("2026-12-14T10:00:00Z")])
    with TestClient(create_app(imd)) as client:
        en = client.get("/v1/alerts?lang=en").json()["alerts"][0]
        hi = client.get("/v1/alerts?lang=hi").json()["alerts"][0]
    assert en["title"] == "IMD Orange warning: Fog - Chamoli"
    assert hi["title"] == "IMD नारंगी चेतावनी: कोहरा - चमोली"


# ------------------------------------------- categories from IMD's codes (bug B, 14 Dec 2026)
NEW_WEATHER = ("cold_wave", "frost", "heat_wave", "hailstorm", "strong_wind", "heavy_snow")


def test_categories_come_from_imd_codes():
    """Bug B: 6 'Cold Wave, Ground Frost' warnings were 'other' and Rudraprayag's was
    'road_blockage' (AI model 0.92). IMD's own codes now decide (Omar 14 Dec: add 6 categories)."""
    item = parse_district(CFG, DEHRADUN, recorded(), NOW, is_mock=False)   # codes 12,14,15
    assert item.extra["source_categories"] == ["cold_wave", "frost", "fog"]
    rain = parse_district(CFG, DEHRADUN, answer(d1=("2,4", 3), d2=("16,5", 3)), NOW,
                          is_mock=False)
    assert rain.extra["source_categories"] == ["heavy_rain", "thunderstorm_lightning",
                                               "hailstorm"]
    odd = parse_district(CFG, DEHRADUN, answer(d1=("18", 3)), NOW, is_mock=False)
    assert odd.extra["source_categories"] == []


def test_every_imd_code_maps_to_a_weather_category():
    from cheqworld.config_files import load_taxonomy

    taxonomy = load_taxonomy(Settings(_env_file=None).config_dir)
    topics = {c.id: taxonomy.topic_of(c.id) for c in taxonomy.categories}
    for code, entry in CFG["codes"].items():
        if code == 1:
            continue
        assert topics.get(entry["category"]) == "weather", (code, entry)
    assert all(topics.get(c) == "weather" for c in NEW_WEATHER)


def test_new_weather_categories_have_names_and_a_severity():
    from cheqworld.config_files import load_alert_rules

    rules = load_alert_rules(Settings(_env_file=None).config_dir)
    for c in NEW_WEATHER:
        assert set(rules.fast_alerts["hazard_names"][c]) == {"en", "hi"}, c
        assert c in rules.severity["defaults"]["moderate"], c


class _LoudModel:
    """Would call every IMD warning a road blockage (as mDeBERTa did for Rudraprayag)."""
    calls = 0

    def scores(self, text):
        _LoudModel.calls += 1
        return {"road_blockage": 0.92}


def test_ai_model_is_never_used_for_imd_items(imd, monkeypatch):
    monkeypatch.setattr("cheqworld.ingestion.pipeline.get_category_model", lambda _s: _LoudModel())
    _LoudModel.calls = 0
    ingest_items(imd, [live(d1=("12,14", 3))("2026-12-14T10:00:00Z")])
    rows = asyncio.run(_categories(imd))
    assert rows == [("cold_wave", "source_code"), ("frost", "source_code")]
    assert _LoudModel.calls == 0


def test_topic_weather_lists_the_imd_warning(imd):
    from fastapi.testclient import TestClient

    from cheqworld.main import create_app

    ingest_items(imd, [live(d1=("12,14", 3))("2026-12-14T10:00:00Z")])
    with TestClient(create_app(imd)) as client:
        weather = client.get("/v1/alerts?topic=weather").json()["alerts"]
    assert [a["source_kind"] for a in weather] == ["official_warning"]
    assert weather[0]["categories"][:2] == ["cold_wave", "frost"]


async def _categories(s):
    from apiutil import run_db
    from sqlalchemy import select

    from cheqworld.db import tables as t

    c = t.event_categories

    async def go(conn):
        rows = await conn.execute(select(c.c.label, c.c.method).order_by(c.c.position))
        return [tuple(r) for r in rows]
    return await run_db(s, go)


# ------------------------------------- District risk in Hindi (bug E, browser check 14 Dec)
def test_imd_item_carries_hindi_hazard_names():
    item = parse_district(CFG, DEHRADUN, recorded(), NOW, is_mock=False)
    assert item.extra["event_hi"] == "शीत लहर, पाला, कोहरा"


def test_district_risk_in_hindi(settings, tmp_path):
    """'MEDIUM: Official warning by IMD: Cold Wave, Ground Frost (Moderate)' stayed English on
    the Hindi page: /v1/risk/districts had no lang. Without lang it stays as before."""
    from fastapi.testclient import TestClient
    from test_risk import seed

    from cheqworld.main import create_app

    s = settings.model_copy(update={"sources_use_permitted": "imd_district_warning"})
    seed(s, tmp_path, [live(d1=("12,15", 3))("2026-12-14T10:00:00Z")])
    with TestClient(create_app(s)) as client:
        en = {d["district"]: d for d in client.get("/v1/risk/districts").json()["districts"]}
        body = client.get("/v1/risk/districts?lang=hi").json()
    hi = {d["district"]: d for d in body["districts"]}
    assert en["Chamoli"]["summary"] == (
        "Moderate: Official warning by IMD: Cold Wave, Fog (Moderate)")
    assert hi["Chamoli"]["summary"] == "मध्यम: IMD की सरकारी चेतावनी: शीत लहर, कोहरा (मध्यम)"
    assert hi["Dehradun"]["summary"] == ("कोई ज्ञात चेतावनी नहीं। इसका मतलब यह नहीं कि इलाका "
                                         "सुरक्षित है।")
    assert "सुरक्षित" in body["notice"] and all(
        any("ऀ" <= ch <= "ॿ" for ch in w) for w in body["warnings"])


def test_official_warning_label_is_verified_and_still_a_warning(imd):
    """Fix H (browser check 14 Dec 2026): no 'API suggestion' wording. Since 16 Dec 2026 (Omar)
    an IMD warning is VERIFIED (official source) and still 'a warning, not confirmation'."""
    from fastapi.testclient import TestClient

    from cheqworld.main import create_app

    ingest_items(imd, [live(d1=("15", 3))("2026-12-14T10:00:00Z")])
    with TestClient(create_app(imd)) as client:
        en = client.get("/v1/alerts?lang=en").json()["alerts"][0]
        hi = client.get("/v1/alerts?lang=hi").json()["alerts"][0]
    assert en["label"] == ("VERIFIED - official warning (IMD). "
                           "A warning, not confirmation of damage.")
    assert hi["label"] == "सत्यापित - सरकारी चेतावनी (IMD)। यह चेतावनी है, नुकसान की पुष्टि नहीं।"
    assert en["state"] == hi["state"] == "verified"
