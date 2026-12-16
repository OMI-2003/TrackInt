# Data sources and providers

Machine-readable register: [`config/sources.yaml`](../config/sources.yaml). Live status:
`GET /v1/sources`.

**Nothing below is live.** A connector is "live verified" only after it has been approved,
configured, run successfully, and recorded with `POST /v1/sources/{id}/mark-verified`.

Pricing, limits and terms are **not yet verified against official pages**. They will be
checked at each provider's approval gate.

| Task | Source | Status in code | Needed before enabling | Cost (free-first) | Conditions |
|---|---|---|---|---|---|
| Official disaster warnings | **NDMA SACHET CAP** (Uttarakhand RSS feed) | Live-verified 12 Nov 2026; polled by the worker every 10 min since 16 Nov 2026; follows NDMA's integration guide (ETag / If-None-Match, 304, each CAP document downloaded once); Update/Cancel chains and warning areas handled | Written NDMA confirmation before any **public** display (email sent 23 Nov 2026 to controlroom@ndma.gov.in, waiting for the reply; follow up ~7 Dec) | No fee stated in project docs | Attribute NDMA; label as warning; client-only display for the MVP; shown on Omar's demo Mac only (internal team demo, 23 Nov) |
| Weather warnings/forecasts | **IMD API** | Not implemented | Formal access request; terms, quota, permitted use | To confirm with IMD | Official source |
| State advisories | **USDMA** | Not implemented | Approved data channel; no scraping without permission | — | Reuse terms unconfirmed |
| Road closures | **Uttarakhand PWD** | Not implemented | Official channel and permission | — | Reuse terms unconfirmed |
| River/flood forecasts | **CWC FFS** | Not implemented | Coverage, format, terms | — | — |
| Landslide reference | **GSI** | Not implemented | Identify dataset; confirm terms | — | Static reference only |
| Forest-fire detections | **NASA FIRMS** (VIIRS on SNPP, NOAA-20, NOAA-21) | Live-verified 12 Nov 2026; key in `.env`; polled by the worker | — | Free key | Satellite detection only, never ground confirmation; attribution. Inside/outside Uttarakhand decided by OSM state borders (see DECISIONS.md) |
| News discovery | **GDELT GKG 2.1 files** (English + translated, every 15 min) | Live-verified 16 Nov 2026; polled by the worker every 15 min | — | Free, no key, no rate limit | Discovery only; cite GDELT and the original publisher; always reviewed |
| Earthquakes | **USGS** (past-day M2.5+ GeoJSON feed) | Live-verified 6 Nov 2026; polled by the worker | — | Free, no key | Public domain, credit USGS; within 300 km of Uttarakhand; not India's official authority, so always reviewed. NCS (India) is the official source, terms to check |
| State + district boundaries, facilities, gazetteer | **OpenStreetMap (Geofabrik Central Zone)** | Boundaries (13 Nov) and facilities + places (16 Nov) imported into the dev DB | Refresh the extract now and then | Free | ODbL: attribution + share-alike on the database. Approximate, not Survey of India lines |
| Routing | **OSRM 6.0.0** (self-hosted, car profile) | Running locally since 16 Nov 2026; `/v1/routes` live-tested | Rebuild data when the OSM extract is refreshed | Free (runs locally) | BSD-2 software; OSM attribution |
| Web push | **Firebase Cloud Messaging** | Records only (`not_sent_channel_disabled`) | Approval to create Firebase project | Free messaging | Organisation-owned project |
| — | OpenWeather, Google Maps, NewsData.io, MSG91, HF inference | Not implemented | Out of scope (paid/billing) | Paid | — |
| — | Open-Meteo | Not used | Free tier is non-commercial only | — | — |

## NASA FIRMS notes

