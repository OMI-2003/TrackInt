# API suggestions on the map (2 Dec 2026)

Approved by Omar on 2 Dec 2026: "show all the reports from the APIs on the map, not as
unverified but as something else like API suggestions, and give the moderator control to
confirm, take it down and update it"; "go ahead with A and B"; "after 24 hours please remove
the pin". Branch `feature/api-suggestions` (on top of `feature/categories`).

## Why
The demo should show what every working API brings, at once, while the moderator stays in
control. Today: NASA fires inside Uttarakhand wait for a moderator (25 Nov rule) and are never
on the map before that; news (GDELT) is never public; SACHET warnings and USGS quakes show at
once as `official_warning` / `satellite_detection`-style items. Last 7 days: ~63 fires inside
Uttarakhand, 1 SACHET warning, 0 quakes, ~42 news items (few with one clear place).

## Decisions (Omar)
- One new public pin type, **API suggestion**, different from UNVERIFIED reports, with its
  source on it. Shown at once.
- **A**: news (GDELT) is shown, but only when it names **one clear Uttarakhand place**; the title
  is made by the system; the article's own words are never copied (hard rule 3).
- **B**: satellite fires are shown at once, before a moderator checks them (replaces the 25 Nov
  "moderator first" display rule; the review task for the moderator stays).
- Fires, earthquakes and news leave the map **after 24 hours** without a decision; an
  official warning stays until its own expiry (as in the approved point 4: "official warnings
  end at their own expiry time" - hiding a government warning still in force would be unsafe).
- Moderator controls: **Confirm** (becomes a Verified alert), **Take down** (removed, with a
  reason), **Update** (fix title, description, categories, severity; stays a suggestion).

## Rules (unchanged hard rules)
No automatic verification (a suggestion is labelled "not checked by a moderator"); past (POST)
events never public; only sources in `SOURCES_USE_PERMITTED` are public (the demo adds `gdelt`
to it, approved by A); outside Uttarakhand never; feed words never copied for news.

## Design
### Which items are API suggestions
Feed events (raw item source type official_agency, satellite, recognized_org earthquakes, news)
from a permitted source, and:
- inside Uttarakhand (`location_quality` not `outside_coverage`); news only with
  `location_quality = approximate` and a point (one gazetteer place; `ambiguous` / `missing`
  never);
- timing PRE or LIVE; **news also UNCLEAR** (Claude's call: almost every news item has an
  unclear time; it is shown as "time not clear"; POST never);
- one pin per event: nearby fire detections are already merged (`duplicate_of`, 1 km / 3 h);
  official CAP warnings keep their current-version rule;
- age: fires, quakes and news received within `api_suggestions.hide_after_hours` (24,
  `config/alert_rules.yaml`); official warnings: their current CAP version until its own expiry
  (today's rule, unchanged);
- no moderator decision yet that removes it: **confirmed** (made / linked to an incident: the
  incident pin replaces it), **taken down**, or any other moderator close (reject, acknowledge);
  a system auto-close after 48 h changes nothing (it is older than 24 h anyway).
- `review_required` no longer hides a feed item (B); the review task stays for the moderator.

### Public item (`GET /v1/alerts`, `/v1/alerts/{id}`)
`kind: "api_suggestion"` (replaces `official_warning` / `satellite_detection` in the feed),
`source_kind`: `official_warning` | `satellite_fire` | `earthquake` | `news`, `source`
{id, name}, label EN/HI ("API suggestion from <source>, not checked by a moderator";
official: "Official warning from <source> - a warning, not confirmation of damage"; satellite:
"... not ground-confirmed"; news: "News mention - not checked; time not clear" when UNCLEAR),
title (system-made for news and fires: "<Category> near <place>"; official/quake as today),
categories (ordered), topic, severity (suggested; moderator's when updated), location
(official area as today; points of reports never exact - feed points are not reporters),
`ends_at`, `updated_by_moderator` (bool). Severity (builder check, Claude's calls): official
warnings and fires as today (`for_cap`, `for_satellite`); earthquakes by magnitude with the risk
limits (>= 5.0 high, >= 4.0 moderate, else low); news from its categories (`suggest_for_report`)
but never above `moderate` (not checked). A moderator's Update sets it.

### District risk (unchanged)
Risk keeps the 25 Nov rule: only fires a moderator checked (or that needed no review) count.
Showing a fire as a suggestion does not raise a district's level; a take-down does not change
risk counting either. Quakes and warnings count as today.

### Earthquakes (open question to Omar)
Today quakes are not in the public feed at all (they only raise district risk within 100 km).
Default built: quakes INSIDE Uttarakhand only (the "never outside" rule). Omar may choose to show
quakes within 100 km (most felt quakes start in Nepal / Himachal) with their real place name.

### Moderator
- New tab **API suggestions** (replaces Background; the "close old items" box moves with it):
  `GET /v1/review/suggestions` (moderator) lists every API suggestion currently on the map plus
  the ones waiting in the queue: source, title, place, categories, model pick, time left,
  shown/hidden and why.
- `POST /v1/review/suggestions/{event_id}/confirm` (same body as task confirm: basis, note,
  severity, title, summary, categories, timing) → Verified, published incident (reuses
  `confirm_task`; creates the review task first if the item has none).
- `POST /v1/review/suggestions/{event_id}/take-down` `{reason}` → off the map at once (its
  review task closed as `reject` with the reason; no reporter points involved: feed items).
- `POST /v1/review/suggestions/{event_id}/update` `{title?, summary?, severity?, categories?}`
  → stored with the event (`extra.suggestion`, no migration), shown on the public pin
  ("updated by a moderator", still a suggestion). Categories checked like everywhere (1-4).
- All actions audited. No push for suggestions (pushes stay for UNVERIFIED reports only).

### Demo map
API suggestions drawn as a hollow square (not a dot) in the source's colour; the legend/tip
names them. Official areas as today.

### Docs
FRONTEND_GUIDE (new kind, fields, actions), API.md, openapi, DECISIONS (A, B, 24 h; replaces
the 25 Nov fire rule for display), DEMO_SCRIPT.

## Left to the builder
Colours, exact label wording, ordering of the tab.
