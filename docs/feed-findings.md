# Feed findings (W0 spike): Edmonton Transit Service

Agency switched from Calgary to ETS on 2026-12-14 (plan D8); this document is the Edmonton re-measurement. The Calgary outage timeline is in Appendix A.

**How to read the numbers.** Everything is **measured** unless labelled *estimate*. The RT capture is **one Monday evening: 2026-12-14, 00:09–00:54 UTC on 2026-12-15 = 18:09–18:54 local (PM peak into evening)**, 90 polls at 30 s. It covers 45 minutes of a single weekday and no after-midnight or morning period, so every "per day" figure that comes from RT is an extrapolation and says so. Static GTFS is the zip downloaded 2026-12-14 (feed_version `261126_1307`). Reproduce with `notebooks/spike.py` (see its docstring); scratch data lives outside the repo.

**What is and isn't in git.** Committed: `notebooks/spike.py`, this document, 3 RT snapshots, `gtfs-mini`, the 502 body. **Not in git (scratch, `$SPIKE_DIR`, so not independently re-checkable from the repo):** the 90 polled snapshots behind §0, §3 and §5; the full Edmonton zip (pinned only by its sha256 `7705458b...deb0a`, feed_version `261126_1307`; the live URL serves newer versions); the Docker/Postgres sizing runs behind §6 (re-runnable with `spike.py s2` against any Postgres 16 given the zip). The delay-table snapshot `20261215T003839_1797295105.pb` (§3.5) is **not committed**, and 4 of its 14 trips (`34223808`, `34221984`, `34219394`, `34223508`) are not in `gtfs-mini` (the committed snapshots are from 00:13–00:14 UTC).

## 0. Numbers that most affect design

| # | Number | Measured how | Consequence |
|---|---|---|---|
| 1 | **Scheduled trip-stops per service day: weekday 400,441 (12,840 trips), Sat 248,979 (7,175), Sun 211,606 (5,984); mean of the week 351,740.** The feed yields **95.6%** of them, **measured in one window only: Monday 2026-12-14 18:09–18:54 local (PM peak)**. | static × calendar_dates (`sched_per_day`); RT vs static for the poll window (`obsfrac`, trip-stops scheduled inside 18:09–18:54 on 2026-12-14) | `observation` ≈ 334k rows/day average (*estimate*: 0.95 × 351,740, so it inherits the single-window basis; Gate B re-measures it). 7.9% of trips with a stop in the window never appear in RT at all. |
| 2 | **The prediction is in `departure`, not `arrival`.** 97.4% of stop updates carry `departure.time`, only 2.2% carry `arrival` (always the **last** stop of the trip). Every `time` comes with the feed's own `scheduled_time`. | field presence over 90 snapshots, 2,565,438 stop updates | Collector uses `departure.time` (arrival only when departure is absent, i.e. the final stop). See §4 Q1. |
| 3 | **10–11% of trip updates have no `trip_id`/`start_date`/`route_id` on the trip descriptor**: the identity is in the experimental `trip.modified_trip.{affected_trip_id,start_date,start_time}`. And the **same trip appears in several entities** per snapshot (74 trip keys of ~770 in the last snapshot; entity ids are not unique). | presence + duplicate scan | The decoder must resolve `trip_id` from `modified_trip` and dedupe per `(start_date, trip_id)` within a snapshot. See §3.4. |
| 4 | **Dedup ratio: 68.6× measured over the 44.5 min window at 30 s polling (34× at 60 s); ~120× is the steady-state *estimate* for a full day at 60 s.** | 2,565,438 stop updates ÷ 37,386 distinct `(start_date, trip_id, stop_sequence)` | The "~100×" resume number is defensible. The in-window figure is biased low (keys enter and leave the window). See §5. |
| 5 | **Storage under plan §4a S2: observation 85.4 B/row (34.2 MB per weekday), one schedule version 72.7 MB.** `RETENTION_DAYS = 10` holds under 70% of 1 GB at launch (565 MB) and is the right value; 14 does not (736 MB). | Postgres 16 in Docker, real zip, one real weekday, `pg_total_relation_size` | See §6. |
| 6 | Feed is **~0.9–1.1 MB per snapshot, no gzip, refreshes every 30 s**; 60 s polling downloads ≈ 1.3–1.6 GB/day (*estimate*). | 90 polls = 88.6 MB total; `Content-Length`; `Accept-Encoding: gzip` ignored | Fine on home internet, matters on a metered link. |

