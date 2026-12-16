# Instructions for Claude (and humans) working in this repository

This file is read automatically by Claude Code in any session opened in this repository. It
holds the project rules for every teammate. Personal notes of individual developers stay
outside the repository.

## What this is
Backend of the *Uttarakhand Safety Intelligence* MVP (code package `cheqworld`; final product
name not decided). Python 3.12, FastAPI, PostgreSQL + PostGIS in Docker, Alembic, `uv`.
Owner of the backend: Omar (only admin and moderator in the MVP). The website/app is built by
a separate frontend team against [docs/FRONTEND_GUIDE.md](docs/FRONTEND_GUIDE.md).

Start here: [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md) (features, where to see them,
roadmap) and [docs/DECISIONS.md](docs/DECISIONS.md) (every approved decision, dated).
Setting up a copy: [docs/TEAMMATE_SETUP.md](docs/TEAMMATE_SETUP.md).

## Hard rules (never break them)
1. **Verified only by an official source, two sources or a moderator** (Omar 16 Dec 2026; was
   "no automatic verification"). Official warnings (IMD, SACHET) and earthquakes measured by USGS /
   EMSC are Verified at once (config `verification.verified_sources`); another feed item (fire,
   news, GDACS) is Verified when a 2nd, different feed source reports a shared hazard within 10 km
   and 24 h. **Reports from people are verified only by a human moderator**; matches with other
   reports, feeds or a reporter's reputation are hints for them.
2. **Only present and future calamities are shown to the public.** Past events (timing POST)
   are never published; they may feed history/prediction later.
3. **Privacy:** never expose a reporter's exact location (public ≈ 1 km), photos, phone numbers,
   links or identity. A feed item's own words (news, agencies) are never copied as public text.
4. **Official/satellite data is shown only for sources in `SOURCES_USE_PERMITTED`** and always
   with its label ("warning, not confirmation", "satellite detection, not ground-confirmed").
5. **Every public list says that no alert does not mean safe** and shows source freshness.
6. **No secrets in Git** (`.env`, keys, service-account files). Never print secrets in logs.
7. **Budget ₹0** until the MVP is approved: free services only, no paid APIs.
8. **The official spec** is `MVP backend.pdf` (kept outside Git). Changes to agreed behaviour
   need the owner's approval and a line in `docs/DECISIONS.md`.

## How to work
- One step at a time: short design note (`docs/superpowers/specs/`) → plan
  (`docs/superpowers/plans/`) → **tests first** → code → full checks → fresh review → merge.
- Branch for every change; never commit straight to `main`. The owner approves merges.
- Before saying something works:
  `uv run ruff check .` and `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q` (0 failed, 0 skipped).
- When the API changes: update `docs/FRONTEND_GUIDE.md`, `docs/API.md` and regenerate
  `docs/openapi.json` (`uv run cheqworld export-openapi`).
- New behaviour switches go in `.env.example` with a comment, off by default when risky.
- Database changes only through Alembic migrations; never migrate a database with data
  automatically (back up first).
- Plain, simple English in user-facing texts; every public text exists in English and Hindi.

## Running it
```bash
export UV_PROJECT_ENVIRONMENT="$(pwd)/../Local-Tools/venv"
uv run cheqworld setup            # first time on a new computer
uv sync --group ml                # AI packages (Pillow, pillow-heif, torch, transformers, faster-whisper)
uv run cheqworld download-models  # models incl. SigLIP 2 (1.5 GB), SHA-256 checked
uv run cheqworld demo start       # database, API, worker, health check
uv run cheqworld demo check
uv run cheqworld demo stop
```
Pages: `/docs` (Swagger), `/moderator`, `/demo`, `/monitor`; health `/health`, `/health/ready`.

## Map of the code
- `src/cheqworld/api/` – HTTP routes (public, moderation, auth, admin, push).
- `src/cheqworld/ingestion/` – the report pipeline (save original → text → language → timing →
  category → place → duplicates → review); `report_job.py` reads files, the picture and photo GPS/time first.
- `src/cheqworld/extraction/` – text from files: OCR (`ocr.py`, also iPhone .heic), PDF/Word, speech
  (`speech.py`, Whisper + `config/speech_words.yaml`); `pictures.py` = picture model (SigLIP 2, scene in photos
  and video frames, `config/picture_model.yaml`); `photo_meta.py` = the photo's own GPS and time (EXIF).
- `src/cheqworld/connectors/` – external feeds (SACHET, FIRMS, USGS, EMSC, GDACS, GDELT, IMD, Open-Meteo, GloFAS).
- `src/cheqworld/review/` – review queue, decisions, incidents, one-step confirm.
- `src/cheqworld/journeys/` – journey planner: `places.py` place search (towns, facilities, landmarks; same
  place once), `service.py` modes car / bike / walk, Fastest + Fewest known hazards (scored candidates) +
  walking part of treks (`walks`), `valhalla.py` (costing per mode). Place rows
  with `search_only` (landmarks, towns outside Uttarakhand) are never used for reports or alert titles.
  Road map: `Local-Tools/map-data/north-region.osm.pbf` (Uttarakhand + Delhi / Chandigarh / western UP).
- `src/cheqworld/alerts/` – public feed, alert page, labels, `verification.py` (Verified / UNVERIFIED,
  2-source check, config `verification`), `areas.py` (affected area of each alert:
  district or circle, config `affected_area`); `risk/` – severity, risk, districts. Severity colours: only Red
  (critical, high), Orange (moderate), Green (low).
- `src/cheqworld/screening/` – report filter (hold / flag); `fast_alerts/` – UNVERIFIED groups.
- `src/cheqworld/web/` – the built-in moderator and demo pages (plain JS, no HTML from data). Moderator page:
  4 tabs (Non-verified alerts | Verified alerts | On the map | Closed), Topic menu, Search box. JS tests: `tests/test_moderator_*_js.py`.
- `config/` – `places.yaml` (place matching words, landmark kinds, search box), `routing.yaml` (route-around,
  `modes`, `fewer_hazards` weights, `walk`), taxonomy, alert rules (EN + HI texts; also `affected_area`, `photo_checks`, review_queue
  `close_waiting_after_hours`), screening words, sources, models, `picture_model.yaml`, `speech_words.yaml`.
- `migrations/` – Alembic; `tests/` – pytest (needs the Docker database).
