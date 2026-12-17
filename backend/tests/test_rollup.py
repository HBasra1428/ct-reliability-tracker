"""Rollup, histogram, coverage, profile and prune against Postgres, with hand-built answers."""

import random
from datetime import date, timedelta

import pytest

from ctrt import timeutil
from ctrt.rollup import hist
from ctrt.rollup.cli import SIZED_TABLES, prune, rollup_dates

TZ = "America/Edmonton"
D = date(2026, 12, 10)  # a Thursday


@pytest.fixture
def sched(db):
    """Version covering D, route short_names A (route_id RA), B, C, P; stops a b c."""
    vid = db.execute(
        "insert into schedule_version (feed_hash, source_url, start_date, end_date) "
        "values ('h', 'x', '2026-12-01', '2026-12-31') returning id"
    ).fetchone()[0]
    for rid, short in (("RA", "A"), ("RB", "B"), ("RC", "C"), ("RP", "P"), ("RD", "D")):
        db.execute(
            "insert into route (version_id, route_id, short_name, route_type) "
            "values (%s, %s, %s, 3)",
            (vid, rid, short),
        )
    for s in "abc":
        db.execute("insert into stop (version_id, stop_id, name) values (%s, %s, %s)", (vid, s, s))
    # one ok poll on every date used here: a date nobody polled gets no rollup rows
    for i in range(-25, 4):
        at = timeutil.service_day_anchor(D + timedelta(days=i), TZ) + timedelta(hours=5)
        db.execute("insert into fetch_log (fetched_at, ok) values (%s, true)", (at,))
    return vid


def add_trip(db, vid, route, trip_id, secs, days=(D,)):
    sidx = [
        r[0]
        for r in db.execute(
            "select stop_idx from stop where version_id=%s order by stop_id", (vid,)
        )
    ]
    tidx = db.execute(
        "insert into trip (version_id, trip_id, route_id, service_id) values (%s,%s,%s,'s') "
        "returning trip_idx",
        (vid, trip_id, route),
    ).fetchone()[0]
    n = len(secs)
    db.execute(
        "insert into trip_schedule values (%s, %s, %s, %s)",
        (tidx, list(range(1, n + 1)), [sidx[i % 3] for i in range(n)], list(secs)),
    )
    for d in days:
        db.execute("insert into service_day values (%s, %s, 's') on conflict do nothing", (vid, d))
    return tidx, secs


def see(db, trip, seq, delay, lead=60, rel=0, d=D):
    """Observation whose prediction lead (scheduled+delay-last_seen) is `lead` seconds."""
    tidx, secs = trip
    last_seen = None if delay is None else secs[seq - 1] + delay - lead
    db.execute(
        "insert into observation (service_date, trip_idx, stop_sequence, delay_secs, stop_rel, "
        "last_seen_secs) values (%s,%s,%s,%s,%s,%s)",
        (d, tidx, seq, delay, rel, last_seen if last_seen is not None else 0),
    )


def rollup_rows(db, d=D):
    return db.execute(
        "select route_key, time_band, n, n_on_time, n_early, n_late, n_skipped, n_low_conf, "
        "p50_delay, p90_delay, delay_hist, trips_scheduled, trips_observed, trips_cancelled, "
        "coverage from route_daily_rollup where service_date = %s order by 1, 2",
        (d,),
    ).fetchall()


def seed_route_a(db, vid):
    t1 = add_trip(db, vid, "RA", "T1", (28800, 29400, 30000))
    t2 = add_trip(db, vid, "RA", "T2", (29000, 29600, 30200))
    t3 = add_trip(db, vid, "RA", "T3", (30600, 31200, 31800))
    t4 = add_trip(db, vid, "RA", "T4", (31500, 32100, 32700))  # cancelled, never observed
    for seq, delay in ((1, -61), (2, -60), (3, 0)):
        see(db, t1, seq, delay)
    see(db, t2, 1, 300)
    see(db, t2, 2, 301, lead=600)  # exactly at the limit: confident
    see(db, t2, 3, 600, lead=-30)  # post-pass update, negative lead: confident
    see(db, t3, 1, 1200)
    see(db, t3, 2, 100, lead=601)  # one second over: low confidence
    see(db, t3, 3, None, rel=1)  # skipped
    db.execute(
        "insert into trip_cancellation (service_date, trip_idx, first_seen_at, last_seen_at) "
        "values (%s, %s, now(), now())",
        (D, t4[0]),
    )