## 1. Fetch and decode (task 1)

`GET https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/TripUpdate/TripUpdates.pb`, UA `ct-reliability-tracker/0.1`, 20 s timeout. Measured 2026-12-15 00:09:03 UTC (Mon 18:09 local):

- `HTTP 200`, `content-type: application/protocol-buffer`, 1,095,581 B, served via Cloudflare (`server: cloudflare`, `cf-cache-status: DYNAMIC`), ASP.NET origin. **No `Content-Encoding`** even with `Accept-Encoding: gzip`.
- Header: `gtfs_realtime_version: 2.0`, `incrementality: FULL_DATASET` (all 90 snapshots), `timestamp` 1797293334 = 2026-12-15 00:08:54 UTC = Mon 2026-12-14 18:08:54 local (UTC−6), **age 10 s** at fetch.
- **`ETag` and `Last-Modified` are sent** (`last-modified` = the header timestamp to the second). A conditional GET with `If-None-Match` + `If-Modified-Since` returned **304 with an empty body**. A bogus `If-Modified-Since` in 2037 returned 200 (the server compares the validators exactly), so conditional GET is usable but, since the content changes every 30 s, it only saves bandwidth when a poll lands inside the same 30 s refresh.
- Fetch latency p50 311 ms, max 487 ms. 90/90 polls returned 200.
- A `__cf_bm` Cloudflare cookie is set; it is not needed.
- **Time zone note:** Python's `zoneinfo` (via the `tzdata` package) (tzdata 2026f) resolves `America/Edmonton` in December 2026 as **permanent UTC−6** (the same tzdata still gives UTC−7 for January 2026, so the offset changed during 2026). Computed scheduled timestamps agree with the feed's own `scheduled_time` (§3.5), so the `timeutil` rule is consistent with the agency, but don't hard-code −7.

## 2. Static GTFS (task 2; downloaded 2026-12-14)

`https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/GTFS/gtfs.zip`: **no redirect** (direct 200), **19,126,885 B**, sha256 `7705458bfcce8392a87acc71005721205cb5f148ce2bc1593d2ebd8b73cdeb0a`.

| File | Rows | Note |
|---|---:|---|
| `agency.txt` | 7 | **seven agencies** (ETS = 1; St. Albert Transit = 2; others) in one feed |
| `routes.txt` | 240 | 237 bus, 3 LRT/tram; 184 belong to agency 1 |
| `trips.txt` | 96,062 | |
| `stop_times.txt` | **3,147,890** | 180 MB uncompressed |
| `stops.txt` | 6,848 | `location_type`: 0 = 6,638, 1 = 58, 2 = 110, 3 = 42 |
| `calendar_dates.txt` | 13,733 | **there is no `calendar.txt`** |
| `feed_info.txt` | 1 | `feed_start_date 20261126`, `feed_end_date 20270206`, `feed_version 261126_1307` |
| `shapes.txt`, `stop_areas`, `transfers`, `trip_pattern`, `fare_*`, `pathways`, `levels`, `areas`, `attributions` | | not needed; `trip_pattern.txt` is a non-standard file |

