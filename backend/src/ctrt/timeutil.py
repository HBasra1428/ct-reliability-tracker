"""Service-day maths. The only place it lives (spec pitfall #2).

GTFS stop times are seconds from the start of a *service day*, which is not a calendar day:
trips run past 24:00:00, and the service day is anchored at *local noon minus 12 hours*, in
elapsed time. On a DST day that anchor is not local midnight. For example:

* 2026-03-08 (spring forward): anchor = 2026-03-07 23:00 MST (06:00Z).
* a fall-back day such as 2026-11-01 in America/Denver: anchor = 01:00 MDT (07:00Z).
  (tzdata 2026f has Edmonton on permanent daylight time from 2026-03-08: no fall-back there.)

Always go through ``scheduled_ts``; never add ``timedelta`` to a local datetime.
"""

import re
from datetime import UTC, date, datetime, timedelta, tzinfo
from zoneinfo import ZoneInfo

_GTFS_TIME = re.compile(r"^(\d{1,2}):([0-5]\d):([0-5]\d)$")
_SERVICE_DATE = re.compile(r"^\d{8}$")


def _zone(tz: str | tzinfo) -> tzinfo:
    return ZoneInfo(tz) if isinstance(tz, str) else tz


def parse_gtfs_time(value: str) -> int:
    """'25:10:05' -> 90605. Accepts H:MM:SS / HH:MM:SS, hours >= 24 allowed."""
    m = _GTFS_TIME.match(value.strip())
    if m is None:
        raise ValueError(f"invalid GTFS time {value!r}: expected H:MM:SS or HH:MM:SS")
    hours, minutes, seconds = map(int, m.groups())
    return hours * 3600 + minutes * 60 + seconds


def parse_service_date(value: str) -> date:
    """'20261213' -> date(2026, 12, 13)."""
    if _SERVICE_DATE.match(value) is None:
        raise ValueError(f"invalid service date {value!r}: expected YYYYMMDD")
    try:
        return date(int(value[:4]), int(value[4:6]), int(value[6:]))
    except ValueError:
        raise ValueError(f"invalid service date {value!r}: not a real calendar date") from None


def service_day_anchor(service_date: date, tz: str | tzinfo) -> datetime:
    """Local noon on ``service_date`` minus 12 elapsed hours, as an aware UTC datetime."""
    noon = datetime(service_date.year, service_date.month, service_date.day, 12, tzinfo=_zone(tz))
    return noon.astimezone(UTC) - timedelta(hours=12)  # subtract in UTC, never in local time


def scheduled_ts(service_date: date, secs: int, tz: str | tzinfo) -> datetime:
    """The instant ``secs`` seconds after the service-day anchor, as an aware UTC datetime."""
    return service_day_anchor(service_date, tz) + timedelta(seconds=secs)


def service_hour(service_date: date, ts: datetime, tz: str | tzinfo) -> int:
    """Whole hours elapsed from the anchor to ``ts``. 0..23, or more after midnight (e.g. 25)."""
    if ts.tzinfo is None:
        raise ValueError("ts must be timezone-aware")
    return (ts - service_day_anchor(service_date, tz)) // timedelta(hours=1)


def time_band(hour: int) -> int:
    """Service-day hour -> band id (docs/plan.md section 4).

    0 early 04-06 | 1 AM peak 07-08 | 2 midday 09-14 | 3 PM peak 15-17 | 4 evening 18-21 |
    5 night 22-27, plus anything before 04:00.
    """
    if 4 <= hour < 7:
        return 0
    if 7 <= hour < 9:
        return 1
    if 9 <= hour < 15:
        return 2
    if 15 <= hour < 18:
        return 3
    if 18 <= hour < 22:
        return 4
    return 5


def day_type(service_date: date) -> int:
    """0 weekday (Mon-Fri), 1 weekend (Sat, Sun). Holidays are not special-cased."""
    return 1 if service_date.weekday() >= 5 else 0
