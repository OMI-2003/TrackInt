"""Moderator page keeps itself up to date (bug audit 30 Nov 2026, must-fix 1; option A approved
by Omar) and stays calm while doing it (review fixes 30 Nov 2026): it draws the list again only
when something on it changed (or once a minute for the waiting times), stops a click that lands
just after the list changed by itself, runs one regular refresh at a time and never shows an
older answer over a newer one.

The page's own JavaScript functions run in macOS JavaScriptCore (`jsc`, built into every Mac)
or, elsewhere, in Node.js, on a tiny stand-in for the browser's document. Without either (e.g.
Linux or WSL without Node.js) these tests are skipped; the other page tests still run there."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

PAGE = Path(__file__).resolve().parents[1] / "src" / "cheqworld" / "web" / "moderator.html"
JSC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc")
RUNNER = str(JSC) if JSC.exists() else shutil.which("node")

pytestmark = pytest.mark.skipif(RUNNER is None,
                                reason="needs macOS JavaScriptCore (jsc) or Node.js")


def page_code(*names: str) -> str:
    """Top-level functions, constants and variables of the page script, exactly as written."""
    src = PAGE.read_text(encoding="utf-8")
    parts = []
    for name in names:
        m = (re.search(rf"^(?:async )?function {name}\(.*?^}}$", src, re.M | re.S)
             or re.search(rf"^(?:const|let) {name} = .*?;$", src, re.M | re.S))
        assert m, f"{name} not found in moderator.html"
        parts.append(m.group(0))
    return "\n".join(parts)


# A minimal stand-in for the browser: elements with children, attributes, click handlers,
# closest() and remove(). `say` prints in jsc and in Node.js.
FAKE_DOM = """
const say = typeof print === "function" ? print : (s) => console.log(s);
class Node {}
class FakeEl extends Node {
  constructor(tag) { super(); this.tag = tag; this.kids = []; this.attrs = {}; this.on = {};
                     this.parent = null; this.removed = false; this.text = ""; }
  append(...kids) { for (const k of kids) { k.parent = this; this.kids.push(k); } }
  prepend(...kids) { for (const k of kids) k.parent = this; this.kids.unshift(...kids); }
  replaceChildren(...kids) { for (const k of this.kids) k.parent = null; this.kids = [];
                             this.append(...kids); }
  setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener(type, fn) { this.on[type] = fn; }
  closest(tag) { let n = this; while (n && n.tag !== tag) n = n.parent; return n; }
  remove() { this.removed = true;
             if (this.parent) this.parent.kids = this.parent.kids.filter((k) => k !== this);
             this.parent = null; }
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
  activeElement: null, hidden: false,
  createElement: (tag) => new FakeEl(tag),
  createTextNode: (s) => { const n = new FakeEl("#text"); n.text = s; return n; },
};
const list = new FakeEl("div");
const elements = { list };
const $ = (id) => elements[id] || (elements[id] = new FakeEl("span"));
const toasts = [];
function toast(text) { toasts.push(text); }
function check(ok, what) { if (!ok) throw new Error("FAILED: " + what); }
"""

# For the forms: `render` counts redraws, actions are only recorded.
FORMS = FAKE_DOM + """
let rendered = 0, sent = [], optionsFail = false;
function render() { rendered += 1; }
function act(path, json) { sent.push(path); }
function decide(t, body) { sent.push(body.decision); }
function api() {
  return optionsFail ? Promise.reject(new Error("500"))
                     : Promise.resolve({ kinds: [{ id: "news", label: "News" }], hours: [6, 12] });
}
function eventOf() {
  return Promise.resolve({ event: { timing: { classification: "LIVE" }, categories: [] } });
}
"""

# The category picker inside the confirm forms (1 Dec 2026); without a loaded list it keeps the
# suggested categories.
PICKER_NAMES = ("CAT_LEVELS", "catInfo", "catName", "catTopic", "topicName", "itemCategories",
                "modelPickChip", "leadOf", "categoryPicker")

# For refresh(): the page's real refresh() and render() with a fake API and clock; the cards
# are stand-ins and `draws` counts how often the list is drawn.
REFRESH_STUBS = """
let token = "t", me = null, timer = null, draws = 0, calls = 0, gate = null, clock = 1000000;
const performance = { now: () => clock };
function fetch() { return Promise.resolve({}); }
function clearInterval() {}
const drawList = list.replaceChildren.bind(list);
list.replaceChildren = (...kids) => { draws += 1; drawList(...kids); };
function nowCard() { return new FakeEl("article"); }
function groupCard() { return new FakeEl("article"); }
function taskCard() { return new FakeEl("article"); }
function bulkCloseBox() { return new FakeEl("section"); }
function liveCard() { return new FakeEl("article"); }
function suggestionCard() { return new FakeEl("article"); }
function closedCard() { return new FakeEl("article"); }
const U = "/v1/review/unverified";
const F = "/v1/review/tasks?flagged=only&held=exclude&limit=200";
const responses = {};
function group(id, waiting) {
  return { id, status: "active", severity: "high", pushed: false, reports: [],
           created_at: "2026-11-30T10:00:00Z", last_report_at: "2026-11-30T10:00:00Z",
           waiting_minutes: waiting || 0, waiting_level: "ok" };
}
function api(path) {
  calls += 1;
  const snap = JSON.parse(JSON.stringify(responses[path] || []));
  return gate ? gate.then(() => snap) : Promise.resolve(snap);
}
"""


def refresh_harness() -> str:
    return FAKE_DOM + REFRESH_STUBS + page_code(
        "el", "LEVELS", "HELP", "CLOSED_PATH", "NOW_PATH", "NOW_EVERY_MS", "nowAt", "LABEL_MS",
        "CLICK_GUARD_MS", "POLL_STUCK_MS",
        "tab", "data", "mapList", "mapLabel", "view", "EMPTY", "mapCard", "unverifiedList",
        "isVerified", "verifiedList",
        "drawn", "changedAt", "refreshSeq", "polling", "pollStarted", "formOpen", "shownKey",
        "render", "refresh", "guardClick", "logout",
        # categories (1 Dec 2026): render draws the topic filter (no list loaded here = hidden)
        "CAT_LEVELS", "catInfo", "topicFilter", "catTopic", "itemCategories", "itemTopics",
        "matchesTopic", "topicCounts", "topicOptions", "renderTopics",
        # search (15 Dec 2026)
        "textCache", "itemText", "REASON_WORDS", "matchesSearch", "searchText")


def run_js(code: str, tmp_path: Path) -> str:
    script = tmp_path / "page_test.js"
    script.write_text(code, encoding="utf-8")
    out = subprocess.run([RUNNER, str(script)], capture_output=True, text=True, timeout=30)
    return out.stdout + out.stderr


def test_a_focused_button_does_not_freeze_the_list(tmp_path):
    """The bug: after a click, the button kept focus and the list never redrew again."""
    js = FORMS + page_code("formOpen") + """
