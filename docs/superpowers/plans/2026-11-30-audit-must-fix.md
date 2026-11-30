# Audit must-fix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix the three must-fix bugs from the 30 Nov audit: the frozen moderator list, publishable past events, and the exact reporter location in public.

**Architecture:** Fix 1 is page-only (`web/moderator.html`). It is tested by running the page's own functions in macOS `jsc`, the JavaScriptCore shell that ships with macOS; the test is skipped where `jsc` is missing. Fixes 2 and 3 are backend (review service, unverified groups, public items, routing, push), with API tests.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy Core, pytest; plain JS + jsc.

**Spec:** `docs/superpowers/specs/2026-11-30-audit-must-fix-design.md`

## Global Constraints
- No automatic verification. The public sees present and future events only, and locations of about 1 km only.
- Page rules: never innerHTML, never browser storage. The login stays in memory.
- Checks: `uv run ruff check .`, `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q` (0 failed, 0 skipped on the Mac).

## Review Focus
- A form is open and a new report arrives. The list stays put and says it is paused; Cancel shows the new report.
- A POST incident that was published before the fix is hidden from the feed, the alert page (410), route hazards and risk.
- A group confirm with timing POST changes nothing: no incident and no publish (409 before any write).
- Route hazard distance comes from the rounded point.
- Incident push lat/lon is rounded.

---

### Task 1: Moderator page keeps itself up to date
**Files:** `src/cheqworld/web/moderator.html`; Test: `tests/test_moderator_page_js.py`
- [ ] Failing jsc tests: `formOpen()` is false when only a button in the list has focus, and true when a form is open; `cancelForm(button)` removes the button's form and calls `render()`.
- [ ] Implement: `formOpen` checks forms only; `cancelForm` plus a Cancel button in every form; `POLL_MS = 5000`; `visibilitychange` refresh; header Refresh button; "paused" status text.
- [ ] Page tests pass; commit.

### Task 2: Past events are never public
**Files:** `review/service.py` (publish), `review/unverified.py` (confirm_group), `alerts/service.py` (`active_published_incidents` + timing), `risk/service.py`; Test: `tests/test_no_past_public.py`
- [ ] Failing tests: publish of a POST incident gives 409; group confirm with timing POST gives 409 and creates no incident; a published POST incident (set directly in the DB) is absent from `/v1/alerts`, gets 410 on `/v1/alerts/{id}`, and is absent from route hazards and district risk.
- [ ] Implement; tests pass; commit.

### Task 3: Public incident locations about 1 km
**Files:** `core/geo.py` (`coarse_point`), `alerts/items.py`, `geo/routing.py`, `notifications/deliver.py`, `fast_alerts/display.py` (reuse); Test: `tests/test_public_location.py`
- [ ] Failing tests: after a group confirm, `/v1/alerts` and `/v1/alerts/{id}` give the rounded point; route hazards give the rounded point and the distance from it; `message_for` an incident gives rounded lat/lon; the moderator `/v1/incidents/{id}` still gives the exact point.
- [ ] Implement; tests pass; commit.
