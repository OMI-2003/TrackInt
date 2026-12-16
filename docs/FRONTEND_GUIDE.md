# CheqWorld backend – guide for the frontend team

How to build the public app on top of the CheqWorld backend (Uttarakhand Safety Intelligence,
MVP). Examples are real responses captured from the backend (16-20 Nov 2026; long fields
shortened with `…`).

**State on 26 Nov 2026:** everything in sections 3-5 works today. The moderator page is built
(`<base>/moderator`); section 4 stays here as the API reference. Section 7 lists what is coming
next and what is not in the MVP.

**Start here (public app, in this order):** 3.3 alerts feed (map + list) → 3.3b alert page →
3.1 send a report → 3.4 district risk → 3.5 nearby help → 3.7 route → 4.4 push sign-up.

The full machine-readable reference is [`openapi.json`](openapi.json) (OpenAPI 3.1, import it
into Postman, Insomnia or a client generator). While the backend runs, the same reference is
browsable at `<base>/docs`: log in with `POST /v1/auth/login`, then click **Authorize** and
paste the `token` under "Login token" to try the moderator endpoints. The spec declares the
token as an HTTP bearer security scheme (`Login token`); requests are unchanged
(`Authorization: Bearer <token>`).

---

## 1. Basics

| | |
|---|---|
| Base address | Given to you by the backend owner, e.g. `http://192.168.1.20:8000` during the MVP (the backend runs on the owner's Mac). All routes below start with `/v1` |
| Format | JSON in and out, except report submission (`multipart/form-data`) and evidence downloads (the original file) |
| Coordinates | **GeoJSON order: `[longitude, latitude]`** in every `location` / `geometry`. Request parameters are named (`lat`, `lon`), so there is no ambiguity there |
| Times | ISO 8601 in **UTC** (`2026-11-16T10:36:41Z` or `+00:00`). Show them in the user's local time (IST) |
| Ids | 32-character hex strings |
| Languages | Report text can be English, Hindi (Devanagari) or Hinglish; it is stored and shown exactly as sent. There is **no machine translation** in the MVP |
| Browser apps | The backend only answers browsers from addresses listed in its `CORS_ORIGINS` setting. Send your app's address(es) to the backend owner. Mobile apps are not affected |
| Errors | Always `{"detail": "<message for a human>"}` plus the HTTP status (section 6) |

---

## 2. Rules the app must follow

These come from the project's approved alert rules. They are not optional.

1. **Show every alert's `label` exactly as sent**, next to its title (since 16 Dec 2026 feed
   labels start "VERIFIED - ..." or "UNVERIFIED - ..."; show `verification` as a badge too). It
   says what the item is:
   *"Preliminary - reported and under moderator review. Not yet verified."*, *"Verified by
   CheqWorld moderators."*, *"Official warning issued by … This is a warning, not confirmation of
   on-ground damage."*, *"Satellite detection by … - not ground-confirmed."*
2. **Always show the `notice`** that comes with alerts, facilities and routes (it includes
   "Absence of an alert does NOT mean an area or route is safe" and "In an emergency call 112").
3. **Show source and freshness.** Alerts come with a `sources` list; show which sources are
   `stale` or `unavailable`. A stale source is never "all clear".
4. **Never call a route "safe".** Show `known_hazards_near_route` and the route `notice`.
5. **Never claim facility availability or capacity.** They are `"unknown"` unless verified.
   Facility names and types come from OpenStreetMap and are unverified (for example, a dental
   clinic tagged as "hospital").
6. **`is_mock: true` means test data.** Its label already starts with
   "MOCK DATA - NOT A REAL ALERT." Never hide that prefix.