const button = new FakeEl("button"); list.append(button);
document.activeElement = button;
check(formOpen() === false, "a focused button must not pause the list");
list.append(new FakeEl("form"));
check(formOpen() === true, "an open form still pauses the list");
say("PASS");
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
    js = FORMS + page_code(
        "el", "BASIS", "REJECT", "LEVELS", "formOpen", "cancelButton", "cancelForm",
        # the category picker inside the confirm forms (1 Dec 2026; no list loaded here)
        *PICKER_NAMES,
        "confirmForm", "rejectGroupForm", "updateForm", "rejectTaskForm",
        "confirmTaskForm") + f"""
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
say("PASS");
"""
    out = run_js(js, tmp_path)
    assert "PASS" in out, out


def test_cancel_keeps_another_open_form(tmp_path):
    """Review 30 Nov: Cancel on one form must not wipe what was typed into another one."""
    js = FORMS + page_code("el", "BASIS", "REJECT", "LEVELS", "formOpen", "cancelButton",
                           *PICKER_NAMES,
                           "cancelForm", "confirmForm", "rejectGroupForm") + """
const a = new FakeEl("div"), b = new FakeEl("div"); list.append(a, b);
const first = confirmForm({ id: "g1", severity: "high" }); a.append(first);
const second = rejectGroupForm({ id: "g2" }); b.append(second);
const cancelOf = (f) => f.find((n) => n.tag === "button" && n.textContent === "Cancel");
cancelOf(first).on.click({ target: cancelOf(first), preventDefault() {} });
check(first.removed && !second.removed, "only that form closes");
check(rendered === 0, "no redraw: the other form keeps what was typed");
check(formOpen(), "the list stays paused for the other form");
const last = cancelOf(second);
last.on.click({ target: last, preventDefault() {} });
check(rendered === 1, "the last Cancel draws the newest list");
say("PASS");
"""
    out = run_js(js, tmp_path)
    assert "PASS" in out, out


