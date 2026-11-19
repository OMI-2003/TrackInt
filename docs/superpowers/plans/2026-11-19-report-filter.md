# Report Filter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every new community report passes a filter; a report that trips any check is held for the moderator (not shown at once, never pushed), with the reason on its review task.

**Architecture:** A new `screening` package: config-driven word lists with spelling clean-up, nonsense/no-hazard rules, sender history, and four yes/no questions asked to the SAME mDeBERTa model already used for report types. The pipeline adds `held_*` reasons to the review task; the unverified-group code and the fast-alert gate refuse held events.

**Tech Stack:** Python 3.12, FastAPI, async SQLAlchemy Core, PostgreSQL, transformers (existing mDeBERTa), pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-11-19-report-filter-design.md` (approved 19 Nov 2026). Builds on Part A (`docs/superpowers/specs/2026-11-19-part-a-foundations-design.md`) on branch `feature/part-a-foundations`.

## Global Constraints

- Run from `Project-Code/` with `export UV_PROJECT_ENVIRONMENT=../Local-Tools/venv`; after every task `uv run ruff check .` clean and `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q` green, 0 skipped.
- Do NOT run `cheqworld demo start/stop` or migrate the dev DB on this branch (dev DB is 0010; migration happens at merge).
- Held = not shown at once (no unverified group), never pushed (fast-alert gate refuses it, even with `UNVERIFIED_DISPLAY_ENABLED=false`), still a normal review task. Never delete, never auto-reject, never auto-block.
- Reason codes (exact): `held_abuse`, `held_sensitive`, `held_rumour_threat`, `held_nonsense`, `held_no_hazard`, `held_model_abusive`, `held_model_rumour`, `held_model_threat`, `held_model_sensitive`, `held_sender_history`; prefix `held_`.
- Values: `min_letters: 15`; `model_threshold: 0.80`; sender history `count: 2`, `days: 30`, decision `reject` only.
- Setting `SCREENING_ENABLED` default `true`. Only community reports (`source_type == user_report`) are screened.
- Word lists live in `config/screening.yaml` (versioned, commented, en / hi / hinglish); never in code. Omar reviews them before merge.
- Places of worship (mandir, masjid, gurudwara, temple, church, Kedarnath, Badrinath...) are NOT sensitive words (pilgrim-route reports mention them); community-identity, caste, religion-group and party/politics words are.
- Task priority is never lowered by holding (a rude landslide report stays high).

## Review Focus

1. A real emergency written rudely ("bc landslide aa gaya, road band") is held but stays in the queue with its normal (high) priority. Test in Task 2.
2. Uttarakhand place names containing a listed word as part of a longer word (`Shitlakhet`, `Assam`, `Gangolihat`, Hindi `रानीखेत`) are not held. Test in Task 1.
3. Numbers in real reports (`NH-58 km 120`, `2026`, `10:30`) are not turned into letters or flagged as nonsense by the look-alike mapping. Test in Task 1.
4. A voice note with an empty caption but a good transcript is not "too short" (letters counted on text + transcript). Test in Task 2.
5. Model switched off or failing to load: word rules still apply, no crash, no `held_model_*` reasons. Test in Task 2.

---

### Task 1: Screening config, spelling clean-up, word and nonsense rules

**Files:**
- Create: `config/screening.yaml`, `src/cheqworld/screening/__init__.py`, `src/cheqworld/screening/rules.py`
- Modify: `src/cheqworld/config_files.py` (loader), `src/cheqworld/config.py` (`screening_enabled: bool = True`), `.env.example`
- Test: `tests/test_screening_rules.py`

**Interfaces:**
- Produces:
  - `ScreeningRules(version: str, min_letters: int, model_threshold: float, sender_count: int, sender_days: int, lists: dict[str, dict[str, tuple[str, ...]]], model_questions: dict[str, str])` and `load_screening(config_dir: Path) -> ScreeningRules` (lru_cache, normalises list entries with `normalize`).
  - `rules.HELD_PREFIX = "held_"`; `rules.normalize(text: str) -> str`; `rules.word_reasons(cfg: ScreeningRules, text: str) -> list[str]` (subset of `held_abuse`, `held_sensitive`, `held_rumour_threat`, in that order); `rules.is_nonsense(cfg: ScreeningRules, text: str) -> bool`; `rules.held_reasons(reasons: list[str]) -> list[str]` (those starting with `held_`).
- `screening.yaml` shape: `version`, `min_letters`, `model_threshold`, `sender_history: {count, days}`, `lists: {abuse: {en, hi, hinglish}, sensitive: {...}, rumour_threat: {...}}`, `model_questions: {abusive: "This text is abusive, insulting or hateful.", rumour: "This text spreads a rumour or an unverified claim about a group of people.", threat: "This text threatens to hurt a person.", sensitive: "This text is about religion, caste, a community or politics."}`. Starter lists written by Claude, commented, broad (spelling variants included), with a header comment that Omar reviews them.
- `normalize`: casefold, NFC; inside tokens that contain a letter map `0→o 1→i 3→e 4→a 5→s 7→t @→a $→s !→i`; remove `* . _ - '` inside words; collapse a letter repeated 3+ times to one; join runs of single Latin letters separated by spaces (`k i l l` → `kill`). Tokens without letters are left alone.
- Matching: Latin entries (en + hinglish) on word boundaries with optional plural `s/es` (reuse `classification.keywords._en_pattern`) against `normalize(text)`; Devanagari entries as substrings of NFC text.
- `is_nonsense`: letters = characters whose Unicode category starts with `L` or `M`; nonsense if letters < `min_letters`, or fewer than 4 distinct letters, or a keyboard run (`asdf`, `qwer`, `zxcv`, `hjkl`) is a token, or at least half of the Latin tokens of length >= 5 have no vowel (`aeiouy`).

