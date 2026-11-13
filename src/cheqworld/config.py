"""Application settings, loaded from environment variables / `.env`."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]  # .../Project-Code
DEFAULT_LOCAL_TOOLS = PROJECT_ROOT.parent / "Local-Tools"

# GDELT also matches Hindi articles from these English words (its search covers translations).
# Headlines are filtered for relevance afterwards (connectors/gdelt.py: is_relevant).
DEFAULT_GDELT_QUERY = (
    '(Uttarakhand OR Dehradun OR Chamoli OR Uttarkashi OR Rudraprayag OR Pithoragarh OR Tehri '
    'OR Nainital OR Almora OR Bageshwar OR Kedarnath OR Badrinath OR Joshimath) '
    '(landslide OR flood OR cloudburst OR "forest fire" OR earthquake OR avalanche)'
)


def _csv_set(value: str) -> set[str]:
    return {item.strip() for item in value.split(",") if item.strip()}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    mock_mode: bool = True

    # Local development default (docker-compose.yml). Override with DATABASE_URL in `.env`.
    database_url: str = (
        "postgresql+asyncpg://cheqworld:cheqworld_local_dev@localhost:5432/cheqworld_dev"
    )
    db_echo: bool = False

    local_tools_dir: Path = DEFAULT_LOCAL_TOOLS
    media_store_dir: Path | None = None
    config_dir: Path = PROJECT_ROOT / "config"

    api_keys: str = ""
    max_upload_mb: int = 50
    max_text_chars: int = 10_000

    live_window_hours: float = 24
    post_after_hours: float = 72
    near_duplicate_threshold: float = 0.85
    duplicate_window_hours: float = 48
    duplicate_radius_m: float = 5_000
    route_hazard_buffer_m: float = 2_000

    scheduler_enabled: bool = False
    scheduler_tick_seconds: int = 60

    worker_poll_seconds: float = 2
    worker_lease_minutes: float = 10

    sources_enabled: str = ""
    sources_use_permitted: str = ""

    sachet_feed_url: str = ""
    firms_map_key: str = ""
    firms_sources: str = "VIIRS_SNPP_NRT,VIIRS_NOAA20_NRT,VIIRS_NOAA21_NRT"
    firms_day_range: int = 1
    # MVP: a moderator confirms every satellite fire inside Uttarakhand (heat can be a kiln or a
    # factory). Set false later so only near-border / uncertain detections are reviewed.
    satellite_inside_review: bool = True
    gdelt_query: str = DEFAULT_GDELT_QUERY

    osrm_url: str = ""
    fcm_enabled: bool = False

    http_timeout_s: float = 20.0

    @property
    def media_dir(self) -> Path:
        return self.media_store_dir or (self.local_tools_dir / "media-store")

    @property
    def models_dir(self) -> Path:
        return self.local_tools_dir / "models"

    @property
    def enabled_source_ids(self) -> set[str]:
        return _csv_set(self.sources_enabled)

    @property
    def permitted_source_ids(self) -> set[str]:
        return _csv_set(self.sources_use_permitted)


@lru_cache
def get_settings() -> Settings:
    return Settings()
