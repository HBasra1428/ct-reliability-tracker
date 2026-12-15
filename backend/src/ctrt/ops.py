"""``ctrt healthcheck`` (local, for Docker and manual checks) and ``ctrt check-freshness`` (DB)."""

import argparse
import sys
import time
from pathlib import Path

from ctrt.config import get_settings
from ctrt.db import connect

HEARTBEAT_MAX_AGE_S = 180
FLUSH_MAX_AGE_MIN = 60
MIN_OK_SHARE = 0.90


def _healthcheck(args: argparse.Namespace) -> int:
    path = Path(args.file or get_settings().heartbeat_file)
    try:
        age = time.time() - path.stat().st_mtime
    except OSError:
        print(f"UNHEALTHY: heartbeat file {path} is missing")
        return 1
    if age >= HEARTBEAT_MAX_AGE_S:
        print(f"UNHEALTHY: heartbeat {path} is {age:.0f} s old (limit {HEARTBEAT_MAX_AGE_S})")
        return 1
    print(f"ok: heartbeat is {age:.0f} s old")
    return 0


def freshness(conn) -> list[str]:
    """Print the numbers; return the list of problems (empty = fresh)."""
    age_min, flush_ts = conn.execute(
        "select extract(epoch from now() - max(flushed_at)) / 60, max(flushed_at) "
        "from flush_log where ok"
    ).fetchone()
    total, n_ok = conn.execute(
        "select count(*), count(*) filter (where ok) from fetch_log "
        "where fetched_at > now() - interval '24 hours'"
    ).fetchone()
    share = n_ok / total if total else 0.0
    print(
        f"newest ok flush: {flush_ts or 'none'}"
        + (f" ({age_min:.0f} min ago)" if flush_ts else "")
        + f"\nfetch_log last 24 h: {n_ok}/{total} ok ({100 * share:.1f}%)"
    )
    problems = []
    if flush_ts is None:
        problems.append("no ok flush_log row at all")
    elif age_min > FLUSH_MAX_AGE_MIN:
        problems.append(f"newest ok flush is {age_min:.0f} min old (limit {FLUSH_MAX_AGE_MIN})")
    if total == 0:
        problems.append("no fetch_log rows in the last 24 h")
    elif share < MIN_OK_SHARE:
        problems.append(f"only {100 * share:.1f}% of the last 24 h of fetches ok (min 90%)")
    return problems


def _check_freshness(args: argparse.Namespace) -> int:
    with connect("freshness") as conn:
        problems = freshness(conn)
    for p in problems:
        print(f"STALE: {p}", file=sys.stderr)
    return 1 if problems else 0


def register(subparsers) -> None:
    p = subparsers.add_parser("healthcheck", help="exit 1 if the collector heartbeat is stale")
    p.add_argument("--file", help="heartbeat file (default: HEARTBEAT_FILE)")
    p.set_defaults(func=_healthcheck)
    p = subparsers.add_parser("check-freshness", help="fail if the collector has gone quiet")
    p.set_defaults(func=_check_freshness)
