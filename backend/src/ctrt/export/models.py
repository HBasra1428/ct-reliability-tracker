"""Pydantic models for each file type in docs/plan.md section 5 (validated before writing)."""

import json
from datetime import date, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class Stats(BaseModel):
    n: int
    on_time_pct: float | None
    early_pct: float | None
    late_pct: float | None
    p50_delay_secs: int | None
    p90_delay_secs: int | None
    trips_scheduled: int
    trips_observed: int
    trips_cancelled: int
    cancel_rate: float | None
    missing_rate: float | None
    coverage: float | None
    n_low_conf: int


class DayStats(Stats):
    service_date: date


class DayTypeStats(Stats):
    day_type: int


class BandStats(Stats):
    day_type: int
    time_band: int


class Scorecard(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    from_: date = Field(alias="from")
    to: date
    overall: Stats
    by_day_type: list[DayTypeStats]
    by_band: list[BandStats]


class Route(BaseModel):
    route_id: str  # = route_key (short name); the per-period route_id is not exposed
    short_name: str | None
    long_name: str | None
    route_type: int | None
    color: str | None


class RouteListItem(Route):
    last28: Stats | None


class RouteFile(BaseModel):
    route: Route
    windows: dict[str, Scorecard]
    daily: list[DayStats]


class Window(BaseModel):
    min_secs: int
    max_secs: int


class TimeBand(BaseModel):
    id: int
    label: str
    start: str
    end: str


class ScheduleVersion(BaseModel):
    id: int
    start_date: date
    end_date: date


class Collector(BaseModel):
    last_flush_at: datetime | None
    last_feed_timestamp: datetime | None
    flush_ok_24h_pct: float | None


class Meta(BaseModel):
    generated_at: datetime
    data_start: date | None
    data_end: date | None
    last_rollup_date: date | None
    on_time_window: Window
    time_bands: list[TimeBand]
    retention_days: int
    timeline_days: int
    timeline_dates: list[date]
    schedule_version: ScheduleVersion | None
    collector: Collector


class LeaderRow(Stats):
    rank: int
    route: str


class Leaderboard(BaseModel):
    month: str
    min_obs: int
    worst: list[LeaderRow]
    best: list[LeaderRow]
    excluded_low_volume: list[str]


class LeaderboardIndexItem(BaseModel):
    month: str
    routes_ranked: int


class StopRef(BaseModel):
    stop_id: str
    stop_code: str | None
    name: str
    lat: float | None
    lon: float | None


class Hour(BaseModel):
    hour: int
    n: int
    on_time_pct: float | None
    p10: int | None
    p25: int | None
    p50: int | None
    p75: int | None
    p90: int | None


class Hours(BaseModel):
    hours: list[Hour]


class StopFile(BaseModel):
    stop: StopRef
    window_start: date
    window_end: date
    routes: list[str]
    weekday: Hours
    weekend: Hours


class Columnar(BaseModel):
    seq: list[int]
    stop_id: list[str | None]
    sched_secs: list[int | None]
    delay: list[int | None]  # null = skipped
    n_updates: list[int]
    rel: list[int]
    low_conf: list[int]


class Trip(BaseModel):
    trip_id: str
    headsign: str | None
    direction_id: int | None
    first_scheduled_secs: int | None
    final_delay_secs: int | None
    cancelled: bool
    stops: Columnar


class TripsFile(BaseModel):
    route: str
    service_date: date
    anchor: datetime
    trips: list[Trip]


class CoverageDay(BaseModel):
    service_date: date
    coverage: float | None
    gap_minutes: int | None
    longest_gap_minutes: int | None


# One adapter per file type; the key is also the schema file name.
ADAPTERS = {
    "meta": TypeAdapter(Meta),
    "routes": TypeAdapter(list[RouteListItem]),
    "route": TypeAdapter(RouteFile),
    "leaderboard_index": TypeAdapter(list[LeaderboardIndexItem]),
    "leaderboard": TypeAdapter(Leaderboard),
    "stops_index": TypeAdapter(list[StopRef]),
    "stop": TypeAdapter(StopFile),
    "trips": TypeAdapter(TripsFile),
    "coverage": TypeAdapter(list[CoverageDay]),
}


def write_schemas(root: Path) -> None:
    """``root/schema/<name>.schema.json`` for every file type."""
    (root / "schema").mkdir(parents=True, exist_ok=True)
    for name, ta in ADAPTERS.items():
        (root / "schema" / f"{name}.schema.json").write_text(
            json.dumps(ta.json_schema(), indent=1), encoding="utf-8"
        )
