"""Versioned GTFS static importer.

Every import of a *new* zip (by sha256) creates a new ``schedule_version`` and loads all rows
into it in one transaction. Existing versions are never touched (pitfall #3: ``trip_id`` values
change between schedule versions, so overwriting would corrupt history).

Memory stays flat: small files are read into dicts, ``stop_times.txt`` is streamed from the zip
straight into ``COPY`` (one trip buffered at a time).
"""

import csv
import hashlib
import io
import itertools
import json
import logging
import time
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import httpx
import psycopg

from ctrt.db import copy_rows, transaction
from ctrt.timeutil import parse_gtfs_time, parse_service_date

log = logging.getLogger(__name__)

REQUIRED_COLUMNS: dict[str, tuple[str, ...]] = {
    "routes.txt": ("route_id", "route_type"),
    "stops.txt": ("stop_id", "stop_name"),
    "trips.txt": ("route_id", "service_id", "trip_id"),
    "stop_times.txt": ("trip_id", "stop_id", "stop_sequence", "arrival_time", "departure_time"),
}
CALENDAR_COLUMNS = (
    "service_id",
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
    "start_date",
    "end_date",
)
CALENDAR_DATES_COLUMNS = ("service_id", "date", "exception_type")
_WEEKDAY_COLUMNS = CALENDAR_COLUMNS[1:8]  # monday..sunday == date.weekday() 0..6


class ValidationError(Exception):
    """The zip is not a loadable GTFS schedule. Raised before anything is written."""


# --------------------------------------------------------------------------------------------
# Download
# --------------------------------------------------------------------------------------------


def download(
    url: str,
    dest: Path,
    *,
    timeout: float = 20,
    user_agent: str = "ct-reliability-tracker",
    retries: int = 3,
    backoff: float = 2.0,
) -> tuple[str, int]:
    """Stream ``url`` to ``dest``; return (sha256 hex, size). Retries on network errors / 5xx."""
    last: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            sha = hashlib.sha256()
            size = 0
            with (
                httpx.stream(
                    "GET",
                    url,
                    timeout=timeout,
                    follow_redirects=True,
                    headers={"User-Agent": user_agent},
                ) as resp,
                dest.open("wb") as out,
            ):
                if resp.status_code >= 500:
                    raise httpx.HTTPStatusError(
                        f"HTTP {resp.status_code}", request=resp.request, response=resp
                    )
                resp.raise_for_status()  # 4xx: not retried (caught below)
                for chunk in resp.iter_bytes(1 << 20):
                    sha.update(chunk)
                    out.write(chunk)
                    size += len(chunk)
            log.info("downloaded %s: %.1f MB, sha256 %s", url, size / 1e6, sha.hexdigest())
            return sha.hexdigest(), size
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code < 500:
                raise
            last = exc
        except httpx.TransportError as exc:
            last = exc
        if attempt < retries:
            delay = backoff * 2 ** (attempt - 1)
            log.warning(
                "download attempt %d/%d failed (%s); retrying in %.0fs",
                attempt,
                retries,
                last,
                delay,
            )
            time.sleep(delay)
    raise RuntimeError(f"download failed after {retries} attempts: {last}") from last


def sha256_file(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            sha.update(chunk)
    return sha.hexdigest()


# --------------------------------------------------------------------------------------------
# Reading the zip
# --------------------------------------------------------------------------------------------


def _find(zf: zipfile.ZipFile, name: str) -> str | None:
    """Entry name for ``name`` (tolerates a leading folder), else None."""
    for entry in zf.namelist():
        if entry == name or entry.endswith("/" + name):
            return entry
    return None


def _rows(zf: zipfile.ZipFile, name: str, required: tuple[str, ...]) -> Iterator[dict[str, str]]:
    """Yield rows of ``name`` as dicts keyed by header name (never by position).

    Used for the small files. ``stop_times.txt`` uses :func:`_indexed_rows` for speed.
    """
    entry = _find(zf, name)
    if entry is None:
        raise ValidationError(f"{name}: file is missing from the zip")
    with zf.open(entry) as raw:
        reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""))
        header = [h.strip() for h in next(reader, [])]
        missing = [c for c in required if c not in header]
        if missing:
            raise ValidationError(f"{name}: missing required column(s) {missing}; has {header}")
        for rec in reader:
            if rec:
                yield dict(zip(header, rec, strict=False))


