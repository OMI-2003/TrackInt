"""Background worker: takes jobs from `work_queue` and runs the handler for each job's kind.

Runs as its own process (separate from the API). Several workers may run at once; the queue
guarantees each job is claimed by only one of them. Handlers (listed in default_handlers) must
be safe to repeat (see jobs/queue.py).
"""

import asyncio
import logging
import os
import socket
import time
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from cheqworld.ingestion.pipeline import PipelineContext
from cheqworld.jobs import queue
from cheqworld.schemas.common import new_id

log = logging.getLogger(__name__)

Job = dict[str, Any]
Handler = Callable[[PipelineContext, Job], Awaitable[None]]

RELEASE_EVERY_S = 60


def default_handlers() -> dict[str, Handler]:
    """kind -> handler for every kind of background work (imported here to avoid import loops)."""
    from cheqworld.ingestion.report_job import PROCESS_REPORT, process_report_job

    return {PROCESS_REPORT: process_report_job}


class PermanentJobError(Exception):
    """An error that retrying cannot fix (bad input, unknown job kind): the job becomes failed."""


def new_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{new_id()[:6]}"


async def run_once(ctx: PipelineContext, worker_id: str,
                   handlers: dict[str, Handler] | None = None) -> Job | None:
    """Claim and run one job. Returns the job with its final status, or None if none was ready."""
    handlers = default_handlers() if handlers is None else handlers
    async with ctx.engine.begin() as conn:
        job = await queue.claim_next(conn, worker_id)
    if job is None:
        return None

    handler = handlers.get(job["kind"])
    try:
        if handler is None:
            raise PermanentJobError(f"No handler for job kind '{job['kind']}'.")
        await handler(ctx, job)
    except PermanentJobError as exc:
        error, retryable = str(exc), False
    except Exception as exc:  # noqa: BLE001 - any handler error is recorded and retried
        error, retryable = f"{exc.__class__.__name__}: {exc}", True
        log.exception("Job %s (%s) failed on attempt %s", job["id"], job["kind"],
                      job["attempts"])
    else:
        async with ctx.engine.begin() as conn:
            done = await queue.complete(conn, job)
        return {**job, "status": "succeeded" if done else "claim_lost"}

    async with ctx.engine.begin() as conn:
        status = await queue.fail(conn, job, error, retryable=retryable)
    return {**job, "status": status or "claim_lost", "last_error": error}


async def drain(ctx: PipelineContext, *, worker_id: str | None = None,
                handlers: dict[str, Handler] | None = None) -> list[Job]:
    """Release abandoned jobs, then run every job that is ready now and return them. Jobs waiting
    for a later retry are left for the next run."""
    worker_id = worker_id or new_worker_id()
    async with ctx.engine.begin() as conn:
        await queue.release_stale(conn, timedelta(minutes=ctx.settings.worker_lease_minutes))
    done = []
    while (job := await run_once(ctx, worker_id, handlers)) is not None:
        done.append(job)
    return done


async def run_forever(ctx: PipelineContext, *, worker_id: str | None = None,
                      handlers: dict[str, Handler] | None = None,
                      stop: asyncio.Event | None = None) -> None:
    """Run jobs until `stop` is set. Waits WORKER_POLL_SECONDS when idle and regularly returns
    jobs abandoned by crashed workers to the queue."""
    worker_id = worker_id or new_worker_id()
    stop = stop or asyncio.Event()
    lease = timedelta(minutes=ctx.settings.worker_lease_minutes)
    last_release = float("-inf")
    log.info("Worker %s started", worker_id)
    while not stop.is_set():
        if time.monotonic() - last_release >= RELEASE_EVERY_S:
            last_release = time.monotonic()
            try:
                async with ctx.engine.begin() as conn:
                    released = await queue.release_stale(conn, lease)
                if released:
                    log.warning("Released %s abandoned job(s)", released)
            except Exception:  # noqa: BLE001 - keep the worker alive (e.g. database restarting)
                log.exception("Releasing abandoned jobs failed")
        try:
            job = await run_once(ctx, worker_id, handlers)
        except Exception:  # noqa: BLE001 - e.g. database unreachable; try again after a pause
            log.exception("Worker loop error")
            job = None
        if job is None:
            try:
                await asyncio.wait_for(stop.wait(), timeout=ctx.settings.worker_poll_seconds)
            except TimeoutError:
                pass
    log.info("Worker %s stopped", worker_id)
