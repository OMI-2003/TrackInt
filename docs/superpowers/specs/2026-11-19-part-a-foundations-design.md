# Part A - Foundations: every report shown at once as UNVERIFIED, severity, risk, topics, alert page - design

Status: APPROVED by Omar on 19 Nov 2026 (incl. the 6 calls settled after the builder check). Changes the official spec (see "Spec change").
First of the five MVP parts agreed on 19 Nov 2026 (order A -> E -> B -> C -> D; see
memory `project-goals-2026-11-13.md`). MVP is Uttarakhand only and costs Rs 0.

## Intent and why

The final Travex design (folder `Travex-presentation`, 19 Nov) shows a live map and feed where
people's reports appear quickly, each with a severity (Critical / High / Moderate / Low), a
risk bar, a topic, and its own page. Omar's model for the product: **a report shows up in the
app/website at once, a moderator confirms it quickly, then the data and notifications update.**
Later, local businesses that help tourists in the mountains act as local moderators (Part E).

Today a community report reaches the public only when (a) it passes the strict fast-alert rules
(17 Nov, off by default) or (b) a moderator creates and publishes an incident. Part A makes
**every** usable report public at once, clearly labelled UNVERIFIED, grouped so one event is one
pin, and gives every public item the severity, risk, topic and page the design needs. It is the
foundation the moderator page (Part E), accounts (B), community (C) and near-you push (D) build on.

## Goals

- Every usable community report appears on the public feed within seconds as **UNVERIFIED**.
- Reports about the same event form **one** public item ("reported by 3 people"), not one per report.
- A moderator confirms or rejects the whole item in **one call**; confirm makes it Verified,
  published, and sends the CONFIRMED push; reject removes it and sends CANCELLED if it was pushed.
- Every public item (unverified, incident, official warning, satellite fire) carries
  **severity**, **risk {score 0-100, colour band, reasons with points}**, **topic group**.
- One public page per item: `GET /v1/alerts/{id}` with a public timeline.
- Feed options: nearest first, minimum severity, topic.
- All fixed texts in **English and Hindi** (`lang=en|hi`).
- Everything numeric in `config/alert_rules.yaml`; changeable without code.
- Part C (points) can later count confirmed / rejected / first reports without new data.

## Non-goals (Part A)

- No accounts, comments, confirm/dispute votes, follow, points (Parts B, C).
- No change to WHO gets a push: push targeting by distance and severity is Part D. Part A keeps
  today's fast-alert push rules (gate + brakes, `FAST_ALERTS_ENABLED`).
- No moderator screens (Part E); Part A adds the API those screens will call.
- No public photos or media (Omar, 19 Nov: sensitive; later = moderator picks + auto-blur).
- No machine translation: user text is shown as written (cleaned), never translated.
- No Delhi-NCR.

## Anti-goals (failure even if it "works")

- A reporter's phone number, email, ID number or exact GPS position shown to the public.
- Five reports of one landslide shown as five pins, or needing five moderator taps.
- An unverified item that looks verified, or a risk band that reads as "safe" / "clear".
- A score without its reasons (spec: "avoid opaque all-hazard scores; show component factors").
- An unverified item left on the public map for days with nobody deciding.

## Spec change (needs Omar's approval; logged in docs/DECISIONS.md)

