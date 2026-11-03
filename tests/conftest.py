from datetime import UTC, datetime
from pathlib import Path

import pytest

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
