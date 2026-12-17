# API routes

The live, always-current reference is the OpenAPI UI at `/docs` once the server runs.
For the frontend team: [FRONTEND_GUIDE.md](FRONTEND_GUIDE.md) (flows, real examples, errors, display
rules) and [openapi.json](openapi.json) (exported spec; regenerate with `uv run cheqworld export-openapi`).
Record ids are 32-character hex strings. Responses return `id` (there is no `_id`).
Auth: people log in with `POST /v1/auth/login` and send the returned token as
`Authorization: Bearer <token>` on moderator/admin routes. Scripts may send `X-API-Key: <key>`
instead. Admins can call moderator routes.

## Login and staff accounts

| Method | Path | Who | Purpose |
|---|---|---|---|
| POST | `/v1/auth/login` | anyone | `{username, password}` → `{token, expires_at, user}`. Wrong username or password → 401 (same message for both). 5 wrong passwords in a row lock the account for 15 min → 429 |
| POST | `/v1/auth/logout` | logged in | Ends this login |
| GET | `/v1/auth/me` | logged in | Who is logged in |
| POST | `/v1/auth/change-password` | logged in | `{current_password, new_password}`; ends the person's other logins |
| GET | `/v1/staff` | admin | List accounts (never shows passwords) |
| POST | `/v1/staff` | admin | Add an account `{username, display_name, role, password}` |
| PATCH | `/v1/staff/{username}` | admin | Rename, change role, switch on/off (`is_active`); switching off ends its logins. The last active admin cannot be switched off or demoted |
| POST | `/v1/staff/{username}/reset-password` | admin | Set a new password; ends all its logins |
| POST | `/v1/reports/{report_id}/block-sender` | admin | Block whoever sent this report (`{reason, days?}`, default 7 days). The sender sees the normal "please wait" message |
| DELETE | `/v1/reports/{report_id}/block-sender` | admin | Unblock that sender |

Logins last `SESSION_HOURS` (12). Passwords: 12-256 characters, stored only as scrypt hashes.
Every login, failed login, lock and account change is in the audit log.

## Public (no key) – for the website

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Liveness, version, mock-mode flag |
| GET | `/health/ready` | 200 only if PostgreSQL is reachable, PostGIS present and migrations at head; 503 otherwise. Also shows background-queue counts and a warning when work has waited over 5 minutes (worker not running?) |
| POST | `/v1/reports` | Submit a community report (multipart form); processed in the background. Optional header `X-Reporter-Id` (random ID made once by the app, 16-128 of `A-Z a-z 0-9 - _`; stored only as a keyed hash; a bad one is ignored) for reporter rewards. Safe intake: per sender 5 per 10 min and 30 per day (429 + `Retry-After`), the same report again returns `already_received`, files checked by content and size (photo 15 / voice 20 / document 15 / video 50 MB), 503 for files when the disk is low |
| GET | `/v1/reports/{report_id}` | Processing status of a submitted report (status only) |
| GET | `/v1/alerts?lat=&lon=&min_severity=&topic=&lang=` | Published incidents + API suggestions (`kind: api_suggestion` + `source_kind`, 2 Dec 2026) + UNVERIFIED groups (Part A), **with source freshness and coverage notice**. Every item has `verification` (verified / unverified), `verified_by` (official_source / two_sources / moderator / null) and `corroborated_by` (16 Dec 2026). Every item has `severity` {level, source}, `risk` {score 0-100, band, band_name, reasons with points}, `topic` {id, name}, `distance_m`, `affected_area` (15 Dec 2026: {type: districts, districts} or {type: circle, radius_m}). `min_severity=high` = the "Alerts" tab; `lat`+`lon` sort nearest first; `lang=en|hi` one language (absent: texts as before) |
| GET | `/v1/map/coverage` | The covered area for the map (1 Dec 2026): Uttarakhand border `state` {name, name_hi, bbox [w,s,e,n], geometry} and its `districts` (EN/HI names) as simplified GeoJSON — the same OpenStreetMap lines the backend checks reports against; `border_margin_m` (1000), `notice` {en, hi}, `attribution`, `licence`. `state` null when no boundaries are loaded |
| GET | `/v1/conditions` | Forecast advisories (11 Dec 2026): `?lang=en\|hi&district=`. Open-Meteo rain / snow / gusts and GloFAS river discharge turned into `watch` / `warning` by `config/conditions.yaml` rules; each advisory has `hazard`, `level`, `title`, `detail` (number + threshold + time), `place_name`, `district`, `location`, `window_start/end`, `source_id`, `is_mock`; plus `sources` (shown / stale / attribution), `summary`, `notice` (never "safe"). Only sources in SOURCES_USE_PERMITTED (or mock data in MOCK_MODE) |
| GET | `/v1/categories` | Every category (id, topic, names EN/HI, default `level`) and the 8 topics; `max_per_item` 4 (1 Dec 2026). Items may have several `categories`, the first (most serious) leads; `/v1/alerts?topic=` matches any of them |
| GET | `/v1/alerts/{id}` | One public item (any kind) with `description` and a public timeline; 404 unknown, 410 no longer shown; a confirmed group's id opens its incident (`replaced_by`) |
| GET | `/v1/sources` | Status/freshness of every data source |
| GET | `/v1/facilities/nearby?lat=&lon=&kinds=&radius_m=&limit=` | Nearby help (hospital, clinic, police, fire_station, shelter, pharmacy, assembly_point) |
| GET | `/v1/geo/resolve?q=` | Place-name lookup in the gazetteer (returns all candidates; flags ambiguity) |
| POST | `/v1/routes` | Route + known hazards near route (503 until OSRM is configured) |
| GET | `/v1/places/search?q=&limit=` | Journey planner: villages, towns, facilities and (16 Dec 2026) landmarks (temples, lakes, peaks, stations, airports...) plus towns/stations outside Uttarakhand (Delhi, Chandigarh...) by English / Hindi / slightly misspelt name (offline, our OSM data); the same place once |
| POST | `/v1/journeys` | Journey planner: `mode` car / bike / walk; the FASTEST route + the route with the FEWEST KNOWN HAZARDS (one route when they are the same; never called safe). Valhalla; car/bike fall back to OSRM (hazards only listed); `walks` = the walking part of a trek (16 Dec 2026) |

