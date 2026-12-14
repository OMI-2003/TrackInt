"""NASA FIRMS connector - satellite thermal-anomaly (possible fire) detections ONLY.

Every item is labelled as a satellite detection, never as ground confirmation.
Needs a free MAP_KEY in FIRMS_MAP_KEY (.env). The key is part of the request URL, so URLs are
never logged or put in error messages.

The download area is a rough rectangle around Uttarakhand that also covers parts of UP, Haryana,
Himachal and Nepal (many farm fires in Oct-Nov). Every detection asks for a border check
(BORDER_REASON); when the OSM state boundary is loaded the pipeline drops that request for
points clearly inside or outside Uttarakhand, and keeps it for points near the border.
Low-confidence detections get low review priority.
"""

import csv
import io
from datetime import UTC, datetime

import httpx

from cheqworld.config import Settings
from cheqworld.connectors.base import Connector, ConnectorError, load_fixture
from cheqworld.core.enums import ReportType, SourceType
from cheqworld.core.geo import UTTARAKHAND_BBOX
from cheqworld.core.hashing import content_hash
from cheqworld.geo.boundaries import BORDER_REASON
from cheqworld.geo.districts import nearest_district
from cheqworld.schemas.common import GeoPoint, SourceRef, Timestamps
from cheqworld.schemas.records import RawItem

API_BASE = "https://firms.modaps.eosdis.nasa.gov/api/area/csv"
ATTRIBUTION = "NASA FIRMS (LANCE). Satellite detection - not ground confirmation."
PIXEL_ACCURACY_M = {"VIIRS": 375, "MODIS": 1000}


def is_low_confidence(confidence: str) -> bool:
    """VIIRS gives l/n/h (low/nominal/high); MODIS gives 0-100 (below 30 is low)."""
    value = (confidence or "").strip().lower()
    if value.isdigit():
        return int(value) < 30
    return value in {"l", "low"}


def explain_failure(product: str, status: int | None, body: str) -> str:
    """A one-line reason for a failed FIRMS request. Never contains the URL or the key."""
    lowered = body.lower()
    if "transaction limit" in lowered or status == 429:
        return (f"FIRMS rate limit reached for {product} (limit is per MAP_KEY per 10 minutes); "
                "it will be tried again at the next interval")
    if "map_key" in lowered or "map key" in lowered or status in {401, 403}:
        return "FIRMS rejected the MAP_KEY: check FIRMS_MAP_KEY in .env"
    if "invalid" in lowered or status == 400:
        return f"FIRMS did not accept the request for {product}: check FIRMS_SOURCES / day range"
    if status is not None:
        return f"FIRMS request failed for {product}: HTTP {status}"
    return f"Unexpected FIRMS response for {product}"


def parse_firms_csv(text: str, product: str, now: datetime, is_mock: bool) -> list[RawItem]:
    items = []
    for row in csv.DictReader(io.StringIO(text)):
        try:
            lat, lon = float(row["latitude"]), float(row["longitude"])
            acq = datetime.strptime(f"{row['acq_date']} {row['acq_time'].zfill(4)}",
                                    "%Y-%m-%d %H%M").replace(tzinfo=UTC)
        except (KeyError, ValueError):
            continue
        instrument = row.get("instrument") or product.split("_")[0]
        satellite = row.get("satellite", "?")
        confidence = row.get("confidence", "?")
        text_ = (f"Satellite thermal anomaly (possible fire) detected by {instrument} "
                 f"({satellite}) at {acq:%Y-%m-%d %H:%M} UTC; detection confidence {confidence}; "
                 f"fire radiative power {row.get('frp', '?')} MW. Not ground-confirmed.")
        ext_id = f"{product}:{satellite}:{row['acq_date']}:{row['acq_time']}:{lat:.4f}:{lon:.4f}"
        name = f"NASA FIRMS ({product})"
        district, km = nearest_district(lat, lon)
        low = is_low_confidence(confidence)
        items.append(RawItem(
            source=SourceRef(id="nasa_firms", name=("MOCK: " + name) if is_mock else name,
                             type=SourceType.SATELLITE, attribution=ATTRIBUTION,
                             url="https://firms.modaps.eosdis.nasa.gov/"),
            report_type=ReportType.FEED_ITEM,
            external_id=ext_id,
            original_text=text_,
            submitted_location=GeoPoint.from_latlon(lat, lon),
            place_text=f"Nearest district HQ: {district} (~{km:g} km)",
            location_accuracy_m=PIXEL_ACCURACY_M.get(instrument.upper()[:5], 1000),
            timestamps=Timestamps(received_at=now, retrieved_at=now, event_time=acq),
            raw_payload=",".join(f"{k}={v}" for k, v in row.items()),
            content_hash=content_hash(text_, [], ext_id),
            is_mock=is_mock,
            extra={"confidence": confidence, "low_confidence": low, "frp": row.get("frp"),
                   "daynight": row.get("daynight"), "product": product,
                   "nearest_district": district, "nearest_district_km": km,
                   "review_reasons": [BORDER_REASON], "review_priority": "low" if low else None},
        ))
    return items


# NASA sometimes needs more than the shared 20 s (ReadTimeout, 14 Dec 2026). Each product waits
# up to 35 s for its answer, so three products stay under the 120 s poll limit.
READ_WAIT_S = 35.0


class FirmsConnector(Connector):
    source_id = "nasa_firms"

    async def fetch_live(self, client: httpx.AsyncClient, settings: Settings, now: datetime):
        if not settings.firms_map_key:
            raise ConnectorError("FIRMS_MAP_KEY is not set in .env")
        bbox = ",".join(str(v) for v in UTTARAKHAND_BBOX)  # west,south,east,north
        items: list[RawItem] = []
        for product in (p.strip() for p in settings.firms_sources.split(",") if p.strip()):
            url = f"{API_BASE}/{settings.firms_map_key}/{product}/{bbox}/{settings.firms_day_range}"
            try:
                wait = client.timeout
                resp = await client.get(url, timeout=httpx.Timeout(
                    connect=wait.connect, read=READ_WAIT_S, write=wait.write, pool=wait.pool))
            except httpx.HTTPError as exc:
                # Do not include the URL: it contains the MAP_KEY.
                raise ConnectorError(f"FIRMS request failed for {product}: "
                                     f"{exc.__class__.__name__}") from None
            body = resp.text[:500]
            if resp.status_code != 200:
                raise ConnectorError(explain_failure(product, resp.status_code, body))
            if not resp.text.lstrip().startswith("latitude"):
                raise ConnectorError(explain_failure(product, None, body))
            items += parse_firms_csv(resp.text, product, now, is_mock=False)
        return items

    def fetch_mock(self, settings: Settings, now: datetime):
        return parse_firms_csv(load_fixture("firms_mock.csv", now), "VIIRS_SNPP_NRT", now,
                               is_mock=True)
