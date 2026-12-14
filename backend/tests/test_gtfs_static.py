"""W2 importer tests. Offline: a hand-written fixture feed is zipped at runtime."""

import logging
import zipfile
from datetime import date
from pathlib import Path

import pytest

from ctrt.cli import build_parser
from ctrt.gtfs_static import active_versions
from ctrt.gtfs_static.importer import (
    StopTimeStats,
    ValidationError,
    download,
    import_zip,
    resolve_trip_times,
)
from ctrt.gtfs_static.prune import prune_schedules

FIXTURE = Path(__file__).parent / "fixtures" / "gtfs-importer"


def make_zip(
    tmp_path: Path, edits: dict[str, str | None] | None = None, name="feed.zip", src: Path = FIXTURE
) -> Path:
    """Zip the fixture folder. ``edits`` maps file name -> replacement text (None = drop file)."""
    edits = edits or {}
    path = tmp_path / name
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(src.glob("*.txt")):
            if f.name in edits:
                if edits[f.name] is not None:
                    zf.writestr(f.name, edits[f.name])
            else:
                zf.write(f, f.name)
        for fname, text in edits.items():
            if text is not None and not (src / fname).exists():
                zf.writestr(fname, text)
    return path


def read(name: str) -> str:
    return (FIXTURE / name).read_text(encoding="utf-8")


@pytest.fixture
def conn(db):
    """The test connection inside an open transaction, so the importer's own transaction is a
    savepoint and everything is rolled back after the test."""
    db.execute(
        "create temp view sst as select t.version_id, t.trip_id, u.seq as stop_sequence,"
        " st.stop_id, u.secs as arrival_secs from trip_schedule ts join trip t using (trip_idx)"
        " cross join lateral unnest(ts.stop_sequences, ts.stop_idx, ts.arrival_secs)"
        " as u(seq, sidx, secs) join stop st on st.stop_idx = u.sidx"
    )
    return db


def count(conn, table):
    return conn.execute(f"select count(*) from {table}").fetchone()[0]


def do_import(conn, zip_path, **kw):
    return import_zip(conn, zip_path, source_url="test://feed", **kw)


# ---------------------------------------------------------------------------------- import


def test_import_creates_one_version_with_right_counts(conn, tmp_path):
    res = do_import(conn, make_zip(tmp_path))
    assert res.status == "imported"
    assert count(conn, "schedule_version") == 1
    vid = res.version_id
    for table, n in {
        "route": 3,
        "stop": 6,
        "trip": 4,
        "service_day": 12,
        "sst": 14,
    }.items():
        assert (
            conn.execute(f"select count(*) from {table} where version_id=%s", (vid,)).fetchone()[0]
            == n
        ), table
    start, end, counts = conn.execute(
        "select start_date, end_date, row_counts from schedule_version where id=%s", (vid,)
    ).fetchone()
    assert (start, end) == (date(2027, 1, 4), date(2027, 1, 15))
    assert counts["scheduled_stop_times"] == 14
    assert counts["interpolated"] == 2
    assert counts["arrival_filled_from_departure"] == 1
    assert "elapsed_secs" in counts


def test_columns_loaded_by_name(conn, tmp_path):
    do_import(conn, make_zip(tmp_path))
    assert conn.execute("select lat, lon, stop_code from stop where stop_id='S1'").fetchone() == (
        51.05,
        -114.07,
        "1001",
    )
    assert conn.execute("select stop_code from stop where stop_id='S6'").fetchone() == (None,)
    assert conn.execute(
        "select short_name, route_type, color from route where route_id='R3-100'"
    ).fetchone() == ("201", 0, "E31837")


def test_same_zip_is_skipped_and_force_makes_second_version(conn, tmp_path, caplog):
    z = make_zip(tmp_path)
    first = do_import(conn, z)
    with caplog.at_level(logging.INFO):
        again = do_import(conn, z)
    assert again.status == "unchanged" and again.version_id == first.version_id
    assert f"unchanged, version {first.version_id}" in caplog.text
    assert count(conn, "schedule_version") == 1

    before = conn.execute(
        "select trip_id, stop_sequence, stop_id, arrival_secs from sst "
        "where version_id=%s order by 1,2",
        (first.version_id,),
    ).fetchall()
    forced = do_import(conn, z, force=True)
    assert forced.status == "imported" and forced.version_id != first.version_id
    assert count(conn, "schedule_version") == 2
    # same trip_ids in both versions, and the first version is byte-for-byte untouched
    trips = [
        conn.execute("select trip_id from trip where version_id=%s order by 1", (v,)).fetchall()
        for v in (first.version_id, forced.version_id)
    ]
    assert trips[0] == trips[1] != []
    after = conn.execute(
        "select trip_id, stop_sequence, stop_id, arrival_secs from sst "
        "where version_id=%s order by 1,2",
        (first.version_id,),
    ).fetchall()
    assert before == after


