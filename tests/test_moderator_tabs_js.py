"""Moderator page in tabs (Omar 15 Dec 2026; since 16 Dec 2026: Non-verified alerts |
Verified alerts | On the map | Closed), and one topic menu instead of 7 tabs and 9 topic
chips. Same buttons and actions as before; only the grouping of the lists changes. Runs the
page's own JavaScript like tests/test_moderator_page_js.py."""

from test_moderator_page_js import FAKE_DOM, cats_code, page_code, refresh_harness, run_js

DATA = """
const g = (id, status) => ({ id, status, severity: "high", hazard: "landslide",
  categories: ["landslide"], reports: [], pushed: false, people_count: 1, report_count: 1 });
const s = (id, shown) => ({ event_id: id, shown, title: id, categories: ["earthquake"],
  source_kind: "earthquake", source: { name: "USGS" } });
const live = (id) => ({ incident_id: id, title: id, categories: ["flood"] });
data = { now: [{ kind: "task", task: { id: "t1" } }], alerts: [g("g1", "active"),
         g("g2", "confirmed"), g("g3", "cancelled")], flagged: [],
         suggestions: [s("hidden", false), s("shown", true)], confirmed: [live("i1")],
         closed: [] };
"""


def test_on_the_map_lists_what_the_public_sees_with_labels(tmp_path):
    js = FAKE_DOM + "let data = {}, tab = \"map\";\n" + page_code(
        "el", "mapList", "mapLabel", "view", "isVerified", "unverifiedList",
        "verifiedList") + DATA + """
const items = mapList();
const order = items.map((x) => x.kind + ":" + (x.group || x.item).id
  + (x.item && x.item.event_id ? x.item.event_id : "") + (x.item && x.item.incident_id || ""));
check(JSON.stringify(items.map((x) => x.kind)) ===
      JSON.stringify(["group", "suggestion", "live", "suggestion"]), JSON.stringify(order));
check(items[0].group.id === "g1", "only ACTIVE UNVERIFIED alerts are on the map");
check(items[1].item.event_id === "shown" && items[3].item.event_id === "hidden",
      "API items on the map first; those not on the map last");
// 16 Dec 2026: every card says Verified or UNVERIFIED (no "verified" flag = UNVERIFIED)
check(mapLabel(items[0]).textContent === "UNVERIFIED on the map", mapLabel(items[0]).textContent);
check(mapLabel(items[1]).textContent === "UNVERIFIED on the map", "api");
check(mapLabel(items[2]).textContent === "VERIFIED - confirmed by a moderator", "confirmed");
check(mapLabel(items[3]).textContent === "Not on the map", "hidden api");
check(view("map").length === 4 && view("closed") === data.closed, "the tabs");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


SECTIONS = """
const sug = (id, shown, extra) => ({ event_id: id, shown, title: id, categories: ["fire"],
  source_kind: "satellite_fire", source: { name: "NASA" }, task_id: null, ...extra });
data = { now: [{ kind: "task", task: { id: "t1" } }, { kind: "task", task: { id: "t-imd" } },
               { kind: "task", task: { id: "t-gdacs" } }, { kind: "group", group: { id: "g1" } }],
         alerts: [], flagged: [], closed: [], confirmed: [{ incident_id: "i1", title: "i1",
                                                            categories: ["flood"] }],
         suggestions: [
           sug("imd", true, { verified: true, verified_by: "official_source", task_id: "t-imd",
                              source_kind: "official_warning" }),
           sug("hidden", false, { verified: false, verified_by: null }),
           sug("fire", true, { verified: false, verified_by: null }),
           sug("two", true, { verified: true, verified_by: "two_sources",
                              corroborated_by: ["GDELT"] }),
           sug("gdacs", true, { verified: false, task_id: "t-gdacs",
                                source_kind: "disaster_alert" }),
           sug("old-api", true, {}),
           sug("quake", true, { verified: true, verified_by: "official_source",
                                source_kind: "earthquake" })] };
"""


def test_two_sections_split_by_verified(tmp_path):
    """Omar 16 Dec 2026: "Non-verified alerts" = what waits for the moderator (people's reports
    and alerts, held / flagged items, UNVERIFIED feed items); "Verified alerts" = official
    warnings, measured quakes, 2-source items and alerts the moderator confirmed."""
    js = FAKE_DOM + "let data = {}, tab = \"check\";\n" + page_code(
        "el", "mapList", "mapLabel", "view", "isVerified", "unverifiedList",
        "verifiedList") + SECTIONS + """
