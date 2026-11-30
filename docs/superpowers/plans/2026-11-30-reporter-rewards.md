# Reporter Rewards Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reporter profiles without login (random reporter ID from the app, stored hashed), with points from moderator decisions only and New/Reliable/Trusted/Watch tags shown to the moderator as hints.

**Architecture:** Two new tables link each community report to a hashed reporter ID. `review/rewards.py` works out points and tags from the stored decisions every time, using the rules in `config/alert_rules.yaml` (`rewards`). The result shows up as a hint chip, as points in Needs me now, through a moderator endpoint, and in the moderator page's report detail.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy Core (async), Alembic, PostgreSQL+PostGIS, pytest; plain JS pages.

**Spec:** `docs/superpowers/specs/2026-11-30-reporter-rewards-design.md`

## Global Constraints
- Hints only: nothing is verified, published, hidden or refused because of points or a tag.
- The public API never returns points, tags, the reporter ID or its hash. Moderator answers never return the ID or the hash either.
- A missing or invalid `X-Reporter-Id` never refuses a report. It is ignored.
- Points: confirmed +10 per incident, first reporter +5, photo/voice +2, fake -15, abusive -15, not_true 0, other reasons 0.
- Tag order: watch -> new -> trusted -> reliable -> none. Thresholds come from config. `REWARD_DEMO_LEVELS` (default false) switches to `demo_tags`.
- Every user-facing text in EN and HI. Plain English.
- Run checks with `export UV_PROJECT_ENVIRONMENT=../Local-Tools/venv`: `uv run ruff check .`, `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q` (0 failed, 0 skipped).

## Review Focus
- The same person sends 3 reports that all link to one incident: +10 counted once (+5/+2 at most once). Test in Task 2.
- The moderator reopens a rejected-as-fake report and confirms it instead: -15 disappears and +10 appears. Test in Task 2.
- An incident later retracted: its +10 is gone. Test in Task 2.
- A header with junk or an over-long value: the report is accepted and no reporter is stored. Test in Task 1.
- A repeat of the same report within a day (already_received): no second link, no error. Test in Task 1.

---

### Task 1: Store the reporter ID with each report (+ new reject reason)

**Files:**
- Create: `migrations/versions/0012_reporters.py`
- Modify: `src/cheqworld/db/tables.py` (REJECT_REASONS + `reporters`, `report_reporters`), `src/cheqworld/intake.py` (`reporter_hash`, `record_reporter`), `src/cheqworld/api/routes_reports.py` (read header), `src/cheqworld/main.py` (CORS allow `X-Reporter-Id`), `src/cheqworld/review/senders.py` (REJECT_REASONS), `src/cheqworld/api/routes_moderation.py` (Literal gains `not_true`), `tests/test_fast_alert_gate.py` (`report(..., reporter=None)` sends the header)
- Test: `tests/test_reporter_intake.py`

**Interfaces:**
- Produces: `t.reporters` (reporter_hash PK, first_seen_at, last_seen_at, account_id null), `t.report_reporters` (raw_item_id PK FK cascade, reporter_hash FK, received_at); `intake.valid_reporter_id(value: str | None) -> str | None`; `intake.reporter_hash(reporter_id: str, settings) -> str`; `intake.record_reporter(conn, raw_item_id, reporter, now) -> None`; test helper `report(s, text, ..., reporter="abc...")`.

- [ ] Step 1: tests: `test_report_with_reporter_id_stores_only_hash` (one row in each table, hash != ID, the ID text appears nowhere in the DB rows); `test_same_reporter_two_reports_one_profile` (first_seen kept, last_seen moves); `test_bad_reporter_id_is_ignored` (parametrised: "short", "x"*200, "bad id!" -> 202, no rows); `test_repeat_report_no_second_link`; `test_sender_cleanup_keeps_reporter_links` (intake.cleanup after 31 days keeps report_reporters); `test_not_true_reason_accepted` (decision reject with reject_reason "not_true" -> 200); `test_cors_allows_reporter_header`.
- [ ] Step 2: run them; expect FAIL.
- [ ] Step 3: migration 0012 (tables + replace `ck_events_reject_reason` with the new list); tables.py; intake functions (HMAC key as for sender_hash, message `b"reporter:" + id`, 32 hex chars; valid = regex `^[A-Za-z0-9_-]{16,128}$`); upsert with `insert(...).on_conflict_do_update(last_seen_at)`; call it in `submit_report` within the same transaction, after `record_sender`.
- [ ] Step 4: run the tests and test_db_migrations; expect PASS.
- [ ] Step 5: commit.

### Task 2: Points and tags (`review/rewards.py` + config)

**Files:**
- Create: `src/cheqworld/review/rewards.py`
- Modify: `config/alert_rules.yaml` (`rewards`), `src/cheqworld/config_files.py` (`AlertRules.rewards` property), `src/cheqworld/config.py` (`reward_demo_levels: bool = False`), `.env.example`
- Test: `tests/test_rewards.py`

