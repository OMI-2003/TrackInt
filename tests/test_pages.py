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
    if path == "/demo":
        # 1 Dec 2026 (Omar, option A): the demo page remembers only its random reporter ID,
        # in exactly these two places; the login token is never stored.
        allowed = ("localStorage.getItem(REPORTER_KEY)", "localStorage.setItem(REPORTER_KEY, id)")
        assert text.count("localStorage") == 2
        for use in allowed:
            assert text.count(use) == 1, use
            text = text.replace(use, "")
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
    for part in ("/v1/auth/login", "/v1/auth/logout", "/v1/review/unverified",
                 "flagged=only", "/v1/review/suggestions", "/release", "/reopen",
                 "order=newest_decided",
                 "/decision", "/confirm", "/hide-text", "/show-text", "/updates", "/v1/events/",
                 "/sender", "/media/", "reject_reason", "/block-sender", "/monitor",
                 "/reporter", "not_true", "reporter_watch"):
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
                 "OpenStreetMap contributors", "leaflet/1.9.4/leaflet.min.js",
                 "X-Reporter-Id", 'id="newRep"'):
        assert part in text, part


def test_demo_page_says_the_reporter_is_remembered_in_both_languages(settings):
    text = page(settings, "/demo").text
    assert "travex-demo-reporter-id" in text
    assert 'id="t-remembered"' in text
    assert text.count('"t-remembered":') == 2      # English and Hindi texts


def test_demo_page_asks_for_login_before_behind_the_scenes(settings):
    text = page(settings, "/demo").text
    assert 'id="loginForm"' in text
    assert "if (!token)" in text          # the trace is fetched only after a moderator login


def test_demo_page_holds_no_data(fa):
    report(fa, "Landslide near Secretvillage, road blocked")
    assert "Secretvillage" not in page(fa, "/demo").text


# ---- Final review fixes (23 Nov 2026) ----

def test_map_tooltips_never_take_text_as_html(settings):
    """Review I1: Leaflet turns a string tooltip into HTML; pass an element instead."""
    text = page(settings, "/demo").text
    assert "bindTooltip(" in text and "bindTooltip(a." not in text and "bindTooltip(el(" in text


def test_map_tiles_get_a_referrer(settings):
    """Review I8: OpenStreetMap tile servers expect a referrer from web pages."""
    res = page(settings, "/demo")
    assert res.headers["referrer-policy"] == "strict-origin-when-cross-origin"


def test_refresh_never_wipes_an_open_form(settings):
    """Review I5: the regular refresh waits while a form is open (behaviour of formOpen and
    Cancel: tests/test_moderator_page_js.py, bug audit 30 Nov 2026)."""
    text = page(settings, "/moderator").text
    assert "const paused = !force && formOpen();" in text and "if (paused) return;" in text
    assert "refresh(true)" in text
    # review 30 Nov: a click aimed at the old list is stopped (tests/test_moderator_page_js.py)
    assert '$("list").addEventListener("click", guardClick, true);' in text


def test_decisions_do_not_leave_tasks_claimed(settings):
    """Review I6: a failed decision must not hide the task in 'in review'; timing is asked
    when it is unclear."""
    text = page(settings, "/moderator").text
    assert "/claim" not in text and 'timing === "UNCLEAR"' in text


def test_confirmed_alerts_can_get_public_updates(settings):
    """Review I7: confirmed alerts stay reachable for 'Add update'."""
    text = page(settings, "/moderator").text
    # since 1 Dec 2026 the tab lists every alert live on the map (also those without a group)
    # since 15 Dec 2026 they are in the "On the map" tab (labelled Confirmed)
    # since 16 Dec 2026 also in "Verified alerts" (labelled confirmed by a moderator)
    assert "/v1/review/live" in text and 'data-tab="map"' in text and 'data-tab="verified"' in text
    assert "VERIFIED - confirmed by a moderator" in text
    for label in ("Mark as over", "Take down", "Add update"):
        assert label in text


