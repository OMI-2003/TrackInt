"""Moderator page keeps itself up to date (bug audit 30 Nov 2026, must-fix 1; option A approved
by Omar). The page's own JavaScript functions run in macOS JavaScriptCore (`jsc`, built into
every Mac) on a tiny stand-in for the browser's document. Where jsc is missing (e.g. Linux or
WSL) these tests are skipped; the other page tests still run there."""

import re
import subprocess
from pathlib import Path

import pytest

PAGE = Path(__file__).resolve().parents[1] / "src" / "cheqworld" / "web" / "moderator.html"
JSC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc")

pytestmark = pytest.mark.skipif(not JSC.exists(), reason="needs macOS JavaScriptCore (jsc)")


def page_code(*names: str) -> str:
    """Top-level functions / constants of the page script, exactly as written in the page."""
    src = PAGE.read_text(encoding="utf-8")
    parts = []
    for name in names:
        m = (re.search(rf"^(?:async )?function {name}\(.*?^}}$", src, re.M | re.S)
             or re.search(rf"^const {name} = .*?;$", src, re.M | re.S))
        assert m, f"{name} not found in moderator.html"
        parts.append(m.group(0))
    return "\n".join(parts)


# A minimal stand-in for the browser: elements with children, attributes, click handlers,
# closest() and remove(); `render` counts redraws.
FAKE_BROWSER = """
class Node {}
class FakeEl extends Node {
  constructor(tag) { super(); this.tag = tag; this.kids = []; this.attrs = {}; this.on = {};
                     this.parent = null; this.removed = false; this.text = ""; }
  append(...kids) { for (const k of kids) { k.parent = this; this.kids.push(k); } }
  replaceChildren(...kids) { this.kids = []; this.append(...kids); }
  setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener(type, fn) { this.on[type] = fn; }
  closest(tag) { let n = this; while (n && n.tag !== tag) n = n.parent; return n; }
  remove() { this.removed = true; }
  get textContent() { return this.text + this.kids.map((k) => k.textContent).join(""); }
  set textContent(v) { this.text = String(v); this.kids = []; }
  find(test) {
    if (test(this)) return this;
    for (const k of this.kids) { const f = k.find(test); if (f) return f; }
    return null;
  }
  querySelector(tag) { return this.kids.map((k) => k.find((n) => n.tag === tag)).find(Boolean)
                              || null; }
  contains(node) { while (node) { if (node === this) return true; node = node.parent; }
                   return false; }
}
const document = {
  activeElement: null,
  createElement: (tag) => new FakeEl(tag),
  createTextNode: (s) => { const n = new FakeEl("#text"); n.text = s; return n; },
};
let rendered = 0, sent = [];
function render() { rendered += 1; }
function toast() {}
function act(path, json) { sent.push(path); }
function decide(t, body) { sent.push(body.decision); }
function api() {
  return Promise.resolve({ kinds: [{ id: "news", label: "News" }], hours: [6, 12] });
}
function eventOf() {
  return Promise.resolve({ event: { timing: { classification: "LIVE" }, categories: [] } });
}
const list = new FakeEl("div");
const elements = { list };
const $ = (id) => elements[id];
function check(ok, what) { if (!ok) throw new Error("FAILED: " + what); }
"""


def run_js(code: str, tmp_path: Path) -> str:
    script = tmp_path / "page_test.js"
    script.write_text(code, encoding="utf-8")
    out = subprocess.run([str(JSC), str(script)], capture_output=True, text=True, timeout=30)
    return out.stdout + out.stderr


def test_a_focused_button_does_not_freeze_the_list(tmp_path):
    """The bug: after a click, the button kept focus and the list never redrew again."""
    js = FAKE_BROWSER + page_code("formOpen") + """
const button = new FakeEl("button"); list.append(button);
document.activeElement = button;
check(formOpen() === false, "a focused button must not pause the list");
list.append(new FakeEl("form"));
check(formOpen() === true, "an open form still pauses the list");
print("PASS");
"""
    out = run_js(js, tmp_path)
    assert "PASS" in out, out


@pytest.mark.parametrize("builder", [
    'confirmForm({ id: "g1", severity: "high" })',
    'rejectGroupForm({ id: "g1" })',
    'updateForm("inc1")',
    'rejectTaskForm({ id: "t1" })',
    'confirmTaskForm({ id: "t1", event_id: "e1" })',
])
def test_every_form_has_a_cancel_that_closes_it_and_redraws(tmp_path, builder):
    js = FAKE_BROWSER + page_code(
        "el", "BASIS", "REJECT", "LEVELS", "cancelButton", "cancelForm", "confirmForm",
        "rejectGroupForm", "updateForm", "rejectTaskForm", "confirmTaskForm") + f"""
const slot = new FakeEl("div"); list.append(slot);
const form = {builder};
slot.append(form);
const cancel = form.find((n) => n.tag === "button" && n.textContent === "Cancel");
check(cancel !== null, "the form has a Cancel button");
check(cancel.attrs.type === "button", "Cancel never submits the form");
cancel.on.click({{ target: cancel, preventDefault() {{}} }});
check(form.removed, "Cancel closes the form");
check(rendered === 1, "Cancel draws the list again with the newest items");
check(sent.length === 0, "Cancel sends nothing");
print("PASS");
"""
    out = run_js(js, tmp_path)
    assert "PASS" in out, out


def test_close_old_items_form_has_a_cancel(tmp_path):
    js = FAKE_BROWSER + page_code("el", "cancelButton", "cancelForm", "bulkCloseForm") + """
let bulkOptions = null;
const slot = new FakeEl("div"); list.append(slot);
const form = bulkCloseForm(); slot.append(form);
Promise.resolve().then(() => Promise.resolve()).then(() => {
  const cancel = form.find((n) => n.tag === "button" && n.textContent === "Cancel");
  check(cancel !== null, "the close-old-items form has a Cancel button");
  cancel.on.click({ target: cancel, preventDefault() {} });
  check(form.removed && rendered === 1, "Cancel closes it and redraws");
  print("PASS");
}).catch((e) => print(String(e)));
"""
    out = run_js(js, tmp_path)
    assert "PASS" in out, out
