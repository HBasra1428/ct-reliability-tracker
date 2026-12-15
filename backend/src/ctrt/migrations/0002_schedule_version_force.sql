-- W2: `ctrt import-schedule --force` re-imports an unchanged zip as a NEW version (same
-- trip_ids, history untouched), so feed_hash can no longer be unique. The importer still skips an
-- unchanged zip by looking the hash up; the index keeps that lookup cheap.
alter table schedule_version drop constraint schedule_version_feed_hash_key;
create index schedule_version_feed_hash_idx on schedule_version (feed_hash);
