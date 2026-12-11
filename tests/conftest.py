import asyncio
import os
from datetime import UTC, datetime
from pathlib import Path

# Tests never go online, whatever a developer's local `.env` says. Environment variables take
# precedence over `.env`, and processes started by tests inherit them. Set before any app import.
OFFLINE_ENV = {
    "SOURCES_ENABLED": "",
    "SCHEDULER_ENABLED": "false",
    "SOURCES_USE_PERMITTED": "",
    "SOURCES_TERMS_ACCEPTED": "",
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


HAZARDS = ("flood", "landslide", "cloudburst", "fire", "accident")


class AgreeingModel:
    """Scores 0.95 for every hazard word in the text (the model 'agrees' with the keywords)."""

    def __init__(self, score=0.95):
        self.score = score

    def scores(self, text):
        low = text.lower()
        return {h: (self.score if h in low else 0.05) for h in HAZARDS}


@pytest.fixture
def fa(settings, tmp_path, monkeypatch):
    """Fast alerts on, made-up district squares, and a category model that agrees with the
    keywords (tests/test_fast_alert_*.py)."""
    from test_boundaries import AS_OF, FEATURES, write_seq

    from cheqworld.db import create_engine
    from cheqworld.geo.boundaries import import_boundaries

    s = settings.model_copy(update={"fast_alerts_enabled": True, "trust_proxy_headers": True})

    async def boundaries():
        engine = create_engine(s)
        try:
            await import_boundaries(engine, write_seq(tmp_path / "b.geojsonseq", FEATURES), AS_OF)
        finally:
            await engine.dispose()
    asyncio.run(boundaries())
    monkeypatch.setattr("cheqworld.ingestion.pipeline.get_category_model",
                        lambda _s: AgreeingModel())
    return s


@pytest.fixture
def ps(settings, tmp_path):
    from test_boundaries import AS_OF, FEATURES, write_seq

    from cheqworld.db import create_engine
    from cheqworld.geo.boundaries import import_boundaries

    async def go():
        engine = create_engine(settings)
        try:
            await import_boundaries(engine, write_seq(tmp_path / "b.geojsonseq", FEATURES), AS_OF)
        finally:
            await engine.dispose()
    asyncio.run(go())
    return settings.model_copy(update={"trust_proxy_headers": True})


@pytest.fixture
def push(fa, monkeypatch):
    """Fast alerts + push on, Firebase replaced by a FakeSender (returned as .fake)."""
    from cheqworld.notifications.push import FakeSender

    s = fa.model_copy(update={"fcm_enabled": True, "firebase_project_id": "demo"})
    fake = FakeSender()
    # Like the real get_sender: nothing when push is switched off.
    monkeypatch.setattr("cheqworld.notifications.deliver.get_sender",
                        lambda _s: fake if _s.fcm_enabled else None)
    s.__dict__["fake"] = fake  # settings is a plain object for tests; keep the fake with it
    return s