- [ ] **Step 1: Failing tests** `tests/test_screening_rules.py`:
  `test_abuse_spelling_tricks` (each of `"f*ck this road"`, `"chuuutiya log"`, `"b h e n c h o d"`, `"m@d@rch0d"`, `"मादरचोद"` -> `["held_abuse"]`);
  `test_sensitive_words` (`"Muslim log ne road band kiya"`, `"BJP ki rally se jam"`, `"dalit basti mein aag"`, `"हिंदू मुस्लिम झगड़ा"` -> include `held_sensitive`);
  `test_places_of_worship_are_not_sensitive` (`"Landslide near Kedarnath temple"`, `"मंदिर के पास भूस्खलन"`, `"masjid road waterlogged"` -> `[]`);
  `test_rumour_and_threat` (`"forward this to everyone"`, `"sabko bhejo jaldi"`, `"main tujhe maar dunga"`, `"जान से मार देंगे"` -> `["held_rumour_threat"]`);
  **Review Focus 2** `test_place_names_with_inner_words_kept` (`"Road blocked near Shitlakhet"`, `"Assam rifles convoy stuck"`, `"Gangolihat road closed"`, `"रानीखेत में भूस्खलन"` -> `[]`);
  **Review Focus 3** `test_numbers_untouched` (`normalize("NH-58 km 120 at 10:30 in 2026")` keeps `58`, `120`, `10:30`, `2026`; `is_nonsense` False for `"NH-58 km 120 road blocked by boulders"`);
  `test_nonsense` (True for `"asdf qwer"`, `"😡😡😡😡😡😡"`, `"aaaaaaaaaaaaaaaaaaaa"`, `"xkcd zxcvbn mnbvcx qwrtp"`, `"help"`; False for `"Landslide near Joshimath, road blocked"` and `"भारी बारिश से सड़क बंद है"`);
  `test_lists_have_all_languages` (each list has non-empty `en`, `hi`, `hinglish`);
  `test_held_reasons_helper`; `test_switch_defaults_on` (`Settings(_env_file=None).screening_enabled is True`).
- [ ] **Step 2: Run** `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q tests/test_screening_rules.py` -> FAIL (module missing).
- [ ] **Step 3: Implement** config file, loader, setting, `rules.py`.
- [ ] **Step 4: Run** -> PASS; then full suite.
- [ ] **Step 5: Commit** `"Report filter: word lists, spelling clean-up, nonsense rules"`.

### Task 2: Model questions, sender history, pipeline hold, queue filter

**Files:**
- Create: `src/cheqworld/screening/service.py`
- Modify: `src/cheqworld/classification/zero_shot.py` (add `ask`), `src/cheqworld/ingestion/pipeline.py` (call `screen` after `assess`, before the event is stored), `src/cheqworld/fast_alerts/groups.py` (`eligible` refuses held), `src/cheqworld/fast_alerts/gate.py` (`consider` refuses held), `src/cheqworld/api/routes_moderation.py` (`held` filter on `/v1/review/tasks`)
- Test: `tests/test_screening_pipeline.py` (fixture `ug` as in `tests/test_unverified_groups.py`; fake model via monkeypatch of `cheqworld.ingestion.pipeline.get_category_model` returning an object with `scores(text)` and `ask(text, questions)`)

**Interfaces:**
- Consumes: Task 1.
- Produces:
  - `ZeroShotCategories.ask(self, text: str, questions: dict[str, str], max_chars: int = 2000) -> dict[str, float]` (each value is a full hypothesis sentence; same entailment-vs-contradiction scoring as `scores`, same lock).
  - `async def sender_rejections(conn, raw_item_id: str, days: int) -> int` (count of OTHER raw items with the same `report_senders.sender_hash` received within `days` whose event `review_decision == 'reject'`).
  - `async def screen(conn, settings, cfg: ScreeningRules, *, raw_item_id: str, text: str, categories: list[str], fallback: str, model) -> list[str]` returning held reason codes (order: word reasons, `held_nonsense`, `held_no_hazard`, model reasons in `abusive, rumour, threat, sensitive` order, `held_sender_history`). `model` may be None or raise: then no model reasons (log once, no crash). Empty list when `settings.screening_enabled` is False.
  - Pipeline: for `user_report` only; `text` = analysis text (typed text + transcript + extracted text); `categories` = final labels (keywords + model merge); held reasons appended to `review.reasons` (task reasons too); priority unchanged; audit `event.held` with the reasons. `review_required` stays True.
  - `groups.eligible` and `gate.consider` return early when `held_reasons(event.review.reasons)`.
  - `GET /v1/review/tasks?held=include|only|exclude` (default `include`).

