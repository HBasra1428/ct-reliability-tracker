"""Collector tests that need no database: extract, buffer, validate, fetch, loop lifecycle."""

import glob
import logging
import threading
import time
from datetime import date
from pathlib import Path

import httpx
import pytest
from google.transit import gtfs_realtime_pb2 as pb

from ctrt.collector.buffer import Buffer
from ctrt.collector.extract import extract
from ctrt.collector.fetch import Fetcher
from ctrt.collector.loop import Collector
from ctrt.collector.validate import check_header
from ctrt.config import Settings
from rtbuild import entity, snapshot, stu

FIX = sorted(glob.glob(str(Path(__file__).parent / "fixtures" / "rt" / "snap_*.pb")))
D = date(2026, 12, 14)


def load(path):
    m = pb.FeedMessage()
    m.ParseFromString(Path(path).read_bytes())
    return m


# ------------------------------------------------------------------------------- real fixtures
def test_fixture_extract_counts():
    msg = load(FIX[0])
    ex = extract(msg)
    # hand-checked with the W0 findings: 941 trip entities, 30,228 stop updates on SCHEDULED
    # trips, 25,365 distinct trip-stops after merging duplicate entities, 1 CANCELED trip,
    # 2 ADDED + 2 DUPLICATED entities skipped.
    assert (ex.entity_count, ex.stu_count) == (941, 30228)
    assert sum(len(v) for v in ex.stops.values()) == 25365
    assert len(ex.cancels) == 1
    assert dict(ex.rejects) == {"trip_added": 2, "trip_duplicated": 2}
    assert not (ex.cancels & ex.stops.keys())
    # every stop of every trip resolved a date and trip id (modified_trip identities included)
    assert all(k[0] == D for k in ex.stops)
    assert ex.before_header == 2958  # passed stops that still linger in the feed


def test_fixture_replay_merges_snapshots():
    buf = Buffer()
    for p in FIX:
        m = load(p)
        buf.add(extract(m), m.header.timestamp)
    assert buf.keys == 25369 == sum(len(v) for v in buf.stops.values())
    assert buf.raw_updates == 30228 + 29930 + 29930
    last = load(FIX[-1]).header.timestamp
    ns = [v[4] for seqs in buf.stops.values() for v in seqs.values()]
    assert max(ns) == 3 and min(ns) >= 1
    # the last snapshot's values win; `seen` is the header timestamp, never wall clock
    assert max(v[3] for seqs in buf.stops.values() for v in seqs.values()) == last
    assert len(buf.cancels) == 1
    (c,) = buf.cancels.values()
    assert c[2] == 3 and c[0] < c[1] == last


# ------------------------------------------------------------------------------- extract rules
def test_departure_preferred_arrival_fallback_skipped_and_no_time():
    m = snapshot(
        1000,
        entity(
            "T",
            "20261214",
            [
                stu(1, dep=1100, arr=1090, sched=1000),
                stu(2, arr=1200),  # last stop: arrival only
                stu(3, skipped=True),
                stu(4),  # neither
            ],
        ),
    )
    ex = extract(m)
    assert ex.stops[(D, "T")] == {
        1: (1100, 1000, None),
        2: (1200, None, None),
        3: (None, None, None),
    }
    assert ex.rejects["no_time"] == 1


def test_modified_trip_identity_and_plain_wins_within_snapshot():
    m = snapshot(
        1000,
        entity("T", "20261214", [stu(1, dep=1500, stop_id="a")], modified=True),
        entity("T", "20261214", [stu(1, dep=1100, stop_id="a"), stu(2, dep=1200)]),
        entity(
            "T",
            "20261214",
            [stu(1, dep=1700, stop_id="a"), stu(3, dep=1300, stop_id="z")],
            modified=True,
        ),
    )
    s = extract(m).stops[(D, "T")]
    assert s[1] == (1100, None, None)  # plain beats modified, whichever came first/last
    assert s[3] == (1300, None, "z")  # modified-only stop keeps its stop_id for the flush check


