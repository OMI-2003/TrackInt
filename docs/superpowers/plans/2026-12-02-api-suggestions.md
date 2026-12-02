# API Suggestions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every permitted API item inside Uttarakhand shows at once on the public map as an "API suggestion" for 24 h (official warnings until their expiry); the moderator can Confirm, Take down or Update it.

**Architecture:** `displayable_feed_filter` (alerts/service.py) becomes the suggestion rule (one SQL condition used by the feed, the alert page, route hazards and "Behind the scenes"); `suggestion_item` (alerts/items.py) builds the public pin; `review/suggestions.py` holds the moderator list and the three actions; pages draw and control them. No migration (moderator edits in `events.extra.suggestion`).

**Tech Stack:** FastAPI, SQLAlchemy Core, PostgreSQL; plain JS pages; pytest (+ jsc page tests).

**Spec:** `docs/superpowers/specs/2026-12-02-api-suggestions-design.md`

## Global Constraints
- `config/alert_rules.yaml` → `api_suggestions: {hide_after_hours: 24, news_max_severity: moderate, labels: {official_warning|satellite_fire|earthquake|news: {en, hi}}}`; version `2026.12-r6`.
- Sources: raw item source types `official_agency` (official_warning), `satellite` (satellite_fire), `recognized_org` (earthquake), `publisher` (news); only `settings.permitted_source_ids`.
- Public kind `api_suggestion` (`AlertKind.API_SUGGESTION`), field `source_kind`.
- Never: outside Uttarakhand, POST timing, news without exactly one place (`location_quality = approximate` + point), news article words in public text, push for suggestions.
- Severity: official `for_cap`, fire `for_satellite`, quake `for_earthquake(magnitude)` (existing config), news `suggest_for_report` on its categories capped at `news_max_severity`; moderator Update wins.
- District risk code unchanged.

## Review Focus
- A news item mentioning two places (ambiguous) or none never shows — Task 1 test.
- An official warning older than 24 h but not expired stays; one expired leaves — Task 1 test.
- A fire a moderator acknowledged or rejected leaves at once; one confirmed is replaced by its incident (no double pin) — Task 1 test.
- A moderator Update to news never brings back the article's words (summary is the moderator's text only) — Task 3 test.
- Take down on an item without a review task still works — Task 3 test.

---

### Task 1: Which items are suggestions (the SQL rule)
**Files:** `config/alert_rules.yaml`, `src/cheqworld/config_files.py` (`api_suggestions` property), `src/cheqworld/alerts/service.py` (`displayable_feed_filter`, `_feed_reason`/`_late_feed_reason` wording), `src/cheqworld/core/enums.py`. Test: `tests/test_api_suggestions.py`.
**Produces:** `displayable_feed_filter(settings, rules)` = suggestion rule; `SUGGESTION_SOURCE_KINDS = {"official_agency": "official_warning", "satellite": "satellite_fire", "recognized_org": "earthquake", "publisher": "news"}`.
- [ ] Tests (ingest helpers from `tests/test_feed_part_a.py` / `test_review_background.py`, `SOURCES_USE_PERMITTED` incl. gdelt): `test_fire_inside_shows_before_review` (review task pending, still in /v1/alerts); `test_fire_leaves_after_24_hours`; `test_news_with_one_place_shows_with_unclear_time`; `test_news_with_two_places_or_none_never_shows`; `test_news_past_never_shows`; `test_official_warning_stays_until_its_expiry` (received 30 h ago, expires tomorrow → shown; expired → not); `test_moderator_close_removes_it_and_confirm_replaces_it` (reject/acknowledge → gone; confirm → only the incident); `test_not_permitted_source_never_shows`; `test_quake_inside_shows`.
- [ ] RED → implement → GREEN (+ `tests/test_feed_part_a.py tests/test_cap.py tests/test_report_trace.py tests/test_routing.py` updated where they assumed fires wait for review) → commit.

