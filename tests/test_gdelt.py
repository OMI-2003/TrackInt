"""GDELT relevance filter, rate-limit handling and the CLI error line (no network)."""

import os
import subprocess
import sys
from datetime import UTC, datetime

import httpx
import pytest

from cheqworld.config import PROJECT_ROOT, Settings
from cheqworld.config_files import load_taxonomy
from cheqworld.connectors.base import ConnectorError
from cheqworld.connectors.gdelt import RATE_LIMITED, GdeltConnector, is_relevant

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
THROTTLE_TEXT = "Please limit requests to one every 5 seconds or contact us for larger queries."


@pytest.mark.parametrize("title", RELEVANT)
def test_incident_headlines_are_kept(title):
    assert is_relevant(title, TAXONOMY)


@pytest.mark.parametrize("title", REAL_IRRELEVANT + OTHER_IRRELEVANT)
def test_round_ups_explainers_and_other_states_are_dropped(title):
    assert not is_relevant(title, TAXONOMY)


def test_mock_fixture_still_passes_the_filter():
    assert len(GdeltConnector().fetch_mock(Settings(_env_file=None), NOW)) == 2


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _articles(*titles: str) -> dict:
    return {"articles": [{"url": f"https://news.example.invalid/{i}", "title": t,
                          "seendate": "20261106T060000Z", "domain": "news.example.invalid"}
                         for i, t in enumerate(titles)]}


@pytest.mark.anyio
async def test_live_fetch_keeps_only_relevant_articles():
    data = _articles(REAL_IRRELEVANT[2], RELEVANT[0], OTHER_IRRELEVANT[0])
    async with _client(lambda req: httpx.Response(200, json=data)) as client:
        items = await GdeltConnector().fetch_live(client, Settings(_env_file=None), NOW)
    assert [i.original_text for i in items] == [RELEVANT[0]]


@pytest.mark.anyio
@pytest.mark.parametrize("status", [429, 200])  # GDELT may send the text with either status
async def test_throttle_reply_is_reported_as_rate_limited(status):
    async with _client(lambda req: httpx.Response(status, text=THROTTLE_TEXT)) as client:
        with pytest.raises(ConnectorError) as exc:
            await GdeltConnector().fetch_live(client, Settings(_env_file=None), NOW)
    assert str(exc.value) == RATE_LIMITED


def test_cli_prints_one_clear_line_instead_of_a_traceback():
    env = {**os.environ, "SOURCES_ENABLED": "", "PYTHONDONTWRITEBYTECODE": "1"}
    proc = subprocess.run([sys.executable, "-m", "cheqworld.cli", "run-connector", "gdelt"],
                          cwd=PROJECT_ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 1
    assert "Traceback" not in proc.stderr
    assert proc.stderr.strip().startswith("gdelt: run failed - Source 'gdelt' is disabled")
    assert proc.stdout == ""
    assert "\n" not in proc.stderr.strip()  # exactly one line
