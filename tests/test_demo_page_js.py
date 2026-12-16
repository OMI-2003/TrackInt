"""The demo page remembers its reporter in the browser (Omar, 1 Dec 2026, option A).

Before, `/demo` kept the random reporter ID in memory only, so every reload or new day was a
new reporter with 0 points. Now the same browser (same link) stays the same reporter. The
page's own functions run in macOS JavaScriptCore (`jsc`) or Node.js with a fake localStorage."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

PAGE = Path(__file__).resolve().parents[1] / "src" / "cheqworld" / "web" / "demo.html"
JSC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc")
RUNNER = str(JSC) if JSC.exists() else shutil.which("node")

pytestmark = pytest.mark.skipif(RUNNER is None,
                                reason="needs macOS JavaScriptCore (jsc) or Node.js")


def page_code(*names: str) -> str:
    src = PAGE.read_text(encoding="utf-8")
    parts = []
    for name in names:
        m = (re.search(rf"^function {name}\(.*?^}}$", src, re.M | re.S)
             or re.search(rf"^function {name}\(.*?\}}$", src, re.M)
             or re.search(rf"^(?:const|let) {name} = .*?;$", src, re.M | re.S))
        assert m, f"{name} not found in demo.html"
        parts.append(m.group(0))
    return "\n".join(parts)


# A fake browser storage that counts writes and can be made to fail; a stand-in ID maker.
STUBS = """
const say = typeof print === "function" ? print : (s) => console.log(s);
function check(ok, what) { if (!ok) throw new Error("FAILED: " + what); }
let store = {}, writes = 0, blockGet = false, blockSet = false, made = 0;
const localStorage = {
  getItem(k) { if (blockGet) throw new Error("SecurityError");
               return k in store ? store[k] : null; },
  setItem(k, v) { if (blockSet) throw new Error("QuotaExceededError");
                  writes += 1; store[k] = String(v); },
};
function newReporterId() { made += 1; return "id" + String(made).padStart(30, "0"); }
"""


def run(body: str, tmp_path: Path) -> None:
    code = STUBS + page_code("REPORTER_KEY", "validReporterId", "loadReporterId",
                             "startNewReporter") + "\n" + body + '\nsay("OK");\n'
    script = tmp_path / "demo_test.js"
    script.write_text(code, encoding="utf-8")
    out = subprocess.run([RUNNER, str(script)], capture_output=True, text=True, timeout=30)
    assert out.stdout.strip().endswith("OK"), out.stdout + out.stderr


def test_first_visit_makes_and_saves_an_id(tmp_path):
    run("""
check(REPORTER_KEY === "travex-demo-reporter-id", "storage key");
const id = loadReporterId();
check(validReporterId(id), "a valid id");
check(store["travex-demo-reporter-id"] === id, "the id is saved");
""", tmp_path)


def test_next_visit_gets_the_same_reporter(tmp_path):
    run("""
const first = loadReporterId();
const second = loadReporterId();
check(first === second, "same reporter on the next visit");
check(writes === 1, "saved once, not again");
""", tmp_path)


def test_a_broken_saved_value_is_replaced(tmp_path):
    run("""
for (const bad of ["null", "short", "a b c d e f g h i j", "x".repeat(129), ""]) {
  store = { "travex-demo-reporter-id": bad };
  const id = loadReporterId();
  check(id !== bad && validReporterId(id), "replaced: " + bad);
  check(store["travex-demo-reporter-id"] === id, "new id saved for: " + bad);
}
check(validReporterId("x".repeat(128)) && validReporterId("A-b_0123456789ab"), "backend rule");
""", tmp_path)


def test_blocked_storage_still_gives_an_id(tmp_path):
    run("""
blockGet = true; blockSet = true;
const id = loadReporterId();
check(validReporterId(id), "still a valid id in a private window");
""", tmp_path)


def test_new_reporter_replaces_the_saved_one(tmp_path):
    run("""
