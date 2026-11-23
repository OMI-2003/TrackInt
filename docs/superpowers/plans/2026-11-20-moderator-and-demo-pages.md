# Moderator page + public demo page Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix four measured problems that would spoil a live demo (Task 0, approved 23 Nov), then two built-in pages - `/moderator` (Omar's phone-first moderation screen) and `/demo` (public map, report form, alert page, Hindi/English, "Behind the scenes") - plus two small read-only endpoints, so the team can see every built backend feature on screen by Thu 26 Nov.

**Architecture:** Static HTML + plain JavaScript files served by FastAPI routes, exactly like `/monitor` (`routes_monitor_page.py` + `monitoring/page.html`): login on the page, token in page memory only, data only from the existing `/v1` API. Two new endpoints read what is already stored: a report "trace" (moderator) and a sender summary (admin). No new tables, no migration.

**Tech Stack:** FastAPI, SQLAlchemy Core (async), PostgreSQL+PostGIS, pytest; browser side plain JS + Leaflet 1.9.4 (cdnjs, pinned) + OpenStreetMap tiles.

**Spec:** `docs/superpowers/specs/2026-11-20-moderator-and-demo-pages-design.md` (approved 20 Nov 2026).

## Global Constraints

- Branch `feature/part-e-moderator-demo`; every task ends with `uv run ruff check .` clean and `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q` all green, 0 skipped (`UV_PROJECT_ENVIRONMENT=../Local-Tools/venv`).
- Pages: `Cache-Control: no-store`, `X-Frame-Options: DENY`, and a `Content-Security-Policy` allowing only `'self'`, `https://cdnjs.cloudflare.com` (scripts/styles), `https://fonts.googleapis.com` / `https://fonts.gstatic.com`, and `https://*.tile.openstreetmap.org` (images). The pages contain no data in the HTML.
- Every reporter text, place name and reason is put on screen with `textContent` / `createElement`, never `innerHTML` with data (the page files contain no `innerHTML` at all).
- Token kept in a JS variable only: never in `localStorage`, `sessionStorage`, cookies or the address bar. Any `401` -> back to the login form.
- The demo page without login calls only public endpoints (`/v1/alerts*`, `/v1/reports*`, `/v1/risk/*`, `/v1/sources`); exact report locations, sender data and traces appear only after a moderator login.
- Look: Travex B2B app - Inter / Inter Tight (Google Fonts, system fallback), background `#E8ECF1`, glass-like white cards, critical red `rgb(200,38,45)`, ok green `#0C7A4F`, dark mode via `prefers-color-scheme`; phone-first (works at 360 px wide, no sideways scroll).
- No new tables, no migration, no new Python dependency. Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. Reporter text such as `<img src=x onerror=alert(1)>` or `<script>` shows as plain text on both pages and in the trace. Test in Task 3 (page files have no `innerHTML`) and Task 2 (trace returns text unchanged as JSON strings, never HTML).
2. Login expires or the backend restarts mid-session: the next call gets `401`, the page returns to login and does not repeat the action. Covered by page code in Tasks 3-4 (every fetch goes through one `api()` helper that handles 401); test asserts the helper text exists.
3. A report still being processed when the trace is asked for: `200` with `"processing": true` and only the steps done so far, never `500`. Test in Task 2.
4. An alert decided by someone else meanwhile (`409`): the page shows the `detail` and refreshes the list. Covered by the `api()` helper; test asserts 409 handling text.
5. The sender summary never reveals the IP or the sender hash, and is admin-only. Test in Task 1.

---

### Task 0: Worker, queue and demo fixes from the optimization analysis (approved 23 Nov)

