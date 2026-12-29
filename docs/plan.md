# Edmonton Transit (ETS) reliability tracker: delivery plan

Lead: you (with Claude as tech lead) · Source of truth: [`spec.md`](../spec.md) · Worker prompts: [`docs/worker-prompts/`](worker-prompts/)

This document turns the spec into a set of work packages that separate Claude Code sessions ("workers") can build in parallel without stepping on each other. It also fixes the **shared contracts** (repo layout, DB schema, static API shape, config) that let workers run at the same time. Workers read this file. If it and a worker prompt disagree, this file wins. If this file and `spec.md` disagree, this file wins only where the "Deviations from spec" table says so.

---

## 1. What I changed or tightened versus the spec, and why

The spec is solid. Reviewing it as the lead turned up six things that would hurt later if left alone. Each is either a small schema change or a measurement gate.

| # | Issue in spec | Risk | Resolution |
|---|---|---|---|
| D1 | **Storage budget is likely ~10× too optimistic.** The spec says "tens of thousands of rows a day". Calgary runs roughly 9–11k trips/day × ~30–40 stops ≈ **200–400k trip-stops/day** (my estimate, unverified). At ~150–200 B/row including the PK index, 90 days of raw `observation` is roughly 3–6 GB, against Neon's 1 GB free storage. One version of `scheduled_stop_time` (likely 2–3M rows) could also take 200–400 MB on its own. | The DB fills up in weeks and the collector stops. | W0 **measures** the real numbers on day 1. The schema is compacted from the start (D2). Raw retention is a config value (`RETENTION_DAYS`), and **Gate A** sets it from the measured row rate. The 90-day default probably drops to 14–30. |
| D2 | `scheduled_stop_time` repeats `route_id` and `service_id` on every row, `schedule_relationship` is stored as text, and there is an extra `(route_id, service_date)` index. | Wasted bytes on the two largest tables. | Use normal GTFS form: `trip(version_id, trip_id, route_id, service_id, …)`, and `scheduled_stop_time` holds only `(version_id, trip_id, stop_sequence, stop_id, arrival_secs)`. Relationship becomes `smallint` (the GTFS-RT enum value). The route index is dropped, because nothing reads observations by route except the rollup, which scans by date via the PK. |
| D3 | **The cancellation metric cannot be computed from the spec schema.** "Scheduled but never observed" needs to know which trips were scheduled on a date. That requires `trips.txt` plus `calendar.txt`/`calendar_dates.txt`, which the spec does not import. Trip-level `CANCELED` also has no stop rows to hang on. | Pitfall #4 (the strongest resume bullet) can't be built. | Import `trip`, `service_day` (expanded calendar), `route`, `stop`. Add a small `trip_cancellation` table. The rollup counts scheduled, observed, cancelled and missing trips. |
| D4 | **Percentiles can't be combined across days.** The spec's rollup stores `on_time_pct`, `p50` and `p90` per day. A 30-day scorecard can't average percentiles correctly. | Wrong headline numbers. | The rollup stores **counts plus a fixed 60 s delay histogram** (`int[]`). The export merges histograms from precomputed rows (cheap, small, still no scan of raw data). Because bins are 1-minute aligned, the on-time window can be redefined later **from rollups alone**, even after raw rows are purged. |
| D5 | **A per-minute `fetch_log` insert keeps Neon awake 24/7**, which defeats the 15-minute flush design. | Burns through the 100 CU-hour allowance anyway. | `fetch_log` rows are buffered in memory and written with the observations at each flush. A `flush_log` table records dedup ratios, which also gives you the "~100×" resume number. |
| D6 | **The "last prediction before arrival" proxy can be stale.** If a trip drops out of the feed early, the stored "final" prediction for its later stops may have been made 40 minutes ahead. | Silent bias in delay. | `last_seen_at` = **feed header timestamp** of the last snapshot that carried that stop (not wall clock). The rollup excludes rows where `observed_arrival − last_seen_at > MAX_PRED_LEAD_SECS` (default 600) and reports how many it excluded. Raw rows are kept untouched. |
| D7 | **$0 budget: no paid always-on host.** The spec puts the collector and a FastAPI server on Fly.io, which is no longer free. | A recurring bill, which you've ruled out. | **There is no API server.** The spec already says the API "never aggregates at request time" and every dashboard number is precomputed nightly, so the nightly job **exports the API as static JSON files** (§5) and deploys them to GitHub Pages together with the frontend. The only always-on process is the collector, which is **outbound-only** (it polls the feed, writes to Neon, and accepts no inbound connections). It therefore runs on any free machine with no domain, TLS, CORS or open ports to manage. |
| D8 | **Agency switched from Calgary Transit to Edmonton Transit Service (ETS), 2026-12-14.** Calgary's realtime feed returned 502 "Connection timed out" from every network for over 20 hours, and the lead's home internet can't reach the City of Calgary's server at all. | Every "Calgary" in `spec.md` reads as ETS. | Feed `https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/TripUpdate/TripUpdates.pb` (live, reachable from home, no hotspot). Schedule `https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/GTFS/gtfs.zip`. Same `AGENCY_TZ` (America/Edmonton). Licence: City of Edmonton Open Data Terms of Use (v2.1), contact ets-gtfs@edmonton.ca. The pipeline code is unchanged: only the defaults changed. **Every measured number in this plan that came from Calgary (D1 volume, §4a sizes, `RETENTION_DAYS = 10`, the `2026SE-`/`2026DE-` period notes, route_id suffixes) is provisional until W0 re-measures on Edmonton.** First quick look (Sunday night): 332 trips, 60 routes, 13,839 stop updates, all with `stop_sequence`; arrival time/delay present on only ~400 of them, so departure times are likely the main signal. Edmonton schedule imported into Neon `dev` on 2026-12-15 (after a reset from `production`): 240 routes, 6,848 stops, 96,062 trips, 3,147,890 stop times, 0 blank times, range 2026-11-26..2027-02-06; 27.5 s, peak RSS 140 MB; `trip_schedule` 49.1 MB, database 76.8 MB. |

