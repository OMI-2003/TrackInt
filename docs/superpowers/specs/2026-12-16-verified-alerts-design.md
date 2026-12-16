# Verified and Non-verified alerts (Omar, 16 Dec 2026)

## Why
Omar: "all the alerts from API are already verified, let's move them directly to the map, making
moderator work easy; if 2 or more APIs give the same report make it confirmed; more can be seen on
the map and routing sees what's happening; moderator keeps control but only needs to check the
reports people post." Then: "name the two sections Verified alerts and Non-verified alerts; you
decide which alerts go where: official ones Verified, people and the dicey APIs Non-verified;
once a moderator confirms something it moves to Verified." Approved the table below the same day.

Found: the 6 IMD warnings and 2 fires on the map were already shown without a moderator, but each
also sat in "To check" (24 IMD items: the IMD 5.5 h time bug makes them look "from the future"),
labelled "not checked by a moderator". Closing a task also takes its pin off the map, so official
items must never get a task at all (not be closed).

## Rule (replaces hard rule 1 "nothing verified automatically")
| Verified (on the map at once, never waits for the moderator) | Non-verified (on the map as UNVERIFIED, waits for the moderator) |
|---|---|
| Official warnings: IMD district warnings, SACHET (NDMA) | Reports from people (text, photo, voice, video) |
| Earthquakes measured by USGS, EMSC | NASA FIRMS satellite fires |
| Anything a moderator confirms | GDELT news |
| A Non-verified FEED item backed by a 2nd independent feed source | GDACS international alerts |

- Two sources agree = another feed source (not the same source, never a person's report), a
  shared category, within 10 km, received within 24 h of each other. Config, not code.
- An official warning stays "a warning, not confirmation of damage" (rule 4 wording kept inside
  the Verified label). A satellite fire backed by a 2nd source is still "satellite detection".
- People's reports never become verified automatically; only the moderator confirms them. An
  undecided report still leaves the map after 6 h (unchanged).
- The moderator can Update or Take down any Verified item (Take down = off the map, audited).

## What changes
- `config/alert_rules.yaml` `verification`: `verified_sources`, `two_sources` (radius_km 10,
  window_hours 24), EN + HI labels. New feeds plug in by config.
- Pipeline: items from verified sources get no review task (reasons still recorded).
- Public items (`/v1/alerts`, alert page, journey hazards) gain `verification`: `verified` |
  `unverified` and `verified_by`: `official_source` | `two_sources` | `moderator` | null, plus
  `corroborated_by` (source names). Labels say VERIFIED / UNVERIFIED first.
- Moderator page tabs: **Non-verified alerts** (people's reports and UNVERIFIED groups, held /
  flagged ones, Non-verified API items: Confirm / Update / Take down) | **Verified alerts**
  (official, earthquakes, 2-source items: Update / Take down; moderator-confirmed alerts: Add
  update / Change category / Mark as over / Take down) | **Closed**. "On the map" merges into the
  two (each card says whether it is on the map). Old pending tasks of verified sources leave the
  list (hidden, not closed, so the pins stay).
- `/v1/review/suggestions` items gain `verified`, `verified_by`, `corroborated_by`.
- Journey planner: verified feed items weigh more (`fewer_hazards.verified_factor`).
- Docs: CLAUDE.md hard rule 1, DECISIONS.md, FRONTEND_GUIDE, API.md, openapi.

## Approaches considered
1. **Verification computed when the map is built (chosen):** source list + a 2-source check at
   read time. No migration; a config change applies on restart; a 2nd source arriving later
   upgrades the pin at once.
2. Store a `verified` column on events at ingestion: needs a migration and a re-check job when a
   2nd source arrives later. More moving parts.
3. Turn verified feed items into moderator-style incidents automatically: mixes "a moderator
   checked this" with "a source said this", and makes Take down / end times more complex.

## Not in this step
The IMD 5.5 h time fix (fix list item 5; no longer floods the list), hiding non-disaster news,
Hindi wording review by Omar.
