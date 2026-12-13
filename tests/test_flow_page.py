"""Full flow check page (11 Dec 2026): GET /flow walks the whole chain with real API calls.
Same rules as /demo and /moderator: a static shell, strict headers, no HTML from data, the login
token in memory only (only the page's random reporter ID is remembered)."""

from fastapi.testclient import TestClient
from test_pages import FORBIDDEN

from cheqworld.main import create_app


def flow(s):
    with TestClient(create_app(s)) as client:
        return client.get("/flow")


def test_flow_page_served_with_security_headers(settings):
    res = flow(settings)
    assert res.status_code == 200 and res.headers["content-type"].startswith("text/html")
    assert res.headers["cache-control"] == "no-store"
    assert res.headers["x-frame-options"] == "DENY"
    assert "connect-src 'self'" in res.headers["content-security-policy"]


def test_flow_page_never_builds_html_from_data_or_stores_the_token(settings):
    text = flow(settings).text
    allowed = ("localStorage.getItem(REP_KEY)", "localStorage.setItem(REP_KEY, reporterId)")
    assert text.count("localStorage") == 2
    for use in allowed:
        assert text.count(use) == 1, use
        text = text.replace(use, "")
    for word in FORBIDDEN:
        assert word not in text, word


def test_flow_page_walks_every_step(settings):
    text = flow(settings).text
    for call in ("/health/ready", "/v1/sources", "/v1/reports", "/trace", "/v1/review/tasks",
                 "/confirm", "/decision", "/reporter", "/v1/alerts", "/v1/conditions",
                 "/v1/journeys", "/v1/auth/login", "X-Reporter-Id"):
        assert call in text, call
    assert "Nothing is verified automatically" in text


def test_flow_page_holds_no_data_and_is_not_in_the_api_reference(settings):
    with TestClient(create_app(settings)) as client:
        assert "/flow" not in client.get("/openapi.json").json()["paths"]


def test_demo_page_shows_forecast_advisories_in_both_languages(settings):
    with TestClient(create_app(settings)) as client:
        text = client.get("/demo").text
    assert "/v1/conditions?lang=" in text and 'id="fcList"' in text
    assert "Forecast: next 3 days" in text and "पूर्वानुमान: अगले 3 दिन" in text
    assert "does NOT mean the area is safe" in text


def test_demo_page_shows_the_live_feeds_in_both_languages(settings):
    """13 Dec 2026 (Omar: 'on demo there is no live feed'): a card lists every source shown on
    the public map, when it was last checked, fresh / stale / not working, and how many of its
    items are on the map now - from the /v1/alerts reply, refreshed with it."""
    with TestClient(create_app(settings)) as client:
        text = client.get("/demo").text
    assert 'id="feeds"' in text and "function drawFeeds(" in text
    assert "Live data feeds" in text and "लाइव डेटा स्रोत" in text
    assert "last_success_at" in text and "use_permitted" in text
    assert "drawFeeds(d.sources, d.alerts)" in text
