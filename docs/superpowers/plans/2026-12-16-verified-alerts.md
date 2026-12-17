# Verified and Non-verified alerts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Official feeds and 2-source agreement are Verified on the map at once; people's reports,
fires, news and GDACS are UNVERIFIED until the moderator confirms; the moderator page shows two
sections, "Non-verified alerts" and "Verified alerts".

**Architecture:** Verification is worked out when the map is built (no migration): a config list of
verified sources, plus one SQL helper that finds a 2nd feed source nearby. The pipeline stops making
review tasks for verified sources; the review list hides their old pending tasks. The moderator
page regroups the lists it already fetches.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy Core async, PostGIS (`ST_DWithin` on geography),
plain JS page tested with jsc.

**Spec:** `docs/superpowers/specs/2026-12-16-verified-alerts-design.md`

## Global Constraints
- Verified sources (config, not code): `imd_district_warning`, `sachet`, `usgs_earthquakes`, `emsc_earthquakes`.
- Two sources agree = a different feed source (never `user_report`), a shared category, within 10 km, received within 24 h. Satellite fire with no category counts as `fire`.
- People's reports become verified only by a moderator decision.
- Official labels keep "a warning, not confirmation of damage"; satellite labels keep "satellite detection".
- Every public text in English and Hindi. Never call anything "safe".
- `verification` values: `verified` | `unverified`; `verified_by`: `official_source` | `two_sources` | `moderator` | null.
- No migration. Full suite `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q` 0 failed 0 skipped, ruff clean.

## Review Focus
- A feed item with no point (no location) can never be corroborated and must not crash the helper.
- Two items from the SAME source (two FIRMS hotspots 1 km apart) must NOT verify each other.
- A taken-down (rejected) item or a sample item in live mode must not corroborate anything.
- An old pending task of a verified source must leave the list but its pin must stay on the map (hidden, not closed).
- The moderator page with `suggestions` missing `verified` (old API answer) treats the item as Non-verified, not Verified.

---

### Task 1: Config + no review task for verified sources

**Files:**
- Modify: `config/alert_rules.yaml` (new `verification` block), `src/cheqworld/config_files.py` (AlertRules property), `src/cheqworld/ingestion/pipeline.py:351`
- Test: `tests/test_verified_alerts.py` (new)

**Interfaces:**
- Produces: `AlertRules.verification -> dict` with keys `verified_sources: list[str]`, `two_sources: {radius_km: 10, window_hours: 24}`, `labels: {official_source|earthquake|two_sources|moderator|unverified_fire|unverified_news|unverified_disaster: {en, hi}}` (labels take `{source_name}` / `{sources}`).
- Produces: `is_verified_source(rules: AlertRules, source_id: str) -> bool` in `src/cheqworld/alerts/verification.py` (new module; later tasks add to it).

- [ ] **Step 1: Failing tests** — `test_verified_source_list_from_config` (`is_verified_source(rules,"imd_district_warning")` True, `"nasa_firms"` False, `"gdelt"` False); `test_pipeline_makes_no_task_for_a_verified_source` (ingest an IMD-style raw item that has a review reason, e.g. temporal_inconsistency → `event.review.task_id is None`, no row in `review_tasks`, event still has `review_required` reasons recorded in audit); `test_pipeline_still_makes_a_task_for_gdacs`.
- [ ] **Step 2:** run, expect FAIL (module missing).
- [ ] **Step 3:** add config + module; in pipeline create the task only when `review.required and not is_verified_source(rules, raw.source.id)` (rules from `load_alert_rules(s.config_dir)`).
- [ ] **Step 4:** run the file, PASS; run `tests/test_pipeline*.py tests/test_ingestion*.py`.
- [ ] **Step 5:** commit "verified sources: no review task".

### Task 2: Verification on public items + the 2-source check

