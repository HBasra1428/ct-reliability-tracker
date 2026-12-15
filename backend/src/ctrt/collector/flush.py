"""Flush the buffer to Postgres in ONE transaction: stage (COPY) -> resolve in SQL -> upsert.

The schedule never enters collector memory. ``trip_id -> trip_idx`` uses the shared version rule
(``ctrt.gtfs_static.sql.VERSION_COVERS_DATE``: newest covering version that has the trip); the
scheduled time comes from ``trip_schedule`` arrays and the service-day anchor is the same
expression as view ``ctrt_observation_v`` (local noon - 12 h), parameterised by the agency zone.
"""

import json
import time
from dataclasses import dataclass, field

from ctrt.db import copy_rows, transaction
from ctrt.gtfs_static.sql import VERSION_COVERS_DATE

ANCHOR_EPOCH = (
    "extract(epoch from ((s.service_date + time '12:00') at time zone %(tz)s)"
    " - interval '12 hours')::bigint"
)

SETUP_SQL = """
create temp table obs_stage (
  service_date date not null, trip_id text not null, stop_sequence int not null,
  pred bigint, fsched bigint, mod_stop_id text, seen bigint not null, n int not null
) on commit drop;
create temp table cancel_stage (
  service_date date not null, trip_id text not null,
  first_seen bigint not null, last_seen bigint not null, n int not null
) on commit drop;
"""

RESOLVE_SQL = f"""
create temp table trip_res on commit drop as
select distinct on (s.service_date, s.trip_id) s.service_date, s.trip_id, t.trip_idx
from (select service_date, trip_id from obs_stage union
      select service_date, trip_id from cancel_stage) s
join schedule_version sv on {VERSION_COVERS_DATE.replace("%(service_date)s", "s.service_date")}
join trip t on t.version_id = sv.id and t.trip_id = s.trip_id
order by s.service_date, s.trip_id, sv.id desc;

"""

CLASSIFY_SQL = f"""
create temp table obs_res on commit drop as
select s.service_date, r.trip_idx, s.stop_sequence, s.pred, s.fsched, s.seen, s.n,
       a.anchor as anchor, a.anchor + ts.arrival_secs[p.pos] as sched_epoch,
       case when r.trip_idx is null then 'unknown_trip'
            when s.stop_sequence not between 0 and 32767 or p.pos is null
                 then 'unknown_stop_sequence'
            when s.mod_stop_id is not null and s.mod_stop_id is distinct from st.stop_id
                 then 'modified_stop_mismatch'
       end as reason
from obs_stage s
left join trip_res r on r.service_date = s.service_date and r.trip_id = s.trip_id
left join trip_schedule ts on ts.trip_idx = r.trip_idx
cross join lateral (select array_position(ts.stop_sequences, s.stop_sequence) as pos) p
left join stop st on st.stop_idx = ts.stop_idx[p.pos]
cross join lateral (select {ANCHOR_EPOCH} as anchor) a;
"""

UPSERT_OBS_SQL = """
insert into observation as o
  (service_date, trip_idx, stop_sequence, delay_secs, stop_rel, n_updates, last_seen_secs)
select service_date, trip_idx, stop_sequence::smallint, (pred - sched_epoch)::int,
       case when pred is null then 1 else 0 end, least(n, 32767)::smallint, (seen - anchor)::int
from obs_res where reason is null
on conflict (service_date, trip_idx, stop_sequence) do update set
  delay_secs     = case when excluded.last_seen_secs >= o.last_seen_secs
                        then excluded.delay_secs else o.delay_secs end,
  stop_rel       = case when excluded.last_seen_secs >= o.last_seen_secs
                        then excluded.stop_rel else o.stop_rel end,
  last_seen_secs = greatest(o.last_seen_secs, excluded.last_seen_secs),
  n_updates      = least(32767, o.n_updates::int + excluded.n_updates::int)::smallint
"""

UPSERT_CANCEL_SQL = """
insert into trip_cancellation as c (service_date, trip_idx, first_seen_at, last_seen_at, n_updates)
select s.service_date, r.trip_idx, to_timestamp(s.first_seen), to_timestamp(s.last_seen),
       least(s.n, 32767)::smallint
from cancel_stage s join trip_res r using (service_date, trip_id)
on conflict (service_date, trip_idx) do update set
  first_seen_at = least(c.first_seen_at, excluded.first_seen_at),
  last_seen_at  = greatest(c.last_seen_at, excluded.last_seen_at),
  n_updates     = least(32767, c.n_updates::int + excluded.n_updates::int)::smallint
"""