def test_confirmed_groups_can_be_listed(fa):
    from test_fast_alert_gate import alerts
    from test_unverified_moderation import post
    s = fa.model_copy(update={"unverified_display_enabled": True, "fast_alerts_enabled": False})
    report(s, "Landslide near the village, road blocked")
    [g] = alerts(s)
    assert post(s, f"/v1/review/unverified/{g['id']}/confirm",
                {"basis": "saw_myself"}).status_code == 200
    with TestClient(create_app(s)) as client:
        rows = client.get("/v1/review/unverified", params={"status": "confirmed"},
                          headers=MOD).json()
    assert [r["id"] for r in rows] == [g["id"]] and rows[0]["incident_id"]


def test_tapping_the_map_moves_one_report_marker(settings):
    """Omar 23 Nov: every tap added a new blue dot; the report place is one marker that moves."""
    text = page(settings, "/demo").text
    assert "if (pickMarker) pickMarker.remove()" in text and "pick.marker" not in text


def test_behind_the_scenes_never_prints_null(settings):
    """Omar 23 Nov: 'null' appeared under the steps (a null passed to replaceChildren)."""
    assert "tr.processing ? el(" not in page(settings, "/demo").text


def test_task_cards_confirm_and_publish_also_in_background(settings):
    """Omar 26 Nov 2026: every task card that is not held (Background too) has 'Confirm and
    publish', which calls the one-step confirm (Verified + published)."""
    text = page(settings, "/moderator").text
    assert '"/v1/review/tasks/" + t.id + "/confirm"' in text
    assert 'tab !== "background"' not in text
    assert "confirmTaskForm(t)" in text


def test_confirm_form_offers_no_past_timing(settings):
    """Review I3: only present + future calamities are published."""
    text = page(settings, "/moderator").text
    form = text[text.index("function confirmTaskForm"):]
    form = form[:form.index("\n}\n")]
    assert '"POST"' not in form


def test_cards_show_hint_chips_safely(settings):
    """Moderator hints (Omar 26 Nov 2026): chips on task cards, group cards and the detail
    screen, built from text only."""
    text = page(settings, "/moderator").text
    assert "function hintChips(" in text
    assert text.count("hintChips(") >= 4          # definition + task card + group card + detail
    chips = text[text.index("function hintChips("):]
    chips = chips[:chips.index("\n}\n")]
    assert "innerHTML" not in chips


def test_needs_me_now_is_the_first_and_default_tab(settings):
    """Omar 26 Nov 2026: one list, most urgent first, with the reasons and points. Since 15 Dec
    2026 it is the "To check" tab, the first of three (To check | On the map | Closed)."""
    text = page(settings, "/moderator").text
    tabs = text[text.index('role="tablist"'):text.index("</nav>")]
    assert tabs.index('data-tab="check"') < tabs.index('data-tab="verified"') < tabs.index(
        'data-tab="map"') < tabs.index('data-tab="closed"')
    assert ">Non-verified alerts<" in tabs and ">Verified alerts<" in tabs   # 16 Dec 2026
    assert 'data-tab="check" aria-selected="true"' in tabs
    assert 'let tab = "check"' in text and "/v1/review/now" in text
    assert "function nowCard(" in text


def test_moderator_page_has_three_tabs_and_one_topic_menu(settings):
    """Omar 15 Dec 2026: 7 tabs and 9 topic chips were too many. 16 Dec 2026: 4 tabs
    (Non-verified alerts | Verified alerts | On the map | Closed)."""
    text = page(settings, "/moderator").text
    tabs = text[text.index('role="tablist"'):text.index("</nav>")]
    assert tabs.count('role="tab"') == 4
    for old in ("now", "alerts", "held", "flagged", "other", "suggestions", "confirmed"):
        assert f'data-tab="{old}"' not in text, old
    assert '<select id="topic"' not in tabs and '<select id="topic"' in text   # not a tab
    assert "Non-verified alerts" in tabs and "On the map" in tabs and "To check" not in tabs