- **Service is defined by `calendar_dates.txt` only**: 13,733 rows, all `exception_type = 1`, covering 2026-11-26 → 2027-02-06 across **1,738 distinct `service_id`s** (e.g. `Blocking-Weekday-4-SCT-WIN26-1111100`, `DX-106-Weekday-2-26-12-1111100`). The importer must expand `calendar_dates` adds when `calendar.txt` is absent. A zip covers ~10 weeks and `feed_info` gives start/end, which a Calgary-style `calendar.txt` range did not.
- Blank `arrival_time`: **0** (also 0 blank `departure_time`).
- Times ≥ 24:00:00: **90,831 rows in 2,603 trips, max hour 28**.
- `stop_sequence`: starts at 1 in all 96,062 trips, **contiguous in all 96,062, 0 duplicates within a trip** (W2's duplicate rejection will not trigger on this feed).
- `timepoint = 1`: 390,100 rows (12.4%); on a weekday 51,978 of 400,441 trip-stops (13.0%).
- Stops per trip: mean 32.8, median 30, max 79.
- **41 stops have a blank `stop_name`** (the plan's `stop.name text not null` will reject them: coalesce to `''`/`stop_id`). `stop_lat` has leading spaces (`"  53.571965"`): strip before parsing.
- **`route_id` is stable and has no period suffix** (`001A`, `500X`, `23R`...); `route_id == route_short_name` for 232 of 240 routes (exceptions are the other agencies' routes). The Calgary `-20800`/`-20803` suffix problem does not exist here. `route_short_name` is still the safe grouping key (§4 Q3). RT `route_id` equals static `trips.route_id` for 662 of 663 checked trips.
- **Scheduled trips per service date** (calendar_dates expansion × trips; `spike.py sched_per_day`):

| Date | Trips | Trip-stops |
|---|---:|---:|
| Mon–Thu 2026-12-14..17 | 12,840 / 12,840 / 12,839 / 12,836 | ~400.3k |
| Fri 2026-12-18 | 12,822 | 400,011 |
| Sat 2026-12-19 / Sun 2026-12-20 | 7,175 / 5,984 | 248,979 / 211,606 |
| Mon–Thu 2026-12-21..24 (holiday period) | 11,603 | 368,020 |
| Fri 2026-12-25 | 3,027 | 107,676 |
| Mon–Fri 2027-01-04.. | ~12,855 | ~400.5k |

## 3. Realtime feed characterisation (task 4; 90 snapshots, 2026-12-14 18:09–18:54 local, Mon PM peak)

### 3.1 Volume
- Entities (= trip updates) per snapshot: min 762 / mean 861 / max 975 (falls through the window as the peak ends). Trips per snapshot: same (one trip update per entity). `stop_time_update`s per snapshot: **min 26,446 / mean 28,505 / max 31,084**. Distinct trips seen in the window: 1,211.
- All entities are `trip_update` (no vehicle or alert entities in this file).

### 3.2 Field presence (90 snapshots: 77,446 trip updates, 2,565,438 stop updates)

| Field | Present | Share | Note |
|---|---:|---:|---|
| `trip.trip_id` | 68,725 | 88.7% | the other 11.3% use `modified_trip` |
| `trip.start_date` / `start_time` / `route_id` | 68,725 | 88.7% | same set |
| `trip.modified_trip.{affected_trip_id,start_date,start_time}` | 8,721 | 11.3% | after resolving, **trip_id, start_date, start_time are 100%**; `route_id` is not carried on these (take it from static) |
| `trip.direction_id` | 50,683 | 65.4% | values: 1 (23,652), **5–12 (garbage: 6, 7, 8, ...)**; never 0. Don't use it. |
| `trip_update.vehicle` | 72,665 | 93.8% | |
| `trip_update.timestamp` | 77,446 | 100% | |
| `trip_update.delay` | 0 | 0% | |
| `stu.stop_sequence` / `stu.stop_id` | 2,565,438 | 100% | |
| `stu.departure` | 2,498,229 | 97.4% | `.time` and `.scheduled_time` 100% of these; `.delay` 69.3% of them |
| `stu.arrival` | 57,215 | 2.2% | `.time` 100%, `.scheduled_time` 100%, `.delay` 81.4% of them; **always the last stop of the entity** (520 of 521 in the last snapshot) |
| `*.uncertainty` | 0 | 0% | never sent |
| `stu` with neither side | 17,309 | 0.67% | exactly the SKIPPED stops |

`delay == time − scheduled_time` held in 18,208 of 18,289 stop events that carry all three (99.6%). Since `time` and `scheduled_time` are always present, **delay is derivable for 100% of non-skipped stops**; `delay` alone covers only ~70%.

### 3.3 Schedule relationship (counts are trip-updates / stop-updates summed over 90 snapshots)
- Trip: SCHEDULED 77,227 · **ADDED 98 · DUPLICATED 98** (value 6, new in the spec) · **CANCELED 23**. No UNSCHEDULED/DELETED seen. At any instant ~1 canceled trip, ~1–2 ADDED, ~1 DUPLICATED.
- Stop: SCHEDULED 2,548,129 · **SKIPPED 17,309 (0.67%, ~150–224 per snapshot)** · NO_DATA 0. A SKIPPED stop has no `arrival`/`departure` at all.
- ADDED trips (e.g. trip `34225819`, route `703`) have `trip_id` and `start_date` but carry `direction_id: 6`; they are **not** necessarily absent from static `trips.txt`.

### 3.4 Duplicate and modified entities (new finding)
- In the last snapshot **74 trip keys `(trip_id, start_date, start_time)` appear in more than one entity** (107 extra entities); **entity `id` is not unique** (it equals the trip id, repeated). Pairs are typically one `trip_id` entity plus one `modified_trip` entity, sometimes two of one kind.
- Of 107 duplicate pairs, **71 have identical predictions on their common stops, 23 cover a different `stop_sequence` set**. Example: trip 34219982 appears with `seq 53..72` (20 stops) twice and again with `seq 1..72` (72 stops).
- For `modified_trip` entities, **570 of ~4,430 stop updates (13%) have a `stop_id` that differs from static `stop_times` at that `(trip_id, stop_sequence)`** (stop sequences of a modified trip don't follow the static pattern). Joining on `(trip_id, stop_sequence)` alone would attach wrong scheduled times to them; the collector should also require `stop_id` to match, or use the feed's `scheduled_time`.
- Recommendation for W3: resolve the trip key, **merge entities per `(start_date, trip_id)` and per `stop_sequence`, last snapshot wins; for conflicts between duplicate entities within one snapshot prefer the plain `trip_id` entity**, and count `modified_trip` entities and stop_id mismatches as separate reject reasons.

### 3.5 Delay table (task 3): 14 real delays, computed by hand
Snapshot `20261215T003839_1797295105.pb` (header 2026-12-15 00:38:25 UTC = Mon 18:38:25 local). Scheduled = `local noon on trip.start_date − 12 h + stop_times.arrival_secs`, America/Edmonton; predicted = `departure.time` (`dep.time`); delay = predicted − scheduled. One row per trip, first stop with a joinable prediction. **Rows marked † are already-passed stops** (predicted time earlier than the snapshot header 18:38:25): 008, both 056, 001B and 112. Trips `34223808`, `34221984`, `34219394`, `34223508` are not in `gtfs-mini`.

| route | trip_id | seq | stop | scheduled (local) | predicted (local) | delay_secs |
|---|---|---:|---|---|---|---:|
| 729 | 34368718 | 1 | 4801 | 18:38:00 | 18:42:18 | +258 |
| 008† | 34220681 | 34 | 1223 | 18:27:00 | 18:26:31 | −29 |
| 056† | 34221755 | 2 | 5186 | 18:28:00 | 18:25:52 | −128 |
| 500X | 34223808 | 1 | 3713 | 19:51:00 | 19:51:30 | +30 |
| 056† | 34221752 | 34 | 4582 | 18:24:00 | 18:25:30 | +90 |
| 004 | 34219994 | 1 | 2306 | 19:37:00 | 19:37:17 | +17 |
| 103 | 34221962 | 1 | 1106 | 18:47:00 | 18:47:00 | 0 |
| 103 | 34221984 | 1 | 6315 | 19:45:00 | 19:45:36 | +36 |
| 001B† | 34219358 | 5 | 11372 | 18:37:00 | 18:38:15 | +75 |
| 001A | 34219394 | 1 | 2301 | 19:08:00 | 19:08:26 | +26 |
| 121 | 34223445 | 6 | 77695 | 18:27:00 | 18:39:00 | +720 |
| 121 | 34223508 | 1 | 7106 | 18:59:00 | 18:59:41 | +41 |
| 112† | 34222677 | 19 | 6166 | 18:31:00 | 18:33:40 | +160 |
| 122 | 34223546 | 1 | 6304 | 18:43:00 | 18:43:50 | +50 |

All plausible (−2 to +12 minutes). **The join is validated against the feed itself:** in the last snapshot my scheduled timestamp equals the feed's `scheduled_time` for **25,523 of 26,408 checked stops (96.6%)**; the 885 mismatches are the `modified_trip` stop_id mismatches above plus ~93 plain-trip stops that differ by 5 minutes (schedule changed after the zip, *not investigated further*).

### 3.6 Match rates (90 snapshots)
- RT trip ids found in `trips.txt`: **1,204 of 1,211 = 99.42%**. The 7 absent (`34135967`, `34135968`, `34635964`, `34636229`, `34636406`, `34636540`, `34636558`) are SCHEDULED, not ADDED, so they are real unmatched trips (probably newer than the zip or other agencies).
- RT `(trip_id, stop_sequence)` found in `stop_times.txt`: **37,282 of 37,386 = 99.72%**.
- RT trips present in the static schedule for the **service date**: all but those 7.

### 3.7 Do passed stops stay in the feed? (task 4; 3 trips followed over 90 snapshots)
**Partially: a passed stop lingers with a recomputed time, then disappears.** Following trip 34220456 (35 stops) at 3 min steps: stops `seq 1..35` stay until the first stop's predicted 18:31:44 passes; at the 18:32:54 snapshot `seq 1` is gone (`2..35`); at 18:35:55 six stops have a predicted time before the header; at 18:41:55 the list is `14..35`, and so on. Over a sample of every 3rd snapshot (856,817 stop updates), **8.7% carry a time earlier than the snapshot header; their age is p50 5 min, p90 20 min, p99 2.0 h, max 6.9 h**. SKIPPED stops never have a time.
Consequence: a trip-stop's last prediction before the vehicle reached it is *not* guaranteed to be the last one the collector sees, because the same stop keeps appearing for ~5–20 min after passing with a time that may now be the observed passing time. That is arguably a better proxy for actual arrival, but it breaks the plan's "last prediction before arrival" assumption (and D6's `last_seen`). Gate B should measure whether post-pass updates change the stored delay.

### 3.8 Prediction movement
For 36,100 trip-stops seen in ≥ 5 snapshots, `max − min` of the predicted time over the window is **p50 104 s, p90 382 s, max 7,589 s**.

### 3.9 Future trips and look-ahead
Predicted time minus snapshot header: p1 −17 min, p50 +39 min, p99 **+8.2 h**, max **+9.4 h**; oldest retained −6.9 h. In the last snapshot 435 of 766 trips (57%) had not started; start-time minus header p50 +7 min, p90 +89 min, max +7.7 h. So the feed lists whole upcoming trips up to ~9 h ahead; the dedup window per trip-stop is long.

### 3.10 Header cadence
Header timestamps over 90 polls at ~30 s: **90 distinct, 0 duplicates; steps {30 s: 88, 31 s: 1}**. The feed refreshes exactly every 30 s, so at 60 s polling every poll is new (0% duplicates expected) and every other snapshot is skipped by construction. `Last-Modified` equals the header timestamp.

### 3.11 Other files at the same host (confirmed by request, 2026-12-15)
- `…/TMGTFSRealTimeWebService/Alert/Alerts.pb` → **200**, 4,936 B, decodes as a FeedMessage (10 entities).
- `…/TMGTFSRealTimeWebService/Vehicle/VehiclePositions.pb` → **200**, 32,797 B, `application/protocol-buffer` (body not decoded).
- `VehiclePosition/VehiclePositions.pb`, `VehiclePositions/VehiclePositions.pb`, `Alerts/Alerts.pb`, `ServiceAlerts/Alerts.pb` → 404. Only the two paths above were confirmed.

## 4. Questions from the lead

1. **Arrival vs departure.** Departure carries the prediction (97.4% of stop updates; arrival 2.2%, only on the final stop). Every `time` is accompanied by the feed's `scheduled_time`, so `delay = time − scheduled_time`, derivable everywhere; `delay` itself is present on only 69% of departures and 81% of arrivals. **Collector rule:** `pred = departure.time if present else arrival.time`; `delay_secs = pred − (static scheduled via trip_schedule)` (keeps the plan's version-pinned join), and cross-check against `scheduled_time`, counting disagreement. Never read `arrival` alone: it would lose 97% of stops.
2. **Trips missing `start_date`.** 11.3% of trip updates (8,721 of 77,446; ~93–100 entities per snapshot) have no `trip.start_date`/`trip_id`/`route_id`/`start_time` on the descriptor. All of them are `modified_trip` entities and carry `affected_trip_id`, `start_date`, `start_time` there (100% resolved). Fallback for a truly absent `start_date` was never needed in this sample.
3. **`route_id` stability.** No suffix; `route_id` is the public route code (`001A`, `500X`). Within the zip, service_ids carry period markers (`WIN26`, `FAL26`) but routes do not. **Cannot confirm across a real schedule-period change** with one zip; keying rollups on `route_short_name` (what plan §4a does) is still the safe choice. Seven agencies share the static feed (ETS = agency 1), so `route_short_name` is only guaranteed unique within an agency.
4. **Blank and after-midnight times.** Blank `arrival_time`/`departure_time`: 0 of 3,147,890. ≥ 24:00:00: 90,831 rows / 2,603 trips (max 28:xx). **The 45 min capture contains no after-midnight trip** (captured at 18:09–18:54), so W3 must build one synthetically from a static trip with `arrival_time ≥ 24:00:00` (two are included in `gtfs-mini`).
5. **Trips per day:** weekday 12,840 (400,441 trip-stops), Sat 7,175 (248,979), Sun 5,984 (211,606); see §2.
6. **Duplicate `stop_sequence` within a trip:** none (0 of 96,062). `stop_sequence` is also contiguous everywhere.

## 5. Dedup ratio ("~100×")

- **Measured in the window:** 90 snapshots × ~28.5k stop updates = **2,565,438 stop_time_updates**; distinct `(start_date, trip_id, stop_sequence)` = **37,386** → **68.6×** at 30 s polling; at 60 s polling (every other snapshot) ≈ 1.28M / 37.4k ≈ **34×**. Biased low: a 44.5 min window only sees each trip-stop part of the time it is in the feed (up to ~9 h ahead).
- **Full-day estimate (60 s polling):** 1,440 polls × ~28.5k stop updates per snapshot (peak value; off-peak is smaller) ≈ 41M stop updates/day ÷ ~334k distinct trip-stops/day ≈ **~120×** as an upper figure; a plausible daily-average snapshot of ~15–20k gives **65–85×**. Quotable as "roughly 100×" with that range; Gate B's `flush_log` should replace it.

## 6. Storage projection (task 5) under plan §4a S2, Edmonton

Method (`spike.py s2`, `projection`, `obsfrac`): local Postgres 16 (Docker, port 5433, schema `spike3`) with the **§4a** definitions; the **entire real Edmonton zip** loaded (96,062 trips, 3,147,890 stop-time slots as `trip_schedule` arrays, 6,848 stops, 13,733 service days), plus **one full real weekday of `observation`** (all 400,441 trip-stops of Tue 2026-12-15) with real `trip_idx` values and synthetic delays (row width does not depend on values). Sizes are `pg_total_relation_size` (heap + indexes). Neon's own accounting (WAL, branch history) is not measured.

### 6.1 Measured sizes

| Table | Rows | Total MB | Heap | Index | B/row |
|---|---:|---:|---:|---:|---:|
| `trip_schedule` (int[] ×3 per trip) | 96,062 | **52.09** | 48.82 | 3.23 | 542 |
| `trip` (with `trip_idx`) | 96,062 | 16.81 | 10.29 | 6.49 | 175 |
| `stop` / `service_day` | 6,848 / 13,733 | 1.24 / 2.44 | | | |
| **one schedule version** (these four + route) | | **≈ 72.7** | | | |
| `observation` §4a, 1 weekday, fresh | 400,441 | **34.20** | 21.36 | 12.81 | **85.4** |
| `observation`, 4 full update passes, no vacuum, fillfactor 100 | 400,441 | 131.0 | 104.5 | 26.5 | 327 (3.8×) |
| same, fillfactor 80 (fresh 38.9 MB = 97.2 B/row) → after 4 passes | 400,441 | 104.5 | 79.1 | 25.3 | 261 (2.7× of its fresh size) |
| `observation`, timepoints only (51,978 rows) | 51,978 | 4.70 | 3.01 | 1.66 | 90.5 |
| `route_daily_rollup` (every `route_short_name` × 6 bands = 1,428 rows, **upper bound**, `smallint[42]`) | 1,428 | 0.45 | 0.33 | 0.09 | 316 |
| `fetch_log` (1 day @ 60 s) | 1,440 | 0.20 | | | 137 |

HOT updates: fillfactor 100 → 194 of 1.60M; fillfactor 80 → 516,911 of 1.20M (43%). Bloat above is the no-autovacuum worst case; I plan with **×1.5 (*estimate*)**.

### 6.2 Projection
Inputs: 351,740 scheduled trip-stops/day (mean of Mon 2026-12-14..Sun 2026-12-20) × **0.95 observed fraction (measured in the poll window)** = 334k/day (weekday 380k, Sat 237k, Sun 201k); bloat ×1.5 (*estimate*); budget = 70% of 1000 MB = **700 MB**; one schedule version 72.7 MB; `stop_hour_profile` 58 MB (*estimate*, Calgary row width × Edmonton stop count); `fetch_log` 30 d rolling 6 MB; rollups 0.45 MB/day (upper bound). Generated by `spike.py projection`.

| Raw days | observation MB (S2, ff100, bloat 1.5) | + 1 version & fixed | + 2 versions | + 1 year of rollups |
|---:|---:|---:|---:|---:|
| 7 | 300 | 436 | 509 | 601 |
| 8 | 342 | 479 | 552 | 643 |
| **10** | **428** | **565** | 637 | 729 |
| 14 | 599 | 736 | 809 | 900 |
| 21 | 899 | 1,036 | 1,108 | 1,200 |
| 30 | 1,284 | 1,421 | 1,494 | 1,585 |
| 60 | 2,568 | 2,705 | 2,778 | 2,869 |
| 90 | 3,852 | 3,989 | 4,062 | 4,153 |

Max raw days within 700 MB: **13.2 at launch, 11.5 with two schedule versions resident, 9.3 after a full year of (upper-bound) rollups**. With fillfactor 80 (97.2 B/row): 11.6 / 10.1 / 8.2. A timepoints-only observation set would allow ~96 days at launch.

**Recommended `RETENTION_DAYS = 10`.** It is ≥ `TIMELINE_DAYS` + 1 = 8, fits at launch with a version swap in flight (637 MB), and stays under 700 MB for the first year if actual rollups are at most ~⅔ of the upper bound with one schedule version resident (about 38% if two are resident); the upper bound assumes every route has all six bands every day. 14 does not fit (736 MB). Do not raise it until Gate B measures real bloat. The cheapest next lever is `autovacuum_vacuum_scale_factor = 0.05` on `observation`; a fillfactor of 80 buys fewer dead tuples (2.7× vs 3.8× worst case) but costs 14% more space fresh.

Caveats: observed fraction 0.95 comes from a 45 min PM-peak window only; the "+8%" of trips absent from RT would vary through the day. Bloat ×1.5, `stop_hour_profile` 58 MB and rollups are estimates/upper bounds. WAL and branch-history storage on Neon are not measured.

## 7. Fixtures (task 6)
- `backend/tests/fixtures/rt/snap_20261215T001354Z.pb`, `snap_20261215T001424Z.pb`, `snap_20261215T001454Z.pb`: three **consecutive** real snapshots (header 00:13:54, 00:14:24, 00:14:54 UTC = Mon 18:13–18:14 local), ~1.05 MB each. Each has 934–941 entities, **1 CANCELED trip, 2 ADDED, 2 DUPLICATED, ~152 SKIPPED stops, ~93 `modified_trip` entities, duplicate entities**. **No after-midnight trip** exists in this capture: W3 must build one synthetically (trip start ≥ 24:00:00 service-day offset).
- `backend/tests/fixtures/gtfs-mini/`: `agency`, `routes`, `stops`, `trips` (829), `stop_times` (31,137), `calendar_dates`, `feed_info` (no `calendar.txt`; the source has none), 1.75 MB. Contains every trip referenced by the three snapshots **except these 7 SCHEDULED trips that are absent from the Edmonton zip itself**: `34135967`, `34135968`, `34635964`, `34636229`, `34636406`, `34636540`, `34636558` (good unmatched cases), plus two after-midnight trips (≥ 24:00:00).
- `backend/tests/fixtures/rt/error_502_edge.html`: a real 502 body from the Calgary edge (kept as the failed-fetch case: never decode it).
- How to regenerate: `backend/tests/fixtures/README.md`.

## 8. Environment notes for later workers
- No system Python: `uv python install 3.12` failed to create its minor-version link under the app's APPDATA; `UV_PYTHON_INSTALL_DIR=C:\Users\PROMETHEUS\uv-pythons` worked.
- **Windows needs the `tzdata` package** for `zoneinfo` (`ZoneInfoNotFoundError` otherwise); add it to `pyproject.toml`.
- Throwaway deps: `gtfs-realtime-bindings` (new enough to parse `modified_trip`, `scheduled_time`, `DUPLICATED`), `httpx`, `polars`, `tzdata`, `psycopg[binary]`.
- Feed bandwidth: ~0.9–1.1 MB per snapshot, no gzip.

## Appendix A: Calgary outage timeline (superseded, kept for the record)
Calgary's `transitdata.calgary.ca/ctransit/tripupdates.pb` was unreachable all session on 2026-12-13/14 (UTC): from the home network TCP 80/443 timed out (00:56–01:09; `tracert` died at hop 6); from the iPhone hotspot the City's edge answered `HTTP 502 Connection timed out` (219 B default page, no `Server` header; 37 probes 01:23–02:37), then no connection (53 probes, 02:39–04:36, PC back on home network); a phone on cellular also got the same error page. Earlier a phone had reached it, so the outage was intermittent or began between the checks. No snapshot was ever captured. The Calgary static GTFS (21.6 MB zip, 2,562,711 stop_times, 522 route rows = 272 short names with per-period `route_id` suffixes `-20800`/`-20803`, no feed_info, two periods in one zip) and the Calgary S0/S2 storage numbers (obs 151.9 B/row S0, 84.2 S2; schedule 318 MB S0, 25.5 MB arrays) informed Gate A; they are superseded by §2 and §6. `error_502_edge.html` is the saved 502 body.
