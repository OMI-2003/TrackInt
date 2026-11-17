# Fast Unverified Alerts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Community reports of the most dangerous hazards create an early, labelled UNVERIFIED alert within seconds (recorded, shown in the public feed and district risk, delivered by push in step 9C), always followed by CONFIRMED or CANCELLED after the moderator decides; the moderator queue gets an `urgent` level, bundles of same-event reports and automatic closing of low-priority noise.

**Architecture:** A new package `src/cheqworld/fast_alerts/` holds the gate (runs inside `process_raw_item`, same transaction as the event), the follow-up hooks (called from `review/service.py`) and the auto-close job (run hourly by the worker). Data lives in two new tables plus small changes to `notifications` and `review_tasks` (migration 0009). All numbers and texts live in `config/alert_rules.yaml` → `fast_alerts`; the feature is off unless `FAST_ALERTS_ENABLED=true`.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy Core (async), PostgreSQL + PostGIS, Alembic, pytest (`CHEQWORLD_REQUIRE_DB=1`), ruff.

**Spec:** `docs/superpowers/specs/2026-11-17-fast-alerts-design.md` (approved by Omar 17 Nov 2026)

## Global Constraints

- Off by default: `FAST_ALERTS_ENABLED=false`; with it off, behaviour is exactly as today (all existing tests unchanged).
- Models never verify, publish the final alert, or close a high-impact report.
- Single-report types: `flood, cloudburst, landslide, snow_avalanche`; radius 5 km.
- Two-report types: `fire, accident, medical_emergency, earthquake`; radius 10 km; second sender must be different, same hazard, within 5 km and 1 h.
- Gate also needs: timing `LIVE`; location method `submitted_gps`, accuracy ≤ 1000 m (unknown accuracy fails), border check `inside`; no `possible_spam_links`; not an exact duplicate.
- Brakes: ≤ 3 fast alerts per district per hour; ≤ 1 fast alert per sender per 24 h; one alert per event group (later reports join it, count + 1).
- Single-report gate needs keyword AND model agreement: the keyword label's model score ≥ `CATEGORY_MODEL_THRESHOLD` (0.9). With the model off, no single-report alert is made.
- Follow-ups: publish of the incident holding an alert's event → `confirmed`; reject/acknowledge leaving no event of the alert pending or in an incident → `cancelled`. No decision after 3 h → feed label "still unconfirmed", no extra push.
- Auto-close: priority `low`, not high-impact, no same-event link, not in a fast alert, pending ≥ 6 h → decision `acknowledge` by actor `system`, notes `auto-closed: low priority`; reopenable.
- District risk: active (not confirmed/cancelled) fast alerts within `risk.window_hours` add a reason of level `medium` (never `high`), kind `unverified_report`.
- Texts are bilingual (Hindi + English) and come from the settings file; MOCK items get the existing `mock_label_prefix`.
- Server never stores phones' locations. Delivery stays `not_sent_channel_disabled` (real) / `mock_logged` (mock) until 9C.
- Every change ends with ruff clean and full pytest passing, 0 skipped.

## Review Focus

- A worker retry processing the same report twice → still exactly one fast alert and one link row (idempotent; Task 3 test `test_reprocessing_is_idempotent`).
- GPS accuracy missing (`accuracy_m` null) → no fast alert (Task 3 `test_unknown_gps_accuracy_blocks`).
- `MOCK_MODE=false` → mock fast alerts never appear in the feed or risk (Task 5 `test_mock_fast_alerts_hidden_without_mock_mode`).
- Rejecting one report of a two-report alert while the other is still pending → alert stays active (Task 4 `test_cancel_waits_for_every_event`).
- An alert older than `risk.window_hours` → not counted in risk, still shown in feed as "still unconfirmed" until decided (Task 5 `test_old_alert_leaves_risk_window`).

---

### Task 1: Settings, rules file and database tables

**Files:**
- Modify: `src/cheqworld/config.py` (add `fast_alerts_enabled: bool = False`)
- Modify: `config/alert_rules.yaml` (version `2026.11-r3`; new `fast_alerts:` section)
- Modify: `src/cheqworld/config_files.py` (add `AlertRules.fast_alerts` property → dict)
- Modify: `src/cheqworld/core/enums.py` (`AlertKind.UNVERIFIED_REPORT = "unverified_report"`)
- Create: `migrations/versions/0009_fast_alerts.py`; Modify: `src/cheqworld/db/tables.py`
- Test: `tests/test_fast_alerts_config.py`; existing `tests/test_db_migrations.py` must stay green

