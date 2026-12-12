"""FastAPI application factory. Run with:  uvicorn cheqworld.main:app --reload"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from cheqworld import __version__
from cheqworld.api import (
    routes_admin,
    routes_auth,
    routes_health,
    routes_moderation,
    routes_monitor_page,
    routes_pages,
    routes_public,
    routes_push,
    routes_reports,
)
from cheqworld.auth import parse_api_keys
from cheqworld.config import PROJECT_ROOT, Settings, get_settings
from cheqworld.config_files import (
    load_alert_rules,
    load_model_register,
    load_sources,
    load_taxonomy,
)
from cheqworld.db import create_engine, database_status

log = logging.getLogger("cheqworld")

DESCRIPTION = """
Backend API for **CheqWorld - Uttarakhand Safety Intelligence (MVP)**.

* Public: submit community reports (text, photo, voice, video, document); read alerts with
  source freshness; nearby facilities; place lookup; route guidance (when OSRM is configured).
* Moderators: log in with `POST /v1/auth/login`, then send `Authorization: Bearer <token>`.
  Review queue, events, incidents, evidence, lifecycle, publishing.
* Admins: staff accounts, blocking report senders, connectors, verification, audit trail.
* Frontend guide with flows, examples, errors and display rules: `docs/FRONTEND_GUIDE.md`.

**Safety:** AI/API output is advisory and never verifies an incident. Absence of an alert does
not mean an area is safe. Items marked `is_mock` are development data.
"""


def migration_head() -> str | None:
    """Latest Alembic revision shipped with this code (checked by /health/ready)."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config()
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    return ScriptDirectory.from_config(cfg).get_current_head()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    if settings.push_strategy != "per_device":
        raise ValueError(f"PUSH_STRATEGY={settings.push_strategy!r}: only 'per_device' is built. "
                         "Firebase topics (approach B) is not built yet.")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine = create_engine(settings)
        app.state.engine = engine
        try:
            status = await database_status(engine)
            if status["revision"] != app.state.expected_revision:
                log.warning("Database schema is at %s, expected %s - run `cheqworld migrate`.",
                            status["revision"], app.state.expected_revision)
        except Exception as exc:  # noqa: BLE001 - start anyway; /health/ready reports the DB
            log.warning("PostgreSQL not reachable at startup: %s", exc.__class__.__name__)
        from cheqworld.screening.service import check_config
        if settings.screening_enabled and (problem := check_config(settings.config_dir)):
            log.error("Report filter config is broken - every report will be held: %s", problem)
        # Source polling runs in the background worker (`cheqworld worker`), never in the API:
        # with several API processes every one would poll every provider.
        yield
        await engine.dispose()

    app = FastAPI(title="CheqWorld Backend API", version=__version__, description=DESCRIPTION,
                  lifespan=lifespan)
    app.state.settings = settings
    app.state.api_keys = parse_api_keys(settings.api_keys)
    from cheqworld.api.limits import BodyLimitMiddleware, RateLimitMiddleware
    app.add_middleware(BodyLimitMiddleware, max_bytes=settings.max_request_mb * 1024 * 1024)
    if settings.rate_limit_per_minute > 0:
        app.add_middleware(RateLimitMiddleware, per_minute=settings.rate_limit_per_minute,
                           settings=settings)
    if settings.cors_origins:  # web frontends on another address (empty = none allowed)
        from fastapi.middleware.cors import CORSMiddleware

        app.add_middleware(
            CORSMiddleware,
            allow_origins=sorted(settings.cors_origin_list),
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "X-API-Key", "X-Reporter-Id"],
            expose_headers=["Retry-After"],
            allow_credentials=False,  # login token travels in a header, never in cookies
        )
    app.state.taxonomy = load_taxonomy(settings.config_dir)
    app.state.source_registry = load_sources(settings.config_dir)
    app.state.alert_rules = load_alert_rules(settings.config_dir)
    app.state.model_register = load_model_register(settings.config_dir)
    app.state.expected_revision = migration_head()

    for module in (routes_health, routes_reports, routes_public, routes_moderation, routes_admin,
                   routes_auth, routes_push, routes_monitor_page, routes_pages):
        app.include_router(module.router)
    return app


app = create_app()
