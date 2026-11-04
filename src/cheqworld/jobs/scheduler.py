"""Minimal in-process interval scheduler (no Redis/Celery). Single API process assumed;
job runs are recorded in the PostgreSQL `jobs` table.

Runs each ENABLED, configured connector at its `poll_interval_minutes`. Mock data is never
fetched by the scheduler. Disabled with SCHEDULER_ENABLED=false (the default).
"""

import asyncio
import logging
from datetime import timedelta

from cheqworld.config_files import SourceConfig
from cheqworld.connectors.registry import CONNECTORS
from cheqworld.core.enums import ConnectorState
from cheqworld.core.timeutil import utcnow
from cheqworld.db import repo
from cheqworld.ingestion.pipeline import PipelineContext
from cheqworld.jobs.runner import run_connector
from cheqworld.sources.service import connector_state

log = logging.getLogger(__name__)
RUNNABLE = {ConnectorState.CONFIGURED_UNVERIFIED, ConnectorState.LIVE_VERIFIED,
            ConnectorState.ERROR}


async def _tick(ctx: PipelineContext, registry: dict[str, SourceConfig]) -> None:
    now = utcnow()
    for source_id in CONNECTORS:
        cfg = registry.get(source_id)
        if not cfg or not cfg.poll_interval_minutes:
            continue
        async with ctx.engine.connect() as conn:
            runtime = await repo.source_runtime(conn, source_id)
        if connector_state(cfg, ctx.settings, runtime) not in RUNNABLE:
            continue
        last = max((t for t in (runtime.get("last_success_at"), runtime.get("last_error_at")) if t),
                   default=None)
        if last and now - last < timedelta(minutes=cfg.poll_interval_minutes):
            continue
        try:
            await run_connector(ctx, registry, source_id, mock=False, triggered_by="scheduler")
        except Exception:  # noqa: BLE001 - one failing source must not stop the others
            log.exception("Scheduled run of %s failed", source_id)


async def scheduler_loop(ctx: PipelineContext, registry: dict[str, SourceConfig]) -> None:
    log.info("Scheduler started (tick %ss)", ctx.settings.scheduler_tick_seconds)
    while True:
        try:
            await _tick(ctx, registry)
        except Exception:  # noqa: BLE001
            log.exception("Scheduler tick failed")
        await asyncio.sleep(ctx.settings.scheduler_tick_seconds)
