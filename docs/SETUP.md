# Setup and running locally

## 1. Prerequisites (already on the development Mac)

- Python 3.12, [`uv`](https://docs.astral.sh/uv/), Docker Desktop, Git.

## 2. Install Python dependencies

The virtual environment lives in `../Local-Tools/venv`, outside the repository:

```bash
cd CheqWorld/Project-Code
export UV_PROJECT_ENVIRONMENT="$(pwd)/../Local-Tools/venv"
uv sync            # creates the venv, installs runtime + dev dependencies, writes uv.lock
```

Add the `export` line to your shell profile, or run it in each new terminal, so `uv` always uses
that venv. Commit `uv.lock`: it pins exact versions.

## 3. Configure

```bash
cp .env.example .env
uv run cheqworld hash-key "a-long-random-moderator-key"
uv run cheqworld hash-key "a-different-admin-key"
```

Edit `.env`:

```
API_KEYS=moderator:alice:<hash1>,admin:omar:<hash2>
```

Keep `.env` private. It is ignored by Git.

## 4. Start MongoDB

```bash
docker compose up -d mongodb     # data stored in ../Local-Tools/mongodb-data
```

The port is bound to `127.0.0.1` only.

## 5. Run the API

```bash
uv run uvicorn cheqworld.main:app --reload
```

- Interactive docs: http://127.0.0.1:8000/docs
- Liveness: `GET /health`, readiness (database): `GET /health/ready`

## 6. Mock data (development only)

```bash
uv run cheqworld seed-mock                      # mock towns, fictional facilities, 5 reports
uv run cheqworld run-connector sachet --mock    # mock CAP warning
uv run cheqworld run-connector nasa_firms --mock
uv run cheqworld run-connector gdelt --mock
uv run cheqworld clear-mock                     # delete everything with is_mock=true
```

Mock data is only served while `MOCK_MODE=true`, and is always labelled
"MOCK DATA - NOT A REAL ALERT".

## 7. Tests and lint

```bash
uv run pytest
uv run ruff check .
```

The unit tests need no database and no network.

## 8. Importing OpenStreetMap facilities and places (after approval)

1. Download an extract covering Uttarakhand from Geofabrik into `../Local-Tools/map-data/`.
2. Convert the relevant tags to GeoJSON (for example with `osmium-tool`; installing it needs
   approval).
3. Run `uv run cheqworld import-geojson ../Local-Tools/map-data/uttarakhand-pois.geojson`.

Attribution "© OpenStreetMap contributors (ODbL)" is stored on every imported record.

## 9. Routing (after approval)

Self-hosted OSRM: see [PROVIDERS.md](PROVIDERS.md#osrm). After the server is running, set
`OSRM_URL=http://127.0.0.1:5001`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `/health/ready` returns 503 | MongoDB is not running: `docker compose ps` |
| 401 on moderator routes | Send `X-API-Key: <plain key>`; check the hash in `API_KEYS` |
| `ValueError` about API_KEYS at startup | Each entry must be `role:actor:64-hex-hash` |
| Connector run says `disabled` | Expected until the source is approved, configured and listed in `SOURCES_ENABLED` |
