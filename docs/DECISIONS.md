# Decisions log

## Database change (approved 3 Nov 2026) — supersedes the original decision 1

**PostgreSQL + PostGIS is the approved and only database.** MongoDB is no longer used: no
dual-writing, no fallback, no other database. OSRM remains a separate routing service.

- History: the first approved design used MongoDB. That version is preserved as the Git
  baseline commit `16f8827`, tagged `mongodb-baseline`. The old local MongoDB image and data
  folder (`Local-Tools/mongodb-data`) were left untouched, not deleted.
- Data migration: none was needed. The MongoDB database only ever had indexes created and
  never stored any records. A read-only record count could not run because Docker could no
  longer read that folder (`Operation not permitted`), so this rests on the operation history.
- Approach:
  - **SQLAlchemy 2.0 Core (async) + asyncpg**: explicit SQL, with no ORM lazy-loading in
    async code.
  - **Alembic** for versioned migrations.
  - A small custom column type for `geography(Point,4326)` (no GeoAlchemy2/Shapely needed).
- Schema: relational tables for raw items, media, events (plus categories, signals, place
  candidates), review tasks, incidents (plus evidence, state history), evaluation examples,
  audit log, facilities, places, jobs, sources and notifications. JSONB is used only for
  flexible provider data (`raw_items.extra`, `events.extra`, `events.model_versions`,
  `jobs.summary`, `sources.last_summary`, `audit_log.details`).
- Geospatial: `geography` columns with GiST indexes. `ST_DWithin` and `ST_Distance` serve
  nearby facilities, duplicate candidates and route-hazard overlays (against the OSRM route
  line).

## Approved (3 Nov 2026)

1. ~~**Database:** MongoDB only.~~ Superseded: see "Database change" above.
2. **Backend:** Python 3.12 + FastAPI.
3. **Structure:** `Project-Code/` (Git) and `Local-Tools/` (local-only). Confidential documents
   and secrets stay out of Git.
4. **Free-first:** no billing or paid plans. Unconfirmed or paid providers stay disabled or
   mocked.
5. ~~**No training/fine-tuning.**~~ Changed by Omar 19 Nov 2026: the mDeBERTa model is
   fine-tuned before the MVP deadline (Part F, see "Report filter" below). No weight download
   without approval still holds.
6. **Storage/jobs:** local disk for media; a simple asyncio scheduler with job records in the
   database (`jobs` table). No Redis, Kafka or Kubernetes.
7. **Event timing:** PRE / LIVE / POST / UNCLEAR. UNCLEAR goes to moderator review. Nearby help,
   facilities and routes are separate response features.
8. **Publishing:** moderator review for community, uncertain and high-impact items. Official
   items are shown only with source and warning labels, and only if use is permitted. Nothing
   is verified by API or model alone. Stale or unavailable sources are shown explicitly.
9. **Scope:** backend API only; supports five report types (text, photo, voice, video,
   document).
10. **Sources:** best free source per task. NASA FIRMS is used only for satellite fire
    detections. No scraping without confirmed permission.

## Implementation choices made within those decisions

- Record ids are UUID hex strings (text primary keys), so the API id format is the same as
  before.
- Each API request runs its database work in one transaction. Storing a report's original and
  creating its event happen atomically.
- Local database password: the PostgreSQL password in `docker-compose.yml` / `.env.example`
  is a development-only default, reachable only from this Mac (`127.0.0.1`).
- Moderator/admin authentication: since 16 Nov 2026 people log in with username + password
  (staff accounts, see below). `API_KEYS` (SHA-256 hashes) remain only for scripts.
- Event times submitted without a timezone are assumed to be Asia/Kolkata, and the item is
  flagged for review.
- Language identification uses a script heuristic with low confidence; moderators see the
  original text.
- PDF/DOCX parsing, OCR and speech-to-text are deferred, because they need extra packages or
  models.
- Uploaded media is stored unchanged, which keeps EXIF/location metadata. Moderator-only access
  is enforced. Stripping metadata for any public display is an open item.

## Approved by Omar (13 Nov 2026): satellite fires and the Uttarakhand border

- State and district boundaries come from OpenStreetMap (approximate, not Survey of India).
- MVP covers Uttarakhand only. Satellite fire detections clearly **outside** Uttarakhand are
  stored but get no moderator task and are never displayed.
- Detections clearly **inside** Uttarakhand are still confirmed by a moderator during the MVP
  (heat can come from kilns or factories). `SATELLITE_INSIDE_REVIEW=false` switches this off for
  the final product, leaving moderators only the near-border cases.
- Points within `max(1 km, pixel size)` of the state line always go to a moderator.

## API integration approved by Omar (16 Nov 2026)

Omar approved finishing the API part (OSRM, OSM facilities/places, GDELT files, SACHET polling)
without a separate approval per step; anything that needs him (keys, emails, accounts) still
stops for his answer. Choices made on that approval:

- OSRM 6.0.0 instead of the planned 5.27.1 (current release, native on Apple Silicon). Points
  more than 25 km from a mapped road are refused; travel times are labelled as too short in hills.
- Gazetteer places only inside Uttarakhand + 2 km; facilities for the whole map box; district
  taken from the OSM district polygons.
- GDELT: read the 15-minute GKG files (English + translated) instead of the search API.
- SACHET polling switched on (every 10 min) before the NDMA email is sent, on Claude's
  recommendation: the feed is public, NDMA's integration guide (ETag/304) is followed, and data
  is shown only to the client during the MVP. The email is still to be sent before the client
  demo and is required before any public display.

## Staff logins approved by Omar (16 Nov 2026)

- Username + password accounts in our own database (not Google/Firebase sign-in, not keys).
  Passwords as scrypt hashes (Python standard library); login tokens stored only as hashes;
  12-hour logins; 5 wrong passwords lock the account for 15 minutes; accounts are switched off,
  never deleted; the last admin cannot be switched off.
- For the MVP there is **one account: Omar** (admin, also doing the moderator work). More
  moderators are added later with `cheqworld create-staff` or `POST /v1/staff`.

## Safe intake approved by Omar (16 Nov 2026)

- Per sender: 5 reports per 10 minutes and 30 per day; no total limit (in a real disaster many
  genuine people report at once). Refusals are a polite "please wait" with the 112 reminder.
- Files are checked by their content, not only their name; size limits photo 15, voice 20,
  document 15, video 50 MB; files are refused while the disk has under 5 GB free (text works).
- The same report again from the same sender is not stored again. More than 3 links: kept,
  flagged "possible spam" and placed at the back of the review queue (never deleted).
- Admins can block the sender of a report for 7 days; the sender is not told about the block.
- The sender's IP is never stored: only an HMAC-SHA256 hash (key `INTAKE_HASH_SECRET`), in a
  separate table so report originals stay unmodified, deleted after 30 days by the worker.
- Not in this step: removing EXIF/location metadata from photos (needed before any public
  display of media).

## AI models, step 8 (16 Nov 2026)

- Order agreed: OCR, category classifier, similar-report finder, translation; speech-to-text
  only if voice reports stay in the MVP (Omar decides later; voice notes are still accepted and
  listened to by a moderator).
