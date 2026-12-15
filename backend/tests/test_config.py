import tempfile
from pathlib import Path

from ctrt.config import Settings, get_settings


def test_defaults_match_plan_section_3(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    s = Settings(_env_file=None)
    assert s.database_url is None
    assert (
        s.feed_url == "https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/TripUpdate/TripUpdates.pb"
    )
    assert s.schedule_url == "https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/GTFS/gtfs.zip"
    assert s.agency_tz == "America/Edmonton"
    assert (s.poll_seconds, s.flush_seconds) == (60, 900)
    assert s.http_timeout_seconds == 20
    assert (s.on_time_min_secs, s.on_time_max_secs) == (-60, 300)
    assert s.max_pred_lead_secs == 600
    assert s.retention_days == 10
    assert s.heartbeat_file == Path(tempfile.gettempdir()) / "ctrt-heartbeat"
    assert s.stop_file == Path(tempfile.gettempdir()) / "ctrt-stop"
    assert s.watchdog_secs == 300
    assert s.healthcheck_url == ""
    assert s.timeline_days == 7
    assert s.export_dir == Path("frontend/dist/data")
    assert s.user_agent == "ct-reliability-tracker/0.1 (+<repo url>)"


def test_env_overrides_and_is_case_insensitive(monkeypatch):
    monkeypatch.setenv("POLL_SECONDS", "30")
    monkeypatch.setenv("DATABASE_URL", "postgresql://x/y")
    s = get_settings()
    assert s.poll_seconds == 30
    assert s.database_url == "postgresql://x/y"


def test_get_settings_is_cached():
    assert get_settings() is get_settings()


def test_reads_dotenv_file(tmp_path):
    env = tmp_path / ".env"
    env.write_text("RETENTION_DAYS=14\nUNRELATED=1\n")
    assert Settings(_env_file=env).retention_days == 14
