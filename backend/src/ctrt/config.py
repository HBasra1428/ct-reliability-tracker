"""Settings: every environment variable in docs/plan.md section 3, with its default.

Values come from the process environment, then ``backend/.env`` (or ``./.env``).
"""

import tempfile
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(_BACKEND_DIR / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Env var names are these field names, case-insensitive (DATABASE_URL, FEED_URL, ...).
    database_url: str | None = None
    feed_url: str = "https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/TripUpdate/TripUpdates.pb"
    schedule_url: str = "https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/GTFS/gtfs.zip"
    agency_tz: str = "America/Edmonton"
    poll_seconds: int = 60
    flush_seconds: int = 900
    http_timeout_seconds: int = 20
    on_time_min_secs: int = -60
    on_time_max_secs: int = 300  # inclusive
    max_pred_lead_secs: int = 600
    retention_days: int = 10
    heartbeat_file: Path = Path(tempfile.gettempdir()) / "ctrt-heartbeat"
    stop_file: Path = Path(tempfile.gettempdir()) / "ctrt-stop"
    watchdog_secs: int = 300
    healthcheck_url: str = ""
    timeline_days: int = 7
    export_dir: Path = Path("frontend/dist/data")
    user_agent: str = "ct-reliability-tracker/0.1 (+<repo url>)"


@lru_cache
def get_settings() -> Settings:
    return Settings()
