# W3: Realtime collector: poll, validate, dedup in memory, flush with SQL join and upsert

**Wave B · runs in parallel with W2 · needs W0 + W1 merged · model: Sonnet 5.5 (`claude-sonnet-5-5`) · branch `w3-collector` · ~5–6 h**

---

> **Schema note (Gate A, 2026-12-14):** the compact layout S2 in `docs/plan.md` §4a supersedes the column lists below for `observation`, `trip_cancellation`, `scheduled_stop_time` (now `trip_schedule`) and `route_daily_rollup` (`route_key`, `smallint[]` histogram). Wherever this prompt names an old column (`scheduled_arrival`, `observed_arrival`, `last_seen_at`, `route_id` on observations), use its §4a equivalent or the `ctrt_observation_v` view instead.

You are the senior engineer responsible for the most important component of the Edmonton Transit (ETS) reliability tracker. The collector is the only part that runs continuously, and every day it is down is history that can never be recovered. Read `spec.md` (especially "Core calculation", "The database constraint that shapes the collector" and all five pitfalls), `docs/plan.md` (§1 D5 and D6, §3, §4) and `docs/feed-findings.md` before writing code. Where W0's findings contradict an assumption below, follow the findings and note it.

## Your files
`backend/src/ctrt/collector/**`, `backend/tests/test_collector*.py`, the subcommands `collect` and `report` in `ctrt/collector/cli.py` with `register(subparsers)` (already listed in `cli.MODULES`; don't edit `ctrt/cli.py`), deps in `pyproject.toml`. Reserved migration: `0003_*` (only if you truly need one; justify it).

## Design (implement this; deviate only with a written reason)

```
poll loop (every POLL_SECONDS) ─► fetch ─► validate header ─► decode ─► schema-check entities
          │                                                                │
          └─ append FetchRecord to buffer.fetch_log                        ▼
                                                         Buffer (in memory, keyed)
                                                           obs[(service_date, trip_id, stop_sequence)]
                                                           cancel[(service_date, trip_id)]
flush (every FLUSH_SECONDS, on SIGTERM/SIGINT, and when the buffer hits its cap)
  └─ one transaction: COPY obs → temp table ─► INSERT … SELECT join schedule ─► ON CONFLICT upsert
                      COPY cancellations ─► upsert trip_cancellation
                      COPY fetch_log rows; INSERT flush_log
```

**The schedule is never loaded into collector memory.** The join happens in SQL at flush time against `trip` + `scheduled_stop_time`. That keeps RSS small on a free 1 GB host and means a newly imported version takes effect without a restart.

### 1. Fetch (`collector/fetch.py`)
- `httpx.Client` reused, timeout `HTTP_TIMEOUT_SECONDS`, `User-Agent` from config. Use conditional GET (`If-None-Match` / `If-Modified-Since`) if W0 found the server supports it. A 304 is an ok, duplicate poll.
- Outcomes are values, not exceptions: `FetchResult(ok, http_status, bytes, payload|None, error|None)`. A timeout, 5xx, connection error, empty body or truncated protobuf (`DecodeError`) each becomes a failed `FetchRecord` with a short error string. **Nothing can raise out of the loop.** Wrap the whole iteration in a final `except Exception` that logs with traceback and records the failure.

### 2. Validate (`collector/validate.py`), pitfall #5
- Header: version present, `timestamp` present and not in the future by > 60 s. **Duplicate** if `timestamp <= last_ingested_header_ts`, so record `duplicate=true` and skip processing. **Stale** if now − timestamp > 300 s: process it but log a warning.
- Entity-level schema check. Count rejects by reason (`no_trip_id`, `bad_start_date`, `no_stop_ref`, `no_time`, `unknown_relationship`, …) and keep the counters in memory for the next `flush_log`. Log a WARNING if a reason exceeds 5% of a snapshot. That is the early signal of format drift.

### 3. Extract → Buffer (`collector/extract.py`, `collector/buffer.py`)
For each `trip_update`:
- `service_date` = `parse_service_date(trip.start_date)`. If missing (check W0's presence rate), drop and count `no_start_date`. Only implement a fallback inference if W0 found start_date missing in a material share of trips, and if you do, document it.
- Trip relationship **CANCELED** → `cancel[(service_date, trip_id)]`, tracking `first_seen` (min), `last_seen` (max feed ts) and `n_updates` (+1 per distinct snapshot). **ADDED / DUPLICATED / other** → count as unmatched-by-design and skip (no schedule to compare against). Log counts.
- Each `stop_time_update`: relationship `NO_DATA` → skip. `SKIPPED` → buffer with no time. Otherwise prediction = `arrival.time` if set, else `departure.time`, else **delay-only** (`arrival.delay` or `departure.delay`). Keep `pred_epoch` and/or `pred_delay`; the delay-only path is resolved against the schedule in SQL. **Do not propagate** delays to stops that aren't listed. Record only what the feed says.
- Missing `stop_sequence` but has `stop_id` → buffer with `stop_sequence=NULL` and resolve in SQL via `(trip_id, stop_id)` **only if that stop appears exactly once in the trip**. Otherwise count `ambiguous_stop` and drop.
- Buffer merge rule per key: keep the values from the snapshot with the **latest feed header timestamp**. `n_updates` += 1 per distinct snapshot. `last_seen` = that header timestamp (never wall clock; this is D6).
- **Cap** the buffer (config, default 400k keys). On overflow, force an early flush. If the flush fails and the cap is hit, drop the oldest `last_seen` entries, log ERROR with the count, and add it to `flush_log.error`. Never OOM.

### 4. Flush (`collector/flush.py`): the heart of it
One transaction, using `DATABASE_URL` (direct). **Open the connection at flush time and close it after**, so Neon can scale to zero between flushes.
1. `create temp table obs_stage (...) on commit drop`, then COPY the buffer in.
2. A single `INSERT INTO observation (...) SELECT ... ON CONFLICT (service_date, trip_id, stop_sequence) DO UPDATE ...` where the SELECT:
   - picks `version_id` = newest `schedule_version` whose `[start_date, end_date]` covers `service_date` **and** contains the `trip_id` (use the shared SQL fragment from `ctrt.gtfs_static.sql` if W2 has merged; otherwise write it and flag it for the lead to unify);
   - resolves `stop_sequence` for stop_id-only rows;
   - joins `scheduled_stop_time` for `arrival_secs` and `stop_id`, and `trip` for `route_id`;
   - computes `scheduled_arrival` = `(service_date + time '12:00') at time zone 'America/Edmonton' − interval '12 hours' + arrival_secs * interval '1 second'`. **Write a test proving this SQL equals `ctrt.timeutil.scheduled_ts`** across the DST days and a >24 h time;
   - `observed_arrival` = `to_timestamp(pred_epoch)` or `scheduled_arrival + pred_delay`; `delay_secs` = the difference in whole seconds (null for SKIPPED).
   - ON CONFLICT: overwrite the prediction fields **only when `excluded.last_seen_at >= observation.last_seen_at`** (out-of-order safety), and always `n_updates = observation.n_updates + excluded.n_updates`.
3. Count rows that didn't match a schedule (the anti-join of stage vs result) → `unmatched`. Log the top 5 unmatched trip_ids for diagnosis.
4. Upsert `trip_cancellation` the same way (resolve `route_id` and `version_id` via `trip`).
5. COPY the buffered `fetch_log` rows, then insert one `flush_log` row with polls, raw_updates, buffered_keys, upserted, unmatched, cancellations, duration_ms and the reject counters (fold them into `error`, or into a jsonb column via migration `0003` if you think it's worth it).
6. Commit. Only now clear the buffer. On failure: roll back, keep the buffer, retry next cycle with exponential backoff (cap 5 min), log ERROR. A failed flush must never lose fetch_log records.

### 5. Loop and lifecycle (`collector/loop.py`)
- `Collector` class with `run_forever(stop_event)` and `status()` (last ok fetch, last feed ts, last flush ok/at, buffered keys).
- **Liveness, with no inbound port** (there is no web server in this project; see plan D7):
  - Touch `HEARTBEAT_FILE` every loop iteration, *after* the fetch attempt whatever its outcome. W4's Docker `HEALTHCHECK` fails if the file is older than 180 s. An upstream feed outage must **not** make the heartbeat stale; only a hung or dead loop should.
  - After each **successful** flush, if `HEALTHCHECK_URL` is set, GET it with a 5 s timeout and ignore failures. On a failed flush, GET `HEALTHCHECK_URL + "/fail"`. The healthchecks.io service emails the lead when pings stop.
  - Log the `status()` summary at INFO at each flush.
- Poll on a fixed schedule (sleep until next tick, no drift accumulation). Flush when `FLUSH_SECONDS` have elapsed **or** the cap is hit.
- **Stopping.** `stop_event` is set by SIGTERM/SIGINT **or** by `STOP_FILE` appearing. While waiting for the next tick, wait on the event with a 1 s timeout and check the file, so a stop takes effect within about a second. Then finish the current iteration, run the **final flush**, delete the stop file and exit 0. The stop file exists because the host may be a Windows PC (plan §1: the lead's own machine), where a windowless process gets no SIGTERM; W4's shutdown script creates the file. On Linux, W4 runs `ctrt collect` as the container entrypoint and `docker stop` sends SIGTERM with a 60 s grace period.
- **Self-watchdog.** A daemon thread checks the loop's in-memory heartbeat every 30 s. If it's older than `WATCHDOG_SECS` (300), it logs CRITICAL with every thread's stack (`faulthandler.dump_traceback`), attempts one flush with a 60 s timeout, then calls `os._exit(3)`. The external supervisor (Docker restart policy or W4's Windows wrapper loop) restarts the process. This catches a hung `COPY` or a DNS stall that would otherwise freeze collection silently.
- Must work unchanged on **Linux and Windows**: use `pathlib` everywhere, no `signal.SIGHUP`-style Unix-only calls without a guard, and register SIGTERM only where it exists.
- Structured logging (one line per poll at DEBUG, one summary per flush at INFO: `flush ok raw=… keys=… upserted=… unmatched=… dedup=…x dur=…ms`).

### 6. `ctrt report [--date YYYY-MM-DD]`: the Gate B tool
Print: observations for the date, distinct trips, % with `n_updates = 1`, delay p5/p25/p50/p75/p95, count of |delay| > 2 h (should be ~0: if not, pitfall #2 is biting), cancellations, sum of raw_updates vs upserted from `flush_log` (the dedup ratio), unmatched %, `fetch_log` ok %, duplicate % and the longest gap, and the share of rows where `observed_arrival − last_seen_at > 600 s`.

## Tests (no network; use W0's `.pb` fixtures + `gtfs-mini` seeded via the importer if merged, or via direct SQL inserts otherwise)
- Decode every fixture. Extract counts match a hand-computed expectation for one fixture.
- Feeding snapshots 1..N into the buffer yields one key per trip-stop, the latest values, and n_updates = number of snapshots carrying it.
- A duplicate header timestamp is skipped. A truncated payload (slice the bytes in half) is recorded as an error and the loop continues.
- Flush end-to-end against the test DB: rows land, delays are correct for a chosen trip-stop (assert exact seconds), a second flush of older data doesn't overwrite newer, and `n_updates` accumulates.
- A synthetic **after-midnight** trip (service_date Saturday, 24:40:00) gives a delay in seconds, not ±86 400.
- The DST-day SQL vs Python equivalence test.
- CANCELED trip → `trip_cancellation` row, no observations. ADDED trip → counted, not stored.
- Flush failure (point to a bad DSN mid-test) keeps the buffer, and the next flush succeeds.
- The heartbeat file is touched even when every fetch fails. Healthcheck pings go to `/fail` on a failed flush and are skipped when the URL is unset (use a fake HTTP transport).
- SIGTERM during a run, **and** creating `STOP_FILE`, each trigger the final flush and exit code 0 within a few seconds.
- The watchdog fires on a simulated hang (monkeypatch the fetch to block) and calls the exit hook with code 3 (inject the exit function so the test doesn't kill pytest).
- The non-DB collector tests (extract, buffer, stop file, watchdog, heartbeat) pass on W1's `windows-latest` CI leg, because the production host may be Windows.

## Acceptance
- `uv run ctrt collect` runs locally against the Neon `dev` branch with the real schedule imported. After 2 flush cycles `ctrt report` shows sane numbers. Then hand over to the lead for the **24 h Gate B run**.
- Peak RSS during a 1 h local run < 250 MB (measure and report it).
- pytest + ruff green.

End with the report format from `docs/plan.md` §6, including measured dedup ratio, rows per flush, flush duration, unmatched %, and RSS.
