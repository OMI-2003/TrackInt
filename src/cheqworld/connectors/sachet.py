"""NDMA SACHET connector - Common Alerting Protocol (CAP 1.2) parser.

Status: DISABLED until production-use/redistribution terms are confirmed and SACHET_FEED_URL is
set. The exact feed format (RSS of CAP links vs CAP documents) must be verified against the live
feed at the approval gate; both are handled here.
"""

from datetime import datetime
from typing import Any
from xml.etree.ElementTree import Element

import httpx
from defusedxml import ElementTree as SafeET

from cheqworld.config import Settings
from cheqworld.connectors.base import Connector, ConnectorError, load_fixture
from cheqworld.core.enums import ReportType, SourceType
from cheqworld.core.geo import centroid
from cheqworld.core.hashing import content_hash
from cheqworld.core.timeutil import parse_datetime
from cheqworld.schemas.common import GeoPoint, SourceRef, Timestamps
from cheqworld.schemas.records import RawItem

ATTRIBUTION = "Source: National Disaster Management Authority (NDMA) SACHET"
MAX_CAP_DOCS_PER_RUN = 50
MAX_PAYLOAD_CHARS = 200_000


def _strip_ns(root: Element) -> Element:
    for el in root.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return root


def _text(el: Element | None, path: str) -> str | None:
    if el is None:
        return None
    found = el.find(path)
    return found.text.strip() if found is not None and found.text else None


def _parse_polygon(text: str) -> list[list[float]]:
    """CAP polygon 'lat,lon lat,lon ...' -> GeoJSON-order [[lon, lat], ...]."""
    coords = []
    for pair in text.split():
        lat, lon = pair.split(",")[:2]
        coords.append([float(lon), float(lat)])
    return coords


def parse_cap(xml: str | bytes) -> dict[str, Any]:
    """Parse one CAP alert into a plain dict (pure function, safe XML parser)."""
    root = _strip_ns(SafeET.fromstring(xml))
    if root.tag != "alert":
        raise ConnectorError(f"Not a CAP alert document (root <{root.tag}>)")
    infos = root.findall("info")
    first = infos[0] if infos else None

    polygons, circles, area_descs = [], [], []
    for info in infos[:1]:  # all <info> blocks of one alert describe the same area
        for area in info.findall("area"):
            if desc := _text(area, "areaDesc"):
                area_descs.append(desc)
            polygons += [_parse_polygon(p.text) for p in area.findall("polygon") if p.text]
            circles += [c.text.strip() for c in area.findall("circle") if c.text]

    texts = []
    for info in infos:
        lang = _text(info, "language") or "und"
        parts = [_text(info, f) for f in ("event", "headline", "description", "instruction")]
        texts.append(f"[{lang}] " + "\n".join(p for p in parts if p))

    return {
        "identifier": _text(root, "identifier"),
        "sender": _text(root, "sender"),
        "sent": parse_datetime(_text(root, "sent")),
        "status": _text(root, "status"),
        "msg_type": _text(root, "msgType"),
        "references": _text(root, "references"),
        "sender_name": _text(first, "senderName"),
        "language": _text(first, "language"),
        "category": _text(first, "category"),
        "event": _text(first, "event"),
        "urgency": _text(first, "urgency"),
        "severity": _text(first, "severity"),
        "certainty": _text(first, "certainty"),
        "effective": parse_datetime(_text(first, "effective")),
        "onset": parse_datetime(_text(first, "onset")),
        "expires": parse_datetime(_text(first, "expires")),
        "web": _text(first, "web"),
        "area_description": "; ".join(area_descs) or None,
        "polygons": polygons,
        "circles": circles,
        "text": "\n\n".join(texts),
    }


def parse_rss_links(xml: str | bytes) -> list[str]:
    root = _strip_ns(SafeET.fromstring(xml))
    return [link.text.strip() for link in root.iter("link") if link.text and link.text.strip()]


def cap_to_raw_item(cap: dict[str, Any], xml: str, now: datetime, is_mock: bool) -> RawItem:
    point = None
    if cap["polygons"]:
        lat, lon = centroid(cap["polygons"][0])
        point = GeoPoint.from_latlon(lat, lon)
    elif cap["circles"]:
        lat, lon = (float(v) for v in cap["circles"][0].split()[0].split(","))
        point = GeoPoint.from_latlon(lat, lon)

    name = cap["sender_name"] or cap["sender"] or "NDMA SACHET"
    source = SourceRef(id="sachet", name=("MOCK: " + name) if is_mock else name,
                       type=SourceType.OFFICIAL_AGENCY, attribution=ATTRIBUTION,
                       url=cap["web"])
    text = cap["text"]
    if cap["msg_type"] in {"Cancel", "Update"}:
        text = f"[CAP {cap['msg_type']} of {cap['references']}]\n{text}"
    return RawItem(
        source=source,
        report_type=ReportType.FEED_ITEM,
        external_id=cap["identifier"],
        original_text=text,
        original_url=cap["web"],
        submitted_location=point,
        timestamps=Timestamps(received_at=now, retrieved_at=now, published_at=cap["sent"],
                              effective_at=cap["effective"], onset_at=cap["onset"],
                              expires_at=cap["expires"]),
        raw_payload=xml[:MAX_PAYLOAD_CHARS],
        content_hash=content_hash(text, [], cap["identifier"]),
        is_mock=is_mock,
        extra={k: cap[k] for k in ("sender", "status", "msg_type", "references", "category",
                                   "event", "urgency", "severity", "certainty",
                                   "area_description", "polygons", "circles")},
    )


class SachetConnector(Connector):
    source_id = "sachet"

    async def fetch_live(self, client: httpx.AsyncClient, settings: Settings, now: datetime):
        resp = await client.get(settings.sachet_feed_url)
        resp.raise_for_status()
        body = resp.text
        root_tag = _strip_ns(SafeET.fromstring(body)).tag
        if root_tag == "alert":
            docs = [body]
        else:
            docs = []
            for link in parse_rss_links(body)[:MAX_CAP_DOCS_PER_RUN]:
                r = await client.get(link)
                if r.status_code == 200 and "<alert" in r.text:
                    docs.append(r.text)
        items = []
        for doc in docs:
            cap = parse_cap(doc)
            if cap["status"] == "Actual":  # ignore Exercise / Test / System messages
                items.append(cap_to_raw_item(cap, doc, now, is_mock=False))
        return items

    def fetch_mock(self, settings: Settings, now: datetime):
        xml = load_fixture("sachet_mock_cap.xml", now)
        return [cap_to_raw_item(parse_cap(xml), xml, now, is_mock=True)]
