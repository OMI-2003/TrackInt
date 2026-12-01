# Confirmed Alerts End Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Live confirmed alerts end by moderator (Mark as over / Take down) or after 24 h with no activity, and the map dots are calmer.

**Architecture:** A system function in `review/service.py` run by the worker's hourly housekeeping; a read-only moderator list `GET /v1/review/live`; the moderator page's Confirmed tab shows that list and uses the existing `POST /v1/incidents/{id}/transition`.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy Core, PostgreSQL; plain JS pages; pytest (+ jsc/Node for page JS).

**Spec:** `docs/superpowers/specs/2026-12-01-alerts-end-design.md`

## Global Constraints
- Setting: `config/alert_rules.yaml` → `confirmed_alerts: {end_after_hours_without_activity: 24}`; bump `version` to `"2026.12-r5"`.
- Live = `active_published_incidents(settings)` (published, ACTIVE_STATES, timing PRE/LIVE, mock rule).
- Activity = greatest of `incidents.updated_at`, latest `incident_updates.created_at`, latest `fast_alerts.last_report_at` of groups with this `incident_id`.
- Auto end: state `expired`, actor `system`, reason `"No activity for 24 h: ended by itself"` (hours from the setting), audit action `incident.expired_quietly`, **no push**.
- Hard rules unchanged (no auto-verify, POST never public, public place ~1 km).

## Review Focus
- An incident with a recent public update (but old `updated_at`) must NOT end — test in Task 1.
- A new report joining its confirmed group keeps it alive — test in Task 1 (group `last_report_at`).
- MOCK incidents with MOCK_MODE off are not listed in `/v1/review/live` — test in Task 2.
- A report about an ended incident's place becomes a new UNVERIFIED group (visible), not a silent join — test in Task 2.
- Take down with an empty reason is refused (existing 409 from `check_transition`), the page form requires ≥3 chars — test in Task 3.

---

### Task 1: End quiet incidents by time

**Files:** Modify `config/alert_rules.yaml`, `src/cheqworld/config_files.py` (property), `src/cheqworld/review/service.py`, `src/cheqworld/jobs/worker.py` (hourly block next to `expire_stale`). Test: `tests/test_alerts_end.py`.

**Interfaces — Produces:**
- `AlertRules.confirmed_alerts -> dict[str, Any]`
- `last_activity_expr()` (SQL expression over `t.incidents`) in `review/service.py`, reused by Task 2.
- `async def end_quiet_incidents(conn, settings, rules, now: datetime) -> list[str]` (ids ended).

- [ ] **Step 1: Failing tests** (helpers: `published_incident` from `test_no_past_public`, confirm flow from `test_unverified_moderation`; age rows with SQL `UPDATE ... now() - make_interval(...)`):
  - `test_live_alert_stays_before_24_hours` — updated_at 23.9 h ago → `[]`, still in `/v1/alerts`.
  - `test_quiet_alert_ends_after_24_hours` — 24.1 h → `[id]`; state `expired`; not in `/v1/alerts`; state-change row actor `system` with the reason; audit `incident.expired_quietly`; no `push_notifications` row.
  - `test_a_public_update_keeps_it_alive` — updated_at 30 h ago, an `incident_updates` row 2 h ago → not ended.
  - `test_a_new_report_in_its_group_keeps_it_alive` — confirmed group, incident updated_at 30 h ago, group `last_report_at` 1 h ago → not ended.
  - `test_ended_or_unpublished_incidents_are_left_alone` — resolved / unpublished ones older than 24 h → `[]`, state unchanged.
  - `test_setting_is_read_from_the_rules` — rules copy with 2 h, updated 3 h ago → ended.
- [ ] **Step 2: Run** `CHEQWORLD_REQUIRE_DB=1 uv run pytest tests/test_alerts_end.py -q` → FAIL (no function).
- [ ] **Step 3: Implement** the interfaces; state-change via `repo.insert_state_change(... StateChange(actor_id=SYSTEM_ACTOR.id, actor_role="system", ...))`; worker logs "Ended N confirmed alert(s) after 24 h without activity".
- [ ] **Step 4: Run** → PASS. **Step 5: Commit** "Confirmed alerts end by themselves after 24 h without activity".