**Files:**
- Modify: `src/cheqworld/alerts/verification.py`, `src/cheqworld/alerts/items.py` (`suggestion_item`, `incident_item`, UNVERIFIED group items), `src/cheqworld/alerts/service.py` (`current_alerts`), `src/cheqworld/alerts/page.py:143`, `src/cheqworld/geo/routing.py:135`
- Test: `tests/test_verified_alerts.py`

**Interfaces:**
- Produces: `async corroborating_sources(conn, settings, rules, events: list[Event]) -> dict[str, list[str]]` — event id → sorted other source NAMES; only for events whose source is not verified; one query per call (`ST_DWithin(a.location, b.location, radius_m)`, `abs(received_at diff) <= window`, `b.source_id <> a.source_id`, `b.source_type <> 'user_report'`, `b.review_decision IS DISTINCT FROM 'reject'`, mock clause, both locations not null); categories compared in Python (`hazards_of(ev)`: labels minus taxonomy fallback; satellite → `{"fire"}`).
- Produces: `suggestion_item(ev, rules, taxonomy, lang, corroborated_by: list[str] | None = None)` adds `verification`, `verified_by`, `corroborated_by` (list, may be empty); label from `rules.verification["labels"]`: verified official → `official_source`, verified quake → `earthquake`, corroborated → `two_sources` (`{sources}` = "NASA FIRMS, GDELT"), else the unverified label of its kind. `risk(..., verified=<is verified>)`.
- Incidents: `verification="verified"`, `verified_by="moderator"`. UNVERIFIED groups: `verification="unverified"`, `verified_by=None`.

- [ ] **Step 1: Failing tests** — `test_imd_item_is_verified_official` (label starts "VERIFIED", contains "not confirmation of damage", HI label present); `test_usgs_quake_is_verified`; `test_firms_fire_alone_is_unverified`; `test_fire_plus_news_within_10km_is_verified_two_sources` (`corroborated_by == ["GDELT"]` or the source name; also the news item names FIRMS); `test_two_firms_fires_do_not_verify_each_other`; `test_fire_and_news_15km_apart_stay_unverified`; `test_fire_and_news_30h_apart_stay_unverified`; `test_rejected_item_does_not_corroborate`; `test_item_without_point_is_unverified_without_error`; `test_people_report_near_a_fire_does_not_verify_it`; `test_feed_incident_and_group_carry_verification` (via `current_alerts`).
- [ ] **Step 2:** run, FAIL.
- [ ] **Step 3:** implement; `current_alerts` calls `corroborating_sources` once for the loaded events and passes each list; `page.py` and `geo/routing.py` call it for their single event.
- [ ] **Step 4:** PASS; run `tests/test_alert*.py tests/test_api_suggestions*.py tests/test_journey*.py` and fix label assertions that changed on purpose (old "API suggestion:" wording).
- [ ] **Step 5:** commit "verified / unverified on every public item".

### Task 3: Review API — verified fields, verified tasks leave the list

**Files:**
- Modify: `src/cheqworld/review/suggestions.py` (`list_suggestions`), `src/cheqworld/fast_alerts/queue_tools.py` (new `verified_clause`), `src/cheqworld/review/now.py:39`, `src/cheqworld/api/routes_moderation.py:200` (task list `background=exclude` also drops verified tasks)
- Test: `tests/test_verified_alerts.py`

**Interfaces:**
- Consumes: `corroborating_sources`, `suggestion_item(..., corroborated_by=)`.
- Produces: suggestion rows gain `verified: bool`, `verified_by`, `corroborated_by: list[str]`, `label` (the new one).
- Produces: `verified_clause(rules) -> ColumnElement` — SQL: the task's event came from a verified source.

- [ ] **Step 1: Failing tests** — `test_suggestions_say_verified_and_by_whom`; `test_needs_me_now_hides_pending_task_of_imd` (old pending IMD task not in the list, task status still `pending`, IMD pin still in `current_alerts`); `test_needs_me_now_keeps_gdacs_task`; `test_confirm_still_works_on_a_verified_item` (confirm → incident with `verified_by="moderator"`).
- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** PASS + `tests/test_review*.py tests/test_needs_me_now*.py`.
- [ ] **Step 5:** commit "review list: verified items need no check".

