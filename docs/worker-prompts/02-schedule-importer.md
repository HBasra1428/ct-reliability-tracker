# W2: Versioned static schedule importer

**Wave B · runs in parallel with W3 · needs W0 + W1 merged · model: Sonnet 5.5 (`claude-sonnet-5-5`) · branch `w2-importer` · ~4 h**

---

You are a senior data engineer building the static GTFS importer for the Calgary Transit reliability tracker. Read `spec.md`, `docs/plan.md` (§1 D2/D3, §3, §4 especially) and `docs/feed-findings.md` first. This is spec build step 2, and it addresses pitfall #3 (schedule versioning). Overwriting schedule data in place silently corrupts history, so every import creates a **new version**, and nothing ever mutates an existing version's rows.

## Your files
`backend/src/ctrt/gtfs_static/**`, `backend/tests/test_gtfs_static*.py`, `.github/workflows/import-schedule.yml`, the module `ctrt/gtfs_static/cli.py` with `register(subparsers)` (already listed in `cli.MODULES`; don't edit `ctrt/cli.py`), deps in `pyproject.toml`. Migration number reserved for you, if needed: `0002_*`.

## Behaviour of `ctrt import-schedule [--url URL | --file PATH] [--force] [--dry-run]`

1. **Download** with streaming (httpx) to a temp file, compute sha256 while streaming, and log the size. Retry 3× with backoff on network errors or 5xx.
2. **Skip if unchanged:** if `feed_hash` already exists in `schedule_version`, log `unchanged, version <id>` and exit 0, unless `--force`.
3. **Validate before writing anything.** Required files are present. Required columns are present (by header name, never position). `stop_times` times parse via `ctrt.timeutil.parse_gtfs_time`. Every `stop_times.trip_id` exists in `trips`. Every `trips.route_id` exists in `routes`. Row counts are non-zero. Fail loudly with a precise message and write nothing.
4. **Blank arrival times:** if W0 reported blank `arrival_time`s, use `departure_time`. If both are blank, interpolate linearly between the neighbouring timed stops of that trip by `shape_dist_traveled` if present, otherwise by sequence index. Count interpolated rows and log them. If W0 found no blanks, still handle the case, with a test.
5. **Load in one transaction:**
   - insert `schedule_version` (`start_date`/`end_date` = min/max of `calendar` + `calendar_dates`, or `feed_info` if present);
   - `route`, `stop`, `trip` via `COPY` (use `ctrt.db.copy_rows`);
   - `service_day`: expand `calendar.txt` (weekday flags over start..end) then apply `calendar_dates.txt` (type 1 add, type 2 remove). Write one row per active (date, service_id);
   - `scheduled_stop_time` via **streaming `COPY`**. Read `stop_times.txt` straight from the zip (`zipfile` + `csv` module, no pandas) and stream rows into `copy.write_row` so memory stays flat. Columns: `version_id, trip_id, stop_sequence, stop_id, arrival_secs`;
   - store `row_counts` jsonb (rows per table, interpolated count, elapsed seconds);
   - `ANALYZE` the touched tables.
   If anything fails, the transaction rolls back and no half-version exists.
6. **Prune** (separate subcommand `ctrt prune-schedules [--dry-run]`, also run at the end of a successful import): delete a version only if **(a)** it isn't the newest, **(b)** no `observation` or `trip_cancellation` row references it, and **(c)** its `end_date` is in the past. `on delete cascade` handles the child rows. Never delete the version that's active today.
7. **Version lookup helper** for others: `ctrt.gtfs_static.active_versions(conn, service_date) -> list[int]` returns versions whose date range covers the date, newest first. Document it. W3 uses the same rule in SQL; put the SQL fragment in `ctrt/gtfs_static/sql.py` as a constant so both use one definition.

## Performance target
Full Calgary import (expect ~2–3M stop_times rows, per W0) completes in **< 5 min** against Neon from a GitHub Actions runner, with peak RSS < 300 MB. Measure both and report them. If it's slower, check that you're streaming `COPY`, not `executemany`.

## Workflow `.github/workflows/import-schedule.yml`
- `schedule: cron '17 9 * * 1'` (weekly, off the hour) plus `workflow_dispatch` with a `force` input.
- `uv sync --frozen`, `uv run ctrt migrate`, `uv run ctrt import-schedule`. `DATABASE_URL` comes from repo secrets.
- `concurrency: schedule-import` so two runs never overlap. Timeout 20 min.

## Tests (against `gtfs-mini` from W0, no network)
- Import creates exactly one version with the right counts. A second import of the same zip is skipped. `--force` creates a second version with **the same trip_ids** and leaves the first untouched.
- `service_day` expansion: weekday flags, an added date, a removed date, and a date range boundary.
- A 24:40:00 stop time gets stored as 88800.
- Validation failure (a missing column, an orphan trip) writes nothing.
- Interpolation of blank times.
- Prune never deletes a referenced version or the newest one.

## Spot check (required, write it in your report)
After importing the real feed into the Neon `dev` branch, pick **3 trips** (one bus, one CTrain, one with after-midnight times) and compare 3 stop times each against the official Calgary Transit schedule (website or trip planner). Record route, trip, stop, ours vs theirs.

End with the report format from `docs/plan.md` §6, including import time, peak memory, row counts, and DB size added per version (`pg_total_relation_size`).
