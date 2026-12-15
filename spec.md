# Calgary Transit reliability tracker — project spec

> **Note (2026-12-14):** the project switched from Calgary Transit to Edmonton Transit Service (ETS). Read every "Calgary" below as ETS. See `docs/plan.md` deviation D8.

Dec 12, 2026 · @Himanshu

## What it is

A site that answers a question Calgary Transit's own app does not: is this route always late, or just late today?

Live arrival predictions are a solved problem — Google Maps and the official app both do it well. Historical reliability is not. Nobody is archiving Calgary's realtime feed, so a collector running for a few weeks produces a dataset that exists nowhere else.

That is the whole premise, and it has two consequences worth understanding before any code gets written:

- **The project cannot be a tutorial clone.** There is no walkthrough for this specific pipeline, so every design decision in it is defensibly yours.
- **Its value compounds.** The frontend is worth the same on day 1 and day 100. The dataset is worth a hundred times more. This is why deployment comes early in the build order, not last.

Scope is deliberately modest: one feed, one database, one dashboard. The interesting engineering is in the join and the data model, not in breadth of features.

## Data sources

Both feeds are free, need no API key, and permit derived products.

| Source | URL | Format | Refresh |
| --- | --- | --- | --- |
| GTFS-Realtime trip updates | `http://transitdata.calgary.ca/ctransit/tripupdates.pb` ([feed record](https://mobilitydatabase.org/feeds/gtfs_rt/mdb-1422)) | protobuf | \~30 s |
| Static GTFS schedule | `https://data.calgary.ca/download/npk7-z3bj/application%2Fzip` ([feed record](https://mobilitydatabase.org/feeds/gtfs/mdb-712)) | zipped CSVs | \~quarterly |

Trip updates are the feed that matters: each record carries the trip, the route, and per-stop arrival and departure delays alongside predicted times. Vehicle positions and service alerts are published at the same host — confirm their exact filenames before wiring them up, since only the trip updates URL above is verified here.

The static schedule currently covers [264 routes across bus and light rail](https://mobilitydatabase.org/feeds/gtfs/mdb-712).

**Licence.** Redistribution and derived products are both permitted, and attribution is required. Put this line in the footer and the README verbatim:

> Contains information licensed under the Open Government Licence – City of Calgary.

The [licence terms](https://data.calgary.ca/stories/s/u45n-7awa/) are worth reading once. No rate limit is published, which is not permission to hammer it — 60-second polling is well inside reasonable use and loses you nothing, since the feed itself only refreshes every 30 seconds.

One optional third source: Environment and Climate Change Canada publishes historical hourly weather for the Calgary station, which is what makes the cold-snap analysis possible. Add it only after the transit pipeline is running.

## Core calculation

Delay is not in the feed. You derive it by joining realtime predictions against the static schedule on `(trip_id, stop_sequence)`:

```
observed_delay = realtime arrival for (trip_id, stop_sequence)
               − scheduled arrival from stop_times.txt for the same key
```

Positive means late, negative means early. On-time is conventionally defined as a window rather than a point — transit agencies typically use something like −1 to +5 minutes. Pick a window, state it on the site, and keep the raw seconds so you can change your mind later without re-collecting anything.

Three things make this join harder than it looks, and all three are covered in Known pitfalls below:

1. `trip_id` is only meaningful within one schedule version, and versions change quarterly.
2. Scheduled times are expressed in seconds from the start of a *service day*, which is not a calendar day and can run past 24:00:00.
3. The same `(trip_id, stop_sequence)` pair appears in hundreds of consecutive feed snapshots, each with a revised prediction.

The third point drives the central design decision of the whole project: **store one converging row per trip-stop, not one row per snapshot.** Each poll upserts over the previous value, so the row holds the most recent prediction made before the vehicle reached that stop. That is your best available proxy for the actual arrival.

It is a proxy, not a measurement. Be explicit about that — see README positioning at the end.

## Architecture

&#91;embedded content: architecture · two feeds in, six components\]

Only the collector runs continuously. The importer and the rollup job are periodic and latency-tolerant, which is exactly why they can live in GitHub Actions and the collector cannot.

## Tech stack

Python backend, TypeScript frontend, Postgres in the middle. Boring on purpose: at this data volume every interesting problem is in the data model, not the infrastructure.

| Layer | Choice | Why this one |
| --- | --- | --- |
| Collector, importer, API | Python 3.12+, managed with `uv` | Protobuf and bulk-CSV tooling are Python-first |
| Protobuf decoding | `gtfs-realtime-bindings` | Google's own reference implementation |
| DB driver | `psycopg` 3 | Exposes Postgres `COPY` as a streaming API |
| Database | Neon Postgres, free plan | 1 GB storage, branching for destructive import tests |
| Migrations | Numbered `.sql` files + a small runner | Four tables; Alembic is machinery for nothing |
| API | FastAPI + Pydantic | Generates an interactive OpenAPI page for free |
| Frontend | React + Vite + TypeScript, Tailwind | Existing familiarity; fastest path to a working chart |
| Charts | Recharts | Observable Plot instead if box plots or histograms are wanted — Recharts has neither |
| Collector + API host | Fly.io, one machine | Cheapest always-on process; see Deployment |
| Frontend host | GitHub Pages | Already configured; needs CORS headers on the API |
| Scheduled jobs | GitHub Actions | Weekly import and nightly rollup only |
| Tests, lint | pytest with a committed `.pb` fixture, Ruff | Tests must not depend on the live feed |

### Python over an all-TypeScript stack

The decision is closer than it looks, and three things settle it: the GTFS tooling ecosystem is Python-first, `psycopg` makes the one heavy operation in this project (bulk-loading `stop_times.txt`) a streaming `COPY` rather than a loop of inserts, and any later statistical work on the collected data starts where the data already is.

An all-TypeScript version — Node, `gtfs-realtime-bindings`, Drizzle, Hono — is a legitimate alternative, and the right one if the target roles are frontend or full-stack, or if running two toolchains is what stops the project getting finished.

### No ORM

The queries here are analytical: percentiles, grouped aggregates, window functions over time. An ORM layer obstructs all three. Write SQL.

### The database constraint that shapes the collector

Neon's free plan allows [100 CU-hours of compute per project per month](https://neon.com/faqs/free-plan-limits-and-quotas) with scale-to-zero after five minutes, and the smallest compute is 0.25 CU. A collector writing every 60 seconds never lets the database idle, which is 0.25 × 730 ≈ 182 CU-hours — nearly double the allowance. Exhausting it suspends compute until the next billing month, so the collector would stop writing partway through every month.

**The collector therefore buffers observations in memory and flushes every 15 minutes.** That keeps the database active roughly a third of the time, around 60 CU-hours a month, inside the allowance.

This is the right design independent of billing. Deduplicating in memory before writing collapses the hundreds of snapshots per trip-stop into a single write, reducing write volume by another order of magnitude beyond the upsert. The cost is losing up to 15 minutes of buffered observations if the process dies, which `fetch_log` makes visible rather than silent.

[Supabase's free plan](https://supabase.com/pricing) is the alternative: no compute-hour meter, so continuous writes are unconstrained, and its one-week inactivity pause never triggers. It gives 500 MB per project against Neon's 1 GB, and storage is the binding constraint over a year of collection.

Either way, set a retention policy at the start: keep raw `observation` rows 90 days, keep rollups indefinitely. Nothing on the dashboard reads raw rows.

### Deliberately excluded

Kafka, Airflow, dbt, Redis, TimescaleDB, multi-service Compose, Kubernetes. Each is defensible at a hundred times this volume and none at this one. Plain Postgres handles tens of millions of rows without strain, and a side project carrying a message broker reads as unformed judgement about when complexity is warranted — worse than the simple version, not better.

One exception: a single `Dockerfile` for the Fly deploy.

## Data model

Four tables. The primary key on `observation` is the load-bearing decision.

```sql
-- Versioned, so a quarterly schedule change cannot corrupt old history.
create table schedule_version (
  id          serial primary key,
  imported_at timestamptz not null default now(),
  feed_hash   text not null unique,   -- detect an unchanged feed, skip the import
  start_date  date not null,
  end_date    date not null
);

create table scheduled_stop_time (
  version_id    int not null references schedule_version(id),
  trip_id       text not null,
  stop_id       text not null,
  stop_sequence int  not null,
  route_id      text not null,
  arrival_secs  int  not null,        -- seconds from service-day start; may exceed 86400
  service_id    text not null,
  primary key (version_id, trip_id, stop_sequence)
);

-- One row per trip-stop, upserted in place as better predictions arrive.
create table observation (
  service_date          date not null,
  trip_id               text not null,
  stop_sequence         int  not null,
  stop_id               text not null,
  route_id              text not null,
  version_id            int  not null references schedule_version(id),
  scheduled_arrival     timestamptz not null,
  observed_arrival      timestamptz not null,
  delay_secs            int  not null,
  schedule_relationship text not null,   -- SCHEDULED | ADDED | CANCELED | SKIPPED
  n_updates             int  not null default 1,
  last_seen_at          timestamptz not null default now(),
  primary key (service_date, trip_id, stop_sequence)
);

create index on observation (route_id, service_date);

-- Precomputed nightly. The API never aggregates at request time.
create table route_daily_rollup (
  service_date date not null,
  route_id     text not null,
  hour_band    smallint not null,     -- 0-23, or coarser bands if you prefer
  n            int  not null,
  n_cancelled  int  not null,
  on_time_pct  numeric(5,2) not null,
  p50_delay    int  not null,
  p90_delay    int  not null,
  primary key (service_date, route_id, hour_band)
);

-- Visible gaps in your own history, so you never mistake downtime for good service.
create table fetch_log (
  fetched_at   timestamptz primary key,
  feed_timestamp timestamptz,
  ok           boolean not null,
  error        text,
  entity_count int
);
```

Notes on the choices:

- `n_updates` costs one integer and tells you how many predictions converged on the stored value. A row with `n_updates = 1` was seen once and deserves less trust.
- `version_id` on `observation` pins each row to the schedule it was measured against. Without it, a reimport silently rewrites history.
- `fetch_log` is the table people skip. Keep it: it turns an invisible collector outage into a visible gap, and it is the difference between a dataset you can defend and one you cannot.
- Rough volume: tens of thousands of rows a day, low tens of millions a year. Comfortable on a free-tier Postgres for well over a year.

## Features

Build the first one well before starting the second. A dashboard with one convincing view beats five thin ones.

| Feature | What it shows | Build after |
| --- | --- | --- |
| Route scorecard | On-time %, median and p90 delay per route, split weekday/weekend and by time of day | \~1 week of data |
| Worst-offender leaderboard | The 10 least punctual routes this month, ranked | \~2 weeks |
| Stop drill-down | Delay distribution by hour for one stop — the 8am platform versus the 2pm one | \~2 weeks |
| Single-trip timeline | How one trip's delay accumulated or recovered along its route | any time |
| Weather overlay | What a −30° snap or a snowfall day does to on-time performance | \~6 weeks, needs a cold snap |

The weather overlay is the one that earns attention. Transit punctuality in a Calgary winter is a question people actually argue about, and a chart that settles it is shareable in a way that a generic dashboard is not. It is also the only feature here that genuinely needs time to pass, which is another argument for deploying the collector early.

The single-trip timeline is the cheapest to build and the best demo in an interview, because it makes the data concrete: one bus, one morning, delay climbing stop by stop.

Two things to leave out on purpose:

- **Live arrival predictions.** Google Maps already does this better and you cannot win that comparison. Staying away from it is what makes your positioning clear.
- **Accounts and logins.** Nothing here is per-user. Auth would add work and remove nothing interesting.

## Known pitfalls

These five are where the real engineering is. Each one is also a specific, concrete thing to talk about in an interview, which is worth more than any feature on the list above.

**1. Snapshot explosion.** The feed is a full dataset every 30 seconds, so an upcoming trip-stop reappears in hundreds of consecutive snapshots. Storing them all means tens of millions of near-duplicate rows a day for no analytical gain. The fix is the idempotent upsert on `(service_date, trip_id, stop_sequence)` described above — roughly a hundredfold reduction in write volume, and the number is worth measuring so you can quote it.

**2. Service days are not calendar days.** GTFS expresses stop times as seconds from the start of a service day, and a trip departing 00:40 Sunday belongs to Saturday's service day at `24:40:00`. Parse that as a clock time and every after-midnight trip looks either catastrophically late or impossibly early. Mountain Time DST transitions compound it, since two service days a year are 23 or 25 hours long. Resolve the service date from the feed's own trip descriptor rather than inferring it from the wall clock.

**3. Schedule versioning.** The static feed is revised roughly quarterly and `trip_id` values are not stable across versions. Overwrite your schedule table in place and your historical delays silently become nonsense — silently being the dangerous part, because nothing errors. Hence `schedule_version`, the `feed_hash`, and the `version_id` stamped on every observation.

**4. Survivorship bias in your own metric.** A cancelled trip produces no observations, so a route that cancels its worst runs looks *more* punctual than one that runs them late. Your headline number would then reward the worse operator. Read `schedule_relationship`, count scheduled-but-never-observed trips separately, and publish a cancellation rate beside the on-time rate. Spotting this unprompted is a genuinely strong signal about how you think.

**5. Upstream flakiness.** Expect stale header timestamps, truncated protobufs, 502s, and silent format drift. Validate the feed header's timestamp and skip snapshots you have already ingested; wrap the parse so one bad payload cannot kill the loop; write every failure to `fetch_log`. Schema-validate the decoded entities rather than trusting field presence — the feed changing shape under you is the most likely cause of a quiet, weeks-long data quality problem.

A sixth, smaller one: the feed is served over plain HTTP. That is fine for a public dataset, but note it rather than being surprised by it, and do not mix it into an HTTPS page's content.

## Build order

Roughly 25–35 hours to a deployed first version. It is useful at every checkpoint, which matters — a project you can show at hour 14 is a project you will finish.

1. **Parse one `.pb` by hand** (2h). In a notebook: fetch the feed, decode it with `gtfs-realtime-bindings`, print ten delays. This is the does-this-even-work gate, and it is cheap. Do not start anything else until a real delay number has appeared on your screen.
2. **Import the static schedule into Postgres, versioned** (4h). `stop_times.txt` is the large one; use `COPY`, not row-by-row inserts. Verify by spot-checking three trips against the official schedule on the Calgary Transit site.
3. **Collector with the upsert, running locally** (5h). Let it run for one full day, then look hard at what you got: delay distribution, row count, how many rows have `n_updates = 1`. Expect to find a bug here. Finding it now is much cheaper than finding it in week six.
4. **Deploy the collector** (3h). Do this before the frontend exists. Your dataset only starts accumulating once it is live, and every day of delay is a day of history you can never recover. This is the single most commonly botched step in projects of this shape.
5. **Rollup job and API** (5h). Nightly job computing `route_daily_rollup`, then a thin read-only API over it. Resist aggregating at request time, even though it will work fine at your data volume — the point is to show you know where the work belongs.
6. **Frontend** (8h). One chart, done properly, then the rest. React and Vite, which you already know; Recharts or Observable Plot for the charts.
7. **Weather join** (4h). Only once you have a few weeks of data and ideally one genuine cold snap to point at.

After step 4 you have something real running in production, and everything after it is improvement rather than risk. Treat step 4 as the project's actual deadline.

If you are short on time, steps 1–6 are a complete, defensible project. Step 7 is the one that makes people share it.

## Deployment and cost

This runs at or near zero, with one caveat about scheduled jobs that catches people out.

| Component | Where | Notes |
| --- | --- | --- |
| Collector (60 s loop) | Small always-on worker — Fly.io or Railway | A long-lived process, not a cron job. See below. |
| Schedule importer (weekly) | GitHub Actions cron | Genuinely periodic, latency-tolerant |
| Rollup job (nightly) | GitHub Actions cron | Same |
| Postgres | Neon or Supabase free tier | Watch the row cap, not the storage cap |
| API | Same host as the collector | Keep them together; one service, two entry points |
| Frontend | GitHub Pages or Vercel | You already have Pages set up for your portfolio |

**The scheduled-jobs caveat.** GitHub Actions cron cannot do the collector. Its minimum interval is five minutes, and scheduled runs are queued and frequently delayed under load — sometimes by tens of minutes. For a weekly import or a nightly rollup that is irrelevant. For a 60-second poller it is disqualifying, and discovering this after building around it is a frustrating detour. Use a real worker process for the collector from the start.

**On the free Postgres tiers.** Both Neon and Supabase suspend idle databases, which is fine for a dashboard but not for a collector writing every minute — in practice your collector keeps it awake, so check whether that counts against your compute allowance. The practical limit you will hit first is rows, not gigabytes. If it becomes tight, drop `observation` rows older than a year once they are rolled up; the rollups are what the dashboard reads anyway.

**Keep the collector and API in one service.** Two services doubles your deployment surface and your free-tier footprint for no benefit at this scale. One process, one deploy, one place to read logs.

## README and resume positioning

The README is part of the deliverable, not documentation of it. Most reviewers spend under a minute on a repo, and that minute is spent at the top of this file.

Order it like this:

1. **One sentence on what it does and why it exists.** The route-always-late framing.
2. **The live URL.** If someone has to clone and run it, they will not.
3. **A screenshot or short GIF.** Non-negotiable. A repo with no picture reads as unfinished.
4. **Architecture in two sentences plus the diagram above.**
5. **What was hard.** Two or three of the pitfalls, written honestly. This is the section that separates you from everyone who followed a tutorial, and almost nobody writes it.
6. **Data source and licence attribution.**
7. **Setup instructions, last.** They matter least and belong at the bottom.

**Sample resume bullets.** Fill in your real numbers once it has been running — and they will be real, which is the entire point of the project.

> Built a transit reliability platform ingesting Calgary Transit's GTFS-Realtime feed every 60s; N million observations across 264 routes, with idempotent upserts cutting write volume \~100× versus naive snapshot storage.

> Designed versioned schedule imports and service-day-aware time handling to correct systematic delay miscalculation affecting all after-midnight trips.

> Identified and corrected survivorship bias in the on-time metric by separating cancelled trips from late ones, changing route rankings materially.

That third bullet is the strongest of the three, because it is about judgement rather than implementation.

**The caveat to state plainly.** The trip updates feed carries *predicted* arrivals, not confirmed actuals, so what you measure is the agency's final prediction before the vehicle reached the stop. That is a legitimate and commonly used proxy — published research on Calgary's feed takes the same approach — but say so in the README and on the site's methodology note. Naming your metric's limitation reads as maturity. Being caught not knowing it reads as the opposite, and it is the first question a sharp interviewer will ask.

## Sources

- [Calgary Transit GTFS-Realtime trip updates feed record](https://mobilitydatabase.org/feeds/gtfs_rt/mdb-1422) — endpoint URL
- [Calgary Transit static GTFS feed record](https://mobilitydatabase.org/feeds/gtfs/mdb-712) — schedule zip URL, route count
- [Transitland feed record](https://www.transit.land/feeds/f-calgarytransit~rt) — licence terms and required attribution text
- [Open Calgary terms of use](https://data.calgary.ca/stories/s/u45n-7awa/) — licence
- [GTFS Realtime reference](https://gtfs.org/resources/gtfs-realtime) — feed types and entity structure
