"""Shared helpers for API tests (the `settings` fixture itself lives in conftest.py)."""

import asyncio
from pathlib import Path

from dbutil import truncate_all

from cheqworld.auth import hash_key
from cheqworld.config import Settings
from cheqworld.config_files import load_taxonomy
from cheqworld.db import create_engine, repo
from cheqworld.ingestion.pipeline import PipelineContext
from cheqworld.jobs.worker import run_once

MOD_KEY, ADMIN_KEY = "test-moderator-key-123", "test-admin-key-456"
MOD = {"X-API-Key": MOD_KEY}


def api_settings(pg_url: str, tmp_path: Path) -> Settings:
    """Settings for a fresh (emptied) test database, with one moderator and one admin key."""
    asyncio.run(truncate_all(pg_url))
    return Settings(
        _env_file=None,
        database_url=pg_url,
        mock_mode=False,
        media_store_dir=tmp_path / "media",
        api_keys=f"moderator:mod1:{hash_key(MOD_KEY)},admin:adm1:{hash_key(ADMIN_KEY)}",
    )


async def run_db(settings, fn):
    engine = create_engine(settings)
    try:
        async with engine.begin() as conn:
            return await fn(conn)
    finally:
        await engine.dispose()


def drain_worker(settings) -> list[dict]:
    """Run the background worker until the queue is empty (what `cheqworld worker` does)."""
    async def go():
        engine = create_engine(settings)
        ctx = PipelineContext(engine=engine, settings=settings,
                              taxonomy=load_taxonomy(settings.config_dir))
        done = []
        try:
            while (job := await run_once(ctx, "test-worker")) is not None:
                done.append(job)
        finally:
            await engine.dispose()
        return done
    return asyncio.run(go())


def event_id_for(settings, report_id: str) -> str | None:
    return asyncio.run(run_db(settings, lambda conn: repo.event_id_for_raw_item(conn, report_id)))
