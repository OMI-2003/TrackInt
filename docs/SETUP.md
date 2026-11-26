# Setup and running locally

**Database:** PostgreSQL + PostGIS is the approved and only database. MongoDB is no longer
used; the earlier MongoDB version is kept in Git history as the `mongodb-baseline` tag.

## 1. Prerequisites (already on the development Mac)

- Python 3.12, [`uv`](https://docs.astral.sh/uv/), Docker Desktop, Git.
- New teammates: the short path is [TEAMMATE_SETUP.md](TEAMMATE_SETUP.md) (`cheqworld setup`).

## 2. Install Python dependencies

The virtual environment lives in `../Local-Tools/venv`, outside the repository:

```bash
cd CheqWorld/Project-Code
export UV_PROJECT_ENVIRONMENT="$(pwd)/../Local-Tools/venv"
export UV_CACHE_DIR="$(pwd)/../Local-Tools/uv-cache"
uv sync --locked      # installs exactly the versions in uv.lock
```

`pyproject.toml` contains a `[tool.uv] exclude-newer` cutoff, so `uv` only chooses package
versions that had been public for at least two weeks on the approved date. `--locked` makes `uv`
stop with an error instead of silently changing `uv.lock`.

## 3. Configure

```bash
cp .env.example .env
```

Edit `.env`:

```
POSTGRES_PASSWORD=...             # local dev default is fine on your own machine
DATABASE_URL=postgresql+asyncpg://cheqworld:<same password>@localhost:5432/cheqworld_dev
```

Keep `.env` private; it is ignored by Git.

### Staff accounts (moderators and admins)

People log in with a username and password. After `migrate`, create the first admin; the
command asks for the password twice and never prints it:

```bash
uv run cheqworld create-staff omar --role admin --display-name "Omar"
uv run cheqworld create-staff priya --display-name "Priya S"     # a moderator, later
uv run cheqworld list-staff
uv run cheqworld reset-staff-password priya                      # forgotten password
uv run cheqworld set-staff-active priya off                      # someone leaves
```

The same can be done through the admin API (`/v1/staff`, see API.md). For the MVP there is one
account: Omar (admin, who also does the moderator work).

`API_KEYS` (optional) is only for scripts: `uv run cheqworld hash-key "<long random key>"`,
then `API_KEYS=admin:script-name:<hash>`.

## 4. Start PostgreSQL + PostGIS

```bash
docker compose up -d postgres          # data stored in the Docker volume cheqworld-pgdata
docker compose ps postgres             # wait for "healthy"
```

The port is bound to `127.0.0.1` only. The first start creates the `cheqworld_dev` database
and the `cheqworld` user.

- **Data location:** a Docker named volume (`cheqworld-pgdata`), not a folder under
  `~/Documents`. macOS can block Docker from reading `~/Documents` (the earlier MongoDB container
  failed with `Operation not permitted` there). `docker compose down -v` or Docker Desktop's
  "Clean / Purge data" **deletes the volume**, so keep backups with `pg_dump`.
- **Apple Silicon:** `postgis/postgis` publishes only a `linux/amd64` image, so compose sets
  `platform: linux/amd64` and Docker runs it under Rosetta emulation. This is slower than native
  but fine for development and tests.
- The container does not restart automatically; start it when you need it.

## 5. Create / upgrade the schema (Alembic)

```bash
uv run cheqworld migrate               # same as: uv run alembic upgrade head
```

Migrations live in `migrations/versions/`. The first one enables the `postgis` extension and
creates every table and index. Running it again is safe, because Alembic records the applied
revision in `alembic_version`.

`uv run alembic check` compares the database with `db/tables.py` and should print "No new
upgrade operations detected". Alembic only looks at the `public` schema (set in
`migrations/env.py`): the PostGIS image also installs the `tiger` geocoder and `topology`
schemas, which are not ours. Never accept a generated migration that drops their tables.

## 6. Run the API

**Shortcut:** `uv run cheqworld demo start` starts the database, map routing, API and worker in
one go and checks them; `demo check` and `demo stop` go with it ([DEMO.md](DEMO.md)). The
commands below do the same by hand.

```bash
uv run uvicorn cheqworld.main:app --reload
```

- Interactive docs: http://127.0.0.1:8000/docs
- Liveness: `GET /health`
- Readiness: `GET /health/ready`. Returns 200 only when PostgreSQL is reachable, PostGIS is
  present and the schema is at the latest migration; otherwise 503 with the reason.

### Run the background worker (in a second terminal)

Submitted reports are stored and queued by the API, then processed by the worker. **Without a
running worker, new reports never reach the moderator queue.**

