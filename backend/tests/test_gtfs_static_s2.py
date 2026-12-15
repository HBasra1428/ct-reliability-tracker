"""S2 layout (migration 0004): conversion of the old layout, the view, and the trip lookup."""

from datetime import date

import pytest

from ctrt import timeutil
from ctrt.gtfs_static import resolve_trips
from ctrt.gtfs_static.sql import STOP_LOOKUP_SQL
from ctrt.migrations import runner
from test_gtfs_static import FIXTURE, do_import, make_zip

TZ = "America/Edmonton"


def seed_trip(conn, trip_id="t1", vid=None, seqs=(1, 3, 7), secs=(3600, 88800, 90600)):
    """One version/route/3 stops/trip + trip_schedule in the S2 layout."""
    if vid is None:
        vid = conn.execute(
            "insert into schedule_version (feed_hash, source_url, start_date, end_date) "
            "values (%s, 'x', '2027-01-01', '2027-03-31') returning id",
            (f"h-{trip_id}",),
        ).fetchone()[0]
        conn.execute(
            "insert into route (version_id, route_id, short_name, route_type) "
            "values (%s, 'R-1', '9', 3)",
            (vid,),
        )
        for s in ("a", "b", "c"):
            conn.execute(
                "insert into stop (version_id, stop_id, name) values (%s, %s, %s)",
                (vid, s, s.upper()),
            )
    sidx = [
        r[0]
        for r in conn.execute(
            "select stop_idx from stop where version_id=%s order by stop_id", (vid,)
        )
    ]
    tidx = conn.execute(
        "insert into trip (version_id, trip_id, route_id, service_id) "
        "values (%s, %s, 'R-1', 's') returning trip_idx",
        (vid, trip_id),
    ).fetchone()[0]
    conn.execute(
        "insert into trip_schedule values (%s, %s, %s, %s)", (tidx, list(seqs), sidx, list(secs))
    )
    return vid, tidx


def test_importer_writes_arrays(db, tmp_path):
    db.execute("select 1")
    vid = do_import(db, make_zip(tmp_path)).version_id
    ts = db.execute(
        "select t.trip_id, ts.stop_sequences, ts.arrival_secs, "
        "(select array_agg(st.stop_id order by x.o) from unnest(ts.stop_idx) with ordinality "
        " as x(i, o) join stop st on st.stop_idx = x.i) "
        "from trip_schedule ts join trip t using (trip_idx) where t.version_id=%s order by 1",
        (vid,),
    ).fetchall()
    by = {r[0]: r[1:] for r in ts}
    assert len(by) == 4
    assert by["T_LATE"] == ([1, 2, 3], [85800, 88800, 90605], ["S4", "S5", "S6"])
    assert by["T_BLANK"][1] == [28800, 28926, 29430, 29715, 30000]


def test_view_scheduled_arrival_matches_timeutil_over_24h(db):
    _, tidx = seed_trip(db)
    for d in (date(2027, 1, 12), date(2027, 3, 14), date(2026, 11, 1)):
        db.execute("insert into observation values (%s, %s, 3, 120, 0, 1, 88000)", (d, tidx))
    rows = db.execute(
        "select service_date, scheduled_secs, scheduled_arrival, observed_arrival, "
        "lead_secs, stop_id, route_key, trip_id from ctrt_observation_v order by 1"
    ).fetchall()
    assert len(rows) == 3
    for d, secs, sched, obs, lead, stop, key, trip in rows:
        assert secs == 88800  # 24:40:00, the stop with stop_sequence 3
        assert sched == timeutil.scheduled_ts(d, 88800, TZ)
        assert obs == timeutil.scheduled_ts(d, 88920, TZ)
        assert lead == 88800 + 120 - 88000
        assert (stop, key, trip) == ("b", "9", "t1")


def test_view_skipped_has_no_observed_time(db):
    _, tidx = seed_trip(db)
    db.execute("insert into observation values ('2027-01-12', %s, 7, null, 1, 1, 0)", (tidx,))
    row = db.execute(
        "select delay_secs, observed_arrival, scheduled_secs, stop_id from ctrt_observation_v"
    ).fetchone()
    assert row == (None, None, 90600, "c")


