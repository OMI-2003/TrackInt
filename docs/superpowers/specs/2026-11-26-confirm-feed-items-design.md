# Confirm and publish for single review tasks (feed items) – short design

Date: 26 Nov 2026. Approved by Omar ("ok, start", 26 Nov). Small change.

## Why
Omar's demo flow: what our sources find, and what people report, reaches the map after the
moderator checks it, as **Verified**. For community report groups this works ("Confirm" on the
Alerts tab). For single review tasks it does not: the Background tab (NASA fires, GDELT news)
has no create button, and "Create incident" on other task cards (e.g. USGS quakes) makes a
**Preliminary, unpublished** incident that never reaches the map from the moderator page.
Omar chose Option A on 25 Nov: feed items stay hidden until a moderator checks them.

## Goals / non-goals
- Goal: one click on any non-held task card, including Background, makes the item Verified,
  with the moderator's reason chip, and published.
- Non-goals: no automatic verification (a source never verifies by itself, Omar's rule);
  no change to Acknowledge / Reject, the 48 h Background auto-close, held reports, or groups.
- Anti-goal: a held report must not reach the map through this button (release it first).

## Approaches
1. **New backend action `POST /v1/review/tasks/{task_id}/confirm`** (picked): one transaction:
   `decide(create_incident)` → set severity/summary/basis → transition to Verified →
   publish. Same steps and body as the group confirm (`confirm_group`). Safe: all or nothing.
2. Page chains three existing calls (decision, transition, publish): no backend change, but a
   failure halfway leaves a half-done incident; the transition API also needs a written basis.
3. Make `create_incident` itself publish + verify: changes an API the frontend guide documents.

## Design
- Body: `basis` (required: `saw_myself`, `called_officials`, `official_warning`,
  `several_reports`; same 4 as groups, no new "source says so" reason, so no DB change),
  `note` (private), `severity`, `title`, `summary` (public words; for news the moderator writes
  them, else empty), `categories`, `timing` (needed when UNCLEAR).
- Answers `{"task_id", "incident_id"}`. 409: task already decided, held task, timing unclear
  without `timing`. 404: unknown task. Moderator role.
- Audit: `review.task_confirmed`. Fast alert CONFIRMED/push logic runs as in publish.
- Moderator page: "Confirm and publish" replaces "Create incident" on task cards that are not
  held, also on the Background tab. Form = reason chips, severity, title (optional), public
  summary (optional), timing (shown required when UNCLEAR), private note.
- Old `create_incident` decision stays in the API.
- Docs: FRONTEND_GUIDE 4.2, DEMO_SCRIPT, DECISIONS line, openapi.json.

## Left to the builder
- Default severity = the rules' suggestion (as `create_incident`). Categories default to the
  event's (non-"other") categories.
- A SACHET warning that is already public and gets confirmed also shows as an incident (the
  moderator chose it; rare, accepted).
