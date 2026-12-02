"""GDELT news connector - news DISCOVERY only (never verification).

Reads GDELT's raw "Global Knowledge Graph" (GKG) files, published every 15 minutes as static
files on data.gdeltproject.org: one English stream and one "translation" stream (articles in
65 languages incl. Hindi, machine-translated by GDELT). Static files have no request limit,
unlike the DOC 2.0 search API we used first (it kept answering HTTP 429).

Each poll reads the index files (lastupdate*.txt), then every GKG file of the last hour that has
not been read before (remembered in `http_cache` once its items are stored), so a missed poll is
filled in. The latest file is checked against the MD5 in the index. A download whose connection
GDELT drops is tried once more after 3 s (2 Dec 2026).

Items are typed as `publisher`, always require moderator review, and keep the original publisher
URL/domain. GDELT matches an article if Uttarakhand appears anywhere in it, so only articles
whose HEADLINE names an Uttarakhand place and a hazard from the taxonomy are kept
(`is_relevant`); the rest are dropped before storage.
"""

import asyncio
import csv
import hashlib
import html
import io
import json
import logging
import re
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache

import httpx

from cheqworld.classification.keywords import suggest_categories
from cheqworld.config import Settings
from cheqworld.config_files import Taxonomy, load_taxonomy
from cheqworld.connectors.base import Connector, ConnectorError, FetchState, load_fixture
from cheqworld.core.enums import ReportType, SourceType
from cheqworld.core.hashing import content_hash
from cheqworld.core.text import nfc
from cheqworld.schemas.common import SourceRef, Timestamps
from cheqworld.schemas.records import RawItem

log = logging.getLogger(__name__)

BASE_URL = "https://data.gdeltproject.org/gdeltv2/"
INDEX_FILES = {"english": "lastupdate.txt", "translation": "lastupdate-translation.txt"}
ATTRIBUTION = "Discovered via The GDELT Project. Original publisher: {domain}"
SLOT = timedelta(minutes=15)
CATCH_UP_SLOTS = 4             # the latest file + the 3 before it = the last hour per stream
# GDELT's server often drops a connection while a file is read (2 Dec 2026: ~1 in 3 polls).
# Such a download is tried once more after a short wait; no retry without internet.
RETRY_WAIT_S = 3.0
RETRYABLE = (httpx.ReadError, httpx.ReadTimeout, httpx.RemoteProtocolError)
MAX_ZIP_BYTES = 40_000_000     # real files are 2-6 MB; refuse anything absurd
UTTARAKHAND_ADM1 = "IN39"      # GDELT/FIPS code (GDELT still calls it "Uttaranchal")

# GKG 2.1 columns (tab-separated, 27 per row).
COL_DATE, COL_COLLECTION, COL_DOMAIN, COL_URL = 1, 2, 3, 4
COL_LOCATIONS, COL_TRANSLATION, COL_EXTRAS = 9, 25, 26
GKG_COLUMNS = 27
WEB_COLLECTION = "1"           # 1 = web article with a URL (others are e.g. archives)

_TITLE = re.compile(r"<PAGE_TITLE>(.*?)</PAGE_TITLE>", re.S)
_SRC_LANG = re.compile(r"srclc:(\w+)")
_FILE_TS = re.compile(r"/(\d{14})\.(?:translation\.)?gkg\.csv\.zip$")

# State, its 13 districts, regions and frequently affected towns (English and Hindi).
UTTARAKHAND_PLACES = (
    "Uttarakhand", "Uttaranchal", "Garhwal", "Kumaon", "Almora", "Bageshwar", "Chamoli",
    "Champawat", "Dehradun", "Haridwar", "Nainital", "Pauri", "Pithoragarh", "Rudraprayag",
    "Tehri", "Udham Singh Nagar", "Uttarkashi", "Kedarnath", "Badrinath", "Joshimath",
    "Rishikesh", "Haldwani", "Mussoorie", "Gangotri", "Yamunotri", "Dharchula", "Munsiyari",
    "उत्तराखंड", "उत्तराखण्ड", "गढ़वाल", "कुमाऊं", "अल्मोड़ा", "बागेश्वर", "चमोली", "चंपावत",
    "देहरादून", "हरिद्वार", "नैनीताल", "पौड़ी", "पिथौरागढ़", "रुद्रप्रयाग", "टिहरी",
    "उधम सिंह नगर", "उत्तरकाशी", "केदारनाथ", "बद्रीनाथ", "जोशीमठ", "ऋषिकेश", "हल्द्वानी",
    "मसूरी", "गंगोत्री", "यमुनोत्री", "धारचूला", "मुनस्यारी",
)