def test_close_old_items_form_has_a_cancel(tmp_path):
    js = FORMS + page_code("el", "formOpen", "cancelButton", "cancelForm",
                           "bulkCloseForm") + """
let bulkOptions = null;
const slot = new FakeEl("div"); list.append(slot);
const form = bulkCloseForm(); slot.append(form);
Promise.resolve().then(() => Promise.resolve()).then(() => {
  check(form.find((n) => n.tag === "button" && n.textContent === "Count") !== null,
        "the choices loaded");
  const cancel = form.find((n) => n.tag === "button" && n.textContent === "Cancel");
  check(cancel !== null, "the close-old-items form has a Cancel button");
  cancel.on.click({ target: cancel, preventDefault() {} });
  check(form.removed && rendered === 1, "Cancel closes it and redraws");
  say("PASS");
}).catch((e) => say(String(e)));
"""
    out = run_js(js, tmp_path)
    assert "PASS" in out, out


def test_close_old_items_form_can_be_cancelled_when_its_choices_fail(tmp_path):
    """Review 30 Nov: it stayed at "Loading…" without Cancel, and the list stayed paused."""
    js = FORMS + page_code("el", "formOpen", "cancelButton", "cancelForm",
                           "bulkCloseForm") + """
let bulkOptions = null;
optionsFail = true;
const slot = new FakeEl("div"); list.append(slot);
const form = bulkCloseForm(); slot.append(form);
const cancelOf = () => form.find((n) => n.tag === "button" && n.textContent === "Cancel");
check(cancelOf() !== null, "Cancel is there while the choices load");
Promise.resolve().then(() => Promise.resolve()).then(() => {
  check(form.textContent.includes("Could not load"), "it says the choices could not load");
  const cancel = cancelOf();
  check(cancel !== null, "Cancel is still there");
  cancel.on.click({ target: cancel, preventDefault() {} });
  check(form.removed && rendered === 1, "Cancel closes it and draws the list");
  say("PASS");
}).catch((e) => say(String(e)));
"""
    out = run_js(js, tmp_path)
    assert "PASS" in out, out


def test_a_list_without_changes_is_not_drawn_again(tmp_path):
    """Review 30 Nov (Important): drawing every 5 s dropped keyboard focus, text selection and
    hint tooltips, and moved cards under the pointer."""
    js = refresh_harness() + """
tab = "map";
responses[U] = [group("g1", 3)];
(async () => {
  await refresh();
  check(draws === 1, "the first refresh draws the list");
  responses[U][0].waiting_minutes = 4; clock += 5000; await refresh();
  check(draws === 1, "only the waiting minutes changed: the list is not drawn again");
  responses[U].push(group("g2", 0)); clock += 5000; await refresh();
  check(draws === 2, "a new alert is drawn at once");
  clock += 61000; await refresh();
  check(draws === 3, "once a minute the list is drawn again for the waiting times");
  await refresh(true);
  check(draws === 4, "the Refresh button always draws");
  say("PASS");
})().catch((e) => say(String(e)));
"""
    out = run_js(js, tmp_path)
    assert "PASS" in out, out