**Interfaces:**
- Produces: `rules.fast_alerts -> dict` with keys `single_report_types: list[str]`, `two_report_types: list[str]`, `radius_m: {single: 5000, two: 10000}`, `max_gps_accuracy_m: 1000`, `second_report_radius_m: 5000`, `second_report_window_hours: 1`, `per_district_per_hour: 3`, `per_sender_per_day: 1`, `unconfirmed_after_hours: 3`, `auto_close_after_hours: 6`, `hazard_names: {label: {en, hi}}`, `texts: {alert_title, alert_body, confirmed_title, confirmed_body, cancelled_title, cancelled_body, feed_label, feed_label_stale}` (each text bilingual, with `{hazard_en} {hazard_hi} {place} {count}` placeholders).
- Produces tables: `fast_alerts(id, hazard, trigger_rule ['single_report','two_reports'], district, location geography(Point), place_name, radius_m, status ['active','confirmed','cancelled'], report_count int, trigger_sender text, incident_id → incidents ON DELETE SET NULL, created_at, resolved_at, resolved_by, is_mock)`; `fast_alert_events(fast_alert_id → fast_alerts CASCADE, event_id → events CASCADE UNIQUE, added_at, PK both)`.
- Produces: `notifications.incident_id` nullable + new nullable `fast_alert_id` (→ fast_alerts CASCADE) + CHECK exactly one set + new `kind` text column default `'incident'`; `review_tasks` priority CHECK allows `'urgent'`.

- [ ] **Step 1: Write failing tests** `test_fast_alert_rules_load` (asserts the exact values above, `version == "2026.11-r3"`, every type in both lists exists in the taxonomy and is `high_impact`, every text has `en` and `hi`) and `test_fast_alerts_off_by_default` (`Settings(_env_file=None).fast_alerts_enabled is False`).
- [ ] **Step 2: Run** `CHEQWORLD_REQUIRE_DB=1 uv run pytest tests/test_fast_alerts_config.py -v` → FAIL (KeyError / AttributeError).
- [ ] **Step 3: Implement** config, yaml section, `AlertRules.fast_alerts`, enum, migration 0009 (explicit, like 0008; downgrade drops the two tables, restores constraints) and matching `tables.py` definitions.
- [ ] **Step 4: Run** the new tests and `tests/test_db_migrations.py` → PASS.
- [ ] **Step 5: Commit** `git commit -m "Fast alerts: settings, rules and tables (migration 0009)"`.

### Task 2: Keep the model's scores for keyword labels

**Files:**
- Modify: `src/cheqworld/ingestion/pipeline.py` (where `scores` is computed)
- Test: `tests/test_category_model.py` (add)

**Interfaces:**
- Produces: `event.extra["category_model_scores"]: dict[str, float]` — model score (rounded to 3) for every keyword-found label plus any model-added label; absent when the model is off or text is empty.

- [ ] **Step 1: Write failing test** `test_model_scores_kept_for_keyword_labels`: with a fake model returning `{"flood": 0.95, "landslide": 0.2, …}`, ingest "Flash flood near the river" → `event.extra["category_model_scores"] == {"flood": 0.95}`; with the model off the key is absent.
- [ ] **Step 2: Run** it → FAIL.
- [ ] **Step 3: Implement** in `process_raw_item`: after `scores`, keep `{c.label: round(scores[c.label], 3) for c in categories if c.label in scores}`; merge into `Event.extra`.
- [ ] **Step 4: Run** `tests/test_category_model.py tests/test_same_event.py` → PASS.
- [ ] **Step 5: Commit** `"Pipeline keeps category model scores for found labels"`.

### Task 3: The fast-alert gate

**Files:**
- Create: `src/cheqworld/fast_alerts/__init__.py`, `src/cheqworld/fast_alerts/gate.py`, `src/cheqworld/fast_alerts/places.py`
- Modify: `src/cheqworld/ingestion/pipeline.py` (call the gate after `insert_event`/`insert_review_task`, only for `user_report` sources)
- Test: `tests/test_fast_alert_gate.py`

**Interfaces:**
- Consumes: `rules.fast_alerts`, `event.extra["category_model_scores"]`, `event.extra["possible_same_events"]`, table `report_senders`.
- Produces: `async def consider(conn: Conn, settings: Settings, rules: AlertRules, event: Event) -> FastAlertResult | None` where `FastAlertResult = dataclass(alert_id: str, created: bool, reason: str)`; `reason` ∈ `single_report`, `two_reports`, `joined_group`. Returns `None` when off or not eligible.
- Produces: `async def nearest_place(conn: Conn, point: GeoPoint, max_m: float = 10_000) -> str | None` (nearest town/city/village name in `places`, real data preferred).
- Produces: `async def sender_key(conn: Conn, raw_item_id: str) -> str` (sender hash, or `raw:<id>` when no sender row, e.g. MOCK samples).
- Side effects when an alert is created: `fast_alerts` row, `fast_alert_events` row, review task priority set to `urgent` and reason `fast_alert_sent` appended, a `notifications` row (`kind='fast_alert'`, texts from rules), audit `fast_alert.created` by `system`. When joining: link row, `report_count + 1`, task → `urgent`.