- 8A OCR approved and in use: Tesseract (Homebrew) with only the Hindi and English
  tessdata_best files (27 MB) instead of the 650 MB all-languages package.
- 8B category model approved for download and testing (Omar asked for a fit check first):
  mDeBERTa-v3-base-mnli-xnli, zero-shot in multi-label mode, advisory only (adds the top label
  >= 0.9; never changes review/priority). Switched on only after Omar sees the measured
  results (docs/MODELS.md). Switched on by Omar after seeing them (CATEGORY_MODEL_ENABLED=true).
- 8C "spot repeats": multilingual-e5-small was downloaded and tested on report pairs and added
  nothing over place + time + shared hazard type, so Omar chose the no-model rule and the e5
  files were deleted. Keyword rules gained Hinglish words and plural matching (taxonomy r3).
- 8D translation: opus-mt-hi-en failed the fact test (57%, invented places) and was deleted.
  No translation in the MVP (Omar reads Hindi + English; originals kept). IndicTrans2 later if
  non-Hindi readers or other-language reports appear. Step 8 closed 16 Nov 2026 with two models
  in use: Tesseract OCR and the mDeBERTa category model.

## Scope additions approved by Omar (16 Nov 2026), after the frontend team's questions

- Rules-based district risk level (High / Medium / Low with reasons) - the spec's P0 "risk
  scoring, transparent rules first". Rules approved by Omar and built 16 Nov 2026
  (`config/alert_rules.yaml` -> `risk`, `risk/service.py`, `/v1/risk/districts`,
  `/v1/risk/point`). Only displayable data counts: published incidents and sources listed in
  SOURCES_USE_PERMITTED. Not a forecast; "low" never means safe.
- Speech-to-text for voice reports in the MVP; moderate accuracy is acceptable. Whisper small,
  medium, large-v3-turbo and large-v3 were compared; large-v3-turbo kept as the best fit (best
  Hindi, ~8 s per note), the others deleted. It also transcribes the sound of videos.
- PDF and Word text extraction (done 16 Nov 2026).
- IMD API access request postponed (IMD warnings already arrive through SACHET).

## Step 9B local demo (approved by Omar 17 Nov 2026)

- `cheqworld demo start | check | stop | load-samples | remove-samples` (docs/DEMO.md). Local
  only (API on 127.0.0.1); the team watches on Omar's screen, so no LAN option. `check` reads
  only local things and never calls an outside provider. Migrations are never run by `start`.
- Sample data: 16 MOCK reports through the real pipeline (text processed at once; photo, PDF,
  voice and video queued for the worker like uploads) and 2 MOCK incidents reviewed and
  published by the named sample account `MOCK-sample-data` (not a login), so risk levels show
  HIGH and MEDIUM. `remove-samples` also deletes the MOCK sample files.
- MOCK towns and facilities are only added while no real OpenStreetMap data is imported: on top
  of real places they made names look ambiguous ("two Rishikesh").
- SOURCES_USE_PERMITTED unchanged for the demo (local, internal; permission still pending).

## Fast UNVERIFIED alerts - change to the official spec (approved by Omar 17 Nov 2026)

- The spec allows high-impact items without human review only under "an approved
  authoritative-source rule". Omar approved an additional rule: **community reports may trigger
  an early, labelled UNVERIFIED alert** under the gate in
  `docs/superpowers/specs/2026-11-17-fast-alerts-design.md` (option 3: one report for flood,
  cloudburst, landslide, avalanche with keyword + model agreement, phone GPS, LIVE, 5 km; two
  independent senders for fire, accident, medical emergency, earthquake, 10 km; brakes per
  sender, per district and per event group).
- Every fast alert is followed by CONFIRMED or CANCELLED after a moderator decision. Final
  publication and verification stay human-only; models only name the hazard.
- Fast alerts raise the district risk to MEDIUM at most (never HIGH).
- Moderator queue: `urgent` level, same-event bundles, low-priority noise closed automatically
  after 6 h (kept, reopenable). All numbers in `config/alert_rules.yaml` (r3), changeable after
  the MVP. Off until `FAST_ALERTS_ENABLED=true`.
- Legal check before public use: Disaster Management Act 2005 s.54 (false alarms).
- After the branch review: "reported by N person(s)" counts different senders; a second witness
  must itself be a clean GPS report not rejected by the moderator; an incident closed without
  being published (retracted, expired) cancels its alerts; the public feed shows the location
  rounded to about 1 km; a fault in the fast check never stops the report reaching review.
- Deployment rule: behind a reverse proxy set `TRUST_PROXY_HEADERS=true` with exactly one proxy
  that appends the client address (the LAST X-Forwarded-For entry is used); without it every
  report would share the proxy's address and the per-sender brakes would act state-wide.

## Push notifications - step 9C (approved by Omar 17 Nov 2026)

- MVP = working website + static app wireframe (frontend plan, 30 Oct), so push goes to the
  website (browser push via Firebase). The app uses the same backend later (device type
  stored).
- Approach A: the backend keeps the list of signed-up devices (no login, no name, no location;
  districts + language) and sends to each device, with per-device results; devices gone or
  failing 5 times are switched off; switched-off devices and delivery records are deleted after
  30 days. Approach B (Firebase topics) stays possible: `PUSH_STRATEGY`, same sign-up API.
- After the branch review (18 Nov): only Firebase's `UNREGISTERED` removes a device; outages and
  setup errors never count against devices; sending happens with no database transaction open
  (results saved afterwards, a device removed meanwhile is skipped); same-device sign-ups are
  one database statement; database errors never log values such as device tokens.
- Sign-up limit 200 changes per hour per internet address (Omar, 18 Nov; mobile users share
  addresses); unchanged re-sign-ups are not counted.
- A sender blocked for spam reports can still sign up for alerts (Omar, 18 Nov, option a):
  blocking one address must not cut safety warnings for everyone sharing it. Sign-up records
  and their sender hashes follow the 30-day retention.
- The Firebase private key stays in `Local-Tools/secrets` on the server; MOCK alerts are not
  pushed unless `PUSH_SEND_MOCK=true`. Email and SMS are not in 9C (SMS: paid + DLT).
- The frontend team plans Supabase (PostgreSQL + PostGIS) instead of MongoDB; push does not
  depend on it. Hosting decision (Supabase or other) is for step 10.
- Live test passed 19 Nov 2026 (Omar approved the `google-auth[requests]` download): free
  Spark project `cheqworld-dev` (no Analytics, no Hosting), web app `cheqworld-web-dev`, key file
  in `Local-Tools/secrets`. TEST push seen on Omar's Mac. Push stays off (`FCM_ENABLED=false`)
  until going online; the live project should later be organisation-owned.

## Four small fixes (approved by Omar 18 Nov 2026)

- Place matching: everyday words that are also tiny OSM place names (rain, band, ghat, gaya, mat,
  main, top, temple, khet, dhar, tal and Hindi equivalents) are never matched on their own;
  when a city or town is named, smaller places in OTHER districts are dropped; a village in the
  named town's district stays for the moderator (`config/places.yaml`). Checked on the real OSM
  data: Dharali/Uttarkashi and Sonprayag/Rudraprayag stay "unclear"; Rishikesh, Dehradun,
  Kedarnath, Haldwani are found.
