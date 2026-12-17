# Project status – what exists, where to see it, what comes next

State on **26 Nov 2026** (`main`, 1000 automatic tests passing). Kept up to date after every
merged step. Product: *Uttarakhand Safety Intelligence* MVP backend (working code name
`cheqworld`; the final product name is not decided yet). MVP target: **26 Jan 2027**.

## Where to see everything (backend running: `uv run cheqworld demo start`)

Port 8000 is the default. The owner's Mac runs the demo on **8010** (`DEMO_API_PORT=8010`), e.g.
http://127.0.0.1:8010/demo.

| What | Where | Who |
|---|---|---|
| API reference, try every call (Swagger) | http://127.0.0.1:8000/docs (log in with `POST /v1/auth/login`, then **Authorize**) | everyone |
| Machine-readable API spec | [openapi.json](openapi.json) (`uv run cheqworld export-openapi`) | frontend |
| Moderator page (phone-first) | http://127.0.0.1:8000/moderator | moderators |
| Demo page (public map + "Behind the scenes"; since 16 Dec 2026 full-width dark map, summary strip, affected areas) | http://127.0.0.1:8000/demo | demos |
| Live health page | http://127.0.0.1:8000/monitor (admin login) | backend owner |
| Health checks | `GET /health` (up), `GET /health/ready` (database + migrations) | ops / frontend |
| Command-line health check | `uv run cheqworld demo check` | backend |
| Frontend integration guide | [FRONTEND_GUIDE.md](FRONTEND_GUIDE.md) | frontend |
| Demo walk-through (10 minutes) | [DEMO_SCRIPT.md](DEMO_SCRIPT.md), commands in [DEMO.md](DEMO.md) | demos |
| Set up your own copy | [TEAMMATE_SETUP.md](TEAMMATE_SETUP.md) | backend teammates |
| How data moves | [DATA_FLOW.md](DATA_FLOW.md) | everyone |
| Every route, roles, examples | [API.md](API.md) | backend |
| Data sources and permissions | [PROVIDERS.md](PROVIDERS.md) | backend |
| AI models and their limits | [MODELS.md](MODELS.md) | backend |
| Every approved decision (with date) | [DECISIONS.md](DECISIONS.md) | everyone |
| Design notes and build plans per feature | [superpowers/specs](superpowers/specs), [superpowers/plans](superpowers/plans) | backend |

From another laptop on the same Wi-Fi, replace `127.0.0.1` with the backend owner's Wi-Fi
address (ask the owner; `DEMO_WIFI_ACCESS=true`). The frontend team uses that shared backend.

