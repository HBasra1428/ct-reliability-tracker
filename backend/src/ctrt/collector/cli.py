"""``ctrt collect`` and ``ctrt report``."""

import argparse
import logging
import signal
import threading
from datetime import date

from ctrt.collector.fetch import Fetcher
from ctrt.collector.loop import Collector
from ctrt.config import get_settings


def _collect(args: argparse.Namespace) -> int:
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    s = get_settings()
    if not s.database_url:
        raise SystemExit("DATABASE_URL is not set")
    stop = threading.Event()
    # A windowless Windows process gets no SIGTERM; STOP_FILE covers that case.
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: stop.set())
    fetcher = Fetcher(s.feed_url, s.user_agent, s.http_timeout_seconds)
    return Collector(s, fetcher, buffer_cap=args.buffer_cap).run_forever(stop)


def _report(args: argparse.Namespace) -> int:
    from ctrt.collector.report import run

    return run(args.date)


def register(subparsers) -> None:
    p = subparsers.add_parser("collect", help="run the realtime collector until stopped")
    p.add_argument("--buffer-cap", type=int, default=400_000, help="max buffered trip-stops")
    p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(func=_collect)
    p = subparsers.add_parser("report", help="print collector data-quality numbers")
    p.add_argument("--date", type=date.fromisoformat, help="service date (default: latest)")
    p.set_defaults(func=_report)