def test_dry_run_writes_nothing(conn, tmp_path):
    res = do_import(conn, make_zip(tmp_path), dry_run=True)
    assert res.status == "dry-run" and res.row_counts["scheduled_stop_times"] == 14
    assert count(conn, "schedule_version") == 0


# ------------------------------------------------------------------------------ service_day


def test_service_day_expansion(conn, tmp_path):
    vid = do_import(conn, make_zip(tmp_path)).version_id
    days = {
        (d, s)
        for d, s in conn.execute(
            "select service_date, service_id from service_day where version_id=%s", (vid,)
        )
    }
    assert (date(2027, 1, 4), "WK") in days  # range start (Monday)
    assert (date(2027, 1, 15), "WK") in days  # range end (Friday), inclusive
    assert (date(2027, 1, 16), "WK") not in days  # past the boundary
    assert (date(2027, 1, 9), "WE") in days and (date(2027, 1, 10), "WE") in days
    assert (date(2027, 1, 9), "WK") not in days  # weekday flags: no WK on Saturday
    assert (date(2027, 1, 11), "WE") in days  # added by calendar_dates type 1 (a Monday)
    assert (date(2027, 1, 6), "WK") not in days  # removed by type 2 (a Wednesday)
    assert (date(2027, 1, 5), "WK") in days and (date(2027, 1, 7), "WK") in days
    assert len(days) == 12


def test_calendar_dates_only_feed(conn, tmp_path):
    z = make_zip(
        tmp_path,
        {
            "calendar.txt": None,
            "calendar_dates.txt": "service_id,date,exception_type\n"
            "WK,20270104,1\nWK,20270105,1\nWE,20270109,1\n",
        },
    )
    vid = do_import(conn, z).version_id
    assert count(conn, "service_day") == 3
    assert conn.execute(
        "select start_date, end_date from schedule_version where id=%s", (vid,)
    ).fetchone() == (date(2027, 1, 4), date(2027, 1, 9))


def test_feed_info_defines_range(conn, tmp_path):
    z = make_zip(
        tmp_path,
        {
            "feed_info.txt": "feed_publisher_name,feed_start_date,feed_end_date\n"
            "x,20270101,20270131\n"
        },
    )
    vid = do_import(conn, z).version_id
    assert conn.execute(
        "select start_date, end_date from schedule_version where id=%s", (vid,)
    ).fetchone() == (date(2027, 1, 1), date(2027, 1, 31))


# ----------------------------------------------------------------------------------- times


def test_after_midnight_time_stored_as_secs(conn, tmp_path):
    do_import(conn, make_zip(tmp_path))
    rows = dict(
        conn.execute(
            "select stop_sequence, arrival_secs from sst where trip_id='T_LATE'"
        ).fetchall()
    )
    assert rows == {1: 23 * 3600 + 50 * 60, 2: 88800, 3: 25 * 3600 + 10 * 60 + 5}


def test_blank_times_filled_and_interpolated_by_distance(conn, tmp_path):
    do_import(conn, make_zip(tmp_path))
    rows = dict(
        conn.execute(
            "select stop_sequence, arrival_secs from sst where trip_id='T_BLANK'"
        ).fetchall()
    )
    assert rows[1] == 28800  # 08:00:00
    assert rows[2] == 28800 + round(630 * 0.2)  # by dist: 200 of 1000 between 08:00:00 and 08:10:30
    assert rows[3] == 29430  # arrival blank -> departure 08:10:30
    assert rows[4] == 29430 + 285  # by dist: 500 of 1000 between 08:10:30 and 08:20:00
    assert rows[5] == 30000


def test_interpolation_by_index_without_distance():
    stats = StopTimeStats()
    rows = [
        (1, "a", 1000, 1000, None),
        (2, "b", None, None, None),
        (3, "c", None, None, None),
        (4, "d", 1300, 1300, None),
    ]
    out = resolve_trip_times("t", rows, stats)
    assert [r[2] for r in out] == [1000, 1100, 1200, 1300]
    assert stats.interpolated == 2 and stats.interpolated_by_dist == 0


def test_interpolation_needs_timed_ends():
    with pytest.raises(ValidationError, match="first or last stop"):
        resolve_trip_times("t", [(1, "a", None, None, None), (2, "b", 5, 5, None)], StopTimeStats())


# -------------------------------------------------------------------------------- validation


def assert_rejected(conn, z, match):
    with pytest.raises(ValidationError, match=match):
        do_import(conn, z)
    assert count(conn, "schedule_version") == 0
    assert count(conn, "sst") == 0
    assert count(conn, "route") == 0


