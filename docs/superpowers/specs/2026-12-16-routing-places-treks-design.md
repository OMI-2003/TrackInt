# Routing: every place, no duplicates, treks, trips from outside (16 Dec 2026)

Omar, 16 Dec 2026: "right now it's not covering every single place, why??" and "start with the
whole route part". Approved the same day: R1-R4, including the R4 download (Geofabrik northern +
central India, about 580 MB, free).

## R1 Famous places in place search
- Why missing: the gazetteer import took only `place=city/town/village/hamlet/suburb/locality` and
  health/police facilities. Temples, lakes, peaks, stations etc. were never loaded.
- What: the same import (`cheqworld import-geojson`) also reads landmark kinds, mapped from OSM
  tags by `config/places.yaml` -> `landmark_kinds` (first match wins): temple / gurudwara / mosque /
  church / monastery, railway_station, bus_station, airport, helipad, peak, pass, glacier, lake,
  waterfall, dam, cave, national_park, park, campsite, viewpoint, heritage, attraction, square.
  Generic names ("Glacier", "Helipad", "?") are skipped (`landmark_skip_names`).
- Stored in `places` with a new column `search_only` (migration 0015, default false). Landmarks
  are `search_only = true`: **reports are never placed on them** (a report saying "Shiv Mandir"
  would otherwise match about 100 temples). Report matching (`ingestion/location.py`) reads only
  `search_only = false` rows: unchanged behaviour.
- Source data: the OSM file already on disk (no extra download for R1).

## R2 Duplicates
- Root cause 1: `osmium export` writes every closed way twice: `w<id>` (outline) and `a<2*id>`
  (area). 102 hospitals/clinics are stored twice. Fix: the parser drops the outline when the area
  of the same way is in the file; the import deletes stored outline copies that have an area copy.
- Root cause 2: two OSM objects for the same thing (a node and a building). Fix in search: a result
  with the same name and kind as a better-ranked one within 1 km is not shown.

## R3 Treks (walking part)
- When the start or destination is more than 1 km from the end of the car route, the planner asks
  Valhalla for a walking path (costing `pedestrian`) between the road end and the point.
- Answer: `walks: [{part: start|end, distance_m, time_estimate {min_s, max_s}, geometry,
  road_point, road_place, hazards_on_walk, text}]`. Walking time from `config/routing.yaml` ->
  `walk.speed_kmh` [2, 3] (mountain paths climb; Valhalla's flat 5 km/h is too fast).
- The old warning "about X km from the nearest mapped road" stays when there is no walking path;
  when the path also stops short, a warning says how far it ends from the place.
- Hazards near the walking path are listed (never routed around on foot). Text in EN + HI, says
  paths can be closed by snow or landslides and to check locally.
- Checked live: Dehradun -> Kedarnath temple: car to Gaurikund, then 14.8 km on foot.

## R4 Trips from outside Uttarakhand
- New road map for OSRM and Valhalla: Geofabrik northern-zone + central-zone, merged and cut to
  the box 76.5-81.4 E, 28.0-31.9 N (Delhi, Gurugram, Chandigarh, Ambala, Shimla, Saharanpur,
  Meerut, Moradabad, Bareilly + all of Uttarakhand). Old files kept as a backup.
- Place search gets cities, towns, suburbs, stations, bus stations and airports in that box
  outside Uttarakhand, `search_only = true` (reports in Uttarakhand never match "Delhi").

## Not changed
Hazards, route-around rules, times by road, the 25 km "outside the map" refusal (now measured on
the bigger map), report place matching.
