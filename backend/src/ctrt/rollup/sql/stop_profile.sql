-- Rolling per-stop hourly profile over service dates %(start)s..%(end)s; window_start/window_end are
-- the real first/last dates with data. Groups under 20 rows are dropped.
with x as (
  select v.service_date, v.stop_id,
         case when extract(isodow from v.service_date) >= 6 then 1 else 0 end as day_type,
         (v.scheduled_secs / 3600)::smallint as hour, v.route_key, v.delay_secs
  from ctrt_observation_v v
  where v.service_date between %(start)s and %(end)s
    and v.stop_rel = 0 and v.stop_id is not null and v.scheduled_secs is not null
    and v.lead_secs <= %(lead)s
)
insert into stop_hour_profile (stop_id, day_type, hour, window_start, window_end, n, n_on_time,
                               p10, p25, p50, p75, p90, route_ids)
select stop_id, day_type, hour, (select min(service_date) from x), (select max(service_date) from x),
       count(*),
       count(*) filter (where delay_secs between %(lo)s and %(hi)s),
       round(percentile_cont(0.10) within group (order by delay_secs))::int,
       round(percentile_cont(0.25) within group (order by delay_secs))::int,
       round(percentile_cont(0.50) within group (order by delay_secs))::int,
       round(percentile_cont(0.75) within group (order by delay_secs))::int,
       round(percentile_cont(0.90) within group (order by delay_secs))::int,
       array_agg(distinct route_key order by route_key)
from x
group by 1, 2, 3
having count(*) >= 20
