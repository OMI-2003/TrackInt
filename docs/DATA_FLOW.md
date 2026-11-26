# Data flow

This follows the project flowchart. All steps are ordinary code unless marked *(model, optional)*.

```mermaid
flowchart TD
  A[Community report] --> S
  B[Historical records - import later] --> S
  C[Approved external feeds] --> S
  S[1. Save original content, source, received time\nraw_items - never modified] --> N
  N[2. Normalise text, check required fields] --> X
  X[3. Extract text: txt, PDF, Word\nphotos via OCR, voice/video via speech-to-text] --> T
  T[4. Event timing: PRE / LIVE / POST / UNCLEAR] --> K
  K[5. Category suggestions: keyword rules\n+ AI model mDeBERTa, advisory] --> L
  L[6. Location: GPS/feed geometry, then gazetteer] --> D
  D[7. Duplicates: exact hash, near-text\n+ possibly-the-same-event links] --> Q
  Q[8. Common source / quality / consistency checks] --> R{Review required?}
  R -- yes --> M[Moderator review queue]
  R -- no, official/satellite --> P{Source use permitted?}
  P -- yes --> AL[Shown in /v1/alerts with warning/detection label]
  P -- no --> H[Stored, not shown]
  M --> I[Incident: preliminary to verified etc.]
  M --> E[Reviewed examples = evaluation set only, no training]
  I --> PUB[Publish, then /v1/alerts + notification record]
```

## Timestamps (kept separately)

`received_at` (CheqWorld received), `retrieved_at` (connector fetched), `published_at` (source
published), `event_time` / `event_time_end` (claimed event), `effective_at` / `onset_at` /
`expires_at` (CAP validity). GDELT's "seen" time is stored in `extra.gdelt_seendate`, not as a
publication time.

## Timing rules (`ingestion/timing.py`)

1. **Strong signals:** CAP validity (future onset → PRE; within validity → LIVE; expired → POST),
   claimed event time (future → PRE; ≤ `LIVE_WINDOW_HOURS` ago → LIVE; ≥ `POST_AFTER_HOURS`
   ago → POST; in between → no decision), and the reporter's own choice.
2. Two strong signals that disagree → **UNCLEAR**.
3. With no strong signal, text cues (English and Hindi) are used, but only if they all point the
   same way (confidence "low").
4. Anything else → **UNCLEAR**, which always goes to moderator review.

## Review is required when

The item is a community report; the source is not authoritative (news, social); timing is
UNCLEAR; a high-impact category comes from a non-official source; the location is missing,
ambiguous or outside Uttarakhand; timestamps are inconsistent; or required fields are missing.

## Fast UNVERIFIED alerts (approved 17 Nov 2026, off unless `FAST_ALERTS_ENABLED=true`)

Right after a community report is processed (same transaction), `fast_alerts/gate.py` decides
whether it triggers an early, labelled alert: LIVE, phone GPS (accuracy known, ≤ 1 km) inside
Uttarakhand, not a duplicate or spam, and either a single-report type (flood, cloudburst,
landslide, avalanche) where keywords and the category model agree, or a two-report type (fire,
accident, medical emergency, earthquake) reported by a second, different sender within 5 km
and 1 h. Brakes: 1 per sender per day, 3 per district per hour, one alert per event group (later
reports join it). Its review task becomes `urgent`. A published incident holding one of its
reports → `confirmed`; reject/acknowledge of all its reports → `cancelled`; each sends a
follow-up message (recorded in `notifications`; push in step 9C). Active alerts appear in
`/v1/alerts` (`unverified_report`) and raise a district's risk to MEDIUM at most. Numbers and
texts: `config/alert_rules.yaml` → `fast_alerts`. The hourly worker run also closes
low-priority noise after 6 h (decision `acknowledge` by `system`, reopenable).

## Report filter (approved 19 Nov 2026, on unless `SCREENING_ENABLED=false`)

Right after categories are known (same transaction, inside a savepoint), `screening/service.py`
checks every community report: word lists from `config/screening.yaml` after spelling clean-up,
nonsense (< 15 letters and digits, gibberish; never for a high-impact hazard), no hazard found,
three yes/no questions to the category model, sender history (2+ rejected as fake/abusive in 30
days, after the sender's last confirmed report), copies of held reports and copy campaigns (3+
senders in 10 min, only when the first report was held or flagged); a chain phrase with a
disaster prediction is held as a rumour; dam-break reports never push on one report. Two levels (20 Nov 2026): `held_*` reasons -> no UNVERIFIED group, the gate
refuses it, never a witness; `flag_*` reasons -> shown like a clean report but never starts a
push and never counts as a witness. Reasons carry the matched word (`held_abuse:chutiya`).
Priority unchanged; audit `event.held`. If the filter itself fails, the report is held with
`held_filter_error` and still reaches the queue. A moderator can release a held report
(`/release`): its held reasons go (audited) and it joins or starts a group, no push.

## Show at once: UNVERIFIED groups (Part A, approved 19 Nov 2026, off unless `UNVERIFIED_DISPLAY_ENABLED=true`)