def test_a_paused_list_still_counts_new_items(tmp_path):
    js = refresh_harness() + """
tab = "map";
responses[U] = [group("g1")];
(async () => {
  await refresh();
  const before = draws;
  list.append(new FakeEl("form"));                 // the moderator is filling in a form
  responses[U].push(group("g2")); clock += 5000; await refresh();
  check(draws === before, "an open form is never wiped by a regular refresh");
  check($("c-map").textContent === "2", "the tab count still shows the new alert");
  check($("updated").textContent.includes("paused"), "the status line says the list waits");
  await refresh(true);
  check(draws === before + 1, "Refresh draws the newest list at once");
  say("PASS");
})().catch((e) => say(String(e)));
"""
    out = run_js(js, tmp_path)
    assert "PASS" in out, out


def test_a_click_just_after_the_list_changed_is_stopped(tmp_path):
    """Review 30 Nov: a one-tap button (Release, Show text, Acknowledge) must not act on the
    card that just slid under the pointer."""
    js = refresh_harness() + """
tab = "map";
responses[U] = [group("g1")];
(async () => {
  await refresh();                                 // the list changed (first draw)
  const button = new FakeEl("button"), text = new FakeEl("div");
  list.append(button, text);
  let stopped = 0;
  const click = (target) => guardClick({ target, stopPropagation() { stopped += 1; },
                                         preventDefault() {} });
  clock += 300; click(button);
  check(stopped === 1 && toasts.length === 1, "a click 0.3 s after a change is stopped + note");
  click(text);
  check(stopped === 1, "only buttons are guarded");
  clock += 1000; click(button);
  check(stopped === 1, "a click a second later goes through");
  clock += 5000; await refresh(); clock += 100; click(button);
  check(stopped === 1, "a refresh without changes never stops a click");
  say("PASS");
})().catch((e) => say(String(e)));
"""
    out = run_js(js, tmp_path)
    assert "PASS" in out, out


def test_an_older_answer_never_replaces_a_newer_list(tmp_path):
    """Review 30 Nov: polls could overlap; a poll started before a decision could finish after
    it and show the decided card again for a few seconds."""
    js = refresh_harness() + """
tab = "map";
responses[U] = [group("old")];
(async () => {
  let open; gate = new Promise((r) => { open = r; });
  const slow = refresh();                          // a regular refresh, answers still coming
  const asked = calls;
  await refresh();                                 // the next tick
  check(calls === asked, "no second regular refresh while one is running");
  gate = null; responses[U] = [group("new")];
  await refresh(true);                             // e.g. right after a decision
  check(data.alerts[0].id === "new", "the newest answer is shown");
  open(); await slow;                              // the older answer arrives last
  check(data.alerts[0].id === "new", "an older answer never replaces a newer one");
  document.hidden = true; const n = calls; await refresh();
  check(calls > n, "a hidden or covered window keeps refreshing (it may be shared on screen)");
  say("PASS");
})().catch((e) => say(String(e)));
"""
    out = run_js(js, tmp_path)
    assert "PASS" in out, out


def test_refresh_button_asks_before_closing_an_open_form(tmp_path):
    """Review 30 Nov: the Refresh button silently threw away a half-filled form."""
    js = FAKE_DOM + page_code("formOpen", "refreshClicked") + """
let answer = false;
const asked = [], forced = [];
const window = { confirm: (q) => { asked.push(q); return answer; } };
function refresh(force) { forced.push(force); }
refreshClicked();
check(asked.length === 0 && forced[0] === true, "no form open: draws at once, no question");
list.append(new FakeEl("form"));
refreshClicked();
check(asked.length === 1 && forced.length === 1, "a form is open: asks first; No keeps it");
answer = true; refreshClicked();
check(forced.length === 2 && forced[1] === true, "Yes draws the newest list");
say("PASS");
"""
    out = run_js(js, tmp_path)
    assert "PASS" in out, out


def test_coming_back_to_the_tab_refreshes(tmp_path):
    js = FAKE_DOM + page_code("tabShown") + """
let token = "t";
const calls = [];
function refresh(force) { calls.push(force); }
tabShown();
check(calls.length === 1, "shown again while logged in: fetch at once");
document.hidden = true; tabShown();
check(calls.length === 1, "still hidden: nothing");
document.hidden = false; token = null; tabShown();
check(calls.length === 1, "logged out: nothing");
say("PASS");
"""
    out = run_js(js, tmp_path)
    assert "PASS" in out, out


