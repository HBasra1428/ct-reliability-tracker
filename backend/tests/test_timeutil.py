from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from ctrt.timeutil import (
    day_type,
    parse_gtfs_time,
    parse_service_date,
    scheduled_ts,
    service_day_anchor,
    service_hour,
    time_band,
)

# NOTE: tzdata 2026f moves America/Edmonton to permanent daylight time from 2026-03-08, so there
# is no fall-back on 2026-11-01 there any more. The fall-back tests use America/Denver, which has
# the Mountain-time rules the plan assumed for Calgary (spring 2026-03-08, fall 2026-11-01).
# Edmonton is used where its rules are unambiguous: winter before 2026-03-08 and the spring jump.
TZ = "America/Edmonton"
LOCAL = ZoneInfo(TZ)
DEN = "America/Denver"
DEN_LOCAL = ZoneInfo(DEN)


def utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


# ---- parsing ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "secs"),
    [
        ("00:00:00", 0),
        ("0:00:00", 0),
        ("5:07:09", 18429),
        ("08:15:30", 29730),
        ("24:00:00", 86400),
        ("25:10:05", 90605),
        ("48:00:00", 172800),
        (" 25:10:05 ", 90605),
    ],
)
def test_parse_gtfs_time(text, secs):
    assert parse_gtfs_time(text) == secs


@pytest.mark.parametrize(
    "text", ["", "garbage", "12:00", "12:60:00", "12:00:60", "-1:00:00", "1:2:3", "12:00:00:00"]
)
def test_parse_gtfs_time_rejects_garbage(text):
    with pytest.raises(ValueError, match="invalid GTFS time"):
        parse_gtfs_time(text)


def test_parse_service_date():
    assert parse_service_date("20261213") == date(2026, 12, 13)


@pytest.mark.parametrize("text", ["", "2026-12-13", "2026121", "202612130", "abcdefgh"])
def test_parse_service_date_rejects_bad_format(text):
    with pytest.raises(ValueError, match="expected YYYYMMDD"):
        parse_service_date(text)


def test_parse_service_date_rejects_impossible_date():
    with pytest.raises(ValueError, match="not a real calendar date"):
        parse_service_date("20260230")


# ---- anchor and scheduled_ts: ordinary day -----------------------------------------------


def test_anchor_ordinary_day_is_local_midnight():
    # 2026-02-13 is MST (UTC-7): local midnight = 07:00Z.
    anchor = service_day_anchor(date(2026, 2, 13), TZ)
    assert anchor == utc(2026, 2, 13, 7)
    assert anchor.utcoffset() == timedelta(0)


def test_anchor_accepts_tzinfo_objects():
    assert service_day_anchor(date(2026, 2, 13), LOCAL) == utc(2026, 2, 13, 7)


def test_after_midnight_trip_lands_on_next_calendar_day():
    # Saturday 2026-02-14 service day, 24:40:00 -> Sunday 00:40 local (07:40Z).
    ts = scheduled_ts(date(2026, 2, 14), parse_gtfs_time("24:40:00"), TZ)
    assert ts == utc(2026, 2, 15, 7, 40)
    local = ts.astimezone(LOCAL)
    assert (local.date(), local.hour, local.minute) == (date(2026, 2, 15), 0, 40)
    assert local.strftime("%A") == "Sunday"
    assert date(2026, 2, 14).strftime("%A") == "Saturday"


def test_scheduled_ts_summer_offset():
    # 2026-07-01 is MDT (UTC-6): 08:00 local = 14:00Z.
    assert scheduled_ts(date(2026, 7, 1), 8 * 3600, TZ) == utc(2026, 7, 1, 14)


# ---- DST: spring forward 2026-03-08 -------------------------------------------------------
# Anchor = noon MDT (18:00Z) - 12 h = 06:00Z = 23:00 MST on 03-07.
# The clocks jump 02:00 MST -> 03:00 MDT at 09:00Z.


