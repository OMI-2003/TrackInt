# CheqWorld Backend (MVP)

Python **FastAPI + PostgreSQL/PostGIS** backend for *CheqWorld – Uttarakhand Safety Intelligence*.
This repository is the backend API only. The website and mobile app are separate; the
mobile app is currently a static wireframe.

> **Status: free-first development stage.** No paid services, no cloud resources and no
> model weights. Every external provider is **disabled** until it has been approved,
> configured and verified. Mock data is always labelled `is_mock: true` / "MOCK".

> **New teammate?** Start with [docs/TEAMMATE_SETUP.md](docs/TEAMMATE_SETUP.md) (Mac or
> Windows via WSL): `uv sync --locked` then `uv run cheqworld setup`. Frontend developers use
> the backend owner's running backend instead and read [docs/FRONTEND_GUIDE.md](docs/FRONTEND_GUIDE.md).

## Folder layout

```
CheqWorld/
├── Project-Code/   ← this Git repository (the only folder that goes to GitHub, as a PRIVATE repo)
└── Local-Tools/    ← never committed: virtualenv, model weights, map data, OSRM files,
                      PostgreSQL data, uploaded media
```

Confidential project documents (PDFs) and real `.env` files must stay out of Git; `.gitignore`
blocks them.

> **Database: PostgreSQL + PostGIS is the approved and only database** (decision of
> 3 Nov 2026, replacing the earlier MongoDB design; the MongoDB version is preserved in Git as
> the `mongodb-baseline` tag). Schema changes are managed with Alembic migrations.

## Quick start (local)

Full details: [docs/SETUP.md](docs/SETUP.md).

```bash
cd CheqWorld/Project-Code
export UV_PROJECT_ENVIRONMENT="$(pwd)/../Local-Tools/venv"   # keep the venv outside the repo
uv sync --locked                           # install exactly the locked versions
cp .env.example .env                       # then edit API_KEYS (see below)
docker compose up -d postgres              # local PostgreSQL + PostGIS (localhost only)
uv run cheqworld migrate                   # create/upgrade the schema (Alembic)
uv run cheqworld seed-mock                 # optional: labelled mock data
uv run uvicorn cheqworld.main:app --reload
uv run cheqworld worker                    # second terminal: processes submitted reports
# open http://127.0.0.1:8000/docs  ·  readiness: http://127.0.0.1:8000/health/ready
```

Create a moderator key: `uv run cheqworld hash-key "choose-a-long-random-key"`, then put
`moderator:yourname:<hash>` in `API_KEYS` in `.env`. Send the plain key in the `X-API-Key` header.

## Documentation

| Document | Contents |
|---|---|
| [docs/SETUP.md](docs/SETUP.md) | Install, configure, run, test |
| [docs/DEMO.md](docs/DEMO.md) | One-command local demo: start, check, sample data, stop |
| [docs/API.md](docs/API.md) | Every API route, who can call it, examples |
| [docs/DATA_FLOW.md](docs/DATA_FLOW.md) | Pipeline steps, timing rules, review and lifecycle |
| [docs/PROVIDERS.md](docs/PROVIDERS.md) | Every data source, its status and what approval it needs |
| [docs/MODELS.md](docs/MODELS.md) | Model register and the rules for optional pretrained models |
| [docs/DECISIONS.md](docs/DECISIONS.md) | Approved decisions and open items |

## Safety rules built into the code

- Original content, source and every timestamp (received, retrieved, published, event, validity)
  are stored separately and never overwritten.
- Community reports, unclear-timing items and high-impact non-official items **always** go to
  moderator review.
- Only a human moderator can mark an incident `verified`, with written basis and linked evidence.
- Official/satellite items are shown only if their reuse is confirmed (`SOURCES_USE_PERMITTED`),
  always with a warning/detection label, and never as "verified".
- Every alert response includes source freshness and a notice that **no alert ≠ safe**.
- Model output (when approved later) is advisory only and cannot lower review requirements.
