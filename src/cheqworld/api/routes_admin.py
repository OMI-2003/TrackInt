"""Admin endpoints: run connectors, mark a source verified, model register."""

from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from cheqworld.api.deps import DB, Ctx, Registry, SettingsDep
from cheqworld.auth import Actor, AdminActor, ModeratorActor
from cheqworld.connectors.base import ConnectorError
from cheqworld.core import audit
from cheqworld.core.timeutil import utcnow
from cheqworld.db import repo
from cheqworld.jobs.runner import ConnectorNotRunnable, run_connector
from cheqworld.models_ai.register import model_status

router = APIRouter(prefix="/v1", tags=["admin"])


@router.post("/sources/{source_id}/run", summary="Run a connector once (admin)")
async def run_source(source_id: str, ctx: Ctx, registry: Registry, mock: bool = False,
                     actor: Actor = AdminActor):
    try:
        result = await run_connector(ctx, registry, source_id, mock=mock,
                                     triggered_by=f"admin:{actor.id}")
    except ConnectorNotRunnable as exc:
        raise HTTPException(409, str(exc)) from exc
    except ConnectorError as exc:
        raise HTTPException(502, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - provider/network errors
        raise HTTPException(502, f"Connector failed: {exc.__class__.__name__}") from exc
    async with ctx.engine.begin() as conn:
        await audit.record(conn, actor, "source.run", "source", source_id, mock=mock,
                           summary=result)
    return result


class VerifyIn(BaseModel):
    evidence: str = Field(..., min_length=10, max_length=2000,
                          description="How the live connection was checked (who/when/what).")


@router.post("/sources/{source_id}/mark-verified",
             summary="Record that a live connector was manually verified (admin)")
async def mark_verified(source_id: str, body: VerifyIn, engine: DB, registry: Registry,
                        actor: Actor = AdminActor):
    if source_id not in registry:
        raise HTTPException(404, "Unknown source")
    async with engine.begin() as conn:
        runtime = await repo.source_runtime(conn, source_id)
        if registry[source_id].access != "self_hosted_software" \
                and not runtime.get("last_success_at"):
            raise HTTPException(409, "Source has never completed a successful live run.")
        await repo.upsert_source_runtime(conn, source_id, verified_at=utcnow(),
                                         verified_by=actor.id,
                                         verification_evidence=body.evidence)
        await audit.record(conn, actor, "source.verified", "source", source_id,
                           evidence=body.evidence)
    return {"source_id": source_id, "verified": True}


@router.get("/models", summary="Model register and readiness (moderator)")
async def models(request: Request, settings: SettingsDep, actor: Actor = ModeratorActor):
    return [model_status(m, settings) for m in request.app.state.model_register]


@router.get("/admin/monitor", summary="Live health: numbers and warnings (admin)")
async def monitor(engine: DB, settings: SettingsDep, registry: Registry,
                  window: Literal["1h", "24h", "7d"] = "24h", actor: Actor = AdminActor):
    from cheqworld.monitoring.service import snapshot

    async with engine.connect() as conn:
        return await snapshot(conn, settings, registry, window, utcnow())