**Files:**
- Modify: `src/cheqworld/jobs/queue.py` (`claim_next` kind filters), `src/cheqworld/jobs/worker.py` (two lanes, model pre-load, back-off), `src/cheqworld/jobs/scheduler.py` (poll time limit), `src/cheqworld/config.py` (`poll_time_limit_s: float = 120`, `worker_max_backoff_s: float = 60`), `src/cheqworld/demo.py` (log size cap), `src/cheqworld/fast_alerts/queue_tools.py` (`tidy_background`), `config/alert_rules.yaml` (new `review_queue` section), `src/cheqworld/api/routes_moderation.py` (`background=` filter)
- Test: `tests/test_worker_lanes.py`, `tests/test_review_background.py`, `tests/test_demo.py`, `tests/test_mock_seed.py` (or the existing sample-data test file)

**Interfaces:**
- Produces: `queue.claim_next(conn, worker_id, *, kinds: frozenset[str] | None = None, exclude: frozenset[str] | None = None)`; `worker.run_forever` runs two lanes concurrently - `"work"` (every kind except `poll_source`; also does scheduling and housekeeping) and `"polls"` (`poll_source` only); `worker.preload_models(ctx) -> None` (category model in a thread when `category_model_enabled`; logs "Category model ready (x.x s)"; never raises); `queue_tools.tidy_background(conn, settings, rules, now) -> int`; `alert_rules.yaml`:
  ```yaml
  review_queue:
    background_sources: [gdelt, nasa_firms]   # news + satellite: own tab, tidied
    background_close_after_hours: 48
  ```
  `GET /v1/review/tasks?background=include|only|exclude`.

- [ ] **Step 1: Failing tests:**
  - `test_report_does_not_wait_behind_a_slow_poll`: fake handlers - `poll_source` sleeps 3 s, `process_report` records its finish time; queue the poll first, then a report; run `run_forever` until both are done -> the report finished before the poll.
  - `test_poll_time_limit`: `poll_time_limit_s=0.3`, poll handler sleeps 2 s -> job status `failed`, error contains "took longer than", the worker keeps running and finishes a later report job.
  - `test_claim_next_kind_filters`: `kinds={"poll_source"}` never returns a report job; `exclude={"poll_source"}` never returns a poll job.
  - `test_model_preloaded_at_start`: monkeypatch `get_category_model` to count calls; start `run_forever` with an empty queue and stop it after one loop -> called once; with `category_model_enabled=False` -> not called; a loader that raises -> worker still runs.
  - `test_database_down_backs_off_and_logs_once`: `run_once` raising `OSError` 10 times then succeeding (monkeypatched, with the wait patched to record durations) -> waits grow (2, 4, 8 ... capped at `worker_max_backoff_s`), exactly one log record with a traceback, a "recovered" info line at the end.
  - `test_demo_start_caps_big_logs`: a 6 MB `worker.log` in a temp logs folder -> after the log-preparing helper runs, `worker.log` is empty or small and `worker.log.1` holds the old content; a small log is left alone.
  - `test_background_tasks_tidied_after_48h`: pending GDELT task 49 h old -> closed (`acknowledge`, decided_by `system`, note "auto-closed: background item older than 48 h"), reopenable; GDELT 47 h -> kept; community 49 h -> kept.
  - `test_background_filter`: `background=only` lists only GDELT/NASA tasks, `exclude` none of them, `bad` -> 422.
  - `test_samples_fill_the_public_map`: with show-at-once on, `mock_seed.seed(..., with_incidents=True)` then draining the worker -> `/v1/alerts` (MOCK_MODE on) has at least one `unverified_report` and one `moderated_incident`.
- [ ] **Step 2: Run** `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q tests/test_worker_lanes.py tests/test_review_background.py` -> FAIL.
- [ ] **Step 3: Implement.** Lanes: one `asyncio` task per lane sharing the stop event; each lane claims with its filter. Poll time limit: `asyncio.wait_for(handler(...), settings.poll_time_limit_s)` for `poll_source` only; on timeout mark the job failed (no extra retry: the next scheduled poll comes anyway) and log one warning. Back-off: per lane, doubling from `worker_poll_seconds` to `worker_max_backoff_s`; first failure `log.exception`, later identical failures one `log.warning` line at most every 5 minutes; `log.info("... recovered after N s")`. Log cap: `demo._prepare_log(path, max_bytes=5_000_000)` called before spawning the API and the worker. Tidy: in the existing housekeeping block. If samples do not fill the map, add GPS points to the MOCK text samples (ruling).
- [ ] **Step 4: Run** -> PASS; full suite. Restart the demo (`demo stop`/`demo start`) and check `demo check` and the worker log ("Category model ready").
- [ ] **Step 5: Commit** `"Part E Task 0: reports never wait behind feed polls; model pre-loaded; background tab + 48 h tidy; no log flood"`.