The spec says community reports are shown only after human review, unless an approved rule
allows it. Omar approved on 19 Nov 2026: **every usable community report is shown at once,
labelled UNVERIFIED, location coarsened to about 1 km, text cleaned; a moderator then confirms
(Verified) or rejects (removed)**. Behind a switch `UNVERIFIED_DISPLAY_ENABLED` (default
**false**; Omar's demo `.env` sets it **true**). It stays off for real public use until the
legal check Omar already planned for fast alerts covers this wider rule.

## Approaches considered (Omar chose 1 on 19 Nov)

1. **Grow the existing fast-alert groups (chosen).** The `fast_alerts` table already groups
   reports of one event (via the "possibly the same event" links), counts different people,
   coarsens location, says "still unconfirmed" after 3 h, and sends CONFIRMED / CANCELLED. Part A
   makes every usable report create or join such a group; only groups that pass today's
   fast-alert rules also push. One tested system; one pin per event; one tap per event.
2. Show each raw report directly in the feed - rejected: one pin per report, no "reported by N
   people", N taps to confirm.
3. Turn every report into a Preliminary incident automatically - rejected: puts "under
   moderator review" labels on items no human has seen (against the spec), floods the
   moderator's incident list.

## Design

### 1. Unverified groups (grown from fast alerts)

Naming: in the code and API the concept is now an **unverified group**. The table keeps its
name `fast_alerts` (renaming a table with live data and foreign keys is risk without benefit);
code, docs and API say "unverified group"; existing `kind: "unverified_report"` stays.

**Who becomes public** (when `UNVERIFIED_DISPLAY_ENABLED=true`) - a community report
(`source_type = user_report`) that:
- has a location inside Uttarakhand (`border_check = inside`) with a point: phone GPS, or a
  place name matched to ONE place (not ambiguous, not "unknown");
- is not flagged as possible spam (`SPAM_LINKS_REASON`) and is not MOCK when MOCK_MODE is off;
- has timing PRE, LIVE or UNCLEAR (POST = "already over" is not shown at once; it waits for the
  moderator as today).
News (GDELT), official and satellite items are unchanged (news never shown at once).
Exact copies (same content) and "possibly the same event" reports **join** the group of the
report they match instead of making a new one.

**Group fields added** (migration 0011): `severity` (suggested, see 3), `topic` (see 4),
`public_text` (cleaned words, see 2), `text_hidden` (bool), `pushed` (bool: a push went out),
status gains `expired` (hidden after 6 h), `trigger_rule` gains `display_only`. Old rows:
`pushed = true`, severity/topic computed from their hazard.

**Push stays as today:** a new group pushes (UNVERIFIED push, then CONFIRMED / CANCELLED) only
when `FAST_ALERTS_ENABLED=true` and today's gate passes (single-report hazard types with model
agreement, or two independent senders; GPS; brakes). Otherwise the group is display-only
(`trigger_rule = display_only`, `pushed = false`). A display-only group that later gains a
second independent sender and passes the two-report rule is upgraded to pushed (same group).

**Lifetime on the public feed:**
- from 3 h without a decision: label "still unconfirmed after N hours" (existing text);
- after 6 h without a decision (`unverified_hide_after_hours: 6`): status `expired`, hidden
  from the public feed and page (page answers 410 "no longer shown"); the reports stay in the
  moderator queue, untouched. A moderator can still confirm an expired group (it becomes
  confirmed and visible) or reject it. **My call:** an expired pushed group sends **no** extra
  push (people got UNVERIFIED; they get CONFIRMED if it is confirmed later).
- "6 h" counts from the group's **latest** report (a fresh report keeps the event visible).

**Location shown:** GPS -> rounded to 2 decimals (about 1 km, as today). Place-name reports ->
the matched place's point. Never the reporter's exact position.

### 2. Cleaned public text

The public sees a **system title** plus the reporter's **own words, cleaned** (Omar, 19 Nov).
- Title: bilingual template from `alert_rules.yaml` - "UNVERIFIED: Landslide reported near
  Joshimath" / "असत्यापित: जोशीमठ के पास भूस्खलन की सूचना" (existing `alert_title`).
- Words: the first report in the group that has text, after `clean_public_text`:
  removes phone numbers (Indian mobile and landline, with/without +91 and spaces), emails,
  web links, UPI ids, Aadhaar-like 12-digit numbers, PAN-like ids, vehicle number plates
  (privacy of bystanders); collapses whitespace; max 500 characters. Removed parts become "[…]".
  Voice notes: the transcript; documents: not shown (only the title).
