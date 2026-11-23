# Moderator page + public demo page (Part E, first half) - short design

Status: APPROVED by Omar on 20 Nov 2026. Branch `feature/part-e-moderator-demo`.

## Intent and why

Three people are building the backend separately until the MVP; the team picks the best one.
Omar wants to show his backend **early** (target Wed 25 Nov), showing only features that are
already built, and make clear the MVP is ~70% done. Today the backend can only be shown through
`/docs` (raw JSON). These two pages make every built feature visible on screen, and the
"Behind the scenes" panel shows what makes this backend stronger: what happens between a report
arriving and a pin on the map.

## Omar's decisions (20 Nov 2026, afternoon)

- E1 Moderator main screen = **alerts first**: one card per event, urgent first (severity,
  place, people count, age, flag note), quick Confirm / Reject / Open; Held and Flagged in their
  own tabs.
- E2 Alert detail shows: original evidence (words, photo, voice player, document, machine-read
  text marked as such); small map with exact pins + district, place, GPS accuracy; why flagged
  (filter reasons with the matched word, AI suggestions marked, severity + risk reasons); sender
  history (reports sent / rejected) with a Block button (admin).
- E3/E5 Only Omar moderates until the demo. Local-moderator accounts move to December (the page
  is built so district-limited accounts plug in later: same page, fewer tabs; held reports only
  for the admin).
- E4 Demo page = map + alert list, send-a-report form, alert page, Hindi / English switch.
- E5 "Behind the scenes" panel: step by step what the backend did with a report.
- Look: the Travex B2B app (Inter / Inter Tight, background #E8ECF1, glass-like white cards,
  red for critical, green for OK, dark mode), phone-first.

## Approaches (Claude's call; Omar talks outcomes)

1. **Pages served by the backend (chosen)** - static HTML + plain JavaScript, like `/monitor`:
   `/moderator` and `/demo`. No new tools or build step, Rs 0, nothing extra to start.
2. Separate React/Vue app - nicer components, but a build toolchain and a second process; the
   public app is the frontend team's job anyway.
3. Server-rendered pages - simplest, but no live map or live "Behind the scenes" updates.

## Design

### 1. Moderator page - `GET /moderator`
- Login on the page (normal staff login); token kept in page memory only (as `/monitor`).
- Tabs: **Alerts** (`GET /v1/review/unverified`, active groups, urgent / pushed first),
  **Held** (`/v1/review/tasks?held=only`), **Flagged** (`flagged=only`), **Other** (pending
  community and official tasks in no group and not held: unclear place or time - Claude's call,
  otherwise these would be invisible), **Background** (news and satellite items,
  `background=only`, tidied after 48 h). Counts on each tab; refresh every 15 s.
- Alert card actions: **Confirm** (reason chip + optional note, severity), **Reject** (reason:
  fake / abusive / outside area / old / duplicate / other), **Hide text / Show text**, **Add
  public update**, **Open**.
- Held / flagged / other report actions: **Release** (held), **Reject** with reason, **Create
  incident** / **Acknowledge** (other), **Open**.
- Detail screen (E2) from `GET /v1/events/{id}` + media download + a new small endpoint (below).
- Header: link to `/monitor` (admin), log out, light / dark.

### 2. Demo page - `GET /demo`
- Map of Uttarakhand (Leaflet from a pinned CDN version, OpenStreetMap tiles with attribution)
  + list from `GET /v1/alerts` (refresh every 5 s): UNVERIFIED / Verified labels, severity,
  risk bar + number + reasons, topic filter, district risk colours optional.
- Send-a-report form (`POST /v1/reports`): text, optional photo / voice / document, "use my
  location" or tap on the map; shows the after-report message (EN + HI).
- Alert page (`GET /v1/alerts/{id}`): description, timeline, labels, sources.
- Hindi / English switch (`lang=hi|en`).
- **Behind the scenes** panel (moderator login on the page, because it shows internal data):
  after a report is sent, polls a new trace endpoint and shows each step with a tick / cross.

### 3. New backend pieces (small)
- `GET /v1/reports/{report_id}/trace` (moderator): ordered steps built from the stored raw item,
  event, review task, group, notifications and audit - saved original, text read from files
  (OCR / PDF / voice), language, timing, hazard type (rules + AI score), place + border check,
  filter (held / flagged + matched word, or passed), duplicate / same event, severity + risk,
  shown at once or held, push decision and why. Nothing new is stored.
- `GET /v1/events/{event_id}/sender` (admin): this anonymous sender's reports in the last 30
  days, rejected (by reason), confirmed, and whether blocked. No IP or hash in the answer.

### 4. Demo script
`docs/DEMO_SCRIPT.md`: a 10-minute walk-through for the team with ready-to-type reports and
what each shows - clean landslide (shown at once), rude real emergency (held, keeps priority),
"Sikh pilgrims stuck…" (flagged, shown), photo with Hindi text (OCR), voice note (transcript),
dam-break hoax (held / needs 2 people), same event from a 2nd person (one pin, count 2), confirm
on the moderator page (map turns Verified), route with hazards, district risk, `/monitor`.

### 5. Fixes found by the optimization analysis (Omar approved 23 Nov 2026; demo moves to Thu 26)
Measured on the running demo on 20 Nov:
- **Reports never wait behind feed checks**: the worker runs two lanes at once - one for reports
  and push sending, one for feed polls - and every feed poll gets a time limit (120 s). Measured
  before: a news poll took 11.5 s typically, 179 s for 1 in 10, 24 min at worst, and a citizen
  report waited behind it.
- **AI model loaded when the worker starts** (was: on the first report, +3.6 s).
- **Tidy queue for the demo**: news (GDELT) and satellite (NASA FIRMS) review items get their own
  "Background" tab and are closed automatically after 48 h (kept, reopenable; was 110 of 112
  waiting items). `demo load-samples` must fill the public map (UNVERIFIED and verified items).
- **No log flood when the database is down**: the worker waits longer between retries (up to
  60 s), writes the full error once and then one short line every 5 minutes, and says when it
  recovered; `demo start` keeps logs under 5 MB (older part kept as `.1`). Measured before:
  1,445 error reports, 12 MB in one night.
- December: housekeeping (delete old job rows after 30 days, index on `events.duplicate_of`) and
  accuracy (Part F).

## Constraints / safety
- Every reporter text is inserted as text, never as HTML (no script injection).
- Exact report locations only on the moderator page; the demo page shows the public ~1 km
  location only.
- Pages send no data anywhere except this backend and the map tiles; no tracking.
- Works with the demo switches as they are (show at once ON, push OFF, fast alerts OFF).

## Non-goals (this week)
Local-moderator accounts (December), accounts / comments / near-you push (B, C, D next),
the real public app (frontend team), any new AI.

## Left to the builder
Exact layout and wording, refresh intervals, which Leaflet version, how media previews look,
test layout (API tests for the two endpoints; page tests check the pages are served and contain
no inline user data).
