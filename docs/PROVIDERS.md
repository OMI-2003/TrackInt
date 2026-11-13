# Data sources and providers

Machine-readable register: [`config/sources.yaml`](../config/sources.yaml). Live status:
`GET /v1/sources`.

**Nothing below is live.** A connector is "live verified" only after it has been approved,
configured, run successfully, and recorded with `POST /v1/sources/{id}/mark-verified`.

Pricing, limits and terms are **not yet verified against official pages**. They will be
checked at each provider's approval gate.

| Task | Source | Status in code | Needed before enabling | Cost (free-first) | Conditions |
|---|---|---|---|---|---|
| Official disaster warnings | **NDMA SACHET CAP** (Uttarakhand RSS feed) | Implemented, disabled; mock fixture; Update/Cancel chains and warning areas handled; follows NDMA's integration guide (ETag / If-None-Match, 304, each CAP document downloaded once) | Written confirmation of production polling and redistribution (the guide covers technical use only); one test fetch to confirm the live format | No fee stated in project docs | Attribute NDMA; label as warning |
| Weather warnings/forecasts | **IMD API** | Not implemented | Formal access request; terms, quota, permitted use | To confirm with IMD | Official source |
| State advisories | **USDMA** | Not implemented | Approved data channel; no scraping without permission | — | Reuse terms unconfirmed |
| Road closures | **Uttarakhand PWD** | Not implemented | Official channel and permission | — | Reuse terms unconfirmed |
| River/flood forecasts | **CWC FFS** | Not implemented | Coverage, format, terms | — | — |
| Landslide reference | **GSI** | Not implemented | Identify dataset; confirm terms | — | Static reference only |
| Forest-fire detections | **NASA FIRMS** (VIIRS on SNPP, NOAA-20, NOAA-21) | Implemented; key in `.env`; live test pending | One live test, then mark verified | Free key | Satellite detection only, never ground confirmation; attribution. Every detection is reviewed until real state borders exist (see below) |
| News discovery | **GDELT DOC 2.0** | Implemented, disabled; mock fixture | Approval to connect | Free | Discovery only; cite GDELT; always reviewed |
| Earthquakes | **USGS** (past-day M2.5+ GeoJSON feed) | Implemented, disabled; mock fixture | Approval for the first live fetch | Free, no key | Public domain, credit USGS; within 300 km of Uttarakhand; not India's official authority, so always reviewed. NCS (India) is the official source, terms to check |
| State + district boundaries, facilities, gazetteer | **OpenStreetMap (Geofabrik Central Zone)** | Extract downloaded and clipped (13 Nov 2026); boundary importer implemented | Approval to load into the dev DB | Free | ODbL: attribution + share-alike on the database. Approximate, not Survey of India lines |
| Routing | **OSRM** (self-hosted) | Client implemented | Approval to pull Docker image and build routing data | Free (runs locally) | BSD-2 software; OSM attribution |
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

## OSRM

Planned commands, to run **after approval**:

```bash
# in ../Local-Tools/osrm : place uttarakhand.osm.pbf (clipped extract)
docker run --rm -t -v "$PWD:/data" ghcr.io/project-osrm/osrm-backend:v5.27.1 osrm-extract -p /opt/car.lua /data/uttarakhand.osm.pbf
docker run --rm -t -v "$PWD:/data" ghcr.io/project-osrm/osrm-backend:v5.27.1 osrm-partition /data/uttarakhand.osrm
docker run --rm -t -v "$PWD:/data" ghcr.io/project-osrm/osrm-backend:v5.27.1 osrm-customize /data/uttarakhand.osrm
cd ../../Project-Code && docker compose --profile routing up -d osrm
# .env: OSRM_URL=http://127.0.0.1:5001
```

Routes never claim safety. They flag known hazards within `ROUTE_HAZARD_BUFFER_M` and show
source freshness.
