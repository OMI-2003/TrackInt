# Step 1: real data in the demo (short design)

Date: 23 Nov 2026. Approved by: (waiting for Omar).

## Why
The team demo on Thu 26 Nov is a comparison between three backend builders. Real data
(NASA fires, USGS earthquakes, NDMA SACHET warnings) is more convincing than samples.
Omar's rule (23 Nov): the app shows only PRESENT (live: handle and verify) and FUTURE
(PRE: prediction for trip planning) calamities. Past data is only an input to prediction,
and prediction is used only in routing / the trip planner.

## Goals
- The demo machine shows real NASA FIRMS, USGS and SACHET items on /demo and /moderator.
- No sample (MOCK) data anywhere in the demo.
- Every real item carries the right label ("Official warning issued by ..." /
  "Satellite detection by ... - not ground-confirmed") and source credit, and its
  "Behind the scenes" panel makes sense for a feed item (not only for citizen reports).
- DEMO_SCRIPT.md tells the presenter what to do on a quiet day.

## Non-goals
- No expired or past warnings on the public map (Omar chose option A).
- No samples kept as a backup.
- No new sources, no new downloads, no public hosting. Display stays on Omar's Mac
  (internal demo); public display still waits for NDMA's written reply (email sent 23 Nov).

## Anti-goals
- An expired, cancelled or replaced warning shown as current.
- A satellite fire shown as a confirmed fire.
- A fire or warning outside Uttarakhand on the map.

## Approaches (Omar picked A)
- **A. Real data only (chosen).** Quiet season = few items; the script explains it and shows
  how past NDMA warnings are handled on /moderator. No new public feature.
- B. Add "recent warnings (expired)" to /demo. Fuller map, but shows the past to the public
  (against Omar's present+future rule) and costs about half a day.
- C. Keep a few labelled samples. Fuller map, but against the "no MOCK" decision.

## The design
1. Settings on the demo Mac only (`.env`, backed up first to `Local-Tools/backups/`):
   `SOURCES_USE_PERMITTED=nasa_firms,usgs_earthquakes,sachet` and `MOCK_MODE=false`
   (Claude's call: MOCK_MODE=false makes sure nothing sample-like can appear again, even if
   samples are reloaded by mistake). Then `demo remove-samples`, restart, `demo check`.
2. Live check with real data: the public feed/map, the alert page, Hindi/English labels,
   Behind the scenes for a fire and an NDMA item, /moderator tabs (where past SACHET items
   and fires land), `demo check` lines (sample data, sources shown).
3. Anything wrong is fixed test-first (TDD), then the whole branch gets a fresh review.
   Known item to check: a satellite fire that needs review (44 of them) must not leak.
4. Docs: DEMO_SCRIPT.md for real data (no load-samples; quiet-day wording; where to find
   real NDMA warnings), PROVIDERS.md + DECISIONS.md (NDMA email sent 23 Nov; demo Mac shows
   the three sources internally; Omar's present+future rule). DEMO.md if a command changes.

## Left to the builder
- Exact wording in DEMO_SCRIPT.md.
- Whether `demo check` needs a clearer line for "real data only".
- The size of each fix found in step 2 (stop and ask Omar if a fix grows past ~1 hour).

## Data seen on 23 Nov (for context)
SACHET: 16 stored warnings, all from 16 Nov, all expired. USGS: 0 items so far.
NASA FIRMS: 3-7 fires per day inside Uttarakhand, each shown for 24 h.
