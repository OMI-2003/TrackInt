"""USGS earthquake connector - recent earthquakes in and around Uttarakhand.

Reads the USGS "past day, magnitude 2.5+" GeoJSON summary feed (USGS recommends feeds, which are
cached, for regular polling) and keeps quakes within RADIUS_KM of Uttarakhand. USGS is a
recognized scientific agency, not India's official authority, so items always need moderator
review. Magnitudes may be revised by USGS; the first version seen is kept.
Data is public domain; credit the U.S. Geological Survey.
"""

import json
from datetime import UTC, datetime
from typing import Any

import httpx

from cheqworld.config import Settings
from cheqworld.connectors.base import Connector, ConnectorError, load_fixture
from cheqworld.core.enums import ReportType, SourceType
from cheqworld.core.geo import haversine_m
from cheqworld.core.hashing import content_hash
from cheqworld.core.timeutil import parse_datetime
from cheqworld.schemas.common import GeoPoint, SourceRef, Timestamps
from cheqworld.schemas.records import RawItem

FEED_URL = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/2.5_day.geojson"
ATTRIBUTION = ("Source: U.S. Geological Survey (USGS) earthquake data. Not India's official "
               "authority; magnitude may be revised.")
CENTRE = (30.07, 79.09)  # approximate centre of Uttarakhand (lat, lon)
RADIUS_KM = 300  # also catches western Nepal and Tibet border quakes felt in Uttarakhand


def _time(value: Any) -> datetime | None:
    """USGS gives epoch milliseconds; the bundled fixture uses ISO-8601 text."""
    if isinstance(value, int | float):
        return datetime.fromtimestamp(value / 1000, tz=UTC)
    if isinstance(value, str):
        return parse_datetime(value)
    return None


def _distance_km(lat: float, lon: float) -> float:
    return haversine_m(CENTRE[0], CENTRE[1], lat, lon) / 1000


def parse_usgs(data: dict, now: datetime, is_mock: bool) -> list[RawItem]:
    items = []
    for feature in data.get("features", []):
        props = feature.get("properties") or {}
        coords = (feature.get("geometry") or {}).get("coordinates") or []
        event_id = feature.get("id")
        try:
            lon, lat = float(coords[0]), float(coords[1])
        except (IndexError, TypeError, ValueError):
            continue
        if not event_id or _distance_km(lat, lon) > RADIUS_KM:
            continue
        depth = float(coords[2]) if len(coords) > 2 and coords[2] is not None else None
        mag = props.get("mag")
        place = props.get("place") or "unknown location"
        status = props.get("status") or "unknown"
        text = (f"M{mag:.1f}" if isinstance(mag, int | float) else "M?") + \
            f" earthquake - {place}." + (f" Depth {depth:.0f} km." if depth is not None else "") + \
            f" USGS status: {status}."
        name = "USGS Earthquake Hazards Program"
        items.append(RawItem(
            source=SourceRef(id="usgs_earthquakes", name=("MOCK: " + name) if is_mock else name,
                             type=SourceType.RECOGNIZED_ORG, attribution=ATTRIBUTION,
                             url=props.get("url")),
            report_type=ReportType.FEED_ITEM,
            external_id=event_id,
            original_text=text,
            original_url=props.get("url"),
            submitted_location=GeoPoint.from_latlon(lat, lon),
            timestamps=Timestamps(received_at=now, retrieved_at=now,
                                  event_time=_time(props.get("time"))),
            raw_payload=json.dumps(feature, ensure_ascii=False),
            content_hash=content_hash(text, [], event_id),
            is_mock=is_mock,
            extra={"magnitude": mag, "magnitude_type": props.get("magType"), "depth_km": depth,
                   "place": place, "usgs_status": status, "felt_reports": props.get("felt"),
                   "tsunami": props.get("tsunami"), "pager_alert": props.get("alert"),
                   "usgs_updated": _time(props.get("updated")),
                   "distance_from_uttarakhand_km": round(_distance_km(lat, lon))},
        ))
    return items


class UsgsConnector(Connector):
    source_id = "usgs_earthquakes"
    hazard_kind = "earthquake"

    async def fetch_live(self, client: httpx.AsyncClient, settings: Settings, now: datetime):
        try:
            resp = await client.get(FEED_URL)
            resp.raise_for_status()
            data = resp.json()
        except httpx.HTTPStatusError as exc:
            raise ConnectorError(f"USGS feed returned HTTP {exc.response.status_code}") from None
        except ValueError as exc:
            raise ConnectorError("USGS feed did not return valid GeoJSON") from exc
        return parse_usgs(data, now, is_mock=False)

    def fetch_mock(self, settings: Settings, now: datetime):
        return parse_usgs(json.loads(load_fixture("usgs_mock.json", now)), now, is_mock=True)