def test_now_list_is_fetched_only_while_its_tab_is_open(settings):
    """Review 26 Nov: the regular refresh (every 5 s since 30 Nov) skips the ranked list when
    another tab is open."""
    text = page(settings, "/moderator").text
    assert 'tab === "check" || performance.now() - nowAt >= NOW_EVERY_MS ? api(NOW_PATH)' in text
    assert 'NOW_PATH = "/v1/review/now?limit=200"' in text
    assert 'tab === "closed" ? api(CLOSED_PATH) : Promise.resolve(data.closed)' in text


def test_cards_show_waiting_time_in_colour(settings):
    """Waiting-time warning (Omar 26 Nov 2026): amber after 30 min, red after 2 h."""
    text = page(settings, "/moderator").text
    assert "function waitLine(" in text and text.count("waitLine(") >= 3
    assert ".wait-amber" in text and ".wait-red" in text


def test_background_tab_can_close_old_items(settings):
    """Omar 26 Nov 2026: count first, then confirm; choices from the API."""
    text = page(settings, "/moderator").text
    for part in ("/v1/review/background/options", "/v1/review/background/close", "dry_run",
                 "function bulkCloseForm("):
        assert part in text, part


def test_bulk_close_confirms_exactly_what_was_counted(settings):
    """Review I1: the confirm sends the counted choice; changing a choice clears the answer."""
    text = page(settings, "/moderator").text
    form = text[text.index("function bulkCloseForm("):]
    form = form[:form.index("\n}\n")]
    assert "const chosen = body()" in form and "act(\"/v1/review/background/close\", chosen" in form
    assert "onchange" in form


def test_reporter_profile_list_is_wrapped(settings):
    """Review fix (30 Nov 2026): the browser's replaceChildren does not flatten arrays, so the
    'Latest reports' rows must be wrapped in an element (else '[object HTMLDivElement]')."""
    text = page(settings, "/moderator").text
    assert 'el("div", null, p.reports.map(' in text
    assert "Profile not available" in text


def test_demo_map_dots_are_small(settings):
    """Omar 1 Dec 2026: the map filled up; dots smaller, the 'around here' circle lighter."""
    text = page(settings, "/demo").text
    assert 'radius: a.kind === "moderated_incident" ? 6 : 5' in text
    # 15 Dec 2026 (Omar: affected areas must be visible): UNVERIFIED areas stay lighter and
    # dashed (8 %), confirmed / official areas 15 %; the dots stay small
    assert "weight: 1.5" in text and 'a.kind === "unverified_report" ? .08 : .15' in text


def test_demo_map_highlights_uttarakhand(settings):
    """Omar 1 Dec 2026: the border the backend checks, under the alert dots, taps still work."""
    text = page(settings, "/demo").text
    assert "/v1/map/coverage" in text and 'createPane("coverage")' in text
    assert text.count("interactive: false") >= 2              # the grey mask and the border line
    assert ".bindTooltip(el(" in text                          # district names: no HTML from data
    assert text.count('"t-coverage":') == 2                    # English and Hindi tip
    assert 'id="t-coverage"' in text


def test_dot_layer_lets_the_mouse_reach_the_district_lines(settings):
    """Review 1 Dec 2026: Leaflet's SVG for the alert dots covers the whole map and caught every
    mouse event, so district names never showed. The dots themselves stay clickable."""
    text = page(settings, "/demo").text
    assert ".leaflet-overlay-pane > svg { pointer-events: none; }" in text


def test_clicking_a_district_draws_no_focus_box(settings):
    """Omar 1 Dec 2026: clicking Dehradun drew a square (Chrome's focus outline around the
    district shape). The district lines show no focus box."""
    text = page(settings, "/demo").text
    assert ".leaflet-coverage-pane path:focus { outline: none; }" in text