const old = loadReporterId();
const fresh = startNewReporter();
check(fresh !== old && validReporterId(fresh), "a different reporter");
check(store["travex-demo-reporter-id"] === fresh, "the new one is remembered");
check(loadReporterId() === fresh, "next visit = the new reporter");
blockSet = true;
const third = startNewReporter();
check(validReporterId(third) && third !== fresh, "works even when saving fails");
""", tmp_path)


# ------------------------------------------- Uttarakhand on the map (Omar 1 Dec 2026)
def run_mask(body: str, tmp_path: Path) -> None:
    code = STUBS + page_code("maskRings") + "\n" + body + '\nsay("OK");\n'
    script = tmp_path / "mask_test.js"
    script.write_text(code, encoding="utf-8")
    out = subprocess.run([RUNNER, str(script)], capture_output=True, text=True, timeout=30)
    assert out.stdout.strip().endswith("OK"), out.stdout + out.stderr


def test_mask_has_a_hole_for_every_part_of_the_state(tmp_path):
    run_mask("""
const one = maskRings({ type: "Polygon", coordinates: [[[78, 29], [80, 29], [80, 31], [78, 29]]] });
check(one.length === 1 && one[0][1][0] === 29 && one[0][1][1] === 80, "lat, lon order");
const two = maskRings({ type: "MultiPolygon", coordinates: [
  [[[78, 29], [79, 29], [79, 30], [78, 29]]], [[[80, 30], [81, 30], [81, 31], [80, 30]]]] });
check(two.length === 2 && two[1][0][0] === 30 && two[1][0][1] === 80, "every part is a hole");
""", tmp_path)


def test_no_state_draws_nothing(tmp_path):
    run_mask("""
check(maskRings(null).length === 0, "no state");
check(maskRings({ type: "Point", coordinates: [79, 30] }).length === 0, "not an area");
""", tmp_path)


# ----------------------------------------------- journey planner panel (Omar, 2 Dec 2026)

def run_journey(body: str, tmp_path: Path) -> None:
    code = (STUBS + page_code("JUI", "fmtDuration", "journeySummary", "hazardLine",
                              "routeStyle", "routeKey", "hazardChip") + "\n" + body
            + '\nsay("OK");\n')
    script = tmp_path / "journey_test.js"
    script.write_text(code, encoding="utf-8")
    out = subprocess.run([RUNNER, str(script)], capture_output=True, text=True, timeout=30)
    assert out.stdout.strip().endswith("OK"), out.stdout + out.stderr


def test_journey_summary_shows_a_time_range_and_km(tmp_path):
    run_journey("""
const r = { name: "Suggested: around known hazards", distance_m: 318400,
            time_estimate: { min_s: 33000, max_s: 45600 } };
const en = journeySummary(r, "en");
check(en.title === "Suggested: around known hazards", "title " + en.title);
check(en.time === "9 h 10 min – 12 h 40 min", "time " + en.time);
check(en.distance === "318 km", "km " + en.distance);
const hi = journeySummary(r, "hi");
check(hi.time === "9 घं 10 मि – 12 घं 40 मि", "hi time " + hi.time);
check(journeySummary({ name: "x", distance_m: 2500, time_estimate: { min_s: 600, max_s: 720 } },
                     "en").time === "10 min – 12 min", "short");
check(journeySummary({ name: "x", distance_m: 2500, time_estimate: { min_s: 600, max_s: 720 } },
                     "en").distance === "2.5 km", "short km");
""", tmp_path)


def test_hazard_lines_carry_their_label_and_never_say_safe(tmp_path):
    run_journey("""
