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

from cheqworld.classification.zero_shot import get_category_model
from cheqworld.core.timeutil import utcnow
from cheqworld.ingestion.pipeline import PipelineContext
from cheqworld.jobs import queue
from cheqworld.schemas.common import new_id

log = logging.getLogger(__name__)

Job = dict[str, Any]
Handler = Callable[[PipelineContext, Job], Awaitable[None]]

RELEASE_EVERY_S = 60
CLEANUP_EVERY_S = 3600  # intake privacy cleanup (sender hashes past retention)
POLL_KIND = "poll_source"   # = jobs.scheduler.POLL_SOURCE (not imported: import loop)
STILL_FAILING_EVERY_S = 300  # while the database is down: one short log line this often


def default_handlers() -> dict[str, Handler]:
    """kind -> handler for every kind of background work (imported here to avoid import loops)."""
    from cheqworld.ingestion.report_job import PROCESS_REPORT, process_report_job
    from cheqworld.jobs.scheduler import POLL_SOURCE, poll_source_job
    from cheqworld.notifications.deliver import SEND_NOTIFICATION, deliver_job

    return {PROCESS_REPORT: process_report_job, POLL_SOURCE: poll_source_job,
            SEND_NOTIFICATION: deliver_job}


async def _schedule_polls(ctx: PipelineContext) -> None:
    from cheqworld.config_files import load_sources
    from cheqworld.jobs.scheduler import schedule_due_sources

    queued = await schedule_due_sources(ctx, load_sources(ctx.settings.config_dir))
    if queued:
        log.info("Queued polls for: %s", ", ".join(queued))


class RetryLater(Exception):
    """An expected, temporary condition (e.g. some push devices failed): retried later and
    logged as a warning, without a traceback."""


class PermanentJobError(Exception):
    """An error that retrying cannot fix (bad input, unknown job kind): the job becomes failed."""


def new_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{new_id()[:6]}"


async def run_once(ctx: PipelineContext, worker_id: str,
                   handlers: dict[str, Handler] | None = None, *,
                   kinds: frozenset[str] | None = None,
                   exclude: frozenset[str] | None = None) -> Job | None:
    """Claim and run one job. Returns the job with its final status, or None if none was ready.
    A feed poll is stopped after `poll_time_limit_s` (it is tried again at its next interval)."""
    handlers = default_handlers() if handlers is None else handlers
    async with ctx.engine.begin() as conn:
        job = await queue.claim_next(conn, worker_id, kinds=kinds, exclude=exclude)
    if job is None:
        return None

    handler = handlers.get(job["kind"])
    try:
        if handler is None:
            raise PermanentJobError(f"No handler for job kind '{job['kind']}'.")
        if job["kind"] == POLL_KIND:
            await _poll_with_limit(ctx, job, handler)
        else:
            await handler(ctx, job)
    except PermanentJobError as exc:
        error, retryable = str(exc), False
    except RetryLater as exc:
        error, retryable = str(exc), True
        log.warning("Job %s (%s) will be retried: %s", job["id"], job["kind"], exc)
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


async def _poll_with_limit(ctx: PipelineContext, job: Job, handler: Handler) -> None:
    """Only a feed poll has a time limit; the poll records the stop on its source (runner), so
    the scheduler waits for the regular interval (review 23 Nov 2026)."""
    limit = ctx.settings.poll_time_limit_s
    try:
        await asyncio.wait_for(handler(ctx, job), timeout=limit)
    except TimeoutError as exc:
        log.warning("Job %s (%s) stopped after %g s", job["id"], job["kind"], limit)
        raise PermanentJobError(f"Poll took longer than {limit:g} s and was stopped; it is "
                                "tried again at its regular interval.") from exc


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


async def _pause(stop: asyncio.Event, seconds: float) -> None:
    """Wait `seconds`, or less if the worker is asked to stop."""
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except TimeoutError:
        pass


