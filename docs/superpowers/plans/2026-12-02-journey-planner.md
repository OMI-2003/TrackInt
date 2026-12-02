# Journey Planner Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Free, offline, Google-Maps-style journey planning in Uttarakhand that suggests the best way around known hazards (Valhalla) and always also shows the direct road, with place search and a "Plan a journey" panel on /demo.

**Architecture:** New module `src/cheqworld/journeys/` (config, place search, Valhalla client, hazard areas, journey service). New public endpoints `GET /v1/places/search` and `POST /v1/journeys` in `api/routes_public.py`. Valhalla runs as a second Docker routing service next to OSRM, switched by `VALHALLA_URL` (empty = off → OSRM fallback, warn-only). `/v1/routes` and every existing behaviour stay unchanged.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy Core + PostGIS, httpx, Valhalla (Docker), Leaflet + plain JS on /demo, pytest (anyio, httpx.MockTransport, jsc for page JS).

**Spec:** `docs/superpowers/specs/2026-12-02-journey-planner-design.md`

## Global Constraints
- Nothing already built may change behaviour: `/v1/routes`, moderator flow, feeds, rewards, demo; the 1257 existing tests stay green.
- Never call a route "safe"/"clear"; every response carries the notice (no alert ≠ safe, times are estimates, 112) in EN + HI.
- Report-based hazards: built and described only from the PUBLIC rounded point (~1 km, `coarse_point`) + rounding margin 1,000 m; named by public title + district or nearest town/city (never hamlet/village). Feed items: system titles only, never their own words.
- Hazard sources = what the public map shows: confirmed incidents, displayed UNVERIFIED groups, permitted API suggestions. Past (POST) events never.
- Route-around categories (default, `config/routing.yaml`): road_blockage, landslide, flood, cloudburst, dam_break, snow_avalanche; radius 500 m each. Everything else, and ALL official warnings / satellite / quakes / news = warn only.
- Step-down ladder: (a) avoid confirmed + UNVERIFIED route-around areas → (b) confirmed only → (c) `no_way_around`. Areas containing the start or end are never excluded (warning instead).
- Fastest route always returned; if it is the same road as the suggested one, return one route `kind: "suggested"`.
- Time estimate = engine seconds × factor range: hill districts 1.3–1.8, plains (Haridwar, Udham Singh Nagar) 1.0–1.2, weighted by route length share (config).
- `VALHALLA_URL` empty by default; trip searches are never stored or logged with coordinates.
- Rs 0; Valhalla image pinned by version + digest; **ask Omar before the Valhalla download (Task 7)**.
- API changes → FRONTEND_GUIDE.md, API.md, openapi.json (`uv run cheqworld export-openapi`), DECISIONS.md. Plain English; EN + HI public texts.
- Commands: `export UV_PROJECT_ENVIRONMENT=../Local-Tools/venv`; tests `CHEQWORLD_REQUIRE_DB=1 uv run pytest ... -q`.

## Review Focus
- A hazard whose avoid area contains BOTH start and end (short trip inside one area): no exclusion, warning for both, route still planned — test in Task 5.
- Many hazards → Valhalla's exclude-polygon perimeter limit: request must stay under the configured limit (merge/skip farthest, warn) — test in Task 4.
- A point outside Uttarakhand / >25 km from a road / in the sea: 422 like `/v1/routes` — test in Task 5.
- Hindi query and diacritics ("जोशीमठ", "Joshīmath", "josimath") all find Joshimath; a 1-letter or 61-letter query is refused (422) — tests in Task 2.
- Valhalla returns 200 with an empty / malformed body, or times out: treated as unavailable → OSRM fallback with a warning, never a 500 — test in Task 3/5.

---

### Task 1: Routing rules in config
**Files:** Create `config/routing.yaml`; Modify `src/cheqworld/config_files.py` (add `RoutingRules`, `load_routing_rules`, `@lru_cache` like `load_alert_rules`); Test `tests/test_journey_rules.py`.
**Interfaces — Produces:** `load_routing_rules(config_dir: Path) -> RoutingRules` with fields `route_around: dict[str, int]` (category → radius m), `rounding_margin_m: int = 1000`, `plains_districts: list[str]`, `time_factor_hill: tuple[float, float]`, `time_factor_plains: tuple[float, float]`, `max_exclude_perimeter_m: int`, `texts: dict[str, dict[str, str]]` (EN/HI for notice, why, no_way_around, start_inside, end_inside, fallback, labels).
- [ ] Test: defaults load; every `route_around` key exists in `taxonomy.yaml` (fails on a typo); every text key has `en` and `hi`; notice contains "112" and not the words "safe route"; factors min ≤ max.
- [ ] Run → FAIL. Implement. Run → PASS. Commit `Journeys: routing rules in config/routing.yaml`.