@lru_cache(maxsize=1)
def _place_matchers() -> tuple[tuple[re.Pattern[str], ...], tuple[str, ...]]:
    english = tuple(re.compile(r"\b" + re.escape(p.casefold()) + r"\b")
                    for p in UTTARAKHAND_PLACES if p.isascii())
    hindi = tuple(nfc(p) for p in UTTARAKHAND_PLACES if not p.isascii())
    return english, hindi


def names_uttarakhand_place(text: str) -> bool:
    text = nfc(text)
    english, hindi = _place_matchers()
    lowered = text.casefold()
    return any(p.search(lowered) for p in english) or any(p in text for p in hindi)


def is_relevant(title: str, taxonomy: Taxonomy) -> bool:
    """Headline names an Uttarakhand place AND a hazard category (not just 'other')."""
    if not names_uttarakhand_place(title):
        return False
    return any(c.label != taxonomy.fallback for c in suggest_categories(title, taxonomy))


def keep_relevant(items: list[RawItem], taxonomy: Taxonomy) -> list[RawItem]:
    kept = [i for i in items if is_relevant(i.original_text or "", taxonomy)]
    log.info("GDELT: kept %d of %d articles (headline names an Uttarakhand place and a hazard)",
             len(kept), len(items))
    return kept


# ------------------------------------------------------------------------------- parsing

def _uttarakhand_locations(field: str) -> list[dict]:
    """GKG locations inside Uttarakhand: 'type#name#country#ADM1#lat#lon#featureid;...'."""
    out = []
    for loc in field.split(";"):
        parts = loc.split("#")
        if len(parts) >= 6 and parts[3] == UTTARAKHAND_ADM1:
            try:
                out.append({"name": parts[1], "lat": float(parts[4]), "lon": float(parts[5])})
            except ValueError:
                continue
    return out


def parse_gkg(text: str, now: datetime, is_mock: bool) -> list[RawItem]:
    """GKG 2.1 rows -> RawItems (web articles with a headline; relevance is checked later)."""
    csv.field_size_limit(50_000_000)
    items: list[RawItem] = []
    for row in csv.reader(io.StringIO(text), delimiter="\t", quoting=csv.QUOTE_NONE):
        if len(row) < GKG_COLUMNS or row[COL_COLLECTION] != WEB_COLLECTION:
            continue
        url, domain = row[COL_URL].strip(), row[COL_DOMAIN].strip() or "unknown publisher"
        m = _TITLE.search(row[COL_EXTRAS])
        title = " ".join(html.unescape(m.group(1)).split()) if m else ""
        if not url.startswith(("http://", "https://")) or not title:
            continue
        try:
            seen = datetime.strptime(row[COL_DATE], "%Y%m%d%H%M%S").replace(tzinfo=UTC)
        except ValueError:
            seen = None
        lang = _SRC_LANG.search(row[COL_TRANSLATION])
        items.append(RawItem(
            source=SourceRef(id="gdelt", name=("MOCK: " + domain) if is_mock else domain,
                             type=SourceType.PUBLISHER,
                             attribution=ATTRIBUTION.format(domain=domain), url=url),
            report_type=ReportType.FEED_ITEM,
            external_id=url,
            original_text=title,
            original_url=url,
            # The GKG date is when GDELT processed the article - NOT the publisher's time or the
            # event time - so it is kept separately in `extra`.
            timestamps=Timestamps(received_at=now, retrieved_at=now),
            raw_payload=json.dumps({"gkg_record_id": row[0], "date": row[COL_DATE],
                                    "domain": domain, "url": url, "title": title,
                                    "translation_info": row[COL_TRANSLATION]},
                                   ensure_ascii=False),
            content_hash=content_hash(title, [], url),
            is_mock=is_mock,
            extra={"gdelt_seendate": seen, "language": lang.group(1) if lang else "eng",
                   "gdelt_uttarakhand_locations": _uttarakhand_locations(row[COL_LOCATIONS])},
        ))
    return items