class _Outage:
    """Shared by both lanes while the database (or anything else in the loop) keeps failing:
    the full error is logged once, then one short line every 5 minutes, and the wait between
    attempts doubles up to `worker_max_backoff_s` (23 Nov 2026: one night with the database off
    wrote 1,445 tracebacks, 12 MB)."""

    def __init__(self) -> None:
        self.failures, self.since, self.last_line = 0, 0.0, float("-inf")

    def failed(self, exc: BaseException, settings,
               what: str = "Worker loop error") -> float:
        self.failures += 1
        now = time.monotonic()
        if self.failures == 1:
            self.since = self.last_line = now
            log.exception("%s; trying again, waiting longer each time", what)
        elif now - self.last_line >= STILL_FAILING_EVERY_S:
            self.last_line = now
            log.warning("Worker loop still failing (%s attempts): %s: %s", self.failures,
                        exc.__class__.__name__, exc)
        return min(settings.worker_max_backoff_s,
                   settings.worker_poll_seconds * 2 ** self.failures)

    def ok(self) -> None:
        if self.failures:
            log.info("Worker recovered after %.0f s (%s failed attempts)",
                     time.monotonic() - self.since, self.failures)
            self.failures = 0


async def preload_models(ctx: PipelineContext) -> None:
    """Load the report-type model when the worker starts, not on the first report (23 Nov 2026:
    the first report after a start took 6.9 s, 3.6 s of it loading). Never stops the worker."""
    if not ctx.settings.category_model_enabled:
        return
    started = time.monotonic()
    try:
        model = await asyncio.to_thread(get_category_model, ctx.settings)
    except Exception:  # noqa: BLE001 - reports are still processed with keyword rules
        log.exception("Category model could not be loaded at start; keyword rules only")
        return
    if model is not None:
        log.info("Category model ready (%.1f s)", time.monotonic() - started)


async def run_forever(ctx: PipelineContext, *, worker_id: str | None = None,
                      handlers: dict[str, Handler] | None = None,
                      stop: asyncio.Event | None = None) -> None:
    """Run jobs until `stop` is set, in two lanes at once (23 Nov 2026): one for reports, push
    sending and housekeeping, one for feed polls only - a citizen report never waits behind a
    slow feed poll. Each lane waits WORKER_POLL_SECONDS when idle. The first lane also returns
    jobs abandoned by crashed workers to the queue and, if SCHEDULER_ENABLED, queues due source
    polls every SCHEDULER_TICK_SECONDS."""
    worker_id = worker_id or new_worker_id()
    stop = stop or asyncio.Event()
    log.info("Worker %s started (source polling %s)", worker_id,
             "on" if ctx.settings.scheduler_enabled else "off")
    from cheqworld.screening.service import check_config
    if ctx.settings.screening_enabled and (problem := check_config(ctx.settings.config_dir)):
        log.error("Report filter config is broken - every report will be held: %s", problem)
    await preload_models(ctx)
    outage = _Outage()
    polls = frozenset({POLL_KIND})
    await asyncio.gather(
        _lane(ctx, worker_id, handlers, stop, outage, exclude=polls, housekeeping=True),
        _lane(ctx, f"{worker_id}:polls", handlers, stop, outage, kinds=polls,
              housekeeping=False))
    log.info("Worker %s stopped", worker_id)