const base = { title: "Landslide near Tapovan", distance_from_start_m: 41000 };
const lines = [
  hazardLine({ ...base, kind: "moderated_incident" }, "en"),
  hazardLine({ ...base, kind: "unverified_report" }, "en"),
  hazardLine({ ...base, kind: "api_suggestion", source_kind: "official_warning" }, "en"),
  hazardLine({ ...base, kind: "api_suggestion", source_kind: "satellite_fire" }, "en"),
  hazardLine({ ...base, kind: "api_suggestion", source_kind: "earthquake" }, "en"),
  hazardLine({ ...base, kind: "api_suggestion", source_kind: "news" }, "en"),
];
check(lines[0] === "Landslide near Tapovan · CONFIRMED · 41 km from start", lines[0]);
check(lines[1].includes("UNVERIFIED"), lines[1]);
check(lines[2].includes("official warning"), lines[2]);
check(lines[3].includes("satellite"), lines[3]);
check(lines[4].includes("earthquake"), lines[4]);
check(lines[5].includes("news"), lines[5]);
for (const l of lines) check(!/safe/i.test(l), "says safe: " + l);
check(hazardLine({ title: "T", kind: "unverified_report", distance_from_start_m: null }, "hi")
      === "T · असत्यापित", "hi no distance");
""", tmp_path)


def test_hazard_line_says_unverified_once(tmp_path):
    """Bug C (browser check 14 Dec 2026): 'UNVERIFIED: Heavy rain reported near Rishikesh ·
    UNVERIFIED · 0 km from start'. A title that already carries its label gets no second one."""
    run_journey("""
const en = hazardLine({ title: "UNVERIFIED: Heavy rain reported near Rishikesh",
                        kind: "unverified_report", distance_from_start_m: 0 }, "en");
check(en === "UNVERIFIED: Heavy rain reported near Rishikesh · 0 km from start", en);
const hi = hazardLine({ title: "असत्यापित: ऋषिकेश के पास भारी बारिश की सूचना",
                        kind: "unverified_report", distance_from_start_m: null }, "hi");
check(hi === "असत्यापित: ऋषिकेश के पास भारी बारिश की सूचना", hi);
""", tmp_path)


def test_route_styles_tell_the_routes_apart(tmp_path):
    """Omar 16 Dec 2026: "it looks like a blue line, make it thinner". Two solid thin lines in
    different colours; the walking part is dotted."""
    run_journey("""
const f = routeStyle("fastest"), h = routeStyle("fewer_hazards"), w = routeStyle("walk");
check(f.weight <= 6 && h.weight <= 6, "thin");
check(!f.dashArray && !h.dashArray && w.dashArray, "walk dotted only");
check(f.color !== h.color && h.color !== w.color, "colours");
check(routeKey({ kind: "fastest", fewest_hazards: true }) === "fewer_hazards", "one route");
check(routeKey({ kind: "fastest", fewest_hazards: false }) === "fastest", "fastest");
check(routeKey({ kind: "fewer_hazards", fewest_hazards: true }) === "fewer_hazards", "fewer");
""", tmp_path)


def test_hazard_chip_counts_and_never_says_safe(tmp_path):
    run_journey("""
check(hazardChip(0, "en") === "No known hazards", hazardChip(0, "en"));
check(hazardChip(1, "en") === "1 known hazard", hazardChip(1, "en"));
check(hazardChip(3, "en") === "3 known hazards", hazardChip(3, "en"));
check(hazardChip(0, "hi") === "कोई ज्ञात ख़तरा नहीं", hazardChip(0, "hi"));
check(hazardChip(2, "hi") === "2 ज्ञात ख़तरे", hazardChip(2, "hi"));
for (const n of [0, 1, 4]) check(!/safe/i.test(hazardChip(n, "en")), "safe");
""", tmp_path)


def test_times_read_as_day_month_time_ist(tmp_path):
    """Fix I (browser check 14 Dec 2026): times showed as '14/12/2026, 12:36:16' (no zone,
    seconds). Now '14 Dec, 12:36 IST' (Hindi month names in Hindi), whatever the computer's zone."""
    code = (STUBS + page_code("MONTHS", "fmtTime") + """
const en = fmtTime("2026-12-14T07:06:16Z", "en");
check(en === "14 Dec, 12:36 IST", en);
check(fmtTime("2026-12-14T07:06:16Z", "hi") === "14 दिसंबर, 12:36 IST", "hi");
check(fmtTime("2026-12-31T20:00:00Z", "en") === "1 Jan, 01:30 IST", "next day in IST");
check(fmtTime(null, "en") === "", "empty");
say("OK");
""")
    script = tmp_path / "t.js"
    script.write_text(code, encoding="utf-8")
    out = subprocess.run([RUNNER, str(script)], capture_output=True, text=True, timeout=30)
    assert out.stdout.strip().endswith("OK"), out.stdout + out.stderr


