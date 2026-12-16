# Local demo - one-page checklist

Shows the whole backend working on this Mac, using sample data marked **MOCK**. It runs only on
this computer: the API listens on `127.0.0.1`, so other computers cannot reach it. To show your
team, use your own screen.

All commands are run in Terminal, inside `Project-Code/`, after this line:

```bash
export UV_PROJECT_ENVIRONMENT=../Local-Tools/venv
```

## The 5 commands

| Command | What it does |
|---|---|
| `uv run cheqworld demo start` | Switches on the database, map routing, API and background worker, waits until each one answers, then runs the check below. Takes about 5-10 seconds. |
| `uv run cheqworld demo check` | One line per part: `[ OK ]`, `[WARN]`, `[FAIL]` or `[INFO]`. Only looks at things on this Mac and never calls an outside service. |
| `uv run cheqworld demo load-samples` | Removes old MOCK data and loads a fresh set, so that times are "now" and fall inside the 24-hour risk window. Add `--no-incidents` if you want to review everything yourself. |
| `uv run cheqworld demo remove-samples` | Deletes all MOCK data and MOCK sample files. Real reports are never touched. |
| `uv run cheqworld demo stop` | Stops the worker (it finishes the job it is on first), then the API, then the database and map routing. Add `--keep-database` to leave the database running. |

The API and worker write their logs to `Local-Tools/demo-run/` (`api.log`, `worker.log`).

## Live health page

Open <http://127.0.0.1:8000/monitor> and log in with your admin account. It shows warnings in
plain English first (a stopped worker, a silent official feed, urgent reviews waiting), then
summary tiles and tables for feeds, AI models, processing, push, fast alerts and reviews. It
refreshes every 60 seconds; choose the period (last hour / 24 hours / 7 days) at the top.
The same numbers are available to the frontend admin screen at `GET /v1/admin/monitor`.

## Before the demo

**The day before**
- [ ] Docker Desktop opens normally.
- [ ] `demo start`, then `demo check`: no `[FAIL]` lines.

**About 15 minutes before**
1. [ ] Open Docker Desktop and wait until it says it is running.
2. [ ] `uv run cheqworld demo start`
3. [ ] `uv run cheqworld demo load-samples`
4. [ ] Wait about 1 minute. The worker reads the 5 sample files (photo, PDF, 2 voice notes,
       video). Then `uv run cheqworld demo check` should show `Work queue: 0 job(s) waiting`.
5. [ ] Open <http://127.0.0.1:8000/docs> in the browser and log in with your admin account:
       `POST /v1/auth/login` → **Try it out** → your username and password → **Execute**. Copy
       the `token`, click the **Authorize** button at the top of the page, paste it into
       **Login token** (just the token, without the word Bearer) → **Authorize** → **Close**.
       All moderator endpoints now use it. Don't share screenshots that show the token.

`[WARN]` on a feed line usually means an outside source (USGS, GDELT ...) has not sent new data
for a while. The demo still works.

## Pages (Part E, 23 Nov 2026)

- Moderator page: http://127.0.0.1:8000/moderator (log in; tabs To check, On the map,
  Closed and one Topic menu since 15 Dec 2026; detail screen).
- Demo page: http://127.0.0.1:8000/demo (public map and list, send a report, alert page, Hindi /
  English, "Behind the scenes" after a moderator login). Since 16 Dec 2026: full-width dark map,
  summary strip (alerts by red / orange / green), affected areas (warned districts filled,
  circles by hazard). The owner's Mac uses port 8010 (`DEMO_API_PORT=8010`).
- Moderator Search box (15 Dec 2026): type a place, district, words, hazard or ID.
- The step-by-step walk-through for the team: [DEMO_SCRIPT.md](DEMO_SCRIPT.md).

## What to show (about 10 minutes)

| # | Open in /docs | What you see |
|---|---|---|
| 1 | `GET /health/ready` | The database is ready, the migration is current, and the queue is empty. |
| 2 | `GET /v1/review/tasks` | 14 sample reports waiting for a moderator, highest priority first. The link-spam report is at the bottom. |
| 3 | `GET /v1/events?limit=50` | What the system worked out from each report: report type (`method: keyword` or `model`), timing (`PRE`, `LIVE`, `POST` or `UNCLEAR`), place, and review reasons. |
| 4 | Same list, photo / document / voice / video entries | The text was read from the files: Hindi notice (photo and scanned PDF, by Tesseract), Hindi and English voice notes and the sound of a video (by Whisper). |
| 5 | The Hindi Joshimath report, `extra.possible_same_events` | It is linked to the English report about the same landslide (same place, within 48 h, same hazard type). A moderator decides whether they really are the same. |
| 6 | `GET /v1/incidents` | 2 sample incidents: a **verified** landslide (Chamoli) and a **preliminary** heavy-rain report (Rudraprayag). |
| 7 | `GET /v1/risk/districts` | Chamoli **HIGH**, Rudraprayag **MEDIUM**, every other district **LOW** ("no known alerts, NOT safe"), each with its reasons. |
| 8 | `GET /v1/alerts` | The public feed: only published incidents, with their labels and how fresh each source is. |
| 9 | Live: review one report yourself | `claim`, then `decision` (`create_incident`), then `publish`. Run `GET /v1/risk/districts` again and watch that district's level change. |
| 10 | `GET /v1/facilities/nearby?lat=30.32&lon=78.04` | Nearby hospitals, police and shelters (OpenStreetMap). |
| 11 | `POST /v1/routes` with `{"origin_lat": 30.2844, "origin_lon": 78.9811, "dest_lat": 30.555, "dest_lon": 79.565}` | Rudraprayag to Joshimath by road (OSRM): about 114 km. Both MOCK incidents appear under `known_hazards_near_route`. |

