-- Gate A: compact layout S2 (docs/plan.md section 4a is the contract).
-- Converts existing schedule data in place: scheduled_stop_time -> trip_schedule arrays.

-- observation / trip_cancellation are replaced; they must still be empty (no collector has run).
do $$
begin
  if exists (select 1 from observation) or exists (select 1 from trip_cancellation) then
    raise exception '0004 would drop non-empty observation/trip_cancellation; convert them by hand first';
  end if;
end $$;

alter table stop add column stop_idx serial unique;
alter table trip add column trip_idx serial unique;

create table trip_schedule (
  trip_idx       int   primary key references trip(trip_idx) on delete cascade,
  stop_sequences int[] not null,
  stop_idx       int[] not null,
  arrival_secs   int[] not null,
  check (cardinality(stop_sequences) = cardinality(stop_idx)
     and cardinality(stop_idx) = cardinality(arrival_secs))
);

insert into trip_schedule (trip_idx, stop_sequences, stop_idx, arrival_secs)
select t.trip_idx,
       array_agg(s.stop_sequence order by s.stop_sequence),
       array_agg(st.stop_idx     order by s.stop_sequence),
       array_agg(s.arrival_secs  order by s.stop_sequence)
from scheduled_stop_time s
join trip t  on t.version_id = s.version_id and t.trip_id = s.trip_id
join stop st on st.version_id = s.version_id and st.stop_id = s.stop_id
group by t.trip_idx;

-- Nothing may be lost: every old row must be in an array.
do $$
declare old_n bigint; new_n bigint;
begin
  select count(*) into old_n from scheduled_stop_time;
  select coalesce(sum(cardinality(stop_sequences)), 0) into new_n from trip_schedule;
  if old_n <> new_n then
    raise exception 'trip_schedule has % stop times, scheduled_stop_time had %', new_n, old_n;
  end if;
end $$;

drop table scheduled_stop_time;

drop table observation;
create table observation (
  service_date   date     not null,
  trip_idx       int      not null references trip(trip_idx),
  stop_sequence  smallint not null,
  delay_secs     int,
  stop_rel       smallint not null,
  n_updates      smallint not null default 1,
  last_seen_secs int      not null,
  primary key (service_date, trip_idx, stop_sequence),
  check (stop_rel = 1 or delay_secs is not null)
);

drop table trip_cancellation;
create table trip_cancellation (
  service_date  date     not null,
  trip_idx      int      not null references trip(trip_idx),
  first_seen_at timestamptz not null,
  last_seen_at  timestamptz not null,
  n_updates     smallint not null default 1,
  primary key (service_date, trip_idx)
);

alter table route_daily_rollup rename column route_id to route_key;
alter table route_daily_rollup alter column delay_hist type smallint[];

-- Derived observation columns. The zone is hardcoded ('America/Edmonton' = the AGENCY_TZ default);
-- `ctrt migrate` checks that Postgres and Python (zoneinfo + pinned tzdata) agree on its offsets.
-- Left joins: an observation whose stop_sequence is not in the trip's arrays still appears, with
-- null scheduled_secs / stop_id, instead of vanishing. Anchor rule = ctrt.timeutil.service_day_anchor: local noon on
-- service_date minus 12 h (absolute hours), in the agency time zone. The zone is the AGENCY_TZ
-- default; Alberta has had no DST since tzdata 2026f, and a different zone needs a new migration.
create view ctrt_observation_v as
select o.service_date,
       o.trip_idx,
       t.trip_id,
       t.version_id,
       t.route_id,
       coalesce(r.short_name, r.route_id) as route_key,
       o.stop_sequence,
       st.stop_id,
       sched.secs as scheduled_secs,
       a.anchor + sched.secs * interval '1 second' as scheduled_arrival,
       case when o.delay_secs is not null
            then a.anchor + (sched.secs + o.delay_secs) * interval '1 second' end as observed_arrival,
       o.delay_secs,
       o.stop_rel,
       o.n_updates,
       o.last_seen_secs,
       sched.secs + o.delay_secs - o.last_seen_secs as lead_secs
from observation o
join trip t           on t.trip_idx = o.trip_idx
left join route r     on r.version_id = t.version_id and r.route_id = t.route_id
left join trip_schedule ts on ts.trip_idx = o.trip_idx
cross join lateral (select array_position(ts.stop_sequences, o.stop_sequence::int) as pos) p
cross join lateral (select ts.arrival_secs[p.pos] as secs) sched
left join stop st     on st.stop_idx = ts.stop_idx[p.pos]
cross join lateral (
  select ((o.service_date + time '12:00') at time zone 'America/Edmonton')
         - interval '12 hours' as anchor
) a;
