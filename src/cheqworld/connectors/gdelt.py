"""GDELT DOC 2.0 API connector - news DISCOVERY only (never verification).

Items are typed as `publisher`, always require moderator review, and keep the original
publisher URL/domain. Status: DISABLED until you approve connecting to GDELT.
"""

import json
from datetime import UTC, datetime

import httpx

from cheqworld.config import Settings
from cheqworld.connectors.base import Connector, ConnectorError, load_fixture
from cheqworld.core.enums import ReportType, SourceType
from cheqworld.core.hashing import content_hash
from cheqworld.schemas.common import SourceRef, Timestamps
from cheqworld.schemas.records import RawItem

API_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
ATTRIBUTION = "Discovered via The GDELT Project. Original publisher: {domain}"


def parse_gdelt(data: dict, now: datetime, is_mock: bool) -> list[RawItem]:
    items = []
    for art in data.get("articles", []):
        url, title = art.get("url"), (art.get("title") or "").strip()
        if not url or not title:
            continue
        domain = art.get("domain") or "unknown publisher"
        seen = None
        if art.get("seendate"):
            try:
                seen = datetime.strptime(art["seendate"], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
            except ValueError:
                pass
        items.append(RawItem(
            source=SourceRef(id="gdelt", name=("MOCK: " + domain) if is_mock else domain,
                             type=SourceType.PUBLISHER,
                             attribution=ATTRIBUTION.format(domain=domain), url=url),
            report_type=ReportType.FEED_ITEM,
            external_id=url,
            original_text=title,
            original_url=url,
            # GDELT 'seendate' is when GDELT saw the article - NOT the publisher's time or the
            # event time - so it is kept separately in `extra`.
            timestamps=Timestamps(received_at=now, retrieved_at=now),
            raw_payload=json.dumps(art, ensure_ascii=False),
            content_hash=content_hash(title, [], url),
            is_mock=is_mock,
            extra={"gdelt_seendate": seen, "language": art.get("language"),
                   "source_country": art.get("sourcecountry")},
        ))
    return items


class GdeltConnector(Connector):
    source_id = "gdelt"

    async def fetch_live(self, client: httpx.AsyncClient, settings: Settings, now: datetime):
        params = {"query": settings.gdelt_query, "mode": "ArtList", "format": "json",
                  "maxrecords": "75", "timespan": "24h", "sort": "DateDesc"}
        resp = await client.get(API_URL, params=params)
        resp.raise_for_status()
        try:
            data = resp.json()
        except ValueError as exc:
            raise ConnectorError(f"GDELT returned non-JSON: {resp.text[:200]!r}") from exc
        return parse_gdelt(data, now, is_mock=False)

    def fetch_mock(self, settings: Settings, now: datetime):
        return parse_gdelt(json.loads(load_fixture("gdelt_mock.json", now)), now, is_mock=True)
