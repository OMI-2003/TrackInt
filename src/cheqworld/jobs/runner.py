"""Run a connector once: fetch -> (store original + pipeline, one transaction per item).
Each run is recorded in the `jobs` table; source freshness is updated in `sources`."""

import logging
from typing import Any

import httpx
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from cheqworld.config_files import SourceConfig
from cheqworld.connectors.base import ConnectorError
from cheqworld.connectors.registry import CONNECTORS
from cheqworld.core.enums import ConnectorState, JobStatus
from cheqworld.core.timeutil import utcnow
from cheqworld.db import repo
from cheqworld.db import tables as t
from cheqworld.ingestion.pipeline import PipelineContext, ingest
from cheqworld.schemas.records import JobRecord
from cheqworld.sources.service import connector_state

log = logging.getLogger(__name__)


class ConnectorNotRunnable(RuntimeError):
    pass


async def run_connector(
    ctx: PipelineContext,
    registry: dict[str, SourceConfig],
    source_id: str,
    *,
    mock: bool,
    triggered_by: str,
) -> dict[str, Any]:
    connector = CONNECTORS.get(source_id)
    cfg = registry.get(source_id)
    if connector is None or cfg is None:
        raise ConnectorNotRunnable(f"No connector implemented for '{source_id}'.")
    if mock and not ctx.settings.mock_mode:
        raise ConnectorNotRunnable("Mock runs are only allowed when MOCK_MODE=true.")
    if not mock:
        async with ctx.engine.connect() as conn:
            runtime = await repo.source_runtime(conn, source_id)
        state = connector_state(cfg, ctx.settings, runtime)
        if state not in {ConnectorState.CONFIGURED_UNVERIFIED, ConnectorState.LIVE_VERIFIED,
                         ConnectorState.ERROR}:
            raise ConnectorNotRunnable(f"Source '{source_id}' is {state}: {cfg.pending}")

    job = JobRecord(name=f"connector:{source_id}{':mock' if mock else ''}",
                    triggered_by=triggered_by)
    async with ctx.engine.begin() as conn:
        await repo.insert_job(conn, job)
    now = utcnow()
    summary = {"fetched": 0, "new": 0, "skipped_existing": 0, "review_required": 0}
    try:
        if mock:
            items = connector.fetch_mock(ctx.settings, now)
        else:
            async with httpx.AsyncClient(timeout=ctx.settings.http_timeout_s,
                                         headers={"User-Agent": "CheqWorld-MVP/0.1"}) as client:
                items = await connector.fetch_live(client, ctx.settings, now)
        summary["fetched"] = len(items)
        for raw in items:
            async with ctx.engine.connect() as conn:
                exists = raw.external_id is not None and await repo.raw_item_exists(
                    conn, raw.source.id, raw.external_id, raw.is_mock)
            if exists:
                summary["skipped_existing"] += 1
                continue
            try:
                event = await ingest(ctx, raw)
            except IntegrityError:  # same provider item inserted concurrently
                summary["skipped_existing"] += 1
                continue
            summary["new"] += 1
            summary["review_required"] += int(event.review.required)
    except (ConnectorError, httpx.HTTPError, ValueError) as exc:
        message = f"{exc.__class__.__name__}: {exc}"[:500]
        async with ctx.engine.begin() as conn:
            await conn.execute(update(t.jobs).where(t.jobs.c.id == job.id).values(
                status=JobStatus.FAILED.value, finished_at=utcnow(), error=message,
                summary=summary))
            if not mock:
                await repo.upsert_source_runtime(conn, source_id, last_error_at=utcnow(),
                                                 last_error=message)
        log.warning("Connector %s failed: %s", source_id, message)
        raise

    async with ctx.engine.begin() as conn:
        await conn.execute(update(t.jobs).where(t.jobs.c.id == job.id).values(
            status=JobStatus.SUCCEEDED.value, finished_at=utcnow(), summary=summary))
        field = "last_mock_run_at" if mock else "last_success_at"
        await repo.upsert_source_runtime(conn, source_id, **{field: utcnow()},
                                         last_summary=summary)
    return {"job_id": job.id, "source_id": source_id, "mock": mock, **summary}
