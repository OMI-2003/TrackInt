# Journey planner: free, disaster-aware routing (design, 2 Dec 2026)

Approved by Omar on 2 Dec 2026: "approved and go ahead" (approach B, Valhalla), after asking that
nothing already built breaks. He asked for questions midway when in doubt.

## Intent (Omar's words, summarised)
"Use Google Maps features in this project MVP", but Google's API costs too much, so build it
from free parts: **plan a journey like Google Maps**, and **take disasters into account** so
people plan better. "This is where the reports and API will come." It must work **in the demo**.

## What exists today (main = b254af3)
- `POST /v1/routes` (geo/routing.py): start/end as lat/lon -> OSRM (Docker `cheqworld-osrm`,
  port 5001, built from `Local-Tools/map-data/uttarakhand.osm.pbf`) -> up to 3 routes, each with
  `known_hazards_near_route` within `ROUTE_HAZARD_BUFFER_M` (2 km): moderator-confirmed incidents
  (public point rounded ~1 km) and permitted API suggestions. Never says "safe". 422 no route /
  >25 km from a road; 503 when OSRM is off. FRONTEND_GUIDE 3.7.
- No place search; /demo has no route screen; OSRM cannot avoid areas; UNVERIFIED groups are
  not considered; durations are too short in the hills (notice only).
- Data ready: `places` (14,527 hamlets/villages/towns/cities, `names_lower` incl. Hindi and
  other names, district, GiST + GIN indexes), `facilities` (3,109 hospitals, police, fire...).
  Postgres extensions: postgis, fuzzystrmatch (no pg_trgm).

## Goals
1. **Place search by name** (offline): English, Hindi and common spellings
   ("joshimath", "Jyotirmath", "जोशीमठ"), typo-tolerant, villages/towns and facilities
   ("AIIMS Rishikesh"), Uttarakhand only.
2. **Journey API** that plans a trip around known disasters: routes from **Valhalla**, with
   hazard areas excluded according to config; says plainly when there is **no way around**.
3. **"Plan a journey" panel on /demo** (EN + HI): from / to with suggestions or a tap on the
   map, swap, plan; routes on the map (recommended one highlighted), distance, a realistic
   time range, hazards along the way with their labels, why this route, and the notice.
4. **Hill-aware travel time**: engine time x a config factor, shown as a range, never exact.

## Non-goals (now)
Live turn-by-turn navigation, traffic, public transport, walking / two-wheeler modes, offline
maps on phones, routes outside the Uttarakhand map file, any Google or paid API.
(Turn-by-turn text and other modes are a later part; Valhalla can give them.)

## Anti-goals (a failure even if it works)
- Calling any route "safe" or "clear"; hiding a hazard because the route avoids it (avoided
  hazards are still listed: "avoided: landslide at X").
- Revealing a reporter's exact location: hazard areas from reports are built around the
  **public rounded point** (~1 km) with the rounding margin added; feed items' own words are
  never shown (system titles only).
- Breaking anything built: `/v1/routes`, the moderator flow, feeds, rewards, demo must behave
  exactly as before; 1257 existing tests stay green.

## Constraints
- Rs 0, offline, runs on Omar's Mac (Docker, 7.7 GB RAM, 257 GB disk; measured 2 Dec: Docker
  uses 1.8 GB disk, ~0.9 GB RAM).
- Valhalla image pinned by version + digest (like OSRM), Docker profile `routing`, port bound
  to 127.0.0.1, road data built from the same `uttarakhand.osm.pbf` into
  `Local-Tools/valhalla/` (outside Git). **The download needs Omar's OK at that step.**
- Switch `VALHALLA_URL` (empty = off, default). Off or unreachable -> the journey API falls back
  to OSRM (warn-only, says so in `warnings`). `cheqworld demo start/check/stop` handle the
  Valhalla container like OSRM (skipped with a clear line if its data is missing).
- Every rule in config (new `config/routing.yaml`): which hazard categories are avoided or only
  warned about, avoid radius per category, which statuses can trigger avoiding, time factors.
  A new calamity type or source = a config line.
