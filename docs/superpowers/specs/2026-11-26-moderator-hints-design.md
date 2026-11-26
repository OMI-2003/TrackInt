# Moderator hint chips – short design

Date: 26 Nov 2026. Approved by Omar ("sure go for this"; sender history for all moderators,
counts only). Item 1 of 4 of the moderator improvements. LOCAL BRANCH ONLY (never pushed until
Omar says the code is MVP-ready).

## Why
Help the moderator judge a report faster by showing what else the backend already knows about
it. Hints only explain: they never verify, publish, reorder or hide anything (Omar's rule: a
source never verifies by itself; sorting by hints is item 2, "needs me now").

## Hints on a community report (task card, group card, detail screen, API)
| Code | Shown when (defaults in `config/alert_rules.yaml` → `moderator_hints`) |
|---|---|
| `official_warning` | a valid official warning (source type `official_agency`) covers the report's place (warning area or affected district) and its hazard is the same or related |
| `satellite_fire_nearby` | a feed item from a `satellite` source with category fire within 5 km and ±24 h, on a fire report |
| `earthquake_nearby` | a feed item with category earthquake (magnitude ≥ 3) within 100 km and ±6 h, on an earthquake or landslide report |
| `in_the_news` | a `publisher` feed item with the same/related hazard within 25 km and ±24 h |
| `several_people` | 2+ different senders: this report and its "possibly the same event" links |
| `sender_history` | the sender's last 30 days: confirmed and rejected counts (no identity), when they sent earlier reports |

Each hint: `{"code", "text", "text_hi", "count", "items": [{event_id, title, distance_km, at}]}`
so the moderator can open the matching item.

## How a new source / calamity / model plugs in (Omar: plan for growth)
Rules are a list in config, keyed by **source type** (from `config/sources.yaml`) and
**hazard** (from `config/taxonomy.yaml`), with `match: area | distance`, `radius_km`, `hours`,
`report_hazards`, `feed_hazards`, optional `min_magnitude`, and EN/HI texts. A new official
feed (e.g. traffic police, IMD) marked `official_agency` gets the official-warning hint with no
code change; a new calamity type (e.g. a rally) is a taxonomy entry plus, if wanted, a related-
hazards line or a new rule. `related_hazards` maps warning hazards to report hazards (e.g. heavy
rain → flood, landslide, cloudburst, road blockage).

## Approaches
1. **Computed when the moderator loads the queue** (picked): always current (a warning that
   arrives after the report still shows); no new tables; only for community-report tasks
   (a few), so the cost stays small.
2. Stored at report intake: faster reads, but stale when later feed items arrive.
3. Background job refreshing stored hints: fresh and fast, but more moving parts than the MVP
   needs.

## Decisions / calls
- Moderators see hints for ALL sources (not only `SOURCES_USE_PERMITTED`): moderator-only data.
- Sender history for every moderator (counts only, never the sender code) – Omar.
- Feed-item cards (fires, news) get no hints in this round (later: "N people reported near
  this fire").
- Every hint text in English and Hindi; the page builds chips with textContent only.

## Non-goals
No change to verification, publishing, queue order or the public feed.
