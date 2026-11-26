# Moderator hint chips – Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** every community-report card shows hint chips (official warning, fire/quake nearby,
in the news, several people, sender history) computed fresh when the queue loads.
**Architecture:** new `src/cheqworld/review/hints.py` with config-driven rules
(`moderator_hints` in `config/alert_rules.yaml`), called by the queue, group list and event
detail routes; chips rendered by the moderator page.
**Tech Stack:** Python, SQLAlchemy + PostGIS (`ST_DWithin`, `ST_Covers`), plain JS page.
**Spec:** `docs/superpowers/specs/2026-11-26-moderator-hints-design.md`
**LOCAL ONLY:** branch `feature/moderator-hints`; commit locally, never push.

## Global Constraints
- Hints never change verification, publishing, queue order or the public feed.
- Rules read source TYPE (config/sources.yaml) and hazard (taxonomy), never source names.
- Every text EN + HI; page uses textContent only. Sender identity never returned.

## Review Focus
- Report without a location -> only `several_people` / `sender_history`, no crash.
- Expired, withdrawn or replaced official warning -> no hint.
- Feed item far away / outside the time window / unrelated hazard -> no hint.
- Feed-item tasks (fires, news) -> no hints, no extra queries per card.
- Mock data never matches real reports and the other way round.

### Task 1: rules + `hints_for_events` (tests: `tests/test_moderator_hints.py`)
Interfaces: `async def hints_for_events(conn, rules: AlertRules, registry: dict[str,
SourceConfig], event_ids: list[str]) -> dict[str, list[dict]]`; hint dict
`{"code", "text", "text_hi", "count", "items": [{"event_id", "title", "distance_km", "at"}]}`;
`AlertRules.moderator_hints` property.
- [ ] tests first: official warning match (area) + related hazard; expired/other area/unrelated
  -> none; fire within 5 km yes / 20 km no; quake M4 within 100 km yes / M2.5 no; news nearby;
  several people (two senders, same event); sender history after earlier decided report;
  report without location; feed task gets nothing; mock vs real separated -> fail -> implement
  -> pass -> commit.

### Task 2: API + page
`GET /v1/review/tasks` (both modes), `GET /v1/review/unverified`, `GET /v1/events/{id}` add
`hints`; moderator page shows chips on task + group cards and the detail screen. Docs:
FRONTEND_GUIDE 4.2, DECISIONS, openapi.json. Tests in the same file + `tests/test_pages.py`.
- [ ] tests first -> implement -> pass -> commit. Then ruff + full suite, fresh review, fix,
  report to Omar (no push, no merge).
