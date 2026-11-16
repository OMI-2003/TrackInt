import os
from datetime import UTC, datetime
from pathlib import Path

# Tests never go online, whatever a developer's local `.env` says. Environment variables take
# precedence over `.env`, and processes started by tests inherit them. Set before any app import.
OFFLINE_ENV = {
    "SOURCES_ENABLED": "",
    "SCHEDULER_ENABLED": "false",
    "SOURCES_USE_PERMITTED": "",
    "SACHET_FEED_URL": "",
    "FIRMS_MAP_KEY": "",
    "OSRM_URL": "",
    "OCR_ENABLED": "false",
    "CATEGORY_MODEL_ENABLED": "false",
    "STT_ENABLED": "false",
    "FCM_ENABLED": "false",
}
os.environ.update(OFFLINE_ENV)

import pytest  # noqa: E402
from dbutil import _url_for, create_fresh_database, drop_database, migrate  # noqa: E402

from cheqworld.config_files import load_alert_rules, load_sources, load_taxonomy  # noqa: E402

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
