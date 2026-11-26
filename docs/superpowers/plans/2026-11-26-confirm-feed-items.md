# Confirm and publish for single review tasks – Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** one moderator action turns a single review task (fire, quake, news, report) into a
Verified, published incident with a reason chip.

**Architecture:** new service `review.unverified.confirm_task` reusing `service.decide`,
`service.transition`, `service.publish` in one transaction (mirror of `confirm_group`); new
route `POST /v1/review/tasks/{task_id}/confirm` with the existing `ConfirmIn` body; moderator
page task cards get "Confirm and publish".

**Tech Stack:** Python 3, FastAPI, SQLAlchemy async, PostgreSQL; plain JS page.

**Spec:** `docs/superpowers/specs/2026-11-26-confirm-feed-items-design.md`

## Global Constraints
- Reasons = the 4 existing basis codes only; no DB migration.
- A source never verifies by itself; only this moderator action does.
- Held tasks (reason starting `held_`) are refused: "Release it first".
- `create_incident` decision unchanged.

## Review Focus
- Task already decided (double click / two moderators) → 409, no second incident.
- Held report → 409, nothing published.
- UNCLEAR timing without `timing` → 409 with the existing timing message, nothing written.
- News item without a summary → incident summary stays empty (raw headline never copied).
- Failure halfway (e.g. transition refused) → whole transaction rolled back (no Preliminary left).

---

### Task 1: Backend action

**Files:** Modify `src/cheqworld/review/unverified.py` (add `confirm_task`),
`src/cheqworld/api/routes_moderation.py` (route). Test: `tests/test_confirm_task.py`.

**Interfaces:**
- Produces: `async def confirm_task(conn, rules, task_id: str, actor: Actor, *, basis: str,
  note: str | None, severity: str | None, title: str | None, summary: str | None,
  categories: list[str] | None, timing: EventTiming | None) -> dict` returning
  `{"task_id", "incident_id"}`; audit action `review.task_confirmed`.

- [ ] Step 1: tests (news task via `add_news`, report task via `report`):
  `test_confirm_news_task_in_one_call` (200; incident state verified, published, 
  verification_basis_code, summary as sent; task done; in `/v1/alerts` as `moderated_incident`
  with the Verified label; audit row), `test_summary_never_copied_from_the_item`,
  `test_second_confirm_refused` (409, one incident), `test_held_task_refused` (409, 0 incidents),
  `test_unclear_timing_needs_timing` (409, 0 incidents, task still pending),
  `test_bad_basis_422_unknown_task_404_login_401`.
- [ ] Step 2: run → fail (404 route missing).
- [ ] Step 3: implement `confirm_task` + route (Conflict/NotFound → `_http`).
- [ ] Step 4: run → pass. Commit.

### Task 2: Moderator page + docs

**Files:** `src/cheqworld/web/moderator.html` (taskCard, new `confirmTaskForm(t)` replacing
`createForm` use on cards), `tests/test_pages.py`, `docs/FRONTEND_GUIDE.md` 4.2,
`docs/DEMO_SCRIPT.md`, `docs/DECISIONS.md`, `docs/openapi.json` (`cheqworld openapi`).

- [ ] Step 1: page test `test_task_cards_confirm_and_publish_also_in_background`: page text
  contains `"/v1/review/tasks/" + t.id + "/confirm"` pattern and no `tab !== "background"`
  restriction on that button; `test_openapi_file_matches_code` still passes.
- [ ] Step 2: run → fail. Step 3: implement form (basis radios, severity, title, public summary,
  timing select required when UNCLEAR, private note). Step 4: pass, docs, commit.
- [ ] Final: ruff + full pytest (`CHEQWORLD_REQUIRE_DB=1`), fresh reviewer on the branch,
  live check on the demo (confirm one real Background item? only with Omar's OK).