def test_every_page_uses_the_ist_time_format():
    root = PAGE.parent
    for name in ("demo.html", "flow.html", "moderator.html"):
        text = (root / name).read_text(encoding="utf-8")
        assert "function fmtTime(" in text, name
        assert ".toLocaleString()" not in text, name


def test_district_risk_groups_identical_lines(tmp_path):
    """Fix J (browser check 14 Dec 2026): 13 near-identical District risk lines. Districts with
    the same text become one group (most serious first, bigger groups first); one-off districts
    stay single."""
    code = (STUBS + page_code("groupRisk") + """
const d = [
  { district: "Almora", level: "medium", summary: "Moderate: IMD cold wave" },
  { district: "Chamoli", level: "medium", summary: "Moderate: IMD cold wave" },
  { district: "Haridwar", level: "medium", summary: "Moderate: IMD fog" },
  { district: "Tehri Garhwal", level: "high", summary: "High: Verified incident" },
  { district: "Dehradun", level: "medium", summary: "Moderate: IMD cold wave" },
];
const g = groupRisk(d);
check(g.length === 3, "groups " + g.length);
check(g[0].level === "high" && g[0].names.join() === "Tehri Garhwal", "high first");
check(g[1].names.join() === "Almora,Chamoli,Dehradun", "big group");
check(g[1].text === "Moderate: IMD cold wave", "group text");
check(g[2].names.join() === "Haridwar", "single");
say("OK");
""")
    script = tmp_path / "t.js"
    script.write_text(code, encoding="utf-8")
    out = subprocess.run([RUNNER, str(script)], capture_output=True, text=True, timeout=30)
    assert out.stdout.strip().endswith("OK"), out.stdout + out.stderr


def test_district_risk_card_uses_groups_and_one_row_layout():
    text = PAGE.read_text(encoding="utf-8")
    risk = text.split("async function loadRisk() {", 1)[1].split("\n}\n", 1)[0]
    assert "groupRisk(d.districts)" in risk and '"details"' in risk and '"summary"' in risk
    hi = text.split("\n  hi: {", 1)[1]
    assert 'riskDistricts: "{n} ज़िले"' in hi


def test_map_legend_rows_in_both_languages(tmp_path):
    """Fix K (browser check 14 Dec 2026): the map had no legend."""
    code = (STUBS + page_code("LEGEND", "legendRows") + """
for (const l of ["en", "hi"]) {
  const rows = legendRows(l);
  const shapes = rows.map((r) => r[0]).join();
  check(shapes === "lg-dot,lg-dot pale,lg-ring,lg-sq,lg-dia,lg-blue", l + " shapes");
  check(rows.every((r) => r[1].length > 3), l + " texts");
}
check(legendRows("hi")[0][1] === "पुष्टि हुई (मॉडरेटर ने जाँची)", legendRows("hi")[0][1]);
say("OK");
""")
    script = tmp_path / "t.js"
    script.write_text(code, encoding="utf-8")
    out = subprocess.run([RUNNER, str(script)], capture_output=True, text=True, timeout=30)
    assert out.stdout.strip().endswith("OK"), out.stdout + out.stderr


def test_map_legend_is_added_and_folds_on_phones():
    text = PAGE.read_text(encoding="utf-8")
    assert "addLegend();" in text.split("function initMap() {", 1)[1].split("\n}\n", 1)[0]
    legend = text.split("function addLegend() {", 1)[1].split("\n}\n", 1)[0]
    assert 'position: "bottomleft"' in legend
    # starts folded on every screen (re-check 14 Dec 2026: open, it hid the pins near Dehradun)
    assert ".open = true" not in legend and "innerWidth" not in legend
    assert "L.DomEvent.disableClickPropagation" in legend      # a tap on it never sets a place