- Moderator can hide the words with one call (`text_hidden = true`): the public then sees only
  the title. Later reports' words are not shown (the count is).
- The reporter's own optional `title` (new form field) is stored for the moderator, not shown
  publicly in Part A (the public title is always the system title).

### 3. Severity (Critical / High / Moderate / Low)

Rules suggest, the moderator confirms (Omar, 19 Nov). Rules in `alert_rules.yaml -> severity`:
- **Community reports / groups:** default level per category, e.g. landslide, flood, cloudburst,
  snow_avalanche, earthquake, fire, accident -> **high**; heavy_rain, thunderstorm_lightning,
  road_blockage, infrastructure_outage, crime, protest, fog -> **moderate**; other -> **low**.
  Escalate one level (max critical) when the report also has `medical_emergency` or casualty
  words (dead, trapped, missing, injured; Hindi/Hinglish equivalents from the taxonomy) - a
  landslide with people trapped is **critical**. With several categories, the highest wins.
- **Official warnings (CAP):** Extreme -> critical, Severe -> high, Moderate -> moderate,
  Minor/Unknown -> low.
- **Satellite fire:** moderate. **Earthquake (USGS):** M >= 6 critical, 5-5.9 high, 4-4.9
  moderate, below 4 low.
- **Incidents:** new column `incidents.severity`, set by the moderator when confirming or creating
  (defaults to the suggestion); editable later. Existing incidents: filled from their categories.
- The API marks whether a level is `suggested` (rules) or `confirmed` (a moderator chose it).

### 4. Topic groups (8, Omar 19 Nov)

`config/taxonomy.yaml` gains a `topics` list (id, English and Hindi name) and a `topic` per
category:
| Topic | Categories |
|---|---|
| weather (Weather / मौसम) | heavy_rain, thunderstorm_lightning, cloudburst, flood, snow_avalanche, **fog (new)** |
| land (Landslide & earthquake / भूस्खलन और भूकंप) | landslide, earthquake |
| fire (Fire / आग) | fire |
| traffic (Traffic / यातायात) | road_blockage, accident |
| infrastructure (Infrastructure / बुनियादी ढाँचा) | infrastructure_outage |
| health (Health & rescue / स्वास्थ्य और बचाव) | medical_emergency |
| security (Security & unrest / सुरक्षा और अशांति) | crime, protest |
| other (Other / अन्य) | other |
New category `fog` (keywords: fog, dense fog, low visibility / कोहरा, धुंध / kohra, dhund).
An item's topic = the topic of its main (highest-severity) category. The taxonomy version bumps.

**Report form:** `POST /v1/reports` gains optional `topic` (one of the 8 ids) and `title`
(<= 120 chars). The topic is a hint: shown to the moderator, and used for the group's topic only
when keyword rules and the model found no category. It never changes the event's categories.

### 5. Risk: score 0-100 + colour band + reasons with points

Omar (19 Nov): a bar from green to red, the number, and the reasons. Spec: show the factors.
The score is a **sum of listed factors**, every factor shown with its points, clamped to 0-100.
Config `alert_rules.yaml -> risk_score` (starting values, tunable):
- Base by severity: critical 80, high 60, moderate 35, low 15.
- Confirmed by a moderator (Verified incident) +10; official source (CAP warning) +10.
- Unverified, one person -10; each further different person +4 (up to +12).
- Still unconfirmed after 3 h -5. Timing POST (already over) -20.
Band from the score: 0-24 green, 25-49 yellow, 50-74 orange, 75-100 red; each band also has a
name (en/hi). Output on every item:
`"risk": {"score": 64, "band": "orange", "reasons": [{"text": "Landslide (High)", "points": 60},
{"text": "Reported by 2 different people", "points": 4}]}`.
Nothing ever says "safe" or "clear"; the existing notices stay on every response. District risk
(`/v1/risk`) is unchanged in Part A (the design does not use it; unverified groups still count
there as at most MEDIUM, as approved on 17 Nov).

