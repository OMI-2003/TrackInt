"""PostgreSQL-backed work queue (table `work_queue`, migration 0002).

Jobs are claimed with SELECT ... FOR UPDATE SKIP LOCKED, so several workers never take the same
job. Every function takes an open connection; callers own the transaction. Times come from the
database clock (now()), so workers on different machines agree.

A job's handler may run more than once (e.g. the worker crashes after the handler finished but
before `complete`), so handlers must be safe to repeat.
"""

from datetime import timedelta
from typing import Any

from sqlalchemy import case, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from cheqworld.db import Conn
from cheqworld.db import tables as t
from cheqworld.schemas.common import new_id

q = t.work_queue

STATUSES = ("queued", "running", "succeeded", "failed", "dead")
RETRY_BASE_SECONDS = 30
RETRY_MAX_SECONDS = 3600
MAX_ERROR_CHARS = 2000


def retry_delay(attempts: int) -> timedelta:
    """Wait before the next try: 30 s, 1 min, 2 min, ... capped at 1 hour."""
    return timedelta(seconds=min(RETRY_BASE_SECONDS * 2 ** max(attempts - 1, 0),
                                 RETRY_MAX_SECONDS))


async def enqueue(
    conn: Conn,
    kind: str,
    *,
    raw_item_id: str | None = None,
    payload: dict[str, Any] | None = None,
    max_attempts: int | None = None,
    delay: timedelta | None = None,
) -> str | None:
    """Add a job. Returns its id, or None if this report is already queued for this kind."""
    values: dict[str, Any] = {"id": new_id(), "kind": kind, "raw_item_id": raw_item_id,
                              "payload": payload or {}}
    if max_attempts is not None:
        values["max_attempts"] = max_attempts
    if delay is not None:
        values["run_after"] = func.now() + delay
    stmt = (pg_insert(q).values(**values)
            .on_conflict_do_nothing(index_elements=[q.c.kind, q.c.raw_item_id],
                                    index_where=q.c.raw_item_id.isnot(None))
            .returning(q.c.id))
    return (await conn.execute(stmt)).scalar_one_or_none()


async def claim_next(conn: Conn, worker_id: str, *, kinds: frozenset[str] | None = None,
                     exclude: frozenset[str] | None = None) -> dict[str, Any] | None:
    """Take the oldest ready job and mark it running for `worker_id` (None if nothing is ready).
    `kinds` / `exclude` limit which kinds this worker lane takes (23 Nov 2026: reports never wait
    behind feed polls)."""
    where = [q.c.status == "queued", q.c.run_after <= func.now()]
    if kinds is not None:
        where.append(q.c.kind.in_(sorted(kinds)))
    if exclude:
        where.append(q.c.kind.notin_(sorted(exclude)))
    pick = (select(q.c.id)
            .where(*where)
            .order_by(q.c.run_after, q.c.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
            .scalar_subquery())
    stmt = (update(q).where(q.c.id == pick)
            .values(status="running", locked_by=worker_id, locked_at=func.now(),
                    attempts=q.c.attempts + 1, updated_at=func.now())
            .returning(*q.c))
    row = (await conn.execute(stmt)).mappings().first()
    return dict(row) if row else None


def _still_ours(job: dict[str, Any]):
    """Only the worker holding this claim may finish it (a released job may be re-claimed)."""
    return (q.c.id == job["id"], q.c.status == "running", q.c.locked_by == job["locked_by"],
            q.c.attempts == job["attempts"])


async def complete(conn: Conn, job: dict[str, Any]) -> bool:
    """Mark a claimed job succeeded. False if the claim was lost (job released meanwhile)."""
    result = await conn.execute(update(q).where(*_still_ours(job)).values(
        status="succeeded", finished_at=func.now(), updated_at=func.now()))
    return result.rowcount == 1


async def fail(
    conn: Conn, job: dict[str, Any], error: str, *, retryable: bool = True
) -> str | None:
    """Record a failed try. Returns the new status (queued / dead / failed), or None if the claim
    was lost. Retryable errors wait retry_delay() and run again until max_attempts (then dead);
    non-retryable errors become failed at once."""
    if not retryable:
        status = "failed"
    elif job["attempts"] >= job["max_attempts"]:
        status = "dead"
    else:
        status = "queued"
    values: dict[str, Any] = {"status": status, "last_error": error[:MAX_ERROR_CHARS],
                              "updated_at": func.now()}
    if status == "queued":
        values.update(run_after=func.now() + retry_delay(job["attempts"]), locked_by=None,
                      locked_at=None)
    else:
        values["finished_at"] = func.now()
    result = await conn.execute(update(q).where(*_still_ours(job)).values(**values))
    return status if result.rowcount == 1 else None


async def release_stale(conn: Conn, lease: timedelta) -> int:
    """Return jobs left running longer than `lease` (their worker crashed or was stopped) to the
    queue, or mark them dead if they have used all attempts. Returns how many were released."""
    exhausted = q.c.attempts >= q.c.max_attempts
    result = await conn.execute(
        update(q)
        .where(q.c.status == "running", q.c.locked_at < func.now() - lease)
        .values(status=case((exhausted, "dead"), else_="queued"),
                finished_at=case((exhausted, func.now()), else_=None),
                run_after=func.now(), locked_by=None, locked_at=None, updated_at=func.now(),
                last_error="Worker lease expired (worker crashed or was stopped).")
    )
    return result.rowcount


async def queue_stats(conn: Conn) -> dict[str, Any]:
    """Queue length per status and the age of the oldest ready job (basic monitoring)."""
    counts = {status: 0 for status in STATUSES}
    for status, n in await conn.execute(select(q.c.status, func.count()).group_by(q.c.status)):
        counts[status] = n
    ready = q.c.status == "queued"
    age = (await conn.execute(
        select(func.extract("epoch", func.now() - func.min(q.c.run_after)))
        .where(ready, q.c.run_after <= func.now())
    )).scalar_one_or_none()
    return {"counts": counts, "oldest_ready_age_s": float(age) if age is not None else None}


def _ended_at():
    """When a finished job ended (older rows may lack finished_at: use updated_at)."""
    return func.coalesce(q.c.finished_at, q.c.updated_at)


async def cleanup_finished(conn: Conn, keep_days: int) -> int:
    """Delete finished jobs (succeeded / failed / dead) that ended more than `keep_days` ago.
    Queued and running jobs are never touched. Failed / given-up report jobs are kept:
    GET /v1/reports/{id} answers 'failed' from them. Returns how many rows were deleted."""
    report_failed = (q.c.kind == "process_report") & q.c.status.in_(("failed", "dead"))
    result = await conn.execute(q.delete().where(
        q.c.status.in_(("succeeded", "failed", "dead")),
        _ended_at() < func.now() - timedelta(days=keep_days),
        ~report_failed))
    return result.rowcount


async def recent_failures(conn: Conn, hours: int = 24) -> dict[str, int]:
    """Failed / given-up jobs of the last `hours`: feed checks apart from report and push jobs
    (a failed feed check is tried again at its next interval; a failed report is not)."""
    is_feed = q.c.kind == "poll_source"
    out = {"feed_checks": 0, "reports_and_push": 0}
    for feed, n in await conn.execute(
            select(is_feed, func.count())
            .where(q.c.status.in_(("failed", "dead")),
                   _ended_at() >= func.now() - timedelta(hours=hours))
            .group_by(is_feed)):
        out["feed_checks" if feed else "reports_and_push"] = n
    return out
