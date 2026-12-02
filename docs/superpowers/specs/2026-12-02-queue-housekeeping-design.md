# Work queue housekeeping (design, 2 Dec 2026)

Approved by Omar on 2 Dec 2026 ("do the housekeeping but make sure nothing breaks";
"housekeeping first, start with that").

## Why
The demo health check said "275 failed, 1 gave up". The check on 2 Dec found all of them were
feed checks (poll_source): ~140 with no internet (Mac asleep/offline), ~100 GDELT server drops
(ReadError / ReadTimeout), ~34 slow NASA FIRMS answers, 1 old GDELT 404 (handled since 16 Nov),
1 poll cut when the worker stopped (29 Nov). No report or push job failed. The number is a total
since 16 Nov, so it looks alarming while everything works, and the `work_queue` table only grows.

## Goals
1. `cheqworld demo check` shows failures of the **last 24 hours**, feed checks apart from
   report/push jobs. A failed report or push job in the last 24 h is a warning (it matters).
2. Finished jobs older than **14 days** are deleted automatically (hourly housekeeping).
3. GDELT: when its server drops the connection while reading a file, wait 3 s and try once more.

## Non-goals / anti-goals
- No re-running of old failed polls (they fetched "the latest data at that moment").
- `/health/ready` and every public/admin API stay unchanged (frontend team not affected).
- The feed run log (`jobs` table) is NOT cleaned: it gives "last good data" and /monitor history.
- Never delete a failed / dead `process_report` job: `GET /v1/reports/{id}` answers "failed"
  from it, and it is the one worth investigating. (Failed `send_notification` jobs are deleted
  after 14 days like feed checks; the push log keeps its own records.)
- No retry when there is no internet (DNS / connect errors): pointless; the next poll comes anyway.

## Approaches
- A (chosen) Small changes in the existing places: a new `recent_failures()` next to
  `queue_stats()` used only by `demo check`; a `cleanup_finished()` in `jobs/queue.py` called from
  the existing hourly housekeeping in the worker; one retry inside the GDELT connector.
- B A generic retry layer for every connector: SACHET / USGS / FIRMS hiccups are rare and the
  next interval covers them; more risk for little gain. Not chosen.
- C Change `queue_stats()` itself to a 24 h window: it also feeds `/health/ready`, so the API
  would change. Not chosen.

## Details (Claude's calls)
- Setting `WORK_QUEUE_KEEP_DAYS` (default 14, min 1) in config + `.env.example`.
- "Finished" = status succeeded / failed / dead, aged by `finished_at` (fallback `updated_at`).
  Queued and running jobs are never touched.
- Retry only for `httpx.ReadError`, `httpx.ReadTimeout`, `httpx.RemoteProtocolError` on GDELT
  file and index downloads; the 2-minute poll limit stays.
- The worker logs how many old jobs it removed.
- Before the demo runs the first cleanup: database backup in `Local-Tools/backups/`.
