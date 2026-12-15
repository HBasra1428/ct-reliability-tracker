"""Collector flush against Postgres (needs TEST_DATABASE_URL; see conftest)."""

import glob
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from ctrt import timeutil
from ctrt.collector import loop, report
from ctrt.collector.buffer import Buffer
from ctrt.collector.extract import extract
from ctrt.collector.flush import FetchRecord, flush
from ctrt.collector.loop import Collector
from ctrt.gtfs_static.importer import import_zip
from rtbuild import entity, snapshot, stu
from test_collector import FakeFetcher, load, settings
from test_gtfs_static import make_zip
from test_gtfs_static_s2 import seed_trip

FIX = sorted(glob.glob(str(Path(__file__).parent / "fixtures" / "rt" / "snap_*.pb")))
TZ = "America/Edmonton"
D = date(2026, 12, 14)


def anchor(d=D, tz=TZ):
    return int(timeutil.service_day_anchor(d, tz).timestamp())


def feed(buf, ts, *entities):
    buf.add(extract(snapshot(ts, *entities)), ts)


def do_flush(db, buf, tz=TZ, rows=()):
    st = flush(db, buf, list(rows), tz, {}, 1)
    buf.clear()
    return st


def obs(db, tidx=None):
    return {
        (r[0], r[1]): r[2:]
        for r in db.execute(
            "select service_date, stop_sequence, delay_secs, stop_rel, n_updates, last_seen_secs "
            "from observation order by 1, 2"
        )
    }


@pytest.fixture
def trip(db):
    db.execute("select 1")
    _vid, tidx = seed_trip(db, "T1", seqs=(1, 3, 7), secs=(3600, 88800, 90600))
    db.execute("update schedule_version set start_date='2026-01-01', end_date='2027-12-31'")
    return tidx


def test_exact_delays_after_midnight_skipped_and_rejects(db, trip):
    a = anchor()
    buf = Buffer()
    feed(
        buf,
        a + 3000,
        entity(
            "T1",
            "20261214",
            [
                stu(1, dep=a + 3600 + 125, sched=a + 3600),  # +125 s
                stu(7, skipped=True),
                stu(2, dep=a + 5000),  # not in the trip
            ],
        ),
        entity("NOPE", "20261214", [stu(1, dep=a + 100)]),
        entity("T1", "20261214", [stu(1, dep=a + 1)], rel=1),  # ADDED: not stored
    )
    feed(
        buf, a + 88000, entity("T1", "20261214", [stu(3, dep=a + 88800 - 40)])
    )  # 24:40 stop, 40 s early
    st = do_flush(db, buf)
    o = obs(db)
    assert o[(D, 1)] == (125, 0, 1, 3000 - 0)  # last_seen_secs = header - anchor
    assert o[(D, 3)][0] == -40  # seconds, not +/- 86,400
    assert o[(D, 7)][:2] == (None, 1)
    assert len(o) == 3
    assert st.upserted == 3 and st.unmatched == 2
    assert st.detail["flush_rejects"] == {"unknown_trip": 1, "unknown_stop_sequence": 1}
    assert st.detail["sched_time_mismatch"] == 0  # feed's scheduled_time agrees with ours


def test_older_data_does_not_overwrite_and_n_updates_accumulate(db, trip):
    a = anchor()
    b1 = Buffer()
    feed(b1, a + 5000, entity("T1", "20261214", [stu(1, dep=a + 3600 + 100)]))
    feed(b1, a + 5030, entity("T1", "20261214", [stu(1, dep=a + 3600 + 110)]))
    do_flush(db, b1)
    b2 = Buffer()  # an older snapshot arrives in a later flush (e.g. delayed retry)
    feed(b2, a + 4000, entity("T1", "20261214", [stu(1, dep=a + 3600 + 999)]))
    do_flush(db, b2)
    assert obs(db)[(D, 1)] == (110, 0, 3, 5030)
    b3 = Buffer()
    feed(b3, a + 6000, entity("T1", "20261214", [stu(1, dep=a + 3600 + 20)]))
    do_flush(db, b3)
    assert obs(db)[(D, 1)] == (20, 0, 4, 6000)


