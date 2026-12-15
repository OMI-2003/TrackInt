"""Application settings, loaded from environment variables / `.env`."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]  # .../Project-Code
DEFAULT_LOCAL_TOOLS = PROJECT_ROOT.parent / "Local-Tools"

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

    api_keys: str = ""  # role:actor:sha256 entries - for scripts only; people log in (staff.py)
    session_hours: float = 12.0          # how long a login lasts
    login_max_failures: int = 5          # wrong passwords in a row before the account locks
    login_lock_minutes: float = 15.0     # how long it stays locked
    # Safe intake for community reports (intake.py)
    max_photo_mb: int = 15
    max_voice_mb: int = 20
    max_document_mb: int = 15
    max_video_mb: int = 50
    # App-wide limits (11 Dec 2026): requests per minute per client (0 = off) and the largest
    # request body in MB (above the biggest upload, a 50 MB video).
    rate_limit_per_minute: int = 600   # several open pages poll (moderator page ~84/min)
    max_request_mb: int = 60
    min_free_disk_gb: float = 5.0          # below this, uploads are refused (text still works)
    report_limit_window_minutes: int = 10
    report_limit_per_window: int = 5       # per sender
    report_limit_per_day: int = 30         # per sender
    sender_block_days: int = 7
    sender_hash_retention_days: int = 30
    spam_max_links: int = 3                # more links than this -> "possible spam", low priority
    # OCR (Tesseract): reads text in photos and scanned pages; off unless OCR_ENABLED=true
    ocr_enabled: bool = False
    tesseract_cmd: str = "tesseract"
    ocr_languages: str = "hin+eng"
    ocr_timeout_s: float = 60.0
    ocr_min_confidence: float = 0.45     # below: shown to moderators, not used by the rules
    tessdata_dir: Path | None = None     # default Local-Tools/models/tessdata
    # Speech-to-text (Whisper large-v3-turbo): voice notes and video sound; off unless enabled
    stt_enabled: bool = False
    stt_max_seconds: float = 600.0       # 10 min (Omar 15 Dec 2026; was 2 min)
    stt_min_confidence: float = 0.5      # below: shown to moderators, not used by the rules
    stt_threads: int = 8                 # M4: ~8 s per voice note
    stt_model_dir: Path | None = None    # default Local-Tools/models/faster-whisper-large-v3-turbo
    # Category model (zero-shot, multi-label; step 8B). Advisory; off until Omar approves results
    category_model_enabled: bool = False
    category_model_threshold: float = 0.9   # best on the held-out test set (docs/MODELS.md)
    category_model_dir: Path | None = None   # default Local-Tools/models/mdeberta-v3-base-mnli-xnli
    # Picture model (Omar 15 Dec 2026): SigLIP 2 recognises the scene in photos and video frames.
    # Help only; off until switched on (config/picture_model.yaml holds the descriptions).
    picture_model_enabled: bool = False
    picture_model_dir: Path | None = None    # default Local-Tools/models/siglip2-base-patch16-224
    intake_hash_secret: str = ""           # key for the sender hash; generated into .env
    trust_proxy_headers: bool = False      # read X-Forwarded-For (only behind your own proxy)
    # Web frontends allowed to call the API from a browser (CORS), comma separated, e.g.
    # "http://localhost:3000,https://app.example.com". Empty = none. Never "*".
    cors_origins: str = ""
    # 26 Nov 2026 (Omar): `demo start` lets other computers on the same Wi-Fi reach the API
    # (frontend team, team demo). Plain http, no internet exposure. Off = this Mac only.
    demo_wifi_access: bool = False
    # Reporter rewards (30 Nov 2026): low tag thresholds (config/alert_rules.yaml rewards.demo_tags)
    # so a tag changes after a few decisions in a demo. Off = the real thresholds.
    reward_demo_levels: bool = False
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
    # Part E Task 0 (23 Nov 2026): a feed poll is stopped after this long (it is tried again at
    # its next interval), and a failing worker waits at most this long between attempts.
    poll_time_limit_s: float = 120
    worker_max_backoff_s: float = 60
    worker_lease_minutes: float = 10
    # Housekeeping (2 Dec 2026): finished work queue jobs older than this are deleted hourly
    # (failed report jobs are kept: the reporter's status answer reads them).
    work_queue_keep_days: int = Field(14, ge=1)

    sources_enabled: str = ""
    sources_use_permitted: str = ""
    sources_terms_accepted: str = ""   # gated / non-commercial sources whose terms Omar accepted

    sachet_feed_url: str = ""
    firms_map_key: str = ""
    firms_sources: str = "VIIRS_SNPP_NRT,VIIRS_NOAA20_NRT,VIIRS_NOAA21_NRT"
    firms_day_range: int = 1
    # MVP: a moderator confirms every satellite fire inside Uttarakhand (heat can be a kiln or a
    # factory). Set false later so only near-border / uncertain detections are reviewed.
    satellite_inside_review: bool = True

    osrm_url: str = ""
    # Journey planner (2 Dec 2026): Valhalla routing engine that can go around hazard areas.
    # Empty = off: journeys fall back to OSRM and only show hazards along the way.
    valhalla_url: str = ""
    fcm_enabled: bool = False
    # Push notifications through Firebase (step 9C, approved 17 Nov 2026). The key file stays
    # outside Git (Local-Tools/secrets); it is never logged or sent anywhere except to Google.
    firebase_project_id: str = ""
    firebase_credentials_file: Path | None = None
    push_send_mock: bool = False         # MOCK alerts are not pushed unless this is true
    push_strategy: str = "per_device"    # "topics" (approach B) is not built yet
    # Fast unverified alerts (approved 17 Nov 2026; config/alert_rules.yaml -> fast_alerts).
    # Off until Omar switches it on.
    fast_alerts_enabled: bool = False
    # Part A (approved 19 Nov 2026, spec change): every usable community report is shown at
    # once, labelled UNVERIFIED. Off until the legal check; Omar's demo .env switches it on.
    unverified_display_enabled: bool = False
    # Report filter (approved 19 Nov 2026; config/screening.yaml): suspicious community reports
    # are held for the moderator (never public at once, never pushed). On by default.
    screening_enabled: bool = True

    http_timeout_s: float = 20.0

    @property
    def media_dir(self) -> Path:
        return self.media_store_dir or (self.local_tools_dir / "media-store")

    @property
    def models_dir(self) -> Path:
        return self.local_tools_dir / "models"

    @property
    def stt_model_path(self) -> Path:
        return self.stt_model_dir or (self.models_dir / "faster-whisper-large-v3-turbo")

    @property
    def firebase_credentials_path(self) -> Path:
        return self.firebase_credentials_file or (
            self.local_tools_dir / "secrets" / "firebase-service-account.json")

    @property
    def cors_origin_list(self) -> set[str]:
        origins = _csv_set(self.cors_origins)
        if "*" in origins:
            raise ValueError("CORS_ORIGINS must list exact addresses, not '*'.")
        return origins

    @property
    def category_model_path(self) -> Path:
        return self.category_model_dir or (self.models_dir / "mdeberta-v3-base-mnli-xnli")

    @property
    def picture_model_path(self) -> Path:
        return self.picture_model_dir or (self.models_dir / "siglip2-base-patch16-224")

    @property
    def tessdata_path(self) -> Path:
        return self.tessdata_dir or (self.models_dir / "tessdata")

    @property
    def enabled_source_ids(self) -> set[str]:
        return _csv_set(self.sources_enabled)

    @property
    def permitted_source_ids(self) -> set[str]:
        return _csv_set(self.sources_use_permitted)

    @property
    def terms_accepted_source_ids(self) -> set[str]:
        return _csv_set(self.sources_terms_accepted)


@lru_cache
def get_settings() -> Settings:
    return Settings()
