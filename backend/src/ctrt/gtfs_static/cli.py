"""``ctrt import-schedule`` and ``ctrt prune-schedules``."""

import argparse
import logging
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ctrt.config import get_settings
from ctrt.db import connect
from ctrt.gtfs_static.importer import (
    ValidationError,
    download,
    import_zip,
    sha256_file,
)
from ctrt.gtfs_static.prune import prune_schedules

log = logging.getLogger("ctrt.gtfs_static")


def peak_rss_mb() -> float | None:
    """Peak resident memory of this process in MB (None if unavailable)."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            c = Counters()
            c.cb = ctypes.sizeof(c)
            k32 = ctypes.WinDLL("kernel32")
            psapi = ctypes.WinDLL("psapi")
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            ok = psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb)
            return c.PeakWorkingSetSize / 1e6 if ok else None
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return peak / (1e6 if sys.platform == "darwin" else 1e3)
    except Exception:  # best effort, never fail an import over a metric
        return None


def _today() -> date:
    return datetime.now(ZoneInfo(get_settings().agency_tz)).date()


def _import(args: argparse.Namespace) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = get_settings()
    conn = None
    try:
        if not args.dry_run or settings.database_url:
            conn = connect("import-schedule")
        with tempfile.TemporaryDirectory(prefix="ctrt-gtfs-") as tmp:
            if args.file:
                path = Path(args.file)
                if not path.is_file():
                    log.error("file not found: %s", path)
                    return 2
                source = f"file:{path.name}"
                digest = sha256_file(path)
            else:
                source = args.url or settings.schedule_url
                path = Path(tmp) / "gtfs.zip"
                digest, _size = download(
                    source,
                    path,
                    timeout=settings.http_timeout_seconds * 3,  # a 20 MB body, not a status poll
                    user_agent=settings.user_agent,
                )
            result = import_zip(
                conn,
                path,
                source_url=source,
                feed_hash=digest,
                force=args.force,
                dry_run=args.dry_run,
            )
            if result.status == "imported":
                prune_schedules(conn, _today())
    except ValidationError as exc:
        log.error("validation failed, nothing written: %s", exc)
        return 2
    finally:
        if conn is not None:
            conn.close()
    rss = peak_rss_mb()
    log.info(
        "%s (version %s); peak RSS %s MB",
        result.status,
        result.version_id,
        f"{rss:.0f}" if rss else "n/a",
    )
    return 0


def _prune(args: argparse.Namespace) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with connect("prune-schedules") as conn:
        ids = prune_schedules(conn, _today(), dry_run=args.dry_run)
    print(("would delete" if args.dry_run else "deleted"), "versions:", ids)
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser("import-schedule", help="import the static GTFS schedule")
    src = p.add_mutually_exclusive_group()
    src.add_argument("--url", help="zip URL (default: SCHEDULE_URL)")
    src.add_argument("--file", help="local zip instead of downloading")
    p.add_argument("--force", action="store_true", help="import even if this zip was seen before")
    p.add_argument("--dry-run", action="store_true", help="validate only; write nothing")
    p.set_defaults(func=_import)
    p = subparsers.add_parser(
        "prune-schedules", help="delete old schedule versions nothing references"
    )
    p.add_argument("--dry-run", action="store_true", help="list what would be deleted")
    p.set_defaults(func=_prune)
