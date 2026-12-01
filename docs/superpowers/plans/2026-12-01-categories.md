# Categories (multiple, moderator-set, model accuracy) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The moderator sees, filters and sets (several) categories on every card; the AI model's own pick is kept and its accuracy against the moderator's decisions is shown.

**Architecture:** One rules module (`alerts/categories.py`) orders/checks lists and builds the public category list; UNVERIFIED groups store their list (migration 0013); moderator APIs carry `categories` + `model_pick`; the confirm/change endpoints store the moderator's list; the page builds chips, a topic filter and one picker from `GET /v1/categories`; `/monitor` shows model accuracy.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy Core, Alembic, PostgreSQL; plain JS page; pytest (+ jsc/Node page tests).

**Spec:** `docs/superpowers/specs/2026-12-01-categories-design.md`

## Global Constraints
- Leading category = `alerts.severity.main_category(rules, ids)` (most serious, ties keep order); `other` (taxonomy.fallback) only when alone; max 4 per item (`MAX_CATEGORIES = 4`).
- Category names: `rules.fast_alerts["hazard_names"]` (EN/HI); topics: `taxonomy.topics`; levels: `rules.severity["defaults"]`.
- Errors in plain English: "Choose at least one category", "At most 4 categories", "Unknown category 'x'" (HTTP 422).
- Model threshold for pre-ticks unchanged: `settings.category_model_threshold` (0.9).
- No hard-coded category list in the page; MOCK only in MOCK_MODE; no HTML from data on pages.
- Migration 0013 only adds columns (nullable / defaulted); back up the demo DB before applying it.

## Review Focus
- A group whose categories a moderator set must never be changed by a later report or the push gate — Task 2 test.
- A confirm that reuses an existing incident must store the moderator's categories (today ignored) — Task 3 test.
- Every report of a confirmed group gets the moderator's categories in `evaluation_examples` — Task 3 test.
- A typed incident title survives a category change; a system title is rewritten — Task 3 test.
- Reports from before the change (no `category_model_top`) show no model pick and are left out of the accuracy numbers — Task 4 test.

---

### Task 1: Category rules + public list + leading title
**Files:** Create `src/cheqworld/alerts/categories.py`; modify `src/cheqworld/review/service.py` (`default_title`), `src/cheqworld/api/routes_public.py`. Test: `tests/test_categories.py`.
**Produces:**
- `MAX_CATEGORIES = 4`
- `order_categories(rules, taxonomy, ids: list[str]) -> list[str]`
- `check_categories(taxonomy, ids: list[str] | None) -> list[str] | None` (None passes through; raises `CategoryError(ValueError)` with the plain messages)
- `category_list(rules, taxonomy) -> dict` = `{topics: [{id, names}], categories: [{id, topic, names, level}], fallback, max_per_item}`
- `topics_of(taxonomy, ids) -> set[str]`
- `GET /v1/categories` (public).
- [ ] Tests: `test_order_puts_the_most_serious_first` (`["road_blockage","landslide"]` → `["landslide","road_blockage"]`); `test_other_only_when_alone` (`["other","fire"]` → `["fire"]`, `["other"]` → `["other"]`); `test_duplicates_dropped`; `test_check_rejects_empty_unknown_and_too_many`; `test_category_list_has_every_category_with_both_names` (18 incl. other, every topic id valid, `level` from defaults); `test_public_categories_endpoint` (200 without login, same body); `test_default_title_uses_the_leading_category` (`default_title(rules, ["road_blockage","landslide"], "Kimoli")` starts with "Landslide").
- [ ] RED → implement → GREEN → commit.

### Task 2: Groups keep a list (migration 0013) + who may change it
**Files:** Create `migrations/versions/0013_categories.py`; modify `src/cheqworld/db/tables.py`, `src/cheqworld/fast_alerts/groups.py`, `src/cheqworld/fast_alerts/gate.py`, `src/cheqworld/fast_alerts/followup.py`, `src/cheqworld/notifications/deliver.py` (only if it rebuilds the hazard text), `src/cheqworld/fast_alerts/display.py`, `src/cheqworld/alerts/service.py` (topic filter). Test: `tests/test_group_categories.py`.
**Consumes:** Task 1 helpers. **Produces:** columns `fast_alerts.categories text[] NULL`, `categories_by_moderator bool NOT NULL DEFAULT false`, `pushed_hazard text NULL`; `group_categories(row) -> list[str]` (NULL → `[hazard]`).
- [ ] Tests: `test_new_group_keeps_the_reports_categories` (report "landslide blocked the road" → `["landslide","road_blockage"]`, hazard landslide); `test_joining_reports_add_up_until_a_moderator_sets_them` (road-blocked report then landslide report → categories both, hazard landslide, public item title says Landslide); `test_moderator_set_categories_never_change_by_themselves` (flag true → a joining report adds nothing, hazard unchanged); `test_at_most_four_least_serious_drop_off`; `test_reporter_topic_kept_for_other_only_groups`; `test_public_topic_filter_matches_any_category` (group landslide+road_blockage appears for `topic=traffic` and `topic=land`; incident with categories likewise); `test_followups_name_the_hazard_people_were_warned_about` (pushed group: pushed_hazard set; after hazard changed, CANCELLED text uses pushed_hazard); `test_gate_never_rewrites_moderator_categories`; migration test added to `tests/test_db_migrations.py` pattern (upgrade adds the 3 columns).
- [ ] RED → implement → GREEN (+ `tests/test_unverified_groups.py tests/test_fast_alert_*.py tests/test_db_migrations.py`) → commit.