- The download area is a rough rectangle that also covers parts of UP, Haryana, Himachal and
  Nepal (many farm fires in Oct-Nov). Each detection gets the nearest district headquarters and
  its distance as a hint (`place_text`), and the review reason `satellite_border_unchecked`.
  When OSM boundaries are loaded, the pipeline drops that reason for points clearly inside or
  clearly outside Uttarakhand; points within `max(1 km, pixel size)` of the state line keep it.
  Decided 13 Nov 2026 (MVP): fires clearly inside still get a moderator check
  (`satellite_needs_confirmation`; `SATELLITE_INSIDE_REVIEW=false` turns that off later), and
  fires clearly outside are stored with no review task and are never displayed.
- One fire lights several pixels and is seen again by the next pass: detections of the same
  source within 1 km and 3 hours are grouped under the first one (`nearby_detection`); only the
  first gets a review task. Text similarity is not used for satellite items (their texts all
  read alike).
- Low-confidence detections (VIIRS `l`, MODIS below 30) get low review priority.
- Errors (rejected key, rate limit, bad product) are explained in one line; the key is part of
  the request URL, so URLs are never logged or shown.

## Enabling a source (after approval)

1. Put the required values in `.env` (for example `FIRMS_MAP_KEY=...`). Never commit them.
2. Add the source id to `SOURCES_ENABLED`, e.g. `SOURCES_ENABLED=nasa_firms`.
3. Run once: `uv run cheqworld run-connector nasa_firms` and inspect the events.
4. When the output is confirmed correct:
   `POST /v1/sources/nasa_firms/mark-verified {"evidence": "..."}`.
5. Only once reuse/display terms are confirmed **in writing**, add it to
   `SOURCES_USE_PERMITTED`. Until then its items are stored and reviewable but not shown
   publicly.
6. Optionally set `SCHEDULER_ENABLED=true` for periodic polling. Polling is done by the
   background worker (`uv run cheqworld worker`), never by the API.

## OpenStreetMap boundaries

Uttarakhand is in Geofabrik's **Central Zone** extract (not "Northern Zone"). Steps used:

```bash
cd ../Local-Tools/map-data
curl -LO https://download.geofabrik.de/asia/india/central-zone-latest.osm.pbf   # + .md5 check
osmium extract -b 77.2,28.4,81.4,31.8 --strategy=smart -S types=multipolygon,boundary \
  --set-bounds -o uttarakhand.osm.pbf central-zone-latest.osm.pbf
rm central-zone-latest.osm.pbf     # the clipped file is all we need (also used by OSRM)
osmium fileinfo -e -g data.timestamp.last uttarakhand.osm.pbf   # -> --data-as-of
osmium tags-filter -O -o boundaries.osm.pbf uttarakhand.osm.pbf r/boundary=administrative
osmium export -f geojsonseq -u type_id --geometry-types=polygon -O \
  -o boundaries.geojsonseq boundaries.osm.pbf
cd ../../Project-Code
uv run cheqworld import-boundaries ../Local-Tools/map-data/boundaries.geojsonseq \
  --data-as-of 2026-11-12T21:13:18+00:00
```

The import replaces all stored boundaries in one transaction and refuses a file without the
Uttarakhand state (`IN-UK`). The clip contains Uttarakhand, Uttar Pradesh and their districts;
Himachal and Nepal are not in the Central Zone file (not needed for inside/outside checks).

## OpenStreetMap facilities and place names (gazetteer)

Imported into `cheqworld_dev` on 16 Nov 2026 (after the boundaries, which it needs):

```bash
cd ../Local-Tools/map-data
osmium tags-filter -O uttarakhand.osm.pbf \
  nwr/amenity=hospital,clinic,doctors,police,fire_station,pharmacy \
  nwr/healthcare=hospital,clinic,centre nwr/emergency=shelter,assembly_point \
  nwr/social_facility=shelter n/place=city,town,village,hamlet,suburb,locality \
  -o facilities-places.osm.pbf
osmium export -O --add-unique-id=type_id -f geojson facilities-places.osm.pbf \
  -o facilities-places.geojson
cd ../../Project-Code
uv run cheqworld import-geojson ../Local-Tools/map-data/facilities-places.geojson \
  --data-as-of 2026-11-12T21:13:18+00:00
```