### Task 1: Sender summary endpoint (admin)

**Files:**
- Create: `src/cheqworld/review/senders.py`
- Modify: `src/cheqworld/api/routes_moderation.py` (route)
- Test: `tests/test_sender_summary.py`

**Interfaces:**
- Produces: `async sender_summary(conn, event_id: str, days: int = 30) -> dict | None` returning `{"reports": int, "rejected": {"fake": n, "abusive": n, "outside_area": n, "old": n, "duplicate": n, "other": n, "no_reason": n}, "confirmed": int, "held_now": int, "blocked_until": datetime | None, "days": 30}` (None for unknown event or non-community event); route `GET /v1/events/{event_id}/sender` (AdminActor) -> 200 dict / 404.

- [ ] **Step 1: Failing tests:** same IP sends 3 reports; 1 rejected `fake`, 1 confirmed (create_incident) -> summary `reports == 3`, `rejected["fake"] == 1`, `confirmed == 1`; another sender's reports not counted; blocked sender (`POST /v1/reports/{id}/block-sender`) -> `blocked_until` set; response JSON contains no `sender_hash`, no `10.0.0.` string; moderator (non-admin) token -> 403; no login -> 401; unknown event -> 404; official (SACHET mock) event -> 404.
- [ ] **Step 2: Run** `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q tests/test_sender_summary.py` -> FAIL.
- [ ] **Step 3: Implement** (join events -> raw_items -> report_senders by hash; count by `reject_reason`, `review_decision`; held = pending tasks with a `held_` reason; blocked from `blocked_senders`).
- [ ] **Step 4: Run** -> PASS; full suite.
- [ ] **Step 5: Commit** `"Part E: sender summary for the moderator detail screen (admin)"`.

### Task 2: Report trace endpoint ("Behind the scenes")

**Files:**
- Create: `src/cheqworld/review/trace.py`
- Modify: `src/cheqworld/api/routes_moderation.py` (route)
- Test: `tests/test_report_trace.py`

**Interfaces:**
- Produces: `async build_trace(conn, settings, report_id: str) -> dict | None` returning `{"report_id", "event_id": str | None, "processing": bool, "steps": [{"key": str, "ok": bool | None, "title": str, "detail": str}]}`; route `GET /v1/reports/{report_id}/trace` (ModeratorActor) -> 200 / 404.
- Step keys in this order (a step is left out when it does not apply, e.g. no file): `saved`, `files_read`, `language`, `timing`, `hazard`, `place`, `filter`, `duplicate`, `severity`, `shown`, `push`. `ok`: True = passed / done, False = stopped here (e.g. held, outside Uttarakhand, no push), None = information.
- Detail wording examples (English only; this is a moderator tool): hazard `"landslide (keyword rules) - AI agrees 0.94"`; filter `"held: abuse - 'chutiya'"` / `"flagged: please check - 'sikh'"` / `"passed all checks"`; shown `"on the map as UNVERIFIED (group of 2 reports)"` / `"not shown: held for the moderator"`; push `"no push: fast alerts are switched off"` / `"no push: needs a second person (fire)"` / `"pushed at 10:42 to Chamoli"`.

