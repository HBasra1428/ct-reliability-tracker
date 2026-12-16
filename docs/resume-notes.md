# Resume notes (for the lead; not linked from the README)

Real numbers only. Production figures are as of 2026-12-15 (queried by the lead on Neon production at 23:50 UTC). `TODO` = number does not exist yet; run the named query once the data is there.

## Bullet 1: ingestion and dedup
Built a transit reliability platform ingesting Edmonton Transit's GTFS-Realtime feed every 60 s on a $0/month stack (own PC, Neon, GitHub Actions/Pages); **322,083 observations** in the first ~21 h, **237 routes** with rollups; idempotent upserts and in-memory dedup cut write volume by **TODO(number: production dedup, `sum(raw_updates)::float/sum(upserted)` from flush_log)**. Measured before launch: 68.6× on a real 45-min capture at 30 s polling (34× at 60 s; ~100× full-day estimate, feed-findings §5).
- 1,155 fetches / 122 failed (an ETS outage; the collector recovered unattended); 67 flushes, 0 failed; DB 116.5 MB of 1 GB.
- Later, replace with: "N million observations" once the count is in the millions (TODO(number: `select count(*) from observation` plus rolled-up totals, `sum(n)` from route_daily_rollup)).

## Bullet 2: service days and versioned schedules
Designed versioned schedule imports and service-day-aware time handling for GTFS times past 24:00. Real scale: **90,831 stop times in 2,603 trips** are at or past 24:00 (max hour 28), 3,147,890 stop times / 96,062 trips imported in 27.5 s at 140 MB peak RSS (plan D8). Impact of the bug it prevents: TODO(number: after-midnight trips' delay distribution before vs after the fix, from the Gate B review).

## Bullet 3: survivorship bias
Separated cancelled and missing trips from late ones in the on-time metric. Ranking change: TODO(number: run the query at the end of docs/methodology.md on a month of rollups; quote how many of the worst 10 change and the largest rank move).

## Other quotable facts
- Reboot test: with the shutdown-flush script the gap was about 2 min, versus 6.1 min before it.
- Storage plan: `RETENTION_DAYS = 10` fits under 70% of 1 GB (565 MB projected at launch, feed-findings §6); observation row 85.4 B.
- Feed facts: 97.4% of stop updates carry `departure`, 2.2% `arrival`; 11.3% of trip updates identify the trip only through `modified_trip`.
- Switched agency from Calgary to ETS on 2026-12-14 with config-only changes (pipeline is agency-neutral).