- Source notes updated; incidents from GPS reports get the nearest place name; moderation
  lists get `mock=include|only|exclude`.

## Monitoring (approved by Omar 18 Nov 2026)

- Admin-only live health: `GET /v1/admin/monitor` (numbers + plain-English warnings: stopped
  worker, silent or late feeds, urgent reviews waiting, push failure rate, jobs that gave up,
  low disk) and a built-in page `/monitor` (login on the page, token in memory only). No new
  tables, no outside service, Rs 0. Alerts by email/SMS to the owner: later.
- After the review (Omar, 18 Nov): feed-poll failures are left out of "failed jobs" (the feeds
  table shows them); a report or push job that fails for good is a warning; the 1-hour review
  warning covers only community reports and official warnings (news and satellite are counted
  separately, no warning). The page says "Cannot reach the server" when the API is down.

## Part A - foundations for the Travex design (approved by Omar 19 Nov 2026)

Design: `docs/superpowers/specs/2026-11-19-part-a-foundations-design.md`. MVP is Uttarakhand only
and costs Rs 0. First of five parts (A foundations -> E moderator page -> B accounts -> C
community -> D near-you push + routes).

- **Spec change - show at once:** every usable community report is shown at once, labelled
  UNVERIFIED (location about 1 km, words cleaned), until a moderator confirms (Verified) or
  rejects it (removed). Switch `UNVERIFIED_DISPLAY_ENABLED`, default off; on for Omar's demo; off
  for public use until the legal check (as for fast alerts). Reports of one event form ONE
  public item (grown from the fast-alert groups). Hidden after 6 h without a decision (counted
  from the latest report); a later report revives it. POST ("already over") and news are not
  shown at once.
- **Text shown:** a system title plus the reporter's own words, cleaned automatically (phone
  numbers incl. Devanagari digits, emails, links, UPI ids, Aadhaar-/PAN-like numbers, number
  plates removed); the moderator can hide the words. No public photos in the MVP.
- **Severity** Critical / High / Moderate / Low: rules suggest (category defaults; one level up
  with medical emergency or casualty words; CAP Extreme/Severe/Moderate/Minor; satellite fire
  moderate), the moderator confirms or edits.
- **Risk:** a bar (green -> red) + a number 0-100 + the reasons; the number is the SUM of the
  listed factors, each shown with its points (spec: no opaque scores). Never "safe" or "clear".
- **8 topics for Uttarakhand:** Weather, Landslide & earthquake, Fire, Traffic, Infrastructure,
  Health & rescue, Security & unrest, Other (+ new category `fog`). The designer swaps the
  design's 5 Delhi-style groups for these.
- **Confirm in one tap + reason chip** (saw_myself, called_officials, official_warning,
  several_reports): Verified + published; the chip is public, the note private (spec rule
  "verified needs a written basis" kept).
- **English + Hindi** for every fixed backend text (`lang=en|hi`); user text never translated.
- **Builder-check calls (Claude, 19 Nov):** after confirm the group's id opens the incident;
  switch off = only "show at once" stops; only pushed groups count in district risk; per-report
  decisions keep the group's counts right and Confirm reuses a linked incident; one gazetteer
  match counts as inside; public timeline shows only the reason chip.

## Report filter (approved by Omar 19 Nov 2026)

Design: `docs/superpowers/specs/2026-11-19-report-filter-design.md`. Every new community report
is checked before it can appear at once (UNVERIFIED) or be pushed. A report that trips any check
is **held for the moderator**: never public at once, never pushed (even with show-at-once off),
kept in the queue with the reason (`held_*`) and its normal priority. Nothing is deleted,
rejected or blocked automatically. Switch `SCREENING_ENABLED` (default on).