```bash
uv run cheqworld worker            # keeps running; Ctrl+C stops it after the current job
uv run cheqworld worker --drain    # processes everything waiting now, then exits
```

- Several workers may run at once; each job is taken by only one of them.
- Failed jobs are retried with a growing wait (30 s, 1 min, 2 min … up to 1 hour), then marked
  `dead` after 5 tries. A job left running by a crashed worker is retried after
  `WORKER_LEASE_MINUTES`.
- `GET /health/ready` shows the queue and warns when work has waited more than 5 minutes.

## 7. Mock data (development only)

```bash
uv run cheqworld demo load-samples              # fresh MOCK set: 16 reports, 2 incidents (DEMO.md)
uv run cheqworld seed-mock                      # same 16 reports, no incidents (adds MOCK towns and
                                                # facilities only while no OSM data is imported)
uv run cheqworld run-connector sachet --mock    # mock CAP warning
uv run cheqworld run-connector nasa_firms --mock
uv run cheqworld run-connector gdelt --mock
uv run cheqworld clear-mock                     # delete everything with is_mock=true (also
                                                # `demo remove-samples`)
```

Mock data is only served while `MOCK_MODE=true`, and is always labelled
"MOCK DATA - NOT A REAL ALERT".

## 8. Tests and lint

```bash
uv run pytest           # unit tests always; DB tests run when local PostgreSQL is up
uv run ruff check .
```

- **Unit tests** need no database and no network.
- **Database tests** (`test_db_*.py`, `test_api_flow.py`) create a throwaway database named
  `cheqworld_test_<random>` on the local server, apply the migrations, run, and drop it. They
  never touch `cheqworld_dev`. If PostgreSQL isn't running, they are **skipped** (shown as `s`),
  not passed. To use another server, set `CHEQWORLD_TEST_ADMIN_URL`.
- **Coverage (which code no test runs):** `uv run pytest --cov --cov-report=term-missing`.
- **When the database should be up, require it:** `CHEQWORLD_REQUIRE_DB=1 uv run pytest`. Then
  an unreachable database makes the DB tests **fail** instead of skip, so a run can't look
  green while testing nothing.

## 9. Stop / start the database

```bash
docker compose stop postgres     # stops it; data is kept in the cheqworld-pgdata volume
docker compose start postgres
```

## 10. Importing OpenStreetMap facilities and places

