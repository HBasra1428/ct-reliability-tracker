-- One service date (%(d)s) into route_daily_rollup. Reads observations only through ctrt_observation_v.
-- usable = confident (lead <= MAX_PRED_LEAD_SECS; negative lead counts as confident), not skipped,
-- A trip is cancelled only if it has a trip_cancellation row and no usable observation; a cancelled
-- trip that was later observed counts as observed and keeps its delay rows. `dead` rows (cancelled
-- trips) are left out of n_skipped / n_low_conf.
with a as (
  select ((%(d)s::date + time '12:00') at time zone %(tz)s) - interval '12 hours' as anchor
), obs as (
  select v.route_key, v.trip_idx, v.delay_secs, v.lead_secs, v.stop_rel,
         ctrt_time_band(v.scheduled_secs / 3600) as band
  from ctrt_observation_v v
  where v.service_date = %(d)s and v.scheduled_secs is not null
), usable as (
  select * from obs where stop_rel = 0 and lead_secs <= %(lead)s
), seen as (
  select distinct t.trip_id from usable u join trip t on t.trip_idx = u.trip_idx
), dead as (
  select c.trip_idx from trip_cancellation c join trip t on t.trip_idx = c.trip_idx
  where c.service_date = %(d)s and t.trip_id not in (select trip_id from seen)
), stats as (
  select route_key, band, count(*) as n,
         count(*) filter (where delay_secs between %(lo)s and %(hi)s) as n_on_time,
         count(*) filter (where delay_secs < %(lo)s) as n_early,
         count(*) filter (where delay_secs > %(hi)s) as n_late,
         round(percentile_cont(0.5) within group (order by delay_secs))::int as p50,
         round(percentile_cont(0.9) within group (order by delay_secs))::int as p90
  from usable group by 1, 2
), hist as (
  select g.route_key, g.band, array_agg(coalesce(h.c, 0) order by i) as delay_hist
  from (select distinct route_key, band from usable) g
  cross join generate_series(0, 41) i
  left join (select route_key, band, ctrt_delay_bin(delay_secs) as b, count(*) as c
             from usable group by 1, 2, 3) h
         on h.route_key = g.route_key and h.band = g.band and h.b = i
  group by 1, 2
), excluded as (
  select route_key, band,
         count(*) filter (where stop_rel = 1) as n_skipped,
         count(*) filter (where stop_rel = 0 and lead_secs > %(lead)s) as n_low_conf
  from obs where trip_idx not in (select trip_idx from dead) group by 1, 2
), used as (
  select trip_idx from observation where service_date = %(d)s
  union select trip_idx from trip_cancellation where service_date = %(d)s
), ver as (
  -- versions the day's rows were recorded under, plus the newest one covering the day
  select t.version_id from trip t join used u on u.trip_idx = t.trip_idx
  union select max(version_id) from service_day where service_date = %(d)s
), sched as (
  -- one row per trip_id, preferring the version the observations used, then the newest
  select distinct on (t.trip_id) coalesce(r.short_name, r.route_id) as route_key, t.trip_id,
         ctrt_time_band(ts.arrival_secs[1] / 3600) as band
  from ver
  join trip t on t.version_id = ver.version_id
  join service_day sd on sd.version_id = t.version_id and sd.service_id = t.service_id
                     and sd.service_date = %(d)s
  join trip_schedule ts on ts.trip_idx = t.trip_idx
  left join route r on r.version_id = t.version_id and r.route_id = t.route_id
  left join used u on u.trip_idx = t.trip_idx
  order by t.trip_id, (u.trip_idx is not null) desc, t.version_id desc
), cancelled as (
  select distinct t.trip_id from trip_cancellation c join trip t on t.trip_idx = c.trip_idx
  where c.service_date = %(d)s and t.trip_id not in (select trip_id from seen)
), trips as (
  select s.route_key, s.band, count(*) as scheduled,
         count(*) filter (where s.trip_id in (select trip_id from seen)) as observed,
         count(*) filter (where s.trip_id in (select trip_id from cancelled)) as cancelled
  from sched s
  group by 1, 2
), cov as (
  select ctrt_time_band(g.m / 60) as band, round(count(p.m)::numeric / count(*), 3) as coverage
  from generate_series(0, 1679) g(m)
  left join (select distinct floor(extract(epoch from f.fetched_at - a.anchor) / 60)::int as m
             from fetch_log f, a
             where f.ok and f.fetched_at >= a.anchor
               and f.fetched_at < a.anchor + interval '28 hours') p on p.m = g.m
  group by 1
), k as (
  select route_key, band from stats union select route_key, band from trips
  union select route_key, band from excluded
)
insert into route_daily_rollup (service_date, route_key, time_band, n, n_on_time, n_early, n_late,
    n_skipped, n_low_conf, p50_delay, p90_delay, delay_hist,
    trips_scheduled, trips_observed, trips_cancelled, coverage)
select %(d)s::date, k.route_key, k.band, coalesce(s.n, 0), coalesce(s.n_on_time, 0),
       coalesce(s.n_early, 0), coalesce(s.n_late, 0),
       coalesce(e.n_skipped, 0), coalesce(e.n_low_conf, 0), s.p50, s.p90,
       coalesce(h.delay_hist, array_fill(0, array[42])),
       coalesce(t.scheduled, 0), coalesce(t.observed, 0), coalesce(t.cancelled, 0), cov.coverage
from k
left join stats s on (s.route_key, s.band) = (k.route_key, k.band)
left join hist h on (h.route_key, h.band) = (k.route_key, k.band)
left join excluded e on (e.route_key, e.band) = (k.route_key, k.band)
left join trips t on (t.route_key, t.band) = (k.route_key, k.band)
join cov on cov.band = k.band