- Holds: abuse/hate/obscene words; **any** religion, caste, community, region-vs-region or
  politics words (Omar: "anything that can harm anyone's sentiment should not be immediately
  posted"; places of worship are not listed); rumour/chain-message and threat phrases; nonsense
  or fewer than 15 letters; no hazard found; 2+ of the sender's reports rejected in 30 days.
- Word lists (English, Hindi, Hinglish) in `config/screening.yaml`, after a spelling clean-up
  (f*ck, chuuutiya, m@d@rch0d, "k i l l"). Written by Claude; Omar reviews them.
- The **same** mDeBERTa model answers yes/no questions (approach 2, no new download). Measured on
  64 sample reports: only "abusive" (0.80), "attack or kill" (0.80) and "hatred" (0.85) separate
  harmful from clean reports untuned; rumour / threat / religion questions did not, so the word
  lists cover those until fine-tuning.
- **Fine-tuning before the MVP (Omar, 19 Nov 2026; changes item 5):** Part F, late December,
  3-4 days on Omar's Mac (Rs 0): fine-tune mDeBERTa for BOTH jobs (report type + filter) on ~500
  Claude-written, Omar-checked Uttarakhand reports (English, Hindi, Hinglish); **no real user
  data**. Switched on only if better at both jobs on held-out test reports; the current model
  stays available to switch back.

## Report filter fixes + HOLD / FLAG levels (approved by Omar 20 Nov 2026)

Design: `docs/superpowers/specs/2026-11-20-filter-fixes-design.md`, after the final review of
Part A + the filter.
- Two levels: HOLD (not shown, never pushed, moderator decides) and FLAG (shown at once as
  UNVERIFIED, never pushed on its own, "please check" in the queue with the matched word).
- A1: religion / caste / community / party / election words alone only FLAG; together with a
  blame or conflict word ("... ki wajah se", "because of", "साजिश") they HOLD; communal-violence
  words (danga, sampradayik, love jihad...) always HOLD. Chain-message phrases ("please share",
  "sabko bhejo") only flag; rumour phrases and threats hold.
- B1: rejections carry a reason; only `fake` / `abusive` count toward sender history, and a
  confirmed report from the same sender clears the earlier ones.
- AI questions flag at one score and hold at a higher one; a report naming a high-impact hazard
  is only flagged by the AI, never held.
- Release action for held reports; held reports are never auto-closed (link spam still is);
  copies of held reports and copy campaigns are held; a failing filter holds the report
  (`held_filter_error`) instead of losing it.
- After the final review (Omar, 20 Nov): **dam break** is its own hazard type; one person's
  dam-break report is shown as UNVERIFIED but never pushes alone (a second, separate person is
  needed), and a chain message predicting a disaster ("sabko bhejo, kal Tehri dam tootega") is
  held. **Copy campaigns** are held only when the first report was held or flagged; copies of a
  clean report join its alert quietly. A community named together with a high AI hate/abuse
  score is held even in a hazard report; blame counts only when it points at the group.
- Hindi texts of Part A approved by Omar (20 Nov). New since: incident default title
  ("{hazard} near {place}"), the wild-animal-attack and dam-break hazard names - Omar to check.

## Part E: moderator page + demo page (approved by Omar 20 and 23 Nov 2026)

Design: `docs/superpowers/specs/2026-11-20-moderator-and-demo-pages-design.md`. The backend
serves `/moderator` (alerts first; held / flagged / other / background tabs; detail screen with
original files, machine-read text, exact map, sender history, "Behind the scenes") and `/demo`
(public map and list, report form, alert page, Hindi / English, "Behind the scenes" after a
moderator login). For the team demo, which is a comparison of three backends: only built
features are shown. Local-moderator accounts move to December; only Omar moderates in the MVP
demo. From the optimization analysis (23 Nov): the worker runs reports and feed polls in two
lanes (a report never waits behind a poll), each poll has a 120 s limit, the AI model loads when
the worker starts, a database outage is logged once with growing waits, demo logs stay under
5 MB, and news / satellite review items are closed automatically after 48 h (kept, reopenable).

## Real data in the demo (Omar, 23 Nov 2026)

Design: `docs/superpowers/specs/2026-11-23-real-data-demo-design.md`. The team demo shows only
real NASA FIRMS, USGS and NDMA SACHET items: on the demo Mac `SOURCES_USE_PERMITTED=nasa_firms,
usgs_earthquakes,sachet` and `MOCK_MODE=false`; samples removed (internal demo, not public).
Option A: a quiet day is explained, not filled with expired warnings or samples.
- **Present and future only.** The app shows calamities happening now (LIVE: handle and verify)
  or expected (PRE: prediction for planning). Past data is only an input to prediction, and the
  prediction model is used only in routing / the trip planner.
- **A report is never verified because it matches an official or API item** (a warning is a
  forecast, not proof). Duplicate checks, the model and the moderator decide. Step 3 will add a
  hint ("matches an official warning for this area") that moves the report up the moderator
  queue; automatic verification was rejected.
- "Behind the scenes" now explains feed items too: why an official warning or satellite fire is
  or is not public (waiting for a moderator, outside Uttarakhand, expired, replaced, not switched
  on, sample data off), in plain words.
- **District risk counts only checked fires** (Omar 25 Nov 2026, final review I3, option a):
  a satellite fire raises a district to MEDIUM only when the public may see it: no review
  needed, or a moderator checked it and kept it. Fires waiting for a moderator, rejected or
  closed automatically don't count; a fire made part of an incident counts through that
  incident. The risk list now matches the map. Earthquakes are unchanged (instrument data).
- **Confirm and publish for single tasks** (Omar 26 Nov 2026, Option A of 25 Nov): fires,
  earthquakes, news items and single reports stay hidden until checked; then one action
  (`POST /v1/review/tasks/{id}/confirm`, button on every non-held task card incl. Background)
  makes them Verified with one of the 4 reason chips and published. No 'source says so' reason
  (a source never verifies by itself). Held reports must be released first. The item's own
  words are never copied as the public description; only the moderator's summary is public.
  The moderator page no longer offers 'Create incident' (Preliminary, unpublished); the API
  decision stays.
  Final review (26 Nov): refused with 409 when the event is over (POST; present + future only),
  outside Uttarakhand, or part of an UNVERIFIED group (confirm the group instead); severity
  counts as confirmed; the alert page never falls back to a feed item's words.
- NDMA permission email sent by Omar on 23 Nov 2026 to controlroom@ndma.gov.in (public display,
  push, terms). Follow up around 7 Dec if there is no reply.

## Teammate setup (Omar 26 Nov 2026)

- Repo shared with the team. Level 1: the frontend team uses the owner's running backend (one
  set of data; Wi-Fi now, an online server at step 10). Level 2: backend developers run their
  own copy: `cheqworld setup` (own `.env` + new secret, same live feeds, tables on a new
  database, OpenStreetMap boundaries/places from `seed-data/osm/`, ODbL) and
  `cheqworld download-models` (pinned revisions, SHA-256 checked). Windows = WSL 2. The owner's
  database and secrets are never shared. Guide: docs/TEAMMATE_SETUP.md.

## Moderator hint chips (Omar 26 Nov 2026; local branch until MVP-ready)

- Community-report cards show what else the backend knows: official warning covering the place
  (same or related hazard), satellite fire within 5 km / 24 h, earthquake M3+ within 100 km /
  6 h, news within 25 km / 24 h, N different people, the sender's last 30 days (confirmed /
  fake-or-abusive counts, for every moderator, never the identity; duplicate/old/outside rejections
  are honest and not shown against the sender). Help only: no hint verifies,
  publishes or reorders. Rules by source TYPE and hazard in `config/alert_rules.yaml`
  (`moderator_hints`), so new feeds or calamity types (e.g. a rally blocking roads) plug in by
  configuration. Moderators see hints from every source, not only publicly permitted ones.

## Needs me now (Omar 26 Nov 2026; local branch until MVP-ready)

- One list for the moderator, most urgent first, first tab of the moderator page. Points with
  plain reasons that add up to the score: push already sent +40, high-impact type +20, matches
  an official warning +15, flagged +15, +2 per different person (max 10), waiting 15/30/120 min
  +5/+10/+20, sender with fake/abusive reports -10, held by the filter -25 (Omar: held reports
  in the list, ranked lower). Background not in it. Help only: it never decides.

## Waiting-time warning (Omar 26 Nov 2026; MVP version; local branch until MVP-ready)

- Moderator cards show how long they waited: amber after 30 min, red after 2 h (backend decides,
  `needs_me_now.waiting_levels`). Health page: the 1-hour warning stays, plus a CRITICAL line after
  2 h. Help only.

## Close old Background items in one tap (Omar 26 Nov 2026)

- Background tab: News / Satellite fires / Both, older than 6 / 12 / 24 h (no "close all", so a
  fresh fire cannot be closed by accident); count first, then confirm. Closed as `acknowledge` by
  the moderator, audited, reopenable. Never reports, alerts, held or flagged items.

## Reporter rewards (Omar 30 Nov 2026; branch until MVP-ready)

- Each reporter gets a **profile without login**: the app makes a random reporter ID once and
  sends it with every report (`X-Reporter-Id`); only a keyed hash is stored, long-term (not
  deleted after 30 days like the IP sender code). No name or phone. Later: a full profile with
  login, linked to this one so the points are kept (after the moderator and reward work).
- **Demo page remembers the reporter (Omar, 1 Dec 2026, option A):** `/demo` keeps its random
  reporter ID in the browser's local storage (key `travex-demo-reporter-id`, nothing else is
  stored; the login token never is), so the same browser and link stay the same reporter
  across reloads and days. Different browsers, links or a private window = different
  reporters; only a real login can join them (later: option C, the frontend team's login
  checked by the backend, after asking the team who owns citizen login).
- **Points only from moderator decisions:** +10 per confirmed incident, +5 first reporter,
  +2 photo/voice proof, -15 fake or abusive; an **honest mistake costs nothing** (new reject
  reason "Not true (honest mistake)" = `not_true`, 0 points); other reasons 0. Several reports
  about one incident count once. Worked out from the decisions every time.
