# CheqWorld Backend (MVP)

Python **FastAPI + PostgreSQL/PostGIS** backend for *CheqWorld – Uttarakhand Safety Intelligence*.
This repository is the backend API only. The website and mobile app are built separately by
the frontend team against [docs/FRONTEND_GUIDE.md](docs/FRONTEND_GUIDE.md).

> **State on 26 Nov 2026:** working MVP backend: live feeds (NDMA SACHET, NASA FIRMS, USGS,
> GDELT), OpenStreetMap data, moderator and demo pages, AI helpers (OCR, voice to text,
> category suggestion; switched on after `cheqworld download-models`), 1000 automatic tests.
> The owner's demo runs on real data only; a new copy starts with sample data allowed
> (`MOCK_MODE=true`). Free services only. Full list and roadmap:
> **[docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md)**.

> **New teammate?** Start with [docs/TEAMMATE_SETUP.md](docs/TEAMMATE_SETUP.md) (Mac or
> Windows via WSL): `uv sync --locked` then `uv run cheqworld setup`. Frontend developers use
> the backend owner's running backend instead and read [docs/FRONTEND_GUIDE.md](docs/FRONTEND_GUIDE.md).
> Working with Claude Code? The project rules are in [CLAUDE.md](CLAUDE.md).

## See it running

```bash
uv run cheqworld demo start        # database, API, worker + health check
```

| Page | Address |
|---|---|
| Swagger: API reference, try every call | http://127.0.0.1:8000/docs |
| Moderator page (phone-first) | http://127.0.0.1:8000/moderator |
| Demo page: public map + "Behind the scenes" | http://127.0.0.1:8000/demo |
| Live health page (admin) | http://127.0.0.1:8000/monitor |
| Health checks | http://127.0.0.1:8000/health · http://127.0.0.1:8000/health/ready |

## Folder layout

```
CheqWorld/
├── Project-Code/   ← this Git repository (PRIVATE on GitHub)
│   ├── src/cheqworld/   backend code      ├── config/      rules, word lists, sources
│   ├── migrations/      database schema   ├── tests/       automatic tests
│   ├── docs/            all documentation └── seed-data/   open map data (OpenStreetMap)
└── Local-Tools/    ← never committed: virtualenv, AI model files, map routing files,
                      uploaded media, backups (made by `cheqworld setup` / `download-models`)
```

Confidential project documents (PDFs) and real `.env` files must stay out of Git; `.gitignore`
blocks them.

> **Database: PostgreSQL + PostGIS is the approved and only database** (decision of
> 3 Nov 2026, replacing the earlier MongoDB design; the MongoDB version is preserved in Git as
> the `mongodb-baseline` tag). Schema changes are managed with Alembic migrations.

## Documentation

| Document | Contents |
|---|---|
| [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md) | **Every feature, its status and where to see it; roadmap; open items** |
| [docs/TEAMMATE_SETUP.md](docs/TEAMMATE_SETUP.md) | Run your own copy (Mac, Windows/WSL) |
| [docs/FRONTEND_GUIDE.md](docs/FRONTEND_GUIDE.md) | For the frontend team: flows, real examples, display rules |
| [docs/openapi.json](docs/openapi.json) | Machine-readable API spec (same as `/docs`) |
| [docs/DEMO.md](docs/DEMO.md) / [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md) | Demo commands / 10-minute walk-through |
| [docs/SETUP.md](docs/SETUP.md) | Full install, configuration, tests, pgAdmin, push, imports |
| [docs/API.md](docs/API.md) | Every API route, who can call it, examples |
| [docs/DATA_FLOW.md](docs/DATA_FLOW.md) | Pipeline steps, timing rules, review and lifecycle |
| [docs/PROVIDERS.md](docs/PROVIDERS.md) | Every data source, its status and what approval it needs |
| [docs/MODELS.md](docs/MODELS.md) | AI models: what they do, limits, test results |
| [docs/DECISIONS.md](docs/DECISIONS.md) | Every approved decision (dated) and open items |
| [docs/superpowers/](docs/superpowers) | Design note and build plan of each feature |

## Safety rules built into the code

- Original content, source and every timestamp (received, retrieved, published, event, validity)
  are stored separately and never overwritten.
- Community reports, unclear-timing items and high-impact non-official items **always** go to
  moderator review.
- Only a human moderator can mark an incident `verified`, with written basis and linked evidence.
- Official/satellite items are shown only if their reuse is confirmed (`SOURCES_USE_PERMITTED`),
  always with a warning/detection label, and never as "verified".
- Every alert response includes source freshness and a notice that **no alert ≠ safe**.
- AI model output (OCR, voice to text, category suggestion) is advisory only and cannot lower
  review requirements.
- Only present and future calamities are shown to the public; past events are never published.