def test_missing_file_rejected(conn, tmp_path):
    assert_rejected(conn, make_zip(tmp_path, {"trips.txt": None}), "trips.txt: file is missing")


def test_missing_column_rejected(conn, tmp_path):
    bad = read("stops.txt").replace("stop_name", "name")
    assert_rejected(conn, make_zip(tmp_path, {"stops.txt": bad}), r"stops.txt: missing .*stop_name")


def test_columns_are_found_by_name_not_position(conn, tmp_path):
    shuffled = "stop_sequence,stop_id,trip_id,departure_time,arrival_time\n" + "".join(
        f"{seq},{stop},{trip},{dep},{arr}\n"
        for trip, arr, dep, stop, seq in (
            ("T_BUS", "08:00:00", "08:00:00", "S1", 1),
            ("T_BUS", "08:10:00", "08:10:00", "S2", 2),
        )
    )
    z = make_zip(tmp_path, {"stop_times.txt": shuffled})
    do_import(conn, z)
    assert dict(conn.execute("select stop_sequence, arrival_secs from sst").fetchall()) == {
        1: 28800,
        2: 29400,
    }


def test_orphan_stop_time_trip_rejected(conn, tmp_path):
    bad = read("stop_times.txt") + "T_GHOST,09:00:00,09:00:00,S1,1,0,1\n"
    assert_rejected(conn, make_zip(tmp_path, {"stop_times.txt": bad}), "T_GHOST.*not in trips")


def test_orphan_trip_route_rejected(conn, tmp_path):
    bad = read("trips.txt") + "R9-999,WK,T_X,Nowhere,0\n"
    assert_rejected(conn, make_zip(tmp_path, {"trips.txt": bad}), "R9-999.*not in routes")


def test_bad_time_rejected(conn, tmp_path):
    bad = read("stop_times.txt").replace("08:05:00", "8h05")
    assert_rejected(conn, make_zip(tmp_path, {"stop_times.txt": bad}), "invalid GTFS time")


def test_empty_stop_times_rejected(conn, tmp_path):
    header = read("stop_times.txt").splitlines()[0] + "\n"
    assert_rejected(conn, make_zip(tmp_path, {"stop_times.txt": header}), "no rows")


def test_duplicate_stop_sequence_rejected(conn, tmp_path):
    bad = read("stop_times.txt") + "T_BUS,09:00:00,09:00:00,S1,1,0,1\n"
    assert_rejected(conn, make_zip(tmp_path, {"stop_times.txt": bad}), "duplicate stop_sequence")


def test_failure_during_load_rolls_back(conn, tmp_path, monkeypatch):
    import ctrt.gtfs_static.importer as imp

    real = imp.copy_rows

    def boom(cur, table, *a, **k):
        if table == "trip_schedule":
            raise RuntimeError("disk full")
        return real(cur, table, *a, **k)

    monkeypatch.setattr(imp, "copy_rows", boom)
    with pytest.raises(RuntimeError, match="disk full"):
        do_import(conn, make_zip(tmp_path))
    assert count(conn, "schedule_version") == 0
    assert count(conn, "trip") == 0


def test_ungrouped_stop_times_still_load(conn, tmp_path):
    lines = read("stop_times.txt").splitlines()
    # interleave: move one T_BUS row to the very end
    moved = [lines[0], *lines[2:], lines[1]]
    z = make_zip(tmp_path, {"stop_times.txt": "\n".join(moved) + "\n"})
    res = do_import(conn, z)
    assert res.row_counts["scheduled_stop_times"] == 14
    assert count(conn, "sst") == 14


def test_not_a_zip_rejected(conn, tmp_path):
    p = tmp_path / "x.zip"
    p.write_bytes(b"nope")
    with pytest.raises(ValidationError, match="not a zip"):
        do_import(conn, p)


# --------------------------------------------------------------------------------- versions


def add_version(conn, h, start, end):
    return conn.execute(
        "insert into schedule_version (feed_hash, source_url, start_date, end_date) "
        "values (%s, 'x', %s, %s) returning id",
        (h, start, end),
    ).fetchone()[0]


def test_active_versions_newest_first_and_inclusive(conn):
    a = add_version(conn, "a", date(2027, 1, 1), date(2027, 1, 31))
    b = add_version(conn, "b", date(2027, 1, 15), date(2027, 2, 15))
    assert active_versions(conn, date(2027, 1, 10)) == [a]
    assert active_versions(conn, date(2027, 1, 15)) == [b, a]
    assert active_versions(conn, date(2027, 1, 31)) == [b, a]
    assert active_versions(conn, date(2027, 2, 1)) == [b]
    assert active_versions(conn, date(2026, 12, 31)) == []
    assert active_versions(conn, date(2027, 2, 16)) == []