def test_moderator_page_loads_categories_and_has_the_topic_filter(settings):
    """Omar 1 Dec 2026: categories come from the API (never a list in the page code)."""
    text = page(settings, "/moderator").text
    assert 'api("/v1/categories")' in text and 'id="topic"' in text
    for word in ("Change category", "Leads: ", "AI model: "):
        assert word in text
    assert '"landslide"' not in text                       # no hard-coded category list



def test_background_tab_became_api_suggestions(settings):
    """Omar 2 Dec 2026: one tab for every API item (Confirm / Update / Take down)."""
    text = page(settings, "/moderator").text
    # since 15 Dec 2026 API items are in the "On the map" tab; since 16 Dec 2026 also in
    # Verified / Non-verified alerts, labelled VERIFIED or UNVERIFIED (no "API item" any more)
    assert 'data-tab="map"' in text and 'data-tab="background"' not in text
    assert '"UNVERIFIED on the map"' in text and '"API item"' not in text
    demo = page(settings, "/demo").text
    assert 'a.kind === "api_suggestion"' in demo and "L.divIcon" in demo


def test_clicking_a_route_or_hazard_draws_no_focus_box(settings):
    """Omar 2 Dec 2026: clicking the planned route drew a big rectangle (Chrome's focus outline
    around the whole route line). No map shape shows a focus box."""
    text = page(settings, "/demo").text
    assert ".leaflet-container path:focus { outline: none; }" in text


def test_demo_send_a_report_sits_right_under_the_map(settings):
    """Omar 14 Dec 2026: after tapping the map he had to scroll past Alerts, Live data feeds and
    Plan a journey to send the report. The report card now comes straight after the map card
    (phone: map, then report); on a wide screen it stays in the map's column, Alerts on the
    right."""
    text = page(settings, "/demo").text
    sections = re.findall(r'<section class="card"(?: id="(\w+)")?', text)
    # 16 Dec 2026: the map card spans the page; Send a report and Alerts sit below it
    assert sections[:3] == ["mapCard", "sendCard", "alertsCard"], sections
    after_map = text.split('<div id="map"', 1)[1]
    assert after_map.index('id="sendCard"') < after_map.index('id="t-alerts"')
    assert "#sendCard { grid-column: 1; grid-row: 2; }" in text
    assert "#alertsCard { grid-column: 2; grid-row: 2;" in text


def test_demo_map_tap_brings_the_report_form_into_view(settings):
    text = page(settings, "/demo").text
    click = text.split('map.on("click"', 1)[1].split("\n  });", 1)[0]
    assert 'setPlace(e.latlng.lat, e.latlng.lng, 50, UI[lang].tapped);' in click
    assert '$("sendCard").scrollIntoView({ behavior: "smooth", block: "nearest" });' in click
    # a tap that picks a journey start/end must not jump to the report form
    assert click.index("if (journeyPick)") < click.index('$("sendCard")')


def test_demo_report_form_has_a_place_search(settings):
    """Omar 14 Dec 2026: search where the report is (same search as Plan a journey)."""
    text = page(settings, "/demo").text
    card = text.split('id="sendCard"', 1)[1].split("</section>", 1)[0]
    assert 'id="rPlace"' in card and 'id="rPlaceList"' in card
    assert card.index('id="rPlace"') < card.index('id="gps"')
    assert '"t-searchplace": "Search a place"' in text and '"t-searchplace": "जगह खोजें"' in text
    assert 'placeSearch($("rPlace"), $("rPlaceList"),' in text
    assert 'placeSearch($(which === "from" ? "jFrom" : "jTo")' in text   # journey uses the same