const id = (x) => x.kind === "suggestion" ? x.item.event_id : x.kind === "live"
  ? x.item.incident_id : x.kind === "group" ? x.group.id : x.task.id;
const un = unverifiedList().map(id);
check(JSON.stringify(un) === JSON.stringify(["t1", "t-gdacs", "g1", "fire", "old-api", "hidden"]),
      "now items first, then UNVERIFIED feed items (on the map first): " + un.join());
const ve = verifiedList();
check(JSON.stringify(ve.map(id)) === JSON.stringify(["imd", "two", "quake", "i1"]),
      "verified feed items, then confirmed alerts: " + ve.map(id).join());
check(mapLabel(ve[0]).textContent === "VERIFIED - official", mapLabel(ve[0]).textContent);
check(mapLabel(ve[1]).textContent === "VERIFIED - 2 sources (GDELT)", mapLabel(ve[1]).textContent);
check(mapLabel(ve[2]).textContent === "VERIFIED - measured", mapLabel(ve[2]).textContent);
check(mapLabel(ve[3]).textContent === "VERIFIED - confirmed by a moderator", "live");
check(view("check").length === 6 && view("verified").length === 4, "views");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


def test_verified_task_is_not_listed_twice(tmp_path):
    js = FAKE_DOM + "let data = {}, tab = \"check\";\n" + page_code(
        "el", "mapList", "mapLabel", "view", "isVerified", "unverifiedList",
        "verifiedList") + SECTIONS + """
const ids = unverifiedList().map((x) => x.kind === "task" ? x.task.id : "");
check(!ids.includes("t-imd"), "an old task of a verified item stays out of Non-verified");
check(ids.filter((x) => x === "t-gdacs").length === 1, "GDACS once (its task), not twice");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


def test_verified_item_not_on_the_map_waits_in_non_verified(tmp_path):
    """Review I1 (17 Dec 2026): a verified quake near the state line is hidden until the
    moderator decides: its task stays in Non-verified alerts, not in Verified alerts."""
    js = FAKE_DOM + "let data = {}, tab = \"check\";\n" + page_code(
        "el", "mapList", "mapLabel", "view", "isVerified", "unverifiedList",
        "verifiedList") + SECTIONS + """
data.now.push({ kind: "task", task: { id: "t-border" } });
data.suggestions.push(sug("border", false, { verified: true, verified_by: "official_source",
                                             task_id: "t-border", source_kind: "earthquake" }));
const un = unverifiedList();
check(un.some((x) => x.kind === "task" && x.task.id === "t-border"), "its task waits");
check(!verifiedList().some((x) => x.item && x.item.event_id === "border"), "not in Verified");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


def test_missing_verified_flag_means_non_verified(tmp_path):
    js = FAKE_DOM + "let data = {}, tab = \"check\";\n" + page_code(
        "el", "mapList", "mapLabel", "view", "isVerified", "unverifiedList",
        "verifiedList") + SECTIONS + """
check(unverifiedList().some((x) => x.kind === "suggestion" && x.item.event_id === "old-api"),
      "an answer without the flag is Non-verified");
check(!verifiedList().some((x) => x.item && x.item.event_id === "old-api"), "never Verified");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


def test_topic_menu_lists_only_topics_with_items(tmp_path):
    js = cats_code("topicOptions") + """
const items = [{ categories: ["landslide"] }, { categories: ["landslide", "road_blockage"] },
               { kind: "task", task: { categories: ["fire"] } }];
let opts = topicOptions(items);
check(opts[0][0] === "" && opts[0][1] === "All topics (3)", JSON.stringify(opts[0]));
const ids = opts.slice(1).map((o) => o[0]);
check(ids.includes("land") && ids.includes("traffic") && ids.includes("fire"), ids.join());
check(!ids.includes("health") && !ids.includes("weather"), "no empty topics");
check(opts.find((o) => o[0] === "land")[1].endsWith("(2)"), "counts");
topicFilter = "health";                       // chosen before its items went away: still listed
opts = topicOptions(items);
check(opts.some((o) => o[0] === "health" && o[1].endsWith("(0)")), "the chosen topic stays");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