def _date(value: str, where: str) -> date:
    try:
        return parse_service_date(value.strip())
    except ValueError as exc:
        raise ValidationError(f"{where}: {exc}") from None


# --------------------------------------------------------------------------------------------
# stop_times: validation + blank-time resolution (shared by the validate and load passes)
# --------------------------------------------------------------------------------------------


@dataclass
class StopTimeStats:
    rows: int = 0
    trips: int = 0
    filled_from_departure: int = 0  # arrival blank, departure used
    interpolated: int = 0  # both blank, linearly interpolated
    interpolated_by_dist: int = 0  # subset of ``interpolated`` that used shape_dist_traveled
    ungrouped: bool = False  # trip rows were not contiguous: fell back to in-memory grouping
    trip_ids: set[str] = field(default_factory=set)


class _Ungrouped(Exception):
    pass


def resolve_trip_times(
    trip_id: str,
    rows: list[tuple[int, str, int | None, int | None, float | None]],
    stats: StopTimeStats,
) -> list[tuple[int, str, int]]:
    """Resolve one trip's rows to ``(stop_sequence, stop_id, arrival_secs)``.

    ``rows`` are ``(stop_sequence, stop_id, arrival, departure, shape_dist)``, sorted by sequence.
    arrival blank -> departure. Both blank -> linear interpolation between the neighbouring timed
    stops, by ``shape_dist_traveled`` if all three have it (and it increases), else by index.
    """
    times: list[int | None] = []
    for _, _, arr, dep, _ in rows:
        if arr is not None:
            times.append(arr)
        elif dep is not None:
            times.append(dep)
            stats.filled_from_departure += 1
        else:
            times.append(None)
    timed = [i for i, t in enumerate(times) if t is not None]
    if len(timed) < len(times):
        if not timed or times[0] is None or times[-1] is None:
            raise ValidationError(
                f"stop_times.txt: trip {trip_id}: first or last stop has no arrival/departure "
                "time, so blank times cannot be interpolated"
            )
        for a, b in itertools.pairwise(timed):
            if b - a == 1:
                continue
            ta, tb = times[a], times[b]
            da, db_ = rows[a][4], rows[b][4]
            use_dist = da is not None and db_ is not None and db_ > da
            for i in range(a + 1, b):
                if use_dist and rows[i][4] is not None and da <= rows[i][4] <= db_:
                    frac = (rows[i][4] - da) / (db_ - da)
                    stats.interpolated_by_dist += 1
                else:
                    frac = (i - a) / (b - a)
                times[i] = round(ta + (tb - ta) * frac)
                stats.interpolated += 1
    return [(seq, stop, times[i]) for i, (seq, stop, _, _, _) in enumerate(rows)]