**Status words:** *done* = works with the defaults; *built, off* = works, switched off by
default in `.env.example` (the owner's demo may switch it on). Owner's demo settings: real
data only (`MOCK_MODE=false`), SACHET/NASA/USGS shown (`SOURCES_USE_PERMITTED`), reports
shown at once (`UNVERIFIED_DISPLAY_ENABLED=true`), all AI helpers on.

## Features (done = merged on `main`, with tests)

### Data coming in
| Feature | Status | Where |
|---|---|---|
| Community reports: text, photo, voice, video, PDF/Word/txt; status check | done | `POST /v1/reports`, `GET /v1/reports/{id}` |
| Safe intake: per-sender limits, file content checks, block sender, 30-day sender codes | done | `POST /v1/reports`, `…/block-sender` |
| NDMA SACHET official warnings (CAP, every 10 min) | done; shown publicly only when `sachet` is in `SOURCES_USE_PERMITTED` (NDMA permission pending) | `/v1/alerts` (`official_warning`) |
| NASA FIRMS satellite fires (every 60 min; need a moderator inside Uttarakhand) | done | moderator **On the map** tab (API item) |
| USGS earthquakes (every 15 min; reach the public only after a moderator) | done | moderator queue |
| GDELT news, English + Hindi (every 15 min, background) | done | moderator **On the map** tab (API item) |
| OpenStreetMap: district boundaries, places, facilities | done | `seed-data/osm/`, `/v1/geo/resolve`, `/v1/facilities/nearby` |
| IMD, USDMA, PWD | missing | need permission / no feed (see PROVIDERS.md) |

### Understanding reports
| Feature | Status | Where |
|---|---|---|
| Text from PDFs and Word files | done | event detail `analysis_text` |
| Text from photos and scanned pages (OCR) | built (`OCR_ENABLED`; needs Tesseract + `download-models`) | event detail `analysis_text` |
| Voice notes and video sound to text (Whisper; up to 10 min, hazard word list since 15 Dec 2026) | built, off (`STT_ENABLED`, needs `download-models`) | event detail |
| Photo GPS + time hints (EXIF), iPhone .heic photos | built 15 Dec 2026 | moderator cards (reasons), event detail |
| Picture understanding: the scene in photos and video frames (SigLIP 2; landslide, flood, heavy rain, fire, snow, avalanche) | built 15 Dec 2026, off (`PICTURE_MODEL_ENABLED`, needs `download-models`) | moderator cards (chip "Picture AI"), `cheqworld eval-pictures` |
| Language (Hindi / English / Hinglish), timing PRE/LIVE/POST/UNCLEAR | done | event detail |
| Hazard category: keyword rules (EN + Hinglish + Hindi) | done | 17 categories + "other", 8 topics (`config/taxonomy.yaml`) |
| Hazard category AI suggestion (mDeBERTa) | built, off (`CATEGORY_MODEL_ENABLED`, needs `download-models`) | event `categories[].method = model` |
| Place + border check (GPS, feed area, place names) | done | event `location` |
| Duplicates and "possibly the same event" | done | event `duplicate`, `possible_same_events` |
| Report filter: abuse, threats, rumours, community blame HELD; sensitive words FLAGGED | done | `config/screening.yaml` |
| Structured details (how many hurt, help needed), translation | not in MVP yet | – |

### Checking and publishing (moderator)
| Feature | Status | Where |
|---|---|---|
| Staff logins (admin / moderator), lockout, password change | done | `/v1/auth/*`, `/v1/staff` |
| Review queue: urgent, flagged, held, bundles, background (news + satellite, closed after 48 h), anything waiting > 48 h closed (not held, not a warning still in force; 15 Dec), reopen | done | `/v1/review/tasks`, moderator page |
| Event detail, original files, "Behind the scenes" trace, sender history | done | `/v1/events/*`, `/v1/reports/{id}/trace` |
| Reports shown at once as UNVERIFIED, grouped per event | built, off (`UNVERIFIED_DISPLAY_ENABLED`; on in the demo; legal check before public use) | `/v1/alerts` (`unverified_report`) |
| One-tap **Confirm** (group) / **Confirm and publish** (one task incl. fires, quakes, news) with reason chip | done (26 Nov) | moderator page; `…/confirm` |
| Reject with reason, hide/show reporter's words, release held report | done | moderator page |
| Incident lifecycle: preliminary → verified → updated / corrected / resolved / retracted; publish / unpublish; public updates | done | `/v1/incidents/*` |
| Audit trail of every action | done | `GET /v1/audit` |
| Fast UNVERIFIED push alerts with CONFIRMED / CANCELLED follow-up; low-priority noise closed after 6 h | built, **off** | `FAST_ALERTS_ENABLED` |
| Moderator hint chips (official warning, fire/quake nearby, news, N people, sender history) | done on branch `feature/moderator-hints` | cards, `hints` in the queue API |
| "Needs me now": one ranked list with reasons and points (default tab; since 16 Dec 2026 the page has 4 tabs: **Non-verified alerts** (was To check), **Verified alerts**, On the map, Closed, one Topic menu and a Search box. Official warnings, USGS / EMSC quakes and 2-source items are Verified at once; people's reports wait for the moderator) | done on branch | `GET /v1/review/now` |
| Waiting-time warning (amber 30 min, red 2 h; health page critical) | done on branch | `waiting_level` on cards |
| Close old Background items in one tap (6 / 12 / 24 h, reopenable) | done on branch | `/v1/review/background/*` |
| Reporter points and tags (rewards): profile without login, points from decisions, New / Reliable / Trusted / Watch, honest-mistake reject reason | done on branch `feature/rewards` (frontend must send `X-Reporter-Id`) | chip in `hints`, `GET /v1/events/{id}/reporter`, moderator detail |

### For the public
| Feature | Status | Where |
|---|---|---|
| Alerts feed: severity, topic, risk score with reasons, distance, English or Hindi | done | `GET /v1/alerts` |
| Alert page with timeline | done | `GET /v1/alerts/{id}` |
| District risk levels (13 districts) | done | `/v1/risk/districts`, `/v1/risk/point` |
| Nearby help (hospital, police, fire, shelter, pharmacy) | done | `/v1/facilities/nearby` |
| Routes with hazards near the route | done, **on hold** | `POST /v1/routes` (needs OSRM) |
| Journey planner covers every place (16 Dec 2026): landmarks in place search (temples, lakes, peaks, stations, airports...; search only), the same place once, walking part of treks (Kedarnath from Gaurikund), trips from Delhi / Chandigarh / western UP (bigger road map) | done | `/demo` Plan a journey, `GET /v1/places/search`, `POST /v1/journeys` (`walks`) |
| Journey planner: travel modes car / bike / walk and two routes – Fastest + Fewest known hazards (scored by kind, severity, road blocks, district warnings); thin lines with A / B points on /demo (16 Dec 2026) | done | `/demo` Plan a journey, `POST /v1/journeys` (`mode`, `fewest_hazards`, `hazards_count`) |
| Push notifications (website, per district) | built, **off** until going online | `/v1/push/subscriptions` |
| Citizen accounts / login | not started | planned: Supabase Auth, owner not decided |

### Safety, privacy, running
| Feature | Status | Where |
|---|---|---|
| No exact reporter location in public (~1 km), no public photos, phone numbers/links removed | done | – |
| Rule: no alert ≠ safe; source freshness on every list | done | `notice`, `GET /v1/sources` |
| Feeds polled by the background worker; run one feed by hand | done | `SCHEDULER_ENABLED`, `POST /v1/sources/{id}/run`, `…/mark-verified` |
| Model register and readiness | done | `GET /v1/models`, `config/model_register.yaml` |
| Browser access for the frontend's site (CORS) | done | `CORS_ORIGINS` (exact addresses, never `*`) |
| One-command demo + health check, live health page | done | `cheqworld demo …`, `/monitor`, `GET /v1/admin/monitor` |
| Teammate setup (`cheqworld setup`, `download-models`) | done (26 Nov) | TEAMMATE_SETUP.md |
| Wi-Fi access for the team (`DEMO_WIFI_ACCESS`) | done (26 Nov) | DEMO.md |
| Going online (server, https, backups) | step 10, Jan 2027 | – |

## Rules every change follows
- **A source never verifies anything by itself**; only a moderator does (official-warning
  matches and reporter tags are hints only).
- **Only present and future calamities are shown**; past events feed history/prediction only.
- Community reports always go through review; official/satellite items are shown only for
  sources whose reuse is confirmed in writing (`SOURCES_USE_PERMITTED`).
- Free services only until the MVP is approved (₹0). No secrets in Git.
- Every change: design note → plan → tests first → full test suite → fresh review → merge.

## Roadmap (agreed order, team split of 23 Nov 2026)
1. **Now:** reporter rewards are built on branch `feature/rewards` (on top of the moderator items
   1-4 of `feature/moderator-hints`); both are merged into `main` when the MVP code is ready.
   The frontend adds the `X-Reporter-Id` header. Later: the reporter's own "My points" and the
   full profile with login.
2. **Dec 2026:** local moderators; follow up the NDMA permission (public display of SACHET
   warnings); fine-tuning the AI models on reviewed examples (Part F).
3. **Jan 2027:** step 10 going online (hosting choice, https, Supabase plan from the frontend
   team), legal check of fast alerts, IMD access.
- Dropped for now: trip planner, risk outlook (route API stays as is).
- Not decided: who builds citizen accounts and community features.

## Open items (decisions waiting)
- NDMA reply on public display of SACHET warnings (email sent 23 Nov 2026).
- IMD API access request; hosting choice; legal check of fast alerts before going public.
- Final product name (spelling to confirm before visible texts are renamed).
- Response schemas in `openapi.json` (frontend request, after the team demo).
