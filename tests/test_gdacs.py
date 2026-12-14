"""GDACS connector (11 Dec 2026): global disaster alerts near Uttarakhand as "international
disaster alert" API suggestions. Our own text from the fields (never GDACS's description), no
earthquakes (USGS + EMSC cover them), only current events within 300 km. No network."""

from datetime import UTC, datetime

import httpx
import pytest

from cheqworld.alerts.items import suggestion_item
from cheqworld.alerts.service import suggestion_kind
from cheqworld.config import Settings
from cheqworld.connectors.base import ConnectorError
from cheqworld.connectors.gdacs import GdacsConnector, list_url, parse_gdacs

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


def feature(eventtype="FL", eventid=1100, episode=3, lon=78.5, lat=30.3, level="Orange",
            current="true", country="India", fromdate="2026-12-09T00:00:00",
            todate="2026-12-11T06:00:00", description="Flood in Uttarakhand, India"):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": {"eventtype": eventtype, "eventid": eventid, "episodeid": episode,
                           "alertlevel": level, "iscurrent": current, "country": country,
                           "fromdate": fromdate, "todate": todate, "name": description,
                           "description": description,
                           "url": {"report": f"https://www.gdacs.org/report.aspx?eventid={eventid}"},
                           "severitydata": {"severity": 2.0, "severitytext": "Magnitude 2"}}}


def test_flood_near_uttarakhand_becomes_our_own_text():
    [item] = parse_gdacs({"features": [feature()]}, NOW, is_mock=False)
    assert item.external_id == "gdacs-FL1100-Orange"
    assert item.original_text == "GDACS Orange alert: flood (India)."
    assert "Uttarakhand" not in item.original_text     # GDACS's own words are not used
    assert item.extra["alert_level"] == "Orange" and item.extra["event_type"] == "FL"
    assert item.timestamps.event_time == datetime(2026, 12, 11, 6, 0, tzinfo=UTC)  # latest update
    assert item.source.type == "recognized_org" and "GDACS" in item.source.attribution
    assert item.original_url.startswith("https://www.gdacs.org/report.aspx")


def test_far_past_and_earthquake_events_are_skipped():
    data = {"features": [
        feature(eventid=1, lon=94.5, lat=28.5),                   # Arunachal, ~1500 km
        feature(eventid=2, current="false"),                      # over
        feature(eventtype="EQ", eventid=3),                       # quakes come from USGS/EMSC
        feature(eventid=4, eventtype="WF", lon=79.5, lat=29.4),   # wildfire in Kumaon: kept
    ]}
    assert [i.external_id for i in parse_gdacs(data, NOW, is_mock=False)] == ["gdacs-WF4-Orange"]


def test_list_url_asks_for_the_last_week_without_earthquakes():
    url = list_url(NOW)
    assert "eventlist=FL%3BTC%3BVO%3BDR%3BWF" in url
    assert "fromDate=2026-12-04" in url and "toDate=2026-12-11" in url


@pytest.mark.anyio
async def test_feed_problems_become_clear_errors():
    async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda req: httpx.Response(500, text="err"))) as client:
        with pytest.raises(ConnectorError, match="GDACS returned HTTP 500"):
            await GdacsConnector().fetch_live(client, Settings(_env_file=None), NOW)


@pytest.mark.anyio
async def test_gdacs_gets_a_longer_read_wait_than_other_feeds():
    """Live 13-14 Dec: gdacs.org often needs 50+ s to answer, so the shared 20 s wait made most
    polls fail. GDACS alone waits up to 90 s for the answer, still under the 120 s poll limit."""
    seen = {}

    def answer(req):
        seen.update(req.extensions["timeout"])
        return httpx.Response(200, json={"features": []})

    settings = Settings(_env_file=None)
    async with httpx.AsyncClient(transport=httpx.MockTransport(answer), timeout=20) as client:
        assert await GdacsConnector().fetch_live(client, settings, NOW) == []
    assert seen["read"] == 90
    assert seen["connect"] == 20
    assert seen["read"] < settings.poll_time_limit_s


def test_pin_kind_label_and_severity(rules, taxonomy):
    assert suggestion_kind(rules, "gdacs", "recognized_org") == "disaster_alert"
    assert rules.severity["gdacs"] == {"Green": "low", "Orange": "high", "Red": "critical"}
    for lang in ("en", "hi"):
        assert "{source_name}" in rules.api_suggestions["labels"]["disaster_alert"][lang]


def test_mock_fixture_is_labelled_mock():
    items = GdacsConnector().fetch_mock(Settings(_env_file=None), NOW)
    assert items and all(i.is_mock for i in items)


def _event(rules):
    from types import SimpleNamespace as N
    return N(id="ev1", source=N(id="gdacs", type="recognized_org", name="GDACS",
                                attribution="GDACS", url=None),
             extra={"alert_level": "Red", "event_type": "FL"}, categories=[],
             location=N(candidates=[], district="Uttarkashi", point=None, area_description=None),
             text=N(cleaned="GDACS Red alert: flood (India)."),
             timing=N(classification="LIVE"), timestamps=N(received_at=NOW, expires_at=None),
             is_mock=False, original_url="https://www.gdacs.org/report.aspx?eventid=1")


def test_suggestion_item_uses_alert_level(rules, taxonomy):
    item = suggestion_item(_event(rules), rules, taxonomy, "en")
    assert item["source_kind"] == "disaster_alert"
    assert item["severity"]["level"] == "critical"
    assert item["title"] == "GDACS Red alert: flood (India)."
    assert "international" in item["label"].lower()


def test_daily_episodes_of_the_same_level_are_one_item():
    a = parse_gdacs({"features": [feature(episode=3)]}, NOW, is_mock=False)[0]
    b = parse_gdacs({"features": [feature(episode=4)]}, NOW, is_mock=False)[0]
    red = parse_gdacs({"features": [feature(episode=5, level="Red")]}, NOW, is_mock=False)[0]
    assert a.external_id == b.external_id == "gdacs-FL1100-Orange"
    assert red.external_id == "gdacs-FL1100-Red"            # a higher level is news
