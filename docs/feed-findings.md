# Feed findings (W0 spike)

> **STATUS: PARTIAL. The realtime feed could not be reached from the spike machine.**
> `transitdata.calgary.ca` (208.98.229.53) timed out on TCP 80 and 443 for the whole session (2026-12-13, Sun, ~18:56–19:20 MST), via curl, Python/httpx, `Test-NetConnection`, and the in-app browser. `tracert` stalls at hop 6 (154.11.3.42). Other plain-HTTP hosts (example.com) and `data.calgary.ca` over HTTPS worked from the same machine, so this is upstream or ISP-side, not a local sandbox or proxy problem.
> **Nothing below that depends on the realtime feed has been measured, and nothing has been invented.** Those sections are marked `NOT MEASURED` and listed in the "Still to do" section at the end. Sections 1 (static GTFS) and 2 (storage) are real measurements and do not depend on the feed.
> Every number carries the date it came from. Measured numbers come from the zip downloaded 2026-12-13; extrapolations are labelled **estimate**.

Reproduce everything with `notebooks/spike.py` (see its docstring). Scratch data lives outside the repo in `$SPIKE_DIR`.

## 0. Five numbers that most affect design

| # | Number | Source | Design consequence |
|---|---|---|---|
| 1 | **Weekday = 386,838 scheduled trip-stops (11,464 trips); Sat 262,069; Sun 255,857; 7-day mean 350,343** | static calendar × `stop_times.txt`, zip downloaded 2026-12-13 (measured) | Upper bound for `observation` rows/day. The feed-derived distinct count (task 5) is NOT MEASURED. |
| 2 | **`observation` costs 151.9 B/row** with the plan.md §4 schema (59 MB per weekday) | Postgres 16, one full weekday loaded, `pg_total_relation_size` (measured, fresh, no dead tuples) | 8 raw days = ~640 MB with 1.5× bloat. **Plan schema does not fit 1 GB at any retention ≥ 4 days** (see §2). |
| 3 | **One schedule version of `scheduled_stop_time` = 2,562,711 rows = 318 MB** (PK index alone is 164 MB) | same load, full real zip (measured) | The largest table. Two versions resident = 636 MB. The zip spans two schedule periods ~3 weeks apart, so replacement may be frequent (unverified). Needs compaction or purge-after-switch. |
| 4 | **Per-trip array layout for the schedule = 25.5 MB** (12× smaller), int-key rows = 171 MB | measured, same data | The cheapest fix by far. Recommended in §2. |
| 5 | **Timepoints are only 15.5% of weekday trip-stops** (59,791 of 386,838) | `stop_times.timepoint`, measured | A "timepoints only" observation set is 5 MB/day instead of 30–53 MB/day. Product decision for the lead. |

**Recommendation (S2, §2): do the compaction as migration 0004 at Gate A, and set `RETENTION_DAYS = 10`.** Details and the conditions on that number are in §2.4. It is provisional until the feed-derived observed fraction is measured (every figure assumes 100% of scheduled trip-stops get observed).

## 1. Static GTFS (measured 2026-12-13 Sun)

Downloaded from `https://data.calgary.ca/download/npk7-z3bj/application%2Fzip`. **The URL answers `302 Found` → `https://data.calgary.ca/api/views/npk7-z3bj/files/<uuid>?filename=CT_GTFS.zip`; the importer must follow redirects.** The response sets a session cookie; none was needed.

- Zip: **21,592,837 B**, sha256 `a9f5752221b1999b15ecd876f8b5f24d4a04e3c8c48f275162ce79195fb47ba9`.
- Files and row counts:

| File | Rows | Uncompressed |
|---|---:|---:|
| `agency.txt` | 1 | 145 B |
| `calendar.txt` | 19 | 1.2 KB |
| `calendar_dates.txt` | 16 | 0.6 KB |
| `routes.txt` | 522 | 23 KB |
| `shapes.txt` | 408,211 | 17.7 MB (not needed) |
| `stops.txt` | 6,311 | 459 KB |
| `trips.txt` | 76,368 | 6.1 MB |
| `stop_times.txt` | **2,562,711** | 123 MB |

  There is **no `feed_info.txt`** (so `schedule_version.start_date/end_date` must come from `calendar.txt`, not feed_info).