@pytest.mark.parametrize(
    ("hhmmss", "expected_utc", "expected_local"),
    [
        ("01:30:00", utc(2026, 3, 8, 7, 30), "2026-03-08 00:30 MST"),
        ("02:30:00", utc(2026, 3, 8, 8, 30), "2026-03-08 01:30 MST"),
        ("03:30:00", utc(2026, 3, 8, 9, 30), "2026-03-08 03:30 MDT"),
        ("25:30:00", utc(2026, 3, 9, 7, 30), "2026-03-09 01:30 MDT"),
    ],
)
def test_spring_forward_day(hhmmss, expected_utc, expected_local):
    assert service_day_anchor(date(2026, 3, 8), TZ) == utc(2026, 3, 8, 6)
    ts = scheduled_ts(date(2026, 3, 8), parse_gtfs_time(hhmmss), TZ)
    assert ts == expected_utc
    assert ts.astimezone(LOCAL).strftime("%Y-%m-%d %H:%M %Z") == expected_local


def test_spring_forward_day_lengths():
    # The 23 h service day is the one whose anchor-to-anchor span is 23 h.
    def span(d: date) -> timedelta:
        return service_day_anchor(d + timedelta(days=1), TZ) - service_day_anchor(d, TZ)

    assert span(date(2026, 3, 7)) == timedelta(hours=23)
    assert span(date(2026, 3, 8)) == timedelta(hours=24)
    assert span(date(2026, 3, 6)) == timedelta(hours=24)


# ---- DST: fall back 2026-11-01 (America/Denver, see note at top) ----
# Anchor = noon MST (19:00Z) - 12 h = 07:00Z = 01:00 MDT.
# The clocks go 02:00 MDT -> 01:00 MST at 08:00Z.


@pytest.mark.parametrize(
    ("hhmmss", "expected_utc", "expected_local"),
    [
        ("01:30:00", utc(2026, 11, 1, 8, 30), "2026-11-01 01:30 MST"),
        ("02:30:00", utc(2026, 11, 1, 9, 30), "2026-11-01 02:30 MST"),
        ("03:30:00", utc(2026, 11, 1, 10, 30), "2026-11-01 03:30 MST"),
        ("25:30:00", utc(2026, 11, 2, 8, 30), "2026-11-02 01:30 MST"),
    ],
)
def test_fall_back_day(hhmmss, expected_utc, expected_local):
    assert service_day_anchor(date(2026, 11, 1), DEN) == utc(2026, 11, 1, 7)
    ts = scheduled_ts(date(2026, 11, 1), parse_gtfs_time(hhmmss), DEN)
    assert ts == expected_utc
    assert ts.astimezone(DEN_LOCAL).strftime("%Y-%m-%d %H:%M %Z") == expected_local


@pytest.mark.parametrize(
    ("hhmmss", "expected_utc", "expected_local"),
    [
        # The 25 h service day (10-31): 01:30 happens twice in local time; elapsed time is exact.
        ("25:30:00", utc(2026, 11, 1, 7, 30), "2026-11-01 01:30 MDT"),
        ("26:30:00", utc(2026, 11, 1, 8, 30), "2026-11-01 01:30 MST"),
        ("27:30:00", utc(2026, 11, 1, 9, 30), "2026-11-01 02:30 MST"),
    ],
)
def test_fall_back_ambiguous_hour_is_resolved_by_elapsed_time(hhmmss, expected_utc, expected_local):
    assert service_day_anchor(date(2026, 10, 31), DEN) == utc(2026, 10, 31, 6)
    ts = scheduled_ts(date(2026, 10, 31), parse_gtfs_time(hhmmss), DEN)
    assert ts == expected_utc
    assert ts.astimezone(DEN_LOCAL).strftime("%Y-%m-%d %H:%M %Z") == expected_local