Result: 3,109 facilities (1,003 hospitals, 1,934 clinics/health centres, 80 police, 80
pharmacies, 11 fire stations, 1 shelter) and 14,527 named places; 1,153 places outside
Uttarakhand skipped; district filled from the boundary polygons for 14,274 (the rest lie in the
2 km border margin). About 50 s. Re-running updates by OSM id.

Rules: facilities are kept for the whole extract box (the nearest hospital can be across the
border); places only inside Uttarakhand + 2 km, so a same-named village in Uttar Pradesh is never
matched to a report.

**Re-imported 16 Dec 2026 from the bigger routing map (R1/R2/R4, approved by Omar):** landmarks
and towns outside Uttarakhand for place search. Kinds come from `config/places.yaml`
(`landmark_kinds`, `outside_kinds`, `search_box`); these rows have `places.search_only = true`
(migration 0015): found by `GET /v1/places/search`, never used to place a report or to name an
alert. The import also drops osmium's outline copy of a closed way (`w<id>` next to its area
`a<2*id>`; 102 hospitals/clinics had been stored twice) and removes stored outline copies.

```bash
cd ../Local-Tools/map-data
osmium tags-filter -O north-region.osm.pbf \
  nwr/amenity=hospital,clinic,doctors,police,fire_station,pharmacy \
  nwr/healthcare=hospital,clinic,centre nwr/emergency=shelter,assembly_point \
  nwr/social_facility=shelter n/place=city,town,village,hamlet,suburb,locality \
  nwr/amenity=place_of_worship,bus_station nwr/natural=peak,volcano,glacier,water,saddle,cave_entrance \
  nwr/mountain_pass=yes nwr/railway=station,halt nwr/public_transport=station \
  nwr/aeroway=aerodrome,helipad nwr/leisure=park,garden,nature_reserve \
  nwr/boundary=national_park,protected_area nwr/tourism=attraction,viewpoint,museum,camp_site,zoo \
  nwr/waterway=dam,weir,waterfall nwr/historic=monument,memorial,fort,castle,ruins,archaeological_site \
  nwr/place=square -o places-20261216.osm.pbf
osmium export -O --add-unique-id=type_id -f geojson places-20261216.osm.pbf -o places-20261216.geojson
cd ../../Project-Code
uv run cheqworld import-geojson ../Local-Tools/map-data/places-20261216.geojson \
  --data-as-of 2026-12-15T21:05:48+00:00
``` Coverage is thin in the high hills (e.g. 3 hospitals/police within 20 km of
Joshimath) and in the plains districts (Haridwar 94, Udham Singh Nagar 61 places): an OSM data
gap, not a bug. Facility details (phone, beds, opening) are unverified.

## GDELT news files

Since 16 Nov 2026 the connector reads GDELT's raw **GKG 2.1** files instead of the DOC 2.0
search API (which answered HTTP 429 "one request every 5 seconds" from this Mac). Every 15 min
GDELT publishes one English file (~2.7 MB zipped) and one "translation" file (~4.4 MB; articles
in 65 languages incl. Hindi). Index files: `https://data.gdeltproject.org/gdeltv2/lastupdate.txt`
and `lastupdate-translation.txt` (size, MD5 and URL of the newest files).

- Each poll reads both indexes, then each GKG file of the last hour not read before
  (remembered in `http_cache` after its items are stored). The newest file's MD5 is checked.
- Uttarakhand = GDELT location code `IN39` ("Uttaranchal"); its locations are kept in
  `extra.gdelt_uttarakhand_locations` for moderators (GDELT geocoding is approximate).
- Only headlines naming an Uttarakhand place **and** a hazard are kept (`is_relevant`), about
  1 in 7,600 articles in the first live hour. Hindi headlines arrive as HTML entities and are
  decoded.
- Data use: GDELT is free and open for any use with citation. Download volume while the
  worker runs: about 7 MB per 15 min (~650 MB per day).