7. **Credit the sources**: show `attribution` where data is displayed (e.g. "(c) OpenStreetMap
   contributors", "Source: National Disaster Management Authority (NDMA) SACHET").
8. **A report can appear at once, marked UNVERIFIED** (when the backend owner has "show at once"
   switched on, as in the demo): grouped per event, cleaned of phone numbers and links, location
   rounded to ~1 km, no photos. Reports the filter holds (abuse, threats, rumours, community
   blame, nonsense) appear only after a moderator decides. After submitting, tell the user
   exactly what the response `message` says.

---

## 3. Public app (no login)

### 3.1 Send a report – `POST /v1/reports`

`multipart/form-data` fields:

| Field | Required | Notes |
|---|---|---|
| `report_type` | yes | `text`, `photo`, `voice`, `video` or `document` |
| `text` | for `text` | Up to 10,000 characters. Caption for other types |
| `file` | for all except `text` | Photo `.jpg .jpeg .png .webp .heic` (≤ 15 MB); voice `.mp3 .m4a .wav .ogg .opus .aac .amr` (≤ 20 MB); video `.mp4 .mov .3gp .webm` (≤ 50 MB); document `.pdf .docx .txt .jpg .jpeg .png` (≤ 15 MB). The **content** is checked, not only the name |
| `lat`, `lon` | no (both or neither) | From the phone's GPS. Strongly recommended |
| `accuracy_m` | no | GPS accuracy in metres |
| `place_text` | no | Place as the user typed it (≤ 300 characters) |
| `event_time` | no | When it happened, ISO 8601. Without a time zone it is read as IST |
| `timing_hint` | no | `PRE` (expected), `LIVE` (now), `POST` (over), `UNCLEAR` |
| `language_hint` | no | e.g. `hi`, `en` |
| `topic` | no | The user's pick of the 8 topics: `weather`, `land`, `fire`, `traffic`, `infrastructure`, `health`, `security`, `other` (a hint for the moderator) |
| `title` | no | Short title, ≤ 120 characters (for the moderator; the public title is generated) |

**Header `X-Reporter-Id` (NEW 30 Nov 2026, please add):** a random ID that the app makes **once**
(e.g. `crypto.randomUUID()`), keeps on the phone or in the browser (e.g. `localStorage`) and sends
with **every** report. 16–128 characters, letters, digits, `-` and `_` only. It is not a login and
holds no name or number; the backend stores only a keyed hash of it. It lets the moderator see how
reliable a reporter has been (points and a tag from the moderator's own decisions; the reporter
and the public never see them in the MVP). A missing or malformed ID is simply ignored (the
report is still accepted). If the user clears the app data, a new ID starts at 0 points. Later,
when citizen login exists, the ID will be linked to the account so the points are kept.

```
POST /v1/reports
X-Reporter-Id: 3f6b2a10-9c1e-4b7a-8d2e-55aa01c0ffee
report_type=text
text=Landslide near Joshimath, Badrinath highway blocked
lat=30.555   lon=79.565   accuracy_m=20   timing_hint=LIVE
```

**202 Accepted**
```json
{
  "report_id": "67fcac8800f141c0927572a6fdcb3133",
  "status": "received",
  "message": "Thank you. Your report has been received. It may appear at once on the map marked UNVERIFIED, without your name or exact location, until a CheqWorld moderator checks it. This service is not an emergency line - in an emergency call 112.",
  "message_hi": "धन्यवाद। आपकी सूचना मिल गई है। CheqWorld मॉडरेटर की जाँच से पहले यह नक्शे पर 'असत्यापित' के रूप में तुरंत दिख सकती है, …"
}
```

Show `message` (English) or `message_hi` (Hindi) as it comes; it always matches what the backend
does. With "show at once" switched off it says instead that a moderator reviews the report
before anything is published.

Other answers you must handle:

| Status | When | What to show |
|---|---|---|
| `200`, `"status": "already_received"` | The same report (same text and file) from the same sender within a day | The `message`; the `report_id` is the earlier one |
| `429` + `Retry-After` header (seconds) | More than 5 reports in 10 minutes or 30 in a day from one sender | The `detail` (it gives the wait time and the 112 reminder). Don't retry automatically |
| `422` | Missing/invalid field, wrong file type, fake file (`"The file's content is not a real .jpg file."`), file too big | The `detail` |
| `503` | The server is low on disk and refuses files | The `detail` ("send your report as text") |

### 3.2 Check a report – `GET /v1/reports/{report_id}`

```json
{
  "report_id": "67fcac8800f141c0927572a6fdcb3133",
  "status": "processed",
  "received_at": "2026-11-16T10:36:40.858806+00:00",
  "message": "Processed. It may be shown on the map as UNVERIFIED until a moderator checks it.",
  "message_hi": "प्रोसेस हो गई। मॉडरेटर की जाँच तक यह नक्शे पर 'असत्यापित' के रूप में दिख सकती है।"
}
```

`status` is `received`, `processing`, `processed` or `failed` (the original is kept for
moderators either way). It never reveals review outcomes or other users' reports.

### 3.3 Alerts – `GET /v1/alerts`

The main feed for the map and list. Poll it about once a minute (push notifications come later,
see section 7).

```json
{
  "generated_at": "2026-11-16T10:36:41.567728+00:00",
  "mock_mode": false,
  "notice": "This list contains only alerts from sources that are configured and currently reachable. Absence of an alert does NOT mean an area or route is safe. Check source freshness below and official channels. In an emergency call 112.",
  "sources": [
    {"id": "sachet", "name": "NDMA SACHET CAP feed", "name_hi": "NDMA SACHET सरकारी चेतावनियाँ (CAP)",
     "state": "live_verified", "freshness": "fresh",
     "last_success_at": "…", "attribution": "Source: National Disaster Management Authority (NDMA) SACHET", "…": "…"}
  ],
  // name_hi (14 Dec 2026): show it on Hindi pages; it may be null for internal sources.
  "alerts": [
    {
      "kind": "moderated_incident",
      "id": "a59828632ec0465597f80a3d57a929fd",
      "label": "Verified by CheqWorld moderators.",
      "title": "Landslide blocks Badrinath highway near Joshimath",
      "state": "verified",
      "timing": "LIVE",
      "categories": ["landslide", "road_blockage"],
      "location": {"type": "Point", "coordinates": [79.56, 30.55]},
      "place_name": null,
      "updated_at": "2026-11-16T10:36:41.560454+00:00",
      "evidence_count": 1,
      "is_mock": false
    }
  ]
}
```

- `kind`: `moderated_incident` (published by a moderator), `unverified_report` (a citizen
  report, below) or **`api_suggestion`** (2 Dec 2026, replaces the former `official_warning` and
  `satellite_detection`): an item from an outside API shown at once, **not checked by a
  moderator**, only for sources the backend owner has been permitted to display. Its
  `source_kind`: `official_warning` (NDMA SACHET), `satellite_fire` (NASA FIRMS),
  `earthquake` (USGS or EMSC, inside Uttarakhand; the same quake from both is ONE item),
  `disaster_alert` (11 Dec 2026: GDACS international disaster alert - flood, cyclone, wildfire,
  drought, volcano - not India's official warning; severity from its Green / Orange / Red level)
  or `news` (GDELT, only with one clear Uttarakhand
  place; the article's words are never shown, the title is made by the system; `timing` may be
  `UNCLEAR`: say "time not clear"). Also: `source` {id, name, attribution, url}, `place_name`,
  `ends_at` (fires, quakes, news leave the feed 24 h after arrival; official warnings at their
  expiry), `summary` (a moderator's own words, or null), `updated_by_moderator`. Draw it
  differently from reports (the demo uses a hollow square) and always show its `label`. When a
  moderator confirms one, a `moderated_incident` replaces it; a take-down removes it.
- **`verification`** (16 Dec 2026, every item): `verified` or `unverified`, with `verified_by`
  `official_source` (IMD / SACHET warnings, USGS / EMSC earthquakes), `two_sources` (a fire, news
  or GDACS item that a 2nd, different source also reports within 10 km and 24 h; names in
  `corroborated_by`), `moderator` (every `moderated_incident`) or `null`. Reports from people
  (`unverified_report`) are always `unverified` until a moderator confirms them. Show it as a
  badge (e.g. green VERIFIED / amber UNVERIFIED). An `api_suggestion` has `state` `verified` when
  it is verified, else `not_verified`.
- `state` (incidents): `preliminary`, `verified`, `updated`, `corrected`. Resolved, expired and
  retracted incidents leave the feed. Since 1 Dec 2026 a confirmed alert also leaves by itself
  after **24 hours without activity** (no change, no public update, no new report; the backend
  owner may change the hours), and the moderator can mark it over or take it down at any time.
  Do not keep showing an alert the feed no longer returns.
- `timing`: `PRE` (expected) or `LIVE` (happening). A past event (`POST`) is never in the feed
  (30 Nov 2026).
- `location` of a `moderated_incident` is rounded to about 1 km (two decimals), like
  `unverified_report`: an incident starts at its first report's GPS point, which is never public
  (30 Nov 2026). The same applies to `/v1/alerts/{id}`, route hazards (`point` and
  `distance_from_route_m` are measured from the rounded point) and push messages. Moderators
  see the exact point in `/v1/incidents/{id}`.
- `categories`: hazard types; **an item may have several** (1 Dec 2026), the **first one
  leads** (the most serious: it gives the title, icon and `topic`; e.g. `["landslide",
  "road_blockage"]`). `other` only when nothing else fits; at most 4. Names, topics and order
  of seriousness: `GET /v1/categories` (below) - never hard-code the list, new categories are
  added in the backend's config.
- `sources[].freshness`: `fresh`, `stale`, `unavailable` or `not_applicable`.

`GET /v1/sources` returns the same `sources` list on its own (for a "data status" screen).

**Part A additions (19 Nov 2026) - on every item:**

```json
"severity": {"level": "high", "source": "suggested"},
"risk": {"score": 59, "band": "orange", "band_name": "High risk",
         "reasons": [{"text": "High severity", "points": 60},
                     {"text": "Reported by 1 more people", "points": 4},
                     {"text": "Still unconfirmed after 3 hours", "points": -5}]},
"topic": {"id": "land", "name": "Landslide & earthquake"},
"distance_m": 1840.2
```

- `severity.level`: `critical`, `high`, `moderate`, `low`; `source`: `suggested` (rules) or
  `confirmed` (a moderator chose it). Each level has its own shape, as in the design.
  **Only 3 colours (Omar 15 Dec 2026):** Red = `critical` and `high`, Orange = `moderate`,
  Green = `low` (the words stay). The demo page (dark, 16 Dec 2026) uses #FF5A5F / #F29A4A /
  #46D392; on a light page darker shades such as #C8262D / #E07A10 / #0C7A4F read better.
- `risk`: draw the **bar** from `score` (0-100) in the colour of `band` (3 bands since 15 Dec
  2026: `green` 0-24, `orange` 25-59, `red` 60-100), show the **number**, and **list the reasons with their
  points** (the number is their sum). Never write "safe", "clear" or "all clear"; with no items
  say "No known reports" and keep the `notice`.
- `topic`: one of the **8 Uttarakhand topics** (replace the design's 5 Delhi groups):
  `weather`, `land`, `fire`, `traffic`, `infrastructure`, `health`, `security`, `other`.
- `distance_m`: only when you pass `lat` and `lon`.
- `affected_area` (15 Dec 2026): the area the alert affects, for the map, or null:
  `{"type": "districts", "districts": ["Almora"]}` for an official district warning (fill the
  district from `GET /v1/map/coverage`), else `{"type": "circle", "radius_m": 15000}` around
  `location` (sized by the leading hazard and the severity; config `affected_area`). Draw it
  under the pins in the severity colour (light fill; UNVERIFIED dashed and lighter). A rough
  "take care here" area, not a measured footprint; it leaves the map with the alert.

Query parameters: `lat` + `lon` (nearest first; items without a point last), `min_severity`
(`high` = the design's "Alerts" tab), `topic`, `lang` (`en` or `hi`: labels, titles of system
items, notice, names and reasons in one language; without it the texts stay as before).
`topic=x` returns an item when its own `topic` OR any of its `categories` is in topic x (a
landslide that blocks a road is also in `traffic`; 1 Dec 2026).

**Categories list (1 Dec 2026) - `GET /v1/categories` (no login):**

```json
{"topics": [{"id": "weather", "names": {"en": "Weather", "hi": "मौसम"}}, "…8 topics"],
 "categories": [{"id": "landslide", "topic": "land", "names": {"en": "Landslide", "hi": "भूस्खलन"},
                 "level": "high"}, "…17 + other"],
 "fallback": "other", "max_per_item": 4}
```
Use it for category names (EN/HI), icons per `id`, the topic of each category and, in the
report form, the reporter's `topic` choice. `level` is the default seriousness (the leading
category of an item is the one with the highest level).

**Every usable report now appears at once** (`kind: "unverified_report"`, when the backend owner
has switched "show at once" on): one item per event with `report_count` / `people_count`, the
reporter's words in `text` (cleaned: phone numbers, links, ID numbers, number plates removed;
`null` when a moderator hid them), coarse location (~1 km). It turns into a
`moderated_incident` when a moderator confirms it, or disappears when rejected, or after 6 h
without a decision. Show the `label` (UNVERIFIED) prominently. No report photos are public in
the MVP.

### 3.3b One alert - `GET /v1/alerts/{id}`

Any item from the feed by its `id`, with `description` and a `timeline` (newest first), e.g.
"Update: One lane open again", "Confirmed by a CheqWorld moderator (Checked with police or
officials)", "2 more people reported it", "First report received". Supports `lang`. `404`:
unknown id. `410`: no longer shown (rejected, hidden, unpublished) - show the `detail`. An old
UNVERIFIED id that was confirmed returns the incident with `"replaced_by": "<incident id>"`
(push links keep working).

**Fast UNVERIFIED alerts** (`kind: "unverified_report"`, only when the backend owner has
switched them on). An early heads-up from community reports **before** moderator review: one
report with phone GPS for flood, cloudburst, landslide or avalanche; two different people for
fire, accident, medical emergency or earthquake. The moderator decides later; the item then
leaves the feed (a published incident replaces it, or it is cancelled).

```json
{"kind": "unverified_report", "id": "…", "hazard": "flood", "categories": ["flood"],
 "label": "UNVERIFIED - reported by 2 person(s), being checked by CheqWorld. / असत्यापित - …",
 "title": "UNVERIFIED: Flood reported near Uttarkashi / असत्यापित: …",
 "location": {"type": "Point", "coordinates": [78.4354, 30.7268]}, "radius_m": 5000,
 "place_name": "Uttarkashi", "district": "Uttarkashi", "report_count": 3, "people_count": 2,
 "created_at": "…", "unconfirmed_hours": 0, "is_mock": false}
```

- **Show the `label` prominently** (it says UNVERIFIED in English and Hindi). After 3 hours it
  changes to "still unconfirmed after N hours".
- `radius_m`: who it concerns. Show it as a circle; warn loudly only users inside it.
  `location` is rounded to about 1 km on purpose (never the reporter's exact position).
- `people_count` = different people; `report_count` = reports (one person can send several).
- Never present it as confirmed; never hide `report_count`.

### 3.3b The covered area – `GET /v1/map/coverage` (1 Dec 2026)

The Uttarakhand border and its 13 districts as simplified GeoJSON (about 10 KB for the state),
the same lines the backend uses to decide whether a report is inside the state:

```json
{"state": {"name": "Uttarakhand", "name_hi": "उत्तराखण्ड", "bbox": [77.57, 28.71, 81.04, 31.46],
           "geometry": {"type": "Polygon", "coordinates": [[[77.9, 30.4], "..."]]}},
 "districts": [{"name": "Almora", "name_hi": "अल्मोड़ा", "geometry": {"type": "Polygon", "...": "..."}}],
 "border_margin_m": 1000,
 "notice": {"en": "Reports from inside the line are shown on the map. ...", "hi": "..."},
 "attribution": "(c) OpenStreetMap contributors", "licence": "ODbL-1.0"}
```

- Draw the state border on the map and fit the map to `bbox` ([west, south, east, north]); the
  demo page also greys everything outside and draws the districts as thin lines.
- Reports from inside are shown; within `border_margin_m` of the border a moderator decides
  first; from outside they are not shown. Show `notice` near the "send a report" map.
- The lines are OpenStreetMap (approximate, not the official Survey of India lines): always
  show `attribution`. `state` is null when the boundaries are not loaded: then draw nothing.

### 3.4 District risk – `GET /v1/risk/districts` and `GET /v1/risk/point?lat=&lon=`

`GET /v1/risk/districts?lang=hi` (14 Dec 2026): `summary`, reason `text`, `notice` and `warnings`
in Hindi; without `lang` they are English as before.

A rule-based level for each of the 13 Uttarakhand districts, for a coloured district map or a
"how risky is it here?" card. `/v1/risk/point` returns the district that contains the point
(or `"district": null` outside Uttarakhand).

```json
{
  "generated_at": "2026-11-16T12:31:05Z",
  "rules_version": "2026.11-r2",
  "notice": "Risk levels are rule-based summaries of the alerts CheqWorld currently holds, with the reasons listed. They are not a forecast and never mean an area or route is safe. Check official channels before travelling. In an emergency call 112.",
  "warnings": ["Official warning data is out of date or unavailable. Risk may be higher than shown."],
  "window_hours": 24,
  "districts": [
    {"district": "Almora", "level": "medium",
     "summary": "Moderate: 1 satellite fire detection(s), not ground-confirmed",
     "reasons": [{"level": "medium", "kind": "satellite_fire",
                  "text": "1 satellite fire detection(s), not ground-confirmed", "at": "…"}]},
    {"district": "Bageshwar", "level": "low",
     "summary": "No known alerts. This does NOT mean the area is safe.", "reasons": []}
  ],
  "sources": ["…"]
}
```

- `level`: `high`, `medium` or `low`. **Show `summary` and the `reasons`, not only a colour.**
  `low` always means "no known alerts", never "safe".
- Show `notice` and every entry in `warnings` (e.g. stale official data).
- `reasons[].kind`: `official_warning` (with `until`), `incident` (published by a moderator),
  `satellite_fire`, `earthquake`. Rules: HIGH = Extreme/Severe official warning, a verified
  serious incident in the last 24 h, or an earthquake M5+ within 100 km; MEDIUM = Moderate
  warning, a preliminary or lighter incident, a satellite fire in the district that a
  moderator has checked (fires still waiting for a moderator, or rejected, don't count), or an
  earthquake M4–4.9 within 100 km.

### 3.4b Forecast advisories – `GET /v1/conditions?lang=en|hi&district=` (11 Dec 2026)

Weather and river **forecasts** (models, not official warnings) turned into `watch` / `warning`
by fixed rules (`config/conditions.yaml`). For a "Forecast: next 3 days" card and a map layer.

```json
{
  "rules_version": "conditions-1",
  "generated_at": "2026-12-11T09:00:00Z",
  "notice": "Forecast advisories from weather and river models (Open-Meteo, Copernicus GloFAS). A forecast, not an official IMD or government warning, and not checked by a moderator. No advisory does not mean safe - …",
  "sources": [{"id": "open_meteo_forecast", "name": "…", "attribution": "Weather data by Open-Meteo.com (CC BY 4.0). …",
               "licence": "non_commercial", "fetched_at": "…", "is_mock": false, "stale": false, "shown": true, "permitted": true}],
  "advisories": [
    {"id": "open_meteo_forecast:rain:joshimath:2026121109", "hazard": "rain", "level": "warning",
     "title": "Warning: very heavy rain forecast",
     "detail": "About 132 mm in 24 h (11 Dec 14:30-12 Dec 14:30 IST); threshold 115.6 mm. Landslides and falling rocks are possible on hill roads.",
     "place_key": "joshimath", "place_kind": "town", "place_name": "Joshimath", "district": "Chamoli",
     "location": {"lat": 30.555, "lon": 79.565}, "value": 132.0, "unit": "mm", "threshold": 115.6,
     "window_start": "…", "window_end": "…", "source_id": "open_meteo_forecast", "issued_at": "…", "is_mock": false}
  ],
  "summary": {"warning": 1, "watch": 0}
}
```

- `hazard`: `rain` (IMD 24 h categories: heavy 64.5 mm = watch, very heavy 115.6 mm and
  extremely heavy 204.5 mm = warning; hill districts add the landslide sentence), `snow`
  (10 / 30 cm in 24 h), `wind` (gusts 50 / 75 km/h), `river` (GloFAS peak in the next 3 days
  at least 2x / 3x the river's own 30-day median AND +150 / +250 m3/s; `place_kind` "river").
- Show `title` + `detail` (they carry the number, threshold and time) and `notice`; show each
  shown source's `attribution`. Never call a place without advisories "safe".
- Only windows that are not over are returned. A source whose data is too old is `stale` and
  gives no advisories; a source not switched on for display has `shown: false`.
- Draw them unlike reports and API items (the demo uses small diamonds: red = warning,
  amber = watch).

### 3.5 Nearby help – `GET /v1/facilities/nearby`

Parameters: `lat`, `lon` (required), `kinds` (comma list of `hospital`, `clinic`, `police`,
`fire_station`, `shelter`, `pharmacy`, `assembly_point`), `radius_m` (default 20,000, max
100,000), `limit` (default 10, max 50).

```
GET /v1/facilities/nearby?lat=30.3165&lon=78.0322&kinds=hospital,police&limit=3
```
```json
{
  "notice": "Distances are straight-line unless a route is shown. Opening hours, availability and capacity are NOT known unless explicitly listed as verified. In an emergency call 112.",
  "count": 3,
  "facilities": [
    {
      "id": "770fa391c85b42fc8073e3ae05eda9df",
      "name": "Garg ENT and Dental Clinic",
      "name_hi": null,
      "kind": "hospital",
      "location": {"type": "Point", "coordinates": [78.0333661, 30.3175726]},
      "address": "1 Darshani Gate",
      "phone": null,
      "distance_m": 163.45,
      "availability": "unknown",
      "capacity": "unknown",
      "rank": 1,
      "rank_reason": "kind=hospital; straight-line 163 m; 0 verified attribute(s)",
      "notes": "Mapped by OpenStreetMap contributors; details unverified.",
      "source": {"name": "OpenStreetMap", "attribution": "(c) OpenStreetMap contributors", "licence": "ODbL-1.0", "…": "…"},
      "is_mock": false
    }
  ]
}
```

Results are ordered by `rank` (kind you asked for first, then distance). For a real route to
one of them, call 3.7.

### 3.6 Place search – `GET /v1/geo/resolve?q=…`

For a place box or to centre the map. `q` is 2–100 characters, English or Hindi; matches the
start of names. Uttarakhand places only.

```json
{
  "query": "Kedarnath",
  "ambiguous": true,
  "candidates": [
    {"name": "Kedarnath", "alt_names": ["केदारनाथ"], "kind": "village", "district": "Champawat",
     "location": {"type": "Point", "coordinates": [79.87885, 29.41589]}, "…": "…"},
    {"name": "Kedarnath", "alt_names": ["केदारनाथ"], "kind": "town", "district": "Rudraprayag",
     "location": {"type": "Point", "coordinates": [79.0669073, 30.7338877]}, "…": "…"}
  ],
  "note": "Candidates come from the local gazetteer; verify before relying on them."
}
```

When `ambiguous` is true, **let the user choose** (show the `district`). Since 16 Dec 2026 the
candidates can include landmarks and towns outside Uttarakhand with `"search_only": true` (see
3.7b); prefer `GET /v1/places/search` for search boxes.

### 3.7 Route – `POST /v1/routes`

```json
{"origin_lat": 30.3245, "origin_lon": 78.0322, "dest_lat": 30.1086, "dest_lon": 78.2676,
 "alternatives": true}
```
```json
{
  "notice": "Route geometry from OSRM on OpenStreetMap data. Hazard flags come only from moderator-published incidents and permitted official/satellite items currently in CheqWorld. No flag does NOT mean the route is safe; road conditions may have changed. Check source freshness and official advisories before travelling. Travel times are estimates from road type and speed limits only: in hill areas real driving usually takes much longer.",
  "warnings": [],
  "sources": ["…"],
  "routes": [
    {
      "distance_m": 42205.1,
      "duration_s": 2553.6,
      "geometry": {"type": "LineString", "coordinates": [[78.031868, 30.324722], [78.032167, 30.325056], "…"]},
      "known_hazards_near_route": []
    }
  ]
}
```

- Draw `geometry` on the map. Up to 3 routes when `alternatives` is true.
- `warnings`: e.g. "The destination is about 2.4 km from the nearest mapped road…". Show them.
- `known_hazards_near_route`: published incidents and permitted warnings within 2 km of the
  line, nearest first, each with `distance_from_route_m`, `title`, `label`/`source`.
- **Durations are too short in the hills** (the notice says so). Don't show them as exact.
- `422`: no road route, or a point is more than 25 km from any road in and around Uttarakhand.
  `503`: routing is switched off.

---

### 3.7b Journey planner: find a place – `GET /v1/places/search?q=…&limit=8` (2 Dec 2026)

For the From / To boxes. `q` 2–60 characters; English, Hindi or a slightly misspelt name
("josimath" finds Joshimath); villages, towns and facilities (hospital, police…). Offline, our
own OpenStreetMap data. Ask after the user stops typing (~300 ms), from 2 letters.

**Since 16 Dec 2026 also landmarks** (`kind`): `temple`, `gurudwara`, `mosque`, `church`,
`monastery`, `railway_station`, `bus_station`, `airport`, `helipad`, `peak`, `pass`, `glacier`,
`cave`, `lake`, `waterfall`, `dam`, `national_park`, `park`, `campsite`, `viewpoint`,
`heritage`, `attraction`, `square` (a chowk); and **places outside Uttarakhand** for trips from
there (Delhi, Chandigarh, Saharanpur…: `city`, `town`, `suburb`, `railway_station`,
`bus_station`, `airport`). Show the kind in the user's language next to the name (the demo page
has an EN/HI list). The same place is shown once (same name and kind within 1 km). Landmarks and
places outside are for search only: they are never used to place a report.

```json
{"query": "joshimath", "attribution": "Place names © OpenStreetMap contributors (ODbL).",
 "results": [{"id": "place:3f1…", "name": "Joshīmath", "name_hi": "जोशीमठ", "kind": "town",
              "district": "Chamoli", "point": {"lat": 30.555, "lon": 79.565},
              "source": "OpenStreetMap"}]}
```

### 3.7c Journey planner: plan – `POST /v1/journeys` (2 Dec 2026; modes + two routes 16 Dec 2026)

Owner's rule: **show the fastest route and the route with the fewest known hazards; the
traveller decides.** Show every route returned. Never call a route "safe" or "safest".

```json
{"origin": {"place_id": "place:3f1…"}, "destination": {"lat": 30.11, "lon": 78.27},
 "lang": "en", "mode": "car"}
```
- `mode`: `car` (default), `bike` (motorbike / scooter), `walk` (on foot, mountain paths
  allowed, alpine routes never). The mode changes the roads and paths used and the times.
  Offer three buttons (EN Car / Bike / Walk, HI कार / बाइक / पैदल) and plan again when it changes.

```json
{"notice": "Routes from OpenStreetMap data. … No alert does not mean a road is passable …",
 "status": "ok", "engine": "valhalla", "mode": "car", "warnings": [], "district_warnings": [],
 "sources": ["…"], "walks": [],
 "routes": [
  {"kind": "fastest", "name": "Fastest", "fewest_hazards": false, "distance_m": 50400.0,
   "duration_engine_s": 3600, "time_estimate": {"min_s": 4560, "max_s": 6240},
   "geometry": {"type": "LineString", "coordinates": [[78.03, 30.32], "…"]},
   "hazards_count": 1, "hazards_avoided": [],
   "hazards_on_route": [{"title": "Landslide near Tapovan", "kind": "moderated_incident",
                         "confirmed": true, "avoid_radius_m": 1500, "point": {"…": "…"},
                         "distance_from_start_m": 18200, "…": "…"}],
   "why": "Passes Landslide near Tapovan (CONFIRMED). Your choice: check official advice before you go."},
  {"kind": "fewer_hazards", "name": "Fewest known hazards", "fewest_hazards": true,
   "distance_m": 66200.0, "…": "…", "hazards_count": 0,
   "hazards_avoided": [{"title": "Landslide near Tapovan", "…": "…"}], "hazards_on_route": [],
   "why": "Avoids Landslide near Tapovan (CONFIRMED); about 52 min longer than the fastest route."}
 ]}
```

- `kind`: `fastest` (quickest for the mode) and `fewer_hazards` (fewest known hazards). When no
  other route has fewer known hazards there is ONE route: `kind: "fastest"`,
  `fewest_hazards: true`, name "Fastest and fewest known hazards". Colour by `fewest_hazards`
  (the demo: fastest blue, fewest known hazards teal), thin lines, a start and an end marker.
- How "fewest known hazards" is chosen: every hazard on a route counts (moderator-confirmed
  more than UNVERIFIED, news least; higher severity more; a report that can block the road a
  lot); an official district warning counts once for a route entering that district. A route
  more than 2x slower than the fastest is not offered, unless the fastest has a road block.
  Settings: `config/routing.yaml` `fewer_hazards`.
- A route that goes around a CONFIRMED road block always comes before one that passes it,
  whatever the other hazards. `fewest_hazards: true` on a single route only after a real
  comparison: with the OSRM fallback, a failed second engine call or a quieter route set aside
  as too slow, the single route is just "Fastest" (`fewest_hazards: false`).
- `hazards_count` = `hazards_on_route` + official warnings for districts the route enters (show
  it as a chip: "No known hazards" / "2 known hazards" – never "safe"). The choice weighs
  hazards (a confirmed critical one counts more than several low UNVERIFIED ones), so the
  fewest-known-hazards route can show a higher count: show its `why`.
- A start or destination inside a road-block area gives a `warnings` line, not `no_way_around`.
- `status: "no_way_around"`: the best route still passes a CONFIRMED road block; a `message`
  ("No known way around …"). Show the message prominently.
- Hazard labels: `kind` moderated_incident = CONFIRMED, unverified_report = UNVERIFIED,
  api_suggestion + `source_kind` official_warning / satellite_fire / earthquake / news.
- `district_warnings`: official warnings for districts the route crosses (no point on the map).
- `time_estimate` is a range; never show one exact time. Always show `notice` and `warnings`.
  Walking times use 2-3 km/h on hill roads and 4-5 km/h on the plains.
- `422`: no route / a point far outside the map / unknown `place_id` / unknown `mode` / a walk
  over 100 km in a straight line ("Too far to plan on foot … Choose car or bike."). `503`: no
  engine (walking needs Valhalla; car and bike fall back to OSRM with hazards only listed).

**Treks: `walks` (16 Dec 2026; car and bike only – in `walk` mode the whole route is on foot).**
When the start or the destination is more than 1 km from the end of the road (Kedarnath temple, Yamunotri, Hemkund Sahib, a peak), the answer has the walking
part on the mapped path. Always a list (empty when there is nothing to walk):

```json
"walks": [{"part": "end", "distance_m": 14827,
           "time_estimate": {"min_s": 17792, "max_s": 26689},
           "geometry": {"type": "LineString", "coordinates": [[79.0283, 30.6554], "…"]},
           "road_point": {"lat": 30.655448, "lon": 79.028314}, "road_place": "Gaurikund",
           "hazards_on_walk": [],
           "text": "The road ends near Gaurikund. Then about 14.8 km on foot to your destination (about 5-7 h) on a mapped path. Mountain paths can be closed by snow, rain or landslides: check locally before you set off."}]
```

- `part`: `start` (from the start to the road) or `end` (from the road to the destination).
- Draw `geometry` as a dotted line (on foot), separate from the car routes; show `text` and the
  time range. Walking time uses 2-3 km/h (mountain paths climb); never show one exact time.
- `hazards_on_walk`: reported hazards near the path (same fields as `hazards_on_route`); they
  are only shown, never "gone around" on foot.
- No mapped path (or longer than 40 km): no walk, and `warnings` keeps "The destination is about
  X km from the nearest mapped road…". A path that stops short adds "The mapped path ends about
  X km before the destination…".
- **Trips from outside Uttarakhand** (16 Dec 2026): the road map covers Delhi, Gurugram,
  Chandigarh, Ambala, Shimla, Saharanpur, Meerut, Moradabad and Bareilly too. Hazards and
  warnings are only known inside Uttarakhand.

## 4. Moderator console (login required)

### 4.1 Log in, stay logged in, log out

```
POST /v1/auth/login        {"username": "omar", "password": "…"}
```
```json
{
  "token": "cws_9zeE…",
  "token_type": "bearer",
  "expires_at": "2026-11-16T22:36:41.437864Z",
  "user": {"username": "omar", "display_name": "Omar", "role": "admin", "is_active": true,
           "locked_until": null, "last_login_at": "…", "created_at": "…"}
}
```

- Send the token on every moderator call: `Authorization: Bearer cws_…`
- It lasts **12 hours** (`expires_at`). On any `401` ("Login expired or ended; please log in
  again") go back to the login screen.
- Keep the token in memory or secure storage, never in a URL, a log or `localStorage`.
- Wrong username or password → `401 "Wrong username or password."` (same message for both).
- 5 wrong passwords in a row → `429` "Too many wrong passwords. The account is locked until
  2026-11-16T11:36+00:00 (UTC)." Show it (in local time), don't retry.
- `POST /v1/auth/logout` ends the login. `GET /v1/auth/me` returns the user.
- `POST /v1/auth/change-password` `{"current_password", "new_password"}` (12+ characters);
  other logins of that person end.
- Roles: `moderator` and `admin`. Admins can do everything moderators can. For the MVP there is
  one account (an admin).

### 4.2 The review workflow

```
review queue ──► event detail (+ original file) ──► claim ──► decision
                                                             │
          create_incident ──► incident (candidate→preliminary) ──► publish (in /v1/alerts)
          link_to_incident ─► adds evidence to an incident        │
          acknowledge / reject / needs_info                     verify (needs a written basis)
```

**Built-in moderator page (23 Nov 2026):** the backend serves its own phone-first moderator
screen at `/moderator` (and a demo window at `/demo`), so this section is the API reference
behind it. New since: `background=only|exclude` on the queue (news and satellite items, closed
automatically after 48 h), `GET /v1/reports/{report_id}/trace` ("Behind the scenes", moderator)
and `GET /v1/events/{event_id}/sender` (sender history, admin).

**1. Queue** – `GET /v1/review/tasks?status=pending&limit=50`. `status`: `pending` (default),
`in_review`, `needs_info`, `done`. Sorted: `urgent` first (a fast alert already went out and
needs confirming or cancelling), then `high`, `normal`, `low`; then oldest.
- `grouped=true`: one card per bundle of reports about possibly the same event, with
  `related_task_ids` and `report_count` (bigger bundles first within a priority).
- `decided_by=system` (with `status=done`): tasks closed automatically as low-priority noise
  (`decision_notes: "auto-closed: low priority"`), news / satellite items after 48 h, or any item
  still waiting after 48 h (`"auto-closed: waiting longer than 48 h"`; never held reports, never
  a warning before its own end time; duplicates close together once the newest is 48 h old;
  15 Dec 2026). `POST /v1/review/tasks/{task_id}/reopen`
  puts one back in the queue. `order=newest_decided` (15 Dec 2026, with `status=done`) lists the
  latest decisions first (the moderator page's "Closed" tab, with `background=exclude`); the
  default `order=queue` is the usual queue order. `GET /v1/review/now?limit=` (1-500; default
  `needs_me_now.max_items`, 50): the page's "Non-verified alerts" tab asks for 200 (16 Dec 2026: old tasks of verified sources -
IMD, SACHET, USGS, EMSC - are left out; those items need no check).
- `mock=only` / `mock=exclude` (default `include`) on the queue and on `GET /v1/events`: show only
  demo (MOCK) items or only real ones. MOCK items never appear when the backend's MOCK_MODE is off.
```json
[
  {"id": "3daf1746c2fc4fdcb613715be908228f", "event_id": "974ddd15c99d43e3801dd1df5dba2025",
   "reasons": ["community_report_requires_review", "high_impact_category"],
   "priority": "high", "status": "pending", "assigned_to": null, "decision": null,
   "created_at": "2026-11-16T10:36:41.085604Z", "is_mock": false}
]
```
Show `reasons` in plain words (e.g. `timing_unclear` = "time of the event is unclear",
`possible_spam_links` = "many links, possible spam" – these are low priority;
`fast_alert_sent` = "an UNVERIFIED alert already went out – confirm or cancel it";
`fast_alert_unconfirmed_3h` = "that alert is still unconfirmed after 3 hours";
`fast_alert_held_back` = "would have triggered a fast alert, but a safety limit held it back").
**Report filter (19 Nov 2026; two levels since 20 Nov):** reasons starting with `held_` mean the
report was HELD - never shown at once, never pushed - until a moderator decides; reasons starting
with `flag_` mean it is SHOWN at once like any report but never pushed on its own: show
"please check". A reason may end with the matched word after a colon, e.g. `held_abuse:chutiya`,
`flag_sensitive:sikh` - show the word, it tells the moderator why in a second.
Held: `held_abuse` "abusive words", `held_sensitive` "communal violence words, or a community /
religion / party word together with blame", `held_threat` "threat", `held_rumour` "rumour
phrase", `held_nonsense` "nonsense or too short", `held_no_hazard` "no hazard found",
`held_model_abusive` / `held_model_violence` / `held_model_hate` "the AI is quite sure it is
abusive / threatens violence / hateful", `held_sender_history` "2 of this sender's reports were
rejected as fake or abusive", `held_copy` "copy of a held report", `held_campaign` "a doubtful
message forwarded by several people within minutes", `held_filter_error` "the filter itself
failed - check by hand". Flagged: `flag_sensitive` "mentions a community, religion, party or
election", `flag_chain` "chain-message words like please share", `flag_model_*` "the AI is
unsure", `flag_picture_only` "photo or video only: the picture AI named the hazard" (shown,
never pushed on its own; 15 Dec 2026). Held also: `held_picture_time` "photo or video only and
no time given (an old photo?)", `held_picture_old` "photo or video only and the photo is days
old". Hints (15 Dec 2026, help only): `photo_taken_far` "photo taken far from the reported place"
(more than `photo_checks.far_km`, 5 km, by the photo's own GPS), `photo_old` "photo taken days
before the report" (more than `photo_checks.old_days`, 2); signal `location_from_photo` when no
location was sent and a fresh photo's GPS was used, with filter reason `flag_photo_location`
(shown, never pushed alone, not counted as a witness). An old or undated photo's GPS is never
used as the place. `released_by_moderator` = a moderator released it from a hold.
`GET /v1/review/tasks?held=only|exclude&flagged=only|exclude` filters them; flagged tasks are
listed right after urgent ones. `POST /v1/review/tasks/{id}/release` shows a held report as
UNVERIFIED (not a confirmation, no push; 409 if it is not held). When rejecting, send
`reject_reason` (`fake` | `abusive` | `not_true` | `outside_area` | `old` | `duplicate` |
`other`): only `fake` and `abusive` count toward holding the sender's next reports and cost
reward points. `not_true` (30 Nov 2026) = "Not true (honest mistake)": the report was wrong but
not made up; it costs nothing. `POST /v1/review/unverified/{id}/reject` takes the same optional
`reject_reason` for every report of the group.

**Hints (26 Nov 2026, help only, never a decision):** every queue card
(`GET /v1/review/tasks`, both modes), every UNVERIFIED group (`GET /v1/review/unverified`) and
the event detail carry `hints`: a list of `{"code", "text", "text_hi", "count", "items":
[{"event_id", "title", "distance_km", "at"}]}` for community reports (feed items get `[]`).
Codes: `official_warning`, `satellite_fire_nearby`, `earthquake_nearby`, `in_the_news`,
`several_people`, `sender_history` (confirmed and fake/abusive counts only, never who the
sender is), and the reporter chip (30 Nov 2026, below). Groups: hints of their first report, active groups only. At most 100 reports per
request get hints (`max_cards`). Show `text` (or
`text_hi`) as a chip; `items` open with `GET /v1/events/{event_id}`. Rules:
`config/alert_rules.yaml` → `moderator_hints`.

**Reporter rewards (30 Nov 2026, help only, never a decision):** a report sent with
`X-Reporter-Id` gets a reporter chip in `hints`: code `reporter_new`, `reporter_reliable`,
`reporter_trusted`, `reporter_watch` (show it red: "check carefully") or `reporter` (no tag yet),
text e.g. "Reliable reporter · 45 pts · 3 of 3 correct", plus `tag`, `points`, `correct`,
`judged`, `confirmed`. Points come only from moderator decisions: +10 per confirmed incident,
+5 first to report it, +2 photo/voice proof, -15 fake or abusive, 0 for every other reason;
several reports about one incident count once; a reopened/changed decision changes the points.
Tags: Watch (fake/abusive in the last 30 days, or under 50 % correct), New (under 5 decided),
Trusted (50 confirmed, 90 %, 3 hazard types, 30 days), Reliable (10 confirmed, 80 %).
`GET /v1/events/{event_id}/reporter` (moderator) returns the profile: `tag`, `points`,
`confirmed`, `first_reports`, `proof`, `rejected` (per reason), `fake`, `decided`, `correct`,
`judged`, `correct_pct`, `hazards`, `reports_sent`, `first_seen_at`, `last_seen_at` and
`reports` (latest 50: `event_id`, `received_at`, `title`, `report_type`, `decision`,
`reject_reason`, `incident_id`, `points`); 404 when the report has no reporter ID. Never the ID
or its hash. Rules: `config/alert_rules.yaml` → `rewards`.

**Needs me now (26 Nov 2026, help only):** `GET /v1/review/now` returns one list, most urgent
first: active UNVERIFIED groups and pending tasks except Background (held reports included,
ranked lower). Each item: `{"kind": "group"|"task", "score", "reasons": [{"text", "text_hi",
"points"}], "waiting_minutes", "group"|"task": <the usual card with hints>}`; the reasons add up
to the score. Tasks: pending only (like the queue's default). Groups: waiting time and hints
from their oldest open report; a group takes the flagged / all-held state of its open reports.
Show the score, the reasons ("why"), then the usual card and buttons. Points:
`config/alert_rules.yaml` → `needs_me_now` (a Trusted reporter adds 10, a Reliable one 5).

**Waiting time (26 Nov 2026):** cards of `GET /v1/review/tasks`, `GET /v1/review/unverified`
(active groups; decided groups `null`) and `GET /v1/review/now` carry `waiting_minutes` and
`waiting_level` (`ok`, `amber` after 30 min, `red` after 2 h; `needs_me_now.waiting_levels`).
Show it on the card (amber / red edge). The health page adds a critical line after 2 h.

**Close old Background items (26 Nov 2026):** `GET /v1/review/background/options` →
`{"kinds": [{"id", "label", "label_hi"}], "hours": [6, 12, 24]}`. `POST
/v1/review/background/close` `{"kinds": ["news", "satellite"], "older_than_hours": 12,
"dry_run": true}` → `{"count"}` (show "Close N items?"), then the same without `dry_run` closes
them (`acknowledge`, reopenable). Only pending news/satellite items; 422 for other choices.

**2. Event detail** – `GET /v1/events/{event_id}` returns `{"event": …, "raw_item": …}`:
- `raw_item.original_text` / `raw_item.media`: exactly what was sent. **Show the original first.**
- `event.text.analysis_text`: original + text read from attachments (OCR from photos and
  scanned PDFs, text from PDF and Word files, transcripts of voice notes and video sound).
  Each attachment's `extraction` says how (`ocr_tesseract`, `pdf_text`, `pdf_ocr`, `docx_text`,
  `stt_whisper`), how confident, and `status` (`ok`, `low_confidence`, `failed`, …). Show
  machine-read text as such, next to a player/viewer for the original.
- `event.categories[]`: each has `label`, `score`, `method` (`keyword_rules` or `model`).
  Mark `model` suggestions as "suggested by AI".
- `event.timing`, `event.location` (`point`, `quality`, `method`, `district`, `border_check`,
  `candidates` for ambiguous place names),
  `event.duplicate` (exact copies), `event.quality.signals[]` (info/warning messages).
- `event.extra.possible_same_events[]`: "possibly the same event as …" links:
  `{"event_id", "shared_categories", "distance_m", "hours_apart"}`. Offer a button to open them.
- Original files: `GET /v1/events/{event_id}/media/{index}` (needs the token; returns the file).

**3. Claim** – `POST /v1/review/tasks/{task_id}/claim` (`409` if someone else has it).

**4. Decide** – `POST /v1/review/tasks/{task_id}/decision`:

| `decision` | Use when | Extra fields |
|---|---|---|
| `create_incident` | A real new event | `title`, `confirmed_categories`, `notes`, optional `timing_override`, `location_lat`/`location_lon` |
| `link_to_incident` | Another report of an existing incident | `incident_id`, `stance` (`supports`, `contradicts`, `context`) |
| `acknowledge` | Reviewed, no incident needed | `notes` |
| `reject` | Spam, false, not relevant | `notes` |
| `needs_info` | Can't decide yet | `notes` |

```json
{"decision": "create_incident", "confirmed_categories": ["landslide", "road_blockage"],
 "title": "Landslide blocks Badrinath highway near Joshimath", "notes": "Two matching reports"}
```
→ `{"task_id": "…", "decision": "create_incident", "incident_id": "a59828632ec0465597f80a3d57a929fd"}`

Add `"apply_to_related": true` to decide a whole bundle at once: `create_incident` links the
other reports as evidence, `reject` rejects them all (`related_decided` lists them).

If the event's timing is `UNCLEAR`, `create_incident` answers `409 "Set timing_override
(PRE/LIVE/POST) before creating an incident."`: ask the moderator whether it is expected,
happening now or over, and send `timing_override`.

**API suggestions (2 Dec 2026, the moderator page's "On the map" tab uses this):**
`GET /v1/review/suggestions` lists API items of the last 24 h (official warnings while in
force) inside Uttarakhand that no moderator decided yet: `event_id`, `task_id`, `source_kind`,
`source`, `title`, `summary`, `place_name`, `categories`, `model_pick`, `severity`, `timing`,
`received_at`, `ends_at`, `updated_by_moderator`, `shown` and `why_not` (when not on the map),
`verified`, `verified_by`, `corroborated_by` (16 Dec 2026: the page puts `verified` ones in
"Verified alerts", the others in "Non-verified alerts"), shown ones first. `POST /v1/review/suggestions/{event_id}/confirm` (same body as a task
confirm; `timing` needed when UNCLEAR) → a Verified incident replaces the pin;
`.../take-down` `{"reason"}` (at least 3 characters) → off the map at once;
`.../update` `{"title"?, "summary"?, "severity"?, "categories"?}` → the pin changes, stays a
suggestion. `404` unknown item, `409` outside Uttarakhand, not an API item, or already decided.

**Live alerts and ending them (1 Dec 2026, the moderator page's "On the map" tab uses this):**
`GET /v1/review/live` lists every alert live on the public map (also those without a report
group): `incident_id`, `title`, `place_name`, `severity`, `state`, `published_at`,
`last_activity_at`, `ends_at` (it ends by itself then unless something happens), `group_id`
(or null), `report_count`, `is_mock`; newest activity first. End one now with
`POST /v1/incidents/{id}/transition`: `{"to_state": "resolved", "reason": "Road open again"}`
(Mark as over) or `{"to_state": "retracted", "reason": "Wrong place"}` (Take down: a mistake,
reason required, reporters get no points for it).

**Quick path for UNVERIFIED groups (Part A, the moderator page uses this):**
`GET /v1/review/unverified` lists groups with their reports.
`POST /v1/review/unverified/{id}/confirm` `{"basis": "called_officials", "note": "…"}` does it
all in one call: one incident for all the group's reports, Verified with the reason chip, published,
CONFIRMED push if one went out. `basis`: `saw_myself`, `called_officials`, `official_warning`,
`several_reports` (the chip is public, the `note` never is). Optional `severity`, `title`,
`summary`, `categories`, `timing` (needed when timing is UNCLEAR). `POST …/reject`
`{"reason"}` rejects them all; `POST …/hide-text` / `…/show-text`. Later edits:
`POST /v1/incidents/{id}/updates` `{"text", "text_hi"?}` (public timeline line) and
`POST /v1/incidents/{id}/details` `{"severity"?, "summary"?, "categories"?}`.

**Categories for moderators (1 Dec 2026, the moderator page uses this):** every card of
`/v1/review/tasks`, `/v1/review/unverified`, `/v1/review/now` and `/v1/review/live` carries
`categories` (ordered, the leading one first); task and group cards (and each report in a
group's `reports[]`) also carry `picture_pick` `{label, score, sure, frames}` or null (15 Dec 2026:
what the picture AI saw in the photo / video; `label` "normal" = no hazard seen; help only) and
`model_pick` `{label, score, sure, ticked}` or null: the AI
model's own first pick for the
report, kept at intake before anyone decides (`sure` = at least 90%; `ticked` = among the
suggested categories). Groups also have `categories_by_moderator`. `categories` in a confirm
(group or task), and `confirmed_categories` in `POST /v1/review/tasks/{id}/decision`, = what the
moderator ticked: 1-4 ids from `GET /v1/categories`, otherwise
`422` ("Choose at least one category", "At most 4 categories", "Unknown category 'x'"); they
are stored for the incident (also one made earlier from a report) and for every report.
`POST /v1/review/unverified/{id}/categories` `{"categories": [...]}` corrects an UNVERIFIED
alert before confirming: the public item follows at once (title, topic, suggested severity),
no push; from then on no new report changes them; `409` once confirmed or cancelled (then use
`POST /v1/incidents/{id}/details` `{"categories"}`: the system title follows, a typed title
stays).

**Quick path for one task (26 Nov 2026, the moderator page uses this on every task card):**
`POST /v1/review/tasks/{task_id}/confirm` with the same body as the group confirm (`basis`
required; optional `note` (private), `severity`, `title`, `summary` (public), `categories`,
`timing`) makes the task's incident Verified with the reason chip and published in one call →
`{"task_id", "incident_id"}`. `409`: already decided, held by the filter (release it
first), part of an UNVERIFIED group (confirm the group), timing UNCLEAR without `timing`,
timing `POST` (over: only current or expected events are published), or outside Uttarakhand.
The item's own words are never public: not as the summary, not on the alert page.

**5. Publish** – `POST /v1/incidents/{incident_id}/publish` → it appears in `/v1/alerts` as
*"Preliminary - reported and under moderator review. Not yet verified."* An incident whose
timing is `POST` (over) cannot be published: `409 "This event is over: only current or expected
events are published."` (30 Nov 2026). The group confirm (`/v1/review/unverified/{id}/confirm`)
refuses `timing: "POST"` the same way, before anything is saved. It never reuses an incident
that is over: the group's open reports make a new one. A report linked to a past event ends its
UNVERIFIED alert (CANCELLED, as after a reject) once none of the alert's other reports is open.

**6. Verify** – `POST /v1/incidents/{incident_id}/transition`:
```json
{"to_state": "verified", "reason": "confirmed",
 "verification_basis": "Called the Chamoli district control room at 14:05; confirmed."}
```
Without `verification_basis` → `409 "Verification needs a written basis describing the human
check performed."` The label changes to *"Verified by CheqWorld moderators."*

Other states: `updated`, `corrected`, `resolved`, `expired`, `retracted` (each needs a
`reason`). `POST /v1/incidents/{id}/unpublish` `{"reason"}` removes it from the feed.

**Lists:** `GET /v1/incidents?state=&published=&limit=`, `GET /v1/incidents/{id}` (with
`evidence[]` and full `history[]`), `GET /v1/events?timing=&review_required=&source_id=&category=&limit=`.
Evidence can also be linked directly: `POST /v1/incidents/{id}/evidence`
`{"event_id", "stance", "note"}`.

### 4.3 Admin screens (role `admin`)

**System health** – `GET /v1/admin/monitor?window=1h|24h|7d` returns live numbers and
`warnings[{level: "warning"|"critical", text}]` (plain English; show them first, critical in
red). Sections: `reports`, `processing`, `feeds[]`, `models[]`, `push`, `fast_alerts`,
`reviews`. `reports.waiting_review` counts community reports and official warnings; news and
satellite items waiting are in `reports.background_waiting` (they never raise a warning). The
backend also serves a simple built-in page at `/monitor` for the backend owner.


| Call | Purpose |
|---|---|
| `GET /v1/staff`, `POST /v1/staff`, `PATCH /v1/staff/{username}`, `POST /v1/staff/{username}/reset-password` | Accounts: add, rename, change role, switch on/off, reset password |
| `POST /v1/reports/{report_id}/block-sender` `{"reason", "days"}` / `DELETE …` | Block / unblock whoever sent a report (default 7 days) |
| `GET /v1/audit?target_id=&limit=` | Who did what and when |
| `GET /v1/models` | Which AI models are installed and in use |
| `POST /v1/sources/{id}/run`, `POST /v1/sources/{id}/mark-verified` | Data-source operations (backend owner only) |

---

## 4.4 Push notifications (website now, app later)

The backend sends push messages through Firebase Cloud Messaging to devices that signed up.
**No login is needed** to receive alerts. The backend owner gives you the Firebase **web** values
(project config and the web push public key - public, safe in the website). Never ask for or
store the server key.

1. Ask permission only when the user taps "Get alerts". Get the Firebase token
   (`getToken({vapidKey, serviceWorkerRegistration})`).
2. `POST /v1/push/subscriptions`
   `{"token": "<firebase token>", "platform": "web", "districts": ["Chamoli"], "language": "both"}`
   → `201` (new) or `200` (same token again: updated). `districts`: Uttarakhand district names or
   `["all"]` (`422` lists valid names). `language`: `en`, `hi` or `both`.
3. Change: `PUT` same body (`404` if unknown); it also switches a device back on if the
   backend had paused it. Switch off: `DELETE` `{"token"}` → `204`.
   Call `POST` again when Firebase gives a new token. `429` = too many changes (200/hour per
   internet address; re-sending unchanged settings is free).
4. Messages are **data messages**; your service worker / page shows them. `data` (all strings):

| Field | Meaning |
|---|---|
| `kind` | `fast_alert`, `fast_alert_confirmed`, `fast_alert_cancelled`, `incident`, `test` |
| `id` | alert or incident id (open its page) · `url`: suggested path |
| `title`, `body` | already in the language the device chose (`both` = "English / Hindi") |
| `label` | status wording; always show it (UNVERIFIED / CONFIRMED / CANCELLED / Preliminary…) |
| `district`, `lat`, `lon`, `radius_m` | area: coordinates rounded to ~1 km; `radius_m` for fast alerts |
| `is_mock` | `"true"` = test data (title starts with "MOCK - TEST ONLY") |

**While your website is open and in front**, Firebase gives the message to the page
(`onMessage`) and shows **nothing** by itself: show it yourself (on-screen banner, and/or
`new Notification(...)`). When the site is in the background or closed, your service worker
shows it (`onBackgroundMessage`). Users must also allow notifications for the browser in their
computer/phone settings (macOS: System Settings → Notifications → Google Chrome); add a short
hint in the "Get alerts" screen.

**Rule:** warn loudly (sound, stays on screen) only for `fast_alert` when the device's own
location is inside `radius_m` of `lat`/`lon`; otherwise show a normal notification. Fast alerts
expire after 1 hour, other messages after 6 hours if the device is offline. A local test page
is in the backend repository: `tools/push-test/`.

---

## 4.5 Full flow check page – `/flow` (11 Dec 2026)

A built-in page (like `/demo` and `/moderator`) that walks the whole chain with real calls:
health, sources (state, freshness, licence), send a test report, its processing trace,
the moderator's confirm / reject, the reporter's points, the public result, forecast
advisories and a journey past the report. For checking the backend, not for the public.

## 4.6 Limits for every request (11 Dec 2026)

More than `RATE_LIMIT_PER_MINUTE` (default 600) requests a minute from one address get
**429** with `Retry-After: 30` (`/health` is never limited); a body over `MAX_REQUEST_MB`
(default 60) gets **413**. The report intake keeps its own per-sender limits.

## 5. Health

`GET /health` (process up) and `GET /health/ready` (`200` with `"status": "ready"` when the
database is reachable and up to date, `503` otherwise). Use `/health/ready` for a status dot.

---

## 6. Errors

| Status | Meaning | App behaviour |
|---|---|---|
| 400 | Request not usable as sent | Show `detail` |
| 401 | Not logged in, wrong login, or login expired | Go to login |
| 403 | Logged in but not allowed (e.g. moderator on an admin screen) | Hide the feature |
| 404 | Not found | Show "not found" |
| 409 | Conflict: task already claimed, verification without basis, last admin | Show `detail` |
| 422 | Invalid input (field missing, wrong file, no road route) | Show `detail` next to the field |
| 429 | Too many reports, or account locked after wrong passwords; `Retry-After` header when known | Show `detail`, don't retry automatically |
| 503 | Temporarily unavailable (database down, routing off, disk low for files) | Show `detail`, offer retry later |

---

## 6b. Notes for the designer (Travex design, 19 Nov 2026)

- Uttarakhand only in the MVP: no Delhi-NCR screens or demo data.
- Use the **8 topics** above instead of the 5 Delhi groups; add a **"Voice note"** button to the
  report form (voice and documents are accepted and turned into text).
- Risk = **bar + number + reasons**; never "Route clear" / "All clear" (say "No known reports").
- Severity names and shapes as designed (Critical / High / Moderate / Low).
- UNVERIFIED items look clearly different from Verified ones.
- No public report photos in the MVP (privacy).
- Moderator/admin screens are built by the backend team (done: `<base>/moderator`).

## 7. Coming next, and not in the MVP

**Coming next (backend, in this order; this guide is updated as each part lands):**

The backend work was split in the team on 23 Nov 2026. The next backend parts are:

| Part | What the app gets | Target |
|---|---|---|
| Confirm and publish for feed items | A fire, earthquake or news item a moderator checked can appear on the map as **Verified** (same alert format as today) | late Nov |
| Reporter points | Points and a reliability tag for reporters, set only by moderator decisions; helps the moderator check reports (not shown to the public) | Dec |

Accounts (login), community comments / confirmations and near-you push are not scheduled in the
backend yet; who builds them is still being decided. Route planning (3.7) works as documented
but is not being extended for now.

**Not in the MVP:**
- **Push notifications** are built (section 4.4) and passed a live test (19 Nov 2026, Firebase
  project `cheqworld-dev`), but stay switched off until going online; keep polling
  `/v1/alerts` as well. Native app push needs the real app (V2).
- **Translation** – none; text is shown as sent (Hindi/English).
- **Video pictures** are not analysed (their sound is transcribed).
- **Report photos are never public** in the MVP (privacy); only the cleaned words are.
- **Uttarakhand only**: no Delhi-NCR data.

Questions about the backend: contact the backend owner. When the API changes, this guide and
`openapi.json` are updated together.
