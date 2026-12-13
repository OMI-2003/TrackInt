"""Run a connector once: fetch -> (store original + pipeline, one transaction per item).
Each run is recorded in the `jobs` table; source freshness is updated in `sources`."""

import asyncio
import logging
from typing import Any

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from cheqworld.config_files import SourceConfig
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


class DbFetchState:
    """FetchState for one live run. ETags are kept in memory and written to `http_cache` only by
    save(), after every item has been stored: otherwise a later 304 could hide unstored items."""

    def __init__(self, engine, source_id: str):
        self.engine, self.source_id = engine, source_id
        self.pending: dict[str, tuple[str | None, int]] = {}
        self.notes: dict[str, int] = {}

    def report(self, key: str, value: int) -> None:
        self.notes[key] = self.notes.get(key, 0) + value

    async def etag_for(self, url: str) -> str | None:
        async with self.engine.connect() as conn:
            return (await conn.execute(
                select(t.http_cache.c.etag).where(t.http_cache.c.url == url))).scalar()

    def remember_etag(self, url: str, etag: str | None, status: int) -> None:
        self.pending[url] = (etag, status)

    async def has_fetched(self, url: str) -> bool:
        async with self.engine.connect() as conn:
            return (await conn.execute(
                select(t.http_cache.c.url).where(t.http_cache.c.url == url))).first() is not None

    async def save(self) -> None:
        if not self.pending:
            return
        async with self.engine.begin() as conn:
            for url, (etag, status) in self.pending.items():
                values = {"etag": etag, "last_status": status, "checked_at": func.now()}
                await conn.execute(pg_insert(t.http_cache).values(url=url, **values)
                                   .on_conflict_do_update(index_elements=["url"], set_=values))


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
    state = DbFetchState(ctx.engine, source_id)
    try:
        if mock:
            items = connector.fetch_mock(ctx.settings, now)
        else:
            async with httpx.AsyncClient(timeout=ctx.settings.http_timeout_s,
                                         headers={"User-Agent": "CheqWorld-MVP/0.1"}) as client:
                if connector.uses_fetch_state:
                    items = await connector.fetch_live(client, ctx.settings, now, state=state)
                else:
                    items = await connector.fetch_live(client, ctx.settings, now)
        summary.update(state.notes)  # e.g. rejected_documents, visible in the jobs log
        if connector.produces == "facts":   # forecast numbers (11 Dec 2026): no pipeline
            from cheqworld.conditions.store import save_run
            summary["fetched"] = summary["new"] = len(items.facts)
            async with ctx.engine.begin() as conn:
                await save_run(conn, source_id, items, now, is_mock=mock)
            items = []
        else:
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
        await state.save()  # every item is stored: now the provider's ETags may be kept
    except asyncio.CancelledError:
        # Stopped by the worker's poll time limit (review 23 Nov 2026): record it like a failed
        # poll, so the scheduler waits for the regular interval and /monitor shows it.
        message = "Stopped by the poll time limit; tried again at its regular interval"
        async with ctx.engine.begin() as conn:
            await conn.execute(update(t.jobs).where(t.jobs.c.id == job.id).values(
                status=JobStatus.FAILED.value, finished_at=utcnow(), error=message,
                summary=summary))
            if not mock:
                await repo.upsert_source_runtime(conn, source_id, last_error_at=utcnow(),
                                                 last_error=message)
        log.warning("Connector %s: %s", source_id, message)
        raise
    except Exception as exc:  # noqa: BLE001 - any failure is recorded, then raised again
        # Not only ConnectorError / HTTP / ValueError (12 Dec 2026): an unexpected error (e.g. an
        # XML ParseError) once left the job "running" and the source polled every minute.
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