## Routing map (since 16 Dec 2026: Uttarakhand + Delhi / Chandigarh / western UP)

R4, approved by Omar 16 Dec 2026 (trips from outside Uttarakhand). Geofabrik
`asia/india/northern-zone` (226 MB) + `central-zone` (353 MB), downloaded 16 Dec 2026 (data to
2026-12-15, MD5 checked), merged and cut to the box 76.5-81.4 E, 28.0-31.9 N:

```bash
cd ../Local-Tools/map-data
osmium merge -O download-20261216/northern-zone-latest.osm.pbf \
  download-20261216/central-zone-latest.osm.pbf -o download-20261216/merged.osm.pbf
osmium extract -O -b 76.5,28.0,81.4,31.9 --set-bounds download-20261216/merged.osm.pbf \
  -o north-region.osm.pbf          # 134 MB
```

Covers Delhi, Gurugram, Noida, Chandigarh, Ambala, Shimla, Saharanpur, Meerut, Moradabad,
Bareilly and all of Uttarakhand. OSRM and Valhalla are built from `north-region.osm.pbf` (OSRM
files `region.osrm*`). The old Uttarakhand-only builds are kept in
`Local-Tools/backups/*-uttarakhand-20261216/`. Hazards are still only known inside Uttarakhand.

## OSRM

Built and started 16 Nov 2026 (approved by Omar). Image `ghcr.io/project-osrm/osrm-backend:v6.0.0`,
pinned by digest in `docker-compose.yml` (native arm64). Car profile, MLD algorithm. Input:
`Local-Tools/map-data/uttarakhand.osm.pbf` (bbox 77.2-81.4 E, 28.4-31.8 N, OSM data to
2026-11-12). Build takes about 20 s and 2.6 GB RAM peak; the routing files are 812 MB; the
running server uses about 550 MB RAM.

Rebuild (only when the OSM extract is refreshed):

```bash
cd ../Local-Tools/osrm && rm -f region.osrm*
cp ../map-data/north-region.osm.pbf region.osm.pbf
I=ghcr.io/project-osrm/osrm-backend:v6.0.0
docker run --rm -v "$PWD:/data" $I osrm-extract -p /opt/car.lua /data/region.osm.pbf
docker run --rm -v "$PWD:/data" $I osrm-partition /data/region.osrm
docker run --rm -v "$PWD:/data" $I osrm-customize /data/region.osrm
rm region.osm.pbf        # the copy is not needed after the build
# 16 Dec 2026 (region map, 134 MB): extract 47 s, peak 1.8 GB RAM
```

Run: `docker compose --profile routing up -d osrm` (stop: `docker compose stop osrm`).
`.env`: `OSRM_URL=http://127.0.0.1:5001`.

Behaviour of `POST /v1/routes`:
- OSRM moves each point to the nearest road. More than 1 km away: a warning in `warnings`.
  More than 25 km away (`MAX_SNAP_M`): HTTP 422 "outside the routing map area" (without this a
  point in Mumbai was snapped 1,132 km into Uttarakhand and got a route).
- No road connection (`NoRoute`/`NoSegment`): HTTP 422. OSRM not configured or down: HTTP 503.
- Durations come from road type and speed limits and are too short in the hills (live check:
  Dehradun to Gaurikund 269 km, OSRM 4.9 h vs about 7-8 h in reality). The notice says so.

Routes never claim safety. They flag known hazards within `ROUTE_HAZARD_BUFFER_M` and show
source freshness.

## Valhalla (journey planner, 2 Dec 2026)

Approved by Omar 2 Dec 2026 (journey planner, approach B). Free, open-source routing engine in
Docker next to OSRM. Unlike OSRM it takes `exclude_polygons` per request, so a suggested route can
go around a reported landslide. Image `ghcr.io/valhalla/valhalla-scripted`, pinned by version and
digest in `docker-compose.yml`, profile `routing`, port `127.0.0.1:8002`. Input: the same
`Local-Tools/map-data/north-region.osm.pbf` as OSRM (Uttarakhand-only until 16 Dec 2026).

