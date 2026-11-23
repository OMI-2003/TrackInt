"""Part E pages (Omar 20 Nov 2026): /moderator and /demo are static shells served by the
backend (like /monitor). They hold no data, keep the login token in memory only, put every
reporter text on screen as text (never as HTML) and load only pinned outside files."""

import re

import pytest
from apiutil import MOD
from fastapi.testclient import TestClient
from test_fast_alert_gate import report

from cheqworld.main import create_app

FORBIDDEN = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "localStorage",
             "sessionStorage", "document.cookie", "eval(")


def page(s, path):
    with TestClient(create_app(s)) as client:
        return client.get(path)


@pytest.mark.parametrize("path", ["/moderator", "/demo"])
def test_page_served_with_security_headers(settings, path):
    res = page(settings, path)
    assert res.status_code == 200 and res.headers["content-type"].startswith("text/html")
    assert res.headers["cache-control"] == "no-store"
    assert res.headers["x-frame-options"] == "DENY"
    csp = res.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "https://cdnjs.cloudflare.com" in csp
    assert "frame-ancestors 'none'" in csp and "connect-src 'self'" in csp


@pytest.mark.parametrize("path", ["/moderator", "/demo"])
def test_page_never_builds_html_from_data_or_stores_the_token(settings, path):
    text = page(settings, path).text
    for word in FORBIDDEN:
        assert word not in text, word


@pytest.mark.parametrize("path", ["/moderator", "/demo"])
def test_outside_files_are_pinned_with_integrity(settings, path):
    text = page(settings, path).text
    for tag in re.findall(r"<(?:script|link)[^>]+cdnjs[^>]*>", text):
        assert "/1.9.4/" in tag and 'integrity="sha512-' in tag and "crossorigin" in tag


def test_moderator_page_holds_no_data(fa):
    report(fa, "Landslide near Secretvillage, road blocked")
    assert "Secretvillage" not in page(fa, "/moderator").text


def test_moderator_page_uses_the_moderation_api(settings):
    text = page(settings, "/moderator").text
    for part in ("/v1/auth/login", "/v1/auth/logout", "/v1/review/unverified", "held=only",
                 "flagged=only", "background=only", "background=exclude", "/release",
                 "/decision", "/confirm", "/hide-text", "/show-text", "/updates", "/v1/events/",
                 "/sender", "/media/", "reject_reason", "/block-sender", "/monitor"):
        assert part in text, part


def test_moderator_page_handles_expired_login_and_conflicts(settings):
    text = page(settings, "/moderator").text
    assert "status === 401" in text and "status === 409" in text


def test_pages_are_not_in_the_api_reference(settings):
    with TestClient(create_app(settings)) as client:
        paths = client.get("/openapi.json").json()["paths"]
    assert "/moderator" not in paths and "/demo" not in paths


def test_moderator_api_still_needs_login(settings):
    with TestClient(create_app(settings)) as client:
        assert client.get("/v1/review/unverified").status_code == 401
        assert client.get("/v1/review/unverified", headers=MOD).status_code == 200


def test_demo_page_uses_public_api_and_pinned_map(settings):
    res = page(settings, "/demo")
    text = res.text
    assert "https://*.tile.openstreetmap.org" in res.headers["content-security-policy"]
    for part in ("/v1/alerts", "lang=", "/v1/reports", "/trace", "message_hi", "/v1/risk/districts",
                 "OpenStreetMap contributors", "leaflet/1.9.4/leaflet.min.js"):
        assert part in text, part


def test_demo_page_asks_for_login_before_behind_the_scenes(settings):
    text = page(settings, "/demo").text
    assert 'id="loginForm"' in text
    assert "if (!token)" in text          # the trace is fetched only after a moderator login


def test_demo_page_holds_no_data(fa):
    report(fa, "Landslide near Secretvillage, road blocked")
    assert "Secretvillage" not in page(fa, "/demo").text
