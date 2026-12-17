"""``ctrt rollup`` and ``ctrt prune``."""

import argparse
import logging
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from ctrt.config import get_settings
from ctrt.db import connect, transaction
from ctrt.gtfs_static.prune import prune_schedules

log = logging.getLogger("ctrt.rollup")
SQL_DIR = Path(__file__).parent / "sql"
PROFILE_DAYS = 28
LOG_RETENTION_DAYS = 400
SIZED_TABLES = ("observation", "trip_cancellation", "fetch_log", "flush_log")


def _yesterday() -> date:
    return datetime.now(ZoneInfo(get_settings().agency_tz)).date() - timedelta(days=1)


def rollup_dates(conn, dates: list[date], *, profile_end: date | None = None) -> None:
    """Re-roll each date in its own transaction (delete, then insert), then the profile."""
    s = get_settings()
    p = {
        "tz": s.agency_tz,
        "lead": s.max_pred_lead_secs,
        "lo": s.on_time_min_secs,
        "hi": s.on_time_max_secs,
        "expected": 86400 // s.poll_seconds,
    }
    sql = {
        f: (SQL_DIR / f"{f}.sql").read_text()
        for f in ("route_daily", "daily_coverage", "stop_profile")
    }
    for d in dates:
        with transaction(conn) as cur:
            cur.execute("delete from route_daily_rollup where service_date = %s", (d,))
            cur.execute("delete from daily_coverage where service_date = %s", (d,))
            cur.execute(sql["daily_coverage"], {**p, "d": d})
            # No ok poll all day (collector not running yet): every trip would read as missing.
            n = 0
            if cur.execute(
                "select ok_polls from daily_coverage where service_date = %s", (d,)
            ).fetchone()[0]:
                cur.execute(sql["route_daily"], {**p, "d": d})
                n = cur.rowcount
            elif not cur.execute(  # any fetch before this service day ended (04:00 local next day)?
                "select 1 from fetch_log where fetched_at < (%(d)s::date + time '12:00')"
                " at time zone %(tz)s + interval '16 hours' limit 1",
                {**p, "d": d},
            ).fetchone():
                # Before the first fetch ever: not an outage, so no 0% coverage day either.
                # shortcut: fetch_log is pruned with retention, so re-rolling a long-past full-day
                # outage would drop its 0% row too; keep a first-fetch date if backfills matter.
                cur.execute("delete from daily_coverage where service_date = %s", (d,))
        log.info("rollup %s: %d route/band rows", d, n)
    if profile_end:
        end = profile_end
        with transaction(conn) as cur:
            cur.execute("delete from stop_hour_profile")
            cur.execute(
                sql["stop_profile"],
                {**p, "start": end - timedelta(days=PROFILE_DAYS - 1), "end": end},
            )
            log.info(
                "stop_hour_profile: %d rows (%s window ending %s)", cur.rowcount, PROFILE_DAYS, end
            )


def _rollup(args: argparse.Namespace) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.date:
        first = last = args.date
    elif args.from_ or args.to:
        if not (args.from_ and args.to):
            raise SystemExit("--from and --to go together")
        first, last = args.from_, args.to
    else:
        last = _yesterday()
        first = last - timedelta(days=2)  # late flushes and after-midnight trips settle late
    if first > last:
        raise SystemExit("--from is after --to")
    dates = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    with connect("rollup") as conn:
        if args.dry_run:
            conn.execute("select 1")  # opens an outer transaction, so each date is a savepoint
        # Always the latest window, so a backfill never replaces the profile with an old one.
        rollup_dates(conn, dates, profile_end=max(last, _yesterday()))
        if args.dry_run:
            conn.rollback()
    return 0


def _sizes(conn) -> int:
    return sum(
        conn.execute("select pg_total_relation_size(%s::regclass)", (t,)).fetchone()[0]
        for t in SIZED_TABLES
    )


def prune(conn, today: date, *, dry_run: bool = False) -> list[date]:
    """Delete raw rows older than RETENTION_DAYS, only for dates that already have rollup rows."""
    cutoff = today - timedelta(days=get_settings().retention_days)
    old = [
        r[0]
        for r in conn.execute(
            "select service_date from (select service_date from observation "
            "union select service_date from trip_cancellation) x "
            "where service_date < %s order by 1",
            (cutoff,),
        ).fetchall()
    ]
    rolled = {r[0] for r in conn.execute("select distinct service_date from route_daily_rollup")}
    done = []
    for d in old:
        if d not in rolled:
            log.warning("prune: skipping %s, it has no rollup rows", d)
            continue
        with transaction(conn) as cur:
            cur.execute("delete from observation where service_date = %s", (d,))
            n = cur.rowcount
            cur.execute("delete from trip_cancellation where service_date = %s", (d,))
        log.info(
            "prune: %s %d observation rows for %s", "would delete" if dry_run else "deleted", n, d
        )
        done.append(d)
    return done


def _prune(args: argparse.Namespace) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    today = _yesterday() + timedelta(days=1)
    with connect("prune") as conn:
        before = _sizes(conn)
        # Dry run: stay in one outer transaction and roll it back. Real run: commit now so each
        # date below is its own transaction.
        conn.execute("select 1") if args.dry_run else conn.commit()
        prune(conn, today, dry_run=args.dry_run)
        if not args.dry_run:
            with transaction(conn) as cur:
                for t, col in (("fetch_log", "fetched_at"), ("flush_log", "flushed_at")):
                    cur.execute(
                        f"delete from {t} where {col} < now() - make_interval(days => %s)",
                        (LOG_RETENTION_DAYS,),
                    )
        prune_schedules(conn, today, dry_run=args.dry_run)
        conn.rollback() if args.dry_run else conn.commit()
        after = _sizes(conn)
    # DELETE only frees space for reuse by later inserts; the files shrink only after VACUUM FULL.
    print(f"table bytes before {before}, after {after}, reclaimed {before - after}")
    return 0


def register(subparsers) -> None:
    p = subparsers.add_parser("rollup", help="compute the daily rollups (default: last 3 dates)")
    p.add_argument("--date", type=date.fromisoformat)
    p.add_argument("--from", dest="from_", type=date.fromisoformat)
    p.add_argument("--to", type=date.fromisoformat)
    p.add_argument("--dry-run", action="store_true", help="run, report, then roll back")
    p.set_defaults(func=_rollup)
    p = subparsers.add_parser("prune", help="apply the raw-data retention policy")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=_prune)
