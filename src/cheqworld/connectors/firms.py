"""NASA FIRMS connector - satellite thermal-anomaly (possible fire) detections ONLY.

Every item is labelled as a satellite detection, never as ground confirmation.
Status: DISABLED until a free MAP_KEY is approved/registered and FIRMS_MAP_KEY is set.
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
from cheqworld.schemas.common import GeoPoint, SourceRef, Timestamps
from cheqworld.schemas.records import RawItem

API_BASE = "https://firms.modaps.eosdis.nasa.gov/api/area/csv"
ATTRIBUTION = "NASA FIRMS (LANCE). Satellite detection - not ground confirmation."
PIXEL_ACCURACY_M = {"VIIRS": 375, "MODIS": 1000}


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
        items.append(RawItem(
            source=SourceRef(id="nasa_firms", name=("MOCK: " + name) if is_mock else name,
                             type=SourceType.SATELLITE, attribution=ATTRIBUTION,
                             url="https://firms.modaps.eosdis.nasa.gov/"),
            report_type=ReportType.FEED_ITEM,
            external_id=ext_id,
            original_text=text_,
            submitted_location=GeoPoint.from_latlon(lat, lon),
            location_accuracy_m=PIXEL_ACCURACY_M.get(instrument.upper()[:5], 1000),
            timestamps=Timestamps(received_at=now, retrieved_at=now, event_time=acq),
            raw_payload=",".join(f"{k}={v}" for k, v in row.items()),
            content_hash=content_hash(text_, [], ext_id),
            is_mock=is_mock,
            extra={"confidence": confidence, "frp": row.get("frp"),
                   "daynight": row.get("daynight"), "product": product},
        ))
    return items


class FirmsConnector(Connector):
    source_id = "nasa_firms"

    async def fetch_live(self, client: httpx.AsyncClient, settings: Settings, now: datetime):
        bbox = ",".join(str(v) for v in UTTARAKHAND_BBOX)  # west,south,east,north
        items: list[RawItem] = []
        for product in (p.strip() for p in settings.firms_sources.split(",") if p.strip()):
            url = f"{API_BASE}/{settings.firms_map_key}/{product}/{bbox}/{settings.firms_day_range}"
            try:
                resp = await client.get(url)
                resp.raise_for_status()
            except httpx.HTTPError as exc:
                # Do not include the URL: it contains the MAP_KEY.
                raise ConnectorError(f"FIRMS request failed for {product}: "
                                     f"{exc.__class__.__name__}") from None
            if not resp.text.lstrip().startswith("latitude"):
                raise ConnectorError(f"Unexpected FIRMS response for {product} "
                                     "(check MAP_KEY / product name)")
            items += parse_firms_csv(resp.text, product, now, is_mock=False)
        return items

    def fetch_mock(self, settings: Settings, now: datetime):
        return parse_firms_csv(load_fixture("firms_mock.csv", now), "VIIRS_SNPP_NRT", now,
                               is_mock=True)