def test_trip_lookup_newest_covering_version_and_positions(db):
    v1, t1 = seed_trip(db, "t1")
    db.execute("update schedule_version set end_date='2027-01-31' where id=%s", (v1,))
    v2, t2 = seed_trip(db, "t1", vid=None, secs=(100, 200, 300))  # same trip_id, newer version
    db.execute("update schedule_version set start_date='2027-01-20' where id=%s", (v2,))
    v3, _ = seed_trip(db, "other")

    assert resolve_trips(db, date(2027, 1, 10), ["t1", "nope"]) == {"t1": (t1, v1)}
    assert resolve_trips(db, date(2027, 1, 25), ["t1"]) == {"t1": (t2, v2)}  # both cover: newest
    assert resolve_trips(db, date(2027, 2, 15), ["t1", "other"]) == {
        "t1": (t2, v2),
        "other": (resolve_trips(db, date(2027, 2, 15), ["other"])["other"][0], v3),
    }

    # non-contiguous stop_sequence: seq 7 is position 3, seq 2 does not exist
    q = dict(service_date=date(2027, 1, 10), trip_id="t1")
    idx, ver, pos, secs, _ = db.execute(STOP_LOOKUP_SQL, {**q, "stop_sequence": 7}).fetchone()
    assert (idx, ver, pos, secs) == (t1, v1, 3, 90600)
    assert db.execute(STOP_LOOKUP_SQL, {**q, "stop_sequence": 3}).fetchone()[3] == 88800
    assert db.execute(STOP_LOOKUP_SQL, {**q, "stop_sequence": 2}).fetchone()[2:4] == (None, None)
    assert (
        db.execute(STOP_LOOKUP_SQL, {**q, "trip_id": "zzz", "stop_sequence": 1}).fetchone() is None
    )


def test_migration_converts_old_layout(empty_db, tmp_path):
    """Apply 0001+0002, populate the OLD layout, then 0004: arrays hold identical times."""
    old = tmp_path / "old"
    old.mkdir()
    for name in ("0001_init.sql", "0002_schedule_version_force.sql"):
        (old / name).write_bytes((runner.MIGRATIONS_DIR / name).read_bytes())
    runner.migrate(empty_db, old)
    c = empty_db
    c.execute(
        "insert into schedule_version (id, feed_hash, source_url, start_date, end_date) "
        "values (1,'h','x','2027-01-01','2027-03-31'), (2,'h2','x','2027-04-01','2027-06-30')"
    )
    for v in (1, 2):
        c.execute("insert into route (version_id, route_id, route_type) values (%s,'R',3)", (v,))
        for s in ("a", "b", "c"):
            c.execute("insert into stop (version_id, stop_id, name) values (%s,%s,'n')", (v, s))
        for t in ("t1", "t2"):
            c.execute(
                "insert into trip (version_id, trip_id, route_id, service_id) "
                "values (%s,%s,'R','s')",
                (v, t),
            )
    rows = [  # (version, trip, seq, stop, secs); t1: non-contiguous, after midnight, unordered
        (1, "t1", 7, "c", 90600),
        (1, "t1", 1, "a", 3600),
        (1, "t1", 3, "b", 88800),
        (1, "t2", 1, "a", 100),
        (1, "t2", 2, "c", 200),
        (2, "t1", 1, "b", 5),
        (2, "t1", 2, "a", 6),
    ]
    for r in rows:
        c.execute(
            "insert into scheduled_stop_time values (%s,%s,%s,%s,%s)",
            (r[0], r[1], r[3] and r[2], r[3], r[4]),
        )
    c.commit()

    assert runner.migrate(c)[-1] == "0004_compact_s2"
    got = c.execute(
        "select t.version_id, t.trip_id, u.seq, st.stop_id, u.secs "
        "from trip_schedule ts join trip t using (trip_idx) "
        "cross join lateral unnest(ts.stop_sequences, ts.stop_idx, ts.arrival_secs) "
        "as u(seq, sidx, secs) join stop st on st.stop_idx = u.sidx"
    ).fetchall()
    assert sorted(got) == sorted((v, t, s, st, secs) for v, t, s, st, secs in rows)
    arr = c.execute(
        "select stop_sequences, arrival_secs from trip_schedule ts join trip t "
        "using (trip_idx) where version_id=1 and trip_id='t1'"
    ).fetchone()
    assert arr == ([1, 3, 7], [3600, 88800, 90600])  # ordered by stop_sequence
    assert c.execute("select to_regclass('scheduled_stop_time')").fetchone() == (None,)
    # same trip_id in two versions gets two distinct, stable trip_idx values
    assert c.execute("select count(distinct trip_idx) from trip").fetchone() == (4,)


def test_migration_refuses_nonempty_observation(empty_db, tmp_path):
    old = tmp_path / "old"
    old.mkdir()
    for name in ("0001_init.sql", "0002_schedule_version_force.sql"):
        (old / name).write_bytes((runner.MIGRATIONS_DIR / name).read_bytes())
    runner.migrate(empty_db, old)
    empty_db.execute(
        "insert into schedule_version (id, feed_hash, source_url, start_date, end_date)"
        " values (1,'h','x','2027-01-01','2027-03-31')"
    )
    empty_db.execute(
        "insert into observation (service_date, trip_id, stop_sequence, stop_id, route_id, "
        "version_id, scheduled_arrival, stop_relationship, last_seen_at, observed_arrival, "
        "delay_secs) values ('2027-01-01','t',1,'s','r',1,now(),0,now(),now(),0)"
    )
    empty_db.commit()
    with pytest.raises(Exception, match="non-empty"):
        runner.migrate(empty_db)
    empty_db.rollback()


