"""FastAPI application factory. Run with:  uvicorn cheqworld.main:app --reload"""

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from cheqworld import __version__
from cheqworld.api import routes_admin, routes_health, routes_moderation, routes_public, \
    routes_reports
from cheqworld.auth import parse_api_keys
from cheqworld.config import Settings, get_settings
from cheqworld.config_files import load_alert_rules, load_model_register, load_sources, \
    load_taxonomy
from cheqworld.db import create_client, ensure_indexes
from cheqworld.ingestion.pipeline import PipelineContext
from cheqworld.jobs.scheduler import scheduler_loop

log = logging.getLogger("cheqworld")

DESCRIPTION = """
Backend API for **CheqWorld - Uttarakhand Safety Intelligence (MVP)**.

* Public: submit community reports (text, photo, voice, video, document); read alerts with
  source freshness; nearby facilities; place lookup; route guidance (when OSRM is configured).
* Moderators (`X-API-Key`): review queue, incidents, evidence, lifecycle, publishing.
* Admins: run connectors, record verification, audit trail.

**Safety:** AI/API output is advisory and never verifies an incident. Absence of an alert does
not mean an area is safe. Items marked `is_mock` are development data.
"""


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        client = create_client(settings)
        app.state.client = client
        app.state.db = client[settings.mongodb_db]
        try:
            await ensure_indexes(app.state.db)
        except Exception as exc:  # noqa: BLE001 - start anyway; /health/ready reports the DB
            log.warning("Could not ensure MongoDB indexes at startup: %s", exc)
        task = None
        if settings.scheduler_enabled:
            ctx = PipelineContext(db=app.state.db, settings=settings, taxonomy=app.state.taxonomy)
            task = asyncio.create_task(scheduler_loop(ctx, app.state.source_registry))
        yield
        if task:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await client.close()

    app = FastAPI(title="CheqWorld Backend API", version=__version__, description=DESCRIPTION,
                  lifespan=lifespan)
    app.state.settings = settings
    app.state.api_keys = parse_api_keys(settings.api_keys)
    app.state.taxonomy = load_taxonomy(settings.config_dir)
    app.state.source_registry = load_sources(settings.config_dir)
    app.state.alert_rules = load_alert_rules(settings.config_dir)
    app.state.model_register = load_model_register(settings.config_dir)

    for module in (routes_health, routes_reports, routes_public, routes_moderation, routes_admin):
        app.include_router(module.router)
    return app


app = create_app()