- `calendar.txt`: `start_date` min **20261130**, `end_date` max **20270314**. `calendar_dates.txt`: 16 rows, 20261225 → 20270215 (8 adds, 8 removes).
- **One zip holds two schedule periods.** Service ids prefixed `2026SE-` run 2026-11-30 → 2026-12-18; `2026DE-` run from 2026-12-21. Both are in the one zip and would be one `schedule_version` under the plan. Roughly 3.5 months of calendar in the zip, so expect a new zip (new `feed_hash`) every few weeks, not quarterly as the spec says. Verify from the weekly import's behaviour.
- **`route_id` is version-specific.** Routes appear twice, e.g. `1-20800` and `1-20803` (suffix = schedule period id; 259 routes carry `-20800`, 259 carry `-20803`, 2+2 others). 522 route rows = 272 distinct `route_short_name`s. **Keying rollups or the leaderboard by `route_id` will split a route's history at every period change.** W5/W6 should aggregate by `route_short_name` (or a stable route key derived from it). Check what `route_id` the RT feed uses (NOT MEASURED).
- 260 routes run on a typical weekday (Mon 2026-12-14). The spec's "264 routes" is a different count of a different thing.
- Route types: 518 × type 3 (bus), 4 × type 0 (LRT).
- `trip_id`, `stop_id`, `stop_code` are all **numeric strings** (e.g. trip `76205426`, stop `7445`), so `bigint`/`int` surrogate keys are trivially possible. `stops.txt` `stop_lat` has leading spaces (`"  51.060931"`): strip before parsing.
- `stop_times.txt` (all 2,562,711 rows):
  - **blank `arrival_time`: 0** (no non-timepoint blanks; every stop has an interpolated time). `departure_time` blanks: 0.
  - **times ≥ 24:00:00: 71,769 rows in 2,762 trips; max hour 28** (so a service day runs to 28:xx).
  - `stop_sequence`: starts at 1 for all 76,368 trips; no duplicate sequences; **contiguous in 76,354 trips, not contiguous in 14**. Do not assume `seq = index`.
  - `timepoint`: 383,106 = 1, 2,179,605 = 0.
  - Stops per trip: mean 33.6, median 32, max 74.
- Scheduled trips per service date (from calendar × trips, measured): weekday 11,464 (Fri 11,474), Sat 7,642, Sun 7,422 (SE period); DE period weekdays 11,303–11,679, weekend 7,829–7,944; trip-stops 377k–387k weekday, 256k–264k weekend. Full per-date list: `spike.py sched_per_day`.

## 2. Storage projection (measured sizes 2026-12-13 on local Postgres 16; row counts from the real zip)

Method (`spike.py storage`, `storage2`, `projection`): created the plan.md §4 tables in Postgres 16 (Docker, port 5433), loaded the **entire real zip** as one `schedule_version` (not a 100k sample), loaded **one full weekday of `observation` rows** (every scheduled trip-stop of Mon 2026-12-14: 386,838 rows) with REAL `trip_id`/`stop_id`/`route_id` strings and synthetic times/delays (row size depends on column widths, not values), then read `pg_total_relation_size` (heap + indexes + TOAST). Local Postgres page layout equals Neon's; Neon's own storage accounting (WAL/history retention) is **not** measured and is a risk (see 2.5).

### 2.1 Measured table sizes