def test_bad_identity_rejects_and_cancel():
    m = snapshot(
        1000,
        entity("", "20261214", [stu(1, dep=1100)]),
        entity("T", "2026-12-14", [stu(1, dep=1100)]),
        entity("C", "20261214", [stu(1, dep=1100)], rel=pb.TripDescriptor.CANCELED),
    )
    ex = extract(m)
    assert dict(ex.rejects) == {"no_trip_id": 1, "bad_start_date": 1}
    assert ex.cancels == {(D, "C")} and ex.stops == {}


# ------------------------------------------------------------------------------------ buffer
def test_buffer_last_snapshot_wins_and_counts():
    b = Buffer()
    for ts, t in ((1000, 1100), (1030, 1150), (1060, 1120)):
        b.add(extract(snapshot(ts, entity("T", "20261214", [stu(1, dep=t)]))), ts)
    assert b.keys == 1
    assert b.stops[(D, "T")][1] == (1120, None, None, 1060, 3)


def test_buffer_cap_trim_drops_oldest():
    b = Buffer(cap=10)
    for i in range(12):
        b.add(
            extract(snapshot(1000 + i, entity(f"T{i}", "20261214", [stu(1, dep=2000)]))), 1000 + i
        )
    assert b.full
    b.trim()
    assert b.keys == 9 and (D, "T0") not in b.stops and (D, "T11") in b.stops and b.dropped == 3


# ------------------------------------------------------------------------------------ validate
def test_check_header():
    ok = snapshot(1000)
    assert check_header(ok, 1010, 0) == ("ok", 1000)
    assert check_header(ok, 1010, 1000)[0] == "duplicate"
    assert check_header(ok, 1010, 2000)[0] == "duplicate"  # out of order
    assert check_header(ok, 2000, 0)[0] == "stale"
    assert check_header(ok, 900, 0)[0] == "invalid:future_timestamp"
    assert check_header(snapshot(None), 1, 0)[0] == "invalid:no_timestamp"
    assert check_header(snapshot(1000, version=""), 1010, 0)[0] == "invalid:no_version"


# -------------------------------------------------------------------------------------- fetch
def make_fetcher(handler):
    return Fetcher("http://feed/x.pb", "ua", 5, transport=httpx.MockTransport(handler))


