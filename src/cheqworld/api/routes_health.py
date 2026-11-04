from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from cheqworld import PIPELINE_VERSION, __version__
from cheqworld.api.deps import DB, SettingsDep
from cheqworld.core.timeutil import utcnow
from cheqworld.db import database_status

router = APIRouter(tags=["health"])


@router.get("/health", summary="Liveness check (process is up)")
async def health(settings: SettingsDep):
    return {"status": "ok", "version": __version__, "pipeline_version": PIPELINE_VERSION,
            "environment": settings.app_env, "mock_mode": settings.mock_mode, "time": utcnow()}


@router.get("/health/ready",
            summary="Readiness: PostgreSQL reachable, PostGIS present, migrations at head")
async def ready(request: Request, engine: DB):
    expected = request.app.state.expected_revision
    try:
        status = await database_status(engine)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "status": "unavailable", "database": exc.__class__.__name__})
    migrated = status["revision"] == expected
    body = {"status": "ready" if migrated else "migrations_pending", "database": "ok",
            "postgis": status["postgis"], "schema_revision": status["revision"],
            "expected_revision": expected}
    return body if migrated else JSONResponse(status_code=503, content=body)
