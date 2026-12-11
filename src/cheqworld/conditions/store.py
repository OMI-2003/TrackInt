"""Storing fact runs (the raw answer + its facts) and reading the latest run per source."""

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select

from cheqworld.conditions.facts import Fact, FactBatch
from cheqworld.db import Conn
from cheqworld.db import tables as t


async def save_run(conn: Conn, source_id: str, batch: FactBatch, fetched_at: datetime,
                   is_mock: bool) -> str:
    run_id = str(uuid.uuid4())
    await conn.execute(t.fact_runs.insert().values(
        id=run_id, source_id=source_id, fetched_at=fetched_at, is_mock=is_mock,
        payload=batch.payload, fact_count=len(batch.facts)))
    if batch.facts:
        await conn.execute(t.facts.insert(), [
            {"run_id": run_id, "source_id": source_id, "kind": f.kind, "place_key": f.place_key,
             "value": f.value, "unit": f.unit, "window_start": f.window_start,
             "window_end": f.window_end, "extra": f.extra, "is_mock": is_mock}
            for f in batch.facts])
    return run_id


async def latest_run(conn: Conn, source_id: str, is_mock: bool) -> dict[str, Any] | None:
    r = t.fact_runs
    row = (await conn.execute(
        select(r.c.id, r.c.fetched_at, r.c.is_mock).where(
            r.c.source_id == source_id, r.c.is_mock.is_(is_mock))
        .order_by(r.c.fetched_at.desc()).limit(1))).mappings().first()
    return dict(row) if row else None


async def facts_of_run(conn: Conn, run_id: str) -> list[Fact]:
    f = t.facts
    rows = (await conn.execute(select(f).where(f.c.run_id == run_id).order_by(f.c.id))).mappings()
    return [Fact(kind=r["kind"], place_key=r["place_key"], value=r["value"], unit=r["unit"],
                 window_start=r["window_start"], window_end=r["window_end"],
                 extra=r["extra"] or {}) for r in rows]


async def cleanup_runs(conn: Conn, now: datetime, keep_days: int = 30) -> int:
    """Delete runs (and their facts) older than keep_days. 30 days keeps every recent advisory
    reproducible from its stored inputs."""
    res = await conn.execute(delete(t.fact_runs).where(
        t.fact_runs.c.fetched_at < now - timedelta(days=keep_days)))
    return res.rowcount or 0