### `POST /v1/reports` form fields

| Field | Required | Notes |
|---|---|---|
| `report_type` | yes | `text`, `photo`, `voice`, `video`, `document` |
| `text` | for `text` | caption/description for others; ≤ 10,000 chars |
| `file` | for non-text | photo: jpg/png/webp/heic · voice: mp3/m4a/wav/ogg/opus/aac/amr · video: mp4/mov/3gp/webm · document: pdf/docx/txt/jpg/png; ≤ `MAX_UPLOAD_MB` |
| `lat`, `lon`, `accuracy_m` | no | both or neither |
| `place_text` | no | place name as typed |
| `event_time` | no | ISO-8601; if no timezone given, Asia/Kolkata is assumed and flagged |
| `timing_hint` | no | reporter's choice: `PRE` / `LIVE` / `POST` / `UNCLEAR` |
| `language_hint` | no | e.g. `hi`, `en` |

Example:

```bash
curl -X POST http://127.0.0.1:8000/v1/reports \
  -F report_type=text -F "text=Landslide near Joshimath, road blocked" -F timing_hint=LIVE
```

Response `202`: `report_id`, `status` (`received`), message. The original is stored and queued at
once; the background worker (`work_queue`) then processes it, so a moderator sees it only after
the worker has run. Check progress with `GET /v1/reports/{report_id}`: `received` → `processing`
→ `processed` (or `failed`, in which case the original is kept for moderators).

## Moderator (`X-API-Key`, role moderator or admin)