def stop_time_rows(
    zf: zipfile.ZipFile,
    trips: dict[str, str],
    stops: set[str],
    stats: StopTimeStats,
    *,
    group_all: bool = False,
) -> Iterator[tuple[str, list[tuple[int, str, int]]]]:
    """Yield validated, resolved ``(trip_id, [(stop_sequence, stop_id, arrival_secs), ...])``.

    Streams from the zip, buffering one trip at a time (rows of a trip are normally contiguous).
    If a trip reappears after another trip, raises ``_Ungrouped`` unless ``group_all`` is set, in
    which case the whole file is grouped in memory first (slow, memory-heavy, but correct).
    """
    entry = _find(zf, "stop_times.txt")
    if entry is None:
        raise ValidationError("stop_times.txt: file is missing from the zip")
    with zf.open(entry) as raw:
        reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""))
        header = [h.strip() for h in next(reader, [])]
        req = REQUIRED_COLUMNS["stop_times.txt"]
        missing = [c for c in req if c not in header]
        if missing:
            raise ValidationError(
                f"stop_times.txt: missing required column(s) {missing}; has {header}"
            )
        ix = {c: header.index(c) for c in req}
        i_dist = header.index("shape_dist_traveled") if "shape_dist_traveled" in header else None
        width = max([*ix.values(), i_dist or 0]) + 1

        def parse(rec: list[str], lineno: int):
            if len(rec) < width:
                raise ValidationError(f"stop_times.txt line {lineno}: short row {rec}")
            trip_id = rec[ix["trip_id"]]
            if trip_id not in trips:
                raise ValidationError(
                    f"stop_times.txt line {lineno}: trip_id {trip_id!r} is not in trips.txt"
                )
            stop_id = rec[ix["stop_id"]]
            if stop_id not in stops:
                raise ValidationError(
                    f"stop_times.txt line {lineno}: stop_id {stop_id!r} is not in stops.txt"
                )
            try:
                seq = int(rec[ix["stop_sequence"]])
                arr_s, dep_s = rec[ix["arrival_time"]].strip(), rec[ix["departure_time"]].strip()
                arr = parse_gtfs_time(arr_s) if arr_s else None
                dep = parse_gtfs_time(dep_s) if dep_s else None
                dist_s = rec[i_dist].strip() if i_dist is not None else ""
                dist = float(dist_s) if dist_s else None
            except ValueError as exc:
                raise ValidationError(f"stop_times.txt line {lineno}: {exc}") from None
            return trip_id, (seq, stop_id, arr, dep, dist)

        def emit(trip_id: str, buf: list) -> Iterator[tuple[str, list[tuple[int, str, int]]]]:
            buf.sort(key=lambda r: r[0])
            for a, b in itertools.pairwise(buf):
                if a[0] == b[0]:
                    raise ValidationError(
                        f"stop_times.txt: trip {trip_id}: duplicate stop_sequence {a[0]}"
                    )
            stats.trips += 1
            resolved = resolve_trip_times(trip_id, buf, stats)
            stats.rows += len(resolved)
            yield trip_id, resolved

        if group_all:
            groups: dict[str, list] = {}
            for lineno, rec in enumerate(reader, start=2):
                if rec:
                    trip_id, row = parse(rec, lineno)
                    groups.setdefault(trip_id, []).append(row)
            for trip_id, buf in groups.items():
                stats.trip_ids.add(trip_id)
                yield from emit(trip_id, buf)
            return

        current: str | None = None
        buf: list = []
        for lineno, rec in enumerate(reader, start=2):
            if not rec:
                continue
            trip_id, row = parse(rec, lineno)
            if trip_id != current:
                if current is not None:
                    yield from emit(current, buf)
                if trip_id in stats.trip_ids:
                    raise _Ungrouped
                stats.trip_ids.add(trip_id)
                current, buf = trip_id, []
            buf.append(row)
        if current is not None:
            yield from emit(current, buf)


# --------------------------------------------------------------------------------------------
# Whole-feed validation of the small files
# --------------------------------------------------------------------------------------------


@dataclass
class Feed:
    """The small tables, parsed and validated, ready to insert."""

    routes: list[tuple]
    stops: list[tuple]
    trips: list[tuple]
    trip_route: dict[str, str]
    stop_ids: set[str]
    service_days: list[tuple[date, str]]
    start_date: date
    end_date: date


