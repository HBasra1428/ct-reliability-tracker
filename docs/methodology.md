# Methodology

The site's Methodology page (`frontend/src/views/Methodology.tsx`) says the same thing; keep the two in step.

## What "delay" means
Edmonton Transit publishes **predicted** arrival times, not confirmed ones. For every stop of every trip we keep the
agency's last prediction made before the vehicle reached the stop, and subtract the scheduled time. That is a
**proxy for the real delay, not a measurement of it**. It is a commonly used proxy, and it can be wrong when the
agency's last prediction was itself off.

## On time
A stop counts as on time when the delay is from 60 seconds early to 5 minutes late, both ends included
(`ON_TIME_MIN_SECS = -60`, `ON_TIME_MAX_SECS = 300`). Early means more than 60 s early, late means more than 300 s late.
Histograms use 1-minute bins, so the window can be changed later without re-collecting.

## Time bands
By the stop's **scheduled** time, in service-day hours: Early 04:00-07:00, AM peak 07:00-09:00, Midday 09:00-15:00,
PM peak 15:00-18:00, Evening 18:00-22:00, Night 22:00-28:00 (the after-midnight hours of the same service day).
Weekday and weekend are reported separately; public holidays count as weekdays (not special-cased).

## Service days
A trip leaving at 00:40 on Saturday night belongs to Friday's service day, at 24:40. Service days start at midnight
local time (local noon minus 12 hours) and are never inferred from the wall clock.

## Low-confidence predictions
If the last prediction for a stop was made more than 10 minutes (`MAX_PRED_LEAD_SECS = 600`) before the predicted
arrival, the vehicle probably left the feed early and the number is stale. These rows are **left out** of every delay
statistic and counted in `n_low_conf`, so the share removed is always visible. A prediction updated after the
predicted arrival (negative lead) is kept. Raw rows are never changed.

## Cancelled and missing trips (survivorship bias)
A cancelled trip produces no delays, so a route that cancels its worst runs would look *more* punctual. For each route
and band we therefore also count trips **scheduled** (from the timetable), **observed** (at least one usable
prediction), **cancelled** (the agency said so and it never ran) and **missing** (scheduled minus observed minus cancelled).
A trip counts as cancelled only if it has no usable observation that day: one cancelled and then reinstated is
observed, and its delays are kept. Skipped stops are counted (`n_skipped`), not timed. Trips the agency adds
that are not in the timetable (ADDED) are not included.

## Coverage
Our collector can be down. `coverage` is the share of minutes in the band (and, per day, in 04:00-04:00) in which at
least one poll of the feed succeeded. A trip that is missing while coverage is low is a gap in **our** data, not
a cancellation. The site shows a warning when coverage is below 95%. `missing_rate` therefore uses only date/route/band rows
with coverage of at least 95%, and is empty when there are none. The trip counts and `cancel_rate` still cover every row.

**Not measured:** some scheduled routes never appear in ETS's realtime feed: the Capital, Metro and Valley LRT lines and
route 10 (Leduc - Nisku - EIA), checked 2026-12-28. Their `missing_rate` is null and their pages say so. The rule is
automatic: a route counts as measured as soon as it has been seen once.

## Retention
Raw observations are kept `RETENTION_DAYS` (10) and only after the day has been rolled up. Rollups keep counts and a
delay histogram, so multi-day percentiles are merged from histograms (accurate to one 1-minute bin).

## Ranking with and without cancellations
Run on a month of rollups. "Ignoring" ranks by `n_on_time / n`. "Counting" multiplies that by the share of
scheduled trips that were not cancelled, so a route that cancels its bad runs loses ground:

```sql
with r as (
  select route_key,
         sum(n_on_time)::float / nullif(sum(n), 0)                                        as ontime_ignoring_cancels,
         sum(trips_observed)::float / nullif(sum(trips_scheduled), 0)                     as observed_share,
         sum(trips_cancelled)::float / nullif(sum(trips_scheduled), 0)                    as cancel_rate,
         sum(n_on_time)::float / nullif(sum(n), 0)
           * (1 - sum(trips_cancelled)::float / nullif(sum(trips_scheduled), 0))          as ontime_counting_cancels
  from route_daily_rollup
  where service_date >= date_trunc('month', current_date - 1) and service_date < current_date
  group by 1 having sum(n) >= 500
)
select route_key, round(100 * ontime_ignoring_cancels) as pct_ignoring, round(100 * ontime_counting_cancels) as pct_counting,
       round(100 * cancel_rate, 1) as cancel_pct,
       rank() over (order by ontime_ignoring_cancels)  as worst_rank_ignoring,
       rank() over (order by ontime_counting_cancels)  as worst_rank_counting
from r order by worst_rank_counting limit 10;
```

## Data and licence
Contains information licensed under the [Open Government Licence – City of Edmonton](https://data.edmonton.ca/stories/s/City-of-Edmonton-Open-Data-Terms-of-Use/msh8-if28/). Independent project, not affiliated with the City of Edmonton or ETS.