FETCH_COLS = [
    "fetched_at",
    "feed_timestamp",
    "ok",
    "duplicate",
    "http_status",
    "bytes",
    "entity_count",
    "stu_count",
    "error",
    "detail",
]


@dataclass
class FetchRecord:
    fetched_at: object  # aware datetime
    ok: bool
    feed_timestamp: object = None
    duplicate: bool = False
    http_status: int | None = None
    bytes: int | None = None
    entity_count: int | None = None
    stu_count: int | None = None
    error: str | None = None
    detail: dict | None = None

    def row(self):
        vals = [getattr(self, c) for c in FETCH_COLS]
        vals[-1] = json.dumps(self.detail) if self.detail else None
        return vals


@dataclass
class FlushStats:
    raw_updates: int = 0
    keys: int = 0
    upserted: int = 0
    unmatched: int = 0
    cancellations: int = 0
    duration_ms: int = 0
    detail: dict = field(default_factory=dict)


def flush(conn, buf, fetch_rows, tz: str, metrics: dict, polls: int) -> FlushStats:
    """Write ``buf`` and ``fetch_rows`` in one transaction. The caller clears them on success."""
    t0 = time.monotonic()
    st = FlushStats(raw_updates=buf.raw_updates, keys=buf.keys)
    with transaction(conn) as cur:
        cur.execute(SETUP_SQL)
        copy_rows(
            cur,
            "obs_stage",
            [
                "service_date",
                "trip_id",
                "stop_sequence",
                "pred",
                "fsched",
                "mod_stop_id",
                "seen",
                "n",
            ],
            buf.rows(),
        )
        copy_rows(
            cur,
            "cancel_stage",
            ["service_date", "trip_id", "first_seen", "last_seen", "n"],
            ((d, t, *v) for (d, t), v in buf.cancels.items()),
        )
        cur.execute(RESOLVE_SQL)
        cur.execute(CLASSIFY_SQL, {"tz": tz})
        sql_rejects = dict(
            cur.execute(
                "select reason, count(*) from obs_res where reason is not null group by 1"
            ).fetchall()
        )
        unknown_trips = cur.execute(
            "select count(*) from (select distinct service_date, trip_id from obs_stage) d "
            "where not exists (select 1 from trip_res r where r.service_date = d.service_date "
            "and r.trip_id = d.trip_id)"
        ).fetchone()[0]
        mismatch = cur.execute(
            "select count(*) from obs_res where reason is null and fsched is not null "
            "and fsched <> sched_epoch"
        ).fetchone()[0]
        cur.execute(UPSERT_OBS_SQL)
        st.upserted = cur.rowcount
        cur.execute(UPSERT_CANCEL_SQL)
        st.cancellations = cur.rowcount
        st.unmatched = sum(sql_rejects.values())
        cancel_unknown = len(buf.cancels) - st.cancellations
        st.detail = {
            **metrics,
            "flush_rejects": sql_rejects,  # distinct trip-stops, resolved in SQL
            "unknown_trips": unknown_trips,
            "unknown_cancel_trips": cancel_unknown,
            "sched_time_mismatch": mismatch,  # our scheduled time != the feed's scheduled_time
            "dropped_by_cap": buf.dropped,
        }
        copy_rows(cur, "fetch_log", FETCH_COLS, (r.row() for r in fetch_rows))
        st.duration_ms = int((time.monotonic() - t0) * 1000)
        cur.execute(
            "insert into flush_log (flushed_at, polls, raw_updates, buffered_keys, upserted, "
            "unmatched, cancellations, duration_ms, ok, detail) "
            "values (clock_timestamp(), %s, %s, %s, %s, %s, %s, %s, true, %s)",
            (
                polls,
                st.raw_updates,
                st.keys,
                st.upserted,
                st.unmatched,
                st.cancellations,
                st.duration_ms,
                json.dumps(st.detail),
            ),
        )
        for t in ("obs_stage", "cancel_stage", "trip_res", "obs_res"):
            cur.execute(f"drop table {t}")
    return st