- [ ] **Step 1: Failing tests** (show-at-once on): clean GPS landslide -> steps `saved, language, timing, hazard, place, filter, duplicate, severity, shown, push` in order; `filter.ok is True`; `shown.ok is True` and detail mentions `UNVERIFIED`; `push.ok is False` with "switched off" (fast alerts off). Abusive report -> `filter.ok is False` and detail contains the matched word; `shown.ok is False`. Second report of the same event -> `duplicate` or same-event detail mentions the other report and `shown` says group of 2. Photo report (OCR fixture used in `tests/test_ocr*.py`) -> `files_read` step present with "OCR". Report outside Uttarakhand -> `place.ok is False`. Not yet processed (submit without draining the worker) -> 200, `processing is True`, steps == [`saved`]. Reporter text `<img src=x onerror=alert(1)>` appears unchanged inside a JSON string (never transformed). Unknown id -> 404; no login -> 401.
- [ ] **Step 2: Run** -> FAIL.
- [ ] **Step 3: Implement** from stored data only: `raw_items` (+ media extraction), `events` (language, timing, categories + `extra.category_model_scores`, location, duplicate, `extra.possible_same_events`, review reasons, severity via `alerts.severity.suggest_for_report`), `fast_alert_events`/`fast_alerts` (group, pushed), `notifications` (pushes), settings switches. No writes.
- [ ] **Step 4: Run** -> PASS; full suite.
- [ ] **Step 5: Commit** `"Part E: report trace - what the backend did with a report, step by step"`.

### Task 3: Moderator page `/moderator`

**Files:**
- Create: `src/cheqworld/web/__init__.py`, `src/cheqworld/web/moderator.html`, `src/cheqworld/api/routes_pages.py` (serves `/moderator` and, in Task 4, `/demo`; shared `_page(name)` cache and security headers)
- Modify: `src/cheqworld/main.py` (include `routes_pages`)
- Test: `tests/test_pages.py`

**Interfaces:**
- Consumes: Task 1 `GET /v1/events/{id}/sender`; existing `/v1/auth/*`, `/v1/review/unverified*`, `/v1/review/tasks*`, `/v1/events/{id}`, `/v1/events/{id}/media/{i}`, `/v1/incidents/{id}/updates`, `/v1/reports/{report_id}/block-sender`.
- Produces: `routes_pages.SECURITY_HEADERS: dict[str, str]` and `page_response(name: str) -> HTMLResponse` reused by Task 4.

- [ ] **Step 1: Failing tests:** `GET /moderator` -> 200, `text/html`, headers `Cache-Control: no-store`, `X-Frame-Options: DENY`, `Content-Security-Policy` containing `default-src 'self'` and `cdnjs.cloudflare.com`; page contains no data (no report text from the DB after a report is posted); page text contains `/v1/auth/login`, `/v1/review/unverified`, `held=only`, `flagged=only`, `background=only`, `/release`, `/v1/events/`, `/sender`, `reject_reason`; page has **no** `innerHTML`, no `localStorage`, no `sessionStorage`, no `document.cookie`; contains `status === 401` handling and `409`; not in the OpenAPI schema (`include_in_schema=False`).
- [ ] **Step 2: Run** -> FAIL.
- [ ] **Step 3: Implement** the page per spec section 1: login; tabs Alerts / Held / Flagged / Other / Background (Other = `GET /v1/review/tasks?background=exclude` minus tasks whose event is in a group, minus held; Background = `background=only`), counts, refresh every 15 s; alert cards (severity colour, place, people count, age, pushed badge, flag note from member reasons), actions Confirm (basis chips from the 4 basis codes, optional note, severity select) / Reject (reason select) / Hide-Show text / Add update / Open; held and other cards: Release / Reject with reason / Create incident / Acknowledge / Open; detail screen: original text + media (fetch with token -> blob URL for img / audio / download), machine-read text per attachment with its extraction method, categories with "suggested by AI" for `method == "model"`, reasons in plain words with the matched word, map with exact point (Leaflet), district / place / accuracy, sender summary + Block (admin). One `api(path, opts)` helper adds the token, handles 401 (logout to login form) and shows `detail` for 4xx. Light/dark, 360 px friendly.
- [ ] **Step 4: Run** -> PASS; full suite. Then open `http://127.0.0.1:8000/moderator` on the running demo (restart API on the branch only after `demo check` shows migration 0011), log in, and check each tab and action on a sample report (`demo load-samples`); note anything broken in the ledger and fix it test-first where the API is involved.
- [ ] **Step 5: Commit** `"Part E: moderator page (alerts first, held, flagged, other, detail)"`.