### Task 3: Moderator APIs carry, confirm and change categories
**Files:** `src/cheqworld/review/unverified.py`, `src/cheqworld/review/service.py`, `src/cheqworld/review/now.py`, `src/cheqworld/api/routes_moderation.py`; helper `category_facts(conn, rules, event_ids) -> dict[event_id, dict]` in `src/cheqworld/review/categories.py` (`categories` ordered, `model_pick` placeholder None until Task 4). Test: `tests/test_moderator_categories.py`.
**Produces:** `categories` on `/v1/review/tasks` (both modes), `/v1/review/unverified`, `/v1/review/now` cards, `/v1/review/live`; `POST /v1/review/unverified/{id}/categories {categories}` → group dict; `DetailsIn.categories`.
- [ ] Tests: `test_every_list_carries_categories`; `test_confirm_with_categories_stores_them_ordered` (group + task; public item categories and title follow); `test_confirm_checks_categories` (empty/unknown/5 → 422, nothing written); `test_reused_incident_gets_the_moderator_categories`; `test_every_report_of_the_group_gets_your_categories_in_evaluation`; `test_change_group_categories` (hazard/topic/flag/audit, public title changes, confirmed group → 409, no push row); `test_change_live_alert_categories_keeps_a_typed_title` and `..._rewrites_the_system_title`; `test_change_counts_as_activity` (updated_at moves).
- [ ] RED → implement → GREEN (+ `tests/test_unverified_moderation.py tests/test_confirm_task.py tests/test_needs_me_now.py tests/test_alerts_end.py`) → commit.

### Task 4: The model's own pick + accuracy
**Files:** `src/cheqworld/ingestion/pipeline.py` (`category_model_top`), `src/cheqworld/review/categories.py` (`model_pick`), `src/cheqworld/monitoring/service.py` (`_category_accuracy`), `src/cheqworld/monitoring/page.html`. Test: `tests/test_model_accuracy.py`.
**Produces:** `event.extra["category_model_top"] = [{"label", "score"}]` (3 best of ALL labels); `model_pick = {"label", "score", "ticked": score >= threshold}` on cards (None without a model opinion); snapshot key `category_accuracy = {decided, first_pick_leading, first_pick_any, keywords_leading, unsure}` (all time, non-mock unless MOCK_MODE).
- [ ] Tests (fake model like `AgreeingModel` in conftest): `test_intake_keeps_the_models_top_three`; `test_model_pick_on_cards`; `test_accuracy_counts_only_confirmed_reports_with_a_model_opinion` (one right, one wrong, one rejected, one old without top → decided 2, first_pick_leading 1); `test_monitor_page_shows_the_accuracy_box` (page contains the section id).
- [ ] RED → implement → GREEN (+ `tests/test_monitoring.py tests/test_category_model.py`) → commit.

### Task 5: Moderator page
**Files:** `src/cheqworld/web/moderator.html`. Tests: `tests/test_moderator_page_js.py`, `tests/test_pages.py`.
**Consumes:** `GET /v1/categories`; `categories` + `model_pick` on cards; `POST /v1/review/unverified/{id}/categories`; `POST /v1/incidents/{id}/details` `{categories}`; confirm endpoints `categories`.
**Produces (page):** `catNames` map, `categoryChips(item)`, `topicCounts(items)`, `matchesTopic(item, topic)`, `categoryPicker(selected, modelPick)` (returns `{node, value(): string[]}`), `changeCategoryForm(kind, id, current, modelPick)`; filter row `#topics`; state `topicFilter` in `shownKey`.
- [ ] JS tests: `test_chips_put_the_leading_category_first`; `test_topic_filter_matches_any_category_and_counts`; `test_picker_pre_ticks_and_refuses_a_fifth`; `test_picker_says_which_one_leads`; `test_group_confirm_sends_the_ticked_categories`; `test_task_confirm_sends_the_ticked_categories`; `test_change_category_posts_to_the_right_endpoint` (group vs live alert); `test_model_pick_shown_with_percent_and_unticked_when_unsure`. Page test: `/v1/categories` loaded after login, `id="topics"` present.
- [ ] RED → implement → GREEN (all page tests) → commit.

### Task 6: Docs + full checks
**Files:** `docs/FRONTEND_GUIDE.md`, `docs/API.md`, `docs/openapi.json` (export), `docs/DECISIONS.md`, `docs/DEMO_SCRIPT.md`, `docs/MODELS.md`.
- [ ] Write docs; `uv run cheqworld export-openapi`; `uv run ruff check .` + `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q` → 0 failed, 0 skipped; commit.
