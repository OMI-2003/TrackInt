"""Migrations on a fresh database: upgrade, schema matches the code, downgrade, re-upgrade."""

import asyncio

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from dbutil import _url_for, create_fresh_database, drop_database, head_revision, migrate
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine

from cheqworld.core.timeutil import utcnow
from cheqworld.db.tables import metadata

IGNORED = {"spatial_ref_sys", "alembic_version"}


def _include(obj, name, type_, reflected, compare_to):
    return not (type_ == "table" and name in IGNORED)


async def _inspect(url: str):
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            def work(sync_conn):
                ctx = MigrationContext.configure(sync_conn, opts={
                    "include_object": _include, "compare_type": True})
                diff = compare_metadata(ctx, metadata)
                tables = set(inspect(sync_conn).get_table_names())
                return diff, tables
            diff, tables = await conn.run_sync(work)
            revision = (await conn.execute(text("SELECT version_num FROM alembic_version"))) \
                .scalar_one_or_none()
            postgis = (await conn.execute(text("SELECT postgis_lib_version()"))).scalar_one()
    finally:
        await engine.dispose()
    return diff, tables, revision, postgis


def test_fresh_upgrade_matches_models_and_downgrade_roundtrip():
    name = create_fresh_database()
    url = _url_for(name)
    try:
        migrate(url)
        diff, tables, revision, postgis = asyncio.run(_inspect(url))
        assert revision == head_revision()
        assert postgis  # PostGIS extension installed by the migration
        assert {t.name for t in metadata.sorted_tables} <= tables
        assert diff == [], f"Migrations and db/tables.py differ: {diff}"

        migrate(url, "base", downgrade=True)
        _, tables_after_down, revision, _ = asyncio.run(_inspect(url))
        assert revision is None
        assert not ({t.name for t in metadata.sorted_tables} & tables_after_down)

        migrate(url)  # upgrade again from empty
        diff, _, revision, _ = asyncio.run(_inspect(url))
        assert revision == head_revision() and diff == []
    finally:
        drop_database(name)


CHECK_NAMES_SQL = """
    SELECT conrelid::regclass::text, conname FROM pg_constraint
    WHERE contype = 'c' AND connamespace = 'public'::regnamespace
      AND conrelid::regclass::text <> 'spatial_ref_sys'
"""


async def _check_constraints(url: str) -> set[tuple[str, str]]:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            return {(r[0], r[1]) for r in await conn.execute(text(CHECK_NAMES_SQL))}
    finally:
        await engine.dispose()


def test_check_constraint_names_follow_the_naming_convention():
    """Every check constraint is named ck_<table>_<rule>, with no doubled prefix (see 0003)."""
    name = create_fresh_database()
    url = _url_for(name)
    try:
        migrate(url)
        found = asyncio.run(_check_constraints(url))
        # 9 from 0001 (renamed by 0003), 2 work_queue, 1 cap_messages, 2 from 0006, 1 from 0007,
        # 3 from 0009 (2 fast_alerts, 1 notifications; review_tasks priority is replaced),
        # 3 from 0010 (2 push_subscriptions, 1 push_deliveries; notifications target replaced),
        # 5 from 0011 (incidents severity, severity_source, basis code, events reject_reason,
        # fast_alerts severity; fast_alerts 2 replaced)
        assert len(found) == 26
        for table, conname in found:
            assert conname.startswith(f"ck_{table}_"), conname
            assert not conname.startswith(f"ck_{table}_ck_"), conname

        migrate(url, "0002", downgrade=True)  # the undo puts the old names back exactly
        undone = asyncio.run(_check_constraints(url))
        assert sum(c.startswith(f"ck_{t}_ck_") for t, c in undone) == 9
    finally:
        drop_database(name)


STAFF = {"staff_users", "staff_sessions"}
INTAKE = {"report_senders", "blocked_senders"}
FAST = {"fast_alerts", "fast_alert_events"}
PUSH = {"push_subscriptions", "push_deliveries"}
PART_A = {"incident_updates"}
REPORTERS = {"reporters", "report_reporters"}       # reporter rewards (0012, 30 Nov 2026)
FACTS = {"fact_runs", "facts"}                     # forecast facts (0014, 11 Dec 2026)
LATER = FAST | PUSH | PART_A | REPORTERS | FACTS


@pytest.mark.parametrize("target, removed", [
    ("0013", FACTS),
    ("0012", FACTS),                 # 0013 only adds columns to fast_alerts (1 Dec 2026)
    ("0011", REPORTERS | FACTS),
    ("0010", PART_A | REPORTERS | FACTS),
    ("0009", PUSH | PART_A | REPORTERS | FACTS),
    ("0008", LATER),
    ("0007", INTAKE | LATER),
    ("0006", STAFF | INTAKE | LATER),
    ("0005", {"admin_boundaries"} | STAFF | INTAKE | LATER),
    ("0004", {"http_cache", "admin_boundaries"} | STAFF | INTAKE | LATER),
    ("0003", {"cap_messages", "cap_references", "http_cache", "admin_boundaries"} | STAFF | INTAKE
     | LATER),
    ("0001", {"work_queue", "cap_messages", "cap_references", "http_cache",
              "admin_boundaries"} | STAFF | INTAKE | LATER),
])
def test_downgrade_removes_only_the_later_tables(target, removed):
    """Each documented undo (`alembic downgrade <target>`) leaves every earlier table."""
    name = create_fresh_database()
    url = _url_for(name)
    try:
        migrate(url)
        migrate(url, target, downgrade=True)
        _, tables, revision, _ = asyncio.run(_inspect(url))
        assert revision == target
        assert {t.name for t in metadata.sorted_tables} - tables == removed
    finally:
        drop_database(name)


