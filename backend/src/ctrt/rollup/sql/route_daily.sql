-- One service date (%(d)s) into route_daily_rollup. Reads observations only through ctrt_observation_v.
-- usable = confident (lead <= MAX_PRED_LEAD_SECS; negative lead counts as confident), not skipped,
-- trip not in trip_cancellation. Cancelled trips' rows are left out of every delay stat (D6).
with a as (
  select ((%(d)s::date + time '12:00') at time zone %(tz)s) - interval '12 hours' as anchor
), obs as (
  select v.route_key, v.trip_idx, v.delay_secs, v.lead_secs, v.stop_rel,
         ctrt_time_band(v.scheduled_secs / 3600) as band,
         c.trip_idx is not null as cancelled
  from ctrt_observation_v v
  left join trip_cancellation c on c.service_date = v.service_date and c.trip_idx = v.trip_idx
  where v.service_date = %(d)s and v.scheduled_secs is not null
), usable as (
  select * from obs
  where not cancelled and stop_rel = 0 and lead_secs <= %(lead)s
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
         count(*) filter (where not cancelled and stop_rel = 1) as n_skipped,
         count(*) filter (where not cancelled and stop_rel = 0 and lead_secs > %(lead)s) as n_low_conf
  from obs group by 1, 2
), sched as (
  select coalesce(r.short_name, r.route_id) as route_key, t.trip_idx,
         ctrt_time_band(ts.arrival_secs[1] / 3600) as band
  from (select max(version_id) as id from service_day where service_date = %(d)s) ver
  join trip t on t.version_id = ver.id
  join service_day sd on sd.version_id = t.version_id and sd.service_id = t.service_id
                     and sd.service_date = %(d)s
  join trip_schedule ts on ts.trip_idx = t.trip_idx
  left join route r on r.version_id = t.version_id and r.route_id = t.route_id
), seen as (
  select distinct trip_idx from usable
), trips as (
  select s.route_key, s.band, count(*) as scheduled,
         count(*) filter (where c.trip_idx is null and u.trip_idx is not null) as observed,
         count(*) filter (where c.trip_idx is not null) as cancelled
  from sched s
  left join trip_cancellation c on c.service_date = %(d)s and c.trip_idx = s.trip_idx
  left join seen u on u.trip_idx = s.trip_idx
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
