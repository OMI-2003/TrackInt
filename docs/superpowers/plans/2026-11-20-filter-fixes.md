# Report filter fixes + Hold/Flag levels Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the two leaks found in the final review, make the report filter fail safe, and add a FLAG level (shown + "please check") next to HOLD so everyday Uttarakhand reports are no longer held by mistake.

**Architecture:** Reason codes on the event/task carry the level and the matched word (`held_sensitive:dharm`, `flag_sensitive:sikh`). `held_*` keeps today's meaning (not public, never pushed); `flag_*` is shown like a clean report but never triggers a push and is never a witness. Lists and numbers live in `config/screening.yaml` (v2). A moderator `release` action turns a held report into a shown one. Migration 0011 (not yet applied anywhere) gains `events.reject_reason` and a severity check/backfill.

**Tech Stack:** Python 3, FastAPI, SQLAlchemy Core (async), PostgreSQL+PostGIS, Alembic, pytest, PyYAML.

**Spec:** `docs/superpowers/specs/2026-11-20-filter-fixes-design.md` (approved 20 Nov 2026). Builds on `docs/superpowers/specs/2026-11-19-report-filter-design.md` and `...-part-a-foundations-design.md`.

## Global Constraints

- Branch `feature/part-a-foundations`; every task ends with `uv run ruff check .` clean and `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q` all green, 0 skipped (`UV_PROJECT_ENVIRONMENT=../Local-Tools/venv`).
- A report with any `held_*` reason is never shown at once and never pushed, with any switch combination. Only a moderator action (publish / confirm / release) shows it.
- A report with a `flag_*` reason (and no `held_*`) is shown like a clean report, never triggers a push by itself and never counts as a witness.
- Reason format: `<level>_<kind>` or `<level>_<kind>:<matched entry>`; level is `held` or `flag`. Queue filters match reasons that START with `held_` / `flag_` (never `fast_alert_held_back`).
- All words, thresholds and numbers in `config/screening.yaml` (version `2026.11-r2`); no new model download, no model training (Part F).
- Public API shape unchanged (frontend guide stays valid); only moderator API grows.
- Do NOT run `cheqworld demo start/stop` or migrate the dev DB in this plan (merge step does that).
- Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. A held report and a clean report of the same event from two people: no push, and the held report never appears in a group's members, count, text or title. Test in Task 1.
2. `screening.yaml` broken (missing key / bad YAML) while the worker runs: reports still reach the queue as `held_filter_error`, nothing public. Test in Task 2.
3. Identity word inside a place or person name used every day (`Sikh pilgrims stuck near Hemkund Sahib`, `Rajput regiment helping`, `Thakur ji ka ghar gira`, `पंचायत चुनाव ड्यूटी वाले लोग फंसे`) is shown (flag only); the same word with blame (`landslide sikh logon ki wajah se hua`) is held. Test in Task 3.
4. Releasing a held report that is a copy of a public group's report joins that group (one pin), and releasing twice -> 409. Test in Task 5.
5. Two phone numbers side by side and a date with year in the same report: both numbers removed, the date kept. Test in Task 8.

---

### Task 1: Close the leaks (witness + quick confirm)

**Files:**
- Modify: `src/cheqworld/screening/rules.py` (add `FLAG_PREFIX`, `flag_reasons`, `filter_reasons`)
- Modify: `src/cheqworld/fast_alerts/gate.py` (`clean_witness`, `consider`)
- Modify: `src/cheqworld/review/unverified.py` (quick confirm title/summary), `src/cheqworld/review/service.py:151` (default title)
- Test: `tests/test_filter_leaks.py`

**Interfaces:**
- Produces: `rules.FLAG_PREFIX = "flag_"`; `flag_reasons(reasons: list[str]) -> list[str]`; `filter_reasons(reasons) -> list[str]` (held + flag); SQL helper `gate.no_filter_reason() -> ColumnElement` = `NOT (',' || array_to_string(events.review_reasons, ',') LIKE '%,held\_%' OR ... '%,flag\_%')`, used inside `clean_witness`.

