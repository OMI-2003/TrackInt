"""IMD district warnings (14 Dec 2026; design in docs/superpowers/specs/,
2026-12-14-imd-district-warnings-design.md).

IMD's public map server (behind mausam.imd.gov.in) answers a WMS GetFeatureInfo at a point with
that district's 5-day warnings: warning codes per day (`Day_1`..`Day_5`) and a colour per day
(`Day1_Color`..). Not a documented public API (the official api.imd.gov.in needs IP
whitelisting), so the licence is gated and every answer is checked: an unknown colour is an
error, a district missing from an answer is a failure, never "no warning".

One item per district and issue, in our own words built from the codes (config/imd.yaml). The
items are official CAP-like messages in one chain per district (`chain_key`), so the newest issue
replaces the older one on the map and an all-clear (already over) removes it.
"""

import asyncio
import json
import re
from datetime import UTC, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx

from cheqworld.config import Settings
from cheqworld.config_files import load_yaml
from cheqworld.connectors.base import Connector, ConnectorError, load_fixture
from cheqworld.core.enums import ReportType, SourceType
from cheqworld.core.hashing import content_hash
from cheqworld.core.timeutil import parse_datetime
from cheqworld.schemas.common import GeoPoint, SourceRef, Timestamps
from cheqworld.schemas.records import RawItem

SOURCE_ID = "imd_district_warning"
NAME = "IMD district warnings"
ATTRIBUTION = ("Source: India Meteorological Department (district-wise warnings, public map "
               "service). A warning, not confirmation of damage.")
IST = timezone(timedelta(hours=5, minutes=30))
DAYS = 5


@lru_cache(maxsize=4)
def load_imd(config_dir: Path) -> dict[str, Any]:
    return load_yaml(Path(config_dir) / "imd.yaml")


def _plain(name: str) -> str:
    return re.sub(r"[^A-Z]", "", str(name or "").upper())


def _props_for(cfg: dict, district: dict, data: Any) -> tuple[dict, list] | None:
    """The asked district's properties and shape from an answer, or None if it is not there."""
    if not isinstance(data, dict) or not isinstance(data.get("features"), list):
        raise ConnectorError("IMD answered in an unexpected shape")
    wanted = {_plain(n) for n in district["imd"]}
    for f in data["features"]:
        p = (f or {}).get("properties") if isinstance(f, dict) else None
        if isinstance(p, dict) and _plain(p.get("District") or p.get("State_District")) in wanted:
            return p, _rings(f.get("geometry") or {})
    return None


def _rings(geometry: dict) -> list:
    """Outer rings of the district shape ([lon, lat] points, closed), for the warning area."""
    if geometry.get("type") != "MultiPolygon":
        return []
    rings = []
    for poly in geometry.get("coordinates") or []:
        if poly and len(poly[0]) >= 4:
            ring = [[float(x), float(y)] for x, y in poly[0]]
            rings.append(ring if ring[0] == ring[-1] else [*ring, ring[0]])
    return rings


def _codes(cfg: dict, text: Any, lang: str = "en") -> list[str]:
    names = []
    for part in str(text or "").split(","):
        part = part.strip()
        if not part.isdigit() or int(part) == 1:
            continue
        entry = cfg["codes"].get(int(part))
        names.append(entry[lang] if entry else f"IMD warning code {int(part)}")
    return names


def _categories(cfg: dict, texts: list[Any]) -> list[str]:
    """Our taxonomy categories from IMD's warning codes, in order, each once (bug B 14 Dec)."""
    out = []
    for text in texts:
        for part in str(text or "").split(","):
            entry = cfg["codes"].get(int(part)) if part.strip().isdigit() else None
            if entry and entry.get("category") and entry["category"] not in out:
                out.append(entry["category"])
    return out