- **Tags** New / Reliable / Trusted / Watch (thresholds in `config/alert_rules.yaml` →
  `rewards`; `REWARD_DEMO_LEVELS` for low demo thresholds). Option A: **only the moderator
  sees them** (chip, profile, a little higher in Needs me now: Trusted +10, Reliable +5; Watch
  red chip). Hints only, never verification; the public never sees them. Badges, "My points"
  for the reporter and leaderboards: later.

## Journey planner (Omar 2 Dec 2026; branch until MVP-ready)

- Routing is back in scope (25 Nov: "dropped for now"): Omar wants Google-Maps-style journey
  planning from free parts only, taking disasters into account, in the demo.
- Omar's principle: "my work should be to suggest the best possible way around; now it's their
  wish to continue with their wish." Every journey returns a SUGGESTED route around known
  road-blocking hazards AND the FASTEST direct road with every hazard on it.
- Route-around: reports (moderator-confirmed AND UNVERIFIED) of road_blockage, landslide, flood,
  cloudburst, dam_break, snow_avalanche (500 m + 1 km public rounding). Step-down: confirmed +
  UNVERIFIED -> confirmed only -> "no known way around". Official district warnings, satellite
  fires, earthquakes, news and other categories are only listed. Bridge damage (part of
  infrastructure_outage with power cuts) is warn-only until split. All in config/routing.yaml.
- Engine: Valhalla (free, Docker, `exclude_polygons`) next to OSRM; `VALHALLA_URL` empty = off
  -> OSRM, hazards listed only. `/v1/routes` unchanged. Trips are not stored.
- Hazards are the public map's items (rounded report places, public titles). An area holding the
  start or end is not excluded (warning). Times: x1.3-1.8 hill districts, x1.0-1.2 plains, range.
- Place search: our own OSM places + facilities, EN/HI/diacritics, small typos after the first 3
  letters (no database add-on).

## Work queue housekeeping (Omar 2 Dec 2026; branch until MVP-ready)

- Found 2 Dec: all 276 failed + 1 given-up jobs were feed checks (no internet while the Mac
  slept, GDELT server drops, slow FIRMS answers); no report or push job had failed. Old failed
  feed checks are NOT re-run (each fetched "the latest data at that moment").
- `cheqworld demo check` shows failures of the last 24 h only, feed checks apart from report /
  push jobs; a failed report or push job in the last 24 h is a warning. `/health/ready` unchanged.
- The worker's hourly housekeeping deletes finished work queue jobs older than
  `WORK_QUEUE_KEEP_DAYS` (default 14). Never deleted: queued / running jobs and failed or
  given-up report jobs (GET /v1/reports/{id} answers "failed" from them). The feed run log
  (`jobs` table) is not cleaned.
- GDELT: when its server drops the connection while a file is read (ReadError, ReadTimeout,
  RemoteProtocolError), wait 3 s and try that download once more. No retry with no internet.

## API suggestions on the map (Omar 2 Dec 2026; branch until MVP-ready)

- Every permitted API item inside Uttarakhand is shown at once on the public map as an **API
  suggestion** (`kind: api_suggestion`, `source_kind` official_warning / satellite_fire /
  earthquake / news), labelled "not checked by a moderator", drawn differently from reports.
  Replaces the former `official_warning` / `satellite_detection` feed kinds.
- **B (Omar):** satellite fires show at once, before a moderator checks them (replaces the 25 Nov
  "moderator first" rule for display; district risk still counts only checked fires).