### Task 2: Place search `GET /v1/places/search`
**Files:** Create `src/cheqworld/journeys/places.py`; Modify `api/routes_public.py`; Test `tests/test_place_search.py`.
**Interfaces — Produces:** `async def search_places(conn, q: str, *, limit: int = 8, mock_mode: bool) -> list[dict]` → items `{id, name, name_hi, kind, district, point: {lat, lon}, source}`; endpoint `GET /v1/places/search?q=&limit=` (q 2–60 chars, limit 1–20) → `{query, results, attribution}`.
- [ ] Tests (seed places + facilities in the test DB): "joshimath", "Jyotirmath", "जोशीमठ", "Joshīmath" → Joshimath first with `name_hi == "जोशीमठ"`; typo "josimath" finds it; exact > prefix > fuzzy; same name → city before hamlet; facility "AIIMS" found with kind `hospital`; mock places hidden when `mock_mode=False`; q of 1 or 61 chars → 422; `/v1/geo/resolve` response unchanged (existing tests).
- [ ] Run → FAIL. Implement: fold diacritics (`unicodedata` NFKD, drop combining marks) on the query and on names in Python; fetch candidates from the DB by `names_lower` prefix of the query's first 3 letters (Latin) or full prefix (Devanagari), plus `fuzzystrmatch.levenshtein` ≤ 1 (≤ 2 when q has ≥ 7 letters) for typos; rank in Python. `name_hi` = first Devanagari entry of `alt_names`.
- [ ] Run → PASS. Commit `Journeys: place search by name (EN/HI, typos, facilities)`.

### Task 3: Valhalla client
**Files:** Create `src/cheqworld/journeys/valhalla.py`; Modify `config.py` (`valhalla_url: str = ""`), `.env.example`; Test `tests/test_valhalla_client.py` (httpx.MockTransport, no network).
**Interfaces — Produces:** `async def valhalla_routes(settings, origin: tuple[float, float], dest: tuple[float, float], *, exclude: list[list[list[float]]] = (), alternates: int = 2) -> list[dict]` → each `{distance_m, duration_s, coords: [[lon, lat], ...]}`; raises `RoutingUnavailable` (not configured / connect error / 5xx / timeout / malformed body) or `NoRouteFound` (Valhalla 400 with error_code 442 or 171). Decodes Valhalla polyline6 shapes; reads `trip` + `alternates`.
- [ ] Tests: request JSON has `costing: "auto"`, `locations` lat/lon, `alternates`, `exclude_polygons` as `[[lon, lat], ...]` rings; polyline6 decode of a known sample; 442 → NoRouteFound; 500 / ConnectError / `{}` → RoutingUnavailable; empty `VALHALLA_URL` → RoutingUnavailable.
- [ ] Run → FAIL. Implement (reuse `RoutingUnavailable`, `NoRouteFound` from `geo/routing.py`). Run → PASS. Commit `Journeys: Valhalla client (exclude areas, alternates)`.

### Task 4: Known hazards → warn list and avoid areas
**Files:** Create `src/cheqworld/journeys/hazards.py`; Test `tests/test_journey_hazards.py`.
**Interfaces — Consumes:** Task 1 rules. **Produces:** `@dataclass Hazard(id, category, label, title, district, lat, lon, confirmed: bool, route_around: bool, radius_m: int, area: list[list[float]] | None)`; `async def known_hazards(conn, settings, rules: AlertRules, routing: RoutingRules) -> list[Hazard]` (confirmed incidents via `active_published_incidents` + `coarse_point`; displayed UNVERIFIED groups via `fast_alerts.display.active_alerts` with public points; permitted API suggestions via `displayable_feed_filter` + `suggestion_item`); `def circle_polygon(lat, lon, radius_m, sides=12) -> list[list[float]]`; `def exclusion_set(hazards, *, include_unverified: bool, origin, dest, max_perimeter_m) -> tuple[list[ring], list[Hazard] skipped_for_endpoints, list[Hazard] skipped_for_limit]`.
- [ ] Tests: a confirmed landslide → `route_around` with radius 500 + 1000 margin, area around the ROUNDED point (not the exact one); a fire / SACHET warning / quake / news → warn only, `area None`; UNVERIFIED road_blockage → route_around, `confirmed False`; POST-timing event not returned; `include_unverified=False` drops UNVERIFIED areas; area containing origin or dest is skipped and reported; perimeter over the limit → farthest-from-route-line areas dropped first and reported; titles never contain a feed item's own text.
- [ ] Run → FAIL. Implement. Run → PASS. Commit `Journeys: known hazards as warn list and avoid areas`.