def parse_district(cfg: dict, district: dict, data: Any, now: datetime,
                   is_mock: bool) -> RawItem | None:
    found = _props_for(cfg, district, data)
    if found is None:
        return None
    p, rings = found
    try:
        day0 = datetime.strptime(str(p["Date"]), "%Y-%m-%d").replace(tzinfo=IST)
    except (KeyError, ValueError):
        raise ConnectorError("IMD answer without a valid Date") from None
    issued = parse_datetime(p.get("updated_at")) if p.get("updated_at") else None
    if issued is not None and issued.tzinfo is None:
        issued = issued.replace(tzinfo=UTC)
    issued = issued or now

    warned = []      # (day start, colour number, hazard names, Hindi names, codes)
    for n in range(1, DAYS + 1):
        try:
            colour = int(p.get(f"Day{n}_Color"))
        except (TypeError, ValueError):
            raise ConnectorError(f"IMD answer with an unreadable colour (day {n})") from None
        if colour not in cfg["colours"]:
            raise ConnectorError(f"IMD answer with an unknown colour {colour} (day {n})")
        start = day0 + timedelta(days=n - 1)
        if cfg["colours"][colour]["cap_severity"] is None or start + timedelta(days=1) <= now:
            continue                       # green (no warning) or a day already over
        warned.append((start, colour, _codes(cfg, p.get(f"Day_{n}")) or ["warning"],
                       _codes(cfg, p.get(f"Day_{n}"), "hi") or ["चेतावनी"], p.get(f"Day_{n}")))

    signature = ";".join(f"{w[0].date()}:{w[1]}:{','.join(w[2])}" for w in warned) or "clear"
    digest = content_hash(signature, [], "")[:12]
    ext_id = f"imd-warn-{_plain(district['name'])}-{p['Date']}-{digest}"
    if warned:
        worst = min(w[1] for w in warned)                # 1 red is the worst
        colour = cfg["colours"][worst]
        days = "; ".join(f"{w[0].day} {w[0].strftime('%b')}: {', '.join(w[2])}" for w in warned)
        text = f"IMD district warning for {district['name']} ({colour['name']}): {days}."
        severity, colour_name = colour["cap_severity"], colour["name"]
        hazards = list(dict.fromkeys(h for w in warned for h in w[2]))
        hazards_hi = list(dict.fromkeys(h for w in warned for h in w[3]))
        titles = {"en": cfg["title"]["en"].format(colour=colour["name"],
                                                  hazards=", ".join(hazards),
                                                  district=district["name"]),
                  "hi": cfg["title"]["hi"].format(colour=colour["name_hi"],
                                                  hazards=", ".join(hazards_hi),
                                                  district=district.get("name_hi")
                                                  or district["name"])}
        onset, expires = warned[0][0], warned[-1][0] + timedelta(days=1)
    else:   # all clear: the newest message of the chain, already over -> the old pin leaves
        text = f"IMD: no district warning for {district['name']}."
        severity, colour_name, onset, expires = None, "Green", None, min(now, issued)
        hazards, hazards_hi, titles = [], [], None
    name = ("MOCK: " + NAME) if is_mock else NAME
    return RawItem(
        source=SourceRef(id=SOURCE_ID, name=name, type=SourceType.OFFICIAL_AGENCY,
                         attribution=ATTRIBUTION, url="https://mausam.imd.gov.in/"),
        report_type=ReportType.FEED_ITEM,
        external_id=ext_id,
        original_text=text,
        submitted_location=GeoPoint.from_latlon(district["lat"], district["lon"]),
        timestamps=Timestamps(received_at=now, retrieved_at=now, published_at=issued,
                              effective_at=min(now, issued), onset_at=onset, expires_at=expires),
        raw_payload=json.dumps({k: p.get(k) for k in (
            "District", "Date", "updated_at", *(f"Day_{n}" for n in range(1, DAYS + 1)),
            *(f"Day{n}_Color" for n in range(1, DAYS + 1)))}, ensure_ascii=False),
        content_hash=content_hash(text, [], ext_id),
        is_mock=is_mock,
        extra={"sender": cfg["sender"], "msg_type": "Alert", "references": None,
               "chain_key": f"imd:{district['name']}", "severity": severity,
               "sender_name": "IMD", "event": ", ".join(hazards) or None, "titles": titles,
               "event_hi": ", ".join(hazards_hi) or None,
               # categories from IMD's codes; the pipeline never guesses them (bug B)
               "source_categories": _categories(cfg, [w[4] for w in warned]),
               "affected_districts": [district["name"]], "area_scope": "districts",
               "colour": colour_name, "district": district["name"],
               "area_description": f"{district['name']} district", "polygons": rings,
               "circles": []},
    )


class ImdWarningsConnector(Connector):
    source_id = SOURCE_ID

    def __init__(self, pause_s: float | None = None) -> None:
        self._pause = pause_s

    async def fetch_live(self, client: httpx.AsyncClient, settings: Settings, now: datetime):
        cfg = load_imd(settings.config_dir)
        pause = cfg["pause_s"] if self._pause is None else self._pause
        wait = client.timeout
        timeout = httpx.Timeout(connect=wait.connect, read=float(cfg["read_wait_s"]),
                                write=wait.write, pool=wait.pool)
        items, problems = [], []
        for i, d in enumerate(cfg["districts"]):
            if i and pause:
                await asyncio.sleep(pause)
            try:
                resp = await client.get(cfg["wms_url"], params=_params(cfg, d), timeout=timeout)
                resp.raise_for_status()
                item = parse_district(cfg, d, resp.json(), now, is_mock=False)
            except (httpx.HTTPError, ValueError, ConnectorError) as exc:
                problems.append(f"{d['name']}: {type(exc).__name__}")
                continue
            if item is None:
                problems.append(f"{d['name']}: not in the answer")
                continue
            items.append(item)
        if not items:
            raise ConnectorError("IMD answered for no district (" + "; ".join(problems[:3]) + ")")
        return items

    def fetch_mock(self, settings: Settings, now: datetime):
        cfg = load_imd(settings.config_dir)
        data = json.loads(load_fixture("imd_mock.json", now))
        return [i for d in cfg["districts"]
                if (i := parse_district(cfg, d, data, now, is_mock=True)) is not None]


def _params(cfg: dict, d: dict) -> dict:
    step = 0.01
    return {"service": "WMS", "version": "1.1.1", "request": "GetFeatureInfo",
            "layers": cfg["layer"], "query_layers": cfg["layer"], "styles": "",
            "srs": "EPSG:4326",
            "bbox": f"{d['lon'] - step},{d['lat'] - step},{d['lon'] + step},{d['lat'] + step}",
            "width": 101, "height": 101, "x": 50, "y": 50,
            "info_format": "application/json", "feature_count": 5}