def test_searched_place_never_counts_as_phone_gps(settings):
    """A searched place is sent coarser than the phone-GPS limit for push alerts and witnesses,
    and with its name as place_text for the moderator."""
    import yaml

    text = page(settings, "/demo").text
    acc = int(re.search(r"const SEARCHED_PLACE_ACC_M = (\d+);", text).group(1))
    rules = yaml.safe_load((settings.config_dir / "alert_rules.yaml").read_text(encoding="utf-8"))
    assert acc > rules["fast_alerts"]["max_gps_accuracy_m"]
    assert 'if (pick.name) form.append("place_text", pick.name);' in text


def test_demo_alert_list_fills_the_tall_alerts_card(settings):
    """Omar 14 Dec 2026 (screenshot): with Alerts beside map + report, the list stopped at its
    old 560 px and left an empty box under a cut-off alert. On a wide screen the list now fills
    the card (scrolls inside it) without making the card taller ('contain: size')."""
    text = page(settings, "/demo").text
    wide = text.split("@media (min-width: 900px) {", 1)[1].split("\n}", 1)[0]
    assert "#alertsCard { grid-column: 2; grid-row: 2; display: flex; " \
           "flex-direction: column; }" in wide
    assert "#alertsCard #list { flex: 1 1 0; max-height: none; min-height: 320px; " \
           "contain: size; }" in wide


def test_forecast_markers_are_real_diamonds(settings):
    """Omar 14 Dec 2026: forecast advisories looked like API-suggestion squares. Leaflet moves a
    marker with its own 'transform', which wiped out 'rotate(45deg)' on the marker itself, so the
    diamond is now drawn by a rotated ::before inside it."""
    text = page(settings, "/demo").text
    fc = re.search(r"^\.fc \{[^}]*\}", text, re.M).group(0)
    assert "transform" not in fc
    before = re.search(r"^\.fc::before \{[^}]*\}", text, re.M).group(0)
    assert "transform: rotate(45deg)" in before and 'content: ""' in before
    assert ".fc.fc-warning::before" in text


def test_demo_district_lights_up_under_the_mouse(settings):
    """Omar 14 Dec 2026: hovering over a district highlights it (solid thicker outline + light
    fill) and it goes back when the mouse leaves; its name stays in the tooltip."""
    text = page(settings, "/demo").text
    draw = text.split("function drawCoverage() {", 1)[1].split("\n}\n", 1)[0]
    assert "const DISTRICT_STYLE = " in text and "const DISTRICT_HOVER = " in text
    hover = re.search(r"const DISTRICT_HOVER = (\{[^}]*\});", text).group(1)
    assert "fillOpacity: .18" in hover and "weight: 3" in hover and "dashArray: null" in hover
    assert "style: DISTRICT_STYLE" in draw
    assert 'mouseover: (e) => e.target.setStyle(DISTRICT_HOVER)' in draw
    assert 'mouseout: (e) => e.target.setStyle(DISTRICT_STYLE)' in draw
    assert ".bindTooltip(" in draw                              # the name is still shown


def test_demo_alert_details_open_where_the_list_is(settings):
    """Browser check 14 Dec 2026: an alert's details opened ~1700 px below the list. Now they
    take the Alerts card's place (wide screen: right column; phone: right after the map + form)
    and Close brings the list back."""
    text = page(settings, "/demo").text
    sections = re.findall(r'<section class="card"(?: id="(\w+)")?', text)
    assert sections.index("alertPage") == sections.index("alertsCard") + 1
    wide = text.split("@media (min-width: 900px) {", 1)[1].split("\n}", 1)[0]
    assert "#alertPage { grid-column: 2; grid-row: 2; overflow-y: auto; " \
           "contain: size; }" in wide
    open_fn = text.split("async function openAlert(id) {", 1)[1].split("\n}\n", 1)[0]
    assert '$("alertsCard").hidden = true;' in open_fn
    assert "closeAlert()" in open_fn
    close_fn = re.search(r"function closeAlert\(\) \{[^}]*\}", text).group(0)
    assert '$("alertsCard").hidden = false;' in close_fn
    assert '$("alertPage").hidden = true;' in close_fn


