# Bug audit 30 Nov 2026 - the three "must fix" items - design

Approved by Omar on 30 Nov 2026 ("go ahead, one by one"). Branch `fix/audit-must-fix`, started
from `feature/rewards`. Not merged into `main` until Omar says the MVP is ready.

## 1. The moderator page stops updating (Omar's "refresh + log in again")
**Cause.** `formOpen()` blocks every redraw while a form is open or while any element inside the
list has focus. A clicked button keeps focus, and forms have no Cancel button, so the list
can freeze for good. The poll runs only every 15 s, and a browser refresh ends the login,
because the token is kept in memory only (20 Nov rule).

**Fix (option A, approved).**
- The list pauses only while a form is open. A focused button no longer blocks it.
- Every form gets a **Cancel** button, which closes the form and redraws the list at once.
- New items are fetched every **5 s**, and at once when the tab becomes visible again (coming
  back from /demo).
- A **Refresh** button in the header fetches and redraws at once, without logging out.
- While a form is open, the status line says the list is paused.
- The login rule does not change: the token stays in memory only.

## 2. A past event (timing POST) can be published (CLAUDE.md hard rule 2)
**Cause.** `review/service.publish` and `unverified.confirm_group` do not check the incident's
timing. Only `confirm_task` refuses POST. The public feed does not filter incidents by timing.

**Fix.**
- `publish` refuses an incident whose timing is POST (409, the same words as `confirm_task`).
- `confirm_group` refuses `timing=POST` before changing anything.
- Safety net: the public feed, the alert page, route hazards and district risk show only
  incidents with timing PRE or LIVE. An older POST incident that is already published
  disappears from public view; the alert page answers 410.
- Creating a POST incident (history) stays allowed; it is just never public.

## 3. The reporter's exact GPS is public after confirmation (CLAUDE.md hard rule 3)
**Cause.** An incident takes the first report's exact point, and `incident_item`, route hazards
and incident push messages return it unrounded. UNVERIFIED groups are already rounded to about
1 km (`fast_alerts.display.coarse`).

**Fix.**
- One helper rounds a point to 2 decimals (about 1 km): `core.geo.coarse_point`.
- It is used for every public incident location: the feed, the alert page, route hazards (the
  distance to the route is measured from the rounded point, so several route queries cannot
  pin the exact place down) and incident push messages.
- Moderators still see the exact point (moderator endpoints are unchanged).
- Claude's call: always round public incident locations, even when the moderator picked the
  spot. The incident table does not record where the point came from, and about 1 km is the
  agreed public precision.

## Approaches considered
- For 1, B (keep the login across a browser refresh in sessionStorage) was offered. Omar went
  with A, so the 20 Nov rule stands.
- For 3, rounding only GPS-based points would need a new column and a migration. Rejected as
  more work for no public benefit.