| Table | Rows | Total MB | Heap | Index | B/row |
|---|---:|---:|---:|---:|---:|
| `scheduled_stop_time` (1 full zip) | 2,562,711 | **318.5** | 154.7 | 163.7 | 124.3 |
| `trip` | 76,368 | 10.1 | 7.6 | 2.5 | 132.8 |
| `stop` / `route` / `service_day` | 6,311 / 522 / 274 | 0.85 / 0.12 / 0.10 | | | |
| `observation` (1 weekday, fresh) | 386,838 | **58.8** | 42.5 | 16.3 | **151.9** |
| `route_daily_rollup` (260 routes × 6 bands, **upper bound**) | 1,560 | 0.61 | 0.48 | 0.09 | 388.6 |
| `stop_hour_profile` (6,205 stops × 2 × 23 h, **upper bound**) | 285,430 | 55.4 | 40.8 | 14.6 | 194.1 |
| `fetch_log` (1,440 rows = 1 day at 60 s) | 1,440 | 0.19 | | | 130.8 |
| `flush_log` (96 rows = 1 day at 15 min) | 96 | 0.07 | | | tiny table, mostly page overhead |

The whole spike database (zip + 1 day obs + profile/rollup) was 653 MB with 2 days of `observation`.

### 2.2 Update bloat on `observation` (the upsert pattern)

Every flush upserts rows already present, and every UPDATE leaves a dead tuple until vacuum. Measured on the 386,838-row day, updating every row once per pass, **autovacuum disabled** (worst case):

| State | Total MB | B/row |
|---|---:|---:|
| fresh (fillfactor 100) | 58.8 | 151.9 |
| after 1 / 2 / 3 / 4 full-table update passes | 115.9 / 158.1 / 200.4 / **242.6** | 299 / 409 / 518 / 627 |
| after plain `VACUUM` | 242.7 (space is reusable, file not shrunk) | |
| fillfactor 80, 4 passes, no vacuum | 192.5 | 497.6 |
| HOT updates: fillfactor 100 / 80 | 110 of 1.55M / 754k of 1.55M | |

So with fillfactor 100 **HOT updates almost never happen** (pages are full), both heap and PK index grow on every update. fillfactor 80 gets ~49% HOT. The real pattern updates only rows currently in the feed's horizon, and Neon runs autovacuum, so the real steady-state factor is somewhere between 1.0 and the worst case above. **I use 1.5× as a planning figure; that is an estimate, not a measurement.** Recommendation: `create table observation ... with (fillfactor = 80, autovacuum_vacuum_scale_factor = 0.05)`, and verify the real factor at Gate B with `pg_total_relation_size` after 24 h.

### 2.3 Compaction variants (measured, same weekday)

| Variant | Rows | Total MB | B/row |
|---|---:|---:|---:|
| **S0** plan.md §4 `observation` as written | 386,838 | 58.8 | 151.9 |
| S1: int surrogate `trip_idx`/`stop_idx`, keep all timestamps | 386,838 | 41.9 | 108.2 |
| **S2: `(service_date, trip_idx int, stop_sequence smallint, delay_secs int, stop_rel smallint, n_updates smallint, lead_secs smallint)`**; scheduled/observed times, stop_id, route_id, version_id derived by join | 386,838 | **32.6** | **84.2** |
| S3: S2 restricted to timepoints (incl. first/last stop) | 59,791 | 5.5 | 91.2 |

| Schedule layout | Rows | Total MB |
|---|---:|---:|
| plan.md `scheduled_stop_time` (text keys) | 2,562,711 | 318.5 |
| int surrogate keys, one row per trip-stop | 2,562,711 | 171.1 |
| **one row per trip, `stop_idx smallint[]` + `arrival_secs int[]`** | 76,368 | **25.5** |