def test_demo_hindi_covers_badges_choices_placeholders_and_district_risk(settings):
    """Browser check 14 Dec 2026: in Hindi the level badges (MODERATE), the 'When?' choices,
    the input hints and the District risk card stayed English."""
    text = page(settings, "/demo").text
    hi = text.split("\n  hi: {", 1)[1]
    assert 'sev: { critical: "अति गंभीर", high: "गंभीर", moderate: "मध्यम", low: "कम" }' in hi
    assert 'timingChoices: ["अभी हो रहा है", "होने वाला है", "खत्म हो गया", "पक्का नहीं"]' in hi
    assert 'riskLow: "कोई ज्ञात चेतावनी नहीं। इसका मतलब यह नहीं कि इलाका सुरक्षित है।"' in hi
    assert '"ph-text": "जैसे: जोशीमठ के पास भूस्खलन, सड़क बंद"' in hi
    set_lang = text.split("function setLang(l) {", 1)[1].split("\n}\n", 1)[0]
    assert "applyChoices(l);" in set_lang
    assert text.count("sevName(sev)") == 2                       # list item + alert page
    risk = text.split("async function loadRisk() {", 1)[1].split("\n}\n", 1)[0]
    assert "names.map(districtName)" in risk and "t.riskLow" in risk   # grouped (fix J)


def test_favicon_is_served_not_404(settings):
    """Browser check 14 Dec 2026: every page logged a 404 for /favicon.ico."""
    res = page(settings, "/favicon.ico")
    assert res.status_code == 200 and res.headers["content-type"].startswith("image/svg+xml")
    assert res.text.startswith("<svg") and "<script" not in res.text
    with TestClient(create_app(settings)) as client:
        assert "/favicon.ico" not in client.get("/openapi.json").json()["paths"]


def test_demo_hindi_tap_hint_login_and_place_kinds(settings):
    """Bug E (browser check 14 Dec 2026), page part: 'or tap the map', the Behind-the-scenes
    login (Username / Password / Log in) and the place-search kinds + district names stayed
    English in Hindi mode."""
    text = page(settings, "/demo").text
    assert '<span class="muted" id="where"><span id="t-orTap">or tap the map</span></span>' in text
    assert '<button type="submit"><span id="t-login">Log in</span></button>' in text
    hi = text.split("\n  hi: {", 1)[1]
    for snippet in ('"t-orTap": "या नक्शे पर टैप करें"', '"t-login": "लॉग इन"',
                    '"ph-username": "यूज़रनेम"', '"ph-password": "पासवर्ड"',
                    'kinds: { city: "शहर", town: "कस्बा", village: "गाँव", hamlet: "बस्ती", '
                    'locality: "इलाका", suburb: "मोहल्ला", clinic: "क्लिनिक", '
                    'hospital: "अस्पताल", pharmacy: "दवा की दुकान", police: "पुलिस", '
                    'fire_station: "दमकल केंद्र", shelter: "आश्रय",',
                    # landmarks in place search (16 Dec 2026)
                    'temple: "मंदिर"', 'railway_station: "रेलवे स्टेशन"', 'lake: "झील"'):
        assert snippet in hi, snippet
    choices = text.split("function applyChoices(l) {", 1)[1].split("\n}\n", 1)[0]
    assert '"username", "password"' in choices
    assert "function kindName(k)" in text
    place = text.split("function placeName(r) {", 1)[1].split("\n}\n", 1)[0]
    assert "districtName(r.district)" in place
    search = text.split("function placeSearch(", 1)[1].split("\n}\n", 1)[0]
    assert "kindName(r.kind)" in search and "districtName(r.district)" in search


@pytest.mark.parametrize("path, title", [
    ("/demo", "TraQint Demo"), ("/moderator", "TraQint Moderator"),
    ("/flow", "TraQint Full Flow Check"), ("/monitor", "TraQint System Status")])
