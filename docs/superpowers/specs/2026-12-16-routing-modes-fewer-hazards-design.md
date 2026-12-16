# Journey planner: travel modes, fastest + fewest-known-hazards routes, cleaner map (16 Dec 2026)

Omar, 16 Dec 2026 (after a /demo screenshot with one thick blue line): "add different means of
transport and then 2 route give one a fast route and second the safest route keeping the alerts
in the mind / make it thiner with 2 point on the start and end / make it more beautiful / the mode
of transport will also help in deciding which way we will take / for now just keep walk, bike or
car".

## Decisions
- **Modes:** `car` (Valhalla costing `auto`), `bike` = motorbike / scooter (costing
  `motorcycle`), `walk` (costing `pedestrian`, mountain paths up to `walk.max_hiking_difficulty`).
  Request field `mode` (default `car`, so old callers get the same trip).
- **Two routes, the traveller decides:**
  - `fastest` – the engine's quickest route for the mode.
  - `fewer_hazards` – the route with the **fewest known hazards** (name "Fewest known hazards").
    Never called "safest": hard rule 5 / never say safe. Omar can rename it.
  - When no route with fewer known hazards exists (or it is the same road), ONE route is returned:
    kind `fastest`, `fewest_hazards: true`, name "Fastest and fewest known hazards".
- **How the fewer-hazards route is found (config `routing.yaml` `fewer_hazards`):**
  1. Candidates = the fastest route + the engine's alternatives.
  2. If a hazard the planner can avoid is on the fastest route, Valhalla is asked again with
     areas excluded, stepping down: all avoidable hazards -> road-blocking reports (confirmed +
     UNVERIFIED) -> confirmed road-blocking reports only. Avoidable = road-blocking report
     categories (`route_around`, as before), any other report (`avoid_other_reports_m`) and
     satellite fires (`avoid_source_kinds`). Official district warnings, earthquakes, news and
     international alerts are never "avoided" (they are not a spot on a road) but they count.
  3. Every candidate gets a hazard score: per hazard on it, weight by kind/source x severity
     factor, plus a big extra for a road-blocking report on the road; official district
     warnings count once for a route that enters that district (live check: by share, a 125 km
     detour that spent less of its length in Dehradun won).
  4. The lowest score wins (tie: faster). A candidate slower than `max_extra_time` x the fastest
     is not offered, unless the fastest road has a road-blocking report.
  - Still blocked by a CONFIRMED report: status `no_way_around` + message (as before). Still
    passing an UNVERIFIED road block: a warning (as before).
- **Time estimates per mode:** car and bike = engine time x hill/plains factors (own factors per
  mode); walk = distance / walking speed (hill and plains speeds), weighted by the hill share.
- **Fallback:** without Valhalla, car and bike use OSRM (car profile, hazards only listed, warning);
  walk has no fallback (HTTP 503 "walking routes need the route engine").
- **Treks:** the walking part (`walks`) stays for car and bike; in walk mode the whole route is
  already on foot.
- **Response additions:** `mode`; per route `fewest_hazards` (bool) and `hazards_count`.
  Removed kinds `suggested` / `other` (the frontend guide says so).
- **Demo page:** Car / Bike / Walk buttons (EN + HI); thin lines (5 px) on a dark casing, fastest
  blue, fewest-hazards teal, the other route faded; start "A" (green) and end "B" (red) markers;
  cards with a colour dot, time, km and a hazards chip; walking parts dotted white.

## Not in this step
Turn-by-turn directions, live traffic, bicycle (pedal) mode, public transport.
