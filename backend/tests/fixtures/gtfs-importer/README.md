Hand-written mini GTFS feed for the W2 importer tests (owned by W2; W0's `gtfs-mini` is separate).
`tests/test_gtfs_static.py` zips this folder at runtime. Nothing here is real Calgary data.

- `calendar.txt`: WK = Mon-Fri, WE = Sat-Sun, 2027-01-04 (Mon) .. 2027-01-15 (Fri).
- `calendar_dates.txt`: WE added on Mon 2027-01-11; WK removed on Wed 2027-01-06.
  Expected `service_day` rows: WK 9 + WE 3 = 12.
- `T_LATE` has times >= 24:00:00 (24:40:00 = 88800 s).
- `T_BLANK` has blank `arrival_time`s: one blank arrival with a departure, two fully blank.
- `stops.txt` has padded lat/lon like the real feed. There is no `feed_info.txt`.
