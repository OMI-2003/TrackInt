# Demo Page Remembers the Reporter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `/demo` keeps the same random reporter ID across reloads and days in the same browser.

**Architecture:** Page-only change in `src/cheqworld/web/demo.html`: three small top-level
functions read/write `localStorage` inside try/catch; tests run them in macOS `jsc` (or Node)
like `tests/test_moderator_page_js.py`.

**Tech Stack:** plain JavaScript in the built-in page, pytest + jsc/Node.

**Spec:** `docs/superpowers/specs/2026-12-01-demo-remember-reporter-design.md`

## Global Constraints
- Storage key: `travex-demo-reporter-id`.
- Valid ID = same rule as backend `intake._REPORTER_ID`: `^[A-Za-z0-9_-]{16,128}$`.
- No backend, API or database change. Every visible text in English and Hindi.

## Review Focus
- Private window / blocked storage: `getItem` or `setItem` throws → page still gets a valid ID.
- A stored value that is not a valid ID (`"null"`, too short, too long, spaces) → replaced.
- Storage full (`setItem` throws) after "Act as a new reporter" → new ID still used.
- Two loads with a saved valid ID → the same ID, nothing new written.
- Hindi page shows the "remembered" note too.

---

### Task 1: Remember the reporter ID in the browser

**Files:**
- Modify: `src/cheqworld/web/demo.html` (section "send a report", ~lines 313-324; UI texts ~185/192; reporter row ~129)
- Create: `tests/test_demo_page_js.py`
- Modify: `tests/test_pages.py` (demo page test)
- Docs: `docs/DECISIONS.md` (rewards section), `docs/DEMO_SCRIPT.md` (line "keeps its reporter ID in memory only")

**Interfaces (top-level in demo.html):**
- `const REPORTER_KEY = "travex-demo-reporter-id";`
- `function validReporterId(id) -> boolean`
- `function loadReporterId() -> string` — saved valid ID, else `newReporterId()` saved (try/catch).
- `function startNewReporter() -> string` — `newReporterId()`, saved (try/catch), returned.
- Page start: `setReporter(loadReporterId())`; "Act as a new reporter": `setReporter(startNewReporter())`.

- [ ] **Step 1: Write the failing tests** in `tests/test_demo_page_js.py` (functions taken from
  the page text by name, run with a fake `localStorage` and a `newReporterId` stand-in):
  - `test_first_visit_makes_and_saves_an_id` — empty storage → valid ID, stored under the key.
  - `test_next_visit_gets_the_same_reporter` — two `loadReporterId()` → equal, one write.
  - `test_a_broken_saved_value_is_replaced` — stored `"null"`, `"short"`, `"a b c d e f g h i j"`, 129 chars → new valid ID saved.
  - `test_blocked_storage_still_gives_an_id` — get and set throw → valid ID, no exception.
  - `test_new_reporter_replaces_the_saved_one` — `startNewReporter()` → different ID, stored; with set throwing → still returns a valid ID.
  - In `tests/test_pages.py`: demo page contains `travex-demo-reporter-id` and the note id `t-remembered`, and the Hindi UI text block has a `"t-remembered"` entry.

- [ ] **Step 2: Run** `CHEQWORLD_REQUIRE_DB=1 uv run pytest tests/test_demo_page_js.py tests/test_pages.py -q` → FAIL (functions not found).

- [ ] **Step 3: Implement** the interfaces above; add `<span class="muted" id="t-remembered">` after the reporter ID ("remembered in this browser" / "इस ब्राउज़र में याद रखा गया"); replace the old "never uses browser storage" comment.

- [ ] **Step 4: Run** the same tests → PASS.

- [ ] **Step 5: Docs** — DECISIONS line (1 Dec 2026: demo page remembers the ID per browser; limits), DEMO_SCRIPT line replaced.

- [ ] **Step 6: Full checks** `uv run ruff check .` and `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q` → 0 failed, 0 skipped.

- [ ] **Step 7: Commit** on `fix/demo-remember-reporter`.
