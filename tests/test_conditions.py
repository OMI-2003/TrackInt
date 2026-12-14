"""Forecast advisories (11 Dec 2026, idea from TraQint's conditions rules): Open-Meteo rain /
snow / gusts and GloFAS river discharge are stored as facts; rules turn them into watch / warning
advisories at GET /v1/conditions (EN + HI, numbers + thresholds shown, never "safe"). No network."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from apiutil import api_settings, run_db
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from cheqworld.conditions import rules as R
from cheqworld.conditions.config import load_conditions
from cheqworld.conditions.facts import Fact
from cheqworld.conditions.store import cleanup_runs, save_run
from cheqworld.config import Settings
from cheqworld.connectors.open_meteo import (
    OpenMeteoFloodConnector,
    OpenMeteoForecastConnector,
    flood_url,
    forecast_url,
    parse_flood,
    parse_forecast,
)
from cheqworld.db import tables as t
from cheqworld.main import create_app

NOW = datetime(2026, 12, 11, 12, 20, tzinfo=UTC)
CFG = load_conditions(Settings(_env_file=None).config_dir)


def hourly(start: datetime, rain: list[float], snow=None, gust=None) -> dict:
    n = len(rain)
    return {"latitude": 30.0, "longitude": 78.0, "hourly": {
        "time": [(start + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(n)],
        "precipitation": rain, "snowfall": snow or [0.0] * n,
        "wind_gusts_10m": gust or [10.0] * n}}


# ---------------------------------------------------------------- connectors (parsing)

def test_forecast_url_asks_for_every_point_in_one_call():
    url = forecast_url(CFG)
    assert url.startswith("https://api.open-meteo.com/v1/forecast?")
    assert url.count("%2C") >= 2 * (len(CFG["points"]) - 1)   # lat and lon lists
    assert "precipitation" in url and "snowfall" in url and "wind_gusts_10m" in url
    assert "forecast_days=4" in url and "timezone=UTC" in url


def test_forecast_is_summed_into_three_day_windows_from_now():
    start = datetime(2026, 12, 11, 0, 0, tzinfo=UTC)
    # 12 past hours (ignored), then 24 h of 3 mm, 24 h of 1 mm, 24 h of 0 mm, rest 9 mm.
    rain = [50.0] * 12 + [3.0] * 24 + [1.0] * 24 + [0.0] * 24 + [9.0] * 12
    snow = [0.0] * 12 + [0.5] * 24 + [0.0] * 60
    gust = [99.0] * 12 + [40.0] * 23 + [61.0] + [20.0] * 60
    payload = [hourly(start, rain, snow, gust)] * len(CFG["points"])
    batch = parse_forecast(payload, CFG, NOW)
    facts = [f for f in batch.facts if f.place_key == "dehradun"]
    by = {(f.kind, f.extra["window"]): f.value for f in facts}
    assert by[("rain_mm_24h", 1)] == 72.0 and by[("rain_mm_24h", 2)] == 24.0
    assert by[("rain_mm_24h", 3)] == 0.0
    assert by[("snow_cm_24h", 1)] == 12.0
    assert by[("gust_kmh_max", 1)] == 61.0
    first = next(f for f in facts if f.extra["window"] == 1)
    assert first.window_start == datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
    assert first.window_end == datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
    assert batch.payload == payload                   # the raw answer is kept (reproducible)


def test_flood_reads_now_peak_and_30_day_median():
    today = NOW.date()
    days = [(today + timedelta(days=i)).isoformat() for i in range(-30, 7)]
    flow = [100.0] * 30 + [120.0, 300.0, 420.0, 200.0, 90.0, 80.0, 70.0]
    payload = [{"daily": {"time": days, "river_discharge": flow}}] * len(CFG["rivers"])
    batch = parse_flood(payload, CFG, NOW)
    got = {f.kind: f for f in batch.facts if f.place_key == "bhagirathi_uttarkashi"}
    assert got["river_now_m3s"].value == 120.0
    assert got["river_base_m3s_30d"].value == 100.0
    assert got["river_peak_m3s_3d"].value == 420.0
    assert got["river_peak_m3s_3d"].extra["peak_day"] == (today + timedelta(days=2)).isoformat()
    assert "past_days=30" in flood_url(CFG) and "river_discharge" in flood_url(CFG)


# ---------------------------------------------------------------- rules

def fact(kind, key, value, window=1, **extra):
    start = NOW + timedelta(hours=24 * (window - 1))
    return Fact(kind=kind, place_key=key, value=value, unit="", window_start=start,
                window_end=start + timedelta(hours=24), extra={"window": window, **extra})


@pytest.mark.parametrize("mm, level, word", [(60.0, None, None), (70.0, "watch", "heavy"),
                                             (130.0, "warning", "very heavy"),
                                             (210.0, "warning", "extremely heavy")])
def test_rain_levels_follow_imd_categories(mm, level, word):
    out = R.advisories(CFG, [fact("rain_mm_24h", "joshimath", mm)], NOW, "en")
    if level is None:
        assert out == []
        return
    [a] = out
    assert (a["hazard"], a["level"]) == ("rain", level)
    assert word in a["title"] and f"{mm:g} mm" in a["detail"]
    assert "Landslides" in a["detail"]                 # Chamoli is a hill district
    assert a["threshold"] in (64.5, 115.6, 204.5)


def test_plains_get_no_landslide_sentence():
    [a] = R.advisories(CFG, [fact("rain_mm_24h", "haridwar", 80.0)], NOW, "en")
    assert "Landslides" not in a["detail"]


def test_snow_wind_and_hindi():
    out = R.advisories(CFG, [fact("snow_cm_24h", "kedarnath", 35.0),
                             fact("gust_kmh_max", "almora", 55.0)], NOW, "hi")
    assert {(a["hazard"], a["level"]) for a in out} == {("snow", "warning"), ("wind", "watch")}
    assert all("चेतावनी" in a["title"] or "सावधान" in a["title"] for a in out)


def test_river_needs_both_ratio_and_rise():
    def river(now_v, peak, base):
        return [fact("river_now_m3s", "ganga_rishikesh", now_v),
                fact("river_peak_m3s_3d", "ganga_rishikesh", peak, peak_day="2026-12-13"),
                fact("river_base_m3s_30d", "ganga_rishikesh", base)]
    [warn] = R.advisories(CFG, river(400.0, 1000.0, 300.0), NOW, "en")
    assert (warn["hazard"], warn["level"]) == ("river", "warning")
    assert "Ganga near Rishikesh" in warn["title"] and "3.3x" in warn["detail"]
    assert (warn["threshold"], warn["threshold_unit"]) == (3.0, "x 30-day median")
    assert warn["threshold_rise_m3s"] == 250.0 and warn["unit"] == "m3/s"
    assert R.advisories(CFG, river(60.0, 150.0, 50.0), NOW, "en") == []   # 3x but only +100


def test_windows_that_are_over_are_dropped():
    old = fact("rain_mm_24h", "joshimath", 150.0)
    assert R.advisories(CFG, [old], NOW + timedelta(hours=25), "en") == []


def test_texts_never_promise_safety():
    import json
    blob = json.dumps(CFG["texts"], ensure_ascii=False).lower()
    assert "does not mean safe" in blob
    assert blob.count("safe") == 1


# ---------------------------------------------------------------- storage + API

def _permitted(pg_url, tmp_path, **kw):
    s = api_settings(pg_url, tmp_path)
    return s.model_copy(update=kw)


def _store(s, source_id, facts, at, is_mock=False):
    async def go(conn):
        from cheqworld.conditions.facts import FactBatch
        await save_run(conn, source_id, FactBatch(payload={"x": 1}, facts=facts), at, is_mock)
    asyncio.run(run_db(s, go))


def _get(s, **params):
    with TestClient(create_app(s)) as client:
        return client.get("/v1/conditions", params=params)


def test_conditions_api_shows_permitted_fresh_advisories(pg_url, tmp_path):
    s = _permitted(pg_url, tmp_path, sources_use_permitted="open_meteo_forecast",
                   sources_terms_accepted="open_meteo_forecast")
    now = datetime.now(UTC)
    f = Fact(kind="rain_mm_24h", place_key="joshimath", value=140.0, unit="mm",
             window_start=now, window_end=now + timedelta(hours=24), extra={"window": 1})
    _store(s, "open_meteo_forecast", [f], now)
    res = _get(s, lang="en")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["rules_version"] == "conditions-1"
    assert "does not mean safe" in body["notice"]
    [a] = body["advisories"]
    assert (a["level"], a["place_name"], a["district"]) == ("warning", "Joshimath", "Chamoli")
    assert a["location"] == {"lat": 30.555, "lon": 79.565}
    assert a["source_id"] == "open_meteo_forecast" and not a["is_mock"]
    assert body["summary"] == {"warning": 1, "watch": 0}
    src = {x["id"]: x for x in body["sources"]}
    assert src["open_meteo_forecast"]["shown"] and not src["open_meteo_forecast"]["stale"]
    assert "Open-Meteo" in src["open_meteo_forecast"]["attribution"]
    assert _get(s, lang="hi").json()["advisories"][0]["title"].startswith("चेतावनी")


def test_not_permitted_or_stale_shows_nothing(pg_url, tmp_path):
    now = datetime.now(UTC)
    f = Fact(kind="rain_mm_24h", place_key="joshimath", value=140.0, unit="mm",
             window_start=now, window_end=now + timedelta(hours=24), extra={"window": 1})
    s = _permitted(pg_url, tmp_path, sources_use_permitted="")
    _store(s, "open_meteo_forecast", [f], now)
    body = _get(s).json()
    assert body["advisories"] == [] and not body["sources"][0]["shown"]
    s2 = s.model_copy(update={"sources_use_permitted": "open_meteo_forecast",
                              "sources_terms_accepted": "open_meteo_forecast"})
    asyncio.run(run_db(s2, lambda c: c.execute(t.fact_runs.update().values(
        fetched_at=now - timedelta(hours=13)))))
    body = _get(s2).json()
    assert body["advisories"] == []
    assert body["sources"][0]["stale"] is True


def test_mock_runs_show_only_in_mock_mode_and_are_labelled(pg_url, tmp_path):
    from cheqworld.config_files import load_sources, load_taxonomy
    from cheqworld.db import create_engine
    from cheqworld.ingestion.pipeline import PipelineContext
    from cheqworld.jobs.runner import run_connector
    s = _permitted(pg_url, tmp_path, mock_mode=True)

    async def go():
        engine = create_engine(s)
        ctx = PipelineContext(engine=engine, settings=s, taxonomy=load_taxonomy(s.config_dir))
        reg = load_sources(s.config_dir)
        try:
            a = await run_connector(ctx, reg, "open_meteo_forecast", mock=True, triggered_by="t")
            b = await run_connector(ctx, reg, "open_meteo_flood", mock=True, triggered_by="t")
            async with engine.connect() as conn:
                n = (await conn.execute(select(func.count()).select_from(t.facts))).scalar()
                ev = (await conn.execute(select(func.count()).select_from(t.events))).scalar()
        finally:
            await engine.dispose()
        return a, b, n, ev
    a, b, n, ev = asyncio.run(go())
    assert a["new"] > 0 and b["new"] > 0 and n == a["new"] + b["new"]
    assert ev == 0                                  # facts never become review items
    body = _get(s).json()
    assert body["advisories"] and all(x["is_mock"] for x in body["advisories"])
    hazards = {x["hazard"] for x in body["advisories"]}
    assert {"rain", "snow", "river"} <= hazards
    assert _get(s.model_copy(update={"mock_mode": False})).json()["advisories"] == []


def test_old_runs_are_cleaned_up(pg_url, tmp_path):
    s = _permitted(pg_url, tmp_path)
    now = datetime.now(UTC)
    _store(s, "open_meteo_forecast", [], now - timedelta(days=31))
    _store(s, "open_meteo_forecast", [], now)
    removed = asyncio.run(run_db(s, lambda c: cleanup_runs(c, now, keep_days=30)))
    assert removed == 1


def test_connectors_produce_facts():
    assert OpenMeteoForecastConnector().produces == "facts"
    assert OpenMeteoFloodConnector().produces == "facts"


def test_withdrawn_terms_hide_live_forecasts(pg_url, tmp_path):
    now = datetime.now(UTC)
    f = Fact(kind="rain_mm_24h", place_key="joshimath", value=140.0, unit="mm",
             window_start=now, window_end=now + timedelta(hours=24), extra={"window": 1})
    s = _permitted(pg_url, tmp_path, sources_use_permitted="open_meteo_forecast",
                   sources_terms_accepted="")
    _store(s, "open_meteo_forecast", [f], now)
    body = _get(s).json()
    assert body["advisories"] == [] and body["sources"][0]["shown"] is False
    ok = s.model_copy(update={"sources_terms_accepted": "open_meteo_forecast"})
    assert _get(ok).json()["advisories"]


# ------------------------------------- Hindi forecast card (bug E, browser check 14 Dec 2026)
def test_forecast_window_in_hindi_months():
    """'16 Dec 14:30-17 Dec 14:30 IST' stayed English on the Hindi page."""
    f = fact("rain_mm_24h", "joshimath", 1.0)        # NOW 11 Dec 12:20 UTC = 17:50 IST
    assert R._window(f, "en") == "11 Dec 17:50-12 Dec 17:50 IST"
    assert R._window(f, "hi") == "11 दिसंबर 17:50-12 दिसंबर 17:50 IST"


def test_conditions_sources_and_details_in_hindi(pg_url, tmp_path):
    s = _permitted(pg_url, tmp_path, sources_use_permitted="open_meteo_forecast",
                   sources_terms_accepted="open_meteo_forecast")
    now = datetime.now(UTC)
    f = Fact(kind="rain_mm_24h", place_key="joshimath", value=140.0, unit="mm",
             window_start=now, window_end=now + timedelta(hours=24), extra={"window": 1})
    _store(s, "open_meteo_forecast", [f], now)
    body = _get(s, lang="hi").json()
    src = {x["id"]: x for x in body["sources"]}
    assert src["open_meteo_forecast"]["attribution"].startswith("मौसम डेटा: Open-Meteo.com")
    months = ("जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर",
              "अक्टूबर", "नवंबर", "दिसंबर")
    assert any(m in body["advisories"][0]["detail"] for m in months)
    assert "Open-Meteo" in {x["id"]: x for x in _get(s, lang="en").json()["sources"]}[
        "open_meteo_forecast"]["attribution"]


def test_demo_forecast_card_names_the_district_in_hindi(settings):
    from test_pages import page

    text = page(settings, "/demo").text
    assert 'a.place_name + " · " + districtName(a.district)' in text