Done on 16 Nov 2026; the exact osmium and import commands are in
[PROVIDERS.md](PROVIDERS.md#openstreetmap-facilities-and-place-names-gazetteer). Boundaries must
be imported first.

Records are upserted by OSM id, so re-importing updates rather than duplicates. Attribution
"© OpenStreetMap contributors (ODbL)" is stored on every record.

## 11. Routing

Routing uses self-hosted OSRM, a separate service that PostGIS does not replace. Start it with
`docker compose --profile routing up -d osrm`; `.env` has `OSRM_URL=http://127.0.0.1:5001`.
Building the routing data: [PROVIDERS.md](PROVIDERS.md#osrm).

## 12. Viewing the database in the browser (pgAdmin, optional)

pgAdmin connects as `cheqworld_readonly`, a role that can only read: its sessions are
read-only by default, and it has no write permission on any table (two separate safeguards).

One-time setup (done 13 Nov 2026 for `cheqworld_dev`; repeat only for a new database volume).
`.env` holds `PGADMIN_EMAIL`, `PGADMIN_PASSWORD` and `PGADMIN_READONLY_DB_PASSWORD`:

```bash
PW=$(grep '^PGADMIN_READONLY_DB_PASSWORD=' .env | cut -d= -f2)
{ printf "\\set pw '%s'\n" "$PW"; cat <<'SQL'
DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'cheqworld_readonly') THEN
    CREATE ROLE cheqworld_readonly LOGIN;
  END IF;
END $$;
ALTER ROLE cheqworld_readonly WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'pw';
ALTER ROLE cheqworld_readonly SET default_transaction_read_only = on;
GRANT CONNECT ON DATABASE cheqworld_dev TO cheqworld_readonly;
GRANT USAGE ON SCHEMA public TO cheqworld_readonly;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO cheqworld_readonly;
ALTER DEFAULT PRIVILEGES FOR ROLE cheqworld IN SCHEMA public
  GRANT SELECT ON TABLES TO cheqworld_readonly;
-- Staff accounts (migration 0007): no password hashes, no login tokens for the viewer.
REVOKE ALL ON staff_users, staff_sessions FROM cheqworld_readonly;
GRANT SELECT (id, username, display_name, role, is_active, failed_logins, locked_until,
  last_login_at, password_changed_at, created_at) ON staff_users TO cheqworld_readonly;
-- Safe intake (migration 0008): sender hashes stay out of the viewer.
REVOKE ALL ON report_senders FROM cheqworld_readonly;
SQL
} | docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U cheqworld -d cheqworld_dev
```

Use:

```bash
docker compose --profile admin up -d pgadmin   # then open http://localhost:5050
docker compose stop pgadmin                     # when done
```

Log in with `PGADMIN_EMAIL` / `PGADMIN_PASSWORD`, open **CheQworld > CheQworld dev
(read-only)** and enter `PGADMIN_READONLY_DB_PASSWORD`. Maps: open a table with a geography
column (e.g. `admin_boundaries`, `events`) and use the Geometry Viewer on the `area` /
`location` column. pgAdmin settings live in the Docker volume `cheqworld-pgadmin`.

## 13. Push notifications (Firebase, step 9C)

Off until switched on. Free (Spark plan, no card).

1. https://console.firebase.google.com → **Create a project** (`cheqworld-dev`; Google Analytics
   off). The live project later should be organisation-owned.
2. **Project settings → General → Your apps → Web `</>`** → register `cheqworld-web-dev`. The
   shown config (apiKey, projectId, …) is public: it goes into the website / test page.
3. **Project settings → Cloud Messaging → Web Push certificates → Generate key pair** (public).
4. **Project settings → Service accounts → Generate new private key** → save as
   `Local-Tools/secrets/firebase-service-account.json` (folder is private, outside Git).
   **Secret: never paste, email or commit it.**
5. `.env`: `FCM_ENABLED=true`, `FIREBASE_PROJECT_ID=<project id>`. The Google library
   (`google-auth[requests]`) is a normal dependency since 19 Nov: `uv sync` installs it
   (`demo check` says so if it is missing). Restart the worker; `cheqworld demo check` shows
   "Push (Firebase): on".
6. Test on this Mac: add `http://localhost:8080` to `CORS_ORIGINS`, restart the API, run
   `python3 -m http.server 8080 --bind 127.0.0.1 --directory tools/push-test`, open
   http://localhost:8080 (not 127.0.0.1), paste the web config (Firebase console → Your apps →
   **Config** option: the snippet as-is, or JSON) and the public key, allow notifications, pick a district. Then
   `uv run cheqworld push-test --district <that district>`: a TEST notification appears.
   Afterwards set `FCM_ENABLED=false` again (until going online) and remove
   `http://localhost:8080` from `CORS_ORIGINS`.
7. No popup although the page log says "Received"? The message arrived; the computer is
   blocking Chrome's popups: macOS System Settings → Notifications → Google Chrome → allow,
   Desktop ticked, Focus off. Then switch to another tab and send again (this also tests the
   background case, shown by the service worker).

**Live test passed 19 Nov 2026** (project `cheqworld-dev`, Chrome on the development Mac, TEST
message in English + Hindi). Push is off again (`FCM_ENABLED=false`); the project id stays in
`.env`, the key file in `Local-Tools/secrets`.

`PUSH_SEND_MOCK=true` lets MOCK alerts be pushed (demo only; titles start "MOCK - TEST ONLY").
`PUSH_STRATEGY` must stay `per_device` (topics, approach B, is not built yet).

## 13b. Show reports at once (Part A, approved 19 Nov 2026)

`UNVERIFIED_DISPLAY_ENABLED=true` in `.env` shows every usable community report at once as
UNVERIFIED (one item per event, location about 1 km, words cleaned) until a moderator confirms or
rejects it (`/v1/review/unverified/...`). Spec change: keep it `false` for public use until the
legal check; switch it on for the local demo, then restart API + worker. Needs migration 0011
(`uv run cheqworld migrate`; back up the database first).

## 14. Live health page (monitoring)

Open http://127.0.0.1:8000/monitor while the API runs and log in with an admin account. Warnings
come first (stopped worker, silent feeds, waiting reviews, push failures, low disk), then
numbers. The same data: `GET /v1/admin/monitor?window=1h|24h|7d` (admin). See docs/DEMO.md.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `/health/ready` 503 `unavailable` | PostgreSQL isn't running: `docker compose ps postgres` |
| `/health/ready` 503 `migrations_pending` | Run `uv run cheqworld migrate` |
| `password authentication failed` | `DATABASE_URL` password ≠ the password the data folder was first created with |
| 401 on moderator routes | Send `X-API-Key: <plain key>`; check the hash in `API_KEYS` |
| `ValueError` about API_KEYS at startup | Each entry must be `role:actor:64-hex-hash` |
| Connector run says `disabled` | Expected until the source is approved, configured and listed in `SOURCES_ENABLED` |