async def _alter(url: str, sql: str) -> None:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(sql))
    finally:
        await engine.dispose()


def test_schema_check_detects_wrong_geography_type():
    """The comparison above must catch a location column with the wrong shape or SRID."""
    name = create_fresh_database()
    url = _url_for(name)
    try:
        migrate(url)
        asyncio.run(_alter(url, "ALTER TABLE facilities ALTER COLUMN location "
                                "TYPE geography(Polygon,4326) USING NULL"))
        diff, _, _, _ = asyncio.run(_inspect(url))
        changed = [d for d in diff if isinstance(d, list) and d[0][0] == "modify_type"]
        assert [(d[0][2], d[0][3]) for d in changed] == [("facilities", "location")]
    finally:
        drop_database(name)


def test_alembic_check_ignores_postgis_tiger_and_topology():
    """`alembic check` (through migrations/env.py) must see only our tables.

    The PostGIS Docker image adds the tiger geocoder (34 US Census tables) and topology to the
    development database and puts both schemas on its search_path. Alembic then proposed
    dropping all of them. This test rebuilds that situation on a throwaway database.
    """
    from alembic import command

    from cheqworld.cli import alembic_config

    name = create_fresh_database()
    url = _url_for(name)
    try:
        migrate(url)
        asyncio.run(_alter(url, "CREATE EXTENSION IF NOT EXISTS postgis_tiger_geocoder CASCADE"))
        asyncio.run(_alter(url, "CREATE EXTENSION IF NOT EXISTS postgis_topology"))
        asyncio.run(_alter(url, f'ALTER DATABASE "{name}" '
                                'SET search_path = "$user", public, topology, tiger'))
        cfg = alembic_config(url)
        cfg.attributes["configure_logger"] = False
        command.check(cfg)  # raises AutogenerateDiffsDetected if anything would change
    finally:
        drop_database(name)


def test_0009_downgrade_resets_urgent_events():
    """Undoing 0009 must leave no 'urgent' priority behind (the older code cannot read it)."""
    from cheqworld.config import Settings
    from cheqworld.config_files import load_taxonomy
    from cheqworld.core.enums import ReportType, SourceType
    from cheqworld.db import create_engine
    from cheqworld.ingestion.pipeline import PipelineContext, ingest
    from cheqworld.schemas.common import SourceRef, Timestamps
    from cheqworld.schemas.records import RawItem

    name = create_fresh_database()
    url = _url_for(name)
    try:
        migrate(url)
        settings = Settings(_env_file=None, database_url=url)

        async def make_urgent():
            engine = create_engine(settings)
            try:
                ctx = PipelineContext(engine=engine, settings=settings,
                                      taxonomy=load_taxonomy(settings.config_dir))
                src = SourceRef(id="community", name="c", type=SourceType.USER_REPORT)
                await ingest(ctx, RawItem(source=src, report_type=ReportType.TEXT,
                                          original_text="Flash flood near the river",
                                          timestamps=Timestamps(received_at=utcnow()),
                                          content_hash="h1"))
                async with engine.begin() as conn:
                    await conn.execute(text("UPDATE events SET review_priority = 'urgent'"))
                    await conn.execute(text("UPDATE review_tasks SET priority = 'urgent'"))
            finally:
                await engine.dispose()
        asyncio.run(make_urgent())
        migrate(url, "0008", downgrade=True)

        async def priorities():
            engine = create_async_engine(url)
            try:
                async with engine.connect() as conn:
                    return ((await conn.execute(text("SELECT review_priority FROM events"))
                             ).scalar_one(),
                            (await conn.execute(text("SELECT priority FROM review_tasks"))
                             ).scalar_one())
            finally:
                await engine.dispose()
        assert asyncio.run(priorities()) == ("high", "high")
    finally:
        drop_database(name)


def test_0011_fills_old_incident_severity_and_checks_group_severity():
    """Filter fixes Task 9 (review minor 12): incidents made before 0011 get a suggested
    severity from their categories; a group's severity must be a known level."""
    from sqlalchemy.exc import IntegrityError

    name = create_fresh_database()
    url = _url_for(name)
    try:
        migrate(url, "0010")

        async def old_incidents():
            engine = create_async_engine(url)
            try:
                async with engine.begin() as conn:
                    for i, cats in enumerate((["landslide"], ["road_blockage"], ["other"])):
                        await conn.execute(text(
                            "INSERT INTO incidents (id, title, categories, timing, state, "
                            "created_by, created_at, updated_at) VALUES (:id, 't', :c, 'LIVE', "
                            "'preliminary', 'omar', now(), now())"), {"id": f"i{i}", "c": cats})
            finally:
                await engine.dispose()
        asyncio.run(old_incidents())
        migrate(url)

        async def check():
            engine = create_async_engine(url)
            try:
                async with engine.begin() as conn:
                    rows = (await conn.execute(text(
                        "SELECT id, severity, severity_source FROM incidents ORDER BY id"))).all()
                assert [tuple(r) for r in rows] == [("i0", "high", "suggested"),
                                                     ("i1", "moderate", "suggested"),
                                                     ("i2", "low", "suggested")]
                try:
                    async with engine.begin() as conn:
                        await conn.execute(text(
                            "INSERT INTO fast_alerts (id, hazard, trigger_rule, radius_m, status, "
                            "report_count, created_at, severity) VALUES ('g', 'flood', "
                            "'display_only', 1000, 'active', 0, now(), 'bad')"))
                    raise AssertionError("severity 'bad' was accepted")
                except IntegrityError:
                    pass
            finally:
                await engine.dispose()
        asyncio.run(check())
    finally:
        drop_database(name)
