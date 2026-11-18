# Four Small Fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Fewer false "place unclear" results, current source notes, place names on GPS incidents, and a MOCK/real filter for moderators.
**Architecture:** `ingestion/location.py` gains an ignore-word set (from new `config/places.yaml`) and a size rule; `review/service.decide` fills `place_name` via `fast_alerts.places.nearest_place`; moderation list routes get a `mock` query parameter.
**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy Core, PostgreSQL+PostGIS, pytest, ruff.
**Spec:** `docs/superpowers/specs/2026-11-18-small-fixes-design.md`

## Global Constraints
- Ignore words exactly as in the spec (en + hi), compared after NFC + casefold; longer names unaffected.
- Big kinds: `city`, `town`; small kinds dropped when a big one matches: `village`, `hamlet`, `locality`, `isolated_dwelling`, `suburb`, `neighbourhood`.
- `mock` parameter values `include` (default), `only`, `exclude`; with MOCK_MODE=false MOCK items stay hidden whatever the value.
- Ruff clean, full pytest green, 0 skipped.

## Review Focus
- A report naming only an ignore word (e.g. "Ghat") → location missing, not a hamlet (Task 1 `test_ignore_word_alone_is_not_a_place`).
- Hindi substring matching: a Hindi place name inside a longer Hindi word still works ("नैनीताल") (Task 1 `test_longer_names_still_match`).
- Two real towns named in one report stay ambiguous (Task 1 `test_two_towns_stay_ambiguous`).
- Incident whose report already named a place keeps that name (Task 3 `test_named_place_kept`).
- `mock=only` with MOCK_MODE=false returns nothing (Task 4 `test_mock_only_without_mock_mode_is_empty`).

### Task 1: Place matching (ignore words + bigger places win)
Files: Create `config/places.yaml`; Modify `src/cheqworld/config_files.py` (`load_place_rules(config_dir) -> PlaceRules(ignore: frozenset[str], big_kinds, small_kinds)`), `src/cheqworld/ingestion/location.py` (`match_places(text, places, rules=None)`; select `p.c.kind`; drop small when big present); Test `tests/test_geo.py` (add).
- [ ] tests: `test_ignore_word_alone_is_not_a_place`, `test_ignore_words_hindi`, `test_longer_names_still_match`, `test_town_beats_hamlet`, `test_two_towns_stay_ambiguous`, `test_rishikesh_hinglish_report_resolves` (pipeline: "Rishikesh mein pani … ghat par mat jao" → Rishikesh, quality approximate)
- [ ] FAIL → implement → PASS → commit "Place matching: ignore everyday words; bigger places win"
### Task 2: Source notes
Files: `config/sources.yaml`; Test `tests/test_config.py` (`test_source_notes_current`: osm/usgs/nasa_firms `pending` no longer contain "Approval to download", "Approval for the first live fetch", "until real state borders").
- [ ] FAIL → edit → PASS → commit "Sources: current status notes"
### Task 3: Place name for GPS incidents
Files: `src/cheqworld/review/service.py` (`decide`); Test `tests/test_review_safety.py` or new `tests/test_incident_place_name.py`: `test_gps_incident_gets_nearest_place`, `test_named_place_kept`, `test_no_place_within_10km_stays_empty`.
- [ ] FAIL → implement → PASS → commit "Incidents from GPS reports get the nearest place name"
### Task 4: MOCK / real filter
Files: `src/cheqworld/api/routes_moderation.py` (`list_tasks`, `list_events`); Test `tests/test_review_queue_grouping.py` (add): `test_mock_filter_only_and_exclude`, `test_mock_only_without_mock_mode_is_empty`; docs `FRONTEND_GUIDE.md`, `openapi.json`.
- [ ] FAIL → implement → PASS → commit "Moderation lists: mock=include|only|exclude"