### Task 2: Moderator list of live alerts + no silent join to an ended incident

**Files:** Modify `src/cheqworld/api/routes_moderation.py`, `src/cheqworld/review/service.py` (`list_live`), `src/cheqworld/fast_alerts/groups.py` (confirmed-group join). Test: `tests/test_alerts_end.py`.

**Interfaces — Consumes:** `last_activity_expr()`, `AlertRules.confirmed_alerts`. **Produces:** `GET /v1/review/live` (moderator) → list of `{incident_id, title, place_name, severity, state, published_at, last_activity_at, ends_at, group_id, report_count, is_mock}`, newest activity first; `ends_at = last_activity_at + hours`.

- [ ] **Step 1: Failing tests:**
  - `test_live_list_shows_every_live_alert_with_its_end_time` — one grouped (via group confirm) + one without group → both listed; `ends_at - last_activity_at == 24 h`; grouped one has `group_id`, other `None`.
  - `test_live_list_leaves_out_ended_past_and_mock` — resolved, POST, mock (MOCK_MODE off) not listed.
  - `test_live_list_needs_a_moderator` — no login → 401.
  - `test_a_report_after_the_alert_ended_starts_a_new_unverified_group` — confirm group, mark incident resolved via `/transition`, send the same report text at the same place → a new `active` group; it appears in `/v1/alerts` as `unverified_report`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement** (groups.py: a `confirmed` partner group is joinable only if its incident is live; else fall through to a new group). **Step 4: Run** → PASS, plus `tests/test_unverified_groups.py tests/test_same_event.py` still pass. **Step 5: Commit**.

### Task 3: Confirmed tab = "Live on the map" with Mark as over / Take down

**Files:** Modify `src/cheqworld/web/moderator.html`. Test: `tests/test_moderator_page_js.py` (new tests), `tests/test_pages.py`.

**Interfaces — Consumes:** `GET /v1/review/live`; `POST /v1/incidents/{id}/transition` `{to_state: "resolved"|"retracted", reason}`; existing `updateForm(incidentId)`, `act`, `cancelButton`, `api`.
**Produces (page):** `liveCard(x)`, `overForm(x)`, `takeDownForm(x)`; refresh loads `/v1/review/live` into `data.confirmed`.

- [ ] **Step 1: Failing JS tests** (FAKE_DOM pattern): `test_live_card_shows_end_time_and_three_buttons` (texts "Add update", "Mark as over", "Take down", "Ends by itself around"); `test_mark_as_over_sends_resolved` (submit → `act` path `/v1/incidents/<id>/transition` with `to_state` `resolved`, default reason when empty); `test_take_down_needs_a_reason_and_sends_retracted` (reason input `required` + `minlength` 3; submit → `retracted`). Page test: `"/v1/review/live"` in the page.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement**; tab help text: "Alerts live on the public map. They end by themselves after 24 h without activity, or end them here." **Step 4: Run** → PASS (also all of `test_moderator_page_js.py`). **Step 5: Commit**.

### Task 4: Calmer map dots + docs

**Files:** `src/cheqworld/web/demo.html` (lines ~281-282), `docs/DECISIONS.md`, `docs/API.md`, `docs/FRONTEND_GUIDE.md`, `docs/openapi.json` (`uv run cheqworld export-openapi`), `docs/DEMO_SCRIPT.md`. Test: `tests/test_pages.py`.

- [ ] **Step 1: Failing test** `test_demo_map_dots_are_small` — page contains `radius: a.kind === "moderated_incident" ? 6 : 5` and `weight: 1.5`.
- [ ] **Step 2: Run** → FAIL. **Step 3:** change dots (dashed circle `fillOpacity: .03`, `opacity: .5`); write the docs; export openapi. **Step 4:** `uv run ruff check .` + `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q` → 0 failed, 0 skipped. **Step 5: Commit**.
