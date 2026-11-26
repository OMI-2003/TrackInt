# Clear old Background items – Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans.

**Spec:** `docs/superpowers/specs/2026-11-26-bulk-close-background-design.md`
## Review Focus
- Never touches non-background, held, flagged, decided or fresh items; dry run changes nothing.
- Hours/kinds outside config -> 422. Login required. Reopen works.
### Task 1 (tests `tests/test_bulk_close.py`, `tests/test_pages.py`)
`queue_tools.bulk_close_background(conn, rules, registry, actor, kinds, hours, now, dry_run) -> int`;
routes; config; page form. Tests first -> implement -> docs (FRONTEND_GUIDE, API.md, DECISIONS,
openapi) -> commit; full suite; fresh review; fix.
