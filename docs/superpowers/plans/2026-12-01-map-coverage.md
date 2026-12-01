# Uttarakhand Map Highlight Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `/demo` shows the Uttarakhand border (and districts) the backend checks reports against.

**Architecture:** `geo/boundaries.py` gets `coverage_area(conn)`; `routes_public.py` serves it at `GET /v1/map/coverage`; `demo.html` draws it in its own Leaflet pane under the alerts.

**Tech Stack:** FastAPI, PostGIS (`ST_SimplifyPreserveTopology`, `ST_AsGeoJSON`), Leaflet 1.9.4, pytest + jsc.

**Spec:** `docs/superpowers/specs/2026-12-01-map-coverage-design.md`

## Global Constraints
- Only `COVERAGE_STATE_ISO` (`IN-UK`) and districts with that `state_name`.
- Attribution `"(c) OpenStreetMap contributors"`, licence `"ODbL-1.0"` in the answer.
- No HTML from data on the page; EN + HI for the tip.

## Review Focus
- No boundaries loaded → 200 with `state: null`, page draws nothing and still works — test in Task 1 and Task 2.
- A MultiPolygon state (islands) → every part becomes a hole in the mask — test in Task 2 (`maskRings`).
- Taps inside the highlighted area still set the report place (layers non-interactive or bubbling) — page test in Task 2.
- Neighbour-state districts (Meerut in fixtures) never listed — test in Task 1.
- Hindi names used when the page is in Hindi — page test in Task 2.

---

### Task 1: `GET /v1/map/coverage`
**Files:** `src/cheqworld/geo/boundaries.py` (`async def coverage_area(conn) -> dict`), `src/cheqworld/api/routes_public.py`. Test: `tests/test_map_coverage.py`.
- [ ] Tests (fixture `fa`, made-up squares): `test_coverage_has_the_state_and_only_its_districts` (state name "Uttarakhand", name_hi "उत्तराखण्ड", bbox [78, 29, 80, 31], geometry type Polygon/MultiPolygon; districts {"Dehradun", "Chamoli"}; Dehradun name_hi "देहरादून"; attribution/licence; border_margin_m 1000; notice en+hi); `test_coverage_without_boundaries` (plain `settings` → state None, districts []); `test_coverage_is_public` (no login → 200).
- [ ] Run → FAIL; implement; run → PASS; commit.

### Task 2: Demo map draws it
**Files:** `src/cheqworld/web/demo.html` (`maskRings(geometry) -> lat/lng rings`, `drawCoverage(c)`; pane `coverage` zIndex 350; UI texts `t-coverage` EN/HI). Tests: `tests/test_demo_page_js.py`, `tests/test_pages.py`.
- [ ] Tests: `test_mask_has_a_hole_for_every_part_of_the_state` (Polygon → 1 ring, MultiPolygon of 2 → 2 rings, coordinates flipped to [lat, lon]); `test_no_state_draws_nothing` (`maskRings(null)` → `[]`); page test: `/v1/map/coverage` fetched, `createPane("coverage")`, `interactive: false` on mask and border, tooltip built with `el(`, `"t-coverage":` twice.
- [ ] Run → FAIL; implement; run → PASS.
- [ ] Docs: FRONTEND_GUIDE, API.md, openapi export, DECISIONS. Full checks: ruff + full pytest (0 skipped). Commit.