Smaller decisions:
- **Hour bands:** six bands, not 24, for the indefinitely-kept route rollup (storage). The stop drill-down keeps true hourly resolution in a fixed-size rolling profile table.
- **Collector host is portable:** a Docker image with `restart: unless-stopped`, run on a free host (see below). Liveness comes from a heartbeat file (Docker `HEALTHCHECK`) plus an outbound ping to a free dead-man's-switch service (healthchecks.io) after each successful flush, which emails you if the collector goes quiet. A daily GitHub Actions freshness check on `flush_log` is the backstop.
- **Static API instead of FastAPI:** Pydantic models still define every response shape. They generate JSON Schema for the frontend's TypeScript types, and the export validates every file against them. The interview story: "the API never aggregates at request time, so I took the server out entirely."
- **Charts:** Observable Plot throughout (the stop drill-down needs box plots and histograms, which Recharts lacks; one library beats two). Override this if you prefer Recharts.
- **Cost:** $0. Neon free + GitHub Actions (unlimited minutes for public repos) + GitHub Pages + healthchecks.io free + a free collector host.

### Free collector hosts (all $0; pick one at Wave C, which doesn't block Waves A–B)
| Option | Pros | Catch |
|---|---|---|
| **A machine you already own** that stays on 24/7: a Raspberry Pi, an old laptop running Linux, or a home server | Truly free, nothing to sign up for, no reclaim policy | Home power or internet outages become gaps. They show up honestly in `fetch_log` and in the coverage metric, which is the point of that design. |
| **Oracle Cloud Always Free VM** | Free public IP, generous ARM shapes, real datacenter uptime | Signup needs card verification. Oracle may **stop idle Always Free instances** (95th-percentile CPU below a low threshold over 7 days), and a light collector looks idle. You can restart a stopped instance, but you'd get a gap. |
| **Google Cloud e2-micro (us-west1 / us-central1 / us-east1)** | Always-free compute, no idle reclaim | Third-party reports say the **external IPv4 is billed (~US$3.65/mo)**, which conflicts with Google's free-tier page. Verify on a billing report within 48 h, or skip it. |

### Decisions you need to confirm (defaults in bold)
1. **Neon** (1 GB, compute-hour meter, flush every 15 min) vs Supabase (500 MB, no meter). Storage binds harder than compute, so Neon is the better choice.
2. ~~Collector host~~ **Decided: your own always-on machine.** Linux runs it in Docker; Windows runs it natively under Task Scheduler (see W4). The cloud options above remain fallbacks only.
3. **Observable Plot** vs Recharts.
4. Approve schema deviations D2–D7.

---

## 2. Repo layout (contract)

```
ct-reliability-tracker/
├── spec.md
├── README.md                       # W8 writes the final version; W1 writes a stub with the licence line
├── docs/
│   ├── plan.md                     # this file
│   ├── feed-findings.md            # W0
│   ├── runbook.md                  # W4
│   ├── methodology.md              # W5 drafts, W8 polishes
│   └── worker-prompts/
├── notebooks/spike.ipynb           # W0 (or spike.py)
├── backend/
│   ├── pyproject.toml  uv.lock  Dockerfile  .env.example
│   ├── deploy/                     # W4: compose.yaml, systemd unit, cloud-init, install script
│   ├── src/ctrt/
│   │   ├── config.py               # W1: pydantic-settings, all env vars below
│   │   ├── db.py                   # W1: connection helpers (sync psycopg 3)
│   │   ├── timeutil.py             # W1: service-day maths (pitfall #2), fully tested
│   │   ├── cli.py                  # W1: dispatcher; lists module paths in cli.MODULES (workers don't edit it)
│   │   ├── migrations/             # W1: 0001_init.sql + runner. Others add numbered files only
│   │   ├── gtfs_static/            # W2
│   │   ├── collector/              # W3
│   │   ├── export/                 # W6: static API: Pydantic models, queries, JSON writer, schema export
│   │   ├── ops.py                  # W4: check-freshness, healthcheck helpers
│   │   ├── rollup/                 # W5: SQL files + runner, retention
│   │   └── weather/                # W9
│   └── tests/
│       ├── fixtures/rt/*.pb        # W0 captures real snapshots
│       ├── fixtures/gtfs-mini/     # W0: trimmed static GTFS consistent with the .pb fixtures
│       └── …                       # each worker owns tests for its own package
├── frontend/                       # W7
└── .github/workflows/
    ├── ci.yml                      # W1 (ruff + pytest against a Postgres service container)
    ├── import-schedule.yml         # W2 (weekly)
    ├── collector-image.yml         # W4: build and push the collector image to GHCR (free for public repos)
    ├── freshness.yml               # W4: daily check that flush_log is recent; fails, and so emails you, if not
    ├── rollup.yml                  # W5 (nightly)
    ├── publish.yml                 # W6: after rollup or a frontend push: export JSON → build frontend → deploy Pages
    └── frontend-ci.yml             # W7
```

