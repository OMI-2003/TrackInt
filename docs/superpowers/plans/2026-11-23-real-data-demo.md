# Real Data in the Demo Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The demo Mac shows only real NASA FIRMS / USGS / NDMA SACHET items (no samples), and every
moderator view of a feed item explains itself correctly.

**Architecture:** Display permission already exists (`SOURCES_USE_PERMITTED` ->
`displayable_feed_filter` in `alerts/service.py`). The only known code gap: "Behind the scenes"
(`review/trace.py`) assumes a citizen report, so for a feed item it says "not shown" and talks
about the report filter and pushes. We add one helper that explains why a feed item is or is not
public, use it in the trace, pin the public-display safety rules with tests, then switch the demo
Mac to real data and check it live.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy Core (async), PostgreSQL+PostGIS, pytest.

**Spec:** `docs/superpowers/specs/2026-11-23-real-data-demo-design.md`

## Global Constraints

- Only PRESENT (LIVE) and FUTURE (PRE) items are public; no expired/past warnings on the public map.
- No sample (MOCK) data in the demo; demo `.env`: `SOURCES_USE_PERMITTED=nasa_firms,usgs_earthquakes,sachet`, `MOCK_MODE=false`.
- Back up `.env` to `Local-Tools/backups/env-before-real-data-20261123.bak` before editing it. Never print `.env` secrets.
- No new sources, no new downloads, no new dependencies.
- Plain English in every user-visible string; the trace never says "reporter" for a feed item.
- Any single fix found in the live check that grows past ~1 hour: stop and ask Omar.
- Run from `Project-Code/` with `export UV_PROJECT_ENVIRONMENT=../Local-Tools/venv`.

## Review Focus

1. A satellite fire waiting for moderator review (44 exist live) must not reach the public feed or alert page -> Task 2 `test_feed_item_needing_review_is_not_public`.
2. An expired SACHET warning (all 16 live ones) must not be public -> Task 2 `test_expired_official_warning_is_not_public`.
3. With `MOCK_MODE=false`, a MOCK feed item left in the DB must stay hidden -> Task 2 `test_mock_feed_item_hidden_without_mock_mode`.
4. A feed item outside Uttarakhand (107 FIRMS live) must never be public, and its trace must say so -> Task 1 `test_outside_satellite_trace_says_why`.
5. Hindi page of an official warning keeps the Hindi label -> Task 2 `test_official_warning_hindi_label`.

---

### Task 1: "Behind the scenes" explains feed items

**Files:**
- Modify: `src/cheqworld/alerts/service.py` (add helper next to `displayable_feed_filter`)
- Modify: `src/cheqworld/review/trace.py` (`build_trace`, `_push_step` call site)
- Test: `tests/test_report_trace.py`

**Interfaces:**
- Produces: `async def feed_display_reason(conn: Conn, settings: Settings, rules: AlertRules, event_id: str) -> str | None` in `alerts/service.py`. Returns `None` when the event passes `displayable_feed_filter`; otherwise the FIRST matching reason, checked in this order, exact strings:
  1. source not in `settings.permitted_source_ids` -> `"showing this source is not switched on (SOURCES_USE_PERMITTED)"`
  2. `location_quality == "outside_coverage"` -> `"outside Uttarakhand"`
  3. `review_required` -> `"waiting for a moderator"`
  4. timing not PRE/LIVE -> `"not current or upcoming"`
  5. CAP message superseded / withdrawn / Cancel -> `"replaced or cancelled by a newer official message"`
  6. `expires_at` in the past -> `f"expired {expires_at:%d %b %H:%M} IST"`; no expiry and older than `live_window_hours` -> `"older than {live_window_hours:g} h"`
  7. anything else -> `"not shown by the display rules"`
  Also: MOCK item with `mock_mode` false -> reason 1's place, text `"sample data is switched off (MOCK_MODE)"`.
- A "feed item" = raw item whose `source_type` is in `[r["source_type"] for r in rules.auto_display]`.