| Method | Path | Purpose |
|---|---|---|
| GET | `/v1/events?timing=&review_required=&source_id=&category=` | Normalised events |
| GET | `/v1/events/{id}` | Event + untouched original raw item |
| GET | `/v1/events/{id}/media/{index}` | Download original evidence file |
| GET | `/v1/review/tasks?status=pending&held=&flagged=&background=` | Review queue (urgent first, then flagged, then by priority); `held=only\|exclude` for reports held by the report filter (`held_*` reasons), `flagged=only\|exclude` for flagged ones (`flag_*`, shown but please check), `background=only\|exclude` for news and satellite items (closed automatically after 48 h). `order=newest_decided` (15 Dec 2026, with `status=done`): latest decisions first (moderator page Closed tab). Every card has `hints` (26 Nov 2026, help only; see FRONTEND_GUIDE 4.2) |
| GET | `/v1/reports/{report_id}/trace` | "Behind the scenes" (moderator): each step the backend took with the report and its result; `processing: true` while waiting for the worker |
| GET | `/v1/events/{event_id}/sender` | Sender history (admin): reports in 30 days, rejected by reason, confirmed, held now, blocked; never the address |
| GET | `/v1/events/{event_id}/reporter` | Reporter profile (moderator, 30 Nov 2026; help only): points, tag, counts and the latest 50 reports with decision and points; 404 without a reporter ID; never the ID or its hash |
| POST | `/v1/review/tasks/{id}/release` | Release a held report: shown as UNVERIFIED (no confirmation, no push); 409 if not held |
| POST | `/v1/review/tasks/{id}/claim` | Claim a task |
| POST | `/v1/review/tasks/{id}/decision` | `create_incident` / `link_to_incident` / `acknowledge` / `reject` / `needs_info` (+ `timing_override`, `confirmed_categories`, `location_lat/lon`, `title`, `notes`, `stance`; Part A: `severity`, `summary`; 20 Nov: `reject_reason` = fake / abusive / not_true (30 Nov: honest mistake, 0 points) / outside_area / old / duplicate / other, reject only) |
| GET | `/v1/incidents?state=&published=` | Incidents |
| GET | `/v1/incidents/{id}` | Incident with evidence and full state history |
| POST | `/v1/incidents/{id}/evidence` | Link another event (`supports` / `contradicts` / `context`) |
| POST | `/v1/incidents/{id}/transition` | Lifecycle change; `verified` needs `verification_basis` + ≥1 evidence |
| POST | `/v1/incidents/{id}/publish` | Show in public alerts with the state label; 409 for a past event (timing POST: only current or expected events are public, 30 Nov 2026) |
| POST | `/v1/incidents/{id}/unpublish` | Remove from public alerts (reason required) |
| GET | `/v1/review/live` | Alerts live on the public map (1 Dec 2026): `last_activity_at`, `ends_at` (ends by itself after `confirmed_alerts.end_after_hours_without_activity`, 24 h), `group_id`, `report_count`; end one with `transition` to `resolved` (over) or `retracted` (taken down) |
| POST | `/v1/review/unverified/{id}/categories` | Correct an UNVERIFIED alert's categories before confirming (1-4 ids, 422 otherwise; 409 once confirmed/cancelled); the public item follows; no push (1 Dec 2026). Review lists carry `categories` + `model_pick` (the AI model's own first pick) + `picture_pick` (what the picture AI saw in the photo / video, 15 Dec 2026); confirm `categories` checked the same way; `POST /v1/incidents/{id}/details` takes `categories` |
| GET | `/v1/review/suggestions` | API suggestions (2 Dec 2026): API items on the public map (or why not), last 24 h (official warnings while in force), shown first; with `verified`, `verified_by`, `corroborated_by` (16 Dec 2026) |
| POST | `/v1/review/suggestions/{event_id}/confirm` \| `/take-down` \| `/update` | Confirm (Verified incident replaces the pin; a review task is made first if missing), take down (`reason`, off the map at once), update (`title`, `summary`, `severity`, `categories`; stays a suggestion) |
| – | waiting time | Queue cards, groups and Now items carry `waiting_minutes` + `waiting_level` (ok / amber ≥ 30 min / red ≥ 2 h; 26 Nov 2026) |
| GET | `/v1/review/background/options` | Kinds (news, satellite) and hours (6, 12, 24) for closing old Background items |
| POST | `/v1/review/background/close` | `{kinds, older_than_hours, dry_run}` → `{count}`; closes pending old Background items as `acknowledge` (reopenable, audited `review.bulk_closed`) |
| GET | `/v1/review/now` | Needs me now: one list, most urgent first (groups + tasks, not Background; held ranked lower), each with `score`, `reasons` (points) and the usual card (26 Nov 2026, help only) |
| GET | `/v1/review/unverified?status=active\|expired\|all` | UNVERIFIED groups with their reports (Part A); active groups carry `hints` from their first report |
| POST | `/v1/review/unverified/{id}/confirm` | ONE call: incident (or the one a report is linked to) → Verified with the reason chip (`basis`: saw_myself / called_officials / official_warning / several_reports; `note` private) → published → CONFIRMED push if it was pushed. 409 if already confirmed/cancelled, timing UNCLEAR without `timing`, or `timing` POST (a past event; 30 Nov 2026). An incident a report is linked to is reused only if it is not over; otherwise the open reports make a new one |
| POST | `/v1/review/unverified/{id}/reject` | Reject every open report of the group (`reason` required, optional `reject_reason` as for one decision); CANCELLED push only if it was pushed |
| POST | `/v1/review/unverified/{id}/hide-text`, `/show-text` | Hide/show the reporter's (cleaned) words; the title stays |
| POST | `/v1/incidents/{id}/updates` | Public update line on the timeline (`text`, optional `text_hi`) |
| POST | `/v1/incidents/{id}/details` | Change `severity` and/or public `summary` |
| GET | `/v1/models` | Model register and readiness |

## Admin (`X-API-Key`, role admin)

| Method | Path | Purpose |
|---|---|---|
| POST | `/v1/sources/{id}/run?mock=true` | Run a connector once (mock needs `MOCK_MODE=true`) |
| POST | `/v1/sources/{id}/mark-verified` | Record how a live connection was manually checked |
| GET | `/v1/audit?target_id=` | Append-only audit trail |

## Moderator walkthrough (mock)

1. `GET /v1/review/tasks`, then pick a task id.
2. `POST /v1/review/tasks/{id}/claim`.
3. `POST /v1/review/tasks/{id}/decision` with
   `{"decision":"create_incident","timing_override":"LIVE","confirmed_categories":["landslide"],"notes":"Matches 2 reports"}`.
4. `POST /v1/incidents/{incident_id}/publish`. It now appears in `GET /v1/alerts` labelled
   "Preliminary".
5. Later: `POST /v1/incidents/{id}/transition` with `{"to_state":"verified","reason":"...","verification_basis":"Called district control room ..."}`.


Pages (not in the API reference): `/demo`, `/moderator`, `/monitor`, and `/flow` (11 Dec 2026, full flow check with real calls). Every request: 429 above RATE_LIMIT_PER_MINUTE per address (not `/health`), 413 above MAX_REQUEST_MB.