### 6. Feed and alert page

`GET /v1/alerts` keeps every existing field (frontend guide stays valid) and adds per item:
`severity` {level, source: suggested|confirmed}, `risk`, `topic` {id, name}, `distance_m`
(when `lat`/`lon` are given). Unverified items add `text` (cleaned words or null when hidden).
New optional query parameters:
- `lat`, `lon` -> `distance_m` on items with a location; sort nearest first.
- `min_severity` (critical|high|moderate|low) -> the design's "Alerts" tab = `min_severity=high`.
- `topic` (one of the 8).
- `lang` (en|hi, default en) -> labels, titles of system items, notices, severity/band/topic
  names and risk reasons in that language. User text is never translated.

`GET /v1/alerts/{id}` (public, no login): any item kind by id. Returns the feed item plus:
- `description`: incidents -> moderator summary (new `summary` on confirm, editable; defaults to
  the first report's cleaned words); unverified -> cleaned words; official -> warning text.
- `timeline` (public-safe, newest first): first report received (time), "N more people reported
  it" (times), confirmed by a moderator (with the reason chip's label, never the free note),
  updated (moderator public updates, see 7), cancelled / no longer shown.
- `report_count`, `people_count`, `place_name`, `district`, `source` + attribution, `notice`.
- 404 unknown id; 410 for rejected / expired / unpublished items ("no longer shown").
Never returned: reporter identity, sender hash, exact GPS, media, moderator notes.

### 7. Moderator API (for Part E's page; login required)

- `GET /v1/review/unverified?status=active|expired|all` - groups with their reports (task ids,
  original text, cleaned text, suggested severity/topic, people count, pushed or not).
- `POST /v1/review/unverified/{id}/confirm` -
  `{"basis": "saw_myself|called_officials|official_warning|several_reports", "note": "...",
  "severity": "...", "title": "...", "summary": "...", "categories": [...]}` (only basis
  required). In ONE transaction: creates an incident from the group's first report (others linked
  as supporting evidence; existing tasks of the group closed), sets severity/summary, publishes,
  moves it to **verified** with `verification_basis` = chip label + note (keeps the spec rule
  "verified needs a written basis"), and runs the existing CONFIRMED follow-up (push only if the
  group was pushed). Timing UNCLEAR -> the existing 409 asks for `timing` in the body.
- `POST /v1/review/unverified/{id}/reject` `{"reason": "..."}` - rejects all the group's open
  tasks (existing reject path), group -> cancelled, CANCELLED push only if it was pushed.
- `POST /v1/review/unverified/{id}/hide-text` / `show-text`.
- `POST /v1/incidents/{id}/updates` `{"text": "..."}` (+ optional `text_hi`) - a public update
  line on the incident's timeline ("One lane open again at 14:10"). Audited.
- Existing task decisions keep working; the "Confirm" path is the fast one.
The local-moderator district limits arrive with Part E (these endpoints take the actor as today).

### 8. Languages

Every fixed text Part A adds or returns exists in English and Hindi in `alert_rules.yaml` /
`taxonomy.yaml`: labels, titles, notices, severity names, band names, topic names, risk reason
templates, timeline lines, basis chip labels. Claude writes the Hindi; **Omar checks it** before
merge (he reads Hindi).

### 9. Ready for points (Part C)

No new data needed: group membership already records each report's join time (first reporter =
earliest), and every report keeps its review decision (confirmed via incident evidence,
rejected, acknowledged). Part C counts points from these.

## Data changes (migration 0011)

- `fast_alerts`: + `severity`, `topic`, `public_text`, `text_hidden` (default false), `pushed`
  (default true for existing rows), `last_report_at`; status check + `expired`; trigger_rule check
  + `display_only`.
