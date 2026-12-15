# W6: Static API export and publish pipeline

**Wave D · parallel with W5 and W7 · needs Gate C passed · model: Sonnet 5.5 (`claude-sonnet-5-5`) · branch `w6-export` · ~4 h**

---

> **Schema note (Gate A, 2026-12-14):** the compact layout S2 in `docs/plan.md` §4a supersedes the column lists below for `observation`, `trip_cancellation`, `scheduled_stop_time` (now `trip_schedule`) and `route_daily_rollup` (`route_key`, `smallint[]` histogram). Wherever this prompt names an old column (`scheduled_arrival`, `observed_arrival`, `last_seen_at`, `route_id` on observations), use its §4a equivalent or the `ctrt_observation_v` view instead.

You are the senior backend engineer building the Edmonton Transit (ETS) reliability tracker's read API. The API is **static**: there is no server (the budget is $0; see `docs/plan.md` §1 D7). The spec says the API "never aggregates at request time", and every number on the dashboard is precomputed nightly, so you take that to its conclusion. A nightly job exports every response as a JSON file, and GitHub Pages serves them next to the frontend. Read `spec.md` (the "Rollup job and API" step) and `docs/plan.md` §2 (build contract), §4, and **§5, which is your contract**. W7 is building the frontend against §5 at the same time, so file paths and field names must match it exactly. If something in §5 is unworkable, implement the closest thing and flag it prominently in your report.

## Your files
`backend/src/ctrt/export/**`, `backend/tests/test_export*.py`, the `export` subcommand, `.github/workflows/publish.yml`, `frontend/src/lib/safeId.test-vectors.json` (shared test vectors; W7 owns the TS implementation), and migration `0006_*` only if you truly need it (justify it).

## `ctrt export --out DIR [--only meta,routes,leaderboard,stops,trips,coverage] [--check]`

- **Models** (`export/models.py`): one Pydantic v2 model per §5 file type plus `Stats`, `Scorecard` and `Columnar`. `ctrt export --schema-only --out DIR` writes `DIR/schema/<name>.schema.json` via `model_json_schema()`. Commit a copy at `backend/schema/` and add a CI check that it's current, so W7 can generate TypeScript types without a DB.
- **Stats** (`export/stats.py`, one function, exhaustively unit-tested): sums counts and merges histograms with `ctrt.rollup.hist` (W5; if it hasn't merged yet, code against its documented interface and stub it). `on_time_pct = n_on_time / n`; `cancel_rate = trips_cancelled / trips_scheduled`; `missing_rate = (scheduled − observed − cancelled) / scheduled`; `coverage` is trip-weighted. Percentiles come from the merged histogram. **Never average percentages or percentiles.** When `n = 0`, return nulls.
- **Queries** (`export/queries.py`): raw SQL, `psycopg` with `dict_row`, a single connection opened for the run and closed after. Set-based: fetch all rollup rows for a window **once** and build every route's files in Python. Don't run one query per route.
  - Reference data (names, colours) comes from the newest schedule version that contains each id.
  - Scorecard windows `7d` / `28d` / `90d` end at `last_rollup_date`. `daily` covers the full history in `route_daily_rollup`.
  - Leaderboard: one file per month with data, `min_obs` = 500 (config constant), top 10 worst and best, `excluded_low_volume` listed. Every row carries `cancel_rate` beside `on_time_pct`; that pairing is the point of pitfall #4.
  - Stop profiles from `stop_hour_profile`. The stop index from the newest version.
  - **Trips:** for each of the last `TIMELINE_DAYS` service dates, one streaming server-side-cursor query over `observation` (PK range on `service_date`), joined with `trip` for headsign and direction and with `trip_cancellation`. Group in Python into one columnar file per route. `low_conf` = `observed_arrival − last_seen_at > MAX_PRED_LEAD_SECS`. Skipped stops have null delay.
  - `meta.json` includes the collector freshness fields from `flush_log` and the list of `timeline_dates`.
- **Writing:** compact JSON (`separators=(",", ":")`), UTF-8, `safe_id()` file names (§5; write the Python version plus the shared test vectors, including ids with `/`, spaces, `%` and non-ASCII). Write into `DIR.tmp/` and rename at the end, so a failed export never leaves a half-written tree. Validate every object through its model before writing.
- **Budget:** print a per-directory size table at the end. **Fail** if the total is over 300 MB or a single file is over 5 MB. `--check` runs everything except writing and prints the sizes.
- **Performance:** a full export against prod in < 3 min on a GitHub runner. Report the time and the size table.

## `publish.yml`: the only deploy path for the site
Triggers: `workflow_run` on `nightly-rollup` (conclusion `success` only), push to `main` touching `frontend/**` or `backend/src/ctrt/export/**`, and `workflow_dispatch`. One job:
1. Checkout, `setup-uv`, `setup-node` (cache npm).
2. `cd frontend && npm ci && npm run build` → `frontend/dist/` (W7's contract).
3. `uv run ctrt export --out frontend/dist/data` with `DATABASE_URL` from secrets.
4. Smoke check: `meta.json` exists, its `last_rollup_date` is within 2 days (warn, don't fail, on a frontend-only push), and `routes.json` has > 100 routes.
5. `actions/upload-pages-artifact` (path `frontend/dist`) → `actions/deploy-pages`. Permissions `pages: write`, `id-token: write`. `concurrency: pages` with `cancel-in-progress: false`.

Until W7 merges, have step 2 fall back to creating an empty `frontend/dist/` with a placeholder `index.html`, so you can test the pipeline end-to-end.

## Tests
Use the W1 test DB fixture. Insert hand-built rows into `route_daily_rollup` (two routes, several days, both day types), `stop_hour_profile`, `daily_coverage`, the schedule tables, `trip_cancellation` and a few `observation` rows. Then run the export into `tmp_path` and assert:
- exact JSON for `meta`, one route file, one leaderboard and one trips file;
- merged percentiles across 2 days equal a hand calculation; `n = 0` gives nulls;
- leaderboard `min_obs` exclusion and ordering (including the tie-break);
- `safe_id` vectors and a round trip;
- the atomic write (simulate a failure mid-export: the old `DIR` is untouched);
- the size-budget failure (set a tiny budget);
- every written file validates against its committed JSON Schema.

## Acceptance
- The live site serves `/data/meta.json` etc. from Pages after a nightly run. `publish.yml` is green for 3 nights.
- `data/` is under budget, with the size table in your report.
- pytest + ruff green. The schema-up-to-date CI check is green.

End with the report format from `docs/plan.md` §6, explicitly listing any divergence from §5 (W7 depends on it).
