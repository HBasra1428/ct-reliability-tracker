# Architecture

Two public feeds go in: ETS's GTFS-Realtime trip updates (polled every 60 s) and its static GTFS schedule (imported weekly). One outbound-only collector, running 24/7 on the maintainer's own Windows PC, buffers and de-duplicates in memory and flushes to Neon Postgres every 15 minutes; GitHub Actions does the weekly import, the nightly rollup and the static JSON export, and GitHub Pages serves the React frontend and that JSON from one origin. The whole thing runs at $0/month.

```mermaid
flowchart LR
  RT["ETS GTFS-Realtime<br/>trip updates"] -->|poll every 60 s| C
  ST["ETS static GTFS zip"] -->|weekly| GA1
  subgraph PC["Maintainer's Windows PC (Task Scheduler, SYSTEM)"]
    C["ctrt collect<br/>buffer + dedup in memory"]
  end
  C -->|flush every 15 min| DB[("Neon Postgres<br/>free tier")]
  GA1["Actions: import-schedule<br/>weekly"] --> DB
  DB --> GA2["Actions: nightly-rollup<br/>04:40 + 12:40 Edmonton"]
  GA2 --> DB
  GA2 -->|triggers| GA3["Actions: publish<br/>ctrt export + npm build"]
  DB --> GA3
  GA3 --> GP["GitHub Pages<br/>site + /data/*.json"]
  C -. ping after flush .-> HC["healthchecks.io"]
```

## Why there is no API server
Every number on the site is precomputed (the rollup stores counts and delay histograms, not percentages), so the "API" never aggregates at request time. The export therefore writes it out as static JSON files, validated against JSON Schemas (`/data/schema/`) generated from the Pydantic models, and Pages serves them next to the frontend. No server, no CORS, no mixed content.

## Why the collector is the only always-on piece
GitHub Actions cron cannot poll every 60 s (5-minute minimum, frequently delayed). The collector only makes outbound connections, so it needs no domain, TLS or open ports. It runs as a Task Scheduler task at startup with a shutdown script that flushes the buffer before a reboot ([runbook](runbook.md)); a Docker/compose setup exists for Linux. Neon's free compute allowance is why it flushes every 15 minutes instead of writing each poll: a write per minute would never let the database idle.

## Data flow in one line each
- **Collector:** decode feed → resolve `(service_date, trip, stop)` → keep the latest prediction in memory → flush upserts (one row per trip-stop) plus `fetch_log`/`flush_log`.
- **Rollup:** per route, day and time band: counts and a 1-minute delay histogram; old raw rows are pruned after 10 days.
- **Export:** merges histograms into 7/28/90-day scorecards, monthly leaderboards, stop profiles, trip timelines, coverage.

Details: [plan.md](plan.md) (contracts, schema), [methodology.md](methodology.md), [feed-findings.md](feed-findings.md).
