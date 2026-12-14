"""docs/plan.md section 4: every table and primary key exists after migration."""

import psycopg
import pytest

PRIMARY_KEYS = {
    "schedule_version": ["id"],
    "route": ["version_id", "route_id"],
    "stop": ["version_id", "stop_id"],
    "trip": ["version_id", "trip_id"],
    "service_day": ["version_id", "service_date", "service_id"],
    "scheduled_stop_time": ["version_id", "trip_id", "stop_sequence"],
    "observation": ["service_date", "trip_id", "stop_sequence"],
    "trip_cancellation": ["service_date", "trip_id"],
    "fetch_log": ["fetched_at"],
    "flush_log": ["flushed_at"],
    "route_daily_rollup": ["service_date", "route_id", "time_band"],
    "stop_hour_profile": ["stop_id", "day_type", "hour"],
    "schema_migrations": ["version"],
}


def primary_key_columns(db, table: str) -> list[str]:
    rows = db.execute(
        """
        select a.attname
        from pg_index i
        join pg_attribute a on a.attrelid = i.indrelid and a.attnum = any(i.indkey)
        where i.indrelid = %s::regclass and i.indisprimary
        order by array_position(i.indkey::int2[], a.attnum)
        """,
        (f"public.{table}",),
    ).fetchall()
    return [r[0] for r in rows]


def test_exactly_the_planned_tables_exist(db):
    tables = {
        r[0]
        for r in db.execute(
            "select table_name from information_schema.tables"
            " where table_schema = 'public' and table_type = 'BASE TABLE'"
        )
    }
    assert tables == set(PRIMARY_KEYS)


@pytest.mark.parametrize(("table", "pk"), PRIMARY_KEYS.items())
def test_primary_key(db, table, pk):
    assert primary_key_columns(db, table) == pk


def test_migration_0001_is_recorded(db):
    assert db.execute("select version from schema_migrations").fetchall() == [("0001_init",)]


def test_observation_requires_delay_unless_skipped(db):
    db.execute(
        "insert into schedule_version (feed_hash, source_url, start_date, end_date)"
        " values ('h', 'u', '2026-01-01', '2026-12-31')"
    )

    def insert(seq: int, observed, delay, relationship: int):
        db.execute(
            "insert into observation (service_date, trip_id, stop_sequence, stop_id, route_id,"
            " version_id, scheduled_arrival, observed_arrival, delay_secs, stop_relationship,"
            " last_seen_at) values ('2026-12-13', 't1', %s, 's1', 'r1', 1, now(), %s, %s, %s,"
            " now())",
            (seq, observed, delay, relationship),
        )

    insert(1, None, None, 1)  # SKIPPED: no times is fine
    with pytest.raises(psycopg.errors.CheckViolation):
        insert(2, None, None, 0)  # SCHEDULED must carry observed_arrival and delay_secs
