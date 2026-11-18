"""PostgreSQL + PostGIS access (SQLAlchemy 2.0 Core, async, asyncpg driver)."""

import json
from datetime import date, datetime
from enum import Enum
from typing import Any

from sqlalchemy import text, true
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from cheqworld.config import Settings

Engine = AsyncEngine
Conn = AsyncConnection


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    raise TypeError(f"Not JSON serialisable: {type(value).__name__}")


def json_dumps(value: Any) -> str:
    return json.dumps(value, default=_json_default, ensure_ascii=False)


def create_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(
        settings.database_url,
        pool_pre_ping=True,
        json_serializer=json_dumps,
        echo=settings.db_echo,
        hide_parameters=True,  # errors never write values (e.g. device tokens) to the logs
    )


def mock_clause(column, mock_mode: bool):
    """In non-mock mode, mock records are always excluded from results."""
    return true() if mock_mode else column.is_(False)


async def database_status(engine: AsyncEngine) -> dict[str, Any]:
    """Readiness details: connectivity, PostGIS version, applied migration revision."""
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
        postgis = (await conn.execute(text("SELECT postgis_lib_version()"))).scalar_one()
        try:
            revision = (await conn.execute(
                text("SELECT version_num FROM alembic_version"))).scalar_one_or_none()
        except Exception:  # noqa: BLE001 - table missing = migrations never run
            revision = None
    return {"postgis": postgis, "revision": revision}
