-- W5: SQL mirrors of ctrt.rollup.hist.bin_index and ctrt.timeutil.time_band (tests assert equality),
-- plus the daily_coverage table. No new index: the observation PK already leads with service_date.

-- Bin 0 = delay < -600 s; bins 1..40 = 60 s wide from -600; bin 41 = >= 1800 s.
create function ctrt_delay_bin(d int) returns int language sql immutable parallel safe as
$$ select least(41, greatest(0, floor((d + 600) / 60.0)::int + 1)) $$;

-- Service-day hour -> time band (plan section 4).
create function ctrt_time_band(h int) returns int language sql immutable parallel safe as
$$ select case when h >= 4 and h < 7 then 0 when h >= 7 and h < 9 then 1
               when h >= 9 and h < 15 then 2 when h >= 15 and h < 18 then 3
               when h >= 18 and h < 22 then 4 else 5 end $$;

create table daily_coverage (
  service_date        date primary key,
  coverage            numeric(4,3) not null,  -- share of the 1440 minutes (04:00 to 04:00) with an ok poll
  gap_minutes         int not null,
  longest_gap_minutes int not null,
  ok_polls            int not null,
  expected_polls      int not null
);
