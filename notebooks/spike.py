"""W0 spike (Edmonton ETS; Calgary until 2026-12-14): feed fetch/decode, static GTFS profile, hand-computed delays, polling.

Throwaway deps, never added to backend/pyproject.toml. Run with:

    uv run --python 3.12 --with gtfs-realtime-bindings --with httpx --with polars \
        python notebooks/spike.py <command> [args]

Commands (see each function's docstring):
    fetch      one GET of the RT feed: headers, ETag/304 test, decoded header
    static     download + profile the static GTFS zip
    delays     join one snapshot to stop_times and print >= 10 real delays
    poll       poll the RT feed every N s (>= 30), saving raw .pb files + a CSV log
    analyze    characterise the polled snapshots (field presence, cadence, passed stops...)
    sched_per_day  scheduled trips / trip-stops per service date from the static calendar
    obsfrac    share of scheduled trip-stops seen in the polled snapshots + feed look-ahead
    s2         measure plan 4a S2 table sizes in local Postgres (PG_DSN, default localhost:5433)
    projection retention table from the measured S2 sizes (args: obs_fraction bloat cap_mb)
    storage, storage2   Calgary-era plan-0001 / S0-S3 sizing (superseded by s2)
    fixtures   pick 3-5 snapshots and build backend/tests/fixtures/gtfs-mini

All scratch data (raw snapshots, the static zip) lives in $SPIKE_DIR, outside the repo.
"""
from __future__ import annotations

import csv
import hashlib
import os
import sys
import time
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from google.transit import gtfs_realtime_pb2 as rt

FEED_URL = "https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/TripUpdate/TripUpdates.pb"
SCHEDULE_URL = "https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/GTFS/gtfs.zip"
UA = "ct-reliability-tracker/0.1"
TZ = ZoneInfo("America/Edmonton")
UTC = timezone.utc

SPIKE_DIR = Path(os.environ.get("SPIKE_DIR", Path.home() / "ctrt-spike-scratch"))
SNAPS = SPIKE_DIR / "snaps"
STATIC = SPIKE_DIR / "static"
REPO = Path(__file__).resolve().parent.parent

TRIP_REL = {0: "SCHEDULED", 1: "ADDED", 2: "UNSCHEDULED", 3: "CANCELED", 5: "REPLACEMENT", 6: "DUPLICATED", 7: "DELETED"}
STOP_REL = {0: "SCHEDULED", 1: "SKIPPED", 2: "NO_DATA", 3: "UNSCHEDULED"}


def fmt_ts(ts: int) -> str:
    return (
        datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
        + " / "
        + datetime.fromtimestamp(ts, TZ).strftime("%a %Y-%m-%d %H:%M:%S %Z")
    )


def get_feed(client: httpx.Client, headers: dict | None = None) -> httpx.Response:
    return client.get(FEED_URL, headers={"User-Agent": UA, **(headers or {})}, timeout=20)


def decode(content: bytes) -> rt.FeedMessage:
    m = rt.FeedMessage()
    m.ParseFromString(content)
    return m


# --------------------------------------------------------------------------- fetch
def cmd_fetch() -> None:
    """Task 1: fetch, decode, print header + HTTP headers, test conditional GET."""
    with httpx.Client() as c:
        r = get_feed(c)
        print("HTTP", r.status_code, "bytes", len(r.content))
        for k, v in r.headers.items():
            print(f"  {k}: {v}")
        m = decode(r.content)
        h = m.header
        now = int(time.time())
        print("gtfs_realtime_version:", h.gtfs_realtime_version)
        print("incrementality:", rt.FeedHeader.Incrementality.Name(h.incrementality))
        print("timestamp:", h.timestamp, fmt_ts(h.timestamp))
        print("age vs now (s):", now - h.timestamp)
        print("entities:", len(m.entity))
        cond = {}
        if "etag" in r.headers:
            cond["If-None-Match"] = r.headers["etag"]
        if "last-modified" in r.headers:
            cond["If-Modified-Since"] = r.headers["last-modified"]
        if cond:
            r2 = get_feed(c, cond)
            print("conditional GET with", list(cond), "->", r2.status_code, "bytes", len(r2.content))
        else:
            print("no ETag / Last-Modified sent -> conditional GET not possible")
        # Also try an If-Modified-Since in the recent past in case the server ignores validators it didn't send
        r3 = get_feed(c, {"If-Modified-Since": "Wed, 21 Oct 2037 07:28:00 GMT"})
        print("If-Modified-Since far future ->", r3.status_code, "bytes", len(r3.content))