# ------------------------------------------------------------------------- file handling

@dataclass(frozen=True)
class GkgFile:
    url: str
    md5: str | None = None   # known only for the latest file (from the index)
    size: int | None = None


def parse_index(text: str) -> GkgFile:
    """The GKG line of lastupdate*.txt: '<size> <md5> <url>'."""
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[2].endswith("gkg.csv.zip"):
            url = parts[2].replace("http://", "https://", 1)
            if not _FILE_TS.search(url):
                break
            return GkgFile(url=url, md5=parts[1].lower(), size=int(parts[0]))
    raise ConnectorError(f"GDELT index has no GKG file line: {text[:200]!r}")


def recent_files(latest: GkgFile, slots: int = CATCH_UP_SLOTS) -> list[GkgFile]:
    """The latest file and the ones before it (15-minute steps), oldest first."""
    m = _FILE_TS.search(latest.url)
    assert m is not None
    ts = datetime.strptime(m.group(1), "%Y%m%d%H%M%S")
    older = [GkgFile(url=latest.url.replace(m.group(1),
                                            (ts - SLOT * k).strftime("%Y%m%d%H%M%S")))
             for k in range(slots - 1, 0, -1)]
    return [*older, latest]


def unzip_gkg(data: bytes, file: GkgFile) -> str:
    if file.md5 and hashlib.md5(data, usedforsecurity=False).hexdigest() != file.md5:
        raise ConnectorError(f"GDELT file failed its MD5 check: {file.url}")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            [name] = zf.namelist()
            if zf.getinfo(name).file_size > 10 * MAX_ZIP_BYTES:
                raise ConnectorError(f"GDELT file is unexpectedly large: {file.url}")
            return zf.read(name).decode("utf-8", errors="replace")
    except (zipfile.BadZipFile, ValueError) as exc:
        raise ConnectorError(f"GDELT file is not a valid single-file zip: {file.url}") from exc


async def _get(client: httpx.AsyncClient, url: str) -> httpx.Response:
    """GET `url`; if GDELT drops the connection, wait RETRY_WAIT_S and try once more."""
    try:
        return await client.get(url)
    except RETRYABLE:
        await asyncio.sleep(RETRY_WAIT_S)
        return await client.get(url)


class GdeltConnector(Connector):
    source_id = "gdelt"
    uses_fetch_state = True

    async def fetch_live(self, client: httpx.AsyncClient, settings: Settings, now: datetime,
                         state: FetchState | None = None):
        taxonomy = load_taxonomy(settings.config_dir)
        kept: list[RawItem] = []
        for stream, index_name in INDEX_FILES.items():
            resp = await _get(client, BASE_URL + index_name)
            resp.raise_for_status()
            for file in recent_files(parse_index(resp.text)):
                if state and await state.has_fetched(file.url):
                    continue
                r = await _get(client, file.url)
                if r.status_code == 404:
                    # Older slot: GDELT skipped it. Newest file: the index sometimes lists it a
                    # little before it is uploaded. Either way read the other files now; a file
                    # not stored is not remembered, so the next poll tries it again.
                    if state:
                        state.report("gdelt_missing_files" if file.md5 is None
                                     else "gdelt_newest_not_yet_available", 1)
                    continue
                r.raise_for_status()
                if len(r.content) > MAX_ZIP_BYTES:
                    raise ConnectorError(f"GDELT file is unexpectedly large: {file.url}")
                items = parse_gkg(unzip_gkg(r.content, file), now, is_mock=False)
                relevant = keep_relevant(items, taxonomy)
                kept.extend(relevant)
                if state:
                    state.report(f"gdelt_{stream}_files", 1)
                    state.report("gdelt_articles_seen", len(items))
                    state.remember_etag(file.url, file.md5, r.status_code)
        unique = list({i.external_id: i for i in reversed(kept)}.values())[::-1]
        return unique  # the same article can appear in two files; keep its first copy

    def fetch_mock(self, settings: Settings, now: datetime):
        items = parse_gkg(load_fixture("gdelt_gkg_mock.tsv", now), now, is_mock=True)
        return keep_relevant(items, load_taxonomy(settings.config_dir))