(`unnest` on read; the collector's join is per-trip so this is cheap. Cost: the schedule is no longer plain-SQL-queryable per stop without `unnest`.)

### 2.4 Projection and recommended `RETENTION_DAYS`

Inputs: 7-day mean of 350,343 trip-stops/day assuming **100% of scheduled trip-stops are observed (upper bound; the real fraction is NOT MEASURED)**, bloat ×1.5 (**estimate**), budget = 70% of 1000 MB = **700 MB**, `stop_hour_profile` 55 MB, `fetch_log` 30 days rolling 6 MB, route rollups at the measured upper-bound 0.61 MB/day. Raw `observation` MB (with bloat) + one schedule version + fixed items; "+1y rollups" adds 223 MB. Generated by `spike.py projection`.

| Raw days | S0 plan §4 (1 ver.) | S0 (2 vers.) | S1 int keys | S2 compact + arrays | S3 timepoints only |
|---:|---:|---:|---:|---:|---:|
| 7 | 950 | 1,279 | 641 | **408** | 150 |
| 8 | 1,029 | 1,359 | 698 | **452** | 157 |
| 14 | 1,508 | 1,838 | 1,039 | 717 | 202 |
| 30 | 2,786 | 3,115 | 1,949 | 1,425 | 321 |
| 60 | 5,180 | 5,510 | 3,655 | 2,753 | 544 |
| 90 | 7,575 | 7,905 | 5,361 | 4,080 | 766 |
| *+ 1 year of rollups* | *+223* | | *+223* | *+223* | *+223* |

Max raw days under 700 MB: **S0: 3.9 days at launch, 1.1 after a year of rollups. S1: 8.0 / 4.1. S2: 13.6 / 8.6. S3: 81 / 51.**

**Plain answer: the plan.md §4 schema cannot hold even the 8 days the export needs (7-day `TIMELINE_DAYS` + 1), at any retention, under 1 GB.** Nothing at 14/30/60/90 raw days fits for S0, S1 or S2 either.

Recommendation, to be confirmed once the observed fraction is measured:
1. Open migration `0004` at Gate A to adopt **S2**: surrogate int `trip_idx` (add a serial `trip_idx` to `trip`), `smallint` stop_sequence, drop the derivable timestamp/text columns from `observation`, store the schedule one row per trip with arrays. This changes the §4 contract for `observation`, `scheduled_stop_time` and everything that reads them (W2, W3, W5, W6), so decide it **before** W2/W3 start.
2. **`RETENTION_DAYS = 10`** under S2: 10 days ≈ 442 MB observation + 98 MB fixed = 540 MB at launch. With the upper-bound rollup growth (0.61 MB/day) it crosses 700 MB after ~260 days; with `delay_hist smallint[]` and no empty band rows (estimate: ≈ half) it stays under 700 MB for the full first year. 10 is ≥ `TIMELINE_DAYS` + 1 = 8. If the feed-derived observed fraction comes out well below 1.0, this can go up proportionally (re-run `spike.py projection <obs_fraction>`).
3. If the lead wants longer raw retention or more headroom, **S3** (timepoints + first + last stop only, 15.5% of rows) allows ~30–50 days. That is a product decision: it loses mid-route stop detail for the drill-down.
4. Purge old schedule versions' stop times once no live service date needs them: `observation` already stores its own scheduled/observed values, so an old version is only needed for the join. Without this S0 pays 636 MB for two versions.

### 2.5 Caveats on the projection

- **Observed fraction unknown.** If the feed carries only ~90% of scheduled trip-stops (cancelled, unmatched, or past the feed's look-ahead) every figure scales down by that factor; if it carries ADDED trips it goes slightly up.
- Bloat ×1.5 is an estimate. The measured worst case is ×4.1 (no vacuum at all).
- Neon bills storage as logical size plus branch history; the free plan's history window is **not** measured here and heavy UPDATE traffic produces WAL. Confirm in the Neon console at Gate B.
- `route_daily_rollup` 0.61 MB/day assumes every route has all six bands every day, and `int[42]` costs 168 B per row; both are upper bounds.

## Feed availability (retry log)

| Time (UTC, 2026-12-14) | Network | Result |
|---|---|---|
| 00:56–01:09 | home (Telus) | TCP 80/443 timeout (curl, httpx, Test-NetConnection, in-app browser); `tracert` dies at hop 6 (154.11.3.42) |
| 01:21–01:31 | home, then hotspot | HTTP 502 `Connection timed out` (219 B) on every 2-minute probe (01:23, 01:25, 01:27, 01:29, 01:31) |
| ~01:31 onward | iPhone hotspot (172.20.10.2) | TCP to 208.98.229.53:80 connects; edge returns 502 (01:32:58 confirmed with headers) |

Interpretation (corrected): the 502 is **not** a local proxy. A raw socket request to 208.98.229.53:80 returns the same body, it is the default error page of the City's own front-end proxy (`HTTP/1.1 502 Connection timed out`, `Cache-Control: no-store`, `Content-Type: text/html`, 219 B, no `Server` header), and `example.com` over plain HTTP returns 200 with no `Via`. From home the connection never reached the edge (TCP timeouts); from the hotspot the edge is reachable but its backend for `/ctransit/tripupdates.pb` times out. That is an upstream outage (spec pitfall #5). The phone confirmed the feed worked over cellular earlier, so the outage may be intermittent. A raw 502 body is saved as `backend/tests/fixtures/rt/error_502_edge.html` so the collector tests can check it is logged as a failed fetch and never decoded.

The user's iPhone on cellular (independent of the PC) was also tested around 01:40 UTC and returned the same "Connection timed out" page, confirming an upstream backend outage (not our network). An earlier cellular check, reported by the lead before this, had worked, so the outage is intermittent or began between the two checks.

Probe job summary (90 probes, every ~2 min, 01:23–04:36 UTC): 37 × HTTP 502 from the City edge (01:23–02:37), then 53 × no connection (code 000, 02:39–04:36), consistent with the PC having left the hotspot for the home network, whose route to the host times out (see first row). No HTTP 200 was ever received; no snapshots were captured; total bytes downloaded from the feed: 0 (only 219-byte 502 bodies).

Captures made over the metered hotspot will be labelled as such here, with total bytes downloaded.

## 3. Realtime feed: NOT MEASURED (blocked, see status above)

Required by the task and still to do once the host is reachable. Nothing here has been observed:

- [ ] Header (`gtfs_realtime_version`, `incrementality`, `timestamp`, age), HTTP headers, ETag/Last-Modified, 304 behaviour
- [ ] ≥ 10 hand-computed delays (route, trip_id, stop, scheduled, predicted, delay_secs)
- [ ] Entities / `stop_time_update`s / trips per snapshot
- [ ] Field presence rates (`start_date`, `start_time`, `route_id`, `direction_id`, `stop_sequence`, `stop_id`, `arrival.time/.delay/.uncertainty`, `departure.*`)
- [ ] Trip and stop `schedule_relationship` distribution
- [ ] Match rate vs `trips.txt` / `stop_times.txt` (including whether RT `route_id` carries the `-20803`-style suffix)
- [ ] Do passed stops stay in the feed; prediction movement across snapshots
- [ ] Future trips and how far ahead
- [ ] Header timestamp cadence and duplicate rate at 60 s polling
- [ ] `vehiclepositions.pb` / `alerts.pb` existence
- [ ] Distinct trip-stops/day from a ≥ 30 min window, the "~100×" dedup ratio, `obs_fraction`
- [ ] Fixtures `backend/tests/fixtures/rt/*.pb` and `gtfs-mini/` (need real snapshots to select trips)

Note: the sample day is a **Sunday** (2026-12-13), not a weekday as the brief asks; weekday scaling is by the static calendar (§1).

## 4. Environment notes for later workers (measured/observed on the spike machine)

- No system Python on this Windows machine. `uv python install 3.12` printed `Missing expected target directory for Python minor version link` for the default install dir; setting `UV_PYTHON_INSTALL_DIR=C:\Users\PROMETHEUS\uv-pythons` worked.
- **Windows needs the `tzdata` package** for `zoneinfo.ZoneInfo("America/Edmonton")` (`ZoneInfoNotFoundError` without it). W1 must put `tzdata` in `pyproject.toml` dependencies, at least for Windows (`tzdata; sys_platform == "win32"`), because the collector may run natively on Windows (plan §1).
- Throwaway deps used: `gtfs-realtime-bindings`, `httpx`, `polars`, `tzdata`, `psycopg[binary]`.