def test_a_hung_refresh_never_freezes_the_list(tmp_path):
    """2nd review 30 Nov (Important): one request that never answers (e.g. the Wi-Fi dropped)
    blocked every later tick: the list froze until Refresh was pressed."""
    js = refresh_harness() + """
tab = "map";
nowAt = Infinity;              // the 30 s To check count fetch is not what this test counts
responses[U] = [group("old")];
(async () => {
  gate = new Promise(() => {});                    // this answer never comes
  refresh();
  const asked = calls;
  clock += 5000; await refresh();
  check(calls === asked, "while a refresh is running, the next tick waits");
  gate = null; responses[U] = [group("new")];
  clock += 16000; await refresh();                 // more than 20 s after the stuck one began
  check(calls === 2 * asked && data.alerts[0].id === "new", "after 20 s the next tick fetches");
  clock += 5000; await refresh();
  check(calls === 3 * asked, "and the ticks after it keep working");
  say("PASS");
})().catch((e) => say(String(e)));
"""
    out = run_js(js, tmp_path)
    assert "PASS" in out, out


def test_logging_in_again_is_never_blocked_by_an_old_refresh(tmp_path):
    js = refresh_harness() + """
tab = "map";
responses[U] = [group("g1")];
(async () => {
  await refresh();
  const before = draws;
  gate = new Promise(() => {});
  refresh();                                       // hangs, then the moderator logs out
  logout(false);
  token = "t2"; gate = null;
  await refresh();                                 // the first refresh after logging in again
  check(draws === before + 1, "after logging in again the list is fetched and drawn");
  say("PASS");
})().catch((e) => say(String(e)));
"""
    out = run_js(js, tmp_path)
    assert "PASS" in out, out


def test_flagged_details_that_no_card_shows_do_not_redraw(tmp_path):
    """2nd review 30 Nov: group cards show only the flagged reports' reasons; their waiting
    colour or hints changing must not redraw the Alerts tab (and stop clicks)."""
    js = refresh_harness() + """
tab = "map";
responses[U] = [group("g1")];
responses[F] = [{ id: "t9", event_id: "e9", reasons: ["flag_chain"], waiting_level: "ok",
                  hints: [] }];
(async () => {
  await refresh();
  const before = draws;
  responses[F][0].waiting_level = "amber"; responses[F][0].hints = [{ code: "news" }];
  clock += 5000; await refresh();
  check(draws === before, "a flagged report's waiting colour or hints alone: no redraw");
  responses[F][0].reasons = ["flag_chain", "flag_sensitive"];
  clock += 5000; await refresh();
  check(draws === before + 1, "its Please-check reasons changed: drawn again");
  say("PASS");
})().catch((e) => say(String(e)));
"""
    out = run_js(js, tmp_path)
    assert "PASS" in out, out


# --------------------------------------------- Confirmed tab = live alerts (Omar 1 Dec 2026)
LIVE = FAKE_DOM + """
let sent = [];
function act(path, json, done) { sent.push([path, json]); }
function updateForm(id) { return new FakeEl("form"); }
function cancelButton() { return new FakeEl("button"); }
const item = { incident_id: "inc1", title: "Landslide near Kimoli", place_name: "Kimoli",
               severity: "high", state: "verified", published_at: "2026-12-01T05:00:00Z",
               last_activity_at: "2026-12-01T05:00:00Z", ends_at: "2026-12-02T05:00:00Z",
               group_id: "g1", report_count: 3, is_mock: false };
function submit(form) { form.on.submit({ preventDefault() {}, target: form }); }
function button(card, label) {
  return card.find((n) => n.tag === "button" && n.textContent === label);
}
"""


def live_code() -> str:
    return LIVE + page_code("el", "ago", "endsAround", "liveCard", "overForm", "takeDownForm",
                            # categories on the live card (1 Dec 2026)
                            "CAT_LEVELS", "catInfo", "topicFilter", "catName", "catTopic",
                            "topicName", "itemCategories", "modelPickChip", "pictureChip",
                            "categoryChips", "leadOf", "categoryPicker", "changeCategoryForm")


