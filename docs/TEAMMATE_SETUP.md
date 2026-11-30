# Teammate setup – run the backend on your own computer

For teammates who received access to this repository (26 Nov 2026).

## First: do you need your own copy?

- **Frontend work (website / app): no.** Use the backend owner's running backend, so everyone
  sees the same data and the same moderator decisions. Ask the backend owner for the address
  (during the MVP: `http://<owner's Wi-Fi address>:8000` on the same Wi-Fi; later one online
  server). Send your site's address (e.g. `http://localhost:5173`) so it can be allowed (CORS).
  API guide: [FRONTEND_GUIDE.md](FRONTEND_GUIDE.md).
- **Backend work (changing this code): yes**, follow the steps below.

Your copy is **separate**: it starts with its own empty database and fills itself from the
live feeds (NASA fires, USGS earthquakes, NDMA SACHET). The owner's reports, logins and
secrets are never shared, and nothing you do changes the owner's backend.

## 1. Install the tools (once)

| | Mac | Windows |
|---|---|---|
| Where you type the commands | Terminal | **WSL 2 (Ubuntu)**: in PowerShell as admin `wsl --install`, restart, open "Ubuntu". Run every command below *inside Ubuntu*, not in PowerShell. Native Windows is not supported in the MVP. |
| Docker | [Docker Desktop](https://www.docker.com/products/docker-desktop/) | Docker Desktop, then Settings → Resources → **WSL integration** → switch on Ubuntu |
| Git, uv | `brew install git uv` (or the uv installer) | in Ubuntu: `sudo apt update && sudo apt install -y git curl` then `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| Tesseract (only for reading text in photos) | `brew install tesseract` | `sudo apt install -y tesseract-ocr` |

Python itself is installed by `uv` (version 3.12).

**Repository access:** the repository is private. Accept the GitHub invitation first, then
log in once so `git clone` works: `gh auth login` (GitHub CLI: `brew install gh` /
`sudo apt install gh`), or use a personal access token as the password.

**Port 5432:** if PostgreSQL is already installed on your computer (or inside WSL), stop it
first (`sudo service postgresql stop`), or the project's database cannot start.

## 2. Get the code and set it up

Keep the repository inside a folder of its own; the tools put their large files next to it, in
`../Local-Tools` (never in the repository):

```bash
mkdir -p ~/CheQworld && cd ~/CheQworld          # on Windows: inside Ubuntu, not /mnt/c
git clone https://github.com/OMI-2003/travix-backend.git Project-Code
cd Project-Code
export UV_PROJECT_ENVIRONMENT="$(pwd)/../Local-Tools/venv"
uv sync --locked                                 # Python packages, exact versions (see below)
uv run cheqworld setup                           # .env, database, tables, map data
uv run cheqworld create-staff <your-name> --role admin   # your own login (asks a password)
```

`cheqworld setup` is safe to run again. It:
1. makes `.env` from `.env.example` with **your own new secret** (an existing `.env` is never
   overwritten) and the owner's live feeds switched on (USGS, GDELT news, NDMA SACHET),
2. starts the database in Docker and creates the tables (a new database only),
3. imports district boundaries, place names and facilities from `seed-data/osm/`
   (OpenStreetMap, see its NOTICE).

`uv sync --locked` installs everything, including the AI libraries (PyTorch): expect several
GB and some minutes the first time (more on Linux/WSL, which also downloads NVIDIA packages).

Add `export UV_PROJECT_ENVIRONMENT="$HOME/CheQworld/Local-Tools/venv"` to your `~/.zshrc`
(Mac) or `~/.bashrc` (Ubuntu) so you don't have to type it each time.

## 3. Optional parts

- **AI models** (2.1 GB of model files: photo text, report type suggestion, voice to text):
  ```bash
  uv run cheqworld download-models     # exact approved files, checked by SHA-256
  ```
  Then in `.env`: `OCR_ENABLED=true` (also needs Tesseract from step 1; it reads the language
  files this command downloads), `CATEGORY_MODEL_ENABLED=true`, `STT_ENABLED=true`, and restart
  (`demo stop`, `demo start`). Without them the backend works; those features are simply off.
- **NASA fires**: get your own free key at https://firms.modaps.eosdis.nasa.gov/api/map_key
  and put it in `.env` as `FIRMS_MAP_KEY=...`, then add `nasa_firms` to `SOURCES_ENABLED`
  (setup leaves it out: without a key every poll fails). Never commit `.env` or send keys via
  GitHub.
- **Sample data** for testing: `uv run cheqworld demo load-samples` (needs `MOCK_MODE=true`,
  the default in `.env.example`).
- **Route map** (OSRM): not needed; routes are on hold. Build steps: `docs/PROVIDERS.md`.

## 4. Every day

```bash
cd ~/CheQworld/Project-Code
uv run cheqworld demo start    # database, API, worker, health check
uv run cheqworld demo check    # what is working
uv run cheqworld demo stop
```

Pages: http://127.0.0.1:8000/docs (API), `/moderator`, `/demo`, `/monitor`.
Tests: `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q` (needs the database running). The moderator
page script tests (`tests/test_moderator_page_js.py`) run in JavaScriptCore on a Mac or in
Node.js elsewhere; on Linux/WSL without Node.js they are skipped (install Node.js for 0 skipped).
More: [DEMO.md](DEMO.md), [SETUP.md](SETUP.md).

## Differences from the owner's copy (on purpose)

| | Owner | You |
|---|---|---|
| Data | real reports and decisions | your own (starts empty, feeds fill it) |
| Secrets in `.env` | his | your own (made by `setup`) |
| Feeds polled | USGS, NASA, GDELT, SACHET | the same; NASA once you add your own key |
| `MOCK_MODE` / sources shown | demo settings (real data only) | `.env.example` defaults (samples allowed) |
| Push notifications (Firebase) | off | off |