# --------------------------------------------------------------------------- poll
def cmd_poll(interval: int = 30, minutes: int = 45) -> None:
    """Poll the feed every `interval` s (>= 30) for `minutes`; save each distinct body.

    Every poll is logged to $SPIKE_DIR/poll_log.csv. Every response body is saved as
    snaps/<fetch-UTC>_<headerts>.pb so duplicates can be measured afterwards.
    """
    interval = max(30, int(interval))
    SNAPS.mkdir(parents=True, exist_ok=True)
    log = SPIKE_DIR / "poll_log.csv"
    new = not log.exists()
    end = time.time() + int(minutes) * 60
    with httpx.Client() as c, log.open("a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["fetched_utc", "fetched_epoch", "status", "bytes", "header_ts", "n_entity", "latency_ms", "file", "error"])
        while time.time() < end:
            t0 = time.time()
            stamp = datetime.fromtimestamp(t0, UTC).strftime("%Y%m%dT%H%M%S")
            try:
                r = get_feed(c)
                lat = int((time.time() - t0) * 1000)
                hts = n = 0
                fn = ""
                err = ""
                if r.status_code == 200:
                    m = decode(r.content)
                    hts, n = m.header.timestamp, len(m.entity)
                    fn = f"{stamp}_{hts}.pb"
                    (SNAPS / fn).write_bytes(r.content)
                w.writerow([stamp, int(t0), r.status_code, len(r.content), hts, n, lat, fn, err])
            except Exception as e:  # noqa: BLE001 - spike script, log everything
                w.writerow([stamp, int(t0), "", 0, 0, 0, 0, "", repr(e)])
            f.flush()
            time.sleep(max(0, interval - (time.time() - t0)))


# --------------------------------------------------------------------------- static
def cmd_static(download: str = "1") -> None:
    """Task 2: download (if needed) + profile the static GTFS zip. Prints markdown-ready facts."""
    import polars as pl

    STATIC.mkdir(parents=True, exist_ok=True)
    zp = STATIC / "gtfs.zip"
    if download == "1" and not zp.exists():
        with httpx.Client(follow_redirects=True) as c:
            r = c.get(SCHEDULE_URL, headers={"User-Agent": UA}, timeout=120)
            print("download:", r.status_code, "redirect chain:", [str(h.url) for h in r.history], "->", r.url)
            zp.write_bytes(r.content)
    print("zip bytes:", zp.stat().st_size, "sha256:", hashlib.sha256(zp.read_bytes()).hexdigest())
    with zipfile.ZipFile(zp) as z:
        z.extractall(STATIC / "x")
        print("files:")
        for i in z.infolist():
            print(f"  {i.filename:25s} {i.file_size:>12,d} B uncompressed")
    x = STATIC / "x"
    print("\nrow counts:")
    for f in sorted(x.glob("*.txt")):
        n = pl.scan_csv(f, infer_schema_length=0).select(pl.len()).collect().item()
        print(f"  {f.name:25s} {n:>12,d}")
    if (x / "calendar.txt").exists():
        cal = pl.read_csv(x / "calendar.txt", infer_schema_length=0)
        print("\ncalendar.txt start_date range:", cal["start_date"].min(), "->", cal["end_date"].max(), "services:", cal.height)
    else:
        print("\nNO calendar.txt in this feed (service defined by calendar_dates.txt only)")
    cd = pl.read_csv(x / "calendar_dates.txt", infer_schema_length=0)
    print("calendar_dates range:", cd["date"].min(), "->", cd["date"].max(), "services:", cd["service_id"].n_unique(), "exception_type counts:", cd["exception_type"].value_counts().to_dicts())
    if (x / "feed_info.txt").exists():
        print("feed_info:", pl.read_csv(x / "feed_info.txt", infer_schema_length=0).to_dicts())
    st = pl.read_csv(x / "stop_times.txt", infer_schema_length=0)
    print("\nstop_times columns:", st.columns)
    blank_arr = st.filter(pl.col("arrival_time").is_null() | (pl.col("arrival_time").str.strip_chars() == "")).height
    blank_dep = st.filter(pl.col("departure_time").is_null() | (pl.col("departure_time").str.strip_chars() == "")).height
    print(f"blank arrival_time: {blank_arr:,} of {st.height:,} ({100*blank_arr/st.height:.2f}%); blank departure_time: {blank_dep:,}")
    hh = st.filter(pl.col("arrival_time").is_not_null()).with_columns(h=pl.col("arrival_time").str.split(":").list.get(0).cast(pl.Int32))
    print(f"arrival_time hour >= 24: {hh.filter(pl.col('h') >= 24).height:,} rows; max hour {hh['h'].max()}; trips with >=24h: {hh.filter(pl.col('h') >= 24)['trip_id'].n_unique():,}")
    if "timepoint" in st.columns:
        print("timepoint values:", st["timepoint"].value_counts().to_dicts())
    # contiguity of stop_sequence
    g = st.with_columns(seq=pl.col("stop_sequence").cast(pl.Int64)).group_by("trip_id").agg(
        n=pl.len(), mn=pl.col("seq").min(), mx=pl.col("seq").max(), nu=pl.col("seq").n_unique()
    )
    g = g.with_columns(contig=(pl.col("mx") - pl.col("mn") + 1 == pl.col("n")), starts1=(pl.col("mn") == 1))
    print(f"trips: {g.height:,}; stop_sequence contiguous: {g['contig'].sum():,}; start at 1: {g['starts1'].sum():,}; duplicates seq in a trip: {(g['nu'] != g['n']).sum()}")
    print("stops per trip mean/median/max:", round(g["n"].mean(), 1), g["n"].median(), g["n"].max())
    print("min stop_sequence overall:", g["mn"].min())
    t = pl.read_csv(x / "trips.txt", infer_schema_length=0)
    print("\ntrips columns:", t.columns)
    print("route_type counts:", pl.read_csv(x / "routes.txt", infer_schema_length=0)["route_type"].value_counts().to_dicts())
    # service_id usage per weekday: scheduled trips per service day (calendar + calendar_dates)
    print("trips per service_id (top 12):", t["service_id"].value_counts().sort("count", descending=True).head(12).to_dicts())


def load_static():
    import polars as pl

    x = STATIC / "x"
    out = {n: pl.read_csv(x / f"{n}.txt", infer_schema_length=0) for n in ("calendar_dates", "trips", "routes", "stops")}
    cp = x / "calendar.txt"
    out["calendar"] = pl.read_csv(cp, infer_schema_length=0) if cp.exists() else pl.DataFrame(schema={c: pl.Utf8 for c in ("service_id", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "start_date", "end_date")})
    return out


def active_services(cal, cd, d) -> set[str]:
    """service_ids active on date d (a datetime.date): calendar.txt + calendar_dates.txt exceptions."""
    ds = d.strftime("%Y%m%d")
    wd = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"][d.weekday()]
    on = {r["service_id"] for r in cal.to_dicts() if r["start_date"] <= ds <= r["end_date"] and r[wd] == "1"}
    for r in cd.filter(cd["date"] == ds).to_dicts():
        (on.add if r["exception_type"] == "1" else on.discard)(r["service_id"])
    return on


def cmd_sched_per_day() -> None:
    """Scheduled trips and trip-stops per service date across the static calendar (for the storage scaling)."""
    import polars as pl
    from datetime import date

    s = load_static()
    st = pl.read_csv(STATIC / "x" / "stop_times.txt", infer_schema_length=0, columns=["trip_id"])
    per_trip = st.group_by("trip_id").agg(n=pl.len())
    t = s["trips"].select("trip_id", "service_id", "route_id").join(per_trip, on="trip_id", how="left")
    per_svc = t.group_by("service_id").agg(trips=pl.len(), stops=pl.col("n").sum())
    svc = {r["service_id"]: (r["trips"], r["stops"]) for r in per_svc.to_dicts()}
    d0 = date(2026, 12, 14)
    print("date        dow  trips  trip-stops  services")
    for i in range(0, 28):
        d = d0 + timedelta(days=i)
        a = active_services(s["calendar"], s["calendar_dates"], d)
        tr = sum(svc.get(k, (0, 0))[0] for k in a)
        ts = sum(svc.get(k, (0, 0))[1] for k in a)
        print(f"{d} {d.strftime('%a')} {tr:6d} {ts:10d}  n_services={len(a)}")


# --------------------------------------------------------------------------- storage
PG_DSN = os.environ.get("PG_DSN", "postgresql://postgres:postgres@localhost:5433/postgres")

# Subset of docs/plan.md section 4 (verbatim column definitions) needed for sizing.
DDL = """
drop schema if exists spike cascade; create schema spike; set search_path = spike;
create table schedule_version (id serial primary key, imported_at timestamptz not null default now(), feed_hash text not null unique, source_url text not null, start_date date not null, end_date date not null, row_counts jsonb not null default '{}');
create table route (version_id int not null references schedule_version(id) on delete cascade, route_id text not null, short_name text, long_name text, route_type smallint not null, color text, primary key (version_id, route_id));
create table stop (version_id int not null references schedule_version(id) on delete cascade, stop_id text not null, stop_code text, name text not null, lat double precision, lon double precision, primary key (version_id, stop_id));
create table trip (version_id int not null references schedule_version(id) on delete cascade, trip_id text not null, route_id text not null, service_id text not null, direction_id smallint, headsign text, primary key (version_id, trip_id));
create table service_day (version_id int not null references schedule_version(id) on delete cascade, service_date date not null, service_id text not null, primary key (version_id, service_date, service_id));
create table scheduled_stop_time (version_id int not null references schedule_version(id) on delete cascade, trip_id text not null, stop_sequence int not null, stop_id text not null, arrival_secs int not null, primary key (version_id, trip_id, stop_sequence));
create table observation (service_date date not null, trip_id text not null, stop_sequence int not null, stop_id text not null, route_id text not null, version_id int not null references schedule_version(id), scheduled_arrival timestamptz not null, observed_arrival timestamptz, delay_secs int, stop_relationship smallint not null, n_updates int not null default 1, last_seen_at timestamptz not null, primary key (service_date, trip_id, stop_sequence), check (stop_relationship = 1 or (observed_arrival is not null and delay_secs is not null)));
create table fetch_log (fetched_at timestamptz primary key, feed_timestamp timestamptz, ok boolean not null, duplicate boolean not null default false, http_status smallint, bytes int, entity_count int, stu_count int, error text);
create table flush_log (flushed_at timestamptz primary key, polls int not null, raw_updates int not null, buffered_keys int not null, upserted int not null, unmatched int not null, cancellations int not null, duration_ms int not null, ok boolean not null, error text);
create table route_daily_rollup (service_date date not null, route_id text not null, time_band smallint not null, n int not null, n_on_time int not null, n_early int not null, n_late int not null, n_skipped int not null, n_low_conf int not null, p50_delay int, p90_delay int, delay_hist int[] not null, trips_scheduled int not null, trips_observed int not null, trips_cancelled int not null, coverage numeric(4,3) not null, primary key (service_date, route_id, time_band));
create table stop_hour_profile (stop_id text not null, day_type smallint not null, hour smallint not null, window_start date not null, window_end date not null, n int not null, n_on_time int not null, p10 int, p25 int, p50 int, p75 int, p90 int, route_ids text[] not null, primary key (stop_id, day_type, hour));
"""


def hms(s: str) -> int:
    h, m, sec = s.strip().split(":")
    return int(h) * 3600 + int(m) * 60 + int(sec)


def pg_sizes(cur, tables) -> dict:
    out = {}
    for t in tables:
        cur.execute(
            "select pg_total_relation_size(%s), pg_relation_size(%s), pg_indexes_size(%s), (select reltuples::bigint from pg_class where oid = %s::regclass)",
            [f"spike.{t}"] * 4,
        )
        tot, heap, idx, _ = cur.fetchone()
        cur.execute(f"select count(*) from spike.{t}")
        n = cur.fetchone()[0]
        out[t] = dict(rows=n, total=tot, heap=heap, index=idx, bytes_per_row=(tot / n if n else None))
    return out


def cmd_storage(service_date: str = "2026-12-15") -> None:
    """Task 5: load REAL static rows into local Postgres (docs/plan.md schema) and measure sizes.

    - scheduled_stop_time/trip/route/stop/service_day: the full real static zip, loaded as one schedule_version.
    - observation: one full service day (every scheduled trip-stop of `service_date`), with synthetic
      times/delays (sizes depend on column widths, not values) but REAL trip_id/stop_id/route_id strings.
    - bloat: observation is re-UPDATEd to mimic 15-minute flush upserts; sizes measured before/after VACUUM.
    - rollup / profile / logs: sized with synthetic rows at realistic cardinality.
    """
    import io
    import random

    import polars as pl
    import psycopg
    from datetime import date

    random.seed(1)
    s = load_static()
    x = STATIC / "x"
    sd = date.fromisoformat(service_date)
    with psycopg.connect(PG_DSN, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(DDL)
        cur.execute("set search_path = spike")
        cur.execute("insert into schedule_version(feed_hash, source_url, start_date, end_date) values ('x','x','2026-11-26','2027-02-06')")
        # --- schedule tables (real data)
        def copy(table, cols, rows):
            with cur.copy(f"copy spike.{table} ({','.join(cols)}) from stdin") as cp:
                for r in rows:
                    cp.write_row(r)

        r = s["routes"]
        copy("route", ["version_id", "route_id", "short_name", "long_name", "route_type", "color"],
             [(1, a, b, c, int(d), e or None) for a, b, c, d, e in zip(r["route_id"], r["route_short_name"], r["route_long_name"], r["route_type"], r["route_color"])])
        st_ = s["stops"]
        copy("stop", ["version_id", "stop_id", "stop_code", "name", "lat", "lon"],
             [(1, a, b, c, float(d), float(e)) for a, b, c, d, e in zip(st_["stop_id"], st_["stop_code"], st_["stop_name"], st_["stop_lat"], st_["stop_lon"])])
        t = s["trips"]
        copy("trip", ["version_id", "trip_id", "route_id", "service_id", "direction_id", "headsign"],
             [(1, a, b, c, int(d) if d else None, e) for a, b, c, d, e in zip(t["trip_id"], t["route_id"], t["service_id"], t["direction_id"], t["trip_headsign"])])
        # service_day: expanded calendar for the zip's window
        rows = []
        d = date(2026, 11, 26)
        while d <= date(2027, 2, 6):
            rows += [(1, d, sid) for sid in active_services(s["calendar"], s["calendar_dates"], d)]
            d += timedelta(days=1)
        copy("service_day", ["version_id", "service_date", "service_id"], rows)
        stt = pl.read_csv(x / "stop_times.txt", infer_schema_length=0, columns=["trip_id", "arrival_time", "stop_id", "stop_sequence"])
        copy("scheduled_stop_time", ["version_id", "trip_id", "stop_sequence", "stop_id", "arrival_secs"],
             ((1, a, int(b), c, hms(e)) for a, b, c, e in zip(stt["trip_id"], stt["stop_sequence"], stt["stop_id"], stt["arrival_time"])))
        cur.execute("analyze")
        # --- one full service day of observations from the real schedule of `service_date`
        act = active_services(s["calendar"], s["calendar_dates"], sd)
        tr = s["trips"].filter(pl.col("service_id").is_in(list(act))).select("trip_id", "route_id")
        day = stt.join(tr, on="trip_id", how="inner")
        print(f"service_date {sd} ({sd.strftime('%A')}): trips={tr.height:,} trip-stops={day.height:,}")
        noon = datetime(sd.year, sd.month, sd.day, 12, tzinfo=TZ)
        base = noon - timedelta(hours=12)
        obs_rows = []
        for tid, ac, sid, seq, rid in zip(day["trip_id"], day["arrival_time"], day["stop_id"], day["stop_sequence"], day["route_id"]):
            sched = base + timedelta(seconds=hms(ac))
            delay = int(random.gauss(60, 150))
            obs_rows.append((sd, tid, int(seq), sid, rid, 1, sched, sched + timedelta(seconds=delay), delay, 0, random.randint(1, 8), sched))
        cols = ["service_date", "trip_id", "stop_sequence", "stop_id", "route_id", "version_id", "scheduled_arrival", "observed_arrival", "delay_secs", "stop_relationship", "n_updates", "last_seen_at"]
        copy("observation", cols, obs_rows)
        cur.execute("analyze spike.observation")
        res = {}
        res["after_bulk_insert (fresh, no dead tuples)"] = pg_sizes(cur, ["observation"])["observation"]
        # --- bloat simulation: 4 update passes (~1 h of 15-min flushes) with autovacuum off for this table
        cur.execute("alter table spike.observation set (autovacuum_enabled = false)")
        for i in range(4):
            cur.execute("update spike.observation set observed_arrival = observed_arrival + interval '1 second', delay_secs = delay_secs + 1, n_updates = n_updates + 1")
            res[f"after_update_pass_{i+1}_no_vacuum"] = pg_sizes(cur, ["observation"])["observation"]
        cur.execute("vacuum spike.observation")
        res["after_plain_VACUUM"] = pg_sizes(cur, ["observation"])["observation"]
        cur.execute("alter table spike.observation reset (autovacuum_enabled)")
        # second day appended to see steady-state growth (different service_date -> insert only)
        cur.execute("insert into spike.observation select service_date + 1, trip_id, stop_sequence, stop_id, route_id, version_id, scheduled_arrival + interval '1 day', observed_arrival + interval '1 day', delay_secs, stop_relationship, n_updates, last_seen_at + interval '1 day' from spike.observation")
        cur.execute("vacuum analyze spike.observation")
        res["two_days_after_VACUUM"] = pg_sizes(cur, ["observation"])["observation"]
        # --- rollups / profile / logs at realistic cardinality
        n_routes_day = day["route_id"].n_unique()
        n_stops_day = day["stop_id"].n_unique()
        print("routes running that day:", n_routes_day, "distinct stops served:", n_stops_day)
        hist = "{" + ",".join(str(random.randint(0, 40)) for _ in range(42)) + "}"
        rr = [(sd + timedelta(days=dd), rid, b, 100, 70, 10, 20, 0, 3, 30, 400, hist, 20, 19, 1, 0.97)
              for dd in range(1) for rid in day["route_id"].unique().to_list() for b in range(6)]
        copy("route_daily_rollup", ["service_date", "route_id", "time_band", "n", "n_on_time", "n_early", "n_late", "n_skipped", "n_low_conf", "p50_delay", "p90_delay", "delay_hist", "trips_scheduled", "trips_observed", "trips_cancelled", "coverage"], rr)
        sp = [(sid, dt, h, "2026-11-16", "2026-12-13", 200, 140, -60, -20, 30, 90, 300, ["1-20800", "2-20800", "3-20800"])
              for sid in day["stop_id"].unique().to_list() for dt in (0, 1) for h in range(5, 28)]
        copy("stop_hour_profile", ["stop_id", "day_type", "hour", "window_start", "window_end", "n", "n_on_time", "p10", "p25", "p50", "p75", "p90", "route_ids"], sp)
        t0 = datetime(2026, 12, 14, tzinfo=UTC)
        copy("fetch_log", ["fetched_at", "feed_timestamp", "ok", "duplicate", "http_status", "bytes", "entity_count", "stu_count"],
             [(t0 + timedelta(seconds=60 * i), t0 + timedelta(seconds=60 * i - 12), True, False, 200, 400000, 900, 25000) for i in range(1440)])
        copy("flush_log", ["flushed_at", "polls", "raw_updates", "buffered_keys", "upserted", "unmatched", "cancellations", "duration_ms", "ok"],
             [(t0 + timedelta(seconds=900 * i), 15, 300000, 20000, 20000, 50, 2, 800, True) for i in range(96)])
        cur.execute("vacuum analyze")
        sizes = pg_sizes(cur, ["schedule_version", "route", "stop", "trip", "service_day", "scheduled_stop_time", "observation", "route_daily_rollup", "stop_hour_profile", "fetch_log", "flush_log"])
        print("\n== per-step observation sizes ==")
        for k, v in res.items():
            print(f"{k:45s} rows={v['rows']:>9,d} total={v['total']/1e6:8.1f} MB  heap={v['heap']/1e6:8.1f} idx={v['index']/1e6:7.1f}  B/row={v['bytes_per_row']:.1f}")
        print("\n== final table sizes ==")
        for k, v in sizes.items():
            print(f"{k:22s} rows={v['rows']:>10,d} total={v['total']/1e6:9.2f} MB heap={v['heap']/1e6:9.2f} idx={v['index']/1e6:8.2f}  B/row={(v['bytes_per_row'] or 0):.1f}")
        cur.execute("select pg_database_size(current_database())")
        print("database size MB:", cur.fetchone()[0] / 1e6)
        # tuple-level check of the observation row width
        cur.execute("select avg(pg_column_size(o.*))::numeric(8,1) from spike.observation o")
        print("avg observation row data bytes (pg_column_size, excl. 24B header+4B itemid):", cur.fetchone()[0])
        cur.execute("select avg(pg_column_size(o.*))::numeric(8,1) from spike.scheduled_stop_time o")
        print("avg scheduled_stop_time row data bytes:", cur.fetchone()[0])


def cmd_storage2(service_date: str = "2026-12-15") -> None:
    """Task 5 (fallbacks): measure compact variants of the two big tables + fillfactor effect on update bloat.

    Run after `storage` (reuses the spike schema's loaded data, creates schema spike2).
    """
    import random

    import polars as pl
    import psycopg
    from datetime import date

    random.seed(2)
    s = load_static()
    sd = date.fromisoformat(service_date)
    stt = pl.read_csv(STATIC / "x" / "stop_times.txt", infer_schema_length=0, columns=["trip_id", "arrival_time", "stop_id", "stop_sequence", "timepoint"])
    act = active_services(s["calendar"], s["calendar_dates"], sd)
    day = stt.join(s["trips"].filter(pl.col("service_id").is_in(list(act))).select("trip_id", "route_id"), on="trip_id", how="inner")
    print(f"weekday {sd}: trip-stops={day.height:,}; timepoint=1: {day.filter(pl.col('timepoint') == '1').height:,}")
    # first/last stop of each trip + timepoints
    firstlast = day.with_columns(mx=pl.col("stop_sequence").cast(pl.Int32).max().over("trip_id"), sq=pl.col("stop_sequence").cast(pl.Int32))
    tp_fl = firstlast.filter((pl.col("timepoint") == "1") | (pl.col("sq") == 1) | (pl.col("sq") == pl.col("mx")))
    print(f"timepoints + first + last stop: {tp_fl.height:,} ({100*tp_fl.height/day.height:.1f}%)")
    trip_idx = {t: i for i, t in enumerate(s["trips"]["trip_id"].to_list(), 1)}
    stop_idx = {t: i for i, t in enumerate(s["stops"]["stop_id"].to_list(), 1)}

    with psycopg.connect(PG_DSN, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("drop schema if exists spike2 cascade; create schema spike2")
        def sz(t):
            cur.execute("select pg_total_relation_size(%s), pg_relation_size(%s), pg_indexes_size(%s)", [f"spike2.{t}"] * 3)
            tot, heap, idx = cur.fetchone()
            cur.execute(f"select count(*) from spike2.{t}")
            n = cur.fetchone()[0]
            return f"rows={n:>9,d} total={tot/1e6:8.1f} MB heap={heap/1e6:7.1f} idx={idx/1e6:6.1f} B/row={tot/n:6.1f}"

        # ---- A. observation with fillfactor 80, 4 update passes, autovacuum off (compare with fillfactor 100: 242.6 MB)
        cur.execute("create table spike2.obs_ff80 (like spike.observation including all) with (fillfactor = 80, autovacuum_enabled = false)")
        cur.execute("insert into spike2.obs_ff80 select * from spike.observation where service_date = %s", [sd])
        print("obs fillfactor=80 fresh              ", sz("obs_ff80"))
        for i in range(4):
            cur.execute("update spike2.obs_ff80 set observed_arrival = observed_arrival + interval '1 second', delay_secs = delay_secs + 1, n_updates = n_updates + 1")
        print("obs fillfactor=80 after 4 upd passes ", sz("obs_ff80"))
        cur.execute("select n_tup_upd, n_tup_hot_upd from pg_stat_user_tables where schemaname='spike2' and relname='obs_ff80'")
        print("   n_tup_upd, n_tup_hot_upd:", cur.fetchone())
        cur.execute("select n_tup_upd, n_tup_hot_upd from pg_stat_user_tables where schemaname='spike' and relname='observation'")
        print("   (fillfactor 100 table) n_tup_upd, n_tup_hot_upd:", cur.fetchone())

        # ---- B. compact observation: surrogate ints, derived times dropped (scheduled/observed derivable via join)
        cur.execute("""create table spike2.obs_compact (
            service_date date not null, trip_idx int not null, stop_sequence smallint not null,
            delay_secs int, stop_rel smallint not null, n_updates smallint not null, lead_secs smallint,
            primary key (service_date, trip_idx, stop_sequence))""")
        with cur.copy("copy spike2.obs_compact from stdin") as cp:
            for tid, seq in zip(day["trip_id"], day["stop_sequence"]):
                cp.write_row((sd, trip_idx[tid], int(seq), int(random.gauss(60, 150)), 0, random.randint(1, 8), random.randint(0, 600)))
        print("obs_compact (all stops)              ", sz("obs_compact"))
        # ---- C. same, timepoints + first + last stop only
        cur.execute("create table spike2.obs_compact_tp (like spike2.obs_compact including all)")
        with cur.copy("copy spike2.obs_compact_tp from stdin") as cp:
            for tid, seq in zip(tp_fl["trip_id"], tp_fl["stop_sequence"]):
                cp.write_row((sd, trip_idx[tid], int(seq), int(random.gauss(60, 150)), 0, random.randint(1, 8), random.randint(0, 600)))
        print("obs_compact (timepoints+first+last)  ", sz("obs_compact_tp"))
        # ---- D. same schema as plan.md observation but ints for ids (keeps timestamps)
        cur.execute("""create table spike2.obs_intkeys (
            service_date date not null, trip_idx int not null, stop_sequence smallint not null, stop_idx smallint not null,
            scheduled_arrival timestamptz not null, observed_arrival timestamptz, delay_secs int, stop_rel smallint not null,
            n_updates smallint not null, last_seen_at timestamptz not null,
            primary key (service_date, trip_idx, stop_sequence))""")
        base = datetime(sd.year, sd.month, sd.day, 12, tzinfo=TZ) - timedelta(hours=12)
        with cur.copy("copy spike2.obs_intkeys from stdin") as cp:
            for tid, seq, sid, ac in zip(day["trip_id"], day["stop_sequence"], day["stop_id"], day["arrival_time"]):
                sc = base + timedelta(seconds=hms(ac))
                dl = int(random.gauss(60, 150))
                cp.write_row((sd, trip_idx[tid], int(seq), stop_idx[sid], sc, sc + timedelta(seconds=dl), dl, 0, random.randint(1, 8), sc))
        print("obs_intkeys (plan cols, int ids)     ", sz("obs_intkeys"))

        # ---- E. scheduled_stop_time compact variants (one full zip version = 2.56M rows)
        cur.execute("""create table spike2.sst_int (trip_idx int not null, stop_sequence smallint not null, stop_idx smallint not null, arrival_secs int not null,
            primary key (trip_idx, stop_sequence))""")
        with cur.copy("copy spike2.sst_int from stdin") as cp:
            for tid, seq, sid, ac in zip(stt["trip_id"], stt["stop_sequence"], stt["stop_id"], stt["arrival_time"]):
                cp.write_row((trip_idx[tid], int(seq), stop_idx[sid], hms(ac)))
        print("sst_int (surrogate ints)             ", sz("sst_int"))
        # per-trip arrays: one row per trip
        cur.execute("""create table spike2.sst_arr (trip_idx int primary key, first_seq smallint not null, stop_idx smallint[] not null, arrival_secs int[] not null)""")
        g = stt.with_columns(seq=pl.col("stop_sequence").cast(pl.Int32)).sort(["trip_id", "seq"]).group_by("trip_id", maintain_order=True).agg(
            first=pl.col("seq").first(), sids=pl.col("stop_id"), arr=pl.col("arrival_time"))
        with cur.copy("copy spike2.sst_arr from stdin") as cp:
            for tid, first, sids, arr in zip(g["trip_id"], g["first"], g["sids"], g["arr"]):
                cp.write_row((trip_idx[tid], first, [stop_idx[x] for x in sids], [hms(a) for a in arr]))
        print("sst_arr (one row per trip, arrays)   ", sz("sst_arr"))
        cur.execute("select count(*), sum(array_length(arrival_secs,1)) from spike2.sst_arr")
        print("   trips, total stop slots in arrays:", cur.fetchone())


def cmd_projection(obs_fraction: str = "0.95", bloat: str = "1.5", cap_mb: str = "1000") -> None:
    """Task 5: Edmonton retention table under the plan-4a S2 layout, from MEASURED sizes (`s2` command, 2026-12-14).

    obs_fraction: share of scheduled trip-stops the feed yields (0.95 measured in a 45 min PM-peak window; see
    `obsfrac`). bloat: planning multiplier for update dead tuples (ESTIMATE; measured worst case 3.8x, no autovacuum).
    """
    of, bl, cap = float(obs_fraction), float(bloat), float(cap_mb)
    budget = 0.7 * cap
    week = [400441, 400441, 400410, 400290, 400011, 248979, 211606]  # Mon 2026-12-14 .. Sun 2026-12-20 (sched_per_day)
    per_day = sum(week) / 7 * of
    print(f"week of 2026-12-14: mean {sum(week)/7:,.0f} scheduled trip-stops/day x obs_fraction {of} = {per_day:,.0f}/day (weekday {400441*of:,.0f}, Sat {248979*of:,.0f}, Sun {211606*of:,.0f})")
    # measured (s2): observation 85.4 B/row fresh (ff100), 97.2 (ff80); trip 16.81 + stop 1.24 + service_day 2.44 + trip_schedule 52.09 MB = one schedule version
    version_mb = 16.81 + 1.24 + 2.44 + 52.09 + 0.12
    profile_mb = 58.0  # stop_hour_profile: ESTIMATE (Calgary measured 194 B/row x ~6.6k stops x 2 x 23 h)
    rollup_day = 0.45  # route_daily_rollup, upper bound: every route_key x 6 bands, smallint[42]
    fetch_day = 0.20
    print(f"\nbudget {budget:.0f} MB (70% of {cap:.0f}); one schedule version {version_mb:.1f} MB; stop_hour_profile {profile_mb} MB (est.); rollups {rollup_day} MB/day (upper bound); fetch_log 30 d rolling {30*fetch_day:.0f} MB; bloat x{bl} (est.)\n")
    for label, bpr in (("S2 fillfactor 100 (85.4 B/row)", 85.4), ("S2 fillfactor 80 (97.2 B/row)", 97.2), ("S2 timepoints only (90.5 B/row, 13% of rows)", 90.5)):
        rows = per_day * (51978 / 400441 if "timepoints" in label else 1.0)
        mb_day = rows * bpr / 1e6 * bl
        fixed1 = version_mb + profile_mb + 30 * fetch_day
        print(f"== {label}: {rows * bpr / 1e6:.1f} MB/day fresh, {mb_day:.1f} MB/day with bloat")
        print("   raw days | observation | +1 version & fixed | +2 versions | +1y rollups (1 version)")
        for d in (7, 8, 10, 14, 21, 30, 45, 60, 90):
            o = mb_day * d
            print(f"   {d:8d} | {o:11.0f} | {o + fixed1:18.0f} | {o + fixed1 + version_mb:11.0f} | {o + fixed1 + 365 * rollup_day:22.0f}")
        print(f"   max raw days <= budget: launch {(budget - fixed1) / mb_day:.1f}; after 1 y of rollups {(budget - fixed1 - 365 * rollup_day) / mb_day:.1f}; with 2 versions resident {(budget - fixed1 - version_mb) / mb_day:.1f}\n")


# --------------------------------------------------------------------------- feed analysis (needs polled snapshots)
def tkey(tr):
    """-> (trip_id, start_date, start_time, kind). Edmonton sends ~10% of trips as `modified_trip` (no trip_id)."""
    if tr.trip_id:
        return tr.trip_id, tr.start_date, tr.start_time, "trip"
    mt = tr.modified_trip
    return mt.affected_trip_id, mt.start_date, mt.start_time, "modified"


def snap_files() -> list[Path]:
    return sorted(SNAPS.glob("*.pb"))


def load_sched(trip_ids: set[str] | None = None) -> dict:
    """(trip_id, stop_sequence) -> (stop_id, arrival_secs) from stop_times.txt."""
    import polars as pl

    st = pl.read_csv(STATIC / "x" / "stop_times.txt", infer_schema_length=0, columns=["trip_id", "arrival_time", "stop_id", "stop_sequence"])
    if trip_ids is not None:
        st = st.filter(pl.col("trip_id").is_in(list(trip_ids)))
    return {(a, int(b)): (c, hms(d)) for a, b, c, d in zip(st["trip_id"], st["stop_sequence"], st["stop_id"], st["arrival_time"])}


def sched_ts(service_date: str, secs: int) -> datetime:
    d = datetime.strptime(service_date, "%Y%m%d")
    return datetime(d.year, d.month, d.day, 12, tzinfo=TZ) - timedelta(hours=12) + timedelta(seconds=secs)


def stu_pred(stu, sched: datetime | None):
    """-> (predicted datetime | None, source): departure first, arrival only if absent (findings §4 Q1); time before delay."""
    for side in ("departure", "arrival"):
        if stu.HasField(side):
            sub = getattr(stu, side)
            if sub.time:
                return datetime.fromtimestamp(sub.time, TZ), f"{side[:3]}.time"
            if sub.HasField("delay") and sched:
                return sched + timedelta(seconds=sub.delay), f"{side[:3]}.delay"
    return None, ""


def cmd_delays(path: str = "", n: str = "12") -> None:
    """Task 3: join one snapshot to stop_times and print real delays (route, trip, stop, scheduled, predicted, delay)."""
    f = Path(path) if path else snap_files()[-1]
    m = decode(f.read_bytes())
    trips = {tkey(e.trip_update.trip)[0] for e in m.entity if e.HasField("trip_update")}
    sched = load_sched(trips)
    print("snapshot", f.name, "header", fmt_ts(m.header.timestamp))
    print(f"{'route':10s} {'trip_id':10s} {'seq':>4s} {'stop':>6s} {'scheduled':>19s} {'predicted':>19s} {'delay_s':>8s} src")
    shown = 0
    for e in m.entity:
        if not e.HasField("trip_update"):
            continue
        tu = e.trip_update
        tid, sdate, _, kind = tkey(tu.trip)
        for stu in tu.stop_time_update:
            key = (tid, stu.stop_sequence)
            if key not in sched or not sdate:
                continue
            sid, secs = sched[key]
            sc = sched_ts(sdate, secs)
            pr, src = stu_pred(stu, sc)
            if pr is None:
                continue
            print(f"{tu.trip.route_id or '(' + kind + ')':10s} {tid:10s} {stu.stop_sequence:4d} {sid:>6s} {sc:%m-%d %H:%M:%S %Z} {pr:%m-%d %H:%M:%S %Z} {int((pr - sc).total_seconds()):8d} {src}")
            shown += 1
            break  # one row per trip -> variety
        if shown >= int(n):
            break


def cmd_analyze() -> None:
    """Task 4/5: characterise all snapshots in $SPIKE_DIR/snaps (prints markdown-ready facts)."""
    files = snap_files()
    msgs = [(f, decode(f.read_bytes())) for f in files]
    print("snapshots saved:", len(msgs), "span:", files[0].name, "->", files[-1].name)
    hts = [m.header.timestamp for _, m in msgs]
    distinct = sorted(set(hts))
    print("distinct header timestamps:", len(distinct), "of", len(hts), "polls; duplicate polls:", len(hts) - len(distinct))
    gaps = Counter(b - a for a, b in zip(distinct, distinct[1:]))
    print("header ts step seconds (value:count):", dict(sorted(gaps.items())))
    print("incrementality values:", Counter(m.header.incrementality for _, m in msgs), "versions:", Counter(m.header.gtfs_realtime_version for _, m in msgs))
    seen_ts, uniq = set(), []
    for f, m in msgs:
        if m.header.timestamp not in seen_ts:
            seen_ts.add(m.header.timestamp)
            uniq.append((f, m))
    ent, stus, trips_n = [], [], []
    pres = Counter()
    trel, srel = Counter(), Counter()
    dirs = Counter()
    sched_agree = Counter()
    total_stu = 0
    keys = set()
    keys_by_snap = []
    n_tu = n_stu = 0
    for f, m in uniq:
        e = t = s = 0
        ks = set()
        for en in m.entity:
            e += 1
            kinds = [k for k in ("trip_update", "vehicle", "alert") if en.HasField(k)]
            pres["entity_kind:" + ",".join(kinds)] += 1
            if not en.HasField("trip_update"):
                continue
            tu = en.trip_update
            t += 1
            n_tu += 1
            tr = tu.trip
            tid, sdate, stime, kind = tkey(tr)
            pres["trip.kind=" + kind] += 1
            pres["resolved.trip_id"] += bool(tid)
            pres["resolved.start_date"] += bool(sdate)
            pres["resolved.start_time"] += bool(stime)
            dirs[tr.direction_id if tr.HasField("direction_id") else "absent"] += 1
            for fld in ("trip_id", "start_date", "start_time", "route_id", "direction_id"):
                pres["trip." + fld] += tr.HasField(fld)
            pres["tu.vehicle"] += tu.HasField("vehicle")
            pres["tu.timestamp"] += tu.HasField("timestamp")
            pres["tu.delay"] += tu.HasField("delay")
            trel[TRIP_REL.get(tr.schedule_relationship, tr.schedule_relationship)] += 1
            for stu in tu.stop_time_update:
                s += 1
                n_stu += 1
                pres["stu.stop_sequence"] += stu.HasField("stop_sequence")
                pres["stu.stop_id"] += stu.HasField("stop_id")
                for side in ("arrival", "departure"):
                    pres[f"stu.{side}"] += stu.HasField(side)
                    if stu.HasField(side):
                        sub = getattr(stu, side)
                        for fl in ("time", "delay", "uncertainty", "scheduled_time"):
                            pres[f"stu.{side}.{fl}"] += sub.HasField(fl)
                srel[STOP_REL.get(stu.schedule_relationship, stu.schedule_relationship)] += 1
                k = (sdate, tid, stu.stop_sequence)
                ks.add(k)
        ent.append(e); trips_n.append(t); stus.append(s); keys_by_snap.append(ks); keys |= ks
    avg = lambda v: sum(v) / len(v)
    print(f"entities/snapshot min/mean/max: {min(ent)}/{avg(ent):.0f}/{max(ent)}; trips: {min(trips_n)}/{avg(trips_n):.0f}/{max(trips_n)}; stop_time_updates: {min(stus)}/{avg(stus):.0f}/{max(stus)}")
    print("\nfield presence (counts over all distinct snapshots; trips =", n_tu, "stus =", n_stu, "):")
    for k, v in sorted(pres.items()):
        den = n_stu if k.startswith("stu.") else n_tu
        if k.startswith("stu.arrival.") or k == "stu.arrival":
            den = max(1, pres["stu.arrival"]) if k != "stu.arrival" else n_stu
        if k.startswith("stu.departure.") :
            den = max(1, pres["stu.departure"])
        print(f"  {k:28s} {v:>10,d}  {100*v/den:6.2f}%" if not k.startswith("entity_kind") else f"  {k:28s} {v:>10,d}")
    print("trip.direction_id values:", dict(dirs))
    print("trip schedule_relationship:", dict(trel))
    print("stop schedule_relationship:", dict(srel))
    span = distinct[-1] - distinct[0]
    print(f"\nwindow {span/60:.1f} min; distinct trip-stops (start_date, trip_id, stop_sequence) in window: {len(keys):,}; total stop_time_updates over distinct snapshots: {n_stu:,}")
    print(f"naive-vs-distinct ratio at observed cadence: {n_stu/len(keys):.1f}x; at 60 s polling the ratio is ~ {n_stu/len(uniq) * (span/60) / len(keys):.1f}x for this window (estimate; grows with window length)")
    # match rates
    import polars as pl
    t = pl.read_csv(STATIC / "x" / "trips.txt", infer_schema_length=0, columns=["trip_id", "route_id"])
    tset = set(t["trip_id"].to_list())
    rt_trips = {k[1] for k in keys}
    print(f"RT trip_ids found in trips.txt: {len(rt_trips & tset)}/{len(rt_trips)} = {100*len(rt_trips & tset)/max(1,len(rt_trips)):.2f}%")
    sched = load_sched(rt_trips)
    hit = sum(1 for k in keys if (k[1], k[2]) in sched)
    print(f"(trip_id, stop_sequence) found in stop_times.txt: {hit}/{len(keys)} = {100*hit/max(1,len(keys)):.2f}%")
    # which side carries the signal?
    sides, internal, last_only, dup_entities = Counter(), Counter(), Counter(), Counter()
    m = uniq[-1][1]
    seen_tid = Counter(tkey(en.trip_update.trip)[:3] for en in m.entity if en.HasField("trip_update"))
    dup_entities["same (trip_id,start_date,start_time) appears in >1 entity (last snapshot)"] = sum(1 for v in seen_tid.values() if v > 1)
    for en in m.entity:
        if not en.HasField("trip_update"):
            continue
        stl = list(en.trip_update.stop_time_update)
        for i, stu in enumerate(stl):
            a_, d_ = stu.HasField("arrival"), stu.HasField("departure")
            sides[("arr+dep" if a_ and d_ else "arr only" if a_ else "dep only" if d_ else "neither", "SKIPPED" if stu.schedule_relationship == 1 else "ok")] += 1
            if a_ and not d_:
                last_only["last stu in entity" if i == len(stl) - 1 else "not last"] += 1
            for side in (stu.arrival, stu.departure):
                if side.time and side.scheduled_time and side.HasField("delay"):
                    internal[side.delay == side.time - side.scheduled_time] += 1
    print("stu sides (last snapshot):", dict(sides))
    print("arrival-only stus are the last stu of the entity?", dict(last_only))
    print("delay == time - scheduled_time (all sides with all three):", dict(internal))
    print("entity dup check:", dict(dup_entities))
    # duplicate trip entities: same (trip_id, start_date, start_time) in several entities
    grp = defaultdict(list)
    for en in m.entity:
        if en.HasField("trip_update"):
            tu = en.trip_update
            grp[tkey(tu.trip)[:3]].append(({z.stop_sequence: (z.arrival.time or z.departure.time) for z in tu.stop_time_update}, tkey(tu.trip)[3], tu.trip.schedule_relationship))
    dd = Counter()
    for k, v in grp.items():
        if len(v) > 1:
            dd["keys with >1 entity"] += 1
            base = v[0][0]
            for o in v[1:]:
                common = set(base) & set(o[0])
                dd["pairs"] += 1
                dd["pairs with identical predictions on common stops"] += all(base[q] == o[0][q] for q in common)
                dd["pairs with a different stop-sequence set"] += set(base) != set(o[0])
    print("duplicate entities per trip key (last snapshot):", dict(dd), "entity ids unique:", len({en.id for en in m.entity}) == len(m.entity))
    # route_id agreement
    rmap = dict(zip(t["trip_id"], t["route_id"]))
    rr = Counter()
    for _, m in uniq[-1:]:
        for en in m.entity:
            if en.HasField("trip_update") and en.trip_update.trip.trip_id in rmap:
                rr[rmap[en.trip_update.trip.trip_id] == en.trip_update.trip.route_id] += 1
    # scheduled_time check: does my (start_date noon-12h + stop_times secs) equal the feed's own scheduled_time?
    ag = Counter()
    m = uniq[-1][1]
    for en in m.entity:
        if not en.HasField("trip_update"):
            continue
        tid, sdate, _, _k = tkey(en.trip_update.trip)
        for stu in en.trip_update.stop_time_update:
            side = stu.departure if stu.departure.scheduled_time else stu.arrival
            if side.scheduled_time and (tid, stu.stop_sequence) in sched and sdate:
                mine = int(sched_ts(sdate, sched[(tid, stu.stop_sequence)][1]).timestamp())
                ag[mine == side.scheduled_time] += 1
                if mine != side.scheduled_time:
                    ag["diff_s:" + str(mine - side.scheduled_time)] += 1
    print("my scheduled timestamp == feed scheduled_time (last snapshot):", dict(ag.most_common(6)))
    print("RT route_id == static trips.route_id (last snapshot):", dict(rr))
    # future trips: start of trip vs header
    lead = []
    m = uniq[-1][1]
    for en in m.entity:
        if en.HasField("trip_update"):
            _t, sdate, stime, _k = tkey(en.trip_update.trip)
            if not (sdate and stime):
                continue
            h, mi, se = map(int, stime.split(":"))
            lead.append((sched_ts(sdate, h * 3600 + mi * 60 + se).timestamp() - m.header.timestamp) / 60)
    if lead:
        lead.sort()
        print(f"trip start minus header (min), last snapshot: min {lead[0]:.0f}, p50 {lead[len(lead)//2]:.0f}, p90 {lead[int(len(lead)*.9)]:.0f}, max {lead[-1]:.0f}; trips not yet started: {sum(1 for v in lead if v > 0)}/{len(lead)}")
    # passed stops: follow 3 trips with most appearances
    appear = Counter()
    for ks in keys_by_snap:
        for tid in {k[1] for k in ks if k[1]}:
            appear[tid] += 1
    print("\npassed-stop trace (3 trips seen in most snapshots): per snapshot -> (min stop_seq present, n stops, predicted time of the first stop)")
    for tid, c in appear.most_common(3):
        print(" trip", tid, "in", c, "snapshots")
        for ii, (f, m) in enumerate(uniq):
            if ii % 6:
                continue
            for en in m.entity:
                if en.HasField("trip_update") and tkey(en.trip_update.trip)[0] == tid:
                    stl = list(en.trip_update.stop_time_update)
                    if stl:
                        a = stl[0]
                        pt = a.arrival.time or a.departure.time
                        past = sum(1 for z in stl if (z.arrival.time or z.departure.time) and (z.arrival.time or z.departure.time) < m.header.timestamp)
                        print(f"   hdr {datetime.fromtimestamp(m.header.timestamp, TZ):%H:%M:%S} seq {a.stop_sequence}..{stl[-1].stop_sequence} n={len(stl)} first_pred={datetime.fromtimestamp(pt, TZ):%H:%M:%S} stops_with_pred_before_hdr={past}")
    # prediction movement for one stop across snapshots
    print("\nprediction movement (max-min of arrival.time per trip-stop across snapshots, seconds): ")
    pred = defaultdict(list)
    for f, m in uniq:
        for en in m.entity:
            if en.HasField("trip_update"):
                tid, sdate, _, _k = tkey(en.trip_update.trip)
                for stu in en.trip_update.stop_time_update:
                    tm = stu.arrival.time or stu.departure.time
                    if tm and tid:
                        pred[(sdate, tid, stu.stop_sequence)].append(tm)
    rng = sorted(max(v) - min(v) for v in pred.values() if len(v) >= 5)
    if rng:
        print(f"  trip-stops seen >=5 times: {len(rng):,}; range p50 {rng[len(rng)//2]}, p90 {rng[int(len(rng)*.9)]}, max {rng[-1]}")


def cmd_fixtures(*names: str) -> None:
    """Task 6: copy chosen snapshots to backend/tests/fixtures/rt and build gtfs-mini from the trips they reference.

    usage: spike.py fixtures <snapshot-file-name> ...   (names under $SPIKE_DIR/snaps; pick 3-5 consecutive ones)
    """
    import polars as pl

    fx = REPO / "backend" / "tests" / "fixtures"
    (fx / "rt").mkdir(parents=True, exist_ok=True)
    mini = fx / "gtfs-mini"
    mini.mkdir(parents=True, exist_ok=True)
    trip_ids: set[str] = set()
    for nm in names:
        raw = (SNAPS / nm).read_bytes()
        m = decode(raw)
        out = fx / "rt" / f"snap_{datetime.fromtimestamp(m.header.timestamp, UTC):%Y%m%dT%H%M%SZ}.pb"
        out.write_bytes(raw)
        for en in m.entity:
            if en.HasField("trip_update"):
                trip_ids.add(tkey(en.trip_update.trip)[0])
    x = STATIC / "x"
    trips = pl.read_csv(x / "trips.txt", infer_schema_length=0)
    st = pl.read_csv(x / "stop_times.txt", infer_schema_length=0)
    # one extra trip with times >= 24:00:00 (the one with the fewest stops, to stay small)
    late = st.filter(pl.col("arrival_time").str.slice(0, 2).cast(pl.Int32) >= 24).group_by("trip_id").agg(n=pl.len()).sort("n")
    extra = set(late["trip_id"].head(2).to_list())
    keep = (trip_ids | extra) & set(trips["trip_id"].to_list())
    print(f"RT trips referenced: {len(trip_ids)}; found in static: {len((trip_ids) & set(trips['trip_id'].to_list()))}; plus {len(extra)} after-midnight trips")
    t = trips.filter(pl.col("trip_id").is_in(list(keep)))
    s = st.filter(pl.col("trip_id").is_in(list(keep)))
    t.select("route_id", "service_id", "trip_id", "trip_headsign", "direction_id", "block_id", "shape_id").write_csv(mini / "trips.txt")
    s.select("trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence", "timepoint").write_csv(mini / "stop_times.txt")
    r = pl.read_csv(x / "routes.txt", infer_schema_length=0)
    r.filter(pl.col("route_id").is_in(t["route_id"].to_list())).write_csv(mini / "routes.txt")
    sp = pl.read_csv(x / "stops.txt", infer_schema_length=0)
    sp.filter(pl.col("stop_id").is_in(s["stop_id"].to_list())).select("stop_id", "stop_code", "stop_name", "stop_lat", "stop_lon", "location_type").write_csv(mini / "stops.txt")
    svc = t["service_id"].unique().to_list()
    for nm in ("calendar", "calendar_dates"):
        if not (x / f"{nm}.txt").exists():
            continue  # Edmonton ships no calendar.txt
        d = pl.read_csv(x / f"{nm}.txt", infer_schema_length=0)
        d.filter(pl.col("service_id").is_in(svc)).write_csv(mini / f"{nm}.txt")
    (mini / "agency.txt").write_bytes((x / "agency.txt").read_bytes())
    if (x / "feed_info.txt").exists():
        (mini / "feed_info.txt").write_bytes((x / "feed_info.txt").read_bytes())
    tot = sum(p.stat().st_size for p in mini.glob("*.txt"))
    print("gtfs-mini bytes:", tot, "trips:", t.height, "stop_times:", s.height)
    print("RT trip_ids NOT in static (ADDED/unmatched):", sorted(trip_ids - set(trips["trip_id"].to_list())))


def cmd_s2(service_date: str = "2026-12-15") -> None:
    """Task 5 (Edmonton, plan 4a S2): measure the CURRENT contract layout with real static rows.

    trip_schedule (int[] x3 per trip), observation (4a columns), trip/stop/route/service_day (0001 + serial idx),
    route_daily_rollup (smallint[] hist), update-bloat with/without fillfactor. Schema `spike3`.
    """
    import random

    import polars as pl
    import psycopg
    from datetime import date

    random.seed(3)
    s = load_static()
    x = STATIC / "x"
    sd = date.fromisoformat(service_date)
    stt = pl.read_csv(x / "stop_times.txt", infer_schema_length=0, columns=["trip_id", "arrival_time", "stop_id", "stop_sequence", "timepoint"]).with_columns(seq=pl.col("stop_sequence").cast(pl.Int32))
    act = active_services(s["calendar"], s["calendar_dates"], sd)
    trips_day = s["trips"].filter(pl.col("service_id").is_in(list(act))).select("trip_id", "route_id")
    day = stt.join(trips_day, on="trip_id", how="inner")
    print(f"{sd} ({sd.strftime('%A')}): trips={trips_day.height:,} trip-stops={day.height:,} timepoints={day.filter(pl.col('timepoint')=='1').height:,}")
    trip_idx = {t: i for i, t in enumerate(s["trips"]["trip_id"].to_list(), 1)}
    stop_idx = {t: i for i, t in enumerate(s["stops"]["stop_id"].to_list(), 1)}
    with psycopg.connect(PG_DSN, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("drop schema if exists spike3 cascade; create schema spike3; set search_path = spike3")
        cur.execute("""
        create table trip (version_id int not null, trip_id text not null, route_id text not null, service_id text not null, direction_id smallint, headsign text, trip_idx int not null unique, primary key (version_id, trip_id));
        create table stop (version_id int not null, stop_id text not null, stop_code text, name text not null, lat double precision, lon double precision, stop_idx int not null unique, primary key (version_id, stop_id));
        create table service_day (version_id int not null, service_date date not null, service_id text not null, primary key (version_id, service_date, service_id));
        create table trip_schedule (trip_idx int primary key references trip(trip_idx) on delete cascade, stop_sequences int[] not null, stop_idx int[] not null, arrival_secs int[] not null);
        create table observation (service_date date not null, trip_idx int not null references trip(trip_idx), stop_sequence smallint not null, delay_secs int, stop_rel smallint not null, n_updates smallint not null default 1, last_seen_secs int not null, primary key (service_date, trip_idx, stop_sequence), check (stop_rel = 1 or delay_secs is not null));
        create table route_daily_rollup (service_date date not null, route_key text not null, time_band smallint not null, n int not null, n_on_time int not null, n_early int not null, n_late int not null, n_skipped int not null, n_low_conf int not null, p50_delay int, p90_delay int, delay_hist smallint[] not null, trips_scheduled int not null, trips_observed int not null, trips_cancelled int not null, coverage numeric(4,3) not null, primary key (service_date, route_key, time_band));
        create table fetch_log (fetched_at timestamptz primary key, feed_timestamp timestamptz, ok boolean not null, duplicate boolean not null default false, http_status smallint, bytes int, entity_count int, stu_count int, error text);
        """)
        def copy(table, rows):
            with cur.copy(f"copy spike3.{table} from stdin") as cp:
                for r in rows:
                    cp.write_row(r)
        t = s["trips"]
        copy("trip", [(1, a, b, c, int(d) if d else None, e, trip_idx[a]) for a, b, c, d, e in zip(t["trip_id"], t["route_id"], t["service_id"], t["direction_id"], t["trip_headsign"])])
        st_ = s["stops"]
        copy("stop", [(1, a, b, c or "", float(d) if d.strip() else None, float(e) if e.strip() else None, stop_idx[a]) for a, b, c, d, e in zip(st_["stop_id"], st_["stop_code"], st_["stop_name"], st_["stop_lat"], st_["stop_lon"])])
        sdrows = []
        for r in s["calendar_dates"].to_dicts():
            if r["exception_type"] == "1":
                sdrows.append((1, datetime.strptime(r["date"], "%Y%m%d").date(), r["service_id"]))
        copy("service_day", sdrows)
        g = stt.sort(["trip_id", "seq"]).group_by("trip_id", maintain_order=True).agg(seqs=pl.col("seq"), sids=pl.col("stop_id"), arr=pl.col("arrival_time"))
        copy("trip_schedule", [(trip_idx[a], b.to_list(), [stop_idx[z] for z in c], [hms(z) for z in d]) for a, b, c, d in zip(g["trip_id"], g["seqs"], g["sids"], g["arr"])])
        cur.execute("analyze")
        def sz(t, extra=""):
            cur.execute("select pg_total_relation_size(%s), pg_relation_size(%s), pg_indexes_size(%s)", [f"spike3.{t}"] * 3)
            tot, heap, idx = cur.fetchone()
            cur.execute(f"select count(*) from spike3.{t}")
            n = cur.fetchone()[0]
            print(f"  {t+extra:34s} rows={n:>10,d} total={tot/1e6:8.2f} MB heap={heap/1e6:8.2f} idx={idx/1e6:7.2f} B/row={tot/max(n,1):7.1f}")
            return tot
        print("schedule tables (one full Edmonton zip):")
        for tb in ("trip", "stop", "service_day", "trip_schedule"):
            sz(tb)
        # observation: one full day
        obs = [(sd, trip_idx[a], int(b), int(random.gauss(30, 120)), 0, random.randint(1, 8), random.randint(0, 80000)) for a, b in zip(day["trip_id"], day["seq"])]
        copy("observation", obs)
        cur.execute("analyze spike3.observation")
        print("observation (plan 4a columns), one full day:")
        sz("observation", " fresh")
        cur.execute("alter table spike3.observation set (autovacuum_enabled = false)")
        for i in range(4):
            cur.execute("update spike3.observation set delay_secs = delay_secs + 1, n_updates = n_updates + 1, last_seen_secs = last_seen_secs + 60")
        sz("observation", " 4 upd passes, no vacuum")
        cur.execute("select n_tup_upd, n_tup_hot_upd from pg_stat_user_tables where schemaname='spike3' and relname='observation'")
        print("   n_tup_upd, n_tup_hot_upd (fillfactor 100):", cur.fetchone())
        cur.execute("create table spike3.obs80 (like spike3.observation including all) with (fillfactor = 80, autovacuum_enabled = false)")
        cur.execute("insert into spike3.obs80 select * from spike3.observation")
        cur.execute("vacuum full spike3.obs80")
        sz("obs80", " fresh, ff80")
        for i in range(4):
            cur.execute("update spike3.obs80 set delay_secs = delay_secs + 1, n_updates = n_updates + 1, last_seen_secs = last_seen_secs + 60")
        sz("obs80", " 4 upd passes, ff80, no vacuum")
        cur.execute("select n_tup_upd, n_tup_hot_upd from pg_stat_user_tables where schemaname='spike3' and relname='obs80'")
        print("   n_tup_upd, n_tup_hot_upd (fillfactor 80):", cur.fetchone())
        # timepoints-only
        tp = day.filter(pl.col("timepoint") == "1")
        cur.execute("create table spike3.obs_tp (like spike3.observation including all)")
        copy("obs_tp", [(sd, trip_idx[a], int(b), 30, 0, 3, 40000) for a, b in zip(tp["trip_id"], tp["seq"])])
        sz("obs_tp", " (timepoints only)")
        # rollup upper bound
        nrk = s["routes"].height
        hist = "{" + ",".join(str(random.randint(0, 40)) for _ in range(42)) + "}"
        copy("route_daily_rollup", [(sd, rk, b, 100, 70, 10, 20, 0, 3, 30, 400, hist, 20, 19, 1, 0.97) for rk in s["routes"]["route_short_name"].unique().to_list() for b in range(6)])
        print("rollup (every route_key x 6 bands, upper bound):")
        sz("route_daily_rollup")
        t0 = datetime(2026, 12, 15, tzinfo=UTC)
        copy("fetch_log", [(t0 + timedelta(seconds=60 * i), t0, True, False, 200, 1100000, 975, 14000, None) for i in range(1440)])
        sz("fetch_log", " (1 day @60s)")
        cur.execute("select count(distinct route_short_name) from (select 1) q, (select 1) r where false") if False else None


def cmd_obsfrac(service_date: str = "") -> None:
    """Task 5: share of SCHEDULED trip-stops (for the service date) that appear in >=1 snapshot, by scheduled-time window.

    Reports the fraction for stops scheduled inside [first header + 0, last header + H] for several H (look-ahead),
    plus the feed's look-ahead horizon (max predicted time - header) and the past-looking extent.
    """
    import polars as pl
    from datetime import date

    files = snap_files()
    msgs = [decode(f.read_bytes()) for f in files]
    t0, t1 = msgs[0].header.timestamp, msgs[-1].header.timestamp
    keys, sdates = set(), Counter()
    horizon, past = [], []
    for m in msgs:
        for en in m.entity:
            tu = en.trip_update
            tid, sd, _, _k = tkey(tu.trip)
            sdates[sd] += 1
            for z in tu.stop_time_update:
                keys.add((sd, tid, z.stop_sequence))
                tm = z.arrival.time or z.departure.time
                if tm:
                    horizon.append(tm - m.header.timestamp)
    horizon.sort()
    print("start_dates seen:", dict(sdates))
    print(f"pred time minus header (s): min {horizon[0]}, p1 {horizon[len(horizon)//100]}, p50 {horizon[len(horizon)//2]}, p99 {horizon[len(horizon)*99//100]}, max {horizon[-1]}  => look-ahead {horizon[-1]/3600:.1f} h, oldest kept {horizon[0]/60:.0f} min before header")
    sd = service_date or sdates.most_common(1)[0][0]
    d = datetime.strptime(sd, "%Y%m%d").date()
    stt = load_static()
    act = active_services(stt["calendar"], stt["calendar_dates"], d)
    tr = stt["trips"].filter(pl.col("service_id").is_in(list(act))).select("trip_id", "route_id")
    st = pl.read_csv(STATIC / "x" / "stop_times.txt", infer_schema_length=0, columns=["trip_id", "arrival_time", "stop_sequence"]).join(tr, on="trip_id", how="inner")
    base = datetime(d.year, d.month, d.day, 12, tzinfo=TZ) - timedelta(hours=12)
    st = st.with_columns(ts=pl.col("arrival_time").map_elements(lambda a: int((base + timedelta(seconds=hms(a))).timestamp()), return_dtype=pl.Int64))
    print(f"service date {sd}: scheduled trips {tr.height:,}, trip-stops {st.height:,}; distinct RT keys for that date: {sum(1 for k in keys if k[0]==sd):,}")
    for lo, hi, lbl in ((t0, t1, "scheduled inside the poll window"), (t0, t1 + 1800, "window + 30 min"), (t0 - 3600, t1 + 3600, "window +/- 1 h")):
        sub = st.filter((pl.col("ts") >= lo) & (pl.col("ts") <= hi))
        found = sum(1 for a, b in zip(sub["trip_id"], sub["stop_sequence"]) if (sd, a, int(b)) in keys)
        print(f"  {lbl}: {found:,}/{sub.height:,} = {100*found/max(1,sub.height):.1f}% of scheduled trip-stops seen")
    # which scheduled trips never appear at all (inside window)
    sub = st.filter((pl.col("ts") >= t0) & (pl.col("ts") <= t1))
    rt_trips = {k[1] for k in keys if k[0] == sd}
    trip_in = set(sub["trip_id"].to_list())
    print(f"  trips with a stop scheduled in window: {len(trip_in):,}; of those present in RT at all: {len(trip_in & rt_trips):,} ({100*len(trip_in & rt_trips)/max(1,len(trip_in)):.1f}%)")
    print(f"  RT trips (for {sd}) not in static schedule for that date: {len(rt_trips - set(tr['trip_id'].to_list()))}")


COMMANDS = {"fetch": cmd_fetch, "poll": cmd_poll, "static": cmd_static, "sched_per_day": cmd_sched_per_day, "storage": cmd_storage, "storage2": cmd_storage2, "projection": cmd_projection, "delays": cmd_delays, "analyze": cmd_analyze, "fixtures": cmd_fixtures, "s2": cmd_s2, "obsfrac": cmd_obsfrac}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(__doc__)
        sys.exit(1)
    COMMANDS[sys.argv[1]](*sys.argv[2:])