def test_one_product_name_on_every_page(settings, path, title):
    """Fix F (Omar 14 Dec 2026: 'TraQint'): titles and headers used Travex / CheqWorld mixed."""
    text = page(settings, path).text
    assert f"<title>{title}</title>" in text
    assert "<h1" in text and "TraQint" in text.split("<h1", 1)[1].split("</h1>", 1)[0]
    assert "Travex" not in text.split("<script", 1)[0]


def test_api_reference_title_uses_the_product_name(settings):
    with TestClient(create_app(settings)) as client:
        assert client.get("/openapi.json").json()["info"]["title"] == "TraQint Backend API"


def test_demo_lower_cards_stack_in_two_columns(settings):
    """Fix L (browser check 14 Dec 2026): big empty space under 'Behind the scenes' and 'Plan a
    journey' (grid rows stretched every card to its neighbour). The lower cards now stack in two
    columns on wide screens; on phones the order stays as before."""
    text = page(settings, "/demo").text
    lower = text.split('<div class="lower">', 1)[1]
    col_a = lower.split('<div class="col">', 2)[1]
    col_b = lower.split('<div class="col">', 2)[2]
    assert [i for i in ("feedsCard", "behindCard", "forecast") if f'id="{i}"' in col_a.split(
        '<div class="col">')[0]] == ["feedsCard", "behindCard", "forecast"]
    assert 'id="journey"' in col_b and 'id="riskCard"' in col_b
    css = text.split("</style>", 1)[0]
    assert ".lower { grid-column: 1 / -1; display: grid;" in css
    assert ".lower .col { display: contents; }" in css                 # phone: one list
    for n, card in enumerate(("feedsCard", "journey", "behindCard", "riskCard", "forecast"), 1):
        assert f"#{card} {{ order: {n}; }}" in css


def test_severity_uses_three_colours_only(settings):
    """Omar 15 Dec 2026: severity in 3 colours - Red (Critical and High), Orange (Moderate),
    Green (Low). The level words stay; only the colours fold."""
    import re
    demo = page(settings, "/demo").text
    sev = dict(re.findall(r'(critical|high|moderate|low): "(#[0-9A-Fa-f]{6})"',
                          demo[demo.index("const SEV_COLOR"):demo.index("\n", demo.index(
                              "const SEV_COLOR"))]))
    # 16 Dec 2026 (dark page): one bright set for the map and the summary strip
    assert sev["critical"] == sev["high"] == "#FF5A5F"
    assert sev["moderate"] == "#F29A4A" and sev["low"] == "#46D392"
    assert "--sev-red: #FF5A5F; --sev-orange: #F29A4A; --sev-green: #46D392;" in demo
    band = demo[demo.index("const BAND_COLOR"):demo.index("\n", demo.index("const BAND_COLOR"))]
    assert "yellow" not in band and "#C9A400" not in band
    # review I3: API squares and the map key samples use the same 3 colours
    assert ".sq.sev-critical, .sq.sev-high { border-color: var(--sev-red); }" in demo
    assert ".sq.sev-moderate { border-color: var(--sev-orange); }" in demo
    assert ".sq.sev-low { border-color: var(--sev-green); }" in demo
    assert "#D2691E" not in demo and "#B8860B" not in demo
    for text in (demo, page(settings, "/moderator").text):
        assert ".sev.critical, .sev.high { color: var(--sev-red); }" in text
        assert ".sev.moderate { color: var(--sev-orange); }" in text
        assert ".sev.low { color: var(--sev-green); }" in text