def test_migration_count_guard_aborts_on_mismatch(empty_db, tmp_path):
    """An old row the array conversion cannot place (its stop is missing) must abort 0004."""
    old = tmp_path / "old"
    old.mkdir()
    for name in ("0001_init.sql", "0002_schedule_version_force.sql"):
        (old / name).write_bytes((runner.MIGRATIONS_DIR / name).read_bytes())
    runner.migrate(empty_db, old)
    c = empty_db
    c.execute(
        "insert into schedule_version (id, feed_hash, source_url, start_date, end_date)"
        " values (1,'h','x','2027-01-01','2027-03-31')"
    )
    c.execute("insert into route (version_id, route_id, route_type) values (1,'R',3)")
    c.execute("insert into stop (version_id, stop_id, name) values (1,'a','n')")
    c.execute("insert into trip (version_id, trip_id, route_id, service_id) values (1,'t','R','s')")
    c.execute(
        "insert into scheduled_stop_time values (1,'t',1,'a',100), (1,'t',2,'ghost',200)"
    )  # 'ghost' is not in stop: the join drops it
    c.commit()
    with pytest.raises(Exception, match="trip_schedule has 1 stop times"):
        runner.migrate(c)
    c.rollback()
    assert c.execute("select to_regclass('scheduled_stop_time')").fetchone()[0] is not None
    assert c.execute("select to_regclass('trip_schedule')").fetchone() == (None,)  # rolled back


def test_view_keeps_observation_with_unknown_stop_sequence(db):
    _, tidx = seed_trip(db)
    db.execute("insert into observation values ('2027-01-12', %s, 99, 30, 0, 1, 0)", (tidx,))
    row = db.execute(
        "select trip_id, delay_secs, scheduled_secs, scheduled_arrival, stop_id, lead_secs "
        "from ctrt_observation_v"
    ).fetchone()
    assert row == ("t1", 30, None, None, None, None)


def test_two_periods_one_version(db, tmp_path):
    src = FIXTURE.parent / "gtfs-two-periods"
    z = make_zip(tmp_path, src=src)
    v1 = do_import(db, z).version_id
    d_se, d_de = date(2027, 1, 5), date(2027, 1, 12)
    both = resolve_trips(db, d_se, ["SE_T1", "DE_T1"])
    assert both == {"SE_T1": (both["SE_T1"][0], v1), "DE_T1": (both["DE_T1"][0], v1)}
    assert resolve_trips(db, d_de, ["DE_T1"])["DE_T1"][1] == v1

    # one public route number under two route_ids groups into one route_key
    for trip, d in (("SE_T1", d_se), ("DE_T1", d_de)):
        idx = both[trip][0]
        db.execute("insert into observation values (%s, %s, 2, 60, 0, 1, 0)", (d, idx))
    rows = db.execute(
        "select route_id, route_key from ctrt_observation_v order by route_id"
    ).fetchall()
    assert rows == [("R1-20800", "1"), ("R1-20803", "1")]

    # --force makes a newer version; the lookup then resolves to it for both periods
    v2 = do_import(db, z, force=True).version_id
    assert v2 > v1
    after = resolve_trips(db, d_se, ["SE_T1", "DE_T1"])
    assert {t: v for t, (_, v) in after.items()} == {"SE_T1": v2, "DE_T1": v2}
    assert after["SE_T1"][0] != both["SE_T1"][0]  # new trip_idx; the observation keeps the old


def test_view_anchor_matches_timeutil_for_every_day_2026_2028(db):
    """Postgres's America/Edmonton rules must equal Python's (pinned tzdata) for every date."""
    from datetime import timedelta

    rows = db.execute(
        "select d::date, ((d::date + time '12:00') at time zone 'America/Edmonton')"
        " - interval '12 hours' from generate_series('2026-01-01'::date, '2028-12-31'::date,"
        " interval '1 day') as d"
    ).fetchall()
    assert len(rows) == 1096
    bad = [d for d, anchor in rows if anchor != timeutil.service_day_anchor(d, TZ)]
    assert not bad, f"Postgres and Python disagree on the service-day anchor for {bad[:5]}..."
    assert rows[0][0] + timedelta(days=1095) == rows[-1][0]
