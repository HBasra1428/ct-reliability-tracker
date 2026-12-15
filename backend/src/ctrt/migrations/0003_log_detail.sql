-- W3: reject counters by reason and other per-poll / per-flush metrics, queryable by `ctrt report`.
alter table fetch_log add column detail jsonb;
alter table flush_log add column detail jsonb;