def test_held_and_flagged_reports_get_a_badge_on_top(tmp_path):
    js = FAKE_DOM + page_code("el", "statusBadge") + """
const held = statusBadge(["community_report_requires_review", "held_abuse:x"]);
check(held && held.className === "chip crit" && held.textContent.startsWith("Held"), "held");
const flag = statusBadge(["flag_chain"]);
check(flag && flag.className === "chip warn" && flag.textContent.startsWith("Please check"),
      "flagged");
check(statusBadge(["fast_alert_held_back"]) === null, "not a filter hold");
check(statusBadge(["flag_picture_only"]).textContent === "Please check: photo only", "photo only");
check(statusBadge(["held_picture_time"]).textContent.startsWith("Held"), "photo, no time");
check(statusBadge([]) === null, "plain report");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


CLOSED = FAKE_DOM + """
let sent = [];
function act(path, json, done) { sent.push(path); }
function ago() { return "2 h ago"; }
function eventOf() { return Promise.resolve({ raw_item: { original_text: "words" } }); }
function openEvent() {}
function categoryChips() { return null; }
"""


def test_closed_card_says_who_closed_it_and_can_reopen(tmp_path):
    js = CLOSED + page_code("el", "DECISION_WORDS", "closedWhy", "closedCard") + """
const sys = closedCard({ id: "t1", event_id: "e1", decision: "acknowledge", decided_by: "system",
  decision_notes: "auto-closed: waiting longer than 48 h", decided_at: "2026-12-15T07:00:00Z" });
check(sys.textContent.includes("Closed by the system") &&
      sys.textContent.includes("waiting longer than 48 h"), sys.textContent);
const reopen = sys.find((n) => n.tag === "button" && n.textContent === "Reopen");
check(reopen !== null, "Reopen button");
reopen.on.click({});
check(sent[0] === "/v1/review/tasks/t1/reopen", sent.join());
const rej = closedCard({ id: "t2", event_id: "e2", decision: "reject", decided_by: "omar",
  decision_notes: "reject", decided_at: "2026-12-15T07:00:00Z" });
check(rej.textContent.includes("Rejected by omar") && !rej.textContent.includes(": reject"),
      "a note that only repeats the decision is not shown: " + rej.textContent);
const inc = closedCard({ id: "t3", event_id: "e3", decision: "create_incident",
  decided_by: "omar", decided_at: "2026-12-15T07:00:00Z" });
check(inc.find((n) => n.tag === "button" && n.textContent === "Reopen") === null,
      "part of an incident: change the incident instead (the backend refuses a reopen)");
const script = closedCard({ id: "t4", event_id: "e4", decision: "reject",
  decided_by: "caae2b0570ca4f0e9d1c2b3a4f5e6d7c", decided_at: "2026-12-15T07:00:00Z" });
check(script.textContent.includes("Rejected by a script") && !script.textContent.includes("caae"),
      "an API-key actor is not shown as a raw id: " + script.textContent);
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


def test_counts_and_closed_list_fetched_only_while_open(tmp_path):
    js = refresh_harness() + """
const C = "/v1/review/tasks?status=done&order=newest_decided&background=exclude&limit=50";
const N = "/v1/review/now?limit=200";
const fetched = [];
const realApi = api;
api = (path) => { fetched.push(path); return realApi(path); };
responses[U] = [group("g1")];
responses[N] = [{ kind: "group", group: group("g1"), score: 50, reasons: [] }];
(async () => {
  await refresh();
  check($("c-check").textContent === "1" && $("c-map").textContent === "1" &&
        $("c-verified").textContent === "0",
        $("c-check").textContent + "/" + $("c-map").textContent);
  check(!fetched.includes(C), "Closed is fetched only while its tab is open");
  tab = "closed"; fetched.length = 0; await refresh(true);
  check(fetched.includes(C) && !fetched.includes(N), fetched.join());
  // Review I6: on the other tabs the To check count still follows, every 30 s.
  tab = "map"; fetched.length = 0; clock += 5000; await refresh();
  check(!fetched.includes(N), "not every 5 s");
  clock += 30000; await refresh();
  check(fetched.includes(N), "every 30 s: " + fetched.join());
  say("PASS");
})().catch((e) => say(String(e)));
"""
    out = run_js(js, tmp_path)
    assert "PASS" in out, out


