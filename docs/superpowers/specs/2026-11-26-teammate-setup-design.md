# Teammate setup – short design

Date: 26 Nov 2026. Approved by Omar ("yes approved and merge into my repo", Level 1 + Level 2).

## Why
Omar shares the private repo with the team; everyone should be able to use the backend like
him, with no differences. A fresh clone today starts with no `.env`, no models (2.1 GB), no
district boundaries / place names, and `demo` commands that crash on Windows.

## Level 1 (no code): one shared backend
Frontend team uses Omar's running backend (same data, same decisions): today over Wi-Fi
(`DEMO_WIFI_ACCESS`), later one online server (step 10). Written in the teammate guide.

## Level 2: a working copy for backend developers
1. `cheqworld setup` (safe to run again):
   - `.env` from `.env.example` if missing, with a NEW random `INTAKE_HASH_SECRET` (never
     overwrites an existing `.env`; only fills an empty secret), the owner's feeds (USGS, GDELT,
     SACHET; NASA once the teammate adds an own key), OCR on only with Tesseract + tessdata.
   - Docker check -> start the database -> create tables when the database is NEW (a database
     that is behind with data is refused: back up, then `cheqworld migrate`, as before).
   - Import district boundaries and place names/facilities from the repo's
     `seed-data/osm/*.gz` (OpenStreetMap, ODbL, data as of 2026-11-12T21:13:18Z) only when the
     database has none.
   - Prints next steps: create own admin (`cheqworld create-staff`), models, `demo start`.
2. `cheqworld download-models`: the exact files Omar uses (pinned versions + SHA-256, sizes):
   mDeBERTa @8adb042d..., faster-whisper-large-v3-turbo-ct2 @4df90f75..., tessdata_best
   4.1.0 hin + eng. Skips files already correct; a wrong file is deleted and reported.
   Tesseract itself is a system program (brew / apt), named in the guide.
3. Windows = WSL 2 (Ubuntu) + Docker Desktop WSL integration: every command is the same as on
   the Mac. Native Windows not supported for the MVP (documented, not hidden).
4. `docs/TEAMMATE_SETUP.md` (Mac + Windows/WSL, step by step) linked from README.

## Non-goals / anti-goals
- Never share Omar's database (reporters' private data) or his `.env` secrets.
- No automatic migration of a database that already holds data.
- Route map (OSRM, 745 MB build) stays optional: routes are on hold.
