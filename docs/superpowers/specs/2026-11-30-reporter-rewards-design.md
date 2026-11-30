# Reporter rewards (profile, points, tags) - design

Approved by Omar on 30 Nov 2026 (chat). Branch `feature/rewards`, started from
`feature/moderator-hints`. Not merged into `main` until Omar says the MVP is ready.

## Why
Omar wants people who report often and correctly to build up a reputation, so the moderator can
judge a new report faster. Today a sender is known only by a keyed hash of their IP address
(`report_senders`). That hash changes on mobile data, is shared on one Wi-Fi, and is deleted
after 30 days, so it cannot carry points.

## Goals
- A **reporter profile without login**: the app creates a random reporter ID once, keeps it on the
  device and sends it with every report (header `X-Reporter-Id`). The backend stores only a
  keyed hash of it, long-term. There is no name and no phone number.
- **Points only from moderator decisions**, worked out from the decisions each time. When the
  moderator reopens a report and changes the decision, the points follow.
- **Tags** New / Reliable / Trusted / Watch, shown to the moderator as a hint chip and on a
  profile section in the report detail.
- Everything that might change (points, tag rules, texts) lives in `config/alert_rules.yaml`
  (`rewards`), so changing it needs no code.

## Non-goals (later)
- The reporter seeing "My points" (option B), badges, leaderboards.
- The full profile with login (name, phone or email). The table has a nullable
  `account_id` so that a later login can be linked to the profile and keep its points.
- Delete-my-data for reporter profiles. This comes with login and the DPDP retention work.

## Anti-goals (must never happen)
- No automatic verification, publishing or hiding because of points or a tag. These are hints only.
- The public never sees points, tags or the reporter ID (CLAUDE.md hard rules 1 and 3).
- A report is never refused because of a missing or bad reporter ID. A bad ID is ignored.

## Approved rules (Omar 30 Nov 2026)
| Decision on a report | Points |
|---|---|
| Confirmed (report is evidence "supports" of an incident that is not retracted) | +10 per incident |
| First community reporter of that incident | +5 extra |
| Photo or voice report among the reporter's confirmed reports of that incident | +2 extra |
| Rejected as `fake` or `abusive` | -15 each |
| Rejected as `not_true` (NEW reason: "Not true (honest mistake)") | 0 |
| Rejected as outside_area / old / duplicate / other / no reason | 0 |

Several reports by the same person about the same incident count once.

Tags are checked in this order, and the first match wins. The thresholds are set in config:
1. **Watch**: a fake/abusive rejection decided in the last 30 days, or correct < 50 %.
2. **New**: fewer than 5 decided reports.
3. **Trusted**: confirmed >= 50, correct >= 90 %, >= 3 hazard types, first report >= 30 days ago.
4. **Reliable**: confirmed >= 10, correct >= 80 %.
5. Otherwise there is no tag (Claude's call): the chip shows only the points.

"Correct" = confirmed incidents / (confirmed incidents + fake + abusive). Honest mistakes and the
other reasons do not count, and are shown to the moderator only as numbers.
"Decided" = confirmed incidents + all rejected reports.

Demo levels: `REWARD_DEMO_LEVELS=true` (off by default) uses the `rewards.demo_tags` thresholds
(for example, Reliable after 3 confirmations), so a tag can change live during the demo.

## Approaches considered
1. **Work the points out from the decisions every time (chosen).** It is always correct after a
   reopen or a changed decision, and a change in config applies at once. The cost is a few
   queries per profile, bounded the same way as the hints (`max_cards`).
2. A stored points ledger (one row per award). It is faster to read, but every decision path
   (decide, confirm group, confirm task, reject group, related bundle, reopen, bulk close) must
   write and undo entries, so it is easy to get out of step.
3. A stored total on the profile. It has the same problems as 2, and it cannot be explained.

## Design
- **Migration 0012:** table `reporters` (`reporter_hash` PK, `first_seen_at`, `last_seen_at`,
  `account_id` nullable) and table `report_reporters` (`raw_item_id` PK -> raw_items, cascade,
  `reporter_hash` -> reporters, `received_at`), indexed by reporter. The reject_reason check
  gains `not_true`. `report_reporters` is NOT cleaned by the 30-day sender cleanup.
- **Intake** (`POST /v1/reports`): an optional header `X-Reporter-Id` with 16-128 characters
  `[A-Za-z0-9_-]` (a UUID fits). It is stored as HMAC-SHA256 with `INTAKE_HASH_SECRET` and the
  prefix `reporter:`, so it differs from the IP sender hash. The `reporters` row is created or
  its last_seen updated in the same transaction as the report. A repeated report (same
  text/files within a day) stores nothing new. CORS allows the header.
- **`review/rewards.py`**: `profiles_for_events(conn, rules, settings, event_ids)` returns a
  summary per event, and `reporter_profile(conn, rules, settings, event_id)` returns the full
  profile (summary + last 50 reports with decision, reason and points earned). The points for
  an incident are shown on the reporter's earliest report of it; their other reports there show 0.
- **Hint chip** (in `hints_for_events`): code `reporter_<tag>` (`reporter_new`,
  `reporter_reliable`, `reporter_trusted`, `reporter_watch`) or `reporter` when there is no tag.
  The text is for example "Reliable reporter · 85 pts · 9 of 10 correct", in EN + HI, plus the
  fields `tag`, `points`, `confirmed`, `correct_of`. The old IP sender-history chip stays as it
  is (reports without an ID behave as today).
- **Needs me now:** `hint_points` gains `reporter_trusted: 10` and `reporter_reliable: 5`.
  Watch adds no points but shows a red chip.
- **API:** `GET /v1/events/{event_id}/reporter` (moderator) returns the profile, or 404 when the
  report has no reporter ID. It never returns the ID or its hash.
  `POST /v1/review/unverified/{group_id}/reject` gains an optional `reject_reason` (the same
  list), so rejecting a whole group as fake counts too.
- **Moderator page:** the reject reason "Not true (honest mistake)", the reason dropdown on
  the group reject, a red chip for Watch, and a "Reporter profile" section in the report detail.
- **Demo page:** keeps a random reporter ID in the browser and sends it. A "New reporter"
  button makes a fresh one, so the demo can show two different people.
- **Docs:** FRONTEND_GUIDE (send `X-Reporter-Id`), API.md, DECISIONS.md, PROJECT_STATUS.md,
  openapi.json, `.env.example` (`REWARD_DEMO_LEVELS`).

## Claude's calls (for Omar to check)
- No tag between New and Reliable: the chip shows only the points.
- Watch because of low accuracy clears once the reporter is back to 50 % or more. Watch
  because of a recent fake report clears 30 days after that decision.
- "Confirmed" means a report was used to support an incident (`create_incident`/`link_to_incident`
  with stance supports) and the incident is not retracted, the same meaning as the existing
  sender history.
- The old IP sender-history chip stays next to the new reporter chip.