- [ ] **Step 1: Write the failing tests** (helpers: `ingest_items`, `official` from `test_feed_part_a`; `satellite` from `test_risk`; `sql` from `test_alert_page`; fixture `ug` with `"sources_use_permitted": "sachet,nasa_firms"`)

```python
def test_official_warning_trace_is_shown(ug):
    rid = ingest_items(ug, [official()])[0]          # raw item id (adapt to helper's return)
    st, _ = steps(ug, rid)
    assert st["shown"]["ok"] is True and "official warning" in st["shown"]["detail"]
    assert "only citizen reports" in st["filter"]["detail"]
    assert st["push"]["detail"].startswith("no push") and "citizen" in st["push"]["detail"]
    assert all("reporter" not in s["detail"] for s in st.values())

def test_feed_not_permitted_says_why(ug):
    off = ug.model_copy(update={"sources_use_permitted": ""})
    rid = ingest_items(off, [official()])[0]
    st, _ = steps(off, rid)
    assert st["shown"]["ok"] is False and "not switched on" in st["shown"]["detail"]

def test_outside_satellite_trace_says_why(ug):
    rid = ingest_items(ug, [satellite(28.6, 77.2)])[0]   # Delhi
    st, _ = steps(ug, rid)
    assert st["shown"]["ok"] is False and "outside Uttarakhand" in st["shown"]["detail"]

def test_expired_warning_trace_says_why(ug):
    rid = ingest_items(ug, [official()])[0]
    sql(ug, "update raw_items set expires_at = now() - interval '1 hour' where id = :i", i=rid)
    st, _ = steps(ug, rid)
    assert st["shown"]["ok"] is False and st["shown"]["detail"].startswith("not shown: expired")

def test_satellite_waiting_for_moderator_trace(ug):
    rid = ingest_items(ug, [satellite(30.5, 79.4)])[0]
    sql(ug, "update events set review_required = true where raw_item_id = :i", i=rid)
    st, _ = steps(ug, rid)
    assert st["shown"]["detail"] == "not shown: waiting for a moderator"
```

- [ ] **Step 2: Run them, expect FAIL** — `uv run pytest tests/test_report_trace.py -v` (shown step says "no usable place or time").

- [ ] **Step 3: Implement `feed_display_reason`** in `alerts/service.py`: one query for the event's row (events JOIN raw_items) with `displayable_feed_filter` as a boolean column; if true return `None`, else evaluate the reasons above from the row (CAP state from `cap_messages`).

- [ ] **Step 4: Use it in `build_trace`** for feed items only (citizen reports unchanged):
  - `filter` step: `_step("filter", None, "Report filter", "not used: only citizen reports are checked")`
  - `shown` step: shown -> `_step("shown", True, "Shown to the public", "on the map as an official warning")` / `"... as a satellite detection (not ground-confirmed)"` (by rule `kind`); else `_step("shown", False, ..., "not shown: " + reason)`.
  - `push` step: `_step("push", False, "Push notification", "no push: only citizen-report alerts can push today")`.

- [ ] **Step 5: Run** `uv run pytest tests/test_report_trace.py -v` -> all PASS (old ones too).

- [ ] **Step 6: Commit** `git commit -m "Behind the scenes explains official warnings and satellite fires (why shown / not shown)"`

### Task 2: Pin the public-display safety rules

**Files:**
- Test: `tests/test_feed_part_a.py` (or `tests/test_alert_page.py` for the page/Hindi test)
- Modify: only if a test fails — `src/cheqworld/alerts/service.py` / `alerts/page.py`

First grep the tests for an existing test of each case; skip a case that is already pinned (note it in the ledger).

- [ ] **Step 1: Write the tests** (all with `sources_use_permitted="sachet,nasa_firms"`):
  - `test_feed_item_needing_review_is_not_public`: satellite in UK, `update events set review_required=true` -> its id not in `feed_ids(s, "satellite_detection")`; alert page `GET /v1/alerts/{event_id}` is 404 or 410.
  - `test_expired_official_warning_is_not_public`: official, `expires_at = now() - 1 h` -> not in `feed_ids(s, "official_warning")`; page 404/410.
  - `test_mock_feed_item_hidden_without_mock_mode`: official, `update events set is_mock=true`, settings `mock_mode=False` -> not in feed.
  - `test_official_warning_hindi_label`: `page(s, id, lang="hi")` label contains `"सरकारी चेतावनी"`.