def _parse_small_tables(zf: zipfile.ZipFile) -> Feed:
    for name in REQUIRED_COLUMNS:
        if _find(zf, name) is None:
            raise ValidationError(f"{name}: file is missing from the zip")
    if _find(zf, "calendar.txt") is None and _find(zf, "calendar_dates.txt") is None:
        raise ValidationError("calendar.txt and calendar_dates.txt are both missing")

    def opt(value: str | None) -> str | None:
        value = (value or "").strip()
        return value or None

    routes = []
    for r in _rows(zf, "routes.txt", REQUIRED_COLUMNS["routes.txt"]):
        try:
            rtype = int(r["route_type"])
        except ValueError:
            raise ValidationError(f"routes.txt: bad route_type {r['route_type']!r}") from None
        routes.append(
            (
                r["route_id"],
                opt(r.get("route_short_name")),
                opt(r.get("route_long_name")),
                rtype,
                opt(r.get("route_color")),
            )
        )
    if not routes:
        raise ValidationError("routes.txt: no rows")
    route_ids = {r[0] for r in routes}

    stops = []
    for r in _rows(zf, "stops.txt", REQUIRED_COLUMNS["stops.txt"]):
        try:
            lat = float(r["stop_lat"]) if opt(r.get("stop_lat")) else None
            lon = float(r["stop_lon"]) if opt(r.get("stop_lon")) else None
        except ValueError:
            raise ValidationError(f"stops.txt: bad lat/lon for stop {r['stop_id']!r}") from None
        stops.append((r["stop_id"], opt(r.get("stop_code")), r["stop_name"], lat, lon))
    if not stops:
        raise ValidationError("stops.txt: no rows")

    trips = []
    trip_route: dict[str, str] = {}
    for r in _rows(zf, "trips.txt", REQUIRED_COLUMNS["trips.txt"]):
        if r["route_id"] not in route_ids:
            raise ValidationError(
                f"trips.txt: trip {r['trip_id']!r} has route_id {r['route_id']!r} "
                "which is not in routes.txt"
            )
        d = opt(r.get("direction_id"))
        trips.append(
            (
                r["trip_id"],
                r["route_id"],
                r["service_id"],
                int(d) if d is not None else None,
                opt(r.get("trip_headsign")),
            )
        )
        trip_route[r["trip_id"]] = r["route_id"]
    if not trips:
        raise ValidationError("trips.txt: no rows")

    # calendar + calendar_dates -> one row per active (date, service_id)
    active: set[tuple[date, str]] = set()
    lo: list[date] = []
    hi: list[date] = []
    if _find(zf, "calendar.txt"):
        for r in _rows(zf, "calendar.txt", CALENDAR_COLUMNS):
            start = _date(r["start_date"], "calendar.txt start_date")
            end = _date(r["end_date"], "calendar.txt end_date")
            lo.append(start)
            hi.append(end)
            flags = [r[c].strip() == "1" for c in _WEEKDAY_COLUMNS]
            d = start
            while d <= end:
                if flags[d.weekday()]:
                    active.add((d, r["service_id"]))
                d += timedelta(days=1)
    if _find(zf, "calendar_dates.txt"):
        for r in _rows(zf, "calendar_dates.txt", CALENDAR_DATES_COLUMNS):
            d = _date(r["date"], "calendar_dates.txt date")
            lo.append(d)
            hi.append(d)
            kind = r["exception_type"].strip()
            if kind == "1":
                active.add((d, r["service_id"]))
            elif kind == "2":
                active.discard((d, r["service_id"]))
            else:
                raise ValidationError(f"calendar_dates.txt: bad exception_type {kind!r}")
    if not lo:
        raise ValidationError("calendar.txt / calendar_dates.txt: no rows")
    start_date, end_date = min(lo), max(hi)

    entry = _find(zf, "feed_info.txt")
    if entry:
        # feed_info, if it states a validity window, defines the version's range.
        fs = fe = None
        for r in _rows(zf, "feed_info.txt", ()):
            fs, fe = opt(r.get("feed_start_date")), opt(r.get("feed_end_date"))
            break
        if fs and fe:
            start_date = _date(fs, "feed_info.txt feed_start_date")
            end_date = _date(fe, "feed_info.txt feed_end_date")
    if start_date > end_date:
        raise ValidationError(f"start_date {start_date} is after end_date {end_date}")

    return Feed(
        routes=routes,
        stops=stops,
        trips=trips,
        trip_route=trip_route,
        stop_ids={s[0] for s in stops},
        service_days=sorted(active),
        start_date=start_date,
        end_date=end_date,
    )


def validate(zf: zipfile.ZipFile) -> tuple[Feed, StopTimeStats, bool]:
    """Full validation pass (reads everything, writes nothing).

    Returns the parsed small tables, the stop_times stats and whether stop_times needs the
    in-memory ``group_all`` mode.
    """
    feed = _parse_small_tables(zf)
    group_all = False
    stats = StopTimeStats()
    try:
        for _ in stop_time_rows(zf, feed.trip_route, feed.stop_ids, stats):
            pass
    except _Ungrouped:
        log.warning("stop_times.txt is not grouped by trip_id: grouping in memory (slow)")
        group_all = True
        stats = StopTimeStats(ungrouped=True)
        for _ in stop_time_rows(zf, feed.trip_route, feed.stop_ids, stats, group_all=True):
            pass
    if stats.rows == 0:
        raise ValidationError("stop_times.txt: no rows")
    return feed, stats, group_all


# --------------------------------------------------------------------------------------------
# Import
# --------------------------------------------------------------------------------------------


@dataclass
class ImportResult:
    status: str  # "imported" | "unchanged" | "dry-run"
    version_id: int | None
    feed_hash: str
    row_counts: dict = field(default_factory=dict)