### Task 5: Journey service + `POST /v1/journeys`
**Files:** Create `src/cheqworld/journeys/service.py`; Modify `api/routes_public.py`; Test `tests/test_journeys_api.py` (fake `valhalla_routes` / `osrm_routes` via monkeypatch, like `tests/test_routing.py`).
**Interfaces — Consumes:** Tasks 1–4, `hazards_near_route`-style distance via `point_to_polyline_m`, `waypoint_warnings`, `source_statuses`. **Produces:** `async def plan_journey(conn, settings, rules, routing, origin, dest, lang) -> dict`; endpoint body `{origin: {lat, lon} | {place_id}, destination: same, lang: "en"|"hi" = "en"}` → `{notice, status: "ok"|"no_way_around", engine, warnings, sources, district_warnings, routes: [{kind, distance_m, time_estimate: {min_s, max_s}, geometry, hazards_avoided, hazards_on_route, why}]}`.
- [ ] Tests: no hazards → one route `kind "suggested"`, empty lists; confirmed landslide on the direct road and Valhalla finds a detour → `suggested` (avoided lists it, why says "about N min longer") + `fastest` (on_route lists it CONFIRMED); same geometry → one route; step (a) no route, (b) route → suggested avoids only confirmed, UNVERIFIED in `hazards_on_route` + warning; (a)(b) no route → `status "no_way_around"` with EN/HI message naming the hazard by public title/district, `fastest` still returned; start inside an area → warning `start_inside`, area not excluded; `VALHALLA_URL` empty → engine `osrm`, warn-only, fallback warning; Valhalla unavailable mid-request → same fallback; both engines down → 503; no road route → 422; place_id resolves to that place's point, unknown place_id → 422; time range uses hill/plains share (route fully in Haridwar → 1.0–1.2); `lang "hi"` returns Hindi texts; response never contains "safe route"; `/v1/routes` tests unchanged.
- [ ] Run → FAIL. Implement (route-district share via `admin_boundaries` intersection length). Run → PASS. Commit `Journeys: POST /v1/journeys (suggested + fastest, step-down, OSRM fallback)`.

### Task 6: "Plan a journey" panel on /demo
**Files:** Modify `src/cheqworld/web/demo.html`; Test `tests/test_demo_page_js.py` (jsc), `tests/test_pages.py` (safety: no innerHTML from data).
**Interfaces — Consumes:** Task 2 + 5 endpoints. **Produces (page functions, testable in jsc):** `journeySummary(route, lang) -> {title, time, distance}` (time as "2 h 10 min – 2 h 50 min"), `hazardLine(h, lang) -> string`, `routeStyle(kind) -> {weight, dashArray, color}`.
- [ ] Tests: `journeySummary` formats min–max hours/minutes and km in EN and HI; `hazardLine` shows label (CONFIRMED / UNVERIFIED / official warning / satellite / news) and never the word "safe"; `routeStyle("suggested")` thicker than fastest, fastest dashed; page safety test still passes (text via textContent only); existing demo tests pass.
- [ ] Run → FAIL. Implement the card (From/To with debounced suggestions ≥ 2 letters, tap-the-map pick, swap, Plan; draw routes; shade avoided areas; list hazards and district warnings; no-way-around box; notice; EN/HI via the existing language switch; clicking a route only highlights it). Run → PASS. Commit `Demo: Plan a journey panel`.

### Task 7: Valhalla service in Docker + demo start/check/stop + docs
**Files:** Modify `docker-compose.yml` (service `valhalla`, profile `routing`, `127.0.0.1:8002:8002`, volume `../Local-Tools/valhalla`, image pinned by version + digest), `src/cheqworld/demo.py` (start/check/stop like OSRM; skipped with a clear line if `VALHALLA_URL` empty or data missing), `docs/PROVIDERS.md` (how to build the Valhalla road data from `Local-Tools/map-data/uttarakhand.osm.pbf`, raise `service_limits.max_exclude_polygons_length` to `max_exclude_perimeter_m`), `docs/FRONTEND_GUIDE.md` (3.7b place search, 3.7c journeys), `docs/API.md`, `docs/openapi.json`, `docs/DECISIONS.md` (routing back in scope 2 Dec; Omar's principle; ladder; warn-only list), `.env.example`; Test `tests/test_demo.py`.
- [ ] Tests: demo check prints a Valhalla line: "switched off (VALHALLA_URL)" when empty; "data missing" when the folder is empty; FAIL line when configured but not answering; compose file has the valhalla service in profile `routing` bound to 127.0.0.1.
- [ ] Run → FAIL. Implement. Run → PASS.
- [ ] **STOP: ask Omar before pulling the Valhalla image (~1 GB).** After his OK: pull, pin digest, build Uttarakhand road data, measure disk/RAM, set `VALHALLA_URL` in Omar's `.env` (backup the .env first).
- [ ] Export openapi. Commit `Journeys: Valhalla service, demo start/check, docs`.

### Task 8: Full checks and live check
- [ ] `uv run ruff check .`; `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q` → 0 failed, 0 skipped.
- [ ] Fresh reviewer on `main..HEAD`; fix Critical/Important test-first.
- [ ] Demo restart; live: search "Joshimath"/"जोशीमठ"; plan Dehradun → Joshimath with and without a test hazard (moderator-confirmed sample on a road, removed afterwards); OSRM fallback by stopping Valhalla; Wi-Fi page 200. Push branch only; progress page; notes; report to Omar.
