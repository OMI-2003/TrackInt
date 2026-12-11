"""Open-Meteo forecast + GloFAS river discharge (11 Dec 2026; sources and river points from
TraQint, credit A. Chakraborty). These connectors produce FACTS (numbers for the forecast
advisories at GET /v1/conditions), never review items.

- Forecast: hourly rain, snowfall and wind gusts for every point in config/conditions.yaml, in
  ONE request; summed into three 24 h windows starting at the current hour.
- Flood: daily GloFAS river discharge for every river point, 30 past days + 7 forecast days, in
  ONE request; gives today's flow, the 3-day peak (and its day) and the 30-day median.
Licence: Open-Meteo's free API is for non-commercial use (licence `non_commercial`, needs
SOURCES_TERMS_ACCEPTED); data CC BY 4.0. Mock data is generated around "now" and labelled MOCK.
"""

import statistics
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx

from cheqworld.conditions.config import load_conditions
from cheqworld.conditions.facts import Fact, FactBatch
from cheqworld.config import Settings
from cheqworld.connectors.base import Connector, ConnectorError

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
FLOOD_URL = "https://flood-api.open-meteo.com/v1/flood"
WINDOWS = 3
PEAK_DAYS = 3   # today + the next 3 days


def _coords(places: list[dict]) -> dict[str, str]:
    return {"latitude": ",".join(f"{p['lat']:.4f}" for p in places),
            "longitude": ",".join(f"{p['lon']:.4f}" for p in places)}


def forecast_url(cfg: dict) -> str:
    return FORECAST_URL + "?" + urlencode({
        **_coords(cfg["points"]), "hourly": "precipitation,snowfall,wind_gusts_10m",
        "forecast_days": 4, "timezone": "UTC", "wind_speed_unit": "kmh"})


def flood_url(cfg: dict) -> str:
    return FLOOD_URL + "?" + urlencode({
        **_coords(cfg["rivers"]), "daily": "river_discharge", "past_days": 30,
        "forecast_days": 7})


def _as_list(payload: Any) -> list[dict]:
    return payload if isinstance(payload, list) else [payload]


