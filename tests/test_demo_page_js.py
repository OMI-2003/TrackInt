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