def test_live_card_shows_end_time_and_three_buttons(tmp_path):
    js = live_code() + """
const card = liveCard(item);
check(card.textContent.includes("Landslide near Kimoli"), "title");
check(card.textContent.includes("Ends by itself around"), "end time");
for (const b of ["Add update", "Mark as over", "Take down"]) check(button(card, b), b);
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


def test_mark_as_over_sends_resolved_with_a_default_reason(tmp_path):
    js = live_code() + """
const form = overForm(item);
submit(form);
check(sent.length === 1 && sent[0][0] === "/v1/incidents/inc1/transition", "path");
check(sent[0][1].to_state === "resolved", "resolved");
check(sent[0][1].reason.trim().length >= 3, "a default reason");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


def test_take_down_needs_a_reason_and_sends_retracted(tmp_path):
    js = live_code() + """
const form = takeDownForm(item);
const input = form.find((n) => n.tag === "input");
check(input.attrs.required !== undefined && input.attrs.minlength === "3", "reason required");
input.value = " ";
submit(form);
check(sent.length === 0 && toasts.length === 1, "an empty reason is not sent");
input.value = "Wrong place, it was another valley";
submit(form);
check(sent.length === 1 && sent[0][1].to_state === "retracted", "retracted");
check(sent[0][1].reason === "Wrong place, it was another valley", "reason sent");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


# ------------------------------------------ categories on the page (Omar 1 Dec 2026)
def _cat_info() -> str:
    import json

    from cheqworld.alerts.categories import category_list
    from cheqworld.config import Settings
    from cheqworld.config_files import load_alert_rules, load_taxonomy
    cfg = Settings().config_dir
    return json.dumps(category_list(load_alert_rules(cfg), load_taxonomy(cfg)),
                      ensure_ascii=False)


CATS = FAKE_DOM + """
let sent = [];
function act(path, json, done) { sent.push([path, json]); }
function cancelButton() { return new FakeEl("button"); }
function eventOf() { return Promise.resolve({ event: { timing: { classification: "LIVE" },
                                                       categories: [] } }); }
class FormData {
  constructor(form) { this.form = form; }
  get(name) {
    const r = this.form.find((n) => n.tag === "input" && n.attrs.name === name && n.checked);
    return r ? r.attrs.value : null;
  }
}
function submit(form) { return form.on.submit({ preventDefault() {}, target: form }); }
function boxOf(node, id) {
  return node.find((n) => n.tag === "input" && n.attrs.type === "checkbox" && n.attrs.value === id);
}
function tick(node, id, on) {
  const b = boxOf(node, id); b.checked = on; b.on.change({ target: b });
}
"""


def cats_code(*extra: str) -> str:
    return (CATS + page_code("el", "LEVELS", "BASIS", "CAT_LEVELS") + "\nlet catInfo = "
            + _cat_info() + ";\nlet topicFilter = \"\";\n"
            + page_code("catName", "catTopic", "topicName", "itemCategories", "itemTopics",
                        "matchesTopic", "topicCounts", "modelPickChip", "pictureChip",
                        "categoryChips", "leadOf", "categoryPicker", *extra))


def test_chips_put_the_leading_category_first(tmp_path):
    js = cats_code() + """
const row = categoryChips({ categories: ["landslide", "road_blockage"], model_pick: null });
const chips = row.kids.filter((k) => k.tag === "span" && (k.className || "").includes("cat"));
check(chips[0].textContent === "Landslide" && chips[0].className.includes("lead"), "lead first");
check(chips[1].textContent === "Road blocked", "then the others: " + chips[1].textContent);
check(row.textContent.includes("Landslide & earthquake"), "the topic");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