def test_fetch_outcomes_are_values():
    body = snapshot(1000, entity("T", "20261214", [stu(1, dep=1100)])).SerializeToString()
    seen = []

    def handler(req):
        seen.append(dict(req.headers))
        n = len(seen)
        if n == 1:
            return httpx.Response(200, content=body, headers={"etag": '"a"', "last-modified": "x"})
        if n == 2:
            return httpx.Response(304)
        if n == 3:
            return httpx.Response(200, content=body[: len(body) // 2])
        if n == 4:
            return httpx.Response(502, content=b"<html>bad gateway</html>")
        if n == 5:
            return httpx.Response(200, content=b"")
        raise httpx.ConnectTimeout("slow")

    f = make_fetcher(handler)
    r = f.fetch()
    assert r.ok and r.message.header.timestamp == 1000 and "if-none-match" not in seen[0]
    r = f.fetch()
    assert r.ok and r.not_modified and seen[1]["if-none-match"] == '"a"'
    assert seen[1]["if-modified-since"] == "x" and "gzip" in seen[1]["accept-encoding"]
    r = f.fetch()
    assert not r.ok and "decode" in r.error
    r = f.fetch()
    assert not r.ok and r.http_status == 502
    assert not f.fetch().ok
    r = f.fetch()
    assert not r.ok and "ConnectTimeout" in r.error


# ------------------------------------------------------------------------------- loop lifecycle
class FakeFetcher:
    def __init__(self, msgs=(), fail=False):
        self.msgs, self.fail, self.closed = list(msgs), fail, False

    def fetch(self):
        from ctrt.collector.fetch import FetchResult

        if self.fail or not self.msgs:
            return FetchResult(False, 503, error="http 503")
        return FetchResult(True, 200, 1234, message=self.msgs.pop(0))

    def close(self):
        self.closed = True


def settings(tmp_path, **kw):
    kw = {
        "poll_seconds": 1,
        "flush_seconds": 3600,
        "heartbeat_file": tmp_path / "hb",
        "stop_file": tmp_path / "stop",
        **kw,
    }
    return Settings(_env_file=None, **kw)


class Recorder:
    def __init__(self, fail=0):
        self.calls, self.fail = [], fail

    def __call__(self, buf, fetch_rows, metrics, polls):
        if self.fail:
            self.fail -= 1
            raise RuntimeError("db down")
        from ctrt.collector.flush import FlushStats

        self.calls.append((buf.keys, len(fetch_rows), dict(metrics)))
        return FlushStats(raw_updates=buf.raw_updates, keys=buf.keys)


def test_poll_records_duplicates_and_survives_garbage(tmp_path):
    m1 = snapshot(1000, entity("T", "20261214", [stu(1, dep=1100)]))
    m2 = snapshot(1000, entity("T", "20261214", [stu(1, dep=1200)]))  # same header ts
    m3 = snapshot(1030, entity("T", "20261214", [stu(1, dep=1300)]))
    c = Collector(settings(tmp_path), FakeFetcher([m1, m2, m3]), Recorder(), clock=lambda: 1040)
    for _ in range(4):
        c.poll_once()
    assert [(r.ok, r.duplicate) for r in c.fetch_rows] == [
        (True, False),
        (True, True),
        (True, False),
        (False, False),
    ]
    assert c.buf.stops[(D, "T")][1][0] == 1300 and c.buf.stops[(D, "T")][1][4] == 2
    assert c.last_header_ts == 1030


def test_flush_failure_keeps_buffer_then_retries(tmp_path):
    rec = Recorder(fail=1)
    c = Collector(
        settings(tmp_path),
        FakeFetcher([snapshot(1000, entity("T", "20261214", [stu(1, dep=1100)]))]),
        rec,
        clock=lambda: 1001,
    )
    c.poll_once()
    assert not c.do_flush() and c.buf.keys == 1 and len(c.fetch_rows) == 1
    assert c.flush_failures == 1 and c._next_flush_try > time.monotonic()
    assert c.do_flush() and c.buf.keys == 0 and c.fetch_rows == []
    assert rec.calls[0][2]["previous_flush_error"].startswith("RuntimeError")


def run_in_thread(c, stop):
    out = {}
    t = threading.Thread(target=lambda: out.update(rc=c.run_forever(stop)))
    t.start()
    return t, out


def test_heartbeat_touched_when_every_fetch_fails(tmp_path):
    s = settings(tmp_path)
    c = Collector(s, FakeFetcher(fail=True), Recorder())
    stop = threading.Event()
    t, out = run_in_thread(c, stop)
    deadline = time.time() + 5
    while not s.heartbeat_file.exists() and time.time() < deadline:
        time.sleep(0.05)
    assert s.heartbeat_file.exists()
    stop.set()
    t.join(5)
    assert out["rc"] == 0


@pytest.mark.parametrize("how", ["event", "file"])
def test_stop_triggers_final_flush_and_exit_0(tmp_path, how):
    s = settings(tmp_path, poll_seconds=30)
    rec = Recorder()
    msg = snapshot(1000, entity("T", "20261214", [stu(1, dep=1100)]))
    c = Collector(s, FakeFetcher([msg]), rec, clock=lambda: 1001)
    stop = threading.Event()
    t, out = run_in_thread(c, stop)
    while not rec.calls and not c.buf.keys:
        time.sleep(0.02)
    t0 = time.time()
    if how == "event":
        stop.set()
    else:
        s.stop_file.write_text("")
    t.join(5)
    assert not t.is_alive() and time.time() - t0 < 4
    assert out["rc"] == 0 and rec.calls[-1][0] == 1  # the buffered key was flushed
    assert not s.stop_file.exists() and c.fetcher.closed


def test_stale_stop_file_is_removed_at_start(tmp_path):
    s = settings(tmp_path)
    s.stop_file.write_text("")
    c = Collector(s, FakeFetcher(fail=True), Recorder())
    stop = threading.Event()
    t, _out = run_in_thread(c, stop)
    time.sleep(0.5)
    assert t.is_alive()  # did not stop itself
    stop.set()
    t.join(5)


def test_watchdog_exits_3_on_hang(tmp_path, caplog):
    s = settings(tmp_path, watchdog_secs=1)
    rec = Recorder()
    exits = []
    release = threading.Event()

    class Hung(FakeFetcher):
        def fetch(self):
            release.wait(10)
            return super().fetch()

    c = Collector(s, Hung(fail=True), rec, exit_fn=exits.append, watchdog_interval=0.2)
    stop = threading.Event()
    with caplog.at_level(logging.CRITICAL):
        t, _ = run_in_thread(c, stop)
        deadline = time.time() + 8
        while not exits and time.time() < deadline:
            time.sleep(0.05)
    assert exits == [3]
    assert any("exiting with code 3" in r.message for r in caplog.records)
    stop.set()
    release.set()
    t.join(5)


def test_healthcheck_pings(tmp_path):
    urls = []
    transport = httpx.MockTransport(lambda r: urls.append(str(r.url)) or httpx.Response(200))
    rec = Recorder(fail=1)
    c = Collector(
        settings(tmp_path, healthcheck_url="http://hc/abc"),
        FakeFetcher(),
        rec,
        ping_transport=transport,
    )
    c.fetch_rows.append(object())  # something to flush
    assert not c.do_flush()
    assert c.do_flush()
    assert urls == ["http://hc/abc/fail", "http://hc/abc"]
    urls.clear()
    c2 = Collector(settings(tmp_path), FakeFetcher(), Recorder(), ping_transport=transport)
    c2.fetch_rows.append(object())
    assert c2.do_flush() and urls == []  # no URL configured: no ping


def test_ping_failure_is_ignored(tmp_path):
    def boom(r):
        raise httpx.ConnectError("down")

    c = Collector(
        settings(tmp_path, healthcheck_url="http://hc/x"),
        FakeFetcher(),
        Recorder(),
        ping_transport=httpx.MockTransport(boom),
    )
    c.fetch_rows.append(object())
    assert c.do_flush()


def test_garbage_times_and_nul_bytes_rejected():
    m = snapshot(
        1000000,
        entity(
            "T",
            "20261214",
            [
                stu(1, dep=1000000 + 13 * 3600),  # > 12 h from the header
                stu(2, dep=1000000 - 13 * 3600),
                stu(3, dep=1000000 + 3600),  # fine
                stu(4, dep=1000100, stop_id="a\x00b"),
            ],
        ),
        entity("T\x00X", "20261214", [stu(1, dep=1000100)]),
    )
    ex = extract(m)
    assert dict(ex.rejects) == {"bad_time": 2, "bad_id": 2}
    assert list(ex.stops[(D, "T")]) == [3]


def test_final_flush_retries_then_gives_up(tmp_path, caplog):
    rec = Recorder(fail=2)
    msg = snapshot(1000, entity("T", "20261214", [stu(1, dep=1100)]))
    c = Collector(settings(tmp_path), FakeFetcher([msg]), rec, clock=lambda: 1001)
    c.final_retry_delay = 0.01
    c.poll_once()
    stop = threading.Event()
    stop.set()
    assert c.run_forever(stop) == 0 and rec.calls[-1][0] == 1  # 3rd attempt succeeded

    rec = Recorder(fail=9)
    c = Collector(settings(tmp_path), FakeFetcher([msg]), rec, clock=lambda: 1001)
    c.final_retry_delay = 0.01
    c.poll_once()
    with caplog.at_level(logging.ERROR):
        assert c.run_forever(stop) == 1
    assert any("1 buffered trip-stops lost" in r.message for r in caplog.records)
