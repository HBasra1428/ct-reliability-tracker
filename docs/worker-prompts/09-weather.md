# W9: Weather overlay (spec build step 7)

**Wave F · start only after ≥ 6 weeks of collected data, ideally including a real cold snap or snowfall · model: Sonnet 5.5 (`claude-sonnet-5-5`) · branch `w9-weather` · ~4 h**

---

> **Schema note (Gate A, 2026-12-14):** the compact layout S2 in `docs/plan.md` §4a supersedes the column lists below for `observation`, `trip_cancellation`, `scheduled_stop_time` (now `trip_schedule`) and `route_daily_rollup` (`route_key`, `smallint[]` histogram). Wherever this prompt names an old column (`scheduled_arrival`, `observed_arrival`, `last_seen_at`, `route_id` on observations), use its §4a equivalent or the `ctrt_observation_v` view instead.

You are the senior data engineer adding the feature most likely to be shared: *what does a −30° snap or a snowfall day do to ETS's on-time performance?* Read `spec.md` (the weather paragraph in "Features" and the optional third source in "Data sources"), `docs/plan.md` §2–§5, and `docs/methodology.md`.

## Your files
`backend/src/ctrt/weather/**`, `backend/tests/test_weather*.py`, migration `0009_*`, the `import-weather` subcommand, a new export module `backend/src/ctrt/export/weather.py` registered in the export (coordinate the one-line registration with the lead), `frontend/src/views/Weather*` and related components, a step added to `.github/workflows/rollup.yml` (one line, after rollup; the publish workflow then picks up the new files automatically).

## Data source: verify, don't assume
Environment and Climate Change Canada historical hourly data for Edmonton (Blatchford or International Airport). **Look up and confirm** the current station ID(s) and the bulk CSV download URL and parameters from ECCC's own documentation. The bulk endpoint historically looked like `climate.weather.gc.ca/climate_data/bulk_data_e.html?format=csv&stationID=<id>&Year=<y>&Month=<m>&timeframe=1`, but confirm it. Record what you confirmed (URL, station ID, columns, units, licence and attribution text) in `docs/feed-findings.md` under a new "Weather" section. Check whether hourly *precipitation/snowfall* is actually present for that station. If it's only daily, use the daily timeframe for snow and hourly for temperature, and say so.

## Tasks
1. **Migration `0009`**: `weather_hourly(observed_at timestamptz pk, temp_c numeric(4,1), wind_chill numeric(4,1), wind_kmh smallint, visibility_km numeric(4,1), weather_desc text)` and, if needed, `weather_daily(date pk, min_temp_c, max_temp_c, snow_cm, precip_mm, snow_on_ground_cm)`. ECCC values arrive in local standard time (LST), so **convert carefully** and test the DST boundary.
2. **`ctrt import-weather [--from --to]`**: idempotent upsert, re-fetching the current and previous month each night (recent values get revised). Polite: one request per month file with a backoff. Validate columns by name and log row counts and nulls.
3. **Weather classification per service date** (SQL view or a small table rebuilt nightly): `cold_snap` (min temp ≤ −25 °C, configurable), `snow_day` (snowfall ≥ 5 cm, configurable), `normal`. Also per (service_date, time_band): mean temp.
4. **Static export** (no server; plan §1 D7, §5): `data/weather/impact.json` has on-time %, p90 and cancel rate (merged from `route_daily_rollup` histograms via `ctrt.rollup.hist`, never averaged) grouped by weather class, network-wide and for the top N routes, with n days and n observations per group. `data/weather/daily.json` has per day: temp min/max, snow, on-time %, cancel rate, coverage. Add Pydantic models and JSON Schemas like W6's, the same `min_obs` rules, and an entry for both files in plan §5 (raise that as a lead note).
5. **Analysis, honestly**: before building the chart, run the numbers in a notebook (`notebooks/weather.ipynb`). Compare classes **within the same day type and time band** (weekends and peaks confound everything). Report sample sizes and a simple bootstrap CI on the on-time % difference, and exclude low-coverage days. If the effect is small or the sample is one cold snap, **say exactly that**; don't oversell. Write the findings into `docs/methodology.md` ("Weather").
6. **Frontend** `/#/weather`: a scatter or strip of daily on-time % vs min temperature (colour = snow day), a small-multiples comparison by class with CIs, and the headline sentence generated from data ("On days below −25 °C, on-time performance fell from X% to Y% (n = N days)"). Link it from home. Add the ECCC attribution beside the City of Edmonton line in the footer, using the exact wording the licence requires.

## Tests
Parsing a saved fixture CSV (commit a small one), LST → UTC conversion across DST, idempotent re-import, classification thresholds, and the impact endpoint merging histograms correctly with known fixture rows.

## Acceptance
- Weather data backfilled for the whole collection period. The nightly import is green.
- `/#/weather` shows real data with sample sizes and CIs visible. The methodology section states its limitations.

End with the report format from `docs/plan.md` §6, including the headline number and its CI.