Order of checks in `consider` (first failing check returns `None`): enabled → source `user_report` → not duplicate → no spam reason → timing LIVE → GPS method, accuracy ≤ limit, border `inside` → join an active alert of a linked same event (Interfaces above) → hazard rule (single: keyword label in single types with model score ≥ threshold; two: label in two types and a linked event from a different sender within 5 km / 1 h) → sender cap → district cap → create.

- [ ] **Step 1: Write failing tests** (each builds reports through the real pipeline with a fake model; settings `fast_alerts_enabled=True`):
  `test_single_report_flood_with_gps_alerts` (one alert, status `active`, radius 5000, task priority `urgent`, notification kind `fast_alert` with English and Hindi text),
  `test_no_model_agreement_no_alert`, `test_model_off_no_single_report_alert`,
  `test_unknown_gps_accuracy_blocks`, `test_place_name_only_no_alert`, `test_outside_uttarakhand_no_alert`,
  `test_not_live_no_alert`, `test_spam_report_no_alert`,
  `test_fire_needs_second_sender` (first fire → none; same sender again → none; different sender within 5 km → one alert, `trigger_rule == "two_reports"`, radius 10000, `report_count == 2`),
  `test_second_flood_report_joins_group` (no second alert; `report_count == 2`),
  `test_sender_daily_cap`, `test_district_hourly_cap` (4th within an hour → none),
  `test_reprocessing_is_idempotent`, `test_disabled_changes_nothing` (off → no rows, priority unchanged).
- [ ] **Step 2: Run** `CHEQWORLD_REQUIRE_DB=1 uv run pytest tests/test_fast_alert_gate.py -v` → FAIL (module missing).
- [ ] **Step 3: Implement** `gate.py`, `places.py`, pipeline call. Idempotence: unique `fast_alert_events.event_id`; check existing link first.
- [ ] **Step 4: Run** new tests + `tests/test_same_event.py tests/test_api_flow.py tests/test_review_safety.py` → PASS.
- [ ] **Step 5: Commit** `"Fast-alert gate: single-report and two-report rules with brakes"`.

### Task 4: Follow-ups after the moderator decides

**Files:**
- Create: `src/cheqworld/fast_alerts/followup.py`
- Modify: `src/cheqworld/review/service.py` (`decide`, `add_evidence`, `publish`)
- Test: `tests/test_fast_alert_followup.py`

**Interfaces:**
- Consumes: Task 3 tables.
- Produces: `async def on_incident_published(conn, rules, incident: Incident, actor: Actor) -> list[str]` (alert ids confirmed); `async def on_event_closed(conn, rules, event_id: str, actor: Actor) -> list[str]` (alert ids cancelled). Each resolution sets `status`, `resolved_at`, `resolved_by`, `incident_id` (confirm), writes a `notifications` row (`kind` `fast_alert_confirmed` / `fast_alert_cancelled`) and audit `fast_alert.confirmed` / `fast_alert.cancelled`.
- Rule: confirm when a published incident's evidence contains any event of an active alert. Cancel when, after a reject/acknowledge, no event of the alert is still pending/in review/needs_info and none is in an incident.

- [ ] **Step 1: Write failing tests** (through the API with `MOD` key): `test_publish_confirms_alert`, `test_reject_cancels_alert`, `test_acknowledge_cancels_alert`, `test_link_then_publish_confirms`, `test_cancel_waits_for_every_event`, `test_no_alert_no_followup` (decisions on ordinary tasks create no fast-alert notifications).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** `followup.py`; call `on_event_closed` in `decide` for `reject`/`acknowledge`, `on_incident_published` at the end of `publish`.
- [ ] **Step 4: Run** new tests + `tests/test_lifecycle_and_auth.py tests/test_review_safety.py` → PASS.
- [ ] **Step 5: Commit** `"Fast alerts: CONFIRMED / CANCELLED follow-ups from moderator decisions"`.

### Task 5: Public feed and district risk

**Files:**
- Modify: `src/cheqworld/alerts/service.py` (`current_alerts`), `src/cheqworld/risk/service.py`
- Test: `tests/test_fast_alert_display.py`

