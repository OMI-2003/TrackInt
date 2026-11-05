from datetime import UTC, datetime
from pathlib import Path

import pytest
from dbutil import _url_for, create_fresh_database, drop_database, migrate

from cheqworld.config_files import load_alert_rules, load_sources, load_taxonomy

CONFIG = Path(__file__).resolve().parents[1] / "config"


@pytest.fixture
def now() -> datetime:
    return datetime(2026, 11, 3, 12, 0, tzinfo=UTC)


@pytest.fixture(scope="session")
def taxonomy():
    return load_taxonomy(CONFIG)


@pytest.fixture(scope="session")
def rules():
    return load_alert_rules(CONFIG)


@pytest.fixture(scope="session")
def registry():
    return load_sources(CONFIG)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def settings(pg_url, tmp_path):
    """App settings for API tests: an emptied test database plus moderator/admin keys."""
    from apiutil import api_settings

    return api_settings(pg_url, tmp_path)


@pytest.fixture(scope="session")
def pg_url():
    """A fresh, fully migrated test database shared by the DB tests in this session."""
    name = create_fresh_database()
    url = _url_for(name)
    try:
        migrate(url)
        yield url
    finally:
        drop_database(name)