### Task 2: The public pin
**Files:** `src/cheqworld/alerts/items.py` (`suggestion_item(ev, rules, taxonomy, lang) -> dict` replacing `event_item`), `src/cheqworld/alerts/service.py`, `src/cheqworld/alerts/page.py`, `src/cheqworld/geo/routing.py` (hazard kind). Test: `tests/test_api_suggestions.py`.
**Produces:** item keys: everything `event_item` had + `kind: "api_suggestion"`, `source_kind`, `ends_at` (official: expires_at; else received + 24 h), `updated_by_moderator`; title: official/quake as today, fire/news `default_title(categories, place)` ("Fire near X"); label from `api_suggestions.labels` (news + UNCLEAR adds "time not clear").
- [ ] Tests: `test_pin_has_kind_source_label_and_end_time` (each source_kind; EN + HI label); `test_news_title_is_system_made_never_the_article`; `test_severity_rules` (quake 5.2 → for_earthquake, news capped moderate); `test_alert_page_works_for_a_suggestion`; `test_moderator_update_shows_on_the_pin` (extra.suggestion title/summary/severity/categories used, `updated_by_moderator` true).
- [ ] RED → implement → GREEN (+ `tests/test_alert_page.py tests/test_part_a_config.py tests/test_db_postgis.py` updated for the new kind) → commit.

### Task 3: Moderator list and actions
**Files:** Create `src/cheqworld/review/suggestions.py`; modify `src/cheqworld/api/routes_moderation.py`. Test: `tests/test_suggestion_actions.py`.
**Produces:** `GET /v1/review/suggestions` → `[{event_id, task_id|null, source_kind, source, title, place_name, categories, model_pick, severity, shown: bool, why_not: str|null, ends_at, updated_by_moderator}]` (shown first, newest first; last 24 h + still-shown official); `POST /v1/review/suggestions/{event_id}/confirm` (ConfirmIn) → `{incident_id}`; `.../take-down` `{reason (min 3)}`; `.../update` `{title?, summary?, severity?, categories?}`.
- [ ] Tests: `test_list_shows_every_suggestion_with_why_not`; `test_confirm_makes_a_verified_incident` (also without a task: one is created first); `test_take_down_removes_it_at_once` (task rejected with the reason; audit; no task → still hidden via `extra.suggestion.taken_down`); `test_update_changes_the_pin_and_keeps_it_a_suggestion` (categories checked 1-4 → 422; summary = moderator's words only); `test_actions_need_a_moderator` (401); `test_actions_on_an_outside_or_unknown_item_refused` (404/409).
- [ ] RED → implement → GREEN → commit.

### Task 4: Pages
**Files:** `src/cheqworld/web/moderator.html` (tab "API suggestions" replacing Background: cards with source chip, Confirm (existing confirm form + picker), Take down (reason), Update (title, description, severity, picker), bulk-close box kept), `src/cheqworld/web/demo.html` (hollow square marker per source kind; label class). Tests: `tests/test_moderator_page_js.py`, `tests/test_pages.py`.
- [ ] JS tests: `test_suggestion_card_has_three_actions`; `test_take_down_needs_a_reason`; `test_update_sends_only_changed_fields_and_categories`; page tests: `/v1/review/suggestions` used, `data-tab="suggestions"`, demo draws `api_suggestion` as a square.
- [ ] RED → implement → GREEN → commit.

### Task 5: Docs, demo setting, full checks
**Files:** `docs/FRONTEND_GUIDE.md`, `docs/API.md`, `docs/openapi.json`, `docs/DECISIONS.md`, `docs/DEMO_SCRIPT.md`, `.env.example` (comment: gdelt in SOURCES_USE_PERMITTED shows news suggestions).
- [ ] Docs; export openapi; ruff + full pytest (0 skipped); commit. Demo `.env`: add `gdelt` to `SOURCES_USE_PERMITTED` (Omar's A) without printing the file.