def test_flagged_report_inside_an_alert_keeps_its_own_buttons(tmp_path):
    """Review I3 (15 Dec 2026): the old Flagged tab gave every flagged report Acknowledge / Reject
    of its own, also inside an UNVERIFIED alert; the alert's detail screen keeps them."""
    js = FAKE_DOM + """
let data = { flagged: [{ id: "t9", event_id: "e9", reasons: ["flag_chain"] }] };
let shown = null, sent = [];
function showDetail(...nodes) { shown = nodes; }
function openEvent() {}
function categoryChips() { return null; }
function modelPickChip() { return null; }
function decide(t, body) { sent.push([t.id, body.decision]); }
function rejectTaskForm(t) { const f = new FakeEl("form"); f.task = t; return f; }
""" + page_code("el", "REASONS", "FILTER", "reasonChip", "openGroup") + """
openGroup({ categories: ["landslide"], reports: [
  { event_id: "e8", original_text: "plain report" },
  { event_id: "e9", original_text: "please share this" }] });
const page = new FakeEl("div"); page.append(...shown);
const acks = [], rejects = [];
page.find((n) => {
  if (n.tag === "button" && n.textContent === "Acknowledge") acks.push(n);
  if (n.tag === "button" && n.textContent === "Reject this report") rejects.push(n);
  return false;
});
check(acks.length === 1 && rejects.length === 1, "only the flagged report: " + acks.length);
acks[0].on.click({});
check(sent[0][0] === "t9" && sent[0][1] === "acknowledge", JSON.stringify(sent));
rejects[0].on.click({});
check(page.find((n) => n.tag === "form" && n.task && n.task.id === "t9"), "reject form for t9");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


def test_picture_chip_says_sure_or_unsure(tmp_path):
    js = cats_code("pictureChip") + """
check(pictureChip(null) === null, "no picture");
const sure = pictureChip({ label: "landslide", score: 0.86, sure: true, frames: 1 });
check(sure.textContent === "Picture AI: Landslide 86%" && sure.className === "chip",
      sure.textContent);
const video = pictureChip({ label: "heavy_rain", score: 0.9, sure: true, frames: 8 });
check(video.textContent === "Picture AI: Heavy rain 90% (8 video frames)", video.textContent);
const unsure = pictureChip({ label: "flood", score: 0.55, sure: false, frames: 1 });
check(unsure.textContent === "Picture AI unsure: Flood 55%?" && unsure.className === "chip warn",
      unsure.textContent);
check(pictureChip({ label: "normal", score: 0.9, sure: false, frames: 1 }).textContent
      === "Picture AI: no hazard seen", "normal");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


SEARCH = """
const textCache = new Map();
"""


def test_search_finds_cards_by_place_words_category_and_id(tmp_path):
    """Omar 15 Dec 2026: a card was hard to find. One search box: every word typed must appear
    in the card's place, district, title, words (also a report's text once loaded), category
    names, source or id; any case, Hindi too."""
    js = cats_code("REASON_WORDS", "itemText", "matchesSearch") + SEARCH + """
const group = { kind: "group", group: { id: "g7a1", place_name: "Joshimath", district: "Chamoli",
  hazard: "landslide", categories: ["landslide"], public_text: "Road blocked near the temple",
  reports: [{ event_id: "e1", original_text: "भूस्खलन हुआ" }] } };
const task = { kind: "task", task: { id: "t9", event_id: "e2", categories: ["flood"],
  reasons: ["community_report_requires_review"] } };
const sug = { kind: "suggestion", item: { event_id: "e3",
  title: "IMD Yellow warning: Cold Wave - Almora", place_name: "Almora",
  source: { name: "IMD district warnings" }, categories: ["cold_wave"] } };
check(matchesSearch(group, ""), "empty search shows everything");
check(matchesSearch(group, "joshimath"), "place, any case");
check(matchesSearch(group, "chamoli temple"), "every word, any field");
check(!matchesSearch(group, "chamoli almora"), "all words must match");
check(matchesSearch(group, "भूस्खलन"), "Hindi report words");
check(matchesSearch(group, "Landslide"), "category name");
check(matchesSearch(group, "g7a1"), "id");
check(matchesSearch(sug, "imd almora"), "source and title");
check(!matchesSearch(task, "dehradun"), "task words not loaded yet");
textCache.set("e2", "Pani bhar gaya Dehradun market");
check(matchesSearch(task, "dehradun"), "task words once loaded");
check(matchesSearch(task, "flood"), "task category");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")


def test_typing_a_search_never_wipes_an_open_form(tmp_path):
    """Review M1 (15 Dec 2026): half-typed reject reason must survive a search; the search waits
    and applies when the form closes."""
    js = FAKE_DOM + """
let searchText = "", drawn = 0;
function render() { drawn += 1; }
""" + page_code("formOpen", "searchTyped") + """
list.append(new FakeEl("form"));
searchTyped("almora");
check(searchText === "almora" && drawn === 0, "kept, not drawn while a form is open");
check($("updated").textContent.includes("Search waits"), "says so");
list.kids = [];
searchTyped("almora chamoli");
check(drawn === 1, "drawn when no form is open");
say("OK");
"""
    assert run_js(js, tmp_path).strip().endswith("OK")