- Public texts in English and Hindi; plain English. API changes -> FRONTEND_GUIDE, API.md,
  openapi.json, DECISIONS.md (incl. that routing is back in scope: 25 Nov it was "dropped for
  now"; Omar re-added it 2 Dec).
- One branch `feature/journey-planner` from main; merge only on Omar's word.

## Approaches (decided)
- **A. Keep OSRM only**, rank its alternatives by hazards and force detours through via-points.
  No download, but OSRM cannot exclude areas, so detours are hit-and-miss in valleys.
- **B. Valhalla (chosen)**: free open-source engine in Docker; each request can pass
  `exclude_polygons`, so it finds the real way around or reports none exists; also gives
  maneuvers and other modes later. Cost: ~1 GB image, one-time road build, a second engine.
- C. GraphHopper (`block_area`): similar capability, Java, heavier; no advantage over B.
- OSRM stays as fallback and `/v1/routes` stays unchanged.

## Design
### 1. Place search - `GET /v1/places/search?q=...&limit=8`
- Public, no login, rate-limited like other public reads. q: 2-60 chars.
- Matches `places.names_lower` and facility names: exact > prefix > word prefix > small typo
  (fuzzystrmatch `levenshtein` on short names); diacritics folded ("Joshīmath" = "joshimath");
  Hindi as typed. Bigger places rank first on ties (city > town > village > hamlet).
- Result: `name` (EN), `name_hi` (if known), `kind`, `district`, `point` (a place's own point is
  public data, not rounded), `source: "OpenStreetMap"`. Attribution in the response.
- Mock places never returned unless MOCK_MODE.

### 2. Journey API - `POST /v1/journeys`
**Principle (Omar, 2 Dec 2026): "my work should be to suggest the best possible way around; now
it's their wish to continue with their wish."** The traveller always gets a choice, never an
order: a suggested route around known hazards AND the direct (fastest) route with every hazard
on it listed. Nothing is treated as true: an avoided UNVERIFIED report is only a suggestion and
the direct road stays visible.

Request: `{origin: {lat, lon} | {place_id}, destination: {...}, lang: "en"|"hi"}`.
1. Collect **known hazards** (same sources as the public map): confirmed incidents, UNVERIFIED
   groups shown on the map, permitted API suggestions (SACHET warnings, FIRMS fires, USGS quakes,
   GDELT news with one clear place). Past events never.
2. `config/routing.yaml` sorts each hazard by category into:
   - **route-around** (can block a road): road_blockage, landslide, flood, cloudburst, bridge /
     infrastructure damage (exact category list from taxonomy.yaml in the config), avoid radius
     per category (default ~500 m) + the rounding margin for report points;
   - **warn only**: everything else (fire, earthquake, heavy rain, ...), and ALL official
     district-wide warnings, satellite fires, quakes and news (a district cannot be avoided).
3. **Suggested route, step-down ladder** (Valhalla `auto`, up to 2 alternates):
   a. exclude route-around areas from confirmed AND UNVERIFIED reports;
   b. if no route: exclude only the confirmed ones (UNVERIFIED ones are warned about);
   c. if still none: no suggested route; `status: "no_way_around"`, message (EN/HI) "No known
      way around. Road reported blocked near X (CONFIRMED). Wait, turn back or check official
      advice."
   An area containing the start or end is never excluded (see calls below).
4. **Fastest route**: Valhalla without exclusions; always returned with every hazard on it.
   If it is the same road as the suggested route, only one route is returned (`kind:
   "suggested"`, nothing to avoid). Optional third route = another alternate if one exists.
5. Each route: `kind` ("suggested" | "fastest" | "other"), distance, `time_estimate {min_s,
   max_s}` (engine time x config factors, e.g. 1.3-1.8 in hill districts, 1.0-1.2 plains),
   `hazards_avoided` and `hazards_on_route` (each with label CONFIRMED / UNVERIFIED / official
   warning / satellite / news, distance from start, public title, district), `why` (EN/HI, e.g.
   "Goes around the landslide near Joshimath (CONFIRMED); about 50 min longer"), and
   `district_warnings` (official warnings for districts the route crosses).
6. Response always carries the notice (no alert does not mean safe; times are estimates; 112),
   source freshness and `engine: "valhalla" | "osrm"`. OSRM fallback = no avoiding: routes with
   hazards listed, `warnings` says route-around is unavailable.
Errors: 422 (no road route at all / point >25 km from any road / outside the map), 503 (no engine).

### 3. /demo "Plan a journey" panel
A new card on /demo (existing report / alert cards unchanged): From and To boxes with live
suggestions (debounced, min 2 letters) or "tap the map", swap, Plan. Map draws up to 3 routes
(suggested thick, fastest dashed, other thin and grey), hazard pins along the way coloured by label
(CONFIRMED / UNVERIFIED / official warning / satellite / news), avoided areas shaded. Below:
each route's name (Suggested - around known hazards / Fastest - direct), distance, time
range, avoided and passed hazards with labels, district warnings, why text, and the "no way
around" box when needed. Choosing a route only highlights it (the traveller decides). EN/HI with the page's language switch. Plain JS, no HTML
from data (page safety tests).

### 4. Hill time
`config/routing.yaml` time factors by district group (hill / plains) or road class; documented
as an estimate. Later: tune from real trips.

## Calls made after the builder check (Claude's calls)
- **Start or end inside an avoid area** (e.g. starting in Joshimath while a landslide is listed
  there): that one area is not excluded (the trip cannot avoid where it starts or ends); the
  route is planned around the others and the response warns in EN/HI: "Your start (or
  destination) is inside an area with a reported hazard: landslide. Check official advice
  before you set off." Status stays `ok` with the warning; no separate status.
- **How hazards are named** in `why`, "no way around" and hazard lists: report-based hazards
  only by their existing public title (system-made, already privacy-safe) and district, or the
  nearest **town or city** (never a hamlet or village, which could point closer than the
  ~1 km public rounding). Feed items keep their system titles as on the map.
- `name_hi` for places comes from the Devanagari entry in `alt_names` (no new column).
- Trip searches are not stored (no table, no log of origins/destinations).

## Decided with Omar (2 Dec 2026)
- Suggest the best way around; the traveller decides (both routes shown).
- Route-around uses confirmed AND UNVERIFIED reports of road-blocking categories, with the
  step-down ladder above; official warnings, fires, quakes, news are warn-only.

## Left to the builder
Exact Valhalla image/tag (pin by digest), its tile-build command and config, the circle ->
polygon approximation, search ranking details, map styling, and task order (suggested:
place search -> Valhalla container + demo start/check -> journey API -> /demo panel -> docs).
