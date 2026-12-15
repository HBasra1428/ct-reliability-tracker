-- Rolling per-stop hourly profile over service dates %(start)s..%(end)s. Groups under 20 rows are dropped.
insert into stop_hour_profile (stop_id, day_type, hour, window_start, window_end, n, n_on_time,
                               p10, p25, p50, p75, p90, route_ids)
select x.stop_id, x.day_type, x.hour, %(start)s::date, %(end)s::date, count(*),
       count(*) filter (where x.delay_secs between %(lo)s and %(hi)s),
       round(percentile_cont(0.10) within group (order by x.delay_secs))::int,
       round(percentile_cont(0.25) within group (order by x.delay_secs))::int,
       round(percentile_cont(0.50) within group (order by x.delay_secs))::int,
       round(percentile_cont(0.75) within group (order by x.delay_secs))::int,
       round(percentile_cont(0.90) within group (order by x.delay_secs))::int,
       array_agg(distinct x.route_key order by x.route_key)
from (
  select v.stop_id, case when extract(isodow from v.service_date) >= 6 then 1 else 0 end as day_type,
         (v.scheduled_secs / 3600)::smallint as hour, v.route_key, v.delay_secs
  from ctrt_observation_v v
  left join trip_cancellation c on c.service_date = v.service_date and c.trip_idx = v.trip_idx
  where v.service_date between %(start)s and %(end)s and c.trip_idx is null
    and v.stop_rel = 0 and v.stop_id is not null and v.scheduled_secs is not null
    and v.lead_secs <= %(lead)s
) x
group by 1, 2, 3
having count(*) >= 20