def test_topic_filter_matches_any_category_and_counts(tmp_path):
    js = cats_code() + """
const slide = { categories: ["landslide", "road_blockage"] };
const fire = { kind: "task", task: { categories: ["fire"] } };
const vague = { kind: "group", group: { categories: ["other"], topic: "health", hazard: "other" } };
check(matchesTopic(slide, "traffic") && matchesTopic(slide, "land"), "any category");
check(!matchesTopic(slide, "fire") && matchesTopic(slide, ""), "not fire; all");
check(matchesTopic(fire, "fire"), "Now cards wrap a task");
check(matchesTopic(vague, "health"), "the reporter's topic counts too");
const n = topicCounts([slide, fire, vague]);
check(n.land === 1 && n.traffic === 1 && n.fire === 1 && n.health === 1, JSON.stringify(n));
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


def test_picker_pre_ticks_and_refuses_a_fifth(tmp_path):
    js = cats_code() + """
const p = categoryPicker(["road_blockage", "landslide"], null);
check(JSON.stringify(p.value()) === JSON.stringify(["landslide", "road_blockage"]), "pre-ticked");
tick(p.node, "flood", true); tick(p.node, "fire", true);
check(p.value().length === 4, "four allowed");
tick(p.node, "accident", true);
check(p.value().length === 4 && !boxOf(p.node, "accident").checked, "a fifth is refused");
check(toasts.some((t) => t.includes("At most 4")), "and the moderator is told");
tick(p.node, "fire", false);
check(p.value().length === 3, "unticking works");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


def test_picker_says_which_one_leads(tmp_path):
    js = cats_code() + """
const p = categoryPicker(["road_blockage"], null);
check(p.node.textContent.includes("Leads: Road blocked"), "one: " + p.node.textContent);
tick(p.node, "landslide", true);
check(p.node.textContent.includes("Leads: Landslide"), "the most serious leads");
tick(p.node, "landslide", false); tick(p.node, "road_blockage", false);
check(p.value().length === 0 && p.node.textContent.includes("Tick at least one"), "none");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


def test_model_pick_shown_with_percent_and_unticked_when_unsure(tmp_path):
    js = cats_code() + """
const unsure = modelPickChip({ label: "fire", score: 0.6, sure: false, ticked: false });
check(unsure.textContent.includes("AI model: Fire 60%") && unsure.textContent.includes("unsure"),
      unsure.textContent);
const sure = modelPickChip({ label: "landslide", score: 0.95, sure: true, ticked: true });
check(sure.textContent.includes("AI model: Landslide 95%") && !sure.textContent.includes("unsure"),
      sure.textContent);
check(modelPickChip(null) === null, "no opinion: nothing");
const p = categoryPicker(["flood"], { label: "fire", score: 0.6, sure: false, ticked: false });
check(p.node.textContent.includes("AI model: Fire 60%"), "the picker shows it too");
check(!boxOf(p.node, "fire").checked, "an unsure pick is not ticked");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


def test_group_confirm_sends_the_ticked_categories(tmp_path):
    js = cats_code("confirmForm") + """
const g = { id: "g1", severity: "high", categories: ["landslide", "road_blockage"],
            model_pick: null };
const form = confirmForm(g);
form.find((n) => n.tag === "input" && n.attrs.value === "called_officials").checked = true;
tick(form, "road_blockage", false); tick(form, "flood", true);
submit(form);
check(sent.length === 1 && sent[0][0] === "/v1/review/unverified/g1/confirm", "path");
check(JSON.stringify(sent[0][1].categories) === JSON.stringify(["flood", "landslide"]),
      JSON.stringify(sent[0][1].categories));
tick(form, "flood", false); tick(form, "landslide", false);
submit(form);
check(sent.length === 1 && toasts.some((t) => t.includes("at least one")), "none ticked: not sent");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


def test_task_confirm_sends_the_ticked_categories(tmp_path):
    js = cats_code("confirmTaskForm") + """
const t = { id: "t1", event_id: "e1", categories: ["fire"], model_pick: null };
const form = confirmTaskForm(t);
form.find((n) => n.tag === "input" && n.attrs.value === "saw_myself").checked = true;
tick(form, "infrastructure_outage", true);
Promise.resolve(submit(form)).then(() => {
  check(sent.length === 1 && sent[0][0] === "/v1/review/tasks/t1/confirm", "path");
  check(JSON.stringify(sent[0][1].categories) === JSON.stringify(["fire", "infrastructure_outage"]),
        JSON.stringify(sent[0][1].categories));
  say("OK");
});
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