**Interfaces:**
- Produces feed item: `{"kind": "unverified_report", "id", "label", "title", "hazard", "categories": [hazard], "location", "radius_m", "place_name", "report_count", "created_at", "unconfirmed_hours", "is_mock"}`; `label` = `texts.feed_label`, or `texts.feed_label_stale` once older than `unconfirmed_after_hours`; MOCK prefix applied.
- Produces risk reason: `{"level": "medium", "kind": "unverified_report", "text": "Unverified report: <hazard_en> (<count> report(s)), being checked", "id", "at", "is_mock"}` for active alerts created within `risk.window_hours`, district from the alert row.

- [ ] **Step 1: Write failing tests:** `test_active_alert_in_feed`, `test_stale_label_after_3h` (alert `created_at` moved back 4 h), `test_resolved_alert_leaves_feed`, `test_unverified_report_is_at_most_medium` (flood alert alone → district `medium`; with a verified serious incident → `high` from the incident, not the alert), `test_old_alert_leaves_risk_window`, `test_mock_fast_alerts_hidden_without_mock_mode`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** both services.
- [ ] **Step 4: Run** new tests + `tests/test_risk.py tests/test_api_flow.py` → PASS.
- [ ] **Step 5: Commit** `"Fast alerts in the public feed and district risk (max MEDIUM)"`.

### Task 6: Lighter moderator queue

**Files:**
- Create: `src/cheqworld/fast_alerts/queue_tools.py` (grouping + auto-close)
- Modify: `src/cheqworld/api/routes_moderation.py` (`list_tasks`, `decide`, new reopen route), `src/cheqworld/review/service.py` (`decide` gains `apply_to_related`), `src/cheqworld/jobs/worker.py` (hourly auto-close next to intake cleanup)
- Test: `tests/test_review_queue_grouping.py`

**Interfaces:**
- Produces: `GET /v1/review/tasks` order `urgent, high, normal, low`, then `report_count` desc, then oldest; new query params `grouped: bool = False`, `decided_by: str | None`. With `grouped=true` each item gains `related_task_ids: list[str]` and `report_count: int`, and tasks already listed as related to an earlier card are left out.
- Produces: `DecisionIn.apply_to_related: bool = False` — `create_incident` links the related pending events to the new incident as evidence and marks their tasks done (`link_to_incident`); `reject` rejects them all.
- Produces: `POST /v1/review/tasks/{task_id}/reopen` (moderator) → status `pending`, decision fields cleared, audit `review.reopened`; 409 if not done.
- Produces: `async def auto_close_noise(conn, settings, rules, now) -> int` (count closed; rule in Global Constraints; audit `review.auto_closed`).
- Grouping: connected components over pending tasks' events using `extra.possible_same_events` (links point to earlier events).

- [ ] **Step 1: Write failing tests:** `test_urgent_sorted_first`, `test_grouped_view_bundles_same_event`, `test_apply_to_related_creates_one_incident`, `test_apply_to_related_reject_all`, `test_auto_close_only_low_noise` (closes spam/low; keeps high-impact, linked and fast-alerted ones; nothing before 6 h), `test_reopen_auto_closed_task`, `test_filter_decided_by_system`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** new tests + `tests/test_report_queue.py tests/test_worker.py` → PASS.
- [ ] **Step 5: Commit** `"Review queue: urgent level, same-event bundles, auto-close of low-priority noise"`.

### Task 7: Docs, demo data, full check

**Files:**
- Modify: `docs/DECISIONS.md` (spec change + 17 Nov decisions), `docs/FRONTEND_GUIDE.md` (feed kind `unverified_report`, priority `urgent`, grouped queue, reopen, push texts), `docs/DATA_FLOW.md`, `docs/DEMO.md` (how to try fast alerts), `docs/openapi.json` (`uv run cheqworld export-openapi`), `src/cheqworld/mock_seed.py` (Joshimath landslide sample gets `accuracy_m` ≤ 1000 so a fast alert appears when switched on)
- Test: whole suite

- [ ] **Step 1: Write/adjust test** `test_samples_trigger_one_fast_alert_when_enabled` in `tests/test_demo.py` (with the setting on and a fake model: exactly one alert, for the Joshimath landslide group).
- [ ] **Step 2: Run** → FAIL; **Step 3:** update samples and docs; export OpenAPI.
- [ ] **Step 4: Run** `uv run ruff check src tests` and `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q -rs` → all pass, 0 skipped.
- [ ] **Step 5: Commit** `"Fast alerts: docs, frontend guide, demo samples"`.
