# Uttarakhand highlighted on the map (1 Dec 2026) — short design

Approved by Omar on 1 Dec 2026 ("make the Uttarakhand region easier to understand; do what you
planned").

## Why
Testing on `/demo`, Omar cannot see where Uttarakhand ends, so he does not know where a test
report will be accepted. The backend already holds the state border and 13 districts
(OpenStreetMap, `admin_boundaries`) and decides with them: inside = shown, within 1 km of the
border = a moderator decides, outside = not shown.

## Approaches
- **A. Public API with the backend's own border + the demo map draws it (picked).** The map
  shows exactly the line the backend checks; the frontend team can reuse the API.
- B. A static GeoJSON file in the page. Rejected: a second copy of the border that can drift
  from the database.
- C. Only zoom the map to Uttarakhand. Rejected: does not show the border.

## Design
- `GET /v1/map/coverage` (public): `{state: {name, name_hi, bbox: [w, s, e, n], geometry} | null,
  districts: [{name, name_hi, geometry}], border_margin_m: 1000, notice: {en, hi},
  attribution: "(c) OpenStreetMap contributors", licence: "ODbL-1.0"}`. Geometry is GeoJSON,
  simplified in PostGIS (state 0.005°, districts 0.003°, 4 decimals; ~10 KB state). Only the
  covered state (`IN-UK`) and its districts. No boundaries loaded → `state: null, districts: []`.
- `/demo` map: opens fitted to the state; everything outside slightly greyed (a mask with the
  state as a hole); the state border as a strong line with a light fill; districts as thin
  dashed lines with their name (EN/HI) on hover. All in a pane under the alert dots, so taps
  and dots work as before. Tip under the map in EN + HI: inside = shown, near the border (~1 km)
  = a moderator decides, outside = not shown.
- No HTML from data: tooltips are DOM elements (`el()`), as everywhere on the page.
- Docs: FRONTEND_GUIDE, API.md, openapi.json, DECISIONS.

## Builder's calls
Colours, line widths, exact tip wording.