def test_exact_counts_percentiles_histogram_and_trip_counts(db, sched):
    seed_route_a(db, sched)
    add_trip(db, sched, "RB", "B1", (54000, 54600))  # 15:00, never observed
    rollup_dates(db, [D])
    a, b = rollup_rows(db)
    expected_hist = [0] * 42
    for i, c in {9: 1, 10: 1, 11: 1, 16: 2, 21: 1, 31: 1}.items():
        expected_hist[i] = c
    # delays -61 -60 0 300 301 600 1200: -60 and 300 are on time, -61 and 301 are not
    assert a[:10] == ("A", 1, 7, 3, 1, 3, 1, 1, 300, 840)
    assert a[10] == expected_hist
    assert a[11:14] == (4, 3, 1)  # scheduled, observed (T1 T2 T3), cancelled (T4)
    assert b[:3] == ("B", 3, 0)
    assert b[8:10] == (None, None) and b[10] == [0] * 42 and b[11:14] == (1, 0, 0)


def test_four_trips_two_observed_one_cancelled_one_reinstated(db, sched):
    ts = [add_trip(db, sched, "RD", f"D{i}", (28800 + i * 60,)) for i in range(4)]
    see(db, ts[0], 1, 10)
    see(db, ts[1], 1, 20)
    see(db, ts[3], 1, 30)  # cancelled, then reinstated and observed: its delay row is kept
    for t in (ts[2], ts[3]):
        db.execute(
            "insert into trip_cancellation (service_date, trip_idx, first_seen_at, last_seen_at) "
            "values (%s, %s, now(), now())",
            (D, t[0]),
        )
    rollup_dates(db, [D])
    (row,) = rollup_rows(db)
    assert (row[2], row[11:14]) == (3, (4, 3, 1))


def test_schedule_change_after_observing_counts_a_trip_once(db, sched):
    x = add_trip(db, sched, "RA", "X", (28800,))
    see(db, x, 1, 10)
    v2 = db.execute(
        "insert into schedule_version (feed_hash, source_url, start_date, end_date) "
        "values ('h2', 'x', '2026-12-01', '2026-12-31') returning id"
    ).fetchone()[0]
    db.execute(
        "insert into route (version_id, route_id, short_name, route_type) values (%s,'RA','A',3)",
        (v2,),
    )
    for s_ in "abc":
        db.execute("insert into stop (version_id, stop_id, name) values (%s, %s, %s)", (v2, s_, s_))
    add_trip(db, v2, "RA", "X", (28800,))  # same trip re-imported under the new version
    add_trip(db, v2, "RA", "Y", (29000,))  # only in the new version
    rollup_dates(db, [D])
    (row,) = rollup_rows(db)
    assert row[11:14] == (2, 1, 0)  # scheduled X and Y, observed X once


def test_after_midnight_and_before_four_are_band_5_on_the_same_service_date(db, sched):
    late = add_trip(db, sched, "RC", "C1", (88200, 88800), days=(D, D + timedelta(days=1)))  # 24:30
    early = add_trip(db, sched, "RC", "C2", (10800, 11400))  # 03:00
    see(db, late, 1, 0)
    see(db, early, 1, 0)
    rollup_dates(db, [D])
    assert [(r[0], r[1], r[2]) for r in rollup_rows(db)] == [("C", 5, 2)]
    assert rollup_rows(db, D + timedelta(days=1)) == []


def test_idempotent_and_picks_up_late_rows(db, sched):
    seed_route_a(db, sched)
    rollup_dates(db, [D])
    first = rollup_rows(db)
    rollup_dates(db, [D])
    assert rollup_rows(db) == first
    add_trip(db, sched, "RA", "T5", (28900,))
    see(
        db,
        (db.execute("select trip_idx from trip where trip_id='T5'").fetchone()[0], (28900,)),
        1,
        10,
    )
    rollup_dates(db, [D])
    assert rollup_rows(db)[0][2] == first[0][2] + 1


def test_coverage_band_and_daily(db, sched):
    seed_route_a(db, sched)
    anchor = timeutil.service_day_anchor(D, TZ)
    db.execute("delete from fetch_log")
    # ok polls every minute from 04:00 to 15:59; nothing else (a failed poll must not count)
    db.execute(
        "insert into fetch_log (fetched_at, ok) select %s + make_interval(mins => m) "
        "+ interval '5 seconds', true from generate_series(240, 959) m",
        (anchor,),
    )
    db.execute("insert into fetch_log (fetched_at, ok) values (%s, false)", (anchor,))
    rollup_dates(db, [D])
    assert float(rollup_rows(db)[0][14]) == 1.0  # band 1 fully polled
    assert db.execute(
        "select coverage, gap_minutes, longest_gap_minutes, ok_polls, expected_polls "
        "from daily_coverage where service_date = %s",
        (D,),
    ).fetchone() == (pytest.approx(0.5), 720, 720, 720, 1440)
    add_trip(db, sched, "RB", "B1", (54000,))  # band 3 = minutes 900..1079, 60 polled
    rollup_dates(db, [D])
    assert float(rollup_rows(db)[1][14]) == pytest.approx(1 / 3, abs=1e-3)