Spec change. Right after a community report is processed (same transaction, before the fast-alert
gate), `fast_alerts/groups.py` puts every usable report (inside Uttarakhand by phone GPS or ONE
unambiguous gazetteer place, not spam, timing PRE/LIVE/UNCLEAR) into a group (a `fast_alerts`
row, `trigger_rule = display_only`, `pushed = false`): an exact copy or "possibly the same event"
partner joins that partner's group (active → joined, expired → revived, confirmed → joined
quietly with task reason `matches_confirmed_incident`). The group carries a suggested severity,
a topic and the reporter's cleaned words (`core/public_text.py`). If the fast-alert gate then
passes, the SAME group becomes pushed. Public: `/v1/alerts` (`unverified_report`, location
about 1 km), `/v1/alerts/{id}`. Lifetime: "still unconfirmed" from 3 h; hidden after 6 h without a
decision, counted from the latest report (hourly job `expire_stale`; the feed hides it at once).
Moderator: `/v1/review/unverified/{id}/confirm` (one transaction: incident → Verified with the
reason chip → published) or `/reject`. Only pushed groups raise district risk (max MEDIUM),
escalate at 3 h, or send CONFIRMED/CANCELLED. Severity (`alerts/severity.py`), risk score
(`alerts/risk_score.py`, sum of listed factors) and topics come from `alert_rules.yaml` and
`taxonomy.yaml`.

## Push notifications (step 9C, off unless `FCM_ENABLED=true`)

Every recorded notification (fast alert, CONFIRMED/CANCELLED, incident published or changed,
TEST) queues a `send_notification` job in the same transaction. The worker sends it through
Firebase to enabled devices signed up for its district or "all" (`push_subscriptions`), once
per device, and stores each result (`push_deliveries`); the notification becomes `sent`,
`partly_sent`, `failed` or `no_recipients`. A retry re-sends only to failed devices. Code:
`notifications/deliver.py`, `notifications/push.py`, `api/routes_push.py`.

## Incident lifecycle

`candidate → preliminary → verified → updated / corrected / resolved / expired / retracted`.
The allowed transitions are in `review/lifecycle.py`. Only a human moderator or admin can change
state. `verified` needs a written human verification basis and at least one linked evidence
item. Every change goes into the incident history, the audit log and a notification record.

## Official warning chains (CAP: Alert → Update → Cancel)

Official CAP warnings (SACHET) arrive as chains: an Alert, later Updates, and possibly a Cancel,
each listing the earlier messages it refers to. Every CAP message is stored in `cap_messages`
(with its references in `cap_references` and its warning area as a `geography(MultiPolygon)`;
CAP circles are approximated as polygons). Linking (`ingestion/cap.py`) runs in the same
transaction that stores the message:

- messages linked by references form one chain; **only its newest message (by `sent`) is
  current**, every other message is marked as superseded by it;
- a chain that contains a **Cancel is withdrawn as a whole**, the Cancel included;
- messages may arrive in any order (an Update before its Alert, an older Update after a newer
  one); the result is the same.

SACHET warnings usually carry no polygon: their area is given as LGD District Codes and/or
district names in the text (English or Hindi). These become a list of affected districts
(`geo/districts.py`; only verified LGD codes are trusted) and the event's location quality is
`area` (method `feed_area`), which does not by itself require review. "Uttarakhand" alone gives
a state-wide area; vague wording ("isolated places") leaves the location missing (reviewed).

The public feed shows only the current, non-withdrawn, unexpired version of a chain, never a
Cancel. For these items the chain, not the near-duplicate check, decides what counts.
`warnings_covering(lat, lon)` (`alerts/service.py`) lists current warnings whose area covers a
point, as a building block for location and route checks.

## Duplicates and corroboration

Exact duplicates are matched on a hash of canonical text, media hashes and URL. Near duplicates
use character-trigram Jaccard ≥ `NEAR_DUPLICATE_THRESHOLD` within `DUPLICATE_WINDOW_HOURS` and
`DUPLICATE_RADIUS_M`. Duplicates are marked `independent: false` and never count as independent
corroboration.

## Storage (PostgreSQL + PostGIS)

| Step | Tables |
|---|---|
| Original content (never modified) | `raw_items` (source, all timestamps, provider payload), `media_files` |
| Normalised event | `events` + `event_categories`, `event_signals`, `event_place_candidates` |
| Review | `review_tasks`, `evaluation_examples` (evaluation only, never training) |
| Incidents | `incidents` + `incident_evidence` (claims/evidence links), `incident_state_changes` |
| Trace | `audit_log` (append-only), `jobs`, `sources` (freshness), `notifications` |
| Response features | `facilities`, `places` (gazetteer) |

Locations are `geography(Point, 4326)` columns with GiST indexes. Distances come from
PostGIS (`ST_Distance`, `ST_DWithin`) in metres. The schema is created and upgraded only by
Alembic migrations (`uv run cheqworld migrate`).

## Background jobs

Background work runs in the **worker** (`cheqworld worker`), a process separate from the API,
using the `work_queue` table (`jobs/queue.py`, `jobs/worker.py`). Several workers may run; each
job is claimed by exactly one (`FOR UPDATE SKIP LOCKED`).

| Job kind | Queued by | Does |
|---|---|---|
| `process_report` | `POST /v1/reports` (with the original, in one transaction) | Reads attachment text, runs the pipeline above, creates the event and review task |
| `poll_source` | The worker's schedule (`jobs/scheduler.py`) when `SCHEDULER_ENABLED=true` | Runs one live connector poll |

Source polling: every `SCHEDULER_TICK_SECONDS` one worker (PostgreSQL advisory lock) queues a
poll for each enabled, configured connector whose `poll_interval_minutes` has passed, unless one
is already queued or running. A failed poll is not retried quickly; the source is tried again at
its next interval, so providers are never polled faster than agreed. Mock fixtures are never
polled. Each run writes a `jobs` row and updates `sources.last_success_at` or `last_error_at`,
which drive the freshness shown to users. The API process never polls.
