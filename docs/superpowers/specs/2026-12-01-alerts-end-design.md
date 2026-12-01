# Confirmed alerts end (by moderator or by time) + calmer map dots (1 Dec 2026)

Approved by Omar on 1 Dec 2026 ("go for all your fixes ... 24 hrs for now; we will change that
time afterwards depending on the team's decision").

## Why
Omar saw the public map filling up. Cause: a confirmed (published) incident never leaves the
map. The backend can end one (`POST /v1/incidents/{id}/transition`) but the moderator page has
no button for it, and nothing ends it by time. 7 confirmed alerts since 30 Nov were all still
public; 2 of them have no report group, so they are not even in the Confirmed tab.

## Goals
1. The moderator can end a live alert in two ways from the page:
   - **Mark as over**: the event is over (state `resolved`). Reason optional.
   - **Take down**: it was a mistake (state `retracted`). Reason required. Retracted incidents
     already give no reward points (existing rule).
2. A confirmed alert ends by itself after **24 hours with no activity** (state `expired`, by
   `system`). Setting `confirmed_alerts.end_after_hours_without_activity: 24` in
   `config/alert_rules.yaml` (team may change it; restart after editing).
   Activity = the latest of: the incident's own change (`updated_at`: confirm, details, state,
   new evidence), a public update on its timeline, a new report joining its group.
3. The Confirmed tab lists **every alert live on the public map** (published, active state,
   not POST), also those without a group, each with "ends by itself around HH:MM".
4. Smaller, calmer dots on the `/demo` map.

## Non-goals / anti-goals
- No automatic verification (hard rule 1 untouched; ending is not verifying).
- No push when an alert ends by itself (a silent end is safer than a message that sounds like
  "all safe"). A moderator's Mark as over / Take down keeps today's behaviour of `transition`.
- No different times per hazard type yet (team decides later; the setting is one number).
- Official warnings, earthquakes, satellite fires: unchanged (they have their own expiry).

## Approaches
- **A. Worker job + Confirmed tab from a new moderator list (picked).** Hourly housekeeping
  ends quiet incidents (same place as the 6-hour unverified hide); a new read-only endpoint
  `GET /v1/review/live` gives the page every live alert with its end time; the page uses the
  existing `transition` API for the two buttons.
- B. Hide at read time only (feed filters old incidents, nothing changes state). Rejected: the
  moderator would still see them as "live", and history would not say why they went away.
- C. Keep the Confirmed tab on groups and add buttons there. Rejected: 2 of the 7 live alerts
  have no group and could never be ended from the page.

## Design
- `review/service.py`: `end_quiet_incidents(conn, rules, now) -> list[str]`: live incidents
  (published, active state) whose last activity is older than the setting move to `expired`;
  a state-change row (actor `system`, reason "No activity for 24 h: ended by itself") and an
  audit line `incident.expired_quietly`. No push. Called from the worker's hourly housekeeping.
- `GET /v1/review/live` (moderator): `[{incident_id, title, place_name, severity, state,
  published_at, last_activity_at, ends_at, group_id, report_count, is_mock}]`, newest activity
  first; MOCK only in MOCK_MODE.
- A new report that would join a confirmed group whose incident is no longer live starts a
  **new** UNVERIFIED group instead (else a fresh hazard at the same place would stay silent).
- Moderator page, Confirmed tab ("Live on the map"): one card per live alert: title, place,
  severity, confirmed time, "ends by itself around HH:MM unless updated", buttons Add update /
  Mark as over / Take down (each opens a small form with Cancel, like the other forms).
- `/demo` map: confirmed dot radius 10 -> 6, unverified 8 -> 5, line 2 -> 1.5; the dashed
  "reported around here" circle lighter.
- Docs: DECISIONS, API.md, FRONTEND_GUIDE (moderator list + "alerts end"), openapi.json,
  DEMO_SCRIPT (how to end an alert).

## Left to the builder
Exact wording on cards and toasts; HH:MM shown in IST like the rest of the page.
