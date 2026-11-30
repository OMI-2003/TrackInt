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

## Review fixes (fresh review of the three fixes, 30 Nov 2026)
The review found no critical issue and one important one: the 5 s refresh drew every card
again even when nothing had changed. That dropped keyboard focus, selected text and the hint
tooltips, and when something did change, a card could slide under the pointer just before a
one-tap button (Release, Show text, Acknowledge) was clicked. Fixed, with the small ones:
- The list is drawn again only when what the open tab shows changed (the waiting minutes,
  which change every minute by themselves, do not count), or once a minute so the waiting
  times stay current. The tab counts and "Updated ..." still change on every refresh.
- A click on a button within 0.8 s after the list changed is stopped with the note "The list
  just changed. Check the card and click again." (Claude's call: this guards one-tap buttons
  without pausing the list, so the list never freezes again.)
- One regular refresh at a time and a newer refresh's answer always wins (a refresh started
  before a decision can no longer show the decided card again).
- Cancel keeps other open forms (only the last Cancel draws the list); the Refresh button asks
  before it closes an open form; the "Close old items" form has Cancel while loading and when
  its choices fail to load.
- No push about a past event, even one published before the POST check: state-change messages
  and CONFIRMED follow-ups stay silent for timing POST. Omar's demo database has no such
  incident (checked).
- `PUBLIC_TIMINGS` moved next to `ACTIVE_STATES` in `core/enums.py`.
- Page script tests run in JavaScriptCore on a Mac or in Node.js elsewhere (skipped without
  either; noted in TEAMMATE_SETUP).

## Second review (30 Nov 2026)
No critical issue; one important one, fixed test-first with the small ones:
- **A hung request froze the list again.** The "one refresh at a time" rule had no time limit, so
  one request that never answered (e.g. the Wi-Fi dropped) stopped every later tick until
  Refresh was pressed, even after logging in again. Now a refresh that has not answered after
  20 s never blocks the next one, and logging out drops any answer still coming.
- A hidden or covered window keeps refreshing (the rule "none while hidden" is gone): browsers
  can call a covered window hidden, and a moderator window shared on screen must stay live.
- The list key holds only what group cards show of flagged reports (their reasons), so a flagged
  report's waiting colour or hints alone no longer redraw the Alerts list.
- The page's timers use `performance.now()`, so a clock change cannot keep buttons blocked.
- Every UNVERIFIED alert still ends CONFIRMED or CANCELLED (Omar, 17 Nov). A past event can
  never be CONFIRMED, so a report linked to one ends its alert CANCELLED (as after a reject,
  with the CANCELLED push only if the alert was pushed) once none of its other reports is open
  or in an incident that can still be published. A group confirm never reuses a past incident:
  the open reports make a new, current one. (Before, such a group stayed UNVERIFIED and could
  not be cleared; it needs the API or old data, since the page never makes a past incident.)
- Known limitation (unchanged from before the branch): a one-tap action or a tab switch draws
  the list again and closes any other open form. Cancel and Refresh now keep or ask first.
