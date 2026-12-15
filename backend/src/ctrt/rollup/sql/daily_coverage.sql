-- Coverage of one service date: local 04:00 to 04:00 next day = 1440 minutes, each "covered" by an ok poll.
with w as (
  select ((%(d)s::date + time '12:00') at time zone %(tz)s) - interval '8 hours' as s
), covered as (
  select distinct floor(extract(epoch from f.fetched_at - w.s) / 60)::int as m
  from fetch_log f, w
  where f.ok and f.fetched_at >= w.s and f.fetched_at < w.s + interval '24 hours'
), gaps as (
  select g, g - row_number() over (order by g) as island
  from generate_series(0, 1439) g
  where g not in (select m from covered)
), runs as (
  select count(*) as len from gaps group by island
)
insert into daily_coverage (service_date, coverage, gap_minutes, longest_gap_minutes,
                            ok_polls, expected_polls)
select %(d)s::date,
       round((1440 - (select count(*) from gaps)) / 1440.0, 3),
       (select count(*) from gaps),
       coalesce((select max(len) from runs), 0),
       (select count(*) from fetch_log f, w
         where f.ok and f.fetched_at >= w.s and f.fetched_at < w.s + interval '24 hours'),
       %(expected)s
