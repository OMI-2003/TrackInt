"""NDMA SACHET connector - Common Alerting Protocol (CAP 1.2) parser.

Status: DISABLED until production-use/redistribution terms are confirmed and SACHET_FEED_URL is
set (e.g. the Uttarakhand feed .../cap_public_website/rss/rss_uttarakhand.xml). The feed is an
RSS list whose items link to CAP documents (.../FetchXMLFile?identifier=...); a single CAP
document is also accepted.

Follows NDMA's "CAP XML Feed Integration Guide for Agencies" (mandatory for consumers): the feed
is requested with If-None-Match and its last ETag; 304 means nothing changed and nothing is
downloaded. Each CAP document is downloaded once: document URLs fetched and stored before (kept
in http_cache) are never requested again. The feed ETag is kept only when every listed document
was fetched (see jobs/runner.py).
"""

import logging
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, urlparse
from xml.etree.ElementTree import Element

import httpx
from defusedxml import ElementTree as SafeET

from cheqworld.config import Settings
from cheqworld.connectors.base import Connector, ConnectorError, FetchState, load_fixture
from cheqworld.core.enums import ReportType, SourceType
from cheqworld.core.geo import centroid
from cheqworld.core.hashing import content_hash
from cheqworld.core.timeutil import parse_datetime
from cheqworld.geo.districts import districts_from_lgd, districts_named_in, mentions_state, ordered
from cheqworld.schemas.common import GeoPoint, SourceRef, Timestamps
from cheqworld.schemas.records import RawItem

log = logging.getLogger(__name__)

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

    polygons, circles, area_descs, district_codes = [], [], [], []
    for info in infos[:1]:  # all <info> blocks of one alert describe the same area
        for area in info.findall("area"):
            if desc := _text(area, "areaDesc"):
                area_descs.append(desc)
            polygons += [_parse_polygon(p.text) for p in area.findall("polygon") if p.text]
            circles += [c.text.strip() for c in area.findall("circle") if c.text]
            for geocode in area.findall("geocode"):  # SACHET: "LGD District Code" = "45"
                value_name = (_text(geocode, "valueName") or "").casefold()
                if "lgd" in value_name and "district" in value_name and _text(geocode, "value"):
                    district_codes.append(_text(geocode, "value"))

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
        "district_codes": district_codes,
        "text": "\n\n".join(texts),
    }


def affected_area(cap: dict[str, Any]) -> dict[str, Any]:
    """Districts a warning covers, from LGD codes and district names in its area or text.

    area_scope: "districts" (named districts), "state" (only Uttarakhand as a whole, e.g. "hills
    of Uttarakhand") or None (no usable area, e.g. "isolated places"; goes to review).
    """
    text = " ".join(t for t in (cap.get("area_description"), cap.get("text")) if t)
    from_codes, unused_codes = districts_from_lgd(cap.get("district_codes") or [])
    districts = ordered(from_codes + districts_named_in(text))
    scope = "districts" if districts else ("state" if mentions_state(text) else None)
    return {"affected_districts": districts, "area_scope": scope,
            "unused_district_codes": unused_codes}


def parse_rss_links(xml: str | bytes) -> list[str]:
    """Links of the feed's items (the channel's own website link is not a CAP document)."""
    root = _strip_ns(SafeET.fromstring(xml))
    links = (item.find("link") for item in root.iter("item"))
    return [link.text.strip() for link in links
            if link is not None and link.text and link.text.strip()]


def is_cap_document(text: str) -> bool:
    """True if the text is XML whose root element is a CAP <alert>, prefixed (<cap:alert>) or
    not. Parsed safely; anything else (HTML error pages, broken XML) is False."""
    try:
        return _strip_ns(SafeET.fromstring(text)).tag == "alert"
    except (SafeET.ParseError, ValueError):
        return False


def cap_identifier(link: str) -> str | None:
    """CAP identifier from a .../FetchXMLFile?identifier=... link, if present."""
    values = parse_qs(urlparse(link).query).get("identifier")
    return values[0] if values else None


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
        extra={**{k: cap[k] for k in ("sender", "status", "msg_type", "references", "category",
                                      "event", "urgency", "severity", "certainty",
                                      "area_description", "polygons", "circles",
                                      "district_codes")},
               **affected_area(cap)},
    )


class SachetConnector(Connector):
    source_id = "sachet"
    uses_fetch_state = True

    async def fetch_live(self, client: httpx.AsyncClient, settings: Settings, now: datetime,
                         state: FetchState | None = None):
        feed_url = settings.sachet_feed_url
        etag = await state.etag_for(feed_url) if state else None
        resp = await client.get(feed_url, headers={"If-None-Match": etag} if etag else None)
        if resp.status_code == 304:  # unchanged since our last complete run: download nothing
            if state:
                state.remember_etag(feed_url, etag, 304)
            return []
        resp.raise_for_status()
        body = resp.text
        try:
            root_tag = _strip_ns(SafeET.fromstring(body)).tag
        except SafeET.ParseError:
            # NDMA's server sometimes answers 200 with an HTML error page (12 Dec 2026).
            raise ConnectorError("SACHET answered with a page that is not valid XML "
                                 "(their server problem); tried again at the next interval"
                                 ) from None
        complete = True  # every listed CAP document is now stored or downloaded
        if root_tag == "alert":
            docs = [body]
        else:
            docs = []
            links = parse_rss_links(body)
            if len(links) > MAX_CAP_DOCS_PER_RUN:
                complete = False  # the rest are fetched on the next run
            rejected: list[str] = []
            for link in links[:MAX_CAP_DOCS_PER_RUN]:
                # Keyed on the document URL: the CAP identifier inside the file differs from the
                # one in the link (e.g. IN-1793546659345009_9 vs 1793546659345009).
                if state and await state.has_fetched(link):
                    continue  # downloaded before: never request it again
                identifier = cap_identifier(link)
                r = await client.get(link)
                if r.status_code == 200 and is_cap_document(r.text):
                    docs.append(r.text)
                    if state:  # kept only once this run is fully stored
                        state.remember_etag(link, r.headers.get("ETag"), 200)
                else:
                    reason = f"HTTP {r.status_code}" if r.status_code != 200 else "not a CAP alert"
                    rejected.append(f"{identifier or link}: {reason}")
                    complete = False  # keep the old ETag so this document is tried again
            if rejected:
                log.warning("SACHET: %d CAP document(s) rejected: %s", len(rejected),
                            "; ".join(rejected[:5]))
                if state:
                    state.report("rejected_documents", len(rejected))
        if state and complete:
            state.remember_etag(feed_url, resp.headers.get("ETag"), resp.status_code)
        items = []
        for doc in docs:
            cap = parse_cap(doc)
            if cap["status"] == "Actual":  # ignore Exercise / Test / System messages
                items.append(cap_to_raw_item(cap, doc, now, is_mock=False))
        return items

    def fetch_mock(self, settings: Settings, now: datetime):
        xml = load_fixture("sachet_mock_cap.xml", now)
        return [cap_to_raw_item(parse_cap(xml), xml, now, is_mock=True)]