**Build contract between W6 and W7:** `npm run build` (in `frontend/`) outputs to `frontend/dist/`. `ctrt export --out frontend/dist/data` writes the static API into it. Pages serves both from one origin, so there's no CORS and no mixed content.

**CLI contract (as built by W1):** `cli.MODULES` already reserves `ctrt.gtfs_static.cli` (W2), `ctrt.collector.cli` (W3), `ctrt.ops` (W4), `ctrt.rollup.cli` (W5), `ctrt.export.cli` (W6) and `ctrt.weather.cli` (W9). Each worker creates its module with a `register(subparsers)` function and never edits `cli.py`.

**Time zones in tests:** use America/Denver for any 25-hour-day test (Edmonton has no fall-back since tzdata 2026f).

**Ownership rule:** a worker edits only files in its own area, plus `pyproject.toml` (adding dependencies). Never edit an existing migration; add the next number reserved for you (W2 → `0002_*` and `0004_*` (S2), W3 → `0003_*`, W5 → `0005_*`, W6 → `0006_*`, W9 → `0009_*`). If you need a change in someone else's area, say so in your final report instead of making it.

## 3. Config contract (`ctrt.config.Settings`, env vars)

| Var | Default | Used by |
|---|---|---|
| `DATABASE_URL` | none | all (direct, non-pooled: needed for `COPY` and temp tables) |
| `FEED_URL` | `https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/TripUpdate/TripUpdates.pb` | W3 |
| `SCHEDULE_URL` | `https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/GTFS/gtfs.zip` | W2 |
| `AGENCY_TZ` | `America/Edmonton` | all |
| `POLL_SECONDS` / `FLUSH_SECONDS` | `60` / `900` | W3 |
| `HTTP_TIMEOUT_SECONDS` | `20` | W2, W3 |
| `ON_TIME_MIN_SECS` / `ON_TIME_MAX_SECS` | `-60` / `300` (inclusive) | W5, W6 |
| `MAX_PRED_LEAD_SECS` | `600` | W5 |
| `RETENTION_DAYS` | `10` (Gate A, S2; provisional until the observed share is measured at Gate B) | W5 |
| `HEARTBEAT_FILE` | `/tmp/ctrt-heartbeat` | W3 writes each loop iteration; W4's Docker `HEALTHCHECK` reads it |
| `STOP_FILE` | `/tmp/ctrt-stop` (Windows: `C:\ctrt\data\stop`) | W3 flushes and exits cleanly when it appears; W4's Windows shutdown script creates it |
| `WATCHDOG_SECS` | `300` | W3: exit with code 3 if the loop hangs, so the supervisor restarts it |
| `HEALTHCHECK_URL` | empty (disabled) | W3 pings it (GET, 5 s timeout, failures ignored) after each successful flush; W4 documents setup |
| `TIMELINE_DAYS` | `7` | W6: days of per-trip timelines exported |
| `EXPORT_DIR` | `frontend/dist/data` | W6 |
| `USER_AGENT` | `ct-reliability-tracker/0.1 (+<repo url>)` | W2, W3, W9 |

## 4. Database schema (contract)

> **Read §4a first.** Gate A adopted the compact layout **S2** (decided 2026-12-14). Migrations `0002` (W2: `feed_hash` no longer unique) and `0004` (S2) change the `0001` tables below. Where §4a and the `0001` listing disagree, **§4a wins**. The `0001` listing stays as the record of what that migration created.

### 4a. Compact layout S2 (migration `0004`, the current contract)

**Why:** measured at Gate A (W0 `docs/feed-findings.md` §2, W2 report), one schedule version in the `0001` layout is **330 MB**, and observations run about **350k trip-stops/day**. The `0001` layout can't hold 8 days of raw data under 1 GB. S2 brings one schedule version to about 25 MB and makes `observation` rows narrow. **`RETENTION_DAYS = 10`** (provisional: raise it once Gate B measures the share of scheduled trip-stops actually observed).