- [ ] **Step 2: Run** `uv run pytest tests/test_feed_part_a.py tests/test_alert_page.py -v`. These pin existing behaviour, so PASS is expected; any FAIL is a real leak -> fix test-first in the file named above before going on.
- [ ] **Step 3: Commit** `git commit -m "Pin public display safety for feed items (review, expired, MOCK off, Hindi label)"`

### Task 3: Switch the demo Mac to real data and check it live

**Files:**
- Modify: `.env` (not in git), `Local-Tools/backups/env-before-real-data-20261123.bak` (new)
- Ledger: `.superpowers/sdd/2026-11-23-real-data-demo/progress.md` (findings)

- [ ] **Step 1:** `cp .env ../Local-Tools/backups/env-before-real-data-20261123.bak`; set `SOURCES_USE_PERMITTED=nasa_firms,usgs_earthquakes,sachet` and `MOCK_MODE=true` for now (remove-samples needs it).
- [ ] **Step 2:** `uv run cheqworld demo remove-samples`, then set `MOCK_MODE=false`; `demo stop` + `demo start`.
- [ ] **Step 3:** `uv run cheqworld demo check`. Expected: "Sample (MOCK) data" 0 reports; "Sample data shown" `no (MOCK_MODE=false)`; "Outside sources shown to the public" lists the three sources; no FAIL lines.
- [ ] **Step 4: Live checks** (record each result in the ledger):
  - Public feed: every item's source is sachet / nasa_firms / usgs_earthquakes / community; none is MOCK; SQL cross-check that none has `review_required`, `outside_coverage`, an expiry in the past, or a superseded CAP message.
  - Alert page EN + HI for one fire (and one warning if any is current): label + source credit present.
  - Trace (moderator login via API token) for one fire, one expired SACHET item, one outside fire: wording matches Task 1.
  - `/demo` and `/moderator` return 200; where SACHET and fire items land in the moderator tabs (for the script).
  - Routes `POST /v1/routes` Dehradun -> Rishikesh still answers (it uses the same filter).
- [ ] **Step 5:** For each problem: failing test -> fix -> pass -> commit (one commit per fix). Over ~1 h: stop, ask Omar.
- [ ] **Step 6:** Ask Omar for a quick visual check of `/demo` and `/moderator` with real data.

### Task 4: Docs for real data

**Files:**
- Modify: `docs/DEMO_SCRIPT.md`, `docs/PROVIDERS.md`, `docs/DECISIONS.md`, `docs/DEMO.md` (only if a command/setting line changes)

- [ ] **Step 1: DEMO_SCRIPT.md:** remove `load-samples`; add the two `.env` lines; a "quiet day" paragraph (November is quiet: few satellite fires, often no current NDMA warning; say so honestly, then open `/moderator` to show how real past NDMA warnings were read, chained and expired); use a real fire for the "Behind the scenes" moment.
- [ ] **Step 2: PROVIDERS.md:** SACHET row: "email sent 23 Nov 2026 to controlroom@ndma.gov.in; waiting for reply"; demo Mac shows the three sources internally.
- [ ] **Step 3: DECISIONS.md:** dated entry: demo uses real data only (option A); Omar's present+future rule; prediction only in routing / trip planner; NDMA email sent.
- [ ] **Step 4: Verify** `uv run ruff check .` and `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q` -> all pass, 0 skipped.
- [ ] **Step 5: Commit** `git commit -m "Docs: demo with real data (quiet-day script), NDMA email sent, present+future rule"`

### After all tasks
Fresh reviewer on the whole branch (base `main` 0db5187) -> fix Critical/Important test-first -> ask Omar to merge -> after-merge routine (bundle, push, Drive, progress page, resume note, CLAUDE.md).
