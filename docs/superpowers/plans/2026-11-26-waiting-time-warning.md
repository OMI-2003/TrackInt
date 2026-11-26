# Waiting-time warning – Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans.

**Goal:** amber/red waiting levels on moderator cards + a critical health-page line.
**Spec:** `docs/superpowers/specs/2026-11-26-waiting-time-warning-design.md` · **LOCAL ONLY.**

## Review Focus
- Boundary values (exactly 30 / 120 min), timezone-aware math, decided groups (no level).
- Background tab stays plain on the page.

### Task 1 (tests `tests/test_waiting_levels.py`, `tests/test_pages.py`)
`waiting_level(minutes: int, cfg: dict) -> str` in `review/now.py`; fields on tasks, groups,
now items; monitor critical warning; page `waitLine(card)` used by task and group cards.
- [ ] tests first -> fail -> implement -> pass -> docs (FRONTEND_GUIDE, API.md, DECISIONS,
  openapi) -> commit; ruff + full suite; fresh review; fix.
