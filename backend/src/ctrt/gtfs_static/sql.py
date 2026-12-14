"""SQL shared by everything that has to agree on "which schedule version applies on a date".

W2 (``active_versions``) and W3 (the collector's join) both use these constants, so there is
exactly one definition of the rule.

Rule: a version applies to ``service_date`` when ``start_date <= service_date <= end_date``
(both inclusive; the range is the min/max of ``calendar`` + ``calendar_dates`` or ``feed_info``).
Several versions can cover one date (a newer import overlapping an older one); they are ordered
newest first (highest ``id``), and the newest one that actually has the trip should win.
"""

# Boolean expression. Bind a ``service_date`` parameter (``%(service_date)s``) and alias the
# table as ``sv``: ``select ... from schedule_version sv where {VERSION_COVERS_DATE}``.
VERSION_COVERS_DATE = "sv.start_date <= %(service_date)s and %(service_date)s <= sv.end_date"

ACTIVE_VERSIONS_SQL = (
    f"select sv.id from schedule_version sv where {VERSION_COVERS_DATE} order by sv.id desc"
)

# --- Trip lookup for the collector (S2 layout, docs/plan.md section 4a) ---------------------------
#
# (service_date, trip_id) -> trip_idx of the NEWEST covering version that has the trip. Bind
# ``service_date`` and ``trip_ids`` (a list of text). One row per trip_id found; trips unknown to
# every covering version are simply absent (count them as "unmatched").
TRIP_LOOKUP_SQL = f"""
select distinct on (t.trip_id) t.trip_id, t.trip_idx, t.version_id
from schedule_version sv
join trip t on t.version_id = sv.id
where {VERSION_COVERS_DATE}
  and t.trip_id = any(%(trip_ids)s)
order by t.trip_id, sv.id desc
"""

# Position of a GTFS stop_sequence inside a trip's arrays (1-based, NULL if the trip has no such
# stop). stop_sequences may be non-contiguous, so never use stop_sequence as the position.
# Use with ``trip_schedule ts``: ``select {STOP_POSITION_EXPR} from trip_schedule ts ...``.
STOP_POSITION_EXPR = "array_position(ts.stop_sequences, %(stop_sequence)s::int)"

# Scheduled arrival, seconds from the service-day anchor (may exceed 86400). ``pos`` is the
# position above. Example: ``select ts.arrival_secs[pos]``.
SCHEDULED_SECS_EXPR = "ts.arrival_secs[{pos}]"

# One-shot form for a single (service_date, trip_id, stop_sequence): trip_idx, version, position,
# scheduled_secs and stop_idx. No row if the trip is unknown; ``pos``/``scheduled_secs`` NULL if
# the stop_sequence is not in the trip.
STOP_LOOKUP_SQL = f"""
select t.trip_idx, t.version_id, p.pos, ts.arrival_secs[p.pos] as scheduled_secs,
       ts.stop_idx[p.pos] as stop_idx
from (
  select t.trip_idx, t.version_id
  from schedule_version sv join trip t on t.version_id = sv.id
  where {VERSION_COVERS_DATE} and t.trip_id = %(trip_id)s
  order by sv.id desc limit 1
) t
join trip_schedule ts on ts.trip_idx = t.trip_idx
cross join lateral (select {STOP_POSITION_EXPR} as pos) p
"""
