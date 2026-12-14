-- 0001_init: initial schema. Contract: docs/plan.md section 4. Never edit after it has been applied.

create table schedule_version (
  id          serial primary key,
  imported_at timestamptz not null default now(),
  feed_hash   text not null unique,            -- sha256 of the zip; unchanged feed => skip
  source_url  text not null,
  start_date  date not null,
  end_date    date not null,
  row_counts  jsonb not null default '{}'
);

create table route (
  version_id int  not null references schedule_version(id) on delete cascade,
  route_id   text not null,
  short_name text, long_name text,
  route_type smallint not null,                -- 0 tram/LRT, 3 bus, ...
  color      text,
  primary key (version_id, route_id)
);

create table stop (
  version_id int  not null references schedule_version(id) on delete cascade,
  stop_id    text not null,
  stop_code  text,
  name       text not null,
  lat double precision, lon double precision,
  primary key (version_id, stop_id)
);

create table trip (
  version_id   int  not null references schedule_version(id) on delete cascade,
  trip_id      text not null,
  route_id     text not null,
  service_id   text not null,
  direction_id smallint,
  headsign     text,
  primary key (version_id, trip_id)
);

-- calendar.txt + calendar_dates.txt expanded to one row per active (date, service_id)
create table service_day (
  version_id   int  not null references schedule_version(id) on delete cascade,
  service_date date not null,
  service_id   text not null,
  primary key (version_id, service_date, service_id)
);

create table scheduled_stop_time (
  version_id    int  not null references schedule_version(id) on delete cascade,
  trip_id       text not null,
  stop_sequence int  not null,
  stop_id       text not null,
  arrival_secs  int  not null,                 -- seconds from service-day start; may exceed 86400
  primary key (version_id, trip_id, stop_sequence)
);

-- One converging row per trip-stop. Upserted at each flush.
create table observation (
  service_date      date not null,
  trip_id           text not null,
  stop_sequence     int  not null,
  stop_id           text not null,
  route_id          text not null,
  version_id        int  not null references schedule_version(id),   -- no cascade: protects history
  scheduled_arrival timestamptz not null,
  observed_arrival  timestamptz,               -- null only when SKIPPED
  delay_secs        int,                       -- null only when SKIPPED
  stop_relationship smallint not null,         -- GTFS-RT StopTimeUpdate enum: 0 SCHEDULED, 1 SKIPPED
  n_updates         int  not null default 1,   -- distinct snapshots that carried this trip-stop
  last_seen_at      timestamptz not null,      -- FEED HEADER timestamp of the last carrying snapshot
  primary key (service_date, trip_id, stop_sequence),
  check (stop_relationship = 1 or (observed_arrival is not null and delay_secs is not null))
);

create table trip_cancellation (
  service_date  date not null,
  trip_id       text not null,
  route_id      text not null,
  version_id    int  not null references schedule_version(id),
  first_seen_at timestamptz not null,
  last_seen_at  timestamptz not null,
  n_updates     int  not null default 1,
  primary key (service_date, trip_id)
);

create table fetch_log (
  fetched_at      timestamptz primary key,     -- wall clock of the poll
  feed_timestamp  timestamptz,
  ok              boolean not null,
  duplicate       boolean not null default false,   -- header ts already ingested
  http_status     smallint,
  bytes           int,
  entity_count    int,
  stu_count       int,                         -- stop_time_updates in the snapshot
  error           text
);

create table flush_log (
  flushed_at     timestamptz primary key,
  polls          int not null,
  raw_updates    int not null,                 -- stop_time_updates seen since last flush
  buffered_keys  int not null,                 -- distinct trip-stops after in-memory dedup
  upserted       int not null,
  unmatched      int not null,                 -- no schedule match (ADDED trips, unknown trip_id...)
  cancellations  int not null,
  duration_ms    int not null,
  ok             boolean not null,
  error          text
);

-- Kept indefinitely. Counts, not percentages, so they recombine correctly.
create table route_daily_rollup (
  service_date    date     not null,
  route_id        text     not null,
  time_band       smallint not null,           -- see bands below
  n               int      not null,           -- stop observations used (excl. skipped + low-confidence)
  n_on_time       int      not null,
  n_early         int      not null,
  n_late          int      not null,
  n_skipped       int      not null,
  n_low_conf      int      not null,           -- excluded by MAX_PRED_LEAD_SECS
  p50_delay       int,
  p90_delay       int,
  delay_hist      int[]    not null,           -- 42 bins, see below
  trips_scheduled int      not null,
  trips_observed  int      not null,
  trips_cancelled int      not null,
  coverage        numeric(4,3) not null,       -- share of band minutes with an ok fetch
  primary key (service_date, route_id, time_band)
);

-- Fixed size, rebuilt nightly over a rolling window (default 28 days).
create table stop_hour_profile (
  stop_id      text     not null,
  day_type     smallint not null,              -- 0 weekday, 1 weekend
  hour         smallint not null,              -- 0..29 (service-day hour; >23 = after midnight)
  window_start date     not null,
  window_end   date     not null,
  n            int      not null,
  n_on_time    int      not null,
  p10 int, p25 int, p50 int, p75 int, p90 int,
  route_ids    text[]   not null,
  primary key (stop_id, day_type, hour)
);

create table schema_migrations (
  version    text primary key,
  checksum   text not null,
  applied_at timestamptz not null default now()
);
