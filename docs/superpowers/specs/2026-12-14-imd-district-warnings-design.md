# IMD district warnings (14 Dec 2026)

**Why.** Omar, 14 Dec: "very few alerts on the map". SACHET (NDMA's official CAP feed, normally the
biggest source) has answered HTTP 500 for 11 days. IMD publishes the same kind of official warning
per district. Omar: "do what you feel is the best possible" -> this source first.

**Source.** IMD's public map server behind mausam.imd.gov.in:
`https://reactjs.imd.gov.in/geoserver/imd/wms`, layer `imd:Warnings_StateDistrict_Merged`,
WMS `GetFeatureInfo` at one point inside each of the 13 districts, JSON, no key. Probed once
14 Dec 2026: HTTP 200 in 0.5 s; Dehradun `Day1_Color 3`, `Day_1 "12,14,15"`.
Not a documented public API (the official `api.imd.gov.in` needs IP whitelisting), terms not
confirmed -> licence **gated** (runs only when listed in `SOURCES_TERMS_ACCEPTED`), every answer
checked, an unknown shape is an error, never a guess. Idea from TraQint's adapter; our code.

**Meaning of the fields** (IMD API reference, api.imd.gov.in/public/api_reference.html, section 6):
- `Day_1`..`Day_5`: warning codes, comma separated: 1 No Warning, 2 Heavy Rain, 3 Heavy Snow,
  4 Thunderstorm & Lightning, Squall etc, 5 Hailstorm, 6 Dust Storm, 7 Dust Raising Winds,
  8 Strong Surface Winds, 9 Heat Wave, 10 Hot Day, 11 Warm Night, 12 Cold Wave, 13 Cold Day,
  14 Ground Frost, 15 Fog, 16 Very Heavy Rain, 17 Extremely Heavy Rain.
- `Day1_Color`..`Day5_Color`: 1 Red, 2 Orange, 3 Yellow, 4 Green (no warning).
- `Date` = day 1 (IST), `updated_at` = issue time (UTC). `DayN_text` is empty (not used).
All of it lives in `config/imd.yaml` (codes EN + HI, colours, districts with an inner point from
our own OSM boundaries), so a change at IMD is a config change.

**One item per district and issue.** Our own text from the codes, e.g.
"IMD district warning for Dehradun (Yellow): 14 Dec: Cold Wave, Ground Frost, Fog; 15 Dec: ...".
Only days coloured Yellow / Orange / Red. Severity = the worst colour, on SACHET's CAP scale
(Yellow Moderate, Orange Severe, Red Extreme). Onset = start of the first warned day, expiry =
end of the last warned day (IST). Point = the district's inner point, area = the district shape
from IMD's answer.

**Newest issue only.** The items use the existing CAP chain code (`ingestion/cap.py`) with one
small addition: a fixed chain per district (`chain_key "imd:<district>"`). The newest issue is
current, older ones are superseded, so the map never shows yesterday's Dehradun warning next to
today's. When IMD lifts every warning of a district, an "all clear" item (already expired) becomes
the newest, so the old warning leaves the map at once. Same issue again = same external id =
nothing new stored.

**Shown as.** An API suggestion of kind `official_warning` ("A warning, not confirmation of
damage"), only when the source is in `SOURCES_USE_PERMITTED`; never verified (rule 1); only
current and future days (rule 2).

**Polling.** Every 60 min, 13 small requests with a 0.3 s pause; IMD may be slow, so the read
wait is 60 s. If no district answers -> recorded failure (retried next interval); a district
missing from an answer counts as a failure of that district, never as "no warning".

**Not now.** IMD district nowcasts (3 h), station warnings, near-border events (would change the
"only Uttarakhand" rule; needs Omar's explicit word).
