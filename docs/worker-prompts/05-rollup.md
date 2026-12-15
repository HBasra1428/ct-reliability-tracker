# W5: Nightly rollup, stop profile, coverage, retention

**Wave D · parallel with W6 and W7 · needs Gate C passed · model: Sonnet 5.5 (`claude-sonnet-5-5`) · branch `w5-rollup` · ~5 h**

---

> **Schema note (Gate A, 2026-12-14):** the compact layout S2 in `docs/plan.md` §4a supersedes the column lists below for `observation`, `trip_cancellation`, `scheduled_stop_time` (now `trip_schedule`) and `route_daily_rollup` (`route_key`, `smallint[]` histogram). Wherever this prompt names an old column (`scheduled_arrival`, `observed_arrival`, `last_seen_at`, `route_id` on observations), use its §4a equivalent or the `ctrt_observation_v` view instead.

You are the senior analytics engineer for the Edmonton Transit (ETS) reliability tracker. Every number the dashboard shows comes from your tables, so correctness and honest methodology matter more than speed. Read `spec.md` (the "Core calculation" section, pitfalls #2 and #4, and "README and resume positioning", the caveat paragraph) and `docs/plan.md` (§1 D1, D3, D4, D6, §3, §4 including the **time bands, histogram bins and scheduled-timestamp rule**) first.

## Your files
`backend/src/ctrt/rollup/**` (SQL files under `rollup/sql/`, Python runner), `backend/tests/test_rollup*.py`, the `rollup` and `prune` subcommands, `.github/workflows/rollup.yml`, `docs/methodology.md` (draft), migration `0005_*`.

## Migration `0005`
- `daily_coverage(service_date date pk, coverage numeric(4,3), gap_minutes int, longest_gap_minutes int, ok_polls int, expected_polls int)`.
- Any index the rollup needs, justified by an `EXPLAIN (ANALYZE, BUFFERS)` you paste into the report. Default to none: the observation PK already leads with `service_date`.

## `ctrt/rollup/hist.py`: the single source of truth for bins
`BIN_EDGES`, `bin_index(delay_secs)`, `merge(hists)`, and `percentile(hist, q)` (bin midpoint with linear interpolation inside the bin; the under/overflow bins use their finite edge). Mirror it **exactly** as a SQL function `ctrt_delay_bin(int) returns int` created in `0005`. Write a test that asserts SQL and Python agree on every second in [−900, 2100]. W6 imports `hist.py` to merge histograms in the static export.

## `ctrt rollup [--date D | --from D --to D] [--dry-run]`
Default: re-roll the last **3** service dates (late flushes and after-midnight trips settle late). Each date in its own transaction: **delete the date's rows, then insert**. That makes it idempotent and safe to re-run.

### `route_daily_rollup` for date D
Group key: `route_id`, `time_band` = `time_band(service_hour(D, scheduled_arrival))` (compute in SQL equivalently, and test that it matches `timeutil`).
- Usable observations: `stop_relationship = 0` and `observed_arrival − last_seen_at <= MAX_PRED_LEAD_SECS`. Rows failing the lead check count in `n_low_conf`. SKIPPED rows count in `n_skipped`.
- `n_on_time` = delay in `[ON_TIME_MIN_SECS, ON_TIME_MAX_SECS]` inclusive; `n_early` below; `n_late` above.
- `p50_delay` / `p90_delay` = exact `percentile_cont` over usable rows, rounded to int (null if n = 0); `delay_hist` = 42-bin array via `ctrt_delay_bin`.
- **Trip counts (pitfall #4: this is the most important part):**
  - `trips_scheduled` = trips of the route whose `service_id` is active on D in the version covering D (`trip` ⋈ `service_day`), assigned to the band of their **first** stop's scheduled time.
  - `trips_observed` = scheduled trips with ≥ 1 usable observation.
  - `trips_cancelled` = scheduled trips in `trip_cancellation` with **no** usable observations (a cancel later reinstated and then observed counts as observed).
  - Implicit: `missing = scheduled − observed − cancelled`. Not a stored column; the export derives it.
  - `coverage` = share of the band's minutes on D (local time) that had an ok, non-error poll in `fetch_log`. Missing trips during low coverage are collector gaps, not cancellations. The site and methodology must say so.
- Rows exist for every (route, band) with `trips_scheduled > 0`, even if n = 0. Empty is information.

### `stop_hour_profile` (fixed-size, rebuilt nightly)
Window: the last 28 service dates (config), capped by raw retention. Group by `stop_id`, `day_type(D)`, `service_hour` (0–29). Exact `percentile_cont` p10/p25/p50/p75/p90, n, n_on_time, `route_ids` (distinct, sorted). Truncate and insert in one transaction. Skip groups with n < 20 (store nothing; the site shows "not enough data").

### `daily_coverage`
From `fetch_log` per service date (local 04:00 → 04:00 next day): expected polls = minutes / (POLL_SECONDS/60), ok polls (duplicates count as ok), gap minutes, longest gap.

### Performance
The full nightly job finishes in **< 2 min** for one day on Neon's smallest compute. Use set-based SQL only, no Python row loops. Report the timing.

## `ctrt prune [--dry-run]`: retention
- Delete `observation` and `trip_cancellation` rows with `service_date < today − RETENTION_DAYS`, **only for dates that already have `route_daily_rollup` rows** (never purge un-rolled data; log and skip those dates). Delete in date-sized batches.
- Prune `fetch_log` and `flush_log` older than 400 days.
- Then call W2's `ctrt prune-schedules` logic (import it; don't duplicate it).
- Print bytes reclaimed (before/after `pg_total_relation_size`). Note that Postgres only reuses the space; mention `VACUUM` in the runbook note.

## Workflow `.github/workflows/rollup.yml`
Cron `40 10 * * *` (04:40 Edmonton, now permanently UTC−6; after the service day's after-midnight trips finish), plus `workflow_dispatch` with `from`/`to` inputs for backfill. Steps: migrate, rollup, prune. `concurrency: rollup`. Timeout 15 min. Name the workflow exactly `nightly-rollup`: W6's `publish.yml` triggers on its successful completion (`workflow_run`), so rollup, export and deploy happen in one short Neon wake per night.

## `docs/methodology.md` (draft; W8 polishes)
Plain language, for the site's methodology page: what "delay" means (last prediction before arrival, a **proxy, not a measurement**, with the spec's caveat), the on-time window, time bands, the low-confidence exclusion and how many rows it removes, how cancellations and missing trips are counted and why (survivorship bias), what coverage means, service-day handling, and what's excluded (ADDED trips).

## Tests (fixture observations with known answers, no network)
- A hand-built day with known delays → exact n, n_on_time/early/late, p50/p90 and histogram. The boundaries −60 and +300 are on-time; −61 and +301 are not.
- An after-midnight observation (service hour 24) lands in band 5 on the **previous** service date.
- A route with 4 scheduled trips: 2 observed, 1 cancelled, 1 cancelled-then-reinstated-and-observed → observed=3, cancelled=1.
- Low-lead exclusion counted in `n_low_conf`, not in `n`.
- Idempotency: running twice gives identical rows. Re-running after more observations arrive updates them.
- Prune refuses dates without rollups. Histogram SQL equals Python.
- Merging two days' histograms in Python reproduces percentiles within one bin of the exact combined `percentile_cont`.

Backfill all collected days on prod (via workflow_dispatch) and report the leaderboard top 10 from SQL as a sanity check, plus how rankings change if cancellations are ignored. That last comparison is the evidence behind the strongest resume bullet; save the query in `docs/methodology.md`.

End with the report format from `docs/plan.md` §6.