def _hour(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


def parse_forecast(payload: Any, cfg: dict, now: datetime) -> FactBatch:
    start = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
    facts: list[Fact] = []
    for place, loc in zip(cfg["points"], _as_list(payload), strict=False):
        h = loc.get("hourly") or {}
        times = [_hour(x) for x in h.get("time") or []]
        series = {k: h.get(k) or [] for k in ("precipitation", "snowfall", "wind_gusts_10m")}
        for w in range(WINDOWS):
            a, b = start + timedelta(hours=24 * w), start + timedelta(hours=24 * (w + 1))
            idx = [i for i, t in enumerate(times) if a <= t < b]
            if len(idx) < 20:      # not enough hours in the answer for a 24 h window
                continue

            def vals(key: str, idx: list[int] = idx, series: dict = series) -> list[float]:
                return [float(series[key][i]) for i in idx
                        if i < len(series[key]) and series[key][i] is not None]
            extra = {"window": w + 1}
            facts.append(Fact("rain_mm_24h", place["key"], round(sum(vals("precipitation")), 1),
                              "mm", a, b, extra))
            facts.append(Fact("snow_cm_24h", place["key"], round(sum(vals("snowfall")), 1),
                              "cm", a, b, extra))
            gusts = vals("wind_gusts_10m")
            if gusts:
                facts.append(Fact("gust_kmh_max", place["key"], round(max(gusts), 1), "km/h",
                                  a, b, extra))
    return FactBatch(payload=payload, facts=facts)


def parse_flood(payload: Any, cfg: dict, now: datetime) -> FactBatch:
    today = now.astimezone(UTC).date()
    day0 = datetime(today.year, today.month, today.day, tzinfo=UTC)
    end = day0 + timedelta(days=PEAK_DAYS + 1)
    facts: list[Fact] = []
    for river, loc in zip(cfg["rivers"], _as_list(payload), strict=False):
        d = loc.get("daily") or {}
        rows = [(datetime.fromisoformat(t).date(), v) for t, v in
                zip(d.get("time") or [], d.get("river_discharge") or [], strict=False)
                if v is not None]
        past = [float(v) for day, v in rows if day < today]
        ahead = [(day, float(v)) for day, v in rows if today <= day <= today + timedelta(
            days=PEAK_DAYS)]
        now_v = next((float(v) for day, v in rows if day == today), None)
        if not past or not ahead or now_v is None:
            continue
        peak_day, peak = max(ahead, key=lambda x: x[1])
        key = river["key"]
        facts += [
            Fact("river_now_m3s", key, round(now_v, 2), "m3/s", day0, day0 + timedelta(days=1)),
            Fact("river_peak_m3s_3d", key, round(peak, 2), "m3/s", day0, end,
                 {"peak_day": peak_day.isoformat()}),
            Fact("river_base_m3s_30d", key, round(statistics.median(past), 2), "m3/s",
                 day0 - timedelta(days=len(past)), day0),
        ]
    return FactBatch(payload=payload, facts=facts)


# ---------------------------------------------------------------- mock data (labelled MOCK)
# A storm over Garhwal: very heavy rain at Joshimath, heavy rain at Uttarkashi, heavy snow at
# Kedarnath, strong gusts at Munsiyari, the Bhagirathi near Uttarkashi rising 3x.
MOCK_RAIN = {"joshimath": 5.5, "uttarkashi": 3.0, "kedarnath": 1.0}   # mm per hour, day 1
MOCK_SNOW = {"kedarnath": 1.6}                                         # cm per hour, day 1
MOCK_GUST = {"munsiyari": 58.0}                                        # km/h, day 1


def mock_forecast(cfg: dict, now: datetime) -> list[dict]:
    start = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
    out = []
    for p in cfg["points"]:
        hours = [start + timedelta(hours=i) for i in range(72)]
        day1 = lambda i: i < 24   # noqa: E731
        out.append({"latitude": p["lat"], "longitude": p["lon"], "_mock": True, "hourly": {
            "time": [h.strftime("%Y-%m-%dT%H:%M") for h in hours],
            "precipitation": [MOCK_RAIN.get(p["key"], 0.2) if day1(i) else 0.1
                              for i in range(72)],
            "snowfall": [MOCK_SNOW.get(p["key"], 0.0) if day1(i) else 0.0 for i in range(72)],
            "wind_gusts_10m": [MOCK_GUST.get(p["key"], 20.0) if day1(i) else 15.0
                               for i in range(72)]}})
    return out


def mock_flood(cfg: dict, now: datetime) -> list[dict]:
    today = now.astimezone(UTC).date()
    days = [(today + timedelta(days=i)).isoformat() for i in range(-30, 7)]
    out = []
    for r in cfg["rivers"]:
        flow = [120.0] * 30 + ([150.0, 260.0, 380.0, 300.0, 200.0, 160.0, 140.0]
                               if r["key"] == "bhagirathi_uttarkashi" else [125.0] * 7)
        out.append({"latitude": r["lat"], "longitude": r["lon"], "_mock": True,
                    "daily": {"time": days, "river_discharge": flow}})
    return out


class _FactConnector(Connector):
    produces = "facts"

    def url(self, cfg: dict) -> str:
        raise NotImplementedError

    def parse(self, payload: Any, cfg: dict, now: datetime) -> FactBatch:
        raise NotImplementedError

    async def fetch_live(self, client: httpx.AsyncClient, settings: Settings, now: datetime):
        cfg = load_conditions(settings.config_dir)
        try:
            resp = await client.get(self.url(cfg))
            resp.raise_for_status()
            payload = resp.json()
        except httpx.HTTPStatusError as exc:
            raise ConnectorError(
                f"Open-Meteo returned HTTP {exc.response.status_code}") from None
        except ValueError as exc:
            raise ConnectorError("Open-Meteo did not return valid JSON") from exc
        batch = self.parse(payload, cfg, now)
        if not batch.facts:
            raise ConnectorError("Open-Meteo answer had no usable values")
        return batch


class OpenMeteoForecastConnector(_FactConnector):
    source_id = "open_meteo_forecast"

    def url(self, cfg: dict) -> str:
        return forecast_url(cfg)

    def parse(self, payload: Any, cfg: dict, now: datetime) -> FactBatch:
        return parse_forecast(payload, cfg, now)

    def fetch_mock(self, settings: Settings, now: datetime):
        cfg = load_conditions(settings.config_dir)
        return parse_forecast(mock_forecast(cfg, now), cfg, now)


class OpenMeteoFloodConnector(_FactConnector):
    source_id = "open_meteo_flood"

    def url(self, cfg: dict) -> str:
        return flood_url(cfg)

    def parse(self, payload: Any, cfg: dict, now: datetime) -> FactBatch:
        return parse_flood(payload, cfg, now)

    def fetch_mock(self, settings: Settings, now: datetime):
        cfg = load_conditions(settings.config_dir)
        return parse_flood(mock_flood(cfg, now), cfg, now)
