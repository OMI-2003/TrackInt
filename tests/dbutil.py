"""Helpers for database-backed tests (throwaway PostgreSQL databases)."""

import asyncio
import os
import uuid

import pytest

# Server-level URL used ONLY to create/drop throwaway test databases (cheqworld_test_<random>).
# It never touches the development database (cheqworld_dev).
ADMIN_URL = os.environ.get(
    "CHEQWORLD_TEST_ADMIN_URL",
    "postgresql+asyncpg://cheqworld:cheqworld_local_dev@localhost:5432/postgres",
)


async def _admin(sql: str) -> None:
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            await conn.execute(text(sql))
    finally:
        await engine.dispose()


def _url_for(db_name: str) -> str:
    return ADMIN_URL.rsplit("/", 1)[0] + "/" + db_name


def create_fresh_database() -> str:
    """Create an empty throwaway database.

    If PostgreSQL is unreachable the test is skipped, or FAILS when CHEQWORLD_REQUIRE_DB=1
    (use that whenever the database is expected to be up, so a run can't pass by skipping).
    """
    name = f"cheqworld_test_{uuid.uuid4().hex[:10]}"
    try:
        asyncio.run(_admin(f'CREATE DATABASE "{name}"'))
    except Exception as exc:  # noqa: BLE001
        reason = f"PostgreSQL/PostGIS not available for DB tests ({exc.__class__.__name__})"
        if os.environ.get("CHEQWORLD_REQUIRE_DB") == "1":
            pytest.fail(reason + " and CHEQWORLD_REQUIRE_DB=1", pytrace=False)
        pytest.skip(reason)
    return name


TEST_DB_PREFIX = "cheqworld_test_"


def require_test_database(url_or_name: str) -> str:
    """Return the database name, or raise if it is not a throwaway test database.

    Checked before any connection is opened, so cheqworld_dev (or anything else) can never be
    dropped or truncated by the test helpers. Uses an exception, not `assert`, so it also holds
    under `python -O`.
    """
    name = url_or_name.rsplit("/", 1)[-1].split("?", 1)[0]
    if not name.startswith(TEST_DB_PREFIX):
        raise ValueError(f"Refusing to modify database {name!r}: not a {TEST_DB_PREFIX}* database")
    return name


def drop_database(name: str) -> None:
    require_test_database(name)  # never drop anything else
    asyncio.run(_admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


def head_revision() -> str:
    """Latest migration revision shipped with the code (so tests never hard-code it)."""
    from alembic.script import ScriptDirectory

    from cheqworld.cli import alembic_config

    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def migrate(url: str, target: str = "head", downgrade: bool = False) -> None:
    from alembic import command

    from cheqworld.cli import alembic_config

    cfg = alembic_config(url)
    cfg.attributes["configure_logger"] = False
    (command.downgrade if downgrade else command.upgrade)(cfg, target)


async def truncate_all(url: str) -> None:
    require_test_database(url)  # never truncate anything else
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from cheqworld.db.tables import metadata

    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            names = ", ".join(t.name for t in metadata.sorted_tables)
            await conn.execute(text(f"TRUNCATE {names} CASCADE"))
    finally:
        await engine.dispose()
