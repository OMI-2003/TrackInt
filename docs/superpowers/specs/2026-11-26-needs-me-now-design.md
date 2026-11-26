# "Needs me now" list – short design

Date: 26 Nov 2026. Approved by Omar ("yes ranked lower, will go with your pick"). Item 2 of 4 of
the moderator improvements. LOCAL BRANCH ONLY (`feature/moderator-hints`, never pushed).

## Why
Today the moderator checks five tabs to find what matters. One list, most urgent first, with the
reasons in plain words and points (like the public risk score), saves that. Help only: it orders
and explains, it never decides; every action stays the same.

## What is in the list
- Active UNVERIFIED groups (Alerts tab) as group cards.
- Pending review tasks that are not Background (news, satellite) and not part of an active group:
  Flagged, Reports and **Held** (Omar: held reports are in the list, ranked lower).
- Not in it: Background items (own tab), decided items.

## Points (defaults in `config/alert_rules.yaml` → `needs_me_now`)
| Reason | Points |
|---|---|
| UNVERIFIED push already sent, waits for a decision (group pushed / task `urgent`) | +40 |
| High-impact calamity type (taxonomy `high_impact`) | +20 |
| Matches an official warning (item 1 hint) | +15 |
| Flagged by the report filter | +15 |
| Several different people | +2 per person, max +10 |
| Waiting: ≥15 min +5, ≥30 min +10, ≥2 h +20 (highest band only) | +5…+20 |
| Sender has fake/abusive reports in the last 30 days (item 1 hint) | −10 |
| Held by the report filter (not public) | −25 |
Ties: longer waiting first. At most `max_items` (50) cards.

## API and page
`GET /v1/review/now` (moderator): `[{"kind": "group"|"task", "score", "reasons": [{"text",
"text_hi", "points"}], "waiting_minutes", "group"|"task": <the same card data as the other
tabs, with hints>}]`. Page: new first tab **Now**, opened by default; each card shows the score
and the "why" line above the usual card.

## How a new reason plugs in (plan for growth)
Points and thresholds live in config; a new reason is one entry plus one small check (e.g. a
"Trusted reporter" bonus from the rewards, or any hint code: `hint_points: {code: points}`).
A new high-impact calamity is a taxonomy flag.

## Approaches
1. **Backend list** (picked): one place for the rules, tested, reusable by a future moderator app.
2. Sort in the page from the existing tab data: no API, but untestable and not reusable.