def add_trip(conn, vid):
    conn.execute("insert into route (version_id, route_id, route_type) values (%s, 'r', 3)", (vid,))
    return conn.execute(
        "insert into trip (version_id, trip_id, route_id, service_id) "
        "values (%s, 't', 'r', 's') returning trip_idx",
        (vid,),
    ).fetchone()[0]


def add_observation(conn, vid):
    conn.execute(
        "insert into observation (service_date, trip_idx, stop_sequence, delay_secs, stop_rel, "
        "last_seen_secs) values ('2027-01-01', %s, 1, 0, 0, 0)",
        (add_trip(conn, vid),),
    )


def test_prune_rules(conn):
    today = date(2027, 6, 1)
    old_free = add_version(conn, "old_free", date(2027, 1, 1), date(2027, 1, 31))
    old_obs = add_version(conn, "old_obs", date(2027, 2, 1), date(2027, 2, 28))
    old_cancel = add_version(conn, "old_cancel", date(2027, 3, 1), date(2027, 3, 31))
    active = add_version(conn, "active", date(2027, 5, 1), date(2027, 6, 30))  # covers today
    newest_expired = add_version(conn, "newest", date(2027, 4, 1), date(2027, 4, 30))
    assert newest_expired > active  # newest by id, though its range is in the past
    add_observation(conn, old_obs)
    conn.execute(
        "insert into trip_cancellation (service_date, trip_idx, first_seen_at, last_seen_at) "
        "values ('2027-03-02', %s, now(), now())",
        (add_trip(conn, old_cancel),),
    )
    conn.execute(
        "insert into route (version_id, route_id, route_type) values (%s, 'r', 3)", (old_free,)
    )

    assert prune_schedules(conn, today, dry_run=True) == [old_free]
    assert count(conn, "schedule_version") == 5

    assert prune_schedules(conn, today) == [old_free]
    remaining = {r[0] for r in conn.execute("select id from schedule_version")}
    assert remaining == {old_obs, old_cancel, active, newest_expired}
    assert conn.execute(
        "select count(*) from route where version_id=%s", (old_free,)
    ).fetchone() == (0,)  # cascaded

    # the active version is kept even when an even newer one exists
    assert prune_schedules(conn, today) == []


def test_prune_never_deletes_newest_even_if_expired(conn):
    only = add_version(conn, "only", date(2027, 1, 1), date(2027, 1, 31))
    assert prune_schedules(conn, date(2028, 1, 1)) == []
    assert conn.execute("select id from schedule_version").fetchall() == [(only,)]


# --------------------------------------------------------------------------------- download / cli


def test_download_retries_5xx_then_succeeds(tmp_path, monkeypatch):
    import httpx

    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(503)
        return httpx.Response(200, content=b"abc" * 1000)

    transport = httpx.MockTransport(handler)

    def stream(method, url, **kw):
        with httpx.Client(transport=transport) as c:
            buf = c.send(c.build_request(method, url), stream=False)

        return Ctx(buf)

    class Ctx:
        def __init__(self, resp):
            self.resp = resp

        def __enter__(self):
            return self.resp

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(httpx, "stream", stream)
    monkeypatch.setattr("time.sleep", lambda s: None)
    digest, size = download("http://x/feed.zip", tmp_path / "o.zip")
    assert size == 3000 and len(calls) == 3
    import hashlib

    assert digest == hashlib.sha256(b"abc" * 1000).hexdigest()


def test_download_gives_up_after_3(tmp_path, monkeypatch):
    import httpx

    class Ctx:
        def __enter__(self):
            return httpx.Response(500, request=httpx.Request("GET", "http://x"))

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(httpx, "stream", lambda *a, **k: Ctx())
    monkeypatch.setattr("time.sleep", lambda s: None)
    with pytest.raises(RuntimeError, match="after 3 attempts"):
        download("http://x/feed.zip", tmp_path / "o.zip")


def test_cli_registered():
    parser = build_parser()
    ns = parser.parse_args(["import-schedule", "--file", "x.zip", "--force", "--dry-run"])
    assert ns.file == "x.zip" and ns.force and ns.dry_run
    assert parser.parse_args(["prune-schedules", "--dry-run"]).dry_run
    assert ns.func.__module__ == "ctrt.gtfs_static.cli"


def test_zip_io_roundtrip_helper(tmp_path):
    # guards the test helper itself: dropping a file really drops it
    z = make_zip(tmp_path, {"trips.txt": None})
    assert "trips.txt" not in zipfile.ZipFile(z).namelist()