async def _lane(ctx: PipelineContext, worker_id: str, handlers: dict[str, Handler] | None,
                stop: asyncio.Event, outage: _Outage, *, kinds: frozenset[str] | None = None,
                exclude: frozenset[str] | None = None, housekeeping: bool) -> None:
    lease = timedelta(minutes=ctx.settings.worker_lease_minutes)
    last_release = last_schedule = last_cleanup = float("-inf")
    while not stop.is_set():
        # While the loop keeps failing (e.g. database down) housekeeping waits too, and its
        # errors go through the same "log once" state (review 23 Nov 2026).
        if housekeeping and not outage.failures:
            if ctx.settings.scheduler_enabled and \
                    time.monotonic() - last_schedule >= ctx.settings.scheduler_tick_seconds:
                last_schedule = time.monotonic()
                try:
                    await _schedule_polls(ctx)
                except Exception as exc:  # noqa: BLE001 - keep the worker alive
                    outage.failed(exc, ctx.settings, "Scheduling source polls failed")
            if time.monotonic() - last_cleanup >= CLEANUP_EVERY_S:
                last_cleanup = time.monotonic()
                try:
                    from cheqworld.config_files import load_alert_rules
                    from cheqworld.fast_alerts.followup import escalate_unconfirmed
                    from cheqworld.fast_alerts.groups import expire_stale
                    from cheqworld.fast_alerts.queue_tools import (
                        auto_close_noise,
                        close_waiting,
                        tidy_background,
                    )
                    from cheqworld.intake import cleanup
                    from cheqworld.notifications.deliver import cleanup_push
                    from cheqworld.review.service import end_quiet_incidents

                    async with ctx.engine.begin() as conn:
                        removed = await cleanup(conn, ctx.settings, utcnow())
                        rules = load_alert_rules(ctx.settings.config_dir)
                        closed = await auto_close_noise(conn, ctx.settings, rules, utcnow())
                        closed += await tidy_background(conn, ctx.settings, rules, utcnow())
                        closed += await close_waiting(conn, ctx.settings, rules, utcnow())
                        await escalate_unconfirmed(conn, ctx.settings, rules, utcnow())
                        hidden = await expire_stale(conn, ctx.settings, rules, utcnow())
                        ended = await end_quiet_incidents(conn, ctx.settings, rules, utcnow())
                        pushed = await cleanup_push(conn, utcnow())
                    if any(pushed.values()):
                        log.info("Push cleanup: %s", pushed)
                    if any(removed.values()):
                        log.info("Intake cleanup: %s", removed)
                    if closed:
                        log.info("Closed %s task(s) automatically (low-priority noise, news / "
                                 "satellite items, or anything waiting longer than %s h)", closed,
                                 rules.review_queue["close_waiting_after_hours"])
                    if hidden:
                        log.info("Hid %s unverified group(s) after 6 h without a decision", hidden)
                    if ended:
                        log.info("Ended %s confirmed alert(s) after %s h without activity",
                                 len(ended), rules.confirmed_alerts[
                                     "end_after_hours_without_activity"])
                except Exception as exc:  # noqa: BLE001 - keep the worker alive
                    outage.failed(exc, ctx.settings, "Housekeeping failed")
                # Own transaction (review 2 Dec 2026): an error here never undoes the steps above.
                try:
                    async with ctx.engine.begin() as conn:
                        jobs_removed = await queue.cleanup_finished(
                            conn, ctx.settings.work_queue_keep_days)
                    if jobs_removed:
                        log.info("Removed %s finished job(s) older than %s days from the work "
                                 "queue", jobs_removed, ctx.settings.work_queue_keep_days)
                except Exception as exc:  # noqa: BLE001 - keep the worker alive
                    outage.failed(exc, ctx.settings, "Cleaning old work queue jobs failed")
                try:   # forecast runs older than 30 days (11 Dec 2026)
                    from cheqworld.conditions.store import cleanup_runs
                    async with ctx.engine.begin() as conn:
                        await cleanup_runs(conn, utcnow())
                except Exception as exc:  # noqa: BLE001 - keep the worker alive
                    outage.failed(exc, ctx.settings, "Cleaning old forecast runs failed")
            if time.monotonic() - last_release >= RELEASE_EVERY_S:
                last_release = time.monotonic()
                try:
                    async with ctx.engine.begin() as conn:
                        released = await queue.release_stale(conn, lease)
                    if released:
                        log.warning("Released %s abandoned job(s)", released)
                except Exception as exc:  # noqa: BLE001 - keep the worker alive
                    outage.failed(exc, ctx.settings, "Releasing abandoned jobs failed")
        try:
            job = await run_once(ctx, worker_id, handlers, kinds=kinds, exclude=exclude)
        except Exception as exc:  # noqa: BLE001 - e.g. database unreachable; try again later
            await _pause(stop, outage.failed(exc, ctx.settings))
            continue
        outage.ok()
        if job is None:
            await _pause(stop, ctx.settings.worker_poll_seconds)