```sql
-- Surrogate integer keys (global, stable across versions; never reused)
alter table stop add column stop_idx serial unique;
alter table trip add column trip_idx serial unique;

-- Schedule: one row per trip, stops as parallel arrays ordered by stop_sequence.
create table trip_schedule (
  trip_idx       int   primary key references trip(trip_idx) on delete cascade,
  stop_sequences int[] not null,   -- GTFS stop_sequence values, ascending (may be non-contiguous)
  stop_idx       int[] not null,   -- stop.stop_idx, same version as the trip
  arrival_secs   int[] not null,   -- seconds from service-day anchor; may exceed 86400
  check (cardinality(stop_sequences) = cardinality(stop_idx)
     and cardinality(stop_idx) = cardinality(arrival_secs))
);
-- 0004 fills trip_schedule from scheduled_stop_time (array_agg ... order by stop_sequence), then drops scheduled_stop_time.

-- Observation: only what can't be derived. scheduled time, observed time, stop_id, route and
-- version all come from trip_idx -> trip / trip_schedule.
drop table observation;  -- empty at this point (no collector has run)
create table observation (
  service_date   date     not null,
  trip_idx       int      not null references trip(trip_idx),   -- no cascade: protects history
  stop_sequence  smallint not null,
  delay_secs     int,                 -- null only when SKIPPED
  stop_rel       smallint not null,   -- GTFS-RT StopTimeUpdate enum: 0 SCHEDULED, 1 SKIPPED
  n_updates      smallint not null default 1,   -- saturates at 32767
  last_seen_secs int      not null,   -- FEED HEADER ts of the last carrying snapshot, as secs from the service-day anchor
  primary key (service_date, trip_idx, stop_sequence),
  check (stop_rel = 1 or delay_secs is not null)
);
-- Derived values (one SQL view, ctrt_observation_v, defined in 0004 and used by the rollup, export and report):
--   scheduled_secs   = arrival_secs[array_position(stop_sequences, stop_sequence)]
--   scheduled_arrival = anchor(service_date) + scheduled_secs   (anchor = local noon − 12 h, AGENCY_TZ)
--   observed_arrival  = scheduled_arrival + delay_secs
--   lead_secs        = scheduled_secs + delay_secs − last_seen_secs   (D6 low-confidence test: lead_secs > MAX_PRED_LEAD_SECS)
--   out-of-order guard on upsert: only overwrite when excluded.last_seen_secs >= observation.last_seen_secs

drop table trip_cancellation;
create table trip_cancellation (
  service_date   date     not null,
  trip_idx       int      not null references trip(trip_idx),
  first_seen_at  timestamptz not null,
  last_seen_at   timestamptz not null,
  n_updates      smallint not null default 1,
  primary key (service_date, trip_idx)
);

-- Routes are grouped by their public route number (Calgary's route_id carried a per-schedule-period suffix; W0 checks Edmonton).
alter table route_daily_rollup rename column route_id to route_key;   -- = route.short_name (fallback route_id)
alter table route_daily_rollup alter column delay_hist type smallint[];  -- rollup fails loudly if a bin > 32767
```

Consequences for workers:
- **W2:** writes `trip_schedule` (not `scheduled_stop_time`). It assigns `trip_idx`/`stop_idx` via the serial columns. `active_versions()` and the shared SQL in `ctrt.gtfs_static.sql` expose a **trip lookup**: `(version for service_date, trip_id) → trip_idx` plus `stop_sequence ↔ array position`.
- **W3:** resolves `trip_id → trip_idx` and the stop position at flush time in SQL, and stores only `delay_secs` + `last_seen_secs`. Delay-only predictions don't need the scheduled time to be stored; absolute-time predictions need `scheduled_secs` to compute `delay_secs`.
- **W5/W6:** read through `ctrt_observation_v`, group by `route_key`, and convert `delay_hist` from `smallint[]`.
- **Old schedule versions:** pruned when no `observation`/`trip_cancellation` row references any of their trips (unchanged rule, now via `trip_idx`).

### 4b. Original `0001_init.sql` (as merged; amended by §4a)

