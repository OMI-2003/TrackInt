"""EMSC earthquake connector (11 Dec 2026; source idea and endpoint from TraQint, credit
A. Chakraborty) - a second earthquake source next to USGS.

Reads the EMSC FDSN event service (seismicportal.eu) for quakes of magnitude 2.5+ within ~300 km
of Uttarakhand in the last day. EMSC also carries solutions from India's National Center for
Seismology (author "NDI"), which USGS often lacks for small local quakes. The same quake seen by
USGS and EMSC becomes ONE pin (ingestion/dedupe.py find_same_quake). Every quake is reviewed by a
moderator. The text is written by us from the numbers (magnitude, region, depth, author).
Data free to use with credit to EMSC.
"""

import json
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx

from cheqworld.config import Settings
from cheqworld.connectors.base import Connector, ConnectorError, load_fixture
from cheqworld.connectors.usgs import CENTRE, RADIUS_KM, _distance_km
from cheqworld.core.enums import ReportType, SourceType
from cheqworld.core.hashing import content_hash
from cheqworld.core.timeutil import parse_datetime
from cheqworld.schemas.common import GeoPoint, SourceRef, Timestamps
from cheqworld.schemas.records import RawItem

SOURCE_ID = "emsc_earthquakes"
BASE_URL = "https://www.seismicportal.eu/fdsnws/event/1/query"
EVENT_URL = "https://www.seismicportal.eu/eventdetails.html?unid={unid}"
ATTRIBUTION = ("Source: EMSC (European-Mediterranean Seismological Centre, seismicportal.eu). "
               "Not India's official authority; magnitude may be revised.")
MAX_RADIUS_DEG = 2.7   # ~300 km; the exact distance is checked again per quake
MIN_MAG = 2.5


def query_url(now: datetime) -> str:
    start = (now - timedelta(days=1)).date().isoformat()
    return BASE_URL + "?" + urlencode({
        "format": "json", "lat": CENTRE[0], "lon": CENTRE[1], "maxradius": MAX_RADIUS_DEG,
        "minmag": MIN_MAG, "starttime": start, "limit": 200, "orderby": "time"})


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_emsc(data: dict, now: datetime, is_mock: bool) -> list[RawItem]:
    items = []
    for feature in data.get("features") or []:
        p = feature.get("properties") or {}
        unid = p.get("unid") or feature.get("id")
        lat, lon = _num(p.get("lat")), _num(p.get("lon"))
        if not unid or lat is None or lon is None or _distance_km(lat, lon) > RADIUS_KM:
            continue
        mag, depth = _num(p.get("mag")), _num(p.get("depth"))
        if depth is not None:
            depth = abs(depth)
        region = str(p.get("flynn_region") or "unknown region")
        author = str(p.get("auth") or "EMSC")
        text = (f"M{mag:.1f}" if mag is not None else "M?") + f" earthquake - {region}." + \
            (f" Depth {depth:.0f} km." if depth is not None else "") + \
            f" EMSC solution by {author}."
        name = "EMSC (seismicportal.eu)"
        url = EVENT_URL.format(unid=unid)
        items.append(RawItem(
            source=SourceRef(id=SOURCE_ID, name=("MOCK: " + name) if is_mock else name,
                             type=SourceType.RECOGNIZED_ORG, attribution=ATTRIBUTION, url=url),
            report_type=ReportType.FEED_ITEM,
            external_id=str(unid),
            original_text=text,
            original_url=url,
            submitted_location=GeoPoint.from_latlon(lat, lon),
            timestamps=Timestamps(received_at=now, retrieved_at=now,
                                  event_time=parse_datetime(p.get("time"))),
            raw_payload=json.dumps(feature, ensure_ascii=False),
            content_hash=content_hash(text, [], str(unid)),
            is_mock=is_mock,
            extra={"magnitude": mag, "magnitude_type": p.get("magtype"), "depth_km": depth,
                   "place": region, "author": author,
                   "emsc_updated": p.get("lastupdate"),
                   "distance_from_uttarakhand_km": round(_distance_km(lat, lon))},
        ))
    return items


class EmscConnector(Connector):
    source_id = SOURCE_ID
    hazard_kind = "earthquake"

    async def fetch_live(self, client: httpx.AsyncClient, settings: Settings, now: datetime):
        try:
            resp = await client.get(query_url(now))
            if resp.status_code == 204:   # FDSN: nothing matched
                return []
            resp.raise_for_status()
            data = resp.json()
        except httpx.HTTPStatusError as exc:
            raise ConnectorError(f"EMSC returned HTTP {exc.response.status_code}") from None
        except ValueError as exc:
            raise ConnectorError("EMSC did not return valid JSON") from exc
        return parse_emsc(data, now, is_mock=False)

    def fetch_mock(self, settings: Settings, now: datetime):
        return parse_emsc(json.loads(load_fixture("emsc_mock.json", now)), now, is_mock=True)
