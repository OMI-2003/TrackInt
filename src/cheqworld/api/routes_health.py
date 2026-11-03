from fastapi import APIRouter
from fastapi.responses import JSONResponse

from cheqworld import PIPELINE_VERSION, __version__
from cheqworld.api.deps import DB, SettingsDep
from cheqworld.core.timeutil import utcnow

router = APIRouter(tags=["health"])


@router.get("/health", summary="Liveness check (process is up)")
async def health(settings: SettingsDep):
    return {"status": "ok", "version": __version__, "pipeline_version": PIPELINE_VERSION,
            "environment": settings.app_env, "mock_mode": settings.mock_mode, "time": utcnow()}


@router.get("/health/ready", summary="Readiness check (database reachable)")
async def ready(db: DB):
    try:
        await db.command("ping")
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503,
                            content={"status": "unavailable", "database": exc.__class__.__name__})
    return {"status": "ready", "database": "ok"}
