"""Alembic environment (async, asyncpg). URL comes from config.attributes["database_url"]
(set by the CLI/tests) or DATABASE_URL via cheqworld.config.Settings."""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from cheqworld.config import Settings
from cheqworld.db.tables import metadata

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name)

target_metadata = metadata

# PostGIS / extension-owned objects that Alembic must never try to manage.
IGNORED_TABLES = {"spatial_ref_sys", "geometry_columns", "geography_columns", "raster_columns",
                  "raster_overviews", "topology", "layer"}


def include_object(obj, name, type_, reflected, compare_to):
    if type_ == "table" and name in IGNORED_TABLES:
        return False
    return True


def database_url() -> str:
    return config.attributes.get("database_url") or Settings().database_url


def run_migrations_offline() -> None:
    context.configure(url=database_url(), target_metadata=target_metadata,
                      literal_binds=True, include_object=include_object)
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata,
                      include_object=include_object, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    # Our tables live only in `public`. The PostGIS image puts `topology` and `tiger` (US Census
    # geocoder) on the search path, so without this Alembic would see their ~34 tables and
    # propose dropping them. Never accept a migration that drops tiger/topology objects.
    engine = create_async_engine(database_url(),
                                 connect_args={"server_settings": {"search_path": "public"}})
    async with engine.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_async_migrations())