```sql
create table schedule_version (
  id          serial primary key,
  imported_at timestamptz not null default now(),
  feed_hash   text not null unique,            -- sha256 of the zip; unchanged feed => skip
  source_url  text not null,
  start_date  date not null,
  end_date    date not null,
  row_counts  jsonb not null default '{}'
);

create table route (
  version_id int  not null references schedule_version(id) on delete cascade,
  route_id   text not null,
  short_name text, long_name text,
  route_type smallint not null,                -- 0 tram/LRT, 3 bus, ...
  color      text,
  primary key (version_id, route_id)
);

create table stop (
  version_id int  not null references schedule_version(id) on delete cascade,
  stop_id    text not null,
  stop_code  text,
  name       text not null,
  lat double precision, lon double precision,
  primary key (version_id, stop_id)
);

create table trip (
  version_id   int  not null references schedule_version(id) on delete cascade,
  trip_id      text not null,
  route_id     text not null,
  service_id   text not null,
  direction_id smallint,
  headsign     text,
  primary key (version_id, trip_id)
);

-- calendar.txt + calendar_dates.txt expanded to one row per active (date, service_id)
create table service_day (
  version_id   int  not null references schedule_version(id) on delete cascade,
  service_date date not null,
  service_id   text not null,
  primary key (version_id, service_date, service_id)
);

create table scheduled_stop_time (
  version_id    int  not null references schedule_version(id) on delete cascade,
  trip_id       text not null,
  stop_sequence int  not null,
  stop_id       text not null,
  arrival_secs  int  not null,                 -- seconds from service-day start; may exceed 86400
  primary key (version_id, trip_id, stop_sequence)
);

-- One converging row per trip-stop. Upserted at each flush.
create table observation (
  service_date      date not null,
  trip_id           text not null,
  stop_sequence     int  not null,
  stop_id           text not null,
  route_id          text not null,
  version_id        int  not null references schedule_version(id),   -- no cascade: protects history
  scheduled_arrival timestamptz not null,
  observed_arrival  timestamptz,               -- null only when SKIPPED
  delay_secs        int,                       -- null only when SKIPPED
  stop_relationship smallint not null,         -- GTFS-RT StopTimeUpdate enum: 0 SCHEDULED, 1 SKIPPED
  n_updates         int  not null default 1,   -- distinct snapshots that carried this trip-stop
  last_seen_at      timestamptz not null,      -- FEED HEADER timestamp of the last carrying snapshot
  primary key (service_date, trip_id, stop_sequence),
  check (stop_relationship = 1 or (observed_arrival is not null and delay_secs is not null))
);

create table trip_cancellation (
  service_date  date not null,
  trip_id       text not null,
  route_id      text not null,
  version_id    int  not null references schedule_version(id),
  first_seen_at timestamptz not null,
  last_seen_at  timestamptz not null,
  n_updates     int  not null default 1,
  primary key (service_date, trip_id)
);

create table fetch_log (
  fetched_at      timestamptz primary key,     -- wall clock of the poll
  feed_timestamp  timestamptz,
  ok              boolean not null,
  duplicate       boolean not null default false,   -- header ts already ingested
  http_status     smallint,
  bytes           int,
  entity_count    int,
  stu_count       int,                         -- stop_time_updates in the snapshot
  error           text
);

create table flush_log (
  flushed_at     timestamptz primary key,
  polls          int not null,
  raw_updates    int not null,                 -- stop_time_updates seen since last flush
  buffered_keys  int not null,                 -- distinct trip-stops after in-memory dedup
  upserted       int not null,
  unmatched      int not null,                 -- no schedule match (ADDED trips, unknown trip_id...)
  cancellations  int not null,
  duration_ms    int not null,
  ok             boolean not null,
  error          text
);

-- Kept indefinitely. Counts, not percentages, so they recombine correctly.
create table route_daily_rollup (
  service_date    date     not null,
  route_id        text     not null,
  time_band       smallint not null,           -- see bands below
  n               int      not null,           -- stop observations used (excl. skipped + low-confidence)
  n_on_time       int      not null,
  n_early         int      not null,
  n_late          int      not null,
  n_skipped       int      not null,
  n_low_conf      int      not null,           -- excluded by MAX_PRED_LEAD_SECS
  p50_delay       int,
  p90_delay       int,
  delay_hist      int[]    not null,           -- 42 bins, see below
  trips_scheduled int      not null,
  trips_observed  int      not null,
  trips_cancelled int      not null,
  coverage        numeric(4,3) not null,       -- share of band minutes with an ok fetch
  primary key (service_date, route_id, time_band)
);

-- Fixed size, rebuilt nightly over a rolling window (default 28 days).
create table stop_hour_profile (
  stop_id      text     not null,
  day_type     smallint not null,              -- 0 weekday, 1 weekend
  hour         smallint not null,              -- 0..29 (service-day hour; >23 = after midnight)
  window_start date     not null,
  window_end   date     not null,
  n            int      not null,
  n_on_time    int      not null,
  p10 int, p25 int, p50 int, p75 int, p90 int,
  route_ids    text[]   not null,
  primary key (stop_id, day_type, hour)
);

create table schema_migrations (
  version    text primary key,
  checksum   text not null,
  applied_at timestamptz not null default now()
);
```

**Time bands** (by *scheduled* arrival, local time, service-day hours): `0` early 04:00–06:59 · `1` AM peak 07:00–08:59 · `2` midday 09:00–14:59 · `3` PM peak 15:00–17:59 · `4` evening 18:00–21:59 · `5` night 22:00–27:59 (includes after-midnight trips and anything before 04:00).

**Histogram bins** (`delay_hist`, 42 ints): bin 0 = delay < −600 s; bins 1–40 = `[−600 + 60·(i−1), −600 + 60·i)`; bin 41 = ≥ +1800 s. Exactly one implementation of the edges (`ctrt/rollup/hist.py`) is shared by the rollup and the export.