Build the road data once (and again only when the OSM extract is refreshed):

```bash
mkdir -p ../Local-Tools/valhalla && cp ../Local-Tools/map-data/north-region.osm.pbf ../Local-Tools/valhalla/
docker compose --profile routing up -d valhalla     # first start builds valhalla_tiles.tar (minutes)
docker logs -f cheqworld-valhalla                   # wait for the service to start
curl -s http://127.0.0.1:8002/status                # answers when ready
```

Then raise the limit on avoid areas in `../Local-Tools/valhalla/valhalla.json`:
`service_limits.max_exclude_polygons_length` = `max_exclude_perimeter_m` from
`config/routing.yaml` (default 200000), and restart: `docker compose restart valhalla`.
`.env`: `VALHALLA_URL=http://127.0.0.1:8002`. `cheqworld demo start/check/stop` handle it.

Behaviour of `POST /v1/journeys` (rules in `config/routing.yaml`):
- Hazards = the public map's items. Road-blocking categories from reports (confirmed and
  UNVERIFIED) are areas to go around (500 m + 1 km for the public rounding); everything else,
  and every official warning, satellite fire, earthquake and news item, is only listed.
- Step-down: around confirmed + UNVERIFIED -> around confirmed only -> `no_way_around`. The
  fastest direct road is always returned too. Areas holding the start or end are not excluded.
- `VALHALLA_URL` empty or Valhalla down: OSRM routes with hazards listed (`engine: "osrm"`).
- Times: engine time x 1.3-1.8 in hill districts, 1.0-1.2 elsewhere, shown as a range.


## Added 11 Dec 2026 (from the TraQint comparison)

Every source now names its licence in `config/sources.yaml`; `gated` / `non_commercial` ones also
need their id in `SOURCES_TERMS_ACCEPTED` before they are fetched.

| Source id | Endpoint | Licence | Key | Poll | Notes |
|---|---|---|---|---|---|
| `emsc_earthquakes` | `seismicportal.eu/fdsnws/event/1/query` (JSON, 300 km, M2.5+, last day) | attribution | none | 15 min | 204 = no quakes; same quake as USGS = one pin |
| `gdacs` | `gdacs.org/gdacsapi/api/events/geteventlist/SEARCH` (FL, TC, VO, DR, WF; 7 days) | gated | none | 60 min | current events within 300 km only; waits up to 90 s for the answer (gdacs.org is often slow; other feeds 20 s) |
| `open_meteo_forecast` | `api.open-meteo.com/v1/forecast` (26 points in one call, hourly rain/snow/gusts, 4 days) | non_commercial | none | 3 h | free tier 10,000 calls/day; non-commercial only |
| `open_meteo_flood` | `flood-api.open-meteo.com/v1/flood` (14 river points, 30 past + 7 days) | non_commercial | none | 6 h | GloFAS (Copernicus, CC BY 4.0) |

| `imd_district_warning` (14 Dec 2026) | `reactjs.imd.gov.in/geoserver/imd/wms` GetFeatureInfo, layer `imd:Warnings_StateDistrict_Merged`, one point per district (13 requests, 0.3 s apart) | gated | none | 60 min | IMD's public map server, NOT a documented API (official `api.imd.gov.in` needs IP whitelisting). Codes + colours from IMD's API reference, in `config/imd.yaml`. One item per district and issue in our own words; newest issue replaces the older (CAP chain per district); all-clear removes it. Read wait 60 s |

Checked live on 11 Dec 2026 (one call each): all answered HTTP 200. IMD warnings: one call on
14 Dec 2026, HTTP 200 in 0.5 s (Dehradun Yellow: cold wave, ground frost, fog). Free sources that need a
sign-up first (not added, ask Omar): NASA Earthdata (IMERG satellite rain), OpenAQ (air), TomTom /
HERE (traffic), World News API. MET Norway (open) needs a User-Agent with contact details.
