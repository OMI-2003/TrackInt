"""Parsers are tested against the bundled MOCK fixtures only - no network access."""

from cheqworld.config import Settings
from cheqworld.connectors.base import render_fixture
from cheqworld.connectors.firms import FirmsConnector
from cheqworld.connectors.gdelt import GdeltConnector
from cheqworld.connectors.sachet import SachetConnector, parse_cap


def test_render_fixture_tokens(now):
    out = render_fixture("{{now}}|{{now+6h}}|{{now-1d:%Y-%m-%d}}", now)
    assert out == "2026-11-03T12:00:00+00:00|2026-11-03T18:00:00+00:00|2026-11-02"


def test_sachet_mock_cap(now):
    [item] = SachetConnector().fetch_mock(Settings(), now)
    assert item.is_mock and item.source.name.startswith("MOCK")
    assert item.source.type == "official_agency"
    assert item.external_id == "MOCK-SACHET-0001"
    assert item.timestamps.expires_at > now > item.timestamps.onset_at
    assert item.timestamps.published_at is not None and item.timestamps.retrieved_at == now
    assert 30.3 < item.submitted_location.lat < 30.7  # polygon centroid in Chamoli
    assert "[hi-IN]" in item.original_text and "[en-IN]" in item.original_text


def test_cap_parser_handles_circle_and_no_namespace():
    xml = """<alert><identifier>t1</identifier><sent>2026-11-03T10:00:00+05:30</sent>
    <status>Test</status><msgType>Alert</msgType><info><event>x</event>
    <area><areaDesc>A</areaDesc><circle>30.1,78.2 5</circle></area></info></alert>"""
    cap = parse_cap(xml)
    assert cap["status"] == "Test" and cap["circles"] == ["30.1,78.2 5"]
    assert cap["sent"].utcoffset().total_seconds() == 0  # stored as UTC


def test_firms_mock_is_labelled_detection(now):
    items = FirmsConnector().fetch_mock(Settings(), now)
    assert len(items) == 2
    for it in items:
        assert it.source.type == "satellite" and it.is_mock
        assert "not ground-confirmed" in it.original_text.lower()
        assert it.timestamps.event_time < now


def test_gdelt_mock_keeps_publisher_and_separate_times(now):
    items = GdeltConnector().fetch_mock(Settings(), now)
    assert len(items) == 2
    assert all(i.source.type == "publisher" for i in items)
    assert all(i.timestamps.published_at is None for i in items)
    assert all(i.extra["gdelt_seendate"] is not None for i in items)
