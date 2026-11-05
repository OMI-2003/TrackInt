"""Connector polling schedule, run by the background worker (never by the API process).

Every SCHEDULER_TICK_SECONDS one worker queues a `poll_source` job for each ENABLED, configured
connector whose `poll_interval_minutes` has passed; the worker then runs it like any other job.
A PostgreSQL advisory lock ensures that several workers never schedule at the same time, and a
source with a poll already queued or running is not queued again. Mock data is never fetched by
the schedule. Off unless SCHEDULER_ENABLED=true.

A poll is tried once per interval (no quick queue retries): a failing provider is simply tried
again at its next interval, so official providers are never polled faster than agreed.
"""

import logging
from datetime import timedelta
from typing import Any

from sqlalchemy import exists, func, select

from cheqworld.config_files import SourceConfig, load_sources
from cheqworld.connectors.registry import CONNECTORS
from cheqworld.core.enums import ConnectorState
from cheqworld.core.timeutil import utcnow
from cheqworld.db import repo
from cheqworld.db import tables as t
from cheqworld.ingestion.pipeline import PipelineContext
from cheqworld.jobs import queue
from cheqworld.jobs.runner import ConnectorNotRunnable, run_connector
from cheqworld.jobs.worker import PermanentJobError
from cheqworld.sources.service import connector_state

log = logging.getLogger(__name__)

POLL_SOURCE = "poll_source"
SCHEDULER_LOCK_ID = 74_053_118  # fixed key of the "cheqworld scheduler" advisory lock
RUNNABLE = {ConnectorState.CONFIGURED_UNVERIFIED, ConnectorState.LIVE_VERIFIED,
            ConnectorState.ERROR}


def _is_due(cfg: SourceConfig, runtime: dict[str, Any]) -> bool:
    last = max((ts for ts in (runtime.get("last_success_at"), runtime.get("last_error_at")) if ts),
               default=None)
    return last is None or utcnow() - last >= timedelta(minutes=cfg.poll_interval_minutes)


async def schedule_due_sources(ctx: PipelineContext, registry: dict[str, SourceConfig]
                               ) -> list[str]:
    """Queue a poll for every runnable source that is due. Returns the source ids queued
    (empty if another worker holds the scheduling lock)."""
    w = t.work_queue
    queued: list[str] = []
    async with ctx.engine.begin() as conn:
        locked = (await conn.execute(
            select(func.pg_try_advisory_xact_lock(SCHEDULER_LOCK_ID)))).scalar_one()
        if not locked:
            return queued
        for source_id in CONNECTORS:
            cfg = registry.get(source_id)
            if not cfg or not cfg.poll_interval_minutes:
                continue
            runtime = await repo.source_runtime(conn, source_id)
            if connector_state(cfg, ctx.settings, runtime) not in RUNNABLE:
                continue
            if not _is_due(cfg, runtime):
                continue
            pending = (await conn.execute(select(exists().where(
                w.c.kind == POLL_SOURCE, w.c.status.in_(["queued", "running"]),
                w.c.payload["source_id"].astext == source_id)))).scalar_one()
            if pending:
                continue
            await queue.enqueue(conn, POLL_SOURCE, payload={"source_id": source_id},
                                max_attempts=1)
            queued.append(source_id)
    return queued


async def poll_source_job(ctx: PipelineContext, job: dict[str, Any]) -> None:
    """Run one live poll. Failures are recorded (jobs table, source last_error) and end the job;
    the source is tried again at its next interval."""
    source_id = job["payload"].get("source_id")
    if not source_id:
        raise PermanentJobError("poll_source job has no source_id.")
    try:
        await run_connector(ctx, load_sources(ctx.settings.config_dir), source_id, mock=False,
                            triggered_by=f"worker:{job['locked_by']}")
    except ConnectorNotRunnable as exc:
        raise PermanentJobError(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - already logged by run_connector
        raise PermanentJobError(
            f"Poll of {source_id} failed ({exc.__class__.__name__}: {exc}); "
            "it is tried again at its regular interval.") from exc
