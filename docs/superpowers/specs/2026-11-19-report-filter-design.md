# Report filter (screening) before anything goes public - design

Status: APPROVED by Omar on 19 Nov 2026. Addition to Part A, built on the same branch
(`feature/part-a-foundations`) before Part A is merged.

## Intent and why

Omar (19 Nov): "as soon as a new report comes it has to get filtered through rules, not everything
gets pushed - if someone tries to send really fake and bad things it should be filtered out", and
"anything that can harm anyone's sentiment should not be immediately posted". Part A shows every
usable report at once as UNVERIFIED; this filter decides which reports are **held for the
moderator** instead.

## Decisions (Omar, 19 Nov evening, MCQs)

- A report that fails any check is **held**: not shown at once, never pushed, kept in the
  moderator queue with the reason(s) shown; the moderator can still publish it if it is real.
- Hold for: abuse / hate / obscene; nonsense or too short (< 15 real characters); no hazard found;
  rumour / threat words; **anything that can hurt anyone's sentiment**; sender history.
- Sender history: 2 of the sender's reports rejected in the last 30 days -> new reports held.
  Blocking stays the admin's manual action.
- Approach 2 (chosen): word lists + spelling clean-up + the **same** mDeBERTa model already used
  for report types, asked extra yes/no safety questions. No new download. Rs 0.
- Fine-tuning that model for both jobs comes later as **Part F (late December)**, on ~500
  Claude-written, Omar-checked examples (no real user data), switched on only if better at both
  jobs on held-out test reports. This changes the 5 Nov rule "no fine-tuning in the MVP"
  (DECISIONS item 5) - logged in DECISIONS with this design.

## Approaches considered

1. Word lists only - misses abuse without listed words, sarcasm, polite rumours.
2. **Word lists + existing model's yes/no questions (chosen)** - no download; catches more; when
   the model is unsure we hold (safety first); tested on ~60 sample reports first.
3. Word lists + a new dedicated abuse model - ~1 GB download, slower, and does not cover rumours or
   local "sentiment" topics; option 2 covers more for zero extra.

## Design

**Where:** in the pipeline, right after categories are known and before the unverified group and
the fast-alert gate (`ingestion/pipeline.py`). New module `screening/` with
`screen(settings, rules, event, sender_rejections) -> list[str]` (hold reasons). Any reason ->
event and task get `held:<reason>`, no group is created and the gate is not run (no push). Applies
to community reports only. Reports are still stored and reviewed exactly as today.

**Layers (each a reason code):**
1. `held_abuse` - abuse/hate/obscene word lists (English, Hindi Devanagari, Hinglish).
2. `held_sensitive` - **any** mention of religion, caste, community, region-vs-region conflict or
   politics/parties (Omar's "sentiment" rule; tone does not matter - disaster reports rarely need
   these words).
3. `held_rumour_threat` - chain-message and rumour phrases ("forward this", "sabko bhejo", "share
   karo", "viral", "pakki khabar"), threats ("maar dunga", "kill you", "dekh lunga"), personal
   attacks.
4. `held_nonsense` - fewer than 15 letters (any script) in the report's text + transcript, only
   emojis/symbols, one character repeated, keyboard runs (asdf, qwerty), long Latin words without
   vowels.
5. `held_no_hazard` - no category found except "other".
6. `held_model_<question>` - (changed after measuring: three questions abusive / violence / hate,
   and since 20 Nov flag/hold levels - see 2026-11-20-filter-fixes-design.md and docs/MODELS.md)
   the mDeBERTa model answers four questions ("This text is abusive or
   hateful.", "This text spreads a rumour or unverified claim about a group of people.", "This text
   threatens a person.", "This text is about religion, caste or politics."); score at or above the
   threshold (start 0.80, in config) holds. Only when CATEGORY_MODEL_ENABLED; same model object,
   one extra call per report.
7. `held_sender_history` - 2+ of the same sender's reports with decision `reject` in 30 days
   (anonymous sender code, already kept 30 days).

**Spelling clean-up before matching** (so `f*ck`, `chuuutiya`, `k i l l`, `m@rd0`, mixed case,
extra spaces still match): lower case, Unicode NFC, symbols inside words removed, look-alike
digits/symbols mapped (0->o, 1->i, 3->e, 4->a, 5->s, @->a, $->s), letters repeated 3+ times
collapsed, single letters separated by spaces joined. Devanagari lists match as substrings, Latin
lists on word boundaries (plural endings allowed), as the hazard keywords do.

**Word lists** live in a new settings file `config/screening.yaml` (versioned, with comments), so
Omar or a moderator can add words without code. Claude writes the starter lists; **Omar reads them
once** (Hindi and local slang) before merge, together with the Hindi texts of Part A.

**Moderator view:** held reasons appear in the task's `reasons` (shown in plain words in the
queue); the review queue gets `held=only|exclude` filter; nothing changes about publishing.

**Settings:** `SCREENING_ENABLED` (default **true**: holding is always the safe side);
`screening.model_threshold` 0.80 in config. `demo check` shows "Report filter: on".

**Test set and measurement:** `tests/fixtures/screening_examples.yaml` - ~60 hand-written
reports (real hazards in rude words, polite rumours, communal posts, gibberish, clean reports in
English/Hindi/Hinglish) with the expected hold/not-hold. Unit tests use a fake model; a CLI
`cheqworld eval-screening` runs the real model on the Mac and prints how many were held correctly
/ wrongly (MODELS.md gets the numbers). These examples are the start of the Part F training set.

## Non-goals

- Detecting named private people automatically (Part F / later); the cleaning already removes
  phone numbers, IDs and plates.
- Images (photos are never public in the MVP).
- Auto-reject or auto-block (Omar chose hold).

## Anti-goals

- A real emergency never reaches the moderator (holding never deletes; the report stays in the
  queue, and serious-category held reports keep their high priority).
- Abuse or communal content shown publicly, even for a minute.
- Word lists in code (they must be editable without a release).

## Size

About 1 day, on the Part A branch; then the fresh final review covers Part A + the filter
together, then Omar checks the Hindi texts + word lists, then merge.
