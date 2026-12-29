# ETS Reliability Tracker

[![ci](https://github.com/hbasra1428/ct-reliability-tracker/actions/workflows/ci.yml/badge.svg)](https://github.com/hbasra1428/ct-reliability-tracker/actions/workflows/ci.yml)
[![publish](https://github.com/hbasra1428/ct-reliability-tracker/actions/workflows/publish.yml/badge.svg)](https://github.com/hbasra1428/ct-reliability-tracker/actions/workflows/publish.yml)

Is this Edmonton bus route always late, or just late today? Live apps show the next arrival; this archives Edmonton Transit Service's realtime feed every minute and publishes how each route has actually performed over time.

**Live: https://hbasra1428.github.io/ct-reliability-tracker/**. The data is also browsable as static JSON under [`/data/`](https://hbasra1428.github.io/ct-reliability-tracker/data/meta.json), with JSON Schemas in `/data/schema/`.

![Home page: search for a route or stop, and how often all Edmonton buses run early, on time and late](docs/screenshots/home.png)
![Route 8: on time 56 times in 100, with its least and most reliable times](docs/screenshots/route-scorecard.png)
![One route 8 trip: its delay at each of 75 stops](docs/screenshots/trip-timeline.png)

*Screenshots from the live site at 1440 px, taken 2026-12-28 with two weeks of data. The collector was down for part of that time, and the site says so where it affects a figure.*

## Architecture

Two feeds in: ETS's GTFS-Realtime trip updates and its static GTFS schedule. One outbound-only collector, running 24/7 as a Task Scheduler task on the maintainer's own Windows PC (Docker/compose for Linux), de-duplicates in memory and flushes to Neon Postgres every 15 minutes; GitHub Actions does the weekly schedule import and the nightly rollup + static JSON export, and GitHub Pages serves the React frontend and the JSON "API" from one origin.

```mermaid
flowchart LR
  RT["ETS GTFS-Realtime"] -->|every 60 s| C["Collector<br/>(own Windows PC)"]
  ST["ETS static GTFS"] -->|weekly| GA["GitHub Actions<br/>import, rollup, export"]
  C -->|flush every 15 min| DB[("Neon Postgres")]
  GA <--> DB
  GA --> GP["GitHub Pages<br/>site + /data/*.json"]
```

There is no API server: nothing is aggregated at request time, so the API was precomputed all the way down to files. The project runs at $0/month. More: [docs/architecture.md](docs/architecture.md).

## What was hard

**One row per trip-stop, not per snapshot.** The feed is a full dataset every 30 s, so one trip-stop appears in hundreds of snapshots. The collector keeps the latest prediction in memory and upserts on `(service_date, trip, stop_sequence)`. Measured on a real 45-minute capture: 2,565,438 stop updates collapsed to 37,386 distinct trip-stops (68.6× at 30 s polling, about 34× at 60 s; a full day is estimated near 100×, [feed-findings §5](docs/feed-findings.md)). In production (2026-12-15 to 12-17, from `flush_log`): 143.1 million stop updates became 7.0 million row writes (20.3×; a trip-stop is re-written once per 15-minute flush while its prediction keeps changing) and 1.08 million stored rows (132×).

**Service days are not calendar days.** GTFS times run past 24:00, so a 00:40 Saturday trip belongs to Friday's service day at 24:40; read as a clock time it is a day off. In ETS's schedule 90,831 stop times (2,603 trips) are at or past 24:00, up to hour 28. The service date comes from the feed's own trip descriptor, and scheduled time is local noon minus 12 h plus the offset, which stays right on 23/25-hour days. Checked on the first two full days (12-15 and 12-16): the 15,664 after-midnight arrivals have a median delay of +21 s and a worst case of 28 minutes, against +31 s for daytime arrivals, with no ±24 h outliers, so the bug never reached the data.

**Survivorship bias.** A cancelled trip produces no delays, so a route that cancels its worst runs would look more punctual. The rollup counts scheduled, observed, cancelled and missing trips separately and the site shows cancel and missing rates beside on-time %. Effect on the leaderboard: TODO(number: ranking with vs without cancellations, the query at the end of [docs/methodology.md](docs/methodology.md), once a month of data exists).

Smaller scars: ETS carries predictions in `departure`, not `arrival` (97.4% of stop updates vs 2.2%), and 11.3% of trip updates hide their trip id inside an experimental `modified_trip` field. The project began on Calgary Transit and moved to ETS on 2026-12-14 when Calgary's realtime feed went down for over a day. A free cloud host was tried and dropped for a PC that is already on. On the first day ETS's server was down 18:00-21:00 UTC (connect timeouts, then HTTP 522); the collector backed off and recovered unattended.

As of 2026-12-15 (production, about 21 hours after collection began at 03:10 UTC): 322,083 observations stored; 1,155 fetches, 122 failed (almost all that ETS outage); 67 flushes, 0 failed; 237 routes with rollups; database 116.5 MB of the 1 GB free tier. A reboot test lost about 2 minutes of data with the shutdown-flush script (6.1 minutes before it).

## The caveat

Delays are the agency's **final prediction before arrival**, not confirmed actuals: the feed carries predictions, not measured arrivals. It is a common, legitimate proxy and it is close to the truth when the last prediction was made near the stop. The LRT lines and route 10 are not in ETS's realtime feed, so they are not measured. Predictions made more than 10 minutes before arrival are flagged low confidence and left out of the statistics (counts shown beside every number). On time means −1 to +5 minutes of schedule. Full rules: [docs/methodology.md](docs/methodology.md), mirrored on the site's Methodology page.

## Data source and licence

Schedule and realtime data: City of Edmonton / Edmonton Transit Service open data ([data.edmonton.ca](https://data.edmonton.ca/)).

Contains information licensed under the [Open Government Licence – City of Edmonton](https://data.edmonton.ca/stories/s/City-of-Edmonton-Open-Data-Terms-of-Use/msh8-if28/).

Independent project, not affiliated with the City of Edmonton or ETS.

## Setup

Needs [uv](https://docs.astral.sh/uv/), Node 22+, and a Postgres 18 (a free Neon branch or `docker run -d -p 5432:5432 -e POSTGRES_PASSWORD=postgres postgres:18`).

```bash
cd backend
uv sync
cp .env.example .env          # set DATABASE_URL (direct, non-pooled)
uv run ctrt migrate
uv run ctrt import-schedule   # downloads the ETS static zip
uv run ctrt collect           # polls every 60 s, flushes every 15 min; Ctrl-C to flush and stop
uv run ctrt rollup            # after a day of data
uv run ctrt export --out ../frontend/dist/data
```

Frontend (works against committed fixture data, no backend needed):

```bash
cd frontend
npm ci
npm run dev
```

Tests: `uv run pytest` and `npm test`. Production install, upgrades and monitoring: [docs/runbook.md](docs/runbook.md). Backend details: [backend/README.md](backend/README.md). Design contracts: [docs/plan.md](docs/plan.md).
