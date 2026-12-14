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


# ------------------------------------------------ bug D (browser check 14 Dec 2026)
def _flow_js(body, tmp_path):
    import re
    import subprocess
    from pathlib import Path

    import pytest
    from test_demo_page_js import RUNNER

    if RUNNER is None:
        pytest.skip("needs macOS JavaScriptCore (jsc) or Node.js")
    page_file = Path(__file__).resolve().parents[1] / "src" / "cheqworld" / "web" / "flow.html"
    src = page_file.read_text(encoding="utf-8")
    code = []
    for name in ("sourceBadge", "showError", "queueText"):
        m = re.search(rf"^function {name}\(.*?^}}$", src, re.M | re.S)
        assert m, name
        code.append(m.group(0))
    script = tmp_path / "flow_test.js"
    script.write_text('const say = typeof print === "function" ? print : (s) => console.log(s);\n'
                      'function check(ok, what) { if (!ok) throw new Error("FAILED: " + what); }\n'
                      + "\n".join(code) + "\n" + body + '\nsay("OK");\n', encoding="utf-8")
    out = subprocess.run([RUNNER, str(script)], capture_output=True, text=True, timeout=30)
    assert out.stdout.strip().endswith("OK"), out.stdout + out.stderr


def test_flow_source_badge_matches_reality(tmp_path):
    """D2: working, fresh sources said 'configured unverified' and OSRM 'live verified' (yellow).
    The badge now follows the data: fresh = live (green), stale = late, error = not working."""
    _flow_js("""
const b = (s) => sourceBadge(s).join("|");
const cu = { state: "configured_unverified", freshness: "fresh" };
check(b(cu) === "ok|live", b(cu));
check(b({ state: "live_verified", freshness: "fresh" }) === "ok|live", "lv fresh");
check(b({ state: "live_verified", freshness: "stale" }) === "warn|late", "stale");
check(b({ state: "error", freshness: "stale" }) === "bad|not working", "error");
const nf = { state: "configured_unverified", freshness: "never_fetched" };
check(b(nf) === "wait|waiting for first data", "never");
const na = { state: "live_verified", freshness: "not_applicable" };
check(b(na) === "wait|set up (no feed)", "osrm");
check(b({ state: "disabled", freshness: "unavailable" }) === "wait|off", "off");
""", tmp_path)


def test_flow_hides_an_error_older_than_the_last_success(tmp_path):
    """D1: a red 'last error' showed under healthy sources whose last success was newer."""
    _flow_js("""
const ok = { last_error: "ReadTimeout", last_error_at: "2026-12-14T04:00:00Z",
             last_success_at: "2026-12-14T10:00:00Z" };
check(showError(ok) === false, "old error shown");
check(showError({ ...ok, last_error_at: "2026-12-14T11:00:00Z" }) === true, "new error hidden");
const never = { last_error: "x", last_error_at: "2026-12-14T11:00:00Z", last_success_at: null };
check(showError(never) === true, "never ok");
check(showError({ last_error: null }) === false, "no error");
""", tmp_path)


def test_flow_queue_as_readable_numbers(tmp_path):
    """D4: the queue showed as raw JSON."""
    _flow_js("""
const q = { counts: { queued: 0, running: 1, succeeded: 528, failed: 268, dead: 3 } };
const t = queueText(q);
check(t === "queued 0 · running 1 · done 528 · failed 268 · dead 3", t);
""", tmp_path)


def test_flow_steps_are_in_number_order(settings):
    """D3: step 8 (Forecast advisories) sat next to step 1."""
    import re

    text = flow(settings).text
    steps = [int(n) for n in re.findall(r'<span class="n">(\d+)</span>', text)]
    assert steps == sorted(steps) == list(range(1, 10))


def test_public_feeds_have_hindi_names(settings):
    """Bug E (browser check 14 Dec 2026): the Live data feeds card showed 'NDMA SACHET CAP feed',
    'NASA FIRMS active-fire detections', ... in Hindi mode. Every feed the public card lists has
    a Hindi name in config/sources.yaml, the API gives it, the page uses it."""
    from cheqworld.config_files import load_sources

    public = ("sachet", "nasa_firms", "usgs_earthquakes", "gdelt", "emsc_earthquakes", "gdacs",
              "imd_district_warning", "open_meteo_forecast", "open_meteo_flood")
    sources = load_sources(settings.config_dir)
    for sid in public:
        assert sources[sid].name_hi and any("ऀ" <= ch <= "ॿ" for ch in
                                            sources[sid].name_hi), sid
    with TestClient(create_app(settings)) as client:
        listed = {s["id"]: s for s in client.get("/v1/sources").json()}
    assert listed["imd_district_warning"]["name_hi"] == "IMD ज़िला चेतावनियाँ"
    from test_pages import page

    text = page(settings, "/demo").text
    assert '(lang === "hi" && x.name_hi) || x.name' in text
