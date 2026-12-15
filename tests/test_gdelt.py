"""GDELT GKG files: parsing real rows, relevance filter, file handling, CLI line (no network)."""

import hashlib
import io
import os
import subprocess
import sys
import zipfile
from datetime import UTC, datetime

import httpx
import pytest

from cheqworld.config import PROJECT_ROOT, Settings
from cheqworld.config_files import load_taxonomy
from cheqworld.connectors.base import FIXTURES_DIR, ConnectorError, render_fixture
from cheqworld.connectors.gdelt import (
    GdeltConnector,
    GkgFile,
    is_relevant,
    keep_relevant,
    parse_gkg,
    parse_index,
    recent_files,
    unzip_gkg,
)

TAXONOMY = load_taxonomy(PROJECT_ROOT / "config")
NOW = datetime(2026, 11, 6, 8, 0, tzinfo=UTC)

# Headlines (first 90 characters) returned by the first live GDELT call on 6 Nov 2026: national
# weather round-ups and a glacier explainer, none an Uttarakhand incident. A fourth round-up is
# not listed: its full headline names Uttarakhand with "heavy rain", so it is kept as a warning
# lead (borderline; moderators decide).
REAL_IRRELEVANT = [
    "From Badrinath to Alaknanda : What Are Hanging Glaciers , How Do They Form , and Why Are T",
    "Aaj Ka Mausam 06 Nov : दिल्ली में AQI 400 पार , तमिलनाडु समेत 13 राज्यों में बारिश का अलर्",
    "आज का मौसम 6 नवंबरः दिवाली से पहले 12 राज्यों में होगी झमाझम बारिश , चलेंगी तेज हवाएं",
]
RELEVANT = [
    "Cloudburst in Uttarkashi village, three people missing",
    "Landslide blocks Badrinath highway near Joshimath",
    "उत्तराखंड के चमोली में भूस्खलन, सड़क बंद",
    "पिथौरागढ़ में बादल फटा",
    "Forest fire spreads in Almora district",
]
OTHER_IRRELEVANT = [
    "Heavy rain alert for 13 states including Delhi",  # hazard, but no Uttarakhand place
    "Dehradun gets a new metro plan",  # place, but no hazard
    "Landslide in Himachal's Kullu",  # hazard elsewhere
]


@pytest.mark.parametrize("title", RELEVANT)
def test_incident_headlines_are_kept(title):
    assert is_relevant(title, TAXONOMY)


@pytest.mark.parametrize("title", REAL_IRRELEVANT + OTHER_IRRELEVANT)
def test_round_ups_explainers_and_other_states_are_dropped(title):
    assert not is_relevant(title, TAXONOMY)


def test_mock_fixture_still_passes_the_filter():
    assert len(GdeltConnector().fetch_mock(Settings(_env_file=None), NOW)) == 2


