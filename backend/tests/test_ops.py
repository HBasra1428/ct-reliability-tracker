"""ctrt healthcheck and check-freshness."""

import os
import time

import pytest

from ctrt import cli, ops


def test_healthcheck_fresh_stale_missing(tmp_path, capsys):
    hb = tmp_path / "hb"
    assert cli.main(["healthcheck", "--file", str(hb)]) == 1
    assert "missing" in capsys.readouterr().out
    hb.write_text("x")
    assert cli.main(["healthcheck", "--file", str(hb)]) == 0
    old = time.time() - ops.HEARTBEAT_MAX_AGE_S - 5
    os.utime(hb, (old, old))
    assert cli.main(["healthcheck", "--file", str(hb)]) == 1
    assert "old" in capsys.readouterr().out


def test_healthcheck_default_is_heartbeat_file_setting(tmp_path, monkeypatch):
    hb = tmp_path / "hb"
    hb.write_text("x")
    monkeypatch.setenv("HEARTBEAT_FILE", str(hb))
    assert cli.main(["healthcheck"]) == 0


def seed(db, flush_ago_min, n_ok, n_bad, ok_flush=True):
    db.execute(
        "insert into flush_log (flushed_at, polls, raw_updates, buffered_keys, upserted, "
        "unmatched, cancellations, duration_ms, ok) "
        "values (now() - make_interval(mins => %s), 15, 0, 0, 0, 0, 0, 100, %s)",
        (flush_ago_min, ok_flush),
    )
    db.execute(
        "insert into fetch_log (fetched_at, ok) select now() - make_interval(mins => i), i < %s "
        "from generate_series(1, %s) i",
        (n_ok + 1, n_ok + n_bad),
    )


@pytest.fixture
def run(db, monkeypatch, capsys):
    """Run check-freshness against the test DB (the open, rolled-back transaction)."""
    monkeypatch.setattr(ops, "connect", lambda *_: _Keep(db))

    def go():
        code = cli.main(["check-freshness"])
        cap = capsys.readouterr()
        return code, cap.out, cap.err

    return go


class _Keep:
    """Context manager that hands out the shared connection without closing it."""

    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self.conn

    def __exit__(self, *exc):
        return False


def test_fresh_passes_and_prints_numbers(db, run):
    seed(db, flush_ago_min=5, n_ok=95, n_bad=5)
    code, out, err = run()
    assert code == 0 and err == ""
    assert "95/100 ok" in out and "5 min ago" in out


def test_stale_flush_fails(db, run):
    seed(db, flush_ago_min=90, n_ok=100, n_bad=0)
    code, _, err = run()
    assert code == 1 and "90 min old" in err


def test_failed_flush_rows_do_not_count_as_fresh(db, run):
    seed(db, flush_ago_min=5, n_ok=100, n_bad=0, ok_flush=False)
    code, _, err = run()
    assert code == 1 and "no ok flush_log row" in err


def test_low_ok_share_fails(db, run):
    seed(db, flush_ago_min=5, n_ok=80, n_bad=20)
    code, _, err = run()
    assert code == 1 and "80.0%" in err


def test_empty_tables_fail(db, run):
    code, _, err = run()
    assert code == 1 and "no ok flush_log" in err and "no fetch_log rows" in err