### Task 4: Demo page `/demo`

**Files:**
- Create: `src/cheqworld/web/demo.html`
- Modify: `src/cheqworld/api/routes_pages.py` (`/demo`)
- Test: `tests/test_pages.py`

**Interfaces:**
- Consumes: Task 2 `GET /v1/reports/{id}/trace`; Task 3 `page_response`, `SECURITY_HEADERS`; public `/v1/alerts?lang=`, `/v1/alerts/{id}?lang=`, `POST /v1/reports`, `/v1/reports/{id}`, `/v1/risk/districts`.

- [ ] **Step 1: Failing tests:** `GET /demo` -> 200 with the same security headers (CSP also allows `*.tile.openstreetmap.org` images); page contains `/v1/alerts`, `lang=`, `/v1/reports`, `/trace`, `leaflet` with a pinned version `1.9.4` from `cdnjs.cloudflare.com` (with `integrity=`), the OpenStreetMap attribution text `OpenStreetMap contributors`, `message_hi`; no `innerHTML` / `localStorage` / `sessionStorage` / `document.cookie`; trace calls appear only behind a login check (page text contains the login form id and the trace fetch is inside a function guarded by `if (!token)`).
- [ ] **Step 2: Run** -> FAIL.
- [ ] **Step 3: Implement** per spec section 2: map centred on Uttarakhand with pins (colour by severity, dashed ring for UNVERIFIED with `radius_m`), list with label, title, severity, risk bar (band colour) + number + reasons, topic filter, refresh every 5 s; report form (type, text, file, "use my location" via the browser or tap on map, accuracy) showing `message` / `message_hi` by language; alert page panel with description and timeline; Hindi / English switch (`lang`); "Behind the scenes" panel: optional moderator login on the page, after a report is sent polls the trace every 2 s until `processing` is false (max 60 s), ticks / crosses / info dots per step. Notice text from the API always shown.
- [ ] **Step 4: Run** -> PASS; full suite. Then open `http://127.0.0.1:8000/demo`, send one report of each kind from the demo script and check the map, list, alert page, language switch and trace.
- [ ] **Step 5: Commit** `"Part E: public demo page with map, report form, alert page, Hindi/English and Behind the scenes"`.

### Task 5: Demo script and docs

**Files:**
- Create: `docs/DEMO_SCRIPT.md`
- Modify: `docs/DEMO.md` (links to the two pages), `docs/API.md` (two endpoints), `docs/FRONTEND_GUIDE.md` (4.2 note: sender summary + trace exist; the moderator page is built), `docs/DECISIONS.md` (Part E pages, local moderators moved to December), `docs/openapi.json`, `src/cheqworld/demo.py` (`demo check` prints the page links)
- Test: `tests/test_demo.py`, `tests/test_config.py` (openapi up to date)

- [ ] **Step 1: Failing test:** `demo check` output (or its `settings_checks`/link list) contains `http://127.0.0.1:8000/moderator` and `http://127.0.0.1:8000/demo`.
- [ ] **Step 2: Run** -> FAIL. **Step 3: Implement**; write `DEMO_SCRIPT.md`: 10-minute order (progress page -> /monitor -> /demo: clean landslide, rude emergency, "Sikh pilgrims stuck…", photo with Hindi text, voice note, dam hoax, 2nd person same event -> /moderator: confirm -> /demo shows Verified + timeline -> route + district risk), each with exact text to type, expected result and what to say; plus reset steps (`demo remove-samples`, reject test reports). Regenerate openapi.
- [ ] **Step 4: Run** -> PASS; ruff + full suite.
- [ ] **Step 5: Commit** `"Part E: demo script, docs, page links in demo check"`.

After Task 5: fresh whole-branch reviewer (base = `main` at branch start), fix Critical/Important test-first, then ask Omar to merge; after merge restart the demo, bundle, push, Drive, update progress page + frontend guide page.