**Scheduled timestamp rule (pitfall #2):** `scheduled = (local noon on service_date) − 12h + arrival_secs`, in `AGENCY_TZ`. This is the GTFS definition and is correct on 23- and 25-hour DST days. It lives in `ctrt.timeutil` and nowhere else. **Note (tzdata 2026f):** America/Edmonton moved to permanent UTC−6 on 2026-03-08, so the collected data will see no DST transitions. Code must still go through `zoneinfo` + a pinned `tzdata` (no hardcoded offsets), and tests cover the 25 h case on America/Denver.

## 5. Static API contract (`/data/*.json`, generated nightly, served by GitHub Pages)

There is no API server (D7). `ctrt export` (W6) reads the rollup, profile and coverage tables and writes the files below. The **only** raw-table read is the per-trip timeline export for the last `TIMELINE_DAYS` days. Every file is built from a Pydantic model and validated before it's written. The models also produce JSON Schema in `data/schema/`, which the frontend turns into TypeScript types. Files are compact JSON (no indentation). Pages serves them gzip-compressed.

**File-name rule for ids:** `safe_id(id)` = the id with every character outside `[A-Za-z0-9._-]` percent-encoded (uppercase hex). The Python and TypeScript implementations share a test vector file.

| File | Content |
|---|---|
| `meta.json` | `{generated_at, data_start, data_end, last_rollup_date, on_time_window:{min_secs,max_secs}, time_bands:[{id,label,start,end}], retention_days, timeline_days, timeline_dates:[...], schedule_version:{id,start_date,end_date}, collector:{last_flush_at, last_feed_timestamp, flush_ok_24h_pct}}` |
| `routes.json` | `[{route_id, short_name, long_name, route_type, color, last28: Stats \| null}]`. Small enough to load once and search client-side. |
| `routes/{safe_id}.json` | `{route, windows:{"7d": Scorecard, "28d": Scorecard, "90d": Scorecard}, daily:[{service_date, ...Stats}]}` (daily covers the whole history). `Scorecard = {from, to, overall: Stats, by_day_type:[{day_type, ...Stats}], by_band:[{day_type, time_band, ...Stats}]}` |
| `leaderboard/index.json` | `[{month, routes_ranked}]`, newest first |
| `leaderboard/{YYYY-MM}.json` | `{month, min_obs, worst:[{rank, route, ...Stats}], best:[...], excluded_low_volume:[route_id]}`, ranked by `on_time_pct`, ties broken by `p90_delay_secs`; top 10 each way |
| `stops/index.json` | `[{stop_id, stop_code, name, lat, lon}]`, searched client-side |
| `stops/{safe_id}.json` | `{stop, window_start, window_end, routes:[...], weekday:{hours:[...]}, weekend:{hours:[...]}}`, each hour `{hour, n, on_time_pct, p10,p25,p50,p75,p90}`; only stops with ≥ 1 hour of data get a file |
| `trips/{service_date}/{safe_id}.json` | One file per route per day for the last `TIMELINE_DAYS`: `{route, service_date, anchor, trips:[{trip_id, headsign, direction_id, first_scheduled_secs, final_delay_secs, cancelled, stops: Columnar}]}`. **Columnar** keeps the size manageable: `{seq:[…], stop_id:[…], sched_secs:[…], delay:[…], n_updates:[…], rel:[…], low_conf:[0/1…]}`. `sched_secs` is seconds from the service-day `anchor` (ISO timestamp); `final_delay_secs` is null when the last stop has only a low-confidence prediction; stop names come from `stops/index.json` |
| `coverage.json` | `[{service_date, coverage, gap_minutes, longest_gap_minutes}]` |
| `schema/*.schema.json` | JSON Schema for each file type above |

`Stats = {n, on_time_pct, early_pct, late_pct, p50_delay_secs, p90_delay_secs, trips_scheduled, trips_observed, trips_cancelled, cancel_rate, missing_rate, coverage, n_low_conf}`. Multi-row stats come from **merged histograms and summed counts** (`ctrt.rollup.hist`: bin midpoints with linear interpolation inside a bin). Percentages are 0–100 with one decimal. When `n = 0` the percentile and percentage fields are `null`, never `0`.

**As built (W5–W7, 2026-12-15). The schemas in `backend/schema/` are the source of truth, and the frontend generates its types from them (`npm run gen:types`).**
- **All rates are 0–100**, including `cancel_rate`, `missing_rate` and `coverage`. The rollup stores coverage as 0–1, and the export converts it.
- **`missing_rate` uses only rollup rows with coverage ≥ 95%** (2026-12-28), so collector downtime isn't counted as missing trips. It is `null` when no row qualifies or the route has never appeared in the feed (LRT, route 10), and can't be recomputed from the `trips_*` counts, which cover every row.
- **Route identity is `route_key`** (the short name). `routes.json` `route_id`, and the `route` field in leaderboard rows and trips files, are plain key strings; the frontend looks them up in `routes.json`.
- **Routes with no rollup rows** are listed in `routes.json` with `last28: null` and have **no** `routes/{id}.json`.
- **Nullable fields:** the meta dates and `schedule_version` (empty DB); `Stats.coverage`; the `coverage.json` gap fields; trip `first_scheduled_secs`; columnar `sched_secs`/`stop_id`.
- A cancelled trip with no observations is written with empty stop arrays.
- `day_type` is 0 (weekday) or 1 (weekend); holidays count as weekdays. `time_bands` use `"HH:MM"` strings, and Night ends `"28:00"`. `anchor` is a UTC datetime.
- **Rollup rules (W5):** a date with no ok polls gets no rollup rows, only a coverage-0 row. A trip counts as cancelled only if it has a cancellation row **and** no usable observation. Scheduled trips are counted across every schedule version the date's observations used.

**Budget:** the whole `data/` tree stays under **300 MB** (GitHub Pages' published-site limit is 1 GB). The export prints per-directory sizes and fails if it's over budget. The likely offender is `trips/`; lower `TIMELINE_DAYS` if needed.

## 6. Waves, dependencies, parallelism

```
Wave A ─┬─ W0 Spike + measurements + fixtures      (2–3h)   ┐
        └─ W1 Foundation: repo, schema, timeutil, CI (3–4h)  ┘── merge ── GATE A (storage + feasibility)
Wave B ─┬─ W2 Schedule importer                     (4h)    ┐
        └─ W3 Collector (buffer, dedup, flush, logs) (5–6h)  ┘── merge ── GATE B (24 h local run)
Wave C ─── W4 Collector on a free host + monitoring (3h) ── GATE C ★ project deadline: collector live
Wave D ─┬─ W5 Rollup + retention + methodology draft (5h)   ┐
        ├─ W6 Static API export + publish workflow   (4h)   ├── merge ── GATE D (dashboard live)
        └─ W7 Frontend (fixture JSON first, then real export) (8h) ┘
Wave E ─── W8 README, methodology, screenshots, polish (2–3h)
Wave F ─── W9 Weather overlay  (after ≥6 weeks of data, ideally after a cold snap) (4h)
```

- W0 ∥ W1: no shared files. W0 writes `notebooks/`, `docs/feed-findings.md`, `backend/tests/fixtures/`. W1 writes everything else in the scaffold.
- W2 ∥ W3: both depend only on W1's schema and W0's fixtures. W3's tests seed the schedule from `gtfs-mini` via SQL; it does not need W2's code. The real integration happens at Gate B.
- W5 ∥ W6 ∥ W7: the schema (§4) and static contract (§5) are fixed. W6 tests against hand-inserted rollup rows. W7 builds against hand-written fixture JSON in `frontend/public/data/` that matches §5, then switches to a real export.
- **The collector doesn't depend on the host choice until Wave C.** W3's `ctrt collect` runs locally for Gate B.
- **Models (usage-efficient):** Sonnet 5.5 (`claude-sonnet-5-5`) for every worker and every gate review; Haiku 5.5 for W8. No Opus for workers. The correctness-heavy workers (W1, W3, W5) are protected by exact-value tests and the gate review instead.

### How to run a worker
1. `git switch main && git pull`, then start a new Claude Code session in a fresh worktree on branch `wN-<slug>` (the desktop app's worktree option, or `git worktree add ../ctrt-wN -b wN-<slug>`).
2. Paste the prompt from `docs/worker-prompts/NN-*.md`.
3. The worker ends with a report in the fixed format (below). Review it with `docs/worker-prompts/99-gate-review.md`, then merge.

Every prompt ends with this report format:

```
## Report: W<N>
- Done: <bullets, each with the file(s)>
- Verified by: <exact commands run and their result>
- Deviations from plan.md: <what / why> (or "none")
- Measured numbers: <anything quotable>
- Open questions / needs from lead: <...>
- Not done / known gaps: <...>
```

## 7. Gates (you run these; nothing proceeds on a red gate)

**Gate A: feasibility and storage** (after W0 + W1)
- [ ] `docs/feed-findings.md` shows ≥ 10 real delays computed by hand.
- [ ] Measured: stop_time_updates per snapshot, distinct trip-stops per day (projected), `stop_times.txt` rows, fields present (`start_date`, `stop_sequence`, `arrival.time` vs `.delay`), whether passed stops stay in the feed.
- [ ] Storage projection filled in: GB at 30/60/90 days of raw data, plus one or two schedule versions. **Set `RETENTION_DAYS`** so the total stays < 70% of the DB cap. If it is still too big, open the compaction fallback (integer surrogate keys for `trip_id`/`stop_id`) as migration `0004` before W3 merges.
- [ ] `uv run pytest` and `ruff check` green in CI. Migrations apply cleanly to an empty Neon `dev` branch.

**Gate B: data is real** (after W2 + W3, run the collector locally against Neon `dev` for 24 h)
- [ ] `ctrt report` shows: rows/day, dedup ratio (`raw_updates / upserted`), share of `n_updates = 1`, unmatched %, delay distribution (p5/p50/p95), after-midnight trips with sane delays (no ±24 h outliers), cancellations count.
- [ ] Spot-check 3 trips against the official ETS schedule (importer) and 3 observations against the live app (collector).
- [ ] Compute hours used on Neon during the 24 h: about 2 CU-h/day or less is on track.
- [ ] Expect to find at least one bug here. Fix it before deploying.

**Gate C: collector live in production** ★
- [ ] The collector has run on your machine for 48 h, with restarts at 0 or explained. `fetch_log` has no gaps > 5 min that aren't upstream errors.
- [ ] A reboot test: reboot the machine **without logging in**, and the collector comes back by itself (Linux: Docker enabled at boot + `restart: unless-stopped`; Windows: a Task Scheduler task at startup that runs whether or not you're logged on). The gap is visible in `fetch_log`.
- [ ] A kill test: kill the collector process, and it restarts within ~2 min.
- [ ] healthchecks.io gets a ping every ~15 min. Stopping the container triggers an alert email within ~30 min. `freshness.yml` is green.
- [ ] Weekly import workflow ran once manually (`workflow_dispatch`) and correctly **skipped** (hash unchanged).
- [ ] Runbook exists: install, update to a new image, read logs, rotate the DB password, recover after host loss.

**Gate D: dashboard**
- [ ] Rollup backfilled for all collected days. The nightly rollup and publish workflows are green for 3 nights, and `data/` is under budget.
- [ ] One view done properly first (route scorecard), then leaderboard, stop drill-down, trip timeline.
- [ ] Licence line in the footer, verbatim. Methodology page states the prediction-proxy caveat, the on-time window, and how cancellations are counted.

## 8. Human-only tasks (workers can't do these: accounts, secrets, hardware)

| When | Task |
|---|---|
| Before Wave A | `git init`, commit `spec.md` + `docs/`, create the GitHub repo (**public**, which keeps Actions minutes and GHCR free), push `main`. |
| Before Gate A | Create a Neon project plus a `dev` branch. Put the **direct** connection string in a local `backend/.env`. |
| Before Wave C | Get the collector machine ready: it must stay on 24/7, never sleep, use wired ethernet if possible, and keep its clock synced. Tell W4 its OS (Linux, Raspberry Pi OS or Windows). Create a free healthchecks.io check (period 15 min, grace 30 min). Repo secret: `DATABASE_URL` (prod, direct). |
| Before Wave D | Repo → Settings → Pages → Source: GitHub Actions. |

### Neon (set up 2026-12-14)
| Item | Value |
|---|---|
| Project | `bold-frost-63127084` (`ct-reliability-tracker`), org `org-polished-sound-41338396`, free plan |
| Region | `aws-us-west-2` (Oregon) |
| Postgres | **18**: local and CI test containers use `postgres:18` to match |
| Branch `production` | `br-snowy-water-bf3wha3s`: default and primary branch. **Production data only.** Never point tests or experiments at it |
| Database | `neondb`. Neon Auth's `neon_auth` schema exists, but this project doesn't use it; our tables go in `public` |
| Branch limit | 10 (free plan) |
| Branch `dev` | `br-cold-glitter-bfyro1t5`: child of `production`, compute fixed at 0.25 CU. Used for Gates A/B, importer and collector trials. Safe to reset from its parent at any time. Neon's default scale-to-zero applies (the free plan doesn't allow changing the suspend timeout) |

Connection strings are never committed. They live only in a git-ignored `backend/.env` and in GitHub secrets.

## 9. Risk register

| Risk | Likelihood | Mitigation |
|---|---|---|
| DB storage cap (D1) | High | Measure at Gate A, retention config, compact schema, histogram rollups survive raw purge |
| Neon compute over 100 CU-h | Medium | 15-min flush, buffered `fetch_log`, connection closed between flushes; only nightly jobs read the DB (no live API) |
| Home machine outage (power, ISP, OS update reboots, someone shutting it down) | Medium | Auto-start at boot with no login needed, restart on crash, a self-watchdog that exits a hung loop, an alert email via healthchecks.io within 30 min, gaps visible in `fetch_log` and the coverage metric. On Windows, OS update restarts are pinned to a night window. The collector is portable, so a cloud VM from §1 is a same-day fallback |
| RT `trip_id`s don't match static (version skew) | Medium | Unmatched counter in `flush_log`. Importer runs weekly and on hash change. Collector picks the newest version covering the service date |
| Collector OOM on a 1 GB host | Low | Buffer cap with oldest-first drop (logged), no full-schedule load in memory (join happens in SQL), container memory limit 400 MB |
| Static export too big for Pages | Low/Med | 300 MB budget enforced by the export, columnar trip files, `TIMELINE_DAYS` knob |
| Feed format drift | Medium | Schema-validate decoded entities and count rejects per reason in logs and `fetch_log.error` |
| Collector crash loses ≤ 15 min | Accepted | SIGTERM flush (`stop_grace_period: 60s`), gaps visible in `fetch_log` |