def test_modified_trip_stop_mismatch_rejected(db, trip):
    a = anchor()
    buf = Buffer()
    feed(
        buf,
        a + 50000,
        entity(
            "T1",
            "20261214",
            [stu(1, dep=a + 50100, stop_id="a"), stu(3, dep=a + 90000, stop_id="WRONG")],
            modified=True,
        ),
    )
    st = do_flush(db, buf)
    assert list(obs(db)) == [(D, 1)]  # stops are a, b, c at seq 1, 3, 7
    assert st.detail["flush_rejects"] == {"modified_stop_mismatch": 1}


def test_cancellation_row_and_no_observations(db, trip):
    a = anchor()
    for ts in (a + 100, a + 130):
        buf = Buffer()
        feed(buf, ts, entity("T1", "20261214", [stu(1, dep=a + 1)], rel=pb_canceled()))
        feed(buf, ts, entity("GHOST", "20261214", [], rel=pb_canceled()))
        st = do_flush(db, buf)
    assert st.cancellations == 1 and st.detail["unknown_cancel_trips"] == 1
    assert obs(db) == {}
    row = db.execute(
        "select service_date, n_updates, extract(epoch from first_seen_at)::int, "
        "extract(epoch from last_seen_at)::int from trip_cancellation"
    ).fetchall()
    assert row == [(D, 2, a + 100, a + 130)]


def pb_canceled():
    from google.transit import gtfs_realtime_pb2 as pb

    return pb.TripDescriptor.CANCELED


@pytest.mark.parametrize(
    ("tz", "d"),
    [
        ("America/Denver", date(2026, 11, 1)),  # 25 h day
        ("America/Denver", date(2027, 3, 14)),  # 23 h day
        ("America/Edmonton", date(2026, 3, 8)),  # Alberta's rule change
        ("America/Edmonton", date(2026, 12, 14)),
    ],
)
def test_sql_scheduled_time_equals_python_timeutil(db, trip, tz, d):
    """delay = pred - (anchor + secs) in SQL must equal the same sum via ctrt.timeutil."""
    buf = Buffer()
    for secs, seq in ((3600, 1), (88800, 3), (90600, 7)):  # includes times past 24:00
        pred = int(timeutil.scheduled_ts(d, secs, tz).timestamp()) + 77
        feed(buf, pred, entity("T1", d.strftime("%Y%m%d"), [stu(seq, dep=pred)]))
    do_flush(db, buf, tz=tz)
    assert [v[0] for v in obs(db).values()] == [77, 77, 77]
    # and the view's anchor (hardcoded Edmonton) agrees for Edmonton rows
    if tz == "America/Edmonton":
        sched = db.execute(
            "select scheduled_arrival from ctrt_observation_v order by stop_sequence"
        )
        assert [r[0] for r in sched] == [
            timeutil.scheduled_ts(d, s, tz) for s in (3600, 88800, 90600)
        ]


def test_last_seen_secs_negative_for_future_service_date(db, trip):
    """The feed lists trips hours ahead: header precedes the anchor, lead stays an int."""
    d = date(2026, 12, 15)
    a = anchor(d)
    buf = Buffer()
    feed(buf, a - 3600, entity("T1", "20261215", [stu(1, dep=a + 3600 + 5)]))
    do_flush(db, buf)
    assert obs(db)[(d, 1)] == (5, 0, 1, -3600)


def test_fetch_log_and_flush_log_written(db, trip):
    buf = Buffer()
    feed(buf, anchor() + 10, entity("T1", "20261214", [stu(1, dep=anchor() + 3600)]))
    t = datetime(2026, 12, 14, 12, tzinfo=UTC)
    rows = [
        FetchRecord(t, True, t, False, 200, 1000, 5, 7, None, {"rejects": {"no_time": 2}}),
        FetchRecord(t.replace(second=30), False, error="http 503"),
    ]
    do_flush(db, buf, rows=rows)
    assert db.execute("select ok, error, detail from fetch_log order by fetched_at").fetchall() == [
        (True, None, {"rejects": {"no_time": 2}}),
        (False, "http 503", None),
    ]
    assert db.execute("select polls, upserted, ok from flush_log").fetchall() == [(1, 1, True)]