- `incidents`: + `severity`, `severity_source`, `verification_basis_code`; `summary` already exists.
- New `incident_updates` (id, incident_id, text, text_hi, created_by, created_at, is_mock).
- `raw_items` or event `extra`: reporter's `topic` hint and `title` (builder's choice).
Back up the dev DB before migrating (as for 0009/0010).

## Settings

- `UNVERIFIED_DISPLAY_ENABLED` (default false; demo true). `FAST_ALERTS_ENABLED` unchanged.
- `alert_rules.yaml`: `severity`, `risk_score`, `unverified` (hide_after_hours 6, texts), basis
  chips; `taxonomy.yaml`: `topics`, `fog`. Versions bump.

## Testing

TDD as always; full suite with `CHEQWORLD_REQUIRE_DB=1`, 0 skipped. Must cover at least: who
becomes public and who not (POST, spam, outside, ambiguous place, mock); grouping (copy and
same-event join; one pin); cleaning (each removed pattern, Hindi text untouched); severity rules
and escalation; risk sum and bands (never "safe"); 3 h label, 6 h expiry from the latest report,
confirm after expiry; confirm/reject in one transaction incl. CONFIRMED / CANCELLED only when
pushed; feed filters, distance sort, `lang=hi`; alert page for all four kinds, 404/410, no
private fields; switch off = today's behaviour exactly.

## Docs to update

DECISIONS (spec change + severity/risk/topics), FRONTEND_GUIDE (+ republish the guide page;
note for the designer: 8 topics, voice-note button, level bar + number + reasons, never "clear"),
API.md + openapi.json, DATA_FLOW, alert_rules/taxonomy comments, progress page.

## Settled after the builder check (Claude's calls, 19 Nov; Omar can veto)

1. **After confirm** the group stays (status `confirmed`, `incident_id` set). `GET /v1/alerts/{group_id}`
   returns the incident's page with `"replaced_by": "<incident id>"` (push links keep working);
   the feed shows only the incident, never both. A **later report** that matches a confirmed
   group's reports joins that group (not shown as a new pin); its review task gets the reason
   `matches_confirmed_incident` with the incident id, so the moderator links it with one tap.
   A later report matching an **expired** group revives it (status back to `active`,
   `last_report_at` = now): same pin, not a new one. Grouping therefore looks at active, expired
   and confirmed groups, not only active ones.
2. **Switch off** (`UNVERIFIED_DISPLAY_ENABLED=false`) means only: no display-only groups are
   created and the 6 h expiry does not run; pushed fast alerts behave exactly as today. The new
   fields (severity, risk, topic), the alert page, feed filters, `lang` and the moderator API are
   additive and always on.
3. **District risk:** only **pushed** groups count as a reason (max MEDIUM), exactly as approved on
   17 Nov; display-only groups do not change district risk. Route hazards (`hazards_near_route`)
   are unchanged in Part A; unverified items on routes are decided in Part D.
4. **Old per-report decisions keep the group consistent:** rejecting/acknowledging one report
   removes it from the group's public counts (count recomputed); the group is cancelled when no
   report is left open (existing rule). Linking a report to an existing incident ties the group
   to that incident, and a later Confirm uses **that** incident (never a second one).
   Auto-close of low-priority noise keeps working for **display-only** groups (it closes their
   tasks after 6 h; the group then ends as cancelled, no push); it still never touches pushed
   groups.
5. **Place-name reports:** the gazetteer holds only Uttarakhand places, so one unambiguous match
   counts as inside; the group's district is the matched place's district. No change to how other
   sources' locations are checked.
6. **Basis:** new column `incidents.verification_basis_code` (saw_myself | called_officials |
   official_warning | several_reports); the timeline shows only that chip's label; the free note
   stays in `verification_basis` for moderators. Incidents verified before Part A show
   "Verified by a CheqWorld moderator" with no detail.

## Left to the builder

Exact regexes for cleaning; where the reporter's topic/title hint is stored; SQL shape of the
feed filters; how the group's "main category" is picked when the model and keywords disagree
(highest severity wins, then keyword rules over model).
