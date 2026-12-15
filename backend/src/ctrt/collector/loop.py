"""Poll loop, flush scheduling, liveness (heartbeat, healthcheck ping, watchdog) and shutdown."""

import contextlib
import faulthandler
import logging
import os
import threading
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import httpx

from ctrt.collector.buffer import Buffer
from ctrt.collector.extract import extract
from ctrt.collector.flush import FetchRecord, flush
from ctrt.collector.validate import check_header
from ctrt.db import connect
from ctrt.gtfs_static.cli import peak_rss_mb

log = logging.getLogger("ctrt.collector")

FETCH_LOG_CAP = 20_000  # unflushed fetch_log rows kept in memory (a day at 30 s is 2,880)
WARN_REJECT_SHARE = 0.05


class Collector:
    def __init__(
        self,
        settings,
        fetcher,
        flush_fn=None,
        *,
        buffer_cap: int = 400_000,
        exit_fn=os._exit,
        ping_transport=None,
        watchdog_interval: float = 30.0,
        clock=time.time,
    ):
        self.s = settings
        self.fetcher = fetcher
        self.flush_fn = flush_fn or self._flush_to_db
        self.exit_fn = exit_fn
        self.ping_transport = ping_transport
        self.watchdog_interval = watchdog_interval
        self.clock = clock
        self.buf = Buffer(cap=buffer_cap)
        self.fetch_rows: list[FetchRecord] = []
        self.metrics: Counter = Counter()
        self.polls = 0
        self.last_header_ts = 0
        self.last_ok_fetch: float | None = None
        self.last_flush_ok: float | None = None
        self.flush_failures = 0
        self.last_flush_error: str | None = None
        self._next_flush_try = 0.0
        self._beat = time.monotonic()
        self._flush_lock = threading.Lock()
        self._done = threading.Event()
        self.final_retry_delay = 2.0

    # ---- one poll -------------------------------------------------------------------------
    def poll_once(self) -> None:
        """Fetch, validate, extract, buffer. Never raises."""
        now = self.clock()
        rec = FetchRecord(datetime.fromtimestamp(now, UTC), ok=False)
        self.polls += 1
        try:
            res = self.fetcher.fetch()
            rec.http_status, rec.bytes, rec.ok, rec.error = (
                res.http_status,
                res.wire_bytes,
                res.ok,
                res.error,
            )
            self.metrics["wire_bytes"] += res.wire_bytes
            if res.not_modified:
                rec.duplicate = True
                self.metrics["not_modified"] += 1
            elif res.ok:
                self._ingest(res.message, now, rec)
        except Exception as exc:  # the loop must survive anything
            log.exception("poll failed")
            rec.ok, rec.error = False, f"{type(exc).__name__}: {exc}"[:200]
        if not rec.ok:
            self.metrics["failed_polls"] += 1
        else:
            self.last_ok_fetch = now
        self.fetch_rows.append(rec)
        if len(self.fetch_rows) > FETCH_LOG_CAP:
            n = len(self.fetch_rows) - FETCH_LOG_CAP
            log.warning("fetch_log buffer full: dropping %d oldest rows", n)
            del self.fetch_rows[:n]
        log.debug(
            "poll ok=%s status=%s dup=%s err=%s", rec.ok, rec.http_status, rec.duplicate, rec.error
        )

    def _ingest(self, msg, now: float, rec: FetchRecord) -> None:
        verdict, ts = check_header(msg, now, self.last_header_ts)
        if ts:
            rec.feed_timestamp = datetime.fromtimestamp(ts, UTC)
        if verdict.startswith("invalid"):
            rec.ok, rec.error = False, verdict
            return
        if verdict == "duplicate":
            rec.duplicate = True
            self.metrics["duplicates"] += 1
            return
        if verdict == "stale":
            log.warning("stale snapshot: %d s old", now - ts)
            self.metrics["stale"] += 1
        ex = extract(msg)
        self.last_header_ts = ts
        self.buf.add(ex, ts)
        rec.entity_count, rec.stu_count = ex.entity_count, ex.stu_count
        rec.detail = {"rejects": dict(ex.rejects), "before_header": ex.before_header}
        self.metrics.update({f"reject_{k}": v for k, v in ex.rejects.items()})
        self.metrics["before_header"] += ex.before_header
        self.metrics["stu_updates"] += ex.stu_count
        for reason, n in ex.rejects.items():
            denom = ex.stu_count or ex.entity_count
            if denom and n / denom > WARN_REJECT_SHARE:
                log.warning("reject reason %s is %.1f%% of this snapshot", reason, 100 * n / denom)

    # ---- flush ----------------------------------------------------------------------------
    def _flush_to_db(self, buf, fetch_rows, metrics, polls):
        conn = connect("collector")  # opened per flush so Neon can scale to zero in between
        try:
            return flush(conn, buf, fetch_rows, self.s.agency_tz, metrics, polls)
        finally:
            conn.close()

    def do_flush(self, force: bool = False) -> bool:
        """Flush now. On failure keep everything and back off. Returns success."""
        with self._flush_lock:
            if not (force or self.buf.keys or self.fetch_rows):
                self.last_flush_ok = self.clock()
                return True
            try:
                args = (self.buf, self.fetch_rows, self._metrics_dict(), len(self.fetch_rows))
                st = self.flush_fn(*args)
            except Exception as exc:
                self.flush_failures += 1
                self.last_flush_error = f"{type(exc).__name__}: {exc}"[:300]
                delay = min(300, 15 * 2 ** min(self.flush_failures, 6))
                self._next_flush_try = time.monotonic() + delay
                log.error(
                    "flush failed (%d in a row, retry in %ds): %s",
                    self.flush_failures,
                    delay,
                    self.last_flush_error,
                    exc_info=True,
                )
                if self.buf.full:
                    n = self.buf.trim()
                    log.error("buffer cap hit while flush is failing: dropped %d oldest keys", n)
                    self.metrics["dropped_by_cap"] += n
                self._ping("/fail")
                return False
            dedup = st.raw_updates / st.keys if st.keys else 0
            log.info(
                "flush ok raw=%d keys=%d upserted=%d unmatched=%d dedup=%.1fx dur=%dms | %s",
                st.raw_updates,
                st.keys,
                st.upserted,
                st.unmatched,
                dedup,
                st.duration_ms,
                self.status(),
            )
            self.buf.clear()
            self.buf.dropped = 0
            self.fetch_rows = []
            self.metrics = Counter()
            self.flush_failures, self.last_flush_error = 0, None
            self.last_flush_ok = self.clock()
            self._ping("")
            return True

    def _metrics_dict(self) -> dict:
        d = dict(self.metrics)
        if self.last_flush_error:
            d["previous_flush_error"] = self.last_flush_error
        return d

    def _ping(self, suffix: str) -> None:
        url = self.s.healthcheck_url
        if not url:
            return
        try:
            with httpx.Client(timeout=5, transport=self.ping_transport) as c:
                c.get(url.rstrip("/") + suffix)
        except Exception:
            log.warning("healthcheck ping failed (ignored)")

    def status(self) -> str:
        def ago(t):
            return "never" if t is None else f"{int(self.clock() - t)}s ago"

        return (
            f"last_ok_fetch={ago(self.last_ok_fetch)} feed_ts={self.last_header_ts} "
            f"last_flush_ok={ago(self.last_flush_ok)} buffered={self.buf.keys} "
            f"peak_rss={peak_rss_mb() or 0:.0f}MB"
        )

    # ---- loop -----------------------------------------------------------------------------
    def _touch_heartbeat(self) -> None:
        self._beat = time.monotonic()
        try:
            Path(self.s.heartbeat_file).write_text(str(int(self.clock())))
        except OSError:
            log.warning("cannot write heartbeat file", exc_info=True)

    def _stopping(self, stop: threading.Event) -> bool:
        if not stop.is_set() and Path(self.s.stop_file).exists():
            log.info("stop file found")
            stop.set()
        return stop.is_set()

    def _wait_until(self, deadline: float, stop: threading.Event) -> None:
        while not self._stopping(stop):
            left = deadline - time.monotonic()
            if left <= 0:
                return
            stop.wait(min(1.0, left))

    def run_forever(self, stop: threading.Event) -> int:
        sf = Path(self.s.stop_file)
        if sf.exists():  # stale from an earlier shutdown: would stop us immediately
            log.warning("removing stale stop file %s", sf)
            sf.unlink(missing_ok=True)
        threading.Thread(target=self._watchdog, daemon=True, name="watchdog").start()
        next_tick = time.monotonic()
        next_flush = next_tick + self.s.flush_seconds
        while not self._stopping(stop):
            try:
                self.poll_once()
                self._touch_heartbeat()
                now = time.monotonic()
                due = now >= next_flush or self.buf.full
                if due and now >= self._next_flush_try:
                    if self.do_flush():
                        next_flush = time.monotonic() + self.s.flush_seconds
                    self._touch_heartbeat()
            except Exception:
                log.exception("loop iteration failed")
            next_tick += self.s.poll_seconds
            if next_tick < time.monotonic():  # fell behind (long flush): don't burst
                next_tick = time.monotonic() + self.s.poll_seconds
            self._wait_until(next_tick, stop)
        self._touch_heartbeat()  # the watchdog stays armed through the final flush
        ok = False
        for attempt in range(3):
            if attempt:
                time.sleep(self.final_retry_delay * 2 ** (attempt - 1))
            ok = self.do_flush(force=True)
            if ok:
                break
        self._done.set()
        sf.unlink(missing_ok=True)
        self.fetcher.close()
        if ok:
            log.info("stopped, final flush ok")
        else:
            log.error("final flush FAILED 3 times: %d buffered trip-stops lost", self.buf.keys)
        return 0 if ok else 1

    def _watchdog(self) -> None:
        while not self._done.wait(self.watchdog_interval):
            age = time.monotonic() - self._beat
            if age <= self.s.watchdog_secs:
                continue
            log.critical(
                "loop heartbeat is %.0f s old (limit %d): exiting with code 3",
                age,
                self.s.watchdog_secs,
            )
            with contextlib.suppress(Exception):  # no usable stderr fd under a test runner
                faulthandler.dump_traceback(all_threads=True)
            t = threading.Thread(target=self.do_flush, kwargs={"force": True}, daemon=True)
            t.start()
            t.join(60)
            self.exit_fn(3)
            return