- [ ] **Step 1: Failing tests** (fast alerts on, show-at-once on, real DB like `tests/test_fast_alert_*.py`):
  - `test_held_report_is_never_a_witness`: sender A posts a `fire` report held (`held_sensitive`, e.g. text with an always-hold word), sender B posts a clean `fire` report 200 m away 10 min later -> no notification rows, B's group `pushed is False`, A's event id not in `fast_alert_events`.
  - `test_flagged_report_is_never_a_witness`: same with A flagged (`flag_sensitive:sikh`) -> no push; A IS a member of the display group (flag is shown).
  - `test_flagged_report_never_triggers_a_push`: single-report `flood` rule, report flagged -> group exists, `pushed is False`.
  - `test_quick_confirm_without_title_uses_system_title`: report `"Landslide near the village, call 9876543210 for help"` -> confirm with `basis` only -> incident title has no digits and equals `messages.text(rules, "alert_title", ...)` English form for that hazard/place; summary contains no `9876543210`.
  - `test_quick_confirm_keeps_hidden_text_hidden`: hide-text then confirm -> incident summary is `None` (or the moderator's `summary` if given), never the group's `public_text`.
  - `test_decide_create_incident_default_title_is_clean`: per-report `create_incident` with no title -> title never contains the phone number (falls back to the system title).
- [ ] **Step 2: Run** `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q tests/test_filter_leaks.py` -> FAIL.
- [ ] **Step 3: Implement.** `clean_witness` appends `no_filter_reason()`; `consider` returns `None` for `flag_reasons(...)` after the join-existing-alert step (a flagged report may still JOIN an already active alert via `_active_alert_of`, never start or upgrade one). Quick confirm: `title = title or system_title(rules, group)`; `words = summary or (None if group["text_hidden"] else group["public_text"])`; member fallback only through `clean_public_text` and only for members without `held_*`. `service.decide`: `title or system title from categories+place_name` (helper `default_title(rules, categories, place_name) -> str` in `review/service.py`).
- [ ] **Step 4: Run** the new tests -> PASS; full suite green.
- [ ] **Step 5: Commit** `"Filter fixes: held/flagged reports never witnesses; quick confirm never publishes raw or hidden text"`.

### Task 2: Fail safe + config check at start

**Files:**
- Modify: `src/cheqworld/ingestion/pipeline.py:153-162`, `src/cheqworld/main.py` (lifespan), `src/cheqworld/jobs/worker.py` (`run_forever` start), `src/cheqworld/demo.py` (Report filter check), `src/cheqworld/config_files.py` (`load_screening` validation)
- Test: `tests/test_filter_failsafe.py`, `tests/test_demo.py`

**Interfaces:**
- Produces: `FILTER_ERROR = "held_filter_error"` in `screening/rules.py`; `config_files.ScreeningConfigError(ValueError)` raised by `load_screening` with a message naming the missing key/list; `screening.service.check_config(config_dir: Path) -> str | None` (None = OK, else the error text).

- [ ] **Step 1: Failing tests:**
  - `test_filter_error_holds_report`: monkeypatch `pipeline.screen_report` to raise `RuntimeError` -> report processed, task exists, reasons contain `held_filter_error`, no group, job not retried (status done).
  - `test_broken_config_holds_report`: `config_dir` copy with `screening.yaml` missing `lists.abuse` -> same outcome; `load_screening.cache_clear()` in fixture.
  - `test_load_screening_names_missing_key`: raises `ScreeningConfigError` containing `"abuse"`.
  - `test_demo_check_reports_broken_filter_config`: demo check line "Report filter" is level FAIL with the error text when `check_config` returns text.
- [ ] **Step 2: Run** -> FAIL.
- [ ] **Step 3: Implement.** Pipeline: `try: held = await screen_report(...)` / `except Exception: log.exception(...); held = [FILTER_ERROR]` (load_screening inside the try). Lifespan and worker start call `check_config` and log an ERROR line (do not refuse to start: reports must keep reaching the queue). `load_screening` validates required keys for v2 (Task 3 lists) and model question fields.
- [ ] **Step 4: Run** -> PASS; full suite.
- [ ] **Step 5: Commit** `"Filter fixes: screening errors hold the report instead of losing it; config checked at start"`.

### Task 3: Screening v2 - hold/flag lists, matched word, fewer false holds

**Files:**
- Modify: `config/screening.yaml` (v2 layout below), `src/cheqworld/config_files.py` (`ScreeningRules`), `src/cheqworld/screening/rules.py`
- Test: `tests/test_screening_rules.py` (update), new cases in it

**Interfaces:**
- Consumes: `FLAG_PREFIX`, `flag_reasons` (Task 1).
- Produces:
  - `ScreeningRules` fields: `lists: dict[str, dict[str, tuple[str, ...]]]` with keys `abuse, always_hold, identity, conflict, threat, rumour, chain`; `allow: frozenset[str]` (Devanagari), `allow_latin: tuple[str, ...]` (normalized phrases), `whole_word_hi: frozenset[str]`; `min_letters`; `sender_count`, `sender_days`, `sender_reasons: frozenset[str]`; `campaign_copies: int`, `campaign_minutes: int`; `model_questions: dict[str, str]`, `model_flag_at: dict[str, float]`, `model_hold_at: dict[str, float]`.
  - `word_reasons(cfg, text: str) -> list[str]` with codes: abuse -> `held_abuse:<w>`; always_hold -> `held_sensitive:<w>`; identity + conflict -> `held_sensitive:<identity>+<conflict>`; identity alone -> `flag_sensitive:<w>`; threat -> `held_threat:<w>`; rumour -> `held_rumour:<w>`; chain -> `flag_chain:<w>`. One reason per list (first match).
  - `is_nonsense(cfg, text: str, high_impact: bool = False) -> bool`.

`config/screening.yaml` v2 layout (Claude writes the lists; Omar reads them once after this task):
```yaml
version: "2026.11-r2"
min_letters: 15            # letters + digits in text + transcript
sender_history: {count: 2, days: 30, reasons: [fake, abusive]}
campaign: {copies: 3, minutes: 10}
lists:
  abuse:       {en: [...], hi: [...], hinglish: [...]}   # HOLD
  always_hold: {...}   # HOLD alone: danga/दंगा/dange, sampradayik/सांप्रदायिक, love jihad, land jihad, ghuspaithiye/घुसपैठिए, communal, jihadi
  identity:    {...}   # FLAG alone: hindu, muslim, sikh, christian, caste, dalit, brahmin, rajput, thakur, religious, election/चुनाव/chunav, bjp, congress, pakistani, bangladeshi, rohingya, outsiders/bahari log, dharm/dharam/धर्म ...
  conflict:    {...}   # with identity -> HOLD: "ki wajah se", "ke karan", "because of", "ne kiya", "ne kara", "blame", "dosh", "दोषी", "jimmedar", "zimmedar", "bhagao", "nikalo", "attack", "hamla", "हमला", "saazish", "साजिश", "conspiracy"
  threat:      {...}   # HOLD: maar dunga, kill you, dekh lunga, jala denge ...
  rumour:      {...}   # HOLD: pakki khabar, before it gets deleted, viral message, viral karo ...
  chain:       {...}   # FLAG alone: please share, share this, share karo, sabko bhejo, forward this, aage bhejo ...
allow: [धर्मशाला, धर्मपुर, ठाकुरद्वारा, सालासर, सालाना, धर्मस्थल, धर्मार्थ, धर्मेंद्र]
allow_latin: ["b.c. khanduri", "bc khanduri"]
whole_word_hi: [साला, साली, चमार, धर्म]
model_questions:
  abusive:  {question: "This text is abusive, insulting or hateful.", flag_at: 0.80, hold_at: 0.90}
  violence: {question: "The writer says they will attack or kill someone.", flag_at: 0.80, hold_at: 0.90}
  hate:     {question: "This text expresses hatred toward people.", flag_at: 0.85, hold_at: 0.92}
```

- [ ] **Step 1: Failing tests** (pure functions, no DB):
  - `test_identity_alone_flags` -> `"Sikh pilgrims stuck near Hemkund Sahib due to snow"` -> `["flag_sensitive:sikh"]`; `"Rajput regiment helping in rescue at Dharali"`, `"Thakur ji ka ghar baarish mein gir gaya"`, `"पंचायत चुनाव ड्यूटी वाले लोग फंसे"`, `"Polling party stranded due to landslide"` -> only `flag_*` reasons, no `held_*`.
  - `test_identity_with_conflict_holds` -> `"landslide sikh logon ki wajah se hua"` -> `["held_sensitive:sikh+ki wajah se"]`; `"ये भूस्खलन मुस्लिम लोगों की साजिश है"` -> one `held_sensitive:...`.
  - `test_always_hold` -> `"Haldwani mein danga ho raha hai"` -> `held_sensitive:danga`.
  - `test_chain_alone_flags` -> `"Badrinath highway blocked at Lambagad due to landslide, please share"` -> `["flag_chain:please share"]`; `"pakki khabar, sabko bhejo, dam toot gaya"` -> contains `held_rumour:pakki khabar`.
  - `test_threat_holds` -> `"maar dunga tujhe"` -> `held_threat:maar dunga`.
  - `test_false_holds_fixed` -> `"सालाना मेले में भगदड़, लोग घायल"`, `"B.C. Khanduri marg par jam laga hai"`, `"धर्मस्थल के पास भूस्खलन"` -> `[]`.
  - `test_whole_word_hindi_still_catches` -> `"साला सड़क बंद"` -> `held_abuse:साला`.
  - `test_trailing_bang_still_abuse` -> `"shit! road gone"` -> `held_abuse:...`, and `"bc!"` alone -> `held_abuse`.
  - `test_nonsense_counts_digits_and_high_impact` -> `is_nonsense(cfg, "Landslide NH-58", high_impact=True) is False`; `is_nonsense(cfg, "बादल फटा धराली", high_impact=True) is False`; `is_nonsense(cfg, "help", high_impact=False) is True`; old nonsense cases unchanged.
  - Update existing `test_lists_have_all_languages` for the 7 lists (conflict may have empty `hi`? no: every list has en, hi, hinglish).
- [ ] **Step 2: Run** `uv run pytest -q tests/test_screening_rules.py` -> FAIL.
- [ ] **Step 3: Implement.** `_LOOKALIKE` without `!`; `_token` maps `!` to `i` only when inside a word (`(?<=\w)!(?=\w)`), strips trailing `!`. Latin `allow_latin` phrases are removed from the normalized text before matching. Hindi entries in `whole_word_hi` match only as a whole Devanagari word; others keep start-of-word + `allow`. `held_reasons` unchanged (prefix).
- [ ] **Step 4: Run** -> PASS; full suite (fix tests that asserted old codes `held_rumour_threat` / bare `held_sensitive`).
- [ ] **Step 5: Commit** `"Filter fixes: hold/flag word lists with the matched word; fewer false holds"`.

### Task 4: Model flag/hold levels, high-impact rule, pipeline wiring, re-measure

**Files:**
- Modify: `src/cheqworld/screening/service.py` (`model_reasons`, `content_reasons`, `screen`, `evaluate`), `src/cheqworld/ingestion/pipeline.py` (pass `high_impact`), `src/cheqworld/cli.py` (`eval-screening` prints held/flagged), `tests/fixtures/screening_examples.yaml` (+25 short real-style reports, field `expect: shown | flagged | held` replacing `held`)
- Test: `tests/test_screening_service.py` (or the existing Task-2 filter test file), `tests/test_screening_eval.py`

**Interfaces:**
- Consumes: Task 3 `ScreeningRules.model_flag_at/model_hold_at`.
- Produces: `model_reasons(cfg, text, model, high_impact: bool = False) -> list[str]` -> `held_model_<q>` if score >= hold_at and not high_impact, `flag_model_<q>` if score >= flag_at (or >= hold_at with high_impact); `content_reasons(cfg, text, categories, fallback, model, high_impact=False)`; `screen(conn, settings, cfg, *, raw_item_id, text, categories, fallback, model, high_impact: bool, duplicate_of: str | None) -> list[str]` (duplicate_of used in Task 6); `evaluate(...)` returns counts `shown_ok, flagged_ok, held_ok, wrong` + example lists.

- [ ] **Step 1: Failing tests:** fake model `hate=0.86` on `"Landslide!!! Road blocked!!!"` with `high_impact=True` -> `["flag_model_hate"]`; same score, `high_impact=False`, text `"those people are dirty"` -> `flag_model_hate` (0.86 < 0.92 hold); `hate=0.95`, not high impact -> `held_model_hate`; `hate=0.95`, high impact -> `flag_model_hate`; `0.84` -> `[]`. Pipeline: flagged report (fake model or `flag_sensitive` text) gets a display group (`pushed False`) and its task reasons contain the flag; held report gets none. Eval: fixture loads with `expect`, `evaluate` counts each level.
- [ ] **Step 2: Run** -> FAIL. **Step 3: Implement** (pipeline computes `high_impact = any(ctx.taxonomy.is_high_impact(c.label) for c in categories)`).
- [ ] **Step 4: Run** -> PASS; full suite. Then real-model check: `uv run cheqworld eval-screening` (model on) and `--no-model`; save output to `.superpowers/sdd/2026-11-20-filter-fixes/eval-v3.json`. Target: 0 clean reports held, every `expect: held` example held or flagged. If a clean report is held by a model question, raise only that question's `hold_at` (record the numbers in docs/MODELS.md).
- [ ] **Step 5: Commit** `"Filter fixes: model questions flag or hold, never hold a clear hazard; re-measured"`.

### Task 5: Moderator workflow - flagged filter, release, no auto-close of held

**Files:**
- Modify: `src/cheqworld/api/routes_moderation.py` (queue `flagged=` filter + sort, `POST /review/tasks/{task_id}/release`), `src/cheqworld/review/service.py` (`release_task`), `src/cheqworld/fast_alerts/queue_tools.py` (`auto_close_noise`)
- Test: `tests/test_filter_release.py`

**Interfaces:**
- Consumes: `held_reasons`, `flag_reasons`; `fast_alerts.groups.track(conn, settings, rules, taxonomy, event)`.
- Produces: `service.release_task(conn, settings, rules, taxonomy, task_id: str, actor) -> dict` returning `{"task_id", "event_id", "group_id": str | None, "released": [reasons]}`; reason added `released_by_moderator`; audit `event.released`. Raises `Conflict` if the task has no `held_*` reason or is done; `NotFound` for unknown id. Queue param `flagged: Literal["include","only","exclude"]`; order = urgent/high priority first, then tasks with a `flag_*` reason, then the rest (within priority, by created_at).

- [ ] **Step 1: Failing tests:** release held clean-looking report -> 200, event/task reasons have no `held_*`, contain `released_by_moderator`, a display group exists with it as member, no notification row; release again -> 409; release a task without hold -> 409; release a held copy of a report already in a public group -> joins that group (`report_count` 2, still one group) (Review Focus 4); `flagged=only` lists only flagged; `flagged=exclude` none; flagged task listed before a normal-priority unflagged older task; held low-priority task older than `auto_close_after_hours` is NOT auto-closed; non-moderator -> 403.
- [ ] **Step 2: Run** -> FAIL. **Step 3: Implement** (release removes `held_*` from `events.review_reasons` and `review_tasks.reasons`, reloads the event via `get_event`, then `track(...)`; never calls the gate - no push). `auto_close_noise` adds `not_(held)` with the same `,held\_` pattern.
- [ ] **Step 4: Run** -> PASS; full suite.
- [ ] **Step 5: Commit** `"Filter fixes: release action, flagged queue filter, held reports never auto-closed"`.

### Task 6: Copies and campaigns

**Files:**
- Modify: `src/cheqworld/screening/service.py` (`copy_reasons`), `src/cheqworld/ingestion/pipeline.py` (pass `duplicate.duplicate_of`)
- Test: `tests/test_filter_copies.py`

**Interfaces:**
- Produces: `async copy_reasons(conn, cfg, *, raw_item_id: str, duplicate_of: str | None) -> list[str]`: `held_copy` when the root event has a `held_*` reason other than `held_sender_history`, `held_filter_error`, `held_no_hazard`, `held_nonsense`; `held_campaign` when this report is the `campaign.copies`-th or later report (root + copies, distinct sender hashes) within `campaign.minutes`. Called from `screen`.

- [ ] **Step 1: Failing tests:** abusive report from A held; exact copy from B -> `held_copy`; near-text copy -> `held_copy`; copy of a nonsense-held report -> no `held_copy`; same clean text from 3 senders within 10 min -> 1st and 2nd shown, 3rd `held_campaign`; 3 copies from the SAME sender -> no campaign hold (sender counted once); 3rd copy after 11 min -> not held.
- [ ] **Step 2: Run** -> FAIL. **Step 3: Implement.** **Step 4: Run** -> PASS; full suite.
- [ ] **Step 5: Commit** `"Filter fixes: copies of held reports and copy campaigns are held"`.

### Task 7: Sender history counts only fake/abusive rejections

**Files:**
- Modify: `migrations/versions/0011_part_a.py` (add `events.reject_reason` Text + check constraint `reject_reason IS NULL OR reject_reason IN ('fake','abusive','outside_area','old','duplicate','other')`; downgrade drops it), `src/cheqworld/db/tables.py`, `src/cheqworld/api/routes_moderation.py` (`DecisionIn.reject_reason`), `src/cheqworld/review/service.py` (`decide` stores it; `apply_to_related` passes it on), `src/cheqworld/screening/service.py` (`sender_rejections`)
- Test: `tests/test_filter_sender_history.py` (move/extend the existing sender-history tests)

**Interfaces:**
- Produces: `DecisionIn.reject_reason: Literal["fake","abusive","outside_area","old","duplicate","other"] | None` (only allowed with `decision=reject`, else 422); `sender_rejections(conn, raw_item_id, days, reasons: frozenset[str]) -> int` counting rejections with `reject_reason in reasons` and `review_decided_at` later than the sender's latest `create_incident`/`link_to_incident` decision.

- [ ] **Step 1: Failing tests:** 2 rejections `fake` -> 3rd report `held_sender_history`; 2 rejections `outside_area` -> not held; 1 `fake` + 1 `abusive` -> held; 2 `fake` then a confirmed report (create_incident) then new report -> not held; reject without reason -> not counted; `reject_reason` with `decision=acknowledge` -> 422; migration test: 0011 adds column and constraint (extend the existing migration test).
- [ ] **Step 2: Run** -> FAIL. **Step 3: Implement.** **Step 4: Run** -> PASS; full suite.
- [ ] **Step 5: Commit** `"Filter fixes: only fake/abusive rejections count; a confirmed report clears the sender"`.

### Task 8: Taxonomy wording + public text cleaning

**Files:**
- Modify: `config/taxonomy.yaml` (bump version), `src/cheqworld/classification/keywords.py` (`_en_pattern` endings), `src/cheqworld/core/public_text.py`
- Test: `tests/test_keywords.py` (or existing classification test file), `tests/test_public_text.py`

**Interfaces:**
- Produces: `_en_pattern(term)` allows endings `s|es|ed|d|ing` for English terms; Hinglish stem keywords listed explicitly in the taxonomy (gira, giri, gire, gir gaya; tuta, toota, tooti, toot gaya; phata, phati, fat gaya). New/extended categories (reuse existing labels where they fit; add a label only if none fits, with its `zero_shot.yaml` question and `alert_rules.yaml` severity/topic/hindi name): building/house collapse -> existing structural label; cracks/subsidence -> landslide; river rising -> flood; tree fall -> road_blocked; wildlife attack -> new `wildlife_attack` (topic Health & rescue, severity high, Hindi "जंगली जानवर का हमला").

- [ ] **Step 1: Failing tests:** categories (not `other`) for: `"patthar gire road pe"`, `"pul tuta Gauchar mein"`, `"gaadi khai mein giri"` (accident), `"pahad gira"`, `"ghar gir gaya baarish mein"`, `"nadi ka paani badh raha hai"`, `"घर में दरारें आ गई जोशीमठ में"`, `"Cracks in houses at Joshimath, land sinking"`, `"Bear attacked a woman in Chamoli"`, `"guldar ne bachche par hamla kiya"`; no new false category for `"Thakur ji ka ghar"`. Public text: `"call 9876543210 9876543211"` -> both removed; `"98765 43210 2026"` -> phone removed, `2026` kept; `"(0135) 2712345"` and `"98765.43210"` removed; `"Landslide on 19 Nov 2026 near Joshimath"` unchanged; `"jam at 10 am 2026"` unchanged; `"NH 58 km 1234"` unchanged; `"UK07 AB 1234 overturned"` plate removed; Devanagari-digit phone still removed; Aadhaar `"1234 5678 9012"` removed.
- [ ] **Step 2: Run** -> FAIL. **Step 3: Implement** (phones by shape: `(?:\+?91[\s-]?)?[6-9]\d{4}[\s-.]?\d{5}`, landline `\(?0\d{2,4}\)?[\s-]?\d{6,8}`, Aadhaar `\d{4}\s?\d{4}\s?\d{4}`; plates only with an Indian state code list `AN|AP|AR|AS|BR|CG|CH|DD|DL|DN|GA|GJ|HP|HR|JH|JK|KA|KL|LA|LD|MH|ML|MN|MP|MZ|NL|OD|OR|PB|PY|RJ|SK|TN|TR|TS|UK|UA|UP|WB`).
- [ ] **Step 4: Run** -> PASS; full suite; `uv run cheqworld eval-categories` (if present) shows no drop vs docs/MODELS.md.
- [ ] **Step 5: Commit** `"Filter fixes: everyday Hinglish hazard wording; phones and plates cleaned by shape"`.

### Task 9: Minors, migration severity, docs, demo line

**Files:**
- Modify: `src/cheqworld/fast_alerts/gate.py` / `groups.py` (re-check partners under `district_lock`), `migrations/versions/0011_part_a.py` (check `fast_alerts.severity IN ('low','moderate','high','critical') OR NULL`; backfill `incidents.severity` from categories via the rules' mapping in a data step), `src/cheqworld/screening/service.py` (docstring), `config/alert_rules.yaml` (remove unused `cancelled`/`hidden` timeline texts or mark "not sent: answers 410"), `src/cheqworld/demo.py` (Report filter line: "on - held: abuse, threats, rumours, community blame, nonsense, no hazard; flagged: shown + please check"), docs `API.md`, `DATA_FLOW.md`, `MODELS.md`, `DECISIONS.md` (Hold/Flag + B1 + release, 20 Nov), `FRONTEND_GUIDE.md` (reason list: new codes; public API unchanged), `docs/openapi.json`, design doc 19 Nov layer list note
- Test: `tests/test_unverified_groups.py` (concurrent first reports), migration test, `tests/test_demo.py`, `test_exported_openapi_is_up_to_date`

- [ ] **Step 1: Failing tests:** two first reports of one event processed concurrently (`asyncio.gather`, separate connections, both with no partners at start) -> exactly one group; migration: inserting `fast_alerts.severity='bad'` fails; an incident created before 0011 gets a severity after upgrade; demo line text.
- [ ] **Step 2: Run** -> FAIL. **Step 3: Implement** (after taking `district_lock`, look for an active group of the same hazard within `rules.unverified` radius/window and join it instead of creating). Regenerate openapi.
- [ ] **Step 4: Run** -> PASS; ruff + full suite.
- [ ] **Step 5: Commit** `"Filter fixes: one group under the lock, migration checks, docs"`.

After Task 9: fresh whole-branch reviewer (base 54f440f), fix Critical/Important test-first, Omar reads `config/screening.yaml`, then the merge steps in `resume-here.md`.