### What the sample data shows

16 reports, all starting with `[MOCK]`:

- **Landslide near Joshimath (Chamoli):** reported in English, in Hindi, as a photo of a notice,
  as a scanned PDF and as two voice notes. It shows reading files, the "possibly the same event"
  links, and a verified incident.
- **Heavy rain in Rudraprayag (Hindi):** becomes a published preliminary incident (MEDIUM).
- **Flash flood in Uttarkashi**, **smoke above Almora**, **bus accident near Haldwani**:
  high-priority reviews. Haldwani is flagged "place unclear" because the real map also has a
  hamlet called Haldwani in Pithoragarh.
- **Hinglish flood report from Rishikesh:** the report type is found by the AI model.
- **Rain *expected tomorrow* in Dehradun (PRE)**, **road reopened *yesterday* (POST)**, and a
  **vague report** about Nainital and Dehradun: show timing and place checks.
- **A link-spam message:** low priority, reason `possible_spam_links`.
- **A video:** the Hindi sound says "cloudburst in Chamoli", and the report type is found from it.

The 2 sample incidents are reviewed, verified and published by a sample account named
`MOCK-sample-data`. That name appears in the incident history and the audit log. It is not a
login and cannot be used to sign in.

## After the demo

- [ ] `uv run cheqworld demo remove-samples` (or keep the samples for next time and run
      `load-samples` again on the day, because the risk levels only count the last 24 hours).
- [ ] `uv run cheqworld demo stop`

## If something is wrong

| Check line | What to do |
|---|---|
| `[FAIL] Docker Desktop` | Open Docker Desktop, wait, then run `demo start` again. |
| `[FAIL] Database ... migration` | Make a backup (SETUP.md), then `uv run cheqworld migrate`. This is never done automatically. |
| `[FAIL] API` / `Background worker` | `demo start`. If it still fails, read the last lines of `Local-Tools/demo-run/api.log` or `worker.log`. |
| `demo start` says port 8000 is used by another program | Close that program (often an API started by hand in another Terminal: press Ctrl+C there). Or move the demo: `DEMO_API_PORT=8010 uv run cheqworld demo start` (use the same `DEMO_API_PORT=8010` for `demo check` / `demo stop`; the pages are then on :8010). |
| `[FAIL] Work queue ... is the worker running?` | `demo start` starts the worker if it is missing. |
| `[FAIL] Map routing` | `demo start`. Routes then say "not configured", but everything else still works. |
| `[FAIL]` on a model | The model files have moved or been deleted. See docs/MODELS.md. |
| Risk levels are all LOW | The samples are older than 24 hours. Run `demo load-samples` again. |

## Settings that matter for a demo (`.env`)

| Setting | Now | Meaning |
|---|---|---|
| `MOCK_MODE` | `true` | Sample data is shown. It must be `false` for real use, and then `load-samples` refuses to run. |
| `SOURCES_USE_PERMITTED` | empty | Outside sources (SACHET, NASA, USGS) whose data may be **shown to the public** and counted in risk levels. They stay empty until permission is confirmed (NDMA email). Moderators still see everything. Exception (23 Nov 2026): Omar's demo Mac shows `nasa_firms,usgs_earthquakes,sachet` with `MOCK_MODE=false` for the internal team demo (DEMO_SCRIPT.md). |
| `CORS_ORIGINS` | empty | Web address of the frontend app, once the frontend team gives it to us. Frontend team (26 Nov 2026): `http://localhost:5173,http://localhost:4173` (+ their Wi-Fi address with port 5173 when they test over Wi-Fi). |
| `DEMO_WIFI_ACCESS` | `false` | 26 Nov 2026 (Omar): `true` = laptops on the same Wi-Fi can use the API at `http://<this Mac's Wi-Fi address>:8000` (plain http, no internet). `demo check` shows the address. Switch back to `false` after the team demo, then `demo stop` + `demo start`. Plain http: log in as admin only on this Mac (`http://127.0.0.1:8000`), never from another laptop; keep `TRUST_PROXY_HEADERS=false`. The first start may show a macOS firewall question for Python: choose **Allow**. |
| `SCHEDULER_ENABLED` | `true` | The worker polls the outside feeds. |
| `OCR_ENABLED`, `CATEGORY_MODEL_ENABLED`, `STT_ENABLED` | `true` | Photo reading, report type model, voice to text. |
| `FCM_ENABLED` | `false` | Push notifications through Firebase (docs/SETUP.md section 13). `demo check` shows "Push (Firebase)". |
| `FAST_ALERTS_ENABLED` | `false` | Fast UNVERIFIED alerts before review, plus auto-closing of low-priority noise. To try it: set `true`, `demo stop --keep-database`, `demo start`, `demo load-samples --no-incidents`. `GET /v1/alerts` then shows two `unverified_report` items (Joshimath landslide, Uttarkashi flood); the review queue shows them as `urgent`; publishing or rejecting them resolves the alert. |

| `UNVERIFIED_DISPLAY_ENABLED` | `false` | Part A: every usable report appears at once as UNVERIFIED (one item per event) until a moderator confirms or rejects it; hidden after 6 h without a decision. **Switch on for the demo** (spec change; off for public use until the legal check). `demo check` shows "Show reports at once". |

`demo check` prints the current values of the first three, and the show-at-once switch.
