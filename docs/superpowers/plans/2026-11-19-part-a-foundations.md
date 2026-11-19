# Part A Foundations Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every usable community report appears at once as an UNVERIFIED, grouped public item; every public item gets severity, a risk score with reasons, a topic and its own page; moderators confirm or reject a whole group in one call.

**Architecture:** Grow the existing fast-alert groups (`fast_alerts` table, `fast_alerts/` package) into "unverified groups": the pipeline makes every eligible report create or join a group; the existing gate only decides whether the group is also pushed. Pure rule modules (cleaning, severity, risk, topics) are config-driven and used by the feed, the new alert page and the new moderator endpoints.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy Core (async), PostgreSQL + PostGIS, Alembic, pytest (`CHEQWORLD_REQUIRE_DB=1`), ruff.

**Spec:** `docs/superpowers/specs/2026-11-19-part-a-foundations-design.md` (approved 19 Nov 2026). Read it with this plan; section numbers below (§) refer to it.

## Global Constraints

- Run everything from `Project-Code/` with `export UV_PROJECT_ENVIRONMENT=../Local-Tools/venv`.
- After every task: `uv run ruff check .` clean and `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q` green, 0 skipped.
- Switch: `UNVERIFIED_DISPLAY_ENABLED` (default `false`). Off = no display-only groups and no 6 h expiry; pushed fast alerts behave exactly as today (§ Settled 2). New fields/endpoints are always on.
- Never expose: reporter identity, sender hash, exact GPS (round to 2 decimals for GPS points), media, moderator free notes, `verification_basis` free text.
- Never output the words "safe" or "clear" as a status; keep `coverage_notice` on every feed/page response.
- Severity levels, in order: `low`, `moderate`, `high`, `critical`. Bands: `green` 0-24, `yellow` 25-49, `orange` 50-74, `red` 75-100.
- Every fixed text added has `en` and `hi`; `lang` accepts `en|hi`, default `en`; MOCK prefix (`mock_label_prefix`) stays on mock items in both languages.
- 8 topic ids: `weather, land, fire, traffic, infrastructure, health, security, other`.
- Basis chips: `saw_myself, called_officials, official_warning, several_reports`.
- Hide unverified after `6` h (from the group's latest report); "still unconfirmed" label from `3` h (existing `unconfirmed_after_hours`).
- All numbers in `config/alert_rules.yaml` / `config/taxonomy.yaml`; bump both `version`s.
- Back up the dev DB before applying migration 0011 to it (`Local-Tools/backups/cheqworld_dev-<date>-before-0011.dump`), as for 0009/0010.

## Review Focus

1. Phone numbers written in Devanagari digits (e.g. `९८७६५४३२१०`) or with spaces/dashes must be removed by cleaning, while ordinary Hindi words and years ("2026") stay. Test added to Task 2.
2. Two workers processing two reports of the same event at the same moment must end with ONE group, not two. Test added to Task 5 (reuse `district_lock`).
3. `lang=hi` on MOCK items must still start with the MOCK prefix; unknown `lang` -> 422. Tests added to Task 7.
4. Feed with `lat`/`lon` when some items have no point (official warning with only an area): `distance_m` is `null` and those items sort after located ones, no crash. Test added to Task 7.
5. Confirm called twice on the same group (double tap / two moderators) must not create two incidents: second call -> 409. Test added to Task 9.

---

### Task 1: Settings, config sections, taxonomy topics and migration 0011

**Files:**
- Modify: `src/cheqworld/config.py` (add `unverified_display_enabled: bool = False`)
- Modify: `src/cheqworld/config_files.py` (`Taxonomy` gains topics; `AlertRules` gains accessors)
- Modify: `config/alert_rules.yaml`, `config/taxonomy.yaml`, `.env.example`
- Create: `migrations/versions/0011_part_a.py` (revision `"0011"`, down `"0010"`)
- Modify: `src/cheqworld/db/tables.py`
- Test: `tests/test_part_a_config.py`, existing `tests/test_db_migrations.py` must stay green

**Interfaces:**
- Produces: `Settings.unverified_display_enabled`; `Topic(id: str, names: dict[str, str])`; `Taxonomy.topics: tuple[Topic, ...]`, `Taxonomy.topic_of(category_id: str) -> str` (unknown -> `"other"`); `AlertRules.severity -> dict`, `.risk_score -> dict`, `.unverified -> dict`, `.basis_chips -> dict[str, dict[str, str]]` (all from `raw`); `cheqworld.alerts.i18n.pick(texts: dict[str, str], lang: str) -> str` (falls back to `en`); `LANGS = ("en", "hi")`.
- DB: `fast_alerts` + `severity TEXT`, `topic TEXT`, `public_text TEXT`, `text_hidden BOOL NOT NULL DEFAULT false`, `pushed BOOL NOT NULL DEFAULT true`, `last_report_at TIMESTAMPTZ` (backfilled = `created_at`); status check adds `'expired'`; trigger_rule check adds `'display_only'`. `incidents` + `severity TEXT`, `severity_source TEXT` (`suggested|confirmed`), `verification_basis_code TEXT` (check: the 4 chips or NULL). New table `incident_updates(id TEXT PK, incident_id TEXT FK incidents ON DELETE CASCADE, text TEXT NOT NULL, text_hi TEXT, created_by TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL, is_mock BOOL NOT NULL DEFAULT false)`.
- Config content (values from spec §3-5, §8): `severity:` category defaults (high: landslide, flood, cloudburst, snow_avalanche, earthquake, fire, accident; moderate: heavy_rain, thunderstorm_lightning, road_blockage, infrastructure_outage, crime, protest, fog; low: other), `escalate_with: [medical_emergency]`, `casualty_words: {en, hi, hinglish}`, `cap: {Extreme: critical, Severe: high, Moderate: moderate, Minor: low, Unknown: low}`, `earthquake: {critical: 6.0, high: 5.0, moderate: 4.0}`, `satellite_fire: moderate`, `names: {level: {en, hi}}`. `risk_score:` `base {critical: 80, high: 60, moderate: 35, low: 15}`, `verified: 10`, `official: 10`, `single_person: -10`, `per_extra_person: 4`, `extra_person_cap: 12`, `unconfirmed: -5`, `timing_post: -20`, `bands: [{id: green, max: 24}, {yellow, 49}, {orange, 74}, {red, 100}]` with `names {en, hi}`, `reason_texts {key: {en, hi}}`. `unverified:` `hide_after_hours: 6`, `show_timing: [PRE, LIVE, UNCLEAR]`, `timeline_texts {first_report, more_people, confirmed, updated, cancelled, hidden, verified_legacy}: {en, hi}`, `gone_text {en, hi}`. `basis_chips: {saw_myself: {en: "Seen by a moderator", hi: ...}, called_officials: {en: "Checked with police or officials"}, official_warning: {en: "Matches an official warning"}, several_reports: {en: "Several independent reports"}}`. Taxonomy: `topics:` the 8 with en/hi names from spec §4; `topic:` on every category; new `fog` category (keywords spec §4, group weather, high_impact false).

- [ ] **Step 1: Write failing tests** `tests/test_part_a_config.py`:
  `test_every_category_has_a_known_topic` (each `taxonomy.categories[*].id` -> `topic_of` in the 8 ids); `test_fog_is_weather`; `test_topic_of_unknown_is_other`; `test_severity_defaults_cover_every_category` (every category id appears in exactly one level list); `test_every_text_has_en_and_hi` (walk `unverified.timeline_texts`, `basis_chips`, `risk_score.reason_texts`, band names, level names, topic names: both keys non-empty); `test_bands_cover_0_to_100`; `test_pick_falls_back_to_en`; `test_switch_defaults_off` (`Settings().unverified_display_enabled is False`).
- [ ] **Step 2: Run** `CHEQWORLD_REQUIRE_DB=1 uv run pytest tests/test_part_a_config.py -q` -> FAIL (missing attributes).
- [ ] **Step 3: Implement** settings field, config files, accessors, `alerts/i18n.py`, `tables.py` columns, migration `0011` (upgrade + downgrade; backfill `last_report_at = created_at`, `pushed = true`). Hindi texts written in plain everyday Hindi (Omar reviews before merge).
- [ ] **Step 4: Run** the new tests and `tests/test_db_migrations.py tests/test_config.py tests/test_fast_alerts_config.py` -> PASS.
- [ ] **Step 5: Commit** `git commit -m "Part A: settings, severity/risk/topic config, migration 0011"`.

### Task 2: Cleaned public text

**Files:**
- Create: `src/cheqworld/core/public_text.py`
- Test: `tests/test_public_text.py`

**Interfaces:**
- Produces: `clean_public_text(text: str | None, max_len: int = 500) -> str | None` (None/blank -> None; removed parts become `"[…]"`; whitespace collapsed; cut at `max_len` on a word boundary with `"…"`).

- [ ] **Step 1: Write failing tests** (one per pattern, spec §2): `+91 98765 43210`, `9876543210`, `098765-43210`, landline `0135-2712345`, Devanagari digits `९८७६५४३२१०`, email `a.b@gmail.com`, `https://x.y/z` and `www.x.in`, UPI `name@okaxis`, Aadhaar `1234 5678 9012`, PAN `ABCDE1234F`, plates `UK07AB1234` and `UK 07 AB 1234` -> each replaced by `[…]`; `"भारी बारिश, सड़क बंद 2026"` unchanged; `"NH-7 km 42"` unchanged; 600-char text -> length <= 501 and ends with `…`; `None` and `"  "` -> `None`.
- [ ] **Step 2: Run** `uv run pytest tests/test_public_text.py -q` -> FAIL.
- [ ] **Step 3: Implement** with compiled regexes (normalise Devanagari digits to ASCII only for matching, never in the returned text where no match).
- [ ] **Step 4: Run** -> PASS.
- [ ] **Step 5: Commit** `"Part A: clean reporter text for public display"`.

### Task 3: Severity, topic and risk score rules

**Files:**
- Create: `src/cheqworld/alerts/severity.py`, `src/cheqworld/alerts/risk_score.py`
- Test: `tests/test_severity_risk.py`

**Interfaces:**
- Consumes: Task 1 accessors, `pick`.
- Produces:
  - `LEVELS = ("low", "moderate", "high", "critical")`
  - `suggest_for_report(rules, categories: list[str], text: str) -> str` (highest default among categories; +1 level, max critical, when `medical_emergency` present or a casualty word matches; no categories -> `low`)
  - `main_category(rules, categories: list[str]) -> str | None` (highest-severity category; ties keep list order)
  - `for_cap(cap_severity: str | None) -> str`, `for_earthquake(magnitude: float | None) -> str`, `for_satellite() -> str`
  - `level_names(rules, level: str, lang: str) -> str`
  - `risk(rules, *, severity: str, verified: bool, official: bool, people: int, unconfirmed_hours: float, timing: str, lang: str = "en") -> dict` returning `{"score": int, "band": str, "band_name": str, "reasons": [{"text": str, "points": int}]}`; score = clamp(sum(points), 0, 100); one reason per non-zero factor, the base reason first; the base reason text is the severity level name (e.g. "High severity").

- [ ] **Step 1: Write failing tests:** landslide -> high; landslide + medical_emergency -> critical; landslide + text "3 log fanse" (Hinglish casualty word in config) -> critical; heavy_rain -> moderate; other -> low; [] -> low; `main_category(["road_blockage","landslide"]) == "landslide"`; CAP Extreme/Severe/Moderate/Minor/None -> critical/high/moderate/low/low; quake 6.1/5.0/4.2/3.0/None -> critical/high/moderate/low/low; risk: high unverified 1 person 0 h LIVE -> score 50, band `orange`, reason points `[60, -10]`; high verified -> 70 `orange`; critical official verified -> 100 clamp `red`; high unverified 4 people 4 h -> 60-10+12-5 = 57; low POST -> 0 clamp `green`; `lang="hi"` reason texts differ from en and are non-empty; no reason text contains "safe" or "clear" in either language.
- [ ] **Step 2: Run** -> FAIL. **Step 3: Implement.** **Step 4: Run** -> PASS.
- [ ] **Step 5: Commit** `"Part A: severity rules and transparent risk score"`.

### Task 4: Report form topic and title hints

**Files:**
- Modify: `src/cheqworld/api/routes_reports.py` (Form fields), the intake/pipeline path that builds `event.extra` (`src/cheqworld/intake.py` / `ingestion/pipeline.py`)
- Test: `tests/test_report_hints.py`

**Interfaces:**
- Produces: `POST /v1/reports` accepts `topic` (one of the 8 ids, else 422) and `title` (<= 120 chars, else 422); stored so that the processed event has `event.extra["reporter_hint"] == {"topic": ..., "title": ...}` (keys present only when given). Builder chooses the carrier (raw item metadata -> event extra).

- [ ] **Step 1: Failing tests:** report with `topic=land`, `title="Malba on road"` -> event extra has both; `topic=space` -> 422; title 121 chars -> 422; no hints -> no `reporter_hint` key; hints never change `event.categories`.
- [ ] **Step 2-4:** run FAIL, implement, run PASS.
- [ ] **Step 5: Commit** `"Part A: reporter topic/title hints on the report form"`.

### Task 5: Unverified groups in the pipeline (create, join, upgrade to pushed)

**Files:**
- Create: `src/cheqworld/fast_alerts/groups.py`
- Modify: `src/cheqworld/ingestion/pipeline.py:208` (call `track` before `consider_fast_alert`), `src/cheqworld/fast_alerts/gate.py` (when it would create an alert and the event already has a display-only group: upgrade that group instead)
- Test: `tests/test_unverified_groups.py` (reuse the `report()`/`alerts()` helpers style and the `fa` fixture from `tests/test_fast_alert_gate.py`, with `unverified_display_enabled=True`)

**Interfaces:**
- Consumes: Tasks 1-4.
- Produces: `async def track(conn, settings, rules, taxonomy, event) -> GroupResult | None` with `GroupResult(group_id: str, created: bool, reason: str)` (`"new" | "joined" | "joined_confirmed" | "revived"`); `def eligible(settings, rules, event) -> bool`; `async def group_of_event(conn, event_id) -> str | None`. Group row fields set: `trigger_rule="display_only"`, `pushed=False`, `radius_m` = config `radius_m.single`, `severity` = `suggest_for_report`, `topic` = topic of `main_category` (or reporter hint when no category), `public_text` = `clean_public_text` of the first report with text (voice: transcript; document: None), `last_report_at`, `district` (GPS: event district; place-name: matched place's district), `place_name` (`nearest_place` as today).
- Rules (spec §1 + Settled 1, 4, 5): eligible = switch on, `user_report`, point present, inside Uttarakhand (GPS `border_check == "inside"`, or one unambiguous gazetteer match), not spam-flagged, mock only when MOCK_MODE, timing in `show_timing`. Join order: an exact-duplicate's or "possibly the same event" partner's group with status `active` -> joined; `expired` -> revived (status `active`); `confirmed` -> `joined_confirmed` (add reason `matches_confirmed_incident` to the task, not shown publicly). Every join updates `last_report_at`, `report_count`. Creation and join run under `district_lock` (one group per event under concurrency). The gate: unchanged rules; if the event already belongs to a display-only group, set `pushed=True`, `trigger_rule`, `radius_m` on THAT group and record the push message there.

- [ ] **Step 1: Failing tests:** switch off -> no group (fast-alert tests unchanged); GPS report inside -> 1 group, `display_only`, not pushed, severity/topic set, `public_text` cleaned (phone removed), location stored; POST timing -> none; spam links -> none; outside (lat 35) -> none; ambiguous place text -> none; single gazetteer match (no GPS) -> group with that place's district; second same-event report (other IP, 300 m, 10 min) -> joined, `report_count == 2`, still 1 group; exact copy -> joined; flood with model agreement + `fast_alerts_enabled` -> the SAME group becomes `pushed=True`, `trigger_rule="single_report"`, one notification; report matching an expired group -> revived; matching a confirmed group -> `joined_confirmed`, task reason `matches_confirmed_incident`; **Review Focus 2:** two reports of one event processed concurrently (`asyncio.gather` of two `track` calls on separate connections) -> exactly one group.
- [ ] **Step 2-4:** run FAIL, implement, run PASS (also `tests/test_fast_alert_*.py` unchanged and green).
- [ ] **Step 5: Commit** `"Part A: every usable report creates or joins an unverified group"`.

### Task 6: Group lifetime and consistency (6 h hide, per-report decisions, district risk)

**Files:**
- Modify: `src/cheqworld/fast_alerts/groups.py` (`expire_stale`), `src/cheqworld/jobs/worker.py:141` (run it next to `auto_close_noise`), `src/cheqworld/fast_alerts/followup.py` (count recompute + confirmed-against-linked-incident), `src/cheqworld/fast_alerts/queue_tools.py` (auto-close no longer skips display-only groups), `src/cheqworld/risk/service.py` (only `pushed` groups are reasons)
- Test: `tests/test_unverified_lifetime.py`

**Interfaces:**
- Produces: `async def expire_stale(conn, settings, rules, now) -> int` (switch on only; status `active` -> `expired` when `last_report_at <= now - hide_after_hours`; audit `unverified.expired`; no push); `async def public_counts(conn, group_id) -> tuple[int, int]` (reports, people) counting only member reports whose decision is not `reject`/`acknowledge`.

- [ ] **Step 1: Failing tests:** group 5 h 59 min old stays active; 6 h 1 min -> expired, no notification; latest report 2 h ago (group created 7 h ago) stays active; switch off -> `expire_stale` returns 0 and pushed alerts untouched; reject 1 of 3 member reports -> public counts 2; reject all -> group `cancelled`, CANCELLED message only if `pushed`; one member linked to existing incident X, then that incident is published -> group `confirmed` with `incident_id == X`; low-priority display-only report older than 6 h -> auto-closed (task done, `acknowledge`, by system) and its group cancelled without push; pushed group never auto-closed; district risk: display-only group -> no reason, pushed group -> MEDIUM reason (existing test kept).
- [ ] **Step 2-4:** run FAIL, implement, run PASS.
- [ ] **Step 5: Commit** `"Part A: 6 h hide, consistent groups after per-report decisions, risk counts pushed only"`.

### Task 7: Feed: severity, risk, topic, distance, filters, language

**Files:**
- Modify: `src/cheqworld/alerts/service.py`, `src/cheqworld/fast_alerts/display.py`, `src/cheqworld/api/routes_public.py` (`/v1/alerts` query params)
- Test: `tests/test_feed_part_a.py`

**Interfaces:**
- Consumes: Tasks 1-3, 5-6.
- Produces: `current_alerts(conn, settings, rules, registry, *, taxonomy, lat: float | None = None, lon: float | None = None, min_severity: str | None = None, topic: str | None = None, lang: str = "en", limit: int = 200) -> dict`. Each item keeps all existing keys and adds `severity {"level", "source"}`, `risk`, `topic {"id", "name"}`, `distance_m` (float or None when no lat/lon or no point). Unverified items: only status `active` groups (expired/confirmed/cancelled excluded), `text` = `public_text` unless `text_hidden` (then None), `report_count`/`people_count` from `public_counts`, severity source `suggested`. Incidents: severity from column (`confirmed`) or suggested from categories when NULL. Official: `for_cap` from the CAP message severity, `official=True`. Satellite: `for_satellite`; earthquakes (USGS events): `for_earthquake`. Sort: with lat/lon nearest first, items without distance last; otherwise current order. `lang` translates labels/titles of system items, notice, names, reasons; MOCK prefix kept.

- [ ] **Step 1: Failing tests:** every item has the 3 new keys; `min_severity=high` drops a moderate item; `topic=fire` keeps only fire; `lat/lon` sorts by distance and **Review Focus 4:** an official warning without point gets `distance_m is None` and comes last; unverified item shows cleaned text and `text` is None after hide; expired and confirmed groups absent (confirmed one appears as its incident only); **Review Focus 3:** `lang=hi` changes notice/severity name and a MOCK item's label still starts with the MOCK prefix; `lang=fr` -> 422; `min_severity=extreme` -> 422; no item text contains "clear"/"safe" as a status; existing `tests/test_api_flow.py` feed assertions still pass unchanged.
- [ ] **Step 2-4:** run FAIL, implement, run PASS.
- [ ] **Step 5: Commit** `"Part A: feed severity, risk, topic, distance, filters, Hindi"`.

### Task 8: Public alert page `GET /v1/alerts/{alert_id}`

**Files:**
- Create: `src/cheqworld/alerts/page.py`
- Modify: `src/cheqworld/api/routes_public.py`
- Test: `tests/test_alert_page.py`

**Interfaces:**
- Consumes: Task 7 item builders (reuse, do not duplicate).
- Produces: `async def alert_page(conn, settings, rules, registry, taxonomy, alert_id: str, lang: str = "en") -> dict` raising `NotFound` (404) / `Gone` (410, body `{"detail": <gone_text>}`). Response = the feed item + `description`, `timeline: [{"at", "text"}]` newest first, `place_name`, `district`, `source`, `notice`; for a confirmed group: the incident's page plus `"replaced_by": <incident_id>`. Timeline sources: group member join times (first report; "N more people reported it" per later join batch), incident publish/verify (`basis_chips[verification_basis_code]` label; legacy incidents with no code -> `verified_legacy` text), `incident_updates` rows, cancelled/hidden. Description: incident `summary` or first report's cleaned text; unverified `public_text` (None if hidden); official warning text.

- [ ] **Step 1: Failing tests:** page for each kind (unverified, incident, official, satellite) 200 with timeline; unverified page has no `sender`/`ip`/media keys and coordinates rounded to 2 decimals; confirmed group id -> incident page with `replaced_by`; rejected group -> 410; expired group -> 410; unpublished incident -> 410; unknown id -> 404; verified incident timeline shows the chip label and NOT the free note text; legacy verified incident shows `verified_legacy`; `lang=hi` timeline texts in Hindi.
- [ ] **Step 2-4:** run FAIL, implement, run PASS.
- [ ] **Step 5: Commit** `"Part A: public alert page with timeline"`.

### Task 9: Moderator API: list, one-call confirm, reject, hide text, public updates, severity

**Files:**
- Create: `src/cheqworld/review/unverified.py`
- Modify: `src/cheqworld/api/routes_moderation.py`, `src/cheqworld/review/service.py` (create_incident path accepts `severity`, `summary`; new `add_public_update`)
- Test: `tests/test_unverified_moderation.py`

**Interfaces:**
- Consumes: existing `decide`, `publish`, `transition`, `on_incident_published`, `on_event_closed`.
- Produces:
  - `GET /v1/review/unverified?status=active|expired|all` -> `[{"id", "status", "severity", "topic", "public_text", "text_hidden", "pushed", "report_count", "people_count", "place_name", "district", "created_at", "last_report_at", "reports": [{"event_id", "task_id", "original_text", "decision"}]}]`
  - `confirm_group(conn, rules, group_id, actor, *, basis: str, note: str | None, severity: str | None, title: str | None, summary: str | None, categories: list[str] | None, timing: EventTiming | None) -> dict` -> `{"group_id", "incident_id"}`; route `POST /v1/review/unverified/{id}/confirm`. One transaction: lock group row; if status `confirmed` -> 409 (**Review Focus 5**); if `cancelled` -> 409; if any member already linked to an active incident -> use it, else `decide(create_incident)` on the first open member task with title/categories/timing; link remaining open members (`link_to_incident`, `supports`); set `severity` (default group's), `severity_source="confirmed"`, `summary` (default first report's cleaned text); `publish`; `transition(verified)` with `verification_basis = f"{chip_en}: {note}"`-style text and `verification_basis_code = basis`; follow-up via existing hooks (CONFIRMED only if `pushed`). Unknown basis -> 422; UNCLEAR timing without `timing` -> 409 (existing message). Works on `expired` groups.
  - `reject_group(conn, rules, group_id, actor, *, reason: str) -> dict`; route `POST .../{id}/reject` (`reason` required, >= 3 chars): rejects all open member tasks via `decide(reject)`; group ends `cancelled`; CANCELLED only if `pushed`.
  - `set_text_hidden(conn, group_id, actor, hidden: bool)`; routes `POST .../{id}/hide-text`, `.../show-text`.
  - `add_public_update(conn, incident_id, actor, text: str, text_hi: str | None) -> dict`; route `POST /v1/incidents/{id}/updates` (text 3-500 chars).
  - `POST /v1/incidents/{id}/details` `{"severity"?, "summary"?}` - edit later (spec §3, §6); sets `severity_source="confirmed"`; audited `incident.details_changed`.
  - Existing `create_incident` decision body accepts optional `severity` (else suggested, `severity_source="suggested"` unless given -> `"confirmed"`) and `summary`.
  - All actions audited (`unverified.confirmed`, `unverified.rejected`, `unverified.text_hidden`, `incident.public_update`). All require moderator login (admin also).

- [ ] **Step 1: Failing tests:** list shows the group with its 3 reports; confirm with `basis=called_officials` -> one incident, published, state verified, all 3 tasks done, group confirmed, feed shows the incident with severity source `confirmed`; pushed group confirm -> one CONFIRMED notification, display-only -> none; second confirm -> 409 and still one incident; member pre-linked to incident X -> confirm reuses X; confirm expired group -> works and visible; UNCLEAR timing without `timing` -> 409; bad basis -> 422; reject -> group cancelled, tasks rejected, feed item gone, CANCELLED only if pushed; hide-text -> feed `text` None, show-text restores; public update appears on the page timeline; `details` changes severity and summary on the page; no login -> 401.
- [ ] **Step 2-4:** run FAIL, implement, run PASS.
- [ ] **Step 5: Commit** `"Part A: moderator confirm/reject/hide-text/updates for unverified groups"`.

### Task 10: Demo switch, docs, API reference

**Files:**
- Modify: `src/cheqworld/demo.py` (health line "Show reports at once (UNVERIFIED)": on/off), `docs/DECISIONS.md`, `docs/FRONTEND_GUIDE.md`, `docs/API.md`, `docs/DATA_FLOW.md`, `docs/SETUP.md`, `docs/DEMO.md`, `docs/openapi.json` (regenerate the way the repo already does), `.env.example`
- Test: `tests/test_demo.py` (new line), any existing openapi/docs test

- [ ] **Step 1: Failing test:** `demo check` lists the new line with `on`/`off` matching the setting.
- [ ] **Step 2-4:** FAIL, implement, PASS.
- [ ] **Step 5: Docs:** DECISIONS: "Part A (approved by Omar 19 Nov 2026)" - spec change (show at once, switch, legal check), cleaning, severity rules, risk factors, 8 topics + fog, confirm with basis chip, the 6 builder-check calls. FRONTEND_GUIDE: new feed fields/params, `GET /v1/alerts/{id}`, report form `topic`/`title`, designer notes (8 topics, voice-note button, bar + number + reasons, never "clear", no public photos in MVP). API.md + openapi.json regenerated. DATA_FLOW: unverified group path. SETUP/DEMO: `UNVERIFIED_DISPLAY_ENABLED=true` for the demo.
- [ ] **Step 6: Full check:** `uv run ruff check .` and `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q` -> all green, 0 skipped.
- [ ] **Step 7: Commit** `"Part A: demo switch line, docs, API reference"`.
