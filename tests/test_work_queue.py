"""work_queue table rules (migration 0002), checked against a throwaway PostgreSQL database."""

import asyncio

import pytest
from dbutil import truncate_all
from sqlalchemy import delete, insert, select
from sqlalchemy.exc import IntegrityError

from cheqworld.config import Settings
from cheqworld.core.enums import ReportType, SourceType
from cheqworld.core.hashing import content_hash
from cheqworld.core.timeutil import utcnow
from cheqworld.db import create_engine, repo
from cheqworld.db import tables as t
from cheqworld.schemas.common import SourceRef, Timestamps, new_id
from cheqworld.schemas.records import RawItem

COMMUNITY = SourceRef(id="community", name="Community report", type=SourceType.USER_REPORT)


async def _run(url: str, fn):
    engine = create_engine(Settings(_env_file=None, database_url=url))
    try:
        async with engine.begin() as conn:
            return await fn(conn)
    finally:
        await engine.dispose()


async def _new_raw_item(conn) -> str:
    raw = RawItem(source=COMMUNITY, report_type=ReportType.TEXT, original_text="Road blocked",
                  timestamps=Timestamps(received_at=utcnow()),
                  content_hash=content_hash("Road blocked", [], None))
    await repo.insert_raw_item(conn, raw)
    return raw.id


def _job(raw_item_id: str | None, kind: str = "process_report", **values) -> dict:
    return {"id": new_id(), "kind": kind, "raw_item_id": raw_item_id, **values}


@pytest.fixture
def url(pg_url):
    asyncio.run(truncate_all(pg_url))
    return pg_url


def test_new_job_gets_safe_defaults(url):
    async def go(conn):
        raw_id = await _new_raw_item(conn)
        await conn.execute(insert(t.work_queue).values(_job(raw_id)))
        return (await conn.execute(select(t.work_queue))).mappings().one()

    job = asyncio.run(_run(url, go))
    assert job["status"] == "queued" and job["attempts"] == 0 and job["max_attempts"] == 5
    assert job["payload"] == {} and job["run_after"] is not None and job["locked_by"] is None


def test_unknown_status_is_rejected(url):
    async def go(conn):
        raw_id = await _new_raw_item(conn)
        await conn.execute(insert(t.work_queue).values(_job(raw_id, status="paused")))

    with pytest.raises(IntegrityError, match='constraint "ck_work_queue_status"'):
        asyncio.run(_run(url, go))


def test_same_report_cannot_be_queued_twice_for_the_same_kind(url):
    async def go(conn):
        raw_id = await _new_raw_item(conn)
        await conn.execute(insert(t.work_queue).values(_job(raw_id)))
        await conn.execute(insert(t.work_queue).values(_job(raw_id)))

    with pytest.raises(IntegrityError, match='constraint "uq_work_queue_kind_raw_item_id"'):
        asyncio.run(_run(url, go))


def test_other_kinds_and_report_free_jobs_are_allowed(url):
    async def go(conn):
        raw_id = await _new_raw_item(conn)
        await conn.execute(insert(t.work_queue), [
            _job(raw_id), _job(raw_id, kind="extract_media"),
            _job(None, kind="poll_source"), _job(None, kind="poll_source"),
        ])
        return len((await conn.execute(select(t.work_queue.c.id))).all())

    assert asyncio.run(_run(url, go)) == 4


def test_jobs_are_removed_with_their_report(url):
    async def go(conn):
        raw_id = await _new_raw_item(conn)
        await conn.execute(insert(t.work_queue).values(_job(raw_id)))
        await conn.execute(delete(t.raw_items).where(t.raw_items.c.id == raw_id))
        return len((await conn.execute(select(t.work_queue.c.id))).all())

    assert asyncio.run(_run(url, go)) == 0
