# W0: Feed spike, measurements and test fixtures

**Wave A · runs in parallel with W1 · model: Sonnet 5.5 (`claude-sonnet-5-5`) · branch `w0-spike` · ~2–3 h**

---

You are a senior data engineer on the Edmonton Transit (ETS) reliability tracker. Read `spec.md` and `docs/plan.md` in full before doing anything. Your job is the spec's build step 1, "parse one `.pb` by hand". It is the project's does-this-even-work gate. You are also the team's **measurement instrument**: every later worker designs against the numbers you report, so they must be real and reproducible.

## Your files (touch nothing else)
- `notebooks/spike.ipynb` (or `notebooks/spike.py` if Jupyter is awkward), with its own throwaway deps via `uv run --with ...`. Do not add them to `backend/pyproject.toml`.
- `docs/feed-findings.md`
- `backend/tests/fixtures/rt/*.pb` and `backend/tests/fixtures/gtfs-mini/*.txt`
- `backend/tests/fixtures/README.md` (how the fixtures were made and how to regenerate them)

## Tasks

1. **Fetch and decode.** GET `https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/TripUpdate/TripUpdates.pb` with a 20 s timeout and a generic User-Agent `ct-reliability-tracker/0.1`. Decode it with `gtfs-realtime-bindings`. Print the header: `gtfs_realtime_version`, `incrementality`, `timestamp` (UTC and America/Edmonton), and its age versus now. Record the response headers too (does the server send `ETag` / `Last-Modified`? Does a conditional GET return 304?).

2. **Download the static GTFS** from `https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/GTFS/gtfs.zip` into a scratch dir outside the repo. Record zip size, file list, row counts per file, and the `calendar.txt` date range. Check `stop_times.txt` for **blank `arrival_time` values** (non-timepoint stops), times ≥ 24:00:00, and whether `stop_sequence` is contiguous.

3. **Compute ≥ 10 real delays by hand.** Join each realtime `(trip_id, stop_sequence)` to `stop_times.txt` in memory (pandas or polars is fine here). Scheduled timestamp = `local noon on service_date − 12 h + arrival_secs` in America/Edmonton. Use `trip.start_date` as the service date. Print a table: route, trip_id, stop, scheduled, predicted, delay_secs. **Do not stop until real, plausible delay numbers are on screen.** If they're off by hours, find out why and write it down.

4. **Characterise the feed.** Write the answers into `docs/feed-findings.md`:
   - Entities per snapshot. `stop_time_update`s per snapshot. Trips per snapshot.
   - Field presence rates: `trip.start_date`, `trip.start_time`, `trip.route_id`, `trip.direction_id`, `stu.stop_sequence`, `stu.stop_id`, `arrival.time`, `arrival.delay`, `departure.*`, `arrival.uncertainty`.
   - Distribution of trip `schedule_relationship` (SCHEDULED / ADDED / CANCELED / …) and stop-level (SCHEDULED / SKIPPED / NO_DATA).
   - **Match rate:** % of RT trip_ids found in static `trips.txt`; % of `(trip_id, stop_sequence)` found in `stop_times.txt`.
   - **Do passed stops stay in the feed?** Follow 3 specific trips across ≥ 10 snapshots (poll every 60 s for ≥ 15 min): does a stop disappear after the vehicle passes it, or stay with a frozen time? How much does the prediction for one stop move between snapshots?
   - Does the feed ever include future trips that haven't started? How far ahead?
   - Header timestamp cadence: how often it actually changes across your polls, and how often you'd see duplicates at 60 s polling.
   - Any vehicle positions or alerts files at the same host? Try the obvious names (`vehiclepositions.pb`, `alerts.pb`). Report only what you confirmed; don't guess.

5. **Storage projection** (the most important output). From one weekday sample, project:
   - distinct trip-stops per service day (e.g. union of keys across a ≥ 30 min window, scaled by scheduled trips/day from the static calendar; show the maths);
   - bytes/row for `observation` and `scheduled_stop_time` per the schema in `docs/plan.md` §4 (estimate tuple + PK index size; better still, load 100k sample rows into a local Postgres and use `pg_total_relation_size`);
   - a table: GB used at raw retention 14 / 30 / 60 / 90 days + one or two schedule versions + one year of rollups. Recommend a `RETENTION_DAYS` value that stays under 70% of 1 GB. If nothing does, say so plainly and sketch the integer-surrogate-key fallback with its projected size.
   - The naive comparison: total `stop_time_update`s per day at 60 s polling versus distinct trip-stops (the "~100×" dedup number).

6. **Fixtures.** Save 3–5 consecutive real snapshots as `backend/tests/fixtures/rt/snap_<UTC-ts>.pb`, chosen to include at least one CANCELED trip if possible, an after-midnight trip if you can catch one (if not, note it so W3 builds one synthetically), and a SKIPPED stop. Build `gtfs-mini/`: a consistent subset of the static GTFS (`agency`, `routes`, `stops`, `trips`, `stop_times`, `calendar`, `calendar_dates`, `feed_info` if present) containing **every trip referenced by those snapshots** plus at least one trip whose times exceed 24:00:00. Keep the total under ~2 MB. Write a regeneration script or notebook cell and document it.

## Constraints
- Poll no faster than every 30 s. Be polite.
- No secrets in the repo. Don't commit the full static zip.
- Treat all numbers as measured: label every figure with the timestamp and day of week it came from. Mark anything extrapolated as an estimate.

## Acceptance
- `docs/feed-findings.md` has: a 10-row delay table, the field-presence table, the match rate, the passed-stops answer, the storage projection with a recommended `RETENTION_DAYS`, and the dedup ratio, each with how it was measured.
- Fixtures load: `python -c` that decodes each `.pb` succeeds, and every `trip_id` in them exists in `gtfs-mini/trips.txt` (except ADDED trips, listed explicitly).

End with the report format from `docs/plan.md` §6. Put the five numbers that most affect design at the top of "Measured numbers".
