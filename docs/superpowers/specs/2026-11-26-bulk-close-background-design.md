# Clear old Background items in one tap – short design

Date: 26 Nov 2026. Approved by Omar ("go for it": choices 6 / 12 / 24 h, no "close all").
Item 4 of 4 of the moderator improvements. Branch `feature/moderator-hints` (pushed for safety
as its own branch; not merged into main).

## Why
News and satellite items close automatically after 48 h; before that the moderator closes them
one by one. One action closes the old ones.

## Design
- `GET /v1/review/background/options` → kinds and hours from config:
  `review_queue.background_kinds` (news = source type `publisher`, satellite = `satellite`; EN/HI
  labels) and `review_queue.bulk_close_hours` ([6, 12, 24]). No "all" (Omar).
- `POST /v1/review/background/close` `{"kinds": ["news"|"satellite", ...], "older_than_hours":
  6|12|24, "dry_run": bool}` → `{"count"}`; with `dry_run` nothing changes (the page shows
  "Close N items?" first). Only PENDING Background tasks of those kinds, created before the cut-
  off; never reports, alerts, held or flagged items. Closed = decision `acknowledge` by the
  moderator, note "closed in bulk by a moderator (older than X h)", audited per task
  (`review.bulk_closed`), reopenable with the existing reopen action. 422 for other hours/kinds.
- Page: Background tab gets "Close old items…" (kind radio News / Satellite fires / Both, hours
  radio), preview count, confirm.

## Plan for growth
A new Background feed type is one entry in `background_kinds` (and `background_sources`); the page
reads the options from the API.
