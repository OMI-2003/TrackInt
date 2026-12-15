# Close moderator items waiting longer than 48 h (design, 15 Dec 2026)

## Why
Omar (15 Dec 2026): the moderator page fills up. Only news (GDELT) and satellite fires (FIRMS) are
closed by the system after 48 h (`review_queue.background_close_after_hours`). Everything else waits
forever: on 15 Dec, 3 earthquake items (EMSC) had waited up to 69 h.

## What Omar approved
- Any moderator item still **pending** after **48 h** is closed by the system: decision
  `acknowledge`, `decided_by = system`, note "auto-closed: waiting longer than 48 h", audited
  (`review.auto_closed`). Nothing is deleted, nothing is verified, no reward points (points come
  only from confirm and reject). The moderator can reopen it (existing Reopen).
- **Skipped** (keep waiting):
  1. an item whose source gives an end time still in the future (`raw_items.expires_at > now`,
     e.g. a 3-day IMD cold-wave warning) - closing would take a valid official warning off the
     public map. It closes once the end time has passed (Omar's answer 1);
  2. **held** reports (`held_*` reasons: abuse, threats, rumours) - always wait for a person, so the
     sender can be blocked (Omar's answer 2);
  3. reports of an UNVERIFIED group that was **pushed** - the system never closes those (17 Nov rule).
- Flagged items and every other source are included.
- Not changed (Omar: "only fix this part"): public UNVERIFIED lifetime (6 h) and confirmed alert
  lifetime (24 h without activity).

## How
- `config/alert_rules.yaml` -> `review_queue.close_waiting_after_hours: 48` (config, restart to apply).
- `fast_alerts/queue_tools.py` -> `close_waiting(conn, settings, rules, now) -> int`, same steps as
  `tidy_background`, plus `on_event_closed` so an UNVERIFIED group whose reports are all closed ends
  (as `auto_close_noise` does).
- `jobs/worker.py` -> run it in the existing hourly housekeeping, after `tidy_background` (so an
  item closes between 48 and 49 h).
- Review I1: an item a moderator reopened gets another full 48 h (audit `review.reopened`).
- Duplicates (Omar, after review M4): an item is closed only if no duplicate (same UNVERIFIED
  alert, or a `possible_same_events` link either way) is still inside the wait; the set closes
  together once the newest is 48 h old.

## Tests (first)
Closes a 49 h earthquake item; keeps a 47 h one; keeps a 49 h item with `expires_at` in the future
and closes it once expired; keeps a 49 h held report; closes a 49 h flagged / community report and
ends its UNVERIFIED group; keeps a pushed group's report; closed item gives no points and can be
reopened (and not closed again for 48 h); setting value is 48. Duplicates: two reports of one
alert close together once the newest is 48 h old; linked items (either way) too; an unrelated
recent report never stops other closes (review C1).
