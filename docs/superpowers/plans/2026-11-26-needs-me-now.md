# "Needs me now" – Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** one ranked list of what the moderator should decide next, with reasons and points.
**Architecture:** `src/cheqworld/review/now.py` (`needs_me_now`), config `needs_me_now` in
`config/alert_rules.yaml`, route `GET /v1/review/now`, page tab "Now" (default).
**Spec:** `docs/superpowers/specs/2026-11-26-needs-me-now-design.md`
**LOCAL ONLY:** branch `feature/moderator-hints`; commit locally, never push.

## Global Constraints
- Ordering/explaining only; no decision, publish or hide. EN + HI reason texts.
- Background excluded; held included with a negative reason.

## Review Focus
- A task inside an active group appears once (as the group), never twice.
- Empty queue -> `[]` (page shows "Nothing waiting").
- Mock items only when MOCK_MODE allows (same as the queue).
- Waiting time uses the oldest pending item of a group (first report), not the newest.
- Reasons always add up to the score.

### Task 1: `needs_me_now` + route (tests `tests/test_needs_me_now.py`)
`async def needs_me_now(conn, settings, rules, registry, now: datetime | None = None) ->
list[dict]`. Tests: pushed group above plain report; waiting bands; held ranked below normal
with its reason; background excluded; official-warning hint points; group member not
duplicated; sender fake history -10; reasons sum to score; login required; config present.
- [ ] tests first -> fail -> implement -> pass -> commit.

### Task 2: page tab "Now" + docs
Tab first and default; card = score + why line + existing group/task card. Page test in
`tests/test_pages.py`. Docs: FRONTEND_GUIDE 4.2, API.md, DECISIONS, openapi.
- [ ] tests first -> implement -> pass -> commit; ruff + full suite; fresh review; fix.
