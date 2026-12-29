"""Raw SQL for the export. One connection, set-based reads; the only raw-table read is trips."""

from datetime import date

import psycopg
from psycopg.rows import dict_row


def rows(conn: psycopg.Connection, sql: str, *params) -> list[dict]:
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(sql, params).fetchall()


def rollup_rows(conn):
    return rows(
        conn,
        "select service_date, route_key, time_band, n, n_on_time, n_early, n_late, n_low_conf,"
        " delay_hist, trips_scheduled, trips_observed, trips_cancelled, coverage,"
        # false = the agency never publishes this route (e.g. LRT), so its trips are not "missing"
        " bool_or(trips_observed + trips_cancelled + n_low_conf > 0)"
        " over (partition by route_key) as in_feed"
        " from route_daily_rollup order by service_date",
    )


def routes_ref(conn):
    """Newest schedule version wins for each public route number."""
    return rows(
        conn,
        "select distinct on (coalesce(short_name, route_id)) coalesce(short_name, route_id) as key,"
        " short_name, long_name, route_type, color from route"
        " order by coalesce(short_name, route_id), version_id desc",
    )


def stops_ref(conn):
    return rows(
        conn,
        "select distinct on (stop_id) stop_id, stop_code, name, lat, lon from stop"
        " order by stop_id, version_id desc",
    )


def profile_rows(conn):
    return rows(conn, "select * from stop_hour_profile order by stop_id, day_type, hour")


def coverage_rows(conn):
    return rows(
        conn,
        "select service_date, coverage, gap_minutes, longest_gap_minutes"
        " from daily_coverage order by service_date",
    )


def meta_rows(conn):
    version = rows(
        conn,
        "select id, start_date, end_date from schedule_version order by imported_at desc limit 1",
    )
    flush = rows(
        conn,
        "select max(flushed_at) filter (where ok) as last_flush_at,"
        " 100.0 * count(*) filter (where ok and flushed_at > now() - interval '24 hours')"
        " / nullif(count(*) filter (where flushed_at > now() - interval '24 hours'), 0)"
        " as flush_ok_24h_pct from flush_log",
    )[0]
    flush["last_feed_timestamp"] = conn.execute(
        "select max(feed_timestamp) from fetch_log"
        " where ok and fetched_at > now() - interval '7 days'"
    ).fetchone()[0]
    return (version[0] if version else None), flush


def timeline_dates(conn, days: int) -> list[date]:
    return [
        r["service_date"]
        for r in rows(
            conn,
            "select service_date from (select distinct service_date from observation"
            " union select distinct service_date from trip_cancellation) d"
            " order by service_date desc limit %s",
            days,
        )
    ]


def cancelled_trips(conn, day: date):
    return rows(
        conn,
        "select c.trip_idx, t.trip_id, coalesce(r.short_name, t.route_id) as route_key,"
        " t.headsign, t.direction_id, ts.arrival_secs[1] as first_secs"
        " from trip_cancellation c join trip t on t.trip_idx = c.trip_idx"
        " left join route r on r.version_id = t.version_id and r.route_id = t.route_id"
        " left join trip_schedule ts on ts.trip_idx = c.trip_idx where c.service_date = %s",
        day,
    )


def observed_trips(conn, day: date):
    """One row per trip, stops as arrays: this read is most of Neon's 5 GB/month transfer."""
    return rows(
        conn,
        "select coalesce(v.route_key, v.route_id) as route_key, v.trip_idx, v.trip_id,"
        " t.headsign, t.direction_id,"
        " array_agg(v.stop_sequence order by v.stop_sequence) as seq,"
        " array_agg(v.stop_id order by v.stop_sequence) as stop_id,"
        " array_agg(v.scheduled_secs order by v.stop_sequence) as sched_secs,"
        " array_agg(v.delay_secs order by v.stop_sequence) as delay,"
        " array_agg(v.n_updates order by v.stop_sequence) as n_updates,"
        " array_agg(v.stop_rel order by v.stop_sequence) as rel,"
        " array_agg(v.lead_secs order by v.stop_sequence) as lead"
        " from ctrt_observation_v v join trip t on t.trip_idx = v.trip_idx"
        " where v.service_date = %s group by 1, 2, 3, 4, 5 order by 1, 2",
        day,
    )