def test_change_category_posts_to_the_right_endpoint(tmp_path):
    js = cats_code("changeCategoryForm") + """
const a = changeCategoryForm("group", "g1", ["flood"], null);
tick(a, "flood", false); tick(a, "heavy_rain", true);
submit(a);
check(sent[0][0] === "/v1/review/unverified/g1/categories", sent[0][0]);
check(JSON.stringify(sent[0][1]) === JSON.stringify({ categories: ["heavy_rain"] }), "body");
const b = changeCategoryForm("live", "inc1", ["landslide"], null);
tick(b, "road_blockage", true);
submit(b);
check(sent[1][0] === "/v1/incidents/inc1/details", sent[1][0]);
check(JSON.stringify(sent[1][1].categories) ===
      JSON.stringify(["landslide", "road_blockage"]), "b");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


# ------------------------------------------- API suggestions tab (Omar 2 Dec 2026)
SUG = """
const sug = { event_id: "e1", task_id: null, source_kind: "news", source: { name: "GDELT" },
              title: "Landslide near Gauchar", summary: null, categories: ["landslide"],
              model_pick: null, severity: "moderate", timing: "UNCLEAR",
              received_at: "2026-12-02T05:00:00Z", ends_at: "2026-12-03T05:00:00Z",
              updated_by_moderator: false, shown: true, why_not: null };
"""


def sug_code(*extra: str) -> str:
    return cats_code("ago", "endsAround", "SOURCE_KIND", "suggestionCard", "confirmSuggestionForm",
                     "takeDownSuggestionForm", "updateSuggestionForm", *extra) + SUG + \
        "\nfunction openEvent() {}\n"


def test_suggestion_card_has_three_actions(tmp_path):
    js = sug_code() + """
const card = suggestionCard(sug);
for (const b of ["Confirm", "Update", "Take down"]) {
  check(card.find((n) => n.tag === "button" && n.textContent === b), b);
}
check(card.textContent.includes("News") && card.textContent.includes("On the map until"), "chips");
check(suggestionCard({ ...sug, shown: false, why_not: "not shown: a news mention without one "
  + "clear Uttarakhand place" }).textContent.includes("Not on the map: a news mention"), "why");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


def test_take_down_needs_a_reason(tmp_path):
    js = sug_code() + """
const form = takeDownSuggestionForm(sug);
const input = form.find((n) => n.tag === "input");
check(input.attrs.required !== undefined && input.attrs.minlength === "3", "required");
input.value = " "; submit(form);
check(sent.length === 0, "an empty reason is not sent");
input.value = "Old story, not current"; submit(form);
check(sent[0][0] === "/v1/review/suggestions/e1/take-down", sent[0][0]);
check(sent[0][1].reason === "Old story, not current", "reason");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


def test_update_sends_only_changed_fields_and_categories(tmp_path):
    js = sug_code() + """
const form = updateSuggestionForm(sug);
submit(form);
check(sent.length === 0 && toasts.some((t) => t.includes("Nothing changed")), "nothing");
const title = form.find((n) => n.tag === "input" && n.attrs.name === "title");
title.value = "Road damaged near Gauchar";
tick(form, "road_blockage", true);
submit(form);
check(sent[0][0] === "/v1/review/suggestions/e1/update", sent[0][0]);
check(JSON.stringify(sent[0][1]) === JSON.stringify({ title: "Road damaged near Gauchar",
      categories: ["landslide", "road_blockage"] }), JSON.stringify(sent[0][1]));
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


def test_confirm_suggestion_needs_a_time_when_unclear(tmp_path):
    js = sug_code() + """
const form = confirmSuggestionForm(sug);
const timing = form.find((n) => n.tag === "select" && n.attrs.name === "timing");
check(timing.required === true, "an unclear time must be chosen");
form.find((n) => n.tag === "input" && n.attrs.value === "called_officials").checked = true;
timing.value = "LIVE";
submit(form);
check(sent[0][0] === "/v1/review/suggestions/e1/confirm", sent[0][0]);
check(sent[0][1].timing === "LIVE" && sent[0][1].categories[0] === "landslide", "body");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")