class KeepOpen:
    """Connection proxy: the collector closes its per-flush connection; tests must keep theirs."""

    def __init__(self, conn):
        self._c = conn

    def close(self):
        pass

    def __getattr__(self, name):
        return getattr(self._c, name)


def test_flush_failure_keeps_buffer_then_succeeds(db, trip, monkeypatch, tmp_path):
    a = anchor()
    c = Collector(settings(tmp_path), FakeFetcher())
    feed(c.buf, a + 10, entity("T1", "20261214", [stu(1, dep=a + 3650)]))
    c.fetch_rows.append(FetchRecord(datetime.now(UTC), True))

    def bad():
        raise OSError("connection refused")

    monkeypatch.setattr(loop, "connect", lambda *_: bad())
    assert not c.do_flush()
    assert c.buf.keys == 1 and len(c.fetch_rows) == 1 and c.flush_failures == 1
    monkeypatch.setattr(loop, "connect", lambda *_: KeepOpen(db))
    assert c.do_flush()
    assert c.buf.keys == 0 and obs(db)[(D, 1)][0] == 50
    assert db.execute("select count(*) from fetch_log").fetchone()[0] == 1


def test_real_fixtures_end_to_end_and_report(db, tmp_path, monkeypatch, capsys):
    db.execute("select 1")
    z = make_zip(tmp_path, src=Path(__file__).parent / "fixtures" / "gtfs-mini")
    import_zip(db, z, source_url="test://mini")
    buf = Buffer()
    for p in FIX:
        m = load(p)
        buf.add(extract(m), m.header.timestamp)
    n_keys = buf.keys
    st = do_flush(db, buf)
    r = st.detail["flush_rejects"]
    # 7 trips in the feed are not in the static zip (W0 section 3.6); modified trips whose stop
    # differs from static at that position are rejected, not stored.
    assert 0 < r["unknown_trip"] < 0.02 * n_keys
    assert r["modified_stop_mismatch"] > 0
    assert st.upserted + st.unmatched == n_keys
    assert st.cancellations == 1
    # delays are sane (-2 min .. +hours, never +/- 24 h) and agree with the feed's own
    # scheduled_time for nearly every stored stop (W0: 96.6%)
    assert (
        db.execute("select count(*) from observation where abs(delay_secs) > 7200").fetchone()[0]
        == 0
    )
    assert st.detail["sched_time_mismatch"] < 0.05 * st.upserted
    assert db.execute("select max(n_updates) from observation").fetchone()[0] == 3

    # one exact value: pick a plain-trip stop and recompute it with timeutil from static
    tid, seq, pred = next(
        (t, s, v[0])
        for (d, t), seqs in extract(load(FIX[-1])).stops.items()
        for s, v in seqs.items()
        if v[0] is not None and v[2] is None
    )
    secs = db.execute(
        "select ts.arrival_secs[array_position(ts.stop_sequences, %s)] from trip t "
        "join trip_schedule ts using (trip_idx) where t.trip_id = %s",
        (seq, tid),
    ).fetchone()[0]
    want = pred - int(timeutil.scheduled_ts(D, secs, TZ).timestamp())
    got = db.execute(
        "select delay_secs from ctrt_observation_v where trip_id=%s and stop_sequence=%s",
        (tid, seq),
    ).fetchone()[0]
    assert got == want

    monkeypatch.setattr(report, "connect", lambda *_: KeepOpen(db))
    monkeypatch.setattr(report, "get_settings", lambda: settings(tmp_path))
    assert report.run(D) == 0
    out = capsys.readouterr().out
    assert f"observations      {st.upserted}" in out and "n_updates = 1" in out


def test_absurd_delay_row_is_rejected_not_fatal(db, trip):
    """A time that slips past extract (e.g. a schedule far off) must not abort the flush."""
    a = anchor()
    buf = Buffer()
    feed(buf, a + 100, entity("T1", "20261214", [stu(1, dep=a + 3700), stu(3, dep=a + 88800)]))
    buf.stops[(D, "T1")][3] = (a + 10**10, None, None, a + 100, 1)  # would overflow ::int
    st = do_flush(db, buf)
    assert list(obs(db)) == [(D, 1)]
    assert st.detail["flush_rejects"] == {"bad_time": 1}
