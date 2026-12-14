"""GDACS connector (11 Dec 2026; source idea and endpoint from TraQint, credit A. Chakraborty).

GDACS (Global Disaster Alert and Coordination System, UN + European Commission JRC) publishes
alerts for floods, tropical cyclones, volcanoes, droughts and wildfires with a Green / Orange /
Red level. We keep CURRENT events whose point lies within ~300 km of Uttarakhand, as
"international disaster alert" API suggestions (not an Indian official warning). Earthquakes are
skipped: USGS and EMSC already cover them. The text is written by us from the fields; GDACS's own
name/description is never used as public text. Licence: gated (terms not confirmed for reuse).
"""

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx

from cheqworld.config import Settings
from cheqworld.connectors.base import Connector, ConnectorError, load_fixture
from cheqworld.connectors.usgs import RADIUS_KM, _distance_km
from cheqworld.core.enums import ReportType, SourceType
from cheqworld.core.hashing import content_hash
from cheqworld.core.timeutil import parse_datetime
from cheqworld.schemas.common import GeoPoint, SourceRef, Timestamps
from cheqworld.schemas.records import RawItem

SOURCE_ID = "gdacs"
BASE_URL = "https://www.gdacs.org/gdacsapi/api/events/geteventlist/SEARCH"
ATTRIBUTION = ("Source: GDACS (Global Disaster Alert and Coordination System, UN and European "
               "Commission). Not India's official authority.")
EVENT_TYPES = {"FL": "flood", "TC": "tropical cyclone", "VO": "volcano", "DR": "drought",
               "WF": "wildfire"}
LEVELS = ("Green", "Orange", "Red")
LOOKBACK_DAYS = 7
# gdacs.org often needs 50+ s to answer (live, 13-14 Dec 2026); the shared 20 s wait made most
# polls fail. Only the read wait is longer; it stays under the 120 s poll limit (POLL_TIME_LIMIT_S).
READ_WAIT_S = 90.0


def list_url(now: datetime) -> str:
    return BASE_URL + "?" + urlencode({
        "eventlist": ";".join(EVENT_TYPES), "alertlevel": ";".join(LEVELS),
        "fromDate": (now - timedelta(days=LOOKBACK_DAYS)).date().isoformat(),
        "toDate": now.date().isoformat()})


def _utc(value: Any) -> datetime | None:
    """GDACS dates are UTC without a zone mark."""
    dt = parse_datetime(value) if value else None
    if dt is not None and dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def parse_gdacs(data: dict, now: datetime, is_mock: bool) -> list[RawItem]:
    items = []
    for feature in data.get("features") or []:
        p = feature.get("properties") or {}
        etype = str(p.get("eventtype") or "")
        coords = (feature.get("geometry") or {}).get("coordinates") or []
        try:
            lon, lat = float(coords[0]), float(coords[1])
        except (IndexError, TypeError, ValueError):
            continue
        if (etype not in EVENT_TYPES or str(p.get("iscurrent")).lower() != "true"
                or p.get("eventid") is None or _distance_km(lat, lon) > RADIUS_KM):
            continue
        level = p.get("alertlevel") if p.get("alertlevel") in LEVELS else "Green"
        country = str(p.get("country") or "").split(",")[0].strip() or "region not given"
        text = f"GDACS {level} alert: {EVENT_TYPES[etype]} ({country})."
        # One item per event and level (review 11 Dec 2026): GDACS adds an episode almost daily;
        # only a change of level is new for the map.
        ext_id = f"gdacs-{etype}{p['eventid']}-{level}"
        start, latest = _utc(p.get("fromdate")), _utc(p.get("todate"))
        report = (p.get("url") or {}).get("report") if isinstance(p.get("url"), dict) else None
        name = "GDACS"
        items.append(RawItem(
            source=SourceRef(id=SOURCE_ID, name=("MOCK: " + name) if is_mock else name,
                             type=SourceType.RECOGNIZED_ORG, attribution=ATTRIBUTION, url=report),
            report_type=ReportType.FEED_ITEM,
            external_id=ext_id,
            original_text=text,
            original_url=report,
            submitted_location=GeoPoint.from_latlon(lat, lon),
            # An ongoing event is timed by its latest GDACS update, so it is not "past".
            timestamps=Timestamps(received_at=now, retrieved_at=now,
                                  event_time=latest or start or now),
            raw_payload=json.dumps(feature, ensure_ascii=False),
            content_hash=content_hash(text, [], ext_id),
            is_mock=is_mock,
            extra={"alert_level": level, "event_type": etype, "gdacs_event_id": p["eventid"],
                   "episode_id": p.get("episodeid"),
                   "started_at": start.isoformat() if start else None,
                   "distance_from_uttarakhand_km": round(_distance_km(lat, lon))},
        ))
    return items


class GdacsConnector(Connector):
    source_id = SOURCE_ID

    async def fetch_live(self, client: httpx.AsyncClient, settings: Settings, now: datetime):
        try:
            wait = client.timeout
            resp = await client.get(list_url(now), timeout=httpx.Timeout(
                connect=wait.connect, read=READ_WAIT_S, write=wait.write, pool=wait.pool))
            if resp.status_code == 204:
                return []
            resp.raise_for_status()
            data = resp.json()
        except httpx.HTTPStatusError as exc:
            raise ConnectorError(f"GDACS returned HTTP {exc.response.status_code}") from None
        except ValueError as exc:
            raise ConnectorError("GDACS did not return valid JSON") from exc
        return parse_gdacs(data, now, is_mock=False)

    def fetch_mock(self, settings: Settings, now: datetime):
        return parse_gdacs(json.loads(load_fixture("gdacs_mock.json", now)), now, is_mock=True)