def import_zip(
    conn: psycopg.Connection | None,
    zip_path: Path,
    *,
    source_url: str,
    feed_hash: str | None = None,
    force: bool = False,
    dry_run: bool = False,
    progress: Callable[[str], None] | None = None,
) -> ImportResult:
    """Validate ``zip_path`` and load it as a new schedule version (one transaction)."""
    t0 = time.monotonic()
    feed_hash = feed_hash or sha256_file(zip_path)
    if conn is not None:
        with transaction(conn) as cur:
            row = cur.execute(
                "select id from schedule_version where feed_hash = %s order by id desc limit 1",
                (feed_hash,),
            ).fetchone()
        if row and not force:
            log.info("unchanged, version %d", row[0])
            return ImportResult("unchanged", row[0], feed_hash)
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as exc:
        raise ValidationError(f"{zip_path}: not a zip file ({exc})") from None
    with zf:
        feed, stats, group_all = validate(zf)
        log.info(
            "validated: %d routes, %d stops, %d trips, %d stop_times (%d trips), "
            "%d service_day rows, range %s..%s; %d arrival blanks filled from departure, "
            "%d interpolated",
            len(feed.routes),
            len(feed.stops),
            len(feed.trips),
            stats.rows,
            stats.trips,
            len(feed.service_days),
            feed.start_date,
            feed.end_date,
            stats.filled_from_departure,
            stats.interpolated,
        )
        counts = {
            "route": len(feed.routes),
            "stop": len(feed.stops),
            "trip": len(feed.trips),
            "service_day": len(feed.service_days),
            "trip_schedule": stats.trips,
            "scheduled_stop_times": stats.rows,
            "arrival_filled_from_departure": stats.filled_from_departure,
            "interpolated": stats.interpolated,
        }
        if dry_run or conn is None:
            return ImportResult("dry-run", None, feed_hash, counts)

        load_stats = StopTimeStats(ungrouped=group_all)
        with transaction(conn) as cur:
            cur.execute(
                "insert into schedule_version (feed_hash, source_url, start_date, end_date) "
                "values (%s, %s, %s, %s) returning id",
                (feed_hash, source_url, feed.start_date, feed.end_date),
            )
            vid = cur.fetchone()[0]
            copy_rows(
                cur,
                "route",
                ["version_id", "route_id", "short_name", "long_name", "route_type", "color"],
                ((vid, *r) for r in feed.routes),
            )
            copy_rows(
                cur,
                "stop",
                ["version_id", "stop_id", "stop_code", "name", "lat", "lon"],
                ((vid, *s) for s in feed.stops),
            )
            copy_rows(
                cur,
                "trip",
                ["version_id", "trip_id", "route_id", "service_id", "direction_id", "headsign"],
                ((vid, *t) for t in feed.trips),
            )
            copy_rows(
                cur,
                "service_day",
                ["version_id", "service_date", "service_id"],
                ((vid, d, s) for d, s in feed.service_days),
            )
            # trip_idx / stop_idx are serials assigned by the inserts above.
            cur.execute("select trip_id, trip_idx from trip where version_id = %s", (vid,))
            trip_idx = dict(cur.fetchall())
            cur.execute("select stop_id, stop_idx from stop where version_id = %s", (vid,))
            stop_idx = dict(cur.fetchall())

            def schedule_rows():
                for trip, resolved in stop_time_rows(
                    zf, feed.trip_route, feed.stop_ids, load_stats, group_all=group_all
                ):
                    yield (
                        trip_idx[trip],
                        [r[0] for r in resolved],
                        [stop_idx[r[1]] for r in resolved],
                        [r[2] for r in resolved],
                    )

            n = copy_rows(
                cur,
                "trip_schedule",
                ["trip_idx", "stop_sequences", "stop_idx", "arrival_secs"],
                schedule_rows(),
            )
            if n != stats.trips or load_stats.rows != stats.rows:
                raise RuntimeError(
                    f"loaded {n} trips / {load_stats.rows} stop times, validated "
                    f"{stats.trips} / {stats.rows}"
                )
            counts["elapsed_secs"] = round(time.monotonic() - t0, 1)
            cur.execute(
                "update schedule_version set row_counts = %s::jsonb where id = %s",
                (json.dumps(counts), vid),
            )
            for table in ("route", "stop", "trip", "service_day", "trip_schedule"):
                cur.execute(f"analyze {table}")
        log.info("imported version %d in %.1fs: %s", vid, counts["elapsed_secs"], counts)
        return ImportResult("imported", vid, feed_hash, counts)