def test_stop_profile_weekday_weekend_and_minimum(db, sched):
    sat = D + timedelta(days=2)
    for d, k in ((D, 20), (sat, 20)):
        for i in range(k):
            see(db, add_trip(db, sched, "RP", f"P{d}{i}", (29000 + i,), days=(d,)), 1, i * 10, d=d)
    few = add_trip(db, sched, "RB", "few", (33000,))  # 1 observation: dropped (n < 20)
    see(db, few, 1, 0)
    rollup_dates(db, [D, sat], profile_end=sat)
    rows = db.execute(
        "select stop_id, day_type, hour, n, n_on_time, p10, p50, p90, route_ids "
        "from stop_hour_profile order by day_type"
    ).fetchall()
    # delays 0,10..190: 0..190 all on time; p10 = 19, p50 = 95, p90 = 171
    assert rows[0][:8] == ("a", 0, 8, 20, 20, 19, 95, 171) and rows[0][8] == ["P"]
    assert rows[1][:2] == ("a", 1) and len(rows) == 2
    # window dates are the real first and last dates with data, not the requested window
    assert db.execute(
        "select distinct window_start, window_end from stop_hour_profile"
    ).fetchall() == [(D, sat)]


def test_prune_only_rolled_dates_and_old_enough(db, sched):
    old, unrolled, recent = D - timedelta(days=20), D - timedelta(days=21), D
    t = add_trip(db, sched, "RA", "T1", (28800,), days=(old, unrolled, recent))
    for d in (old, unrolled, recent):
        see(db, t, 1, 0, d=d)
    rollup_dates(db, [old, recent])
    assert prune(db, D) == [old]
    assert [r[0] for r in db.execute("select service_date from observation order by 1")] == [
        unrolled,
        recent,
    ]
    assert set(SIZED_TABLES) <= {r[0] for r in db.execute("select relname from pg_class")}


def test_sql_bins_bands_equal_python(db):
    sql = dict(db.execute("select s, ctrt_delay_bin(s) from generate_series(-900, 2100) s"))
    assert all(sql[s] == hist.bin_index(s) for s in range(-900, 2101))
    assert {hist.bin_index(s) for s in range(-900, 2101)} == set(range(42))
    for h in range(-3, 41):
        assert db.execute("select ctrt_time_band(%s)", (h,)).fetchone()[0] == timeutil.time_band(h)


def test_merged_histograms_match_exact_percentile_within_one_bin(db):
    rng = random.Random(7)
    days = [[int(rng.gauss(120, 300)) for _ in range(500)] for _ in range(2)]
    merged = hist.merge(
        [[sum(hist.bin_index(x) == i for x in day) for i in range(42)] for day in days]
    )
    for q in (0.5, 0.9):
        exact = db.execute(
            "select percentile_cont(%s) within group (order by x) from unnest(%s::int[]) x",
            (q, days[0] + days[1]),
        ).fetchone()[0]
        assert abs(hist.percentile(merged, q) - exact) <= 60


def test_hist_edges_and_empty():
    assert hist.percentile([0] * 42, 0.5) is None
    assert hist.bin_index(-601) == 0 and hist.bin_index(1799) == 40 and hist.bin_index(1800) == 41
    with pytest.raises(ValueError):
        hist.merge([[1, 2]])


def test_zero_poll_date_gets_no_rollup_rows_and_old_ones_are_removed(db, sched):
    seed_route_a(db, sched)
    db.execute("delete from fetch_log")
    db.execute(
        "insert into route_daily_rollup (service_date, route_key, time_band, n, n_on_time, "
        "n_early, n_late, n_skipped, n_low_conf, delay_hist, trips_scheduled, trips_observed, "
        "trips_cancelled, coverage) values (%s, 'A', 1, 0, 0, 0, 0, 0, 0, %s, 4, 0, 0, 0)",
        (D, [0] * 42),
    )
    rollup_dates(db, [D])  # no fetch_log rows at all: collection hadn't started
    assert rollup_rows(db) == []
    cov = "select coverage, ok_polls from daily_coverage where service_date = %s"
    assert db.execute(cov, (D,)).fetchone() is None  # before collection: no fake 0% day

    db.execute("insert into fetch_log (fetched_at, ok) values (%s::date - 3, true)", (D,))
    rollup_dates(db, [D])  # collector ran before D, then nothing on D: a real outage
    assert rollup_rows(db) == []
    assert db.execute(cov, (D,)).fetchone() == (0, 0)