- **A (Omar):** news (GDELT) is shown when it names ONE clear Uttarakhand place; the system makes
  the title; the article's words are never shown. `gdelt` added to the demo's
  `SOURCES_USE_PERMITTED`. News with an unclear time is shown as "time not clear" (Claude's call).
- Fires, earthquakes and news leave **after 24 h** (`api_suggestions.hide_after_hours`);
  official warnings stay until their own expiry. Any moderator decision ends a suggestion.
- Moderator tab **API suggestions** (replaces Background): Confirm (Verified incident replaces
  it), Update (title, description, severity, categories; stays a suggestion), Take down (reason).
- Severity: quakes by magnitude (`severity.earthquake`), news from its categories but never above
  moderate. No push for suggestions. Earthquakes: inside Uttarakhand only for now (Omar asked
  whether to show quakes within 100 km; open).

## Categories on the moderator page, several per report (Omar 1 Dec 2026; branch until MVP-ready)

- Asked 30 Nov, approved 1 Dec ("both are approved", "approved from my side"): see and sort by
  category, and make sure the category is right before it goes public; reports can have
  **several** categories.
- **Tick all that apply, the most serious leads** (Claude's call, Omar handed over the how):
  the leading category = the existing severity order (`severity.defaults`; ties keep the order
  given) and gives the title, icon and topic; `other` only alone; at most 4.
- Moderator page: category chips on every card, a **topic filter** (a card shows under every
  topic of its categories), one **picker** in both confirm forms (pre-ticked; "Leads: …"),
  **Change category** on UNVERIFIED alerts (public item follows at once, no push) and on live
  alerts (system title follows, a typed title stays). Lists from the new public
  `GET /v1/categories` (no list in the page code).
- UNVERIFIED alerts keep a list (migration 0013): until a moderator sets it the reports add up;
  once set, nothing automatic changes it and the push gate never contradicts it. Push follow-ups
  name the hazard people were warned about (`pushed_hazard`). A vague (`other`) alert keeps the
  reporter's topic. Public `/v1/alerts?topic=` matches any category of an item.
- Fixed on the way: a group confirm stored the AI's guess as the moderator's categories for every
  report but the first (`evaluation_examples`); now every report gets the moderator's choice.
- **The AI model categorizes first, so its accuracy can be checked** (Omar): intake keeps the
  model's own 3 best labels for every report (`event.extra.category_model_top`, no threshold);
  cards show "AI model: X 62%". Pre-ticks unchanged (keywords + model when at least 90% sure;
  Claude's call: an unsure model label is shown, not ticked). `/monitor` → "Category model vs
  your decisions" (all time, confirmed reports with a stored pick).

## Uttarakhand on the map (Omar 1 Dec 2026; branch until MVP-ready)

- New public API `GET /v1/map/coverage`: the Uttarakhand border and its districts (simplified
  GeoJSON, EN/HI names, OSM attribution) — the same lines the backend checks reports against.
- `/demo` map opens fitted to Uttarakhand, greys everything outside, draws the border (green)
  and the districts (thin, name on hover), with a tip in EN + HI: inside = shown, within ~1 km
  of the border = a moderator decides first, outside = not shown.

## Confirmed alerts end (Omar 1 Dec 2026; branch until MVP-ready)

- A confirmed (published) alert used to stay on the public map forever. Now it **ends by itself
  after 24 hours without activity** (no change by a moderator, no public update, no new report
  in its group): state `expired`, by `system`, recorded in its history, **no push** (a silent
  end is safer than a message that sounds like "all safe"). Setting
  `confirmed_alerts.end_after_hours_without_activity` in `config/alert_rules.yaml` (24 for now;
  the team may change it, also per hazard type later). Checked every hour by the worker.
- The moderator page's **Confirmed** tab now lists every alert live on the map (also those
  without a report group) with "ends by itself around HH:MM" and **Mark as over** (`resolved`,
  optional reason) / **Take down** (`retracted`, reason required; retracted incidents give no
  reward points, as before). New moderator API `GET /v1/review/live`.
- A new report about an alert that has ended starts a **new UNVERIFIED group** (visible), instead
  of joining the old confirmed group silently.
- `/demo` map: smaller dots (confirmed 6, unverified 5) and a lighter "reported around here"
  circle.

## Bug audit fixes (Omar 30 Nov 2026; branch until MVP-ready)

- Moderator page: only an open form pauses the list; every form has Cancel; new items every 5 s
  and when the tab is shown again; a Refresh button (no browser refresh, so the login stays).
  The login is still kept in the page only (20 Nov rule unchanged; option A).
- Hard rule 2 enforced everywhere: an incident with timing POST cannot be published, a group
  cannot be confirmed as "over", and the feed, alert page, route hazards and district risk show
  only PRE / LIVE incidents.
- Hard rule 3 enforced everywhere: a public incident place is rounded to about 1 km (feed, alert
  page, route hazards incl. the distance, push); moderators see the exact point.
- Review fixes (same day): the moderator list is drawn again only when something on it changed
  (or once a minute for the waiting times), so focus, selected text and tooltips stay; a click on
  a button within 0.8 s after the list changed is stopped with a note (it was aimed at the old
  list); one regular refresh at a time (one that has not answered after 20 s never blocks the
  next; logging out drops it), a newer answer always wins, and a hidden or covered window keeps
  refreshing (it may be shared on screen); Cancel keeps other open forms; Refresh asks before
  closing a form. No push about a past event, even one published before the POST check (state
  changes, CONFIRMED follow-ups). Every UNVERIFIED alert still ends CONFIRMED or CANCELLED
  (17 Nov rule): a report linked to a past event ends its alert CANCELLED once nothing else of
  it is open, and a group confirm never reuses a past incident (the open reports make a new one).

## Features from TraQint + free APIs (11 Dec 2026, Omar: "add what is worth adding")

Omar gave full access: keep CheQworld as it is, add the TraQint features and free APIs worth
adding, and give one page to check the whole flow. The analysis stays off this public repo (the partner repo is private).
Ideas, endpoints and river points come from TraQint (A. Chakraborty's repo, private); the code
is re-written for CheQworld (async, our tables, our rules). Branch kept LOCAL until he agrees.

- **Licence gate**: every source in `config/sources.yaml` names its `licence` (open,
  attribution, gated, non_commercial) and the date it was checked. Gated / non-commercial
  sources are never fetched unless listed in `SOURCES_TERMS_ACCEPTED` (state
  `terms_not_accepted`). Public display still needs `SOURCES_USE_PERMITTED` (unchanged).
- **EMSC earthquakes** (attribution): second quake source, includes India's NCS solutions. The
  same quake from USGS and EMSC (other agency, within 100 km and 2 min) is ONE pin: the later
  copy is a duplicate (`same_quake`) with no second moderator task.
- **GDACS** (gated): current international disaster alerts within 300 km (no earthquakes) as
  API suggestions of kind `disaster_alert`; our own text, never GDACS's words; Green / Orange /
  Red -> low / high / critical.
- **Forecast advisories**: Open-Meteo forecast (rain, snow, gusts) at 26 places and GloFAS
  river discharge at 14 river points (both `non_commercial`: fine for the MVP demo, a paid plan
  or another source before selling). Stored as facts (migration 0014: `fact_runs` keeps the raw
  answer, `facts` the numbers; runs kept 30 days so every advisory can be re-derived). Rules in
  `config/conditions.yaml` (IMD rain categories; snow and gust numbers are the team's first
  guess; river thresholds from TraQint ADR-055). Public `GET /v1/conditions`. A forecast is a
  future calamity signal (rule 2); never verification, never "safe".
- **Request limits**: 600 requests a minute per address (429; behind our own proxy the visitor's address) and 60 MB per body (413).
- **Pages**: `/flow` (full flow check), forecast card + diamonds on `/demo`.
- Not taken: auto-accept by trusted reporters (clashes with rule 1),
  in-memory A* routing (Valhalla stays), Supabase, NVIDIA hosted models, B2B and civic events.

## Short rain reports and a place search for reports (Omar 14 Dec 2026)
- **Problem**: Omar's report "Heavy Barish" was held by the report filter ("too short": 11 letters
  < `min_letters` 15; "no hazard": the rain words did not include "barish"), so it never showed as
  UNVERIFIED on the map.
- **Decision ("both")**: (1) everyday rain words name heavy rain: Hinglish `barish, baarish,
  barsaat, barsat`, Hindi `बारिश, बरसात` (taxonomy r6). Plain English "rain" and Hindi "वर्षा" stay
  out on purpose: IMD warnings say "Light rain ... likely". (2) A report that names any hazard is
  never "too short / nonsense" (before: only high-impact hazards). Short texts naming nothing are
  still held. Category evaluation: recall 0.625 -> 0.641, precision unchanged; filter evaluation
  unchanged.
- **Place search for reports** (`/demo`): "Search a place" in "Send a report" uses
  `GET /v1/places/search`; a picked place moves the map and is sent with its name (`place_text`)
  and accuracy 1500 m: coarser than the 1000 m phone-GPS limit, so it shows as UNVERIFIED like any
  report but never counts as GPS for push alerts or as a second witness.

## IMD district warnings (14 Dec 2026, Omar: "do what you feel is the best possible")
- **Why**: the map was nearly empty; SACHET (NDMA's official feed) has answered HTTP 500 for 11
  days. Claude's call among the options: IMD district warnings first (official), Uttarakhand news
  RSS next; NOT events just outside the state (would change "only Uttarakhand"; needs Omar).
- **What**: source `imd_district_warning` (IMD's public map server; idea from TraQint, our code),
  licence gated, shown as an official-warning API suggestion ("a warning, not confirmation of
  damage"), never verified. One item per district and issue, text built from IMD's warning codes
  (no IMD words copied); the newest issue of a district replaces the older one (CAP chain per
  district, `chain_key`); an all-clear removes it. Design:
  `docs/superpowers/specs/2026-12-14-imd-district-warnings-design.md`.
- **Open**: IMD's terms for this endpoint are not confirmed (accepted on the demo Mac only, by
  `SOURCES_TERMS_ACCEPTED`); before going online ask IMD or use the whitelisted official API.

## IMD categories from IMD's codes; 6 weather categories (Omar 14 Dec 2026, taxonomy r7)
- **Problem** (browser check): IMD warnings were categorised by guessing from their text: six
  "Cold Wave, Ground Frost" warnings were `other` (topic Other), Rudraprayag's was `road_blockage`
  (AI model 0.92).
- **Decision** (Omar: "Yes, add all 6"): new categories `cold_wave` (codes 12, 13), `frost` (14),
  `heat_wave` (9, 10, 11), `hailstorm` (5), `strong_wind` (6, 7, 8), `heavy_snow` (3), all topic
  Weather, level moderate, EN + HI names; reused `heavy_rain` (2, 16, 17),
  `thunderstorm_lightning` (4), `fog` (15). Map in `config/imd.yaml`. IMD items take their
  categories from the codes (method `source_code`); the AI model is never asked for them.
- **Measured**: AI questions for the 6 made the model worse (precision at 0.9: 0.862 -> 0.735), so
  they are `not_asked` in `config/zero_shot.yaml`. Their keywords avoid words other categories
  own ("heavy snowfall", "hailstorm"), so community reports are labelled as before
  (eval-categories: no change in any of 111 numbers).

## Moderator items waiting longer than 48 h are closed (Omar 15 Dec 2026)
- **Problem**: only news and satellite items were closed after 48 h; everything else waited
  forever (15 Dec: earthquake items waiting up to 69 h).
- **Decision** (Omar: "only fix this part"): ANY item still waiting after
  `review_queue.close_waiting_after_hours` (48) is closed by the system: decision `acknowledge`,
  note "auto-closed: waiting longer than 48 h", audited, reopenable; never a verification, no
  reward points. Kept waiting (Omar's answers): an item whose own end time is still ahead (a valid
  IMD warning stays on the map until it ends), and held reports (a person always looks at them).
  Reports of a pushed UNVERIFIED alert are never closed by the system (17 Nov rule).
  Flagged and sensitive items (crime, protest, accident, unclear place/time) are included; only
  `pending` items count (`in_review` / `needs_info` were taken by a person). Runs in the hourly
  housekeeping (closes between 48 and 49 h). An item the moderator reopens gets another full
  48 h (review 15 Dec). Duplicates (Omar 15 Dec): an item with another report in the same
  UNVERIFIED alert, or linked as possibly the same event (either way), is never closed alone;
  the set closes together once its newest item has waited 48 h, so a public "N people
  reported" count never drops and nothing waits forever.
- **Not changed** (Omar): public UNVERIFIED lifetime (6 h) and confirmed alert lifetime (24 h
  without activity).

## Moderator page in 3 tabs (Omar 15 Dec 2026)
- **Problem** (Omar): 7 tabs and 9 topic chips; Now repeated Alerts + Other, IMD items were in
  Other and API suggestions, Held / Flagged were almost always 0.
- **Decision** (Omar: "yes go ahead"): tabs **To check** (the ranked "Needs me now" list; red
  **Held** / amber **Please check** badge on the card), **On the map** (what the public sees:
  UNVERIFIED alerts, API items, Confirmed alerts, each labelled; API items not on the map last;
  "Close old items" here), **Closed** (newest decisions first, **Reopen**; not for items that
  became part of an alert). One **Topic** menu listing only topics with items. Same buttons and
  actions; nothing removed from the backend. API: `GET /v1/review/tasks?order=newest_decided`.
- Review (15 Dec): To check asks for up to 200 items (`GET /v1/review/now?limit=`; the old Held /
  Flagged / Other tabs showed 200 each) and its count follows every 30 s on the other tabs;
  Closed leaves out news / satellite items (tidied by the system; a reopen would not bring them
  back); a flagged report inside an UNVERIFIED alert keeps its own Acknowledge / Reject (alert
  -> Open). The topic menu sits on its own row (phones).

## Picture understanding for photos and videos (Omar 15 Dec 2026)
- **Problem** (Omar): photos / videos of just the scene (landslide, heavy rain) had no category
  and were held as "no hazard"; "this level is to be managed".
- **Decision**: free SigLIP 2 base (Omar: "only if its free go ahead and download it"; 1.5 GB,
  Apache 2.0), zero-shot against descriptions in `config/picture_model.yaml`; video = up to 8
  frames. A label that wins with >= 0.7 (`sure_threshold`, measured: docs/MODELS.md) joins the
  categories (method `picture_model`) like the text model's suggestion, so the report shows as
  UNVERIFIED; unsure = chip only. Moderator cards carry `picture_pick`; chip "Picture AI: …".
  Never verifies, publishes or pushes by itself. Switch `PICTURE_MODEL_ENABLED` (off by default).
- Photo only (Omar "Careful", after review): when only the picture names the hazard, the report
  is shown only if the reporter said Happening now / Expected (`flag_picture_only`: shown, never
  pushed alone, never a witness, "Please check: photo only"); otherwise held
  (`held_picture_time`: an old forwarded photo must not look current). The report filter judges
  the words without the picture's help (a threat under a landslide photo stays held). Video:
  only the 8 chosen frames become pictures; a model that fails to load is skipped.
- Test set: both (Claude's Wikimedia Commons photos, never in Git; Omar's real photos later).
  Next: sound model (rain / thunder) is a separate question; then the 4 small media fixes.

## Severity in 3 colours (Omar 15 Dec 2026)
- **Decision** (Omar: "Critical+High = Red"): every severity colour uses only Red (Critical and
  High), Orange (Moderate) and Green (Low; was grey). The level words stay in the API and pages.
  Risk score bands 4 -> 3: green 0-24 "Low risk", orange 25-59 "Moderate risk", red 60-100 "High
  risk" (EN + HI, same words as severity: fix G). Map key says which colour is which.

## Media fixes (Omar 15 Dec 2026: "fix everything u feels should be fixed")
- Voice notes and video sound: up to **10 minutes** transcribed (`STT_MAX_SECONDS` 600; was 2).
- Whisper gets a **word list** (`config/speech_words.yaml`, Hindi / English): "बादल फता" ->
  "बादल फटा". No header and no place names; a transcript repeating 4 list items in a row is
  treated as copied (low confidence: shown, not used by the rules). No fuzzy Hindi matching.
- Severity colours also on the API squares, the map key and the forecast / route lines (one
  orange #E07A10 on the demo page).
- iPhone **.heic** photos: read for text (OCR on a PNG copy) and by the picture model
  (pillow-heif, BSD; its wheel bundles libheif/libde265 (LGPL) and x265 (GPL-2): fine on our
  own server, check before shipping binaries to others; `ml` packages).
- The photo's own **GPS and time** (EXIF): no location sent -> a FRESH photo's GPS (taken within
  2 days, not in the future) is used (signal `location_from_photo`, flag `flag_photo_location`:
  shown, never a witness or a push); an old or undated photo's GPS is never the place (review);
  hints `photo_taken_far` (> 5 km) and `photo_old` (> 2 days,
  `photo_checks` in alert_rules.yaml); a photo-only report with an old photo is held
  (`held_picture_old`). Help only; the photo's exact GPS stays private.

## Affected areas on the map (Omar 15 Dec 2026)
- **Problem** (Omar): a big calamity looked like one dot; IMD district warnings were a small
  square; confirmed alerts had no area.
- **Decision** ("yes go ahead"): every alert with a place carries `affected_area`: official
  district warnings = the whole district; others = a circle of `affected_area.radius_km[hazard]`
  (default 3 km) x `severity_factor` (critical 2, high 1.5, moderate 1, low 0.7). The demo map
  fills these under the pins in the 3 colours (UNVERIFIED dashed, lighter) and has a switch
  "Colour districts by risk" (off by default). SACHET's own warning shapes: later (feed down).

## Search on the moderator page (Omar 15 Dec 2026)
- One **Search** box next to Topic filters the open tab as you type: every word must appear in
  the card's place, district, title, words (a report's own text too, loaded once), category
  names, source, reasons or id; any case, Hindi as typed. Page only, no API change.

## Demo page redesign (Omar 16 Dec 2026)
- The map spans the whole page and is taller (`min(72vh, 760px)`); Send a report and Alerts sit
  below it. Dark page and a dark map: the same free OpenStreetMap tiles darkened in the browser
  (CSS filter; no new map service), alert areas / pins / lines keep their true colours. A summary
  strip over the map: alerts by colour (red / orange / green) and the update time, "Live" dot.
- The "Colour districts by risk" switch (15 Dec) is **removed** (Omar: it felt like a glitch);
  District risk stays as the list. Page only, no API change.

## Routing covers every place (Omar 16 Dec 2026)
- **Problem** (Omar): "right now it's not covering every single place, why??" Place search only
  had towns/villages and health/police facilities; the same hospital showed twice; treks
  (Kedarnath) stopped at the road with "X km from the nearest road"; trips from Delhi failed.
- **Decision** ("start with the whole route part"; R4 download approved the same day):
  - R1: landmarks in place search (temples, gurudwaras, mosques, churches, stations, bus stands,
    airports, helipads, peaks, passes, glaciers, lakes, waterfalls, dams, caves, national parks,
    parks, campsites, viewpoints, heritage sites, sights, chowks), from OSM, kinds in
    `config/places.yaml`. **Search only** (`places.search_only`, migration 0015): never used to
    place a report or name an alert ("Shiv Mandir" would match ~100 temples).
  - R2: one result per place (osmium's outline + area copies dropped at import; same name +
    kind within 1 km shown once in search).
  - R3: walking part for treks: Valhalla's path on foot from the road end, timed at 2-3 km/h
    (`config/routing.yaml` `walk`), hazards near the path listed, EN + HI text; max 40 km.
    Paths up to OSM sac_scale 3 (demanding mountain hiking); alpine routes (4-6) never offered
    (review: Valhalla's default 1 made Sankri -> Kedarkantha a 19 km detour instead of 9.3 km).
  - R4: road map Uttarakhand + Delhi / Chandigarh / Shimla / western UP (Geofabrik northern +
    central zone, ~580 MB, free, cut to 76.5-81.4 E, 28.0-31.9 N) for OSRM and Valhalla; towns,
    stations and airports there are in place search (search only).
- Not changed: hazards and route-around rules; report place matching.

## Travel modes and two routes: fastest + fewest known hazards (Omar 16 Dec 2026)
- **Ask** (Omar, after a /demo screenshot with one thick blue line): "add different means of
  transport and then 2 route give one a fast route and second the safest route keeping the
  alerts in the mind / make it thinner with 2 points on the start and end / for now just keep
  walk, bike or car".
- **Decision:**
  - `mode` car / bike / walk (bike = motorbike / scooter; Valhalla costings auto / motorcycle /
    pedestrian). Car and bike fall back to OSRM; walk needs Valhalla (503 otherwise) and is
    limited to 100 km in a straight line. Times: car and bike engine time x own hill/plains
    factors; walk 2-3 km/h hills, 4-5 km/h plains. Treks' walking part only for car and bike.
  - Two routes: **Fastest** and **Fewest known hazards** (one route "Fastest and fewest known
    hazards" when no other has fewer). Not "safest": hard rule, a route is never called safe
    (Omar can rename).
  - Fewest known hazards = lowest score among the fastest, the engine's alternatives and routes
    asked with avoid areas (step-down: every avoidable hazard -> road-blocking reports ->
    confirmed road blocks). Avoid areas now also: any report (300 m + 1 km rounding) and
    satellite fires (1 km); official warnings, quakes, news and international alerts only count.
    Weights by kind / source x severity; road-blocking report +10; a district warning once per
    route that enters the district (live check: by share, a 125 km detour won). At most 2x the
    fastest time unless the fastest has a road block. All in `config/routing.yaml`.
  - Review fixes: a route around a CONFIRMED road block always ranks before one passing it
    (the step-down goes on while the found route still passes one); a block around the start or
    end is a warning, never `no_way_around`; a district warning is never "avoided" inside its
    district; "Fastest and fewest" only after a real comparison; `hazards_count` includes
    district warnings.
  - Route kinds `suggested` / `other` removed (API change; FRONTEND_GUIDE 3.7c).
  - /demo: Car / Bike / Walk buttons, thin lines on a dark edge (fastest blue, fewest known
    hazards teal), start "A" / end "B" markers, cards with time, km and a hazards chip.
- Not changed: nothing is verified automatically (an avoided UNVERIFIED report is a hint);
  every answer keeps the "no alert does not mean safe" notice.

## Verified and Non-verified alerts (Omar 16 Dec 2026)
- **Ask** (Omar, after ~20 IMD items sat in "To check"): "all the alerts from API are already
  verified, move them directly to the map making the moderator's work easy; if 2 or more APIs give
  the same report make it confirmed; the moderator only needs to check the reports people post";
  then "name the two sections Verified alerts and Non-verified alerts; official ones go into
  Verified, people and the dicey APIs into Non-verified; once a moderator confirms something it
  moves to Verified". Approved: "yes go ahead".
- **Decision (changes hard rule 1 "no automatic verification"):**
  - Verified at once (on the map, no moderator task; Update / Take down still possible): IMD
    district warnings, SACHET (NDMA), earthquakes from USGS / EMSC (config
    `verification.verified_sources`), alerts a moderator confirmed, and a Non-verified feed item
    when a 2nd, different feed source reports a shared hazard within 10 km and 24 h
    (`verification.two_sources`; never the same source, never a person's report, never a
    taken-down or past item).
  - Non-verified (on the map as UNVERIFIED until the moderator confirms or rejects): reports from
    people, NASA FIRMS satellite fires, GDELT news, GDACS.
  - Public items carry `verification` (verified / unverified), `verified_by` (official_source /
    two_sources / moderator / null), `corroborated_by`; labels start VERIFIED / UNVERIFIED (EN + HI).
    An official warning still says "a warning, not confirmation of damage"; a 2-source fire still
    "satellite detection, not ground-confirmed". A verified feed item has `state` "verified".
  - Moderator page: Non-verified alerts | Verified alerts | On the map | Closed. Old pending tasks of
    verified sources leave the list (hidden, not closed: their pins stay).
  - Journey planner: verified feed items weigh 1.5x (`fewer_hazards.verified_factor`).
  - Kept: the risk score's "Confirmed by a moderator" points only for moderator decisions.
- Spec: `docs/superpowers/specs/2026-12-16-verified-alerts-design.md`.

## Open items (need a decision or approval)

- Production-use and redistribution confirmation for SACHET (NDMA email sent 23 Nov 2026, waiting); IMD
  access (email request needed); USDMA, PWD, CWC have no API (skipped, no scraping); GSI
  reference data to identify.
- Data retention periods and DPDP Act review for reporter data and media.
- Which budget document governs, before any paid service is considered.