- [ ] **Step 1: Failing tests:** abusive report -> no group, no push (with `fast_alerts_enabled` on too), task reasons contain `held_abuse`, group list empty; clean landslide report -> group as before; **Review Focus 1** `"bc landslide aa gaya, road band, log fanse"` -> held (`held_abuse`) and task priority is `high` (not lowered); `"hello"` -> `held_nonsense` and `held_no_hazard`; `"Something happened"` (no hazard words, fake model low scores) -> `held_no_hazard`; fake model scoring `rumour` 0.85 on a polite rumour -> `held_model_rumour`, scoring 0.79 -> not held; **Review Focus 5** model None -> word rules still hold abuse, no `held_model_*`; model raising RuntimeError -> same, report still processed; **Review Focus 4** voice report: empty caption, transcript "Landslide near Gauchar, road blocked, buses stuck" (monkeypatch the speech step as `tests/test_speech.py` does) -> not `held_nonsense`; sender history: same sender (same IP) with 2 earlier reports rejected via `/v1/review/tasks/{id}/decision` -> third report `held_sender_history`; 1 rejection -> not held; `acknowledge` does not count; `SCREENING_ENABLED=false` -> nothing held; fast alerts with show-at-once OFF still refuse a held flood report; `held=only` lists only held tasks, `held=exclude` none of them; `held=bad` -> 422.
- [ ] **Step 2: Run** -> FAIL. **Step 3: Implement.** **Step 4: Run** -> PASS; full suite (existing fast-alert/group/feed tests unchanged and green).
- [ ] **Step 5: Commit** `"Report filter: model questions, sender history, held reports never public or pushed"`.

### Task 3: Sample reports, eval command, demo line, docs

**Files:**
- Create: `tests/fixtures/screening_examples.yaml` (~60 entries: `text`, `expect_held: bool`, `why`; English, Hindi, Hinglish; real hazards incl. rude ones, polite rumours, communal/political posts, threats, gibberish, adverts, clean reports, place-name traps)
- Modify: `src/cheqworld/cli.py` (`eval-screening`), `src/cheqworld/demo.py` (settings line "Report filter"), `docs/DECISIONS.md`, `docs/MODELS.md`, `docs/FRONTEND_GUIDE.md`, `docs/DATA_FLOW.md`, `docs/API.md`, `docs/openapi.json`
- Test: `tests/test_screening_eval.py`, `tests/test_demo.py`

**Interfaces:**
- Produces: `screening.service.evaluate(cfg, examples: list[dict], model) -> dict` returning `{"total", "held_correctly", "passed_correctly", "held_wrongly", "missed", "missed_examples": [...], "wrongly_held_examples": [...]}` using word rules + nonsense + no-hazard (keyword categories from the taxonomy) + model questions (no DB, no sender history); CLI `uv run cheqworld eval-screening [--no-model]` prints it.
- Demo line: name `"Report filter"`, detail `"on - reports with abuse, sensitive topics, rumours, threats, nonsense or no hazard are held for the moderator"` or `"off (SCREENING_ENABLED)"`.

- [ ] **Step 1: Failing tests:** `test_examples_file_is_balanced` (>= 60 entries, >= 25 held and >= 25 not held, every language present); `test_word_rules_on_examples_without_model` (`evaluate(..., model=None)`: `missed` <= 6 and `held_wrongly` == 0 for entries marked `"rules": true`); `test_eval_cli_runs_without_model`; demo line on/off test.
- [ ] **Step 2: Run** -> FAIL. **Step 3: Implement.** **Step 4: Run** -> PASS.
- [ ] **Step 5: Run the real model once on the Mac:** `uv run cheqworld eval-screening` -> record the numbers in `docs/MODELS.md` (and in the ledger); if the model holds more than 5 clean reports wrongly, raise `model_threshold` in `screening.yaml` to the lowest value with <= 2 wrong holds and record it.
- [ ] **Step 6: Docs:** DECISIONS "Report filter (approved by Omar 19 Nov 2026)" + "Fine-tuning before the MVP (Omar 19 Nov 2026, changes item 5 'no training')" with Part F terms (late December, ~500 Claude-written examples checked by Omar, no real user data, switched on only if better at both jobs, old model kept); MODELS.md (second job of mDeBERTa, eval numbers, Part F plan); FRONTEND_GUIDE (held reasons in plain words for the moderator page; `held` filter); DATA_FLOW (filter step); API.md + regenerate `docs/openapi.json` (`uv run cheqworld export-openapi`).
- [ ] **Step 7: Full check** ruff + full suite green, 0 skipped. **Commit** `"Report filter: sample reports, eval command, demo line, docs"`.