### Task 4: Moderator page — Non-verified alerts | Verified alerts | Closed

**Files:**
- Modify: `src/cheqworld/web/moderator.html` (tabs, `HELP`, `EMPTY`, `view`, counts, `render`; replace `mapList`/`mapLabel` with `unverifiedList()`, `verifiedList()`, `stateLabel(it)`)
- Test: `tests/test_moderator_tabs_js.py` (rewrite the map-tab test; keep the others passing)

**Interfaces:**
- Consumes: suggestion rows with `verified`, `verified_by`, `corroborated_by`, `task_id`.
- Tabs: `data-tab="check"` text "Non-verified alerts" (count `c-check`), `data-tab="verified"` "Verified alerts" (count `c-verified`), `closed`. The "On the map" tab goes (its items now sit in the two tabs).
- `unverifiedList()` = `data.now` items whose task id is not a verified suggestion's `task_id`, then Non-verified suggestions (`!x.verified`, missing = false) not already in `data.now` by `task_id`: shown first, then not shown. Bulk "Close old items…" box on this tab.
- `verifiedList()` = verified suggestions (shown first) then `data.confirmed` (live incidents).
- `stateLabel(it)`: "UNVERIFIED on the map" (active group / shown non-verified suggestion), "Not on the map" (hidden suggestion), "VERIFIED - official" / "VERIFIED - 2 sources" / "VERIFIED - confirmed by you" (live incident).

- [ ] **Step 1: Failing tests** — `test_two_sections_split_by_verified` (order + labels with DATA holding one IMD verified, one FIRMS unverified, one fire with `verified_by:"two_sources"`, one live incident, one now task); `test_verified_task_is_not_listed_twice`; `test_missing_verified_flag_means_non_verified`; update `test_counts_and_closed_list_fetched_only_while_open` for `c-verified`.
- [ ] **Step 2:** FAIL. **Step 3:** implement (HELP: Non-verified = "Reports from people and feeds that need a second look. On the map as UNVERIFIED until you confirm or reject."; Verified = "Official warnings, measured earthquakes, items confirmed by two sources and alerts you confirmed. On the map now. You can update or take any of them down.").
- [ ] **Step 4:** PASS `tests/test_moderator_*_js.py tests/test_pages.py`.
- [ ] **Step 5:** commit "moderator page: Verified / Non-verified alerts".

### Task 5: Routing weight + docs

**Files:**
- Modify: `config/routing.yaml` (`fewer_hazards.verified_factor: 1.5`), `src/cheqworld/config_files.py` (`FewerHazardsRules.verified_factor: float = 1.0`), `src/cheqworld/journeys/hazards.py` (`Hazard.verified: bool` from `item["verification"] == "verified"`), `src/cheqworld/journeys/service.py` (`_weight` × `verified_factor` for verified feed items, not for `moderated_incident`)
- Docs: `CLAUDE.md` hard rule 1 + moderator page line, `docs/DECISIONS.md`, `docs/FRONTEND_GUIDE.md`, `docs/API.md`, `docs/DEMO_SCRIPT.md`, `docs/PROJECT_STATUS.md`, `docs/openapi.json` (`uv run cheqworld export-openapi`)
- Test: `tests/test_journey_rules.py`

- [ ] **Step 1: Failing test** — `test_verified_feed_item_weighs_more` (same satellite_fire hazard, verified → weight 1.5, unverified → 1.0; moderated_incident unchanged 3).
- [ ] **Step 2:** FAIL. **Step 3:** implement + docs. **Step 4:** ruff + full suite 0 failed 0 skipped.
- [ ] **Step 5:** commit "routing: verified items weigh more; docs".
