"""Forecast facts -> advisories (pure functions: no database, no clock of their own).

Rules and texts: config/conditions.yaml. A window that is already over is never used (only
present and future). Every advisory carries its number, threshold, source and window, so it can
be re-derived from the stored facts and `version`. Never says "safe".
"""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from cheqworld.conditions.facts import Fact

IST = timezone(timedelta(hours=5, minutes=30))
LEVEL_RANK = {"watch": 1, "warning": 2}


def _t(node: dict, lang: str) -> str:
    return node.get(lang) or node["en"]


HINDI_MONTHS = ("जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर",
                "अक्टूबर", "नवंबर", "दिसंबर")


def _window(f: Fact, lang: str = "en") -> str:
    """Forecast window in IST; Hindi month names on Hindi pages (browser check 14 Dec 2026)."""
    a, b = f.window_start.astimezone(IST), f.window_end.astimezone(IST)
    if lang == "hi":
        def day(d):
            return f"{d.day:02d} {HINDI_MONTHS[d.month - 1]} {d:%H:%M}"
        return f"{day(a)}-{day(b)} IST"
    return f"{a:%d %b %H:%M}-{b:%d %b %H:%M} IST"


def _num(v: float) -> str:
    return f"{round(v, 1):g}"


def _base(cfg: dict, f: Fact, hazard: str, level: str, value: float, threshold: float,
          unit: str, title: str, detail: str, source_id: str) -> dict[str, Any]:
    place = cfg["places"][f.place_key]
    return {"id": f"{source_id}:{hazard}:{f.place_key}:{f.window_start:%Y%m%d%H}",
            "hazard": hazard, "level": level, "title": title, "detail": detail,
            "place_key": f.place_key, "place_kind": place["kind"], "district": place["district"],
            "location": {"lat": place["lat"], "lon": place["lon"]}, "value": round(value, 1),
            "unit": unit, "threshold": threshold, "threshold_unit": unit,
            "window_start": f.window_start,
            "window_end": f.window_end, "source_id": source_id}


def _level(value: float, th: dict) -> str | None:
    if value >= th["warning"]:
        return "warning"
    if value >= th["watch"]:
        return "watch"
    return None


def _weather(cfg: dict, f: Fact, lang: str) -> dict | None:
    tx, th = cfg["texts"], cfg["thresholds"]
    place = cfg["places"][f.place_key]
    lw = lambda lv: _t(tx["levels"][lv], lang)   # noqa: E731
    if f.kind == "rain_mm_24h":
        rth = th["rain_mm_24h"]
        level = _level(f.value, rth)
        if not level:
            return None
        cat = "extreme" if f.value >= rth["extreme"] else level
        threshold = rth[cat]
        title = _t(tx["rain"]["title"], lang).format(
            level_word=lw(level), category=_t(tx["rain"]["category"][cat], lang))
        detail = _t(tx["rain"]["detail"], lang).format(
            value=_num(f.value), window=_window(f, lang), threshold=_num(threshold))
        if place["district"] in cfg["hill_districts"]:
            detail += " " + _t(tx["landslide"], lang)
        return _base(cfg, f, "rain", level, f.value, threshold, "mm", title, detail,
                     "open_meteo_forecast")
    key = {"snow_cm_24h": ("snow", "snow_cm_24h", "cm"),
           "gust_kmh_max": ("wind", "gust_kmh", "km/h")}.get(f.kind)
    if key is None:
        return None
    hazard, th_key, unit = key
    level = _level(f.value, th[th_key])
    if not level:
        return None
    threshold = th[th_key][level]
    title = _t(tx[hazard]["title"], lang).format(level_word=lw(level))
    detail = _t(tx[hazard]["detail"], lang).format(
        value=_num(f.value), window=_window(f, lang), threshold=_num(threshold))
    return _base(cfg, f, hazard, level, f.value, threshold, unit, title, detail,
                 "open_meteo_forecast")


def _river(cfg: dict, key: str, facts: dict[str, Fact], lang: str) -> dict | None:
    peak, base = facts.get("river_peak_m3s_3d"), facts.get("river_base_m3s_30d")
    if peak is None or base is None or base.value <= 0:
        return None
    th, tx = cfg["thresholds"]["river"], cfg["texts"]
    ratio, rise = peak.value / base.value, peak.value - base.value
    if ratio >= th["warning_ratio"] and rise >= th["warning_rise_m3s"]:
        level, t_ratio, t_rise = "warning", th["warning_ratio"], th["warning_rise_m3s"]
    elif ratio >= th["watch_ratio"] and rise >= th["watch_rise_m3s"]:
        level, t_ratio, t_rise = "watch", th["watch_ratio"], th["watch_rise_m3s"]
    else:
        return None
    name = _t({"en": cfg["places"][key]["en"], "hi": cfg["places"][key]["hi"]}, lang)
    title = _t(tx["river"]["title"], lang).format(
        level_word=_t(tx["levels"][level], lang), place=name)
    detail = _t(tx["river"]["detail"], lang).format(
        peak=_num(peak.value), peak_day=peak.extra.get("peak_day", "?"), ratio=_num(ratio),
        base=_num(base.value), threshold_ratio=_num(t_ratio), threshold_rise=_num(t_rise))
    out = _base(cfg, peak, "river", level, peak.value, t_ratio, "m3/s", title, detail,
                "open_meteo_flood")
    out["ratio"] = round(ratio, 2)
    out["threshold_unit"] = "x 30-day median"      # `threshold` is a ratio, not m3/s
    out["threshold_rise_m3s"] = t_rise
    return out


def advisories(cfg: dict, facts: list[Fact], now: datetime, lang: str) -> list[dict[str, Any]]:
    lang = "hi" if lang == "hi" else "en"
    out: list[dict] = []
    rivers: dict[str, dict[str, Fact]] = defaultdict(dict)
    for f in facts:
        if f.place_key not in cfg["places"]:
            continue
        if f.kind.startswith("river_"):
            rivers[f.place_key][f.kind] = f
            continue
        if f.window_end <= now:      # over: only present and future
            continue
        a = _weather(cfg, f, lang)
        if a:
            out.append(a)
    for key, kinds in rivers.items():
        a = _river(cfg, key, kinds, lang)
        if a:
            out.append(a)
    for a in out:
        a["place_name"] = _t({"en": cfg["places"][a["place_key"]]["en"],
                              "hi": cfg["places"][a["place_key"]]["hi"]}, lang)
    out.sort(key=lambda a: (-LEVEL_RANK[a["level"]], a["window_start"], a["place_key"]))
    return out