REAL_SAMPLE = PROJECT_ROOT / "tests" / "fixtures" / "gdelt_gkg_real_2026-11-16.tsv"
INDEX_EN = """51439 c0c5009408c820656d5f91e039eb27eb http://data.gdeltproject.org/gdeltv2/20261116054500.export.CSV.zip
58490 b2b20f6d319854a1c5b3a8fe9b916876 http://data.gdeltproject.org/gdeltv2/20261116054500.mentions.CSV.zip
{size} {md5} http://data.gdeltproject.org/gdeltv2/20261116054500.gkg.csv.zip
"""
INDEX_TR = INDEX_EN.replace("20261116054500.", "20261116053000.translation.")


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _zip(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("x.gkg.csv", text)
    return buf.getvalue()


class FakeState:
    def __init__(self, fetched=()):
        self.fetched, self.remembered, self.notes = set(fetched), {}, {}

    async def has_fetched(self, url):
        return url in self.fetched

    def remember_etag(self, url, etag, status):
        self.remembered[url] = (etag, status)

    def report(self, key, value):
        self.notes[key] = self.notes.get(key, 0) + value


def test_real_gkg_rows_are_parsed():
    items = parse_gkg(REAL_SAMPLE.read_text(encoding="utf-8"), NOW, is_mock=False)
    assert len(items) == 3
    holiday, voters, hindi = items
    assert holiday.source.name == "sakshipost.com" and holiday.source.type == "publisher"
    assert holiday.original_text.startswith("Bank Holiday on November 16 for Chhath Puja")
    assert holiday.extra["gdelt_uttarakhand_locations"] == [
        {"name": "Dehradun, Uttaranchal, India", "lat": 30.3167, "lon": 78.0333}]
    assert holiday.extra["gdelt_seendate"] == datetime(2026, 11, 16, 5, 45, tzinfo=UTC)
    assert holiday.extra["language"] == "eng" and holiday.timestamps.published_at is None
    assert hindi.extra["language"] == "hin"
    assert any("\u0900" <= ch <= "\u097f" for ch in hindi.original_text)  # entities decoded
    assert "&#x" not in hindi.original_text
    # None of these real rows is an Uttarakhand incident: all are dropped by the filter.
    assert keep_relevant(items, TAXONOMY) == []


def test_index_and_last_hour_file_names():
    latest = parse_index(INDEX_EN.format(size=10, md5="ABC"))
    assert latest == GkgFile("https://data.gdeltproject.org/gdeltv2/20261116054500.gkg.csv.zip",
                             "abc", 10)
    files = recent_files(latest)
    assert [f.url.rsplit("/", 1)[1][:14] for f in files] == [
        "20261116050000", "20261116051500", "20261116053000", "20261116054500"]
    assert [f.md5 for f in files] == [None, None, None, "abc"]
    tr = recent_files(parse_index(INDEX_TR.format(size=1, md5="d")))
    assert tr[0].url.endswith("/20261116044500.translation.gkg.csv.zip")
    with pytest.raises(ConnectorError, match="no GKG file line"):
        parse_index("<html>maintenance</html>")


def test_md5_mismatch_is_refused():
    data = _zip("x")
    with pytest.raises(ConnectorError, match="MD5"):
        unzip_gkg(data, GkgFile("https://x/20261116054500.gkg.csv.zip", md5="0" * 32))
    assert unzip_gkg(data, GkgFile("u", md5=hashlib.md5(data).hexdigest())) == "x"


def _server(english: str, translation: str, seen: list[str]):
    files = {"20261116054500.gkg.csv.zip": _zip(english),
             "20261116053000.translation.gkg.csv.zip": _zip(translation)}

    def handler(req: httpx.Request) -> httpx.Response:
        name = req.url.path.rsplit("/", 1)[1]
        seen.append(name)
        if name == "lastupdate.txt":
            d = files["20261116054500.gkg.csv.zip"]
            return httpx.Response(200, text=INDEX_EN.format(size=len(d),
                                                            md5=hashlib.md5(d).hexdigest()))
        if name == "lastupdate-translation.txt":
            d = files["20261116053000.translation.gkg.csv.zip"]
            return httpx.Response(200, text=INDEX_TR.format(size=len(d),
                                                            md5=hashlib.md5(d).hexdigest()))
        if name in files:
            return httpx.Response(200, content=files[name])
        return httpx.Response(404)
    return handler


@pytest.mark.anyio
async def test_live_fetch_reads_both_streams_once_and_keeps_only_relevant():
    mock = render_fixture((FIXTURES_DIR / "gdelt_gkg_mock.tsv").read_text(encoding="utf-8"), NOW)
    english = mock.replace("MOCK: ", "").replace("mock-", "real-")
    translation = english  # same articles again: must not be stored twice
    seen: list[str] = []
    state = FakeState()
    async with _client(_server(english, translation, seen)) as client:
        items = await GdeltConnector().fetch_live(client, Settings(_env_file=None), NOW, state)
    assert len(items) == 2
    assert items[0].original_text.startswith("Landslide blocks highway near Joshimath")
    assert items[1].original_text.startswith("मॉक: रुद्रप्रयाग में बादल फटा")
    assert len(seen) == 10  # 2 indexes + 4 files per stream (6 older slots answer 404)
    assert state.notes == {"gdelt_missing_files": 6, "gdelt_english_files": 1,
                           "gdelt_translation_files": 1, "gdelt_articles_seen": 6}
    assert len(state.remembered) == 2

    seen.clear()  # next poll: both files already stored -> only the indexes and missing slots
    async with _client(_server(english, translation, seen)) as client:
        again = await GdeltConnector().fetch_live(client, Settings(_env_file=None), NOW,
                                                  FakeState(state.remembered))
    assert again == [] and "20261116054500.gkg.csv.zip" not in seen


@pytest.mark.anyio
async def test_server_error_fails_the_run():
    async with _client(lambda req: httpx.Response(503)) as client:
        with pytest.raises(httpx.HTTPStatusError):
            await GdeltConnector().fetch_live(client, Settings(_env_file=None), NOW, FakeState())


def test_cli_prints_one_clear_line_instead_of_a_traceback(pg_url):
    # The CLI uses a throwaway test database, never the machine's own DATABASE_URL (GitHub CI
    # 15 Dec 2026: the default local password failed there; on the Mac it read the demo DB).
    env = {**os.environ, "SOURCES_ENABLED": "", "PYTHONDONTWRITEBYTECODE": "1",
           "DATABASE_URL": pg_url}
    proc = subprocess.run([sys.executable, "-m", "cheqworld.cli", "run-connector", "gdelt"],
                          cwd=PROJECT_ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 1
    assert "Traceback" not in proc.stderr
    assert proc.stderr.strip().startswith("gdelt: run failed - Source 'gdelt' is disabled")
    assert proc.stdout == ""
    assert "\n" not in proc.stderr.strip()  # exactly one line


@pytest.mark.anyio
async def test_newest_file_listed_but_not_uploaded_yet_does_not_fail_the_run():
    """Seen live 16 Nov 2026: lastupdate.txt named 20261116120000.gkg.csv.zip, which answered
    404 for several minutes. The other stream must still be read and the poll must not fail."""
    mock = render_fixture((FIXTURES_DIR / "gdelt_gkg_mock.tsv").read_text(encoding="utf-8"), NOW)
    english = mock.replace("MOCK: ", "").replace("mock-", "real-")
    seen: list[str] = []
    real = _server(english, english, seen)

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/20261116054500.gkg.csv.zip"):
            seen.append("newest-404")
            return httpx.Response(404)
        return real(req)

    state = FakeState()
    async with _client(handler) as client:
        items = await GdeltConnector().fetch_live(client, Settings(_env_file=None), NOW, state)
    assert len(items) == 2  # from the translation stream
    assert state.notes["gdelt_newest_not_yet_available"] == 1
    assert not any(u.endswith("/20261116054500.gkg.csv.zip") for u in state.remembered)


# ------------------------------------------- one retry when GDELT drops the connection (2 Dec 2026)

NEWEST_EN = "20261116054500.gkg.csv.zip"


def _real_articles() -> str:
    mock = render_fixture((FIXTURES_DIR / "gdelt_gkg_mock.tsv").read_text(encoding="utf-8"), NOW)
    return mock.replace("MOCK: ", "").replace("mock-", "real-")


def _dropping(name: str, error: type[httpx.TransportError], times: int, seen: list[str]):
    """The test server, but `name` raises `error` on its first `times` requests."""
    english = _real_articles()
    real, drops = _server(english, english, seen), {"left": times}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/" + name) and drops["left"]:
            drops["left"] -= 1
            seen.append(name)
            raise error("server dropped the connection", request=req)
        return real(req)
    return handler


@pytest.fixture
def no_wait(monkeypatch):
    import cheqworld.connectors.gdelt as gdelt

    monkeypatch.setattr(gdelt, "RETRY_WAIT_S", 0)


@pytest.mark.anyio
async def test_a_dropped_connection_is_tried_once_more(no_wait):
    seen: list[str] = []
    async with _client(_dropping(NEWEST_EN, httpx.ReadError, 1, seen)) as client:
        items = await GdeltConnector().fetch_live(client, Settings(_env_file=None), NOW,
                                                  FakeState())
    assert len(items) == 2
    assert seen.count(NEWEST_EN) == 2


@pytest.mark.anyio
async def test_a_second_drop_fails_the_poll(no_wait):
    seen: list[str] = []
    async with _client(_dropping(NEWEST_EN, httpx.ReadTimeout, 99, seen)) as client:
        with pytest.raises(httpx.ReadTimeout):
            await GdeltConnector().fetch_live(client, Settings(_env_file=None), NOW, FakeState())
    assert seen.count(NEWEST_EN) == 2


@pytest.mark.anyio
async def test_no_internet_is_not_retried(no_wait):
    seen: list[str] = []
    async with _client(_dropping("lastupdate.txt", httpx.ConnectError, 99, seen)) as client:
        with pytest.raises(httpx.ConnectError):
            await GdeltConnector().fetch_live(client, Settings(_env_file=None), NOW, FakeState())
    assert seen.count("lastupdate.txt") == 1