**Interfaces:**
- Consumes: Task 1 tables.
- Produces: `async summaries_for_events(conn, rules, demo: bool, event_ids: list[str]) -> dict[str, dict]` (only events with a reporter) and `async reporter_profile(conn, rules, demo: bool, event_id: str) -> dict | None`. Summary keys: `tag` (str|None), `points`, `confirmed`, `first_reports`, `proof`, `rejected` (dict per reason incl. not_true), `fake`, `decided`, `correct_pct` (int|None), `correct_of` (`"9 of 10"` text parts: `correct`, `judged`), `hazards`, `first_seen_at`, `last_seen_at`, `reports_sent`. Profile = summary + `reports` (latest 50: `event_id`, `received_at`, `title`, `decision`, `reject_reason`, `incident_id`, `points`).

- [ ] Step 1: tests (fixture `fa`, the moderator `decide` helper): `test_confirmed_points_and_first_reporter` (A first, B second, both linked -> A 15, B 10); `test_photo_proof_bonus` (photo report confirmed -> +2); `test_same_incident_counts_once`; `test_fake_and_abusive_minus_15_honest_zero` (fake -15, abusive -15, not_true 0, outside_area 0; correct_pct ignores not_true); `test_reopen_changes_points`; `test_retracted_incident_no_points`; `test_tags` (new -> reliable -> trusted -> watch using a rules copy with small thresholds; watch on a recent fake; watch clears when the decision is older than 30 days, using a monkeypatched decided_at); `test_demo_levels` (demo True: Reliable after 3 confirmations); `test_no_reporter_no_profile`.
- [ ] Step 2: run; expect FAIL.
- [ ] Step 3: implement. Per reporter: events via report_reporters -> raw_items -> events; confirmed incidents = evidence stance `supports` + decision create/link + incident state != retracted; first = the reporter's earliest received_at in that incident <= the earliest received_at of all community events in it; proof = any of the reporter's events in that incident with report_type in `rewards.proof_report_types`; Watch recent = fake/abusive with review_decided_at >= now - `watch.recent_days`.
- [ ] Step 4: run; expect PASS.
- [ ] Step 5: commit.

### Task 3: Hint chip, Needs me now, endpoint, group reject reason

**Files:**
- Modify: `src/cheqworld/review/hints.py` (reporter chip), `config/alert_rules.yaml` (`hint_points.reporter_trusted: 10`, `reporter_reliable: 5`; chip texts), `src/cheqworld/api/routes_moderation.py` (`GET /v1/events/{event_id}/reporter`; `RejectIn.reject_reason`), `src/cheqworld/review/unverified.py` (`reject_group(..., reject_reason=None)`), `src/cheqworld/review/now.py` (only if needed: demo flag pass-through)
- Test: `tests/test_rewards_api.py`

**Interfaces:**
- Consumes: Task 2 `summaries_for_events`, `reporter_profile`.
- Produces: hint dict `{"code": "reporter_<tag>"|"reporter", "text", "text_hi", "count": points, "items": [], "tag", "points", "confirmed", "correct", "judged"}`. `hints_for_events` gains a keyword `demo: bool = False`; callers pass `settings.reward_demo_levels`.

- [ ] Step 1: tests: `test_reporter_chip_on_task_card` (via GET /v1/review/tasks); `test_needs_me_now_reliable_points`; `test_watch_chip_no_points`; `test_profile_endpoint_moderator_only_no_hash` (200 for MOD, 401 without login, 404 without reporter, the response contains neither the ID nor the hash); `test_group_reject_with_reason_counts_fake`; `test_public_api_never_shows_reporter` (GET /v1/alerts and /v1/reports/{id} have no "reporter"/"points").
- [ ] Step 2: run; expect FAIL.
- [ ] Step 3: implement.
- [ ] Step 4: run; expect PASS (also test_moderator_hints, test_needs_me_now).
- [ ] Step 5: commit.

### Task 4: Pages and docs

**Files:**
- Modify: `src/cheqworld/web/moderator.html` (REJECT gains `["not_true", "Not true (honest mistake)"]`, label "Only Fake and Abusive cost points"; group reject reason select; `.chip.hint.watch` red; "Reporter profile" section from `/v1/events/{id}/reporter`), `src/cheqworld/web/demo.html` (reporter ID in localStorage with try/catch + "New reporter" button + header on POST), `docs/FRONTEND_GUIDE.md`, `docs/API.md`, `docs/DECISIONS.md`, `docs/PROJECT_STATUS.md`, `docs/openapi.json` (`uv run cheqworld export-openapi`)
- Test: `tests/test_pages.py` (static checks: the strings are present)

- [ ] Step 1: page tests: moderator page contains "not_true" and "/reporter"; demo page contains "X-Reporter-Id".
- [ ] Step 2: run; expect FAIL. Step 3: implement. Step 4: PASS. Step 5: export openapi, ruff, full suite, commit.