def test_demo_map_draws_affected_areas_and_district_risk(settings):
    """Omar 15 Dec 2026: the affected area of an alert (district or circle) is visible, under
    the pins, and districts can be coloured by their risk level (switch, off by default)."""
    demo = page(settings, "/demo").text
    assert "a.affected_area" in demo and 'area.type === "districts"' in demo
    assert 'area.type === "circle"' in demo
    # Omar 16 Dec 2026: the "Colour districts by risk" switch looked like a glitch: removed
    assert "riskFill" not in demo and "drawRiskFill" not in demo


def test_moderator_page_has_a_search_box(settings):
    """Omar 15 Dec 2026: cards were hard to find; one search box filters the open tab."""
    text = page(settings, "/moderator").text
    assert '<input id="search" type="search"' in text and "matchesSearch(it, searchText)" in text


def test_demo_map_is_full_width_dark_with_a_summary(settings):
    """Omar 16 Dec 2026: the map across the whole page (taller), a dark map and page, and a
    summary strip of the alerts by colour."""
    demo = page(settings, "/demo").text
    assert 'id="mapCard"' in demo and "#mapCard { grid-column: 1 / -1; }" in demo
    assert "height: min(72vh, 760px)" in demo
    assert ".leaflet-tile-pane { filter: invert(1) hue-rotate(180deg)" in demo
    assert 'id="stats"' in demo and "function drawStats(" in demo
    assert "--bg: #0B0F14" in demo                       # dark page by default


def test_demo_summary_is_quiet_for_screen_readers_and_shows_when_offline(settings):
    """Review 16 Dec 2026: the strip is redrawn every 5 s - not read out each time; the Live dot
    goes grey when the backend cannot be reached; the title stays visible in high contrast."""
    demo = page(settings, "/demo").text
    assert 'id="stats" aria-live' not in demo
    assert '$("t-live").classList.toggle("off", true)' in demo and ".live.off" in demo
    assert "@media (forced-colors: active)" in demo and "#5B6573" not in demo


def test_demo_shows_the_walking_part_of_a_trek(settings):
    """Treks (16 Dec 2026): the walking card (time, km, text, hazards near the path) and a dotted
    green line on the map; walk cards are not route cards (highlight() counts .route)."""
    text = page(settings, "/demo").text
    plan = text.split("async function planJourney() {", 1)[1].split("\n}\n", 1)[0]
    assert "for (const w of body.walks || [])" in plan and "w.hazards_on_walk" in plan
    assert 'class: "walkcard"' in plan and 'routeStyle("walk")' in plan
    assert 'walkEnd: "सड़क से आगे पैदल"' in text


def test_demo_journey_has_travel_modes_markers_and_thin_lines(settings):
    """Omar 16 Dec 2026: car / bike / walk, a fast route and one keeping the alerts in mind,
    thinner lines with a point at the start and the end."""
    text = page(settings, "/demo").text
    for mode, en, hi in (("car", "Car", "कार"), ("bike", "Bike", "बाइक"), ("walk", "Walk", "पैदल")):
        assert f'data-mode="{mode}"' in text
        assert f'"t-mode-{mode}": "' in text and en in text and hi in text
    plan = text.split("async function planJourney() {", 1)[1].split("\n}\n", 1)[0]
    assert "mode: journeyMode" in plan                       # sent to /v1/journeys
    assert "drawEnds()" in plan and "casing" in plan         # A / B points, dark edge
    assert ".pin-a" in text and ".pin-b" in text
    assert "hazardChip(r.hazards_count, lang)" in plan
    assert "Suggests a way around" not in text               # old help text gone


def test_demo_journey_replans_cleanly(settings):
    """Review 16 Dec 2026: a failed re-plan cleared nothing (old lines stayed); a quick mode
    switch could show an older answer last; route cards need a button role."""
    text = page(settings, "/demo").text
    plan = text.split("async function planJourney() {", 1)[1].split("\n}\n", 1)[0]
    assert "const mine = ++journeyAsked" in plan and "if (mine !== journeyAsked) return;" in plan
    assert "clearJourney()" in plan
    assert 'role: "button"' in plan