def test_fall_back_day_lengths():
    def span(d: date) -> timedelta:
        return service_day_anchor(d + timedelta(days=1), DEN) - service_day_anchor(d, DEN)

    assert span(date(2026, 10, 31)) == timedelta(hours=25)
    assert span(date(2026, 11, 1)) == timedelta(hours=24)


# ---- service_hour: round trips --------------------------------------------------------------


@pytest.mark.parametrize("tz", [TZ, DEN])
@pytest.mark.parametrize("service_date", [date(2026, 3, 7), date(2026, 3, 8), date(2026, 10, 31)])
@pytest.mark.parametrize("hour", [0, 1, 2, 3, 4, 12, 23, 24, 25, 27])
def test_service_hour_round_trip_on_dst_days(tz, service_date, hour):
    base = scheduled_ts(service_date, hour * 3600, tz)
    assert service_hour(service_date, base, tz) == hour
    assert service_hour(service_date, base + timedelta(minutes=59, seconds=59), tz) == hour
    assert service_hour(service_date, base - timedelta(seconds=1), tz) == hour - 1


@pytest.mark.parametrize("tz", [TZ, DEN, "UTC"])
def test_noon_invariant_holds_every_day_of_2026_whatever_tzdata_says(tz):
    """anchor + 12 h is local noon, by definition. Independent of any DST rule."""
    zone = ZoneInfo(tz)
    for ordinal in range(date(2026, 1, 1).toordinal(), date(2027, 1, 1).toordinal()):
        d = date.fromordinal(ordinal)
        noon = datetime(d.year, d.month, d.day, 12, tzinfo=zone)
        assert scheduled_ts(d, 12 * 3600, tz) == noon


def test_service_hour_is_not_the_wall_clock_hour():
    d = date(2026, 2, 14)
    assert service_hour(d, scheduled_ts(d, parse_gtfs_time("24:40:00"), TZ), TZ) == 24
    assert service_hour(d, utc(2026, 2, 15, 7, 40), TZ) == 24  # 00:40 local Sunday


def test_service_hour_rejects_naive_datetime():
    with pytest.raises(ValueError, match="timezone-aware"):
        service_hour(date(2026, 12, 13), datetime(2026, 12, 13, 8), TZ)


def test_scheduled_ts_round_trips_through_secs():
    d = date(2026, 12, 13)
    for secs in (0, 3600, 29730, 86399, 90605):
        ts = scheduled_ts(d, secs, TZ)
        assert (ts - service_day_anchor(d, TZ)).total_seconds() == secs


# ---- bands and day type ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("hour", "band"),
    [
        (-1, 5),
        (0, 5),
        (3, 5),
        (4, 0),
        (6, 0),
        (7, 1),
        (8, 1),
        (9, 2),
        (14, 2),
        (15, 3),
        (17, 3),
        (18, 4),
        (21, 4),
        (22, 5),
        (24, 5),
        (27, 5),
        (29, 5),
    ],
)
def test_time_band(hour, band):
    assert time_band(hour) == band


def test_day_type():
    assert [day_type(date(2026, 12, d)) for d in range(7, 14)] == [0, 0, 0, 0, 0, 1, 1]


def test_edmonton_is_utc_minus_6_after_2026_03_08():
    """Pins tzdata >= 2026f (permanent daylight time). An older tzdata would give UTC-7 here."""
    d = date(2026, 12, 14)
    assert service_day_anchor(d, TZ) == utc(2026, 12, 14, 6)  # local midnight = 06:00Z
    assert scheduled_ts(d, 8 * 3600, TZ) == utc(2026, 12, 14, 14)
    assert datetime(2026, 12, 14, 12, tzinfo=LOCAL).utcoffset() == timedelta(hours=-6)
    # no fall-back on 2026-11-01 in Edmonton: a 24 h day
    nov1 = service_day_anchor(date(2026, 11, 2), TZ) - service_day_anchor(date(2026, 11, 1), TZ)
    assert nov1 == timedelta(hours=24)
