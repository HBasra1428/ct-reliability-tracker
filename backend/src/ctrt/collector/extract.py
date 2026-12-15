"""One decoded snapshot -> per-trip-stop updates, cancellations and reject counters.

Edmonton quirks (docs/feed-findings.md): the prediction is ``departure.time`` (``arrival.time``
only on the last stop); ~11% of trip updates carry their identity in ``modified_trip``; the same
trip appears in several entities per snapshot; ``direction_id`` / ``route_id`` are unusable.
"""

from collections import Counter
from dataclasses import dataclass, field

from google.transit import gtfs_realtime_pb2 as pb

from ctrt.timeutil import parse_service_date

TRIP_CANCELED = pb.TripDescriptor.CANCELED
TRIP_ADDED = pb.TripDescriptor.ADDED
STOP_SKIPPED = pb.TripUpdate.StopTimeUpdate.SKIPPED
STOP_NO_DATA = pb.TripUpdate.StopTimeUpdate.NO_DATA
MAX_TIME_SKEW = 12 * 3600  # measured feed range is -6.9 h .. +9.4 h around the header


@dataclass
class Extracted:
    # (date, trip_id) -> {seq: (pred_epoch, feed_sched_epoch, mod_stop_id)}; each may be None
    # pred None = SKIPPED. mod_stop_id is set only for modified_trip updates (checked at flush).
    stops: dict = field(default_factory=dict)
    cancels: set = field(default_factory=set)  # {(service_date, trip_id)}
    rejects: Counter = field(default_factory=Counter)  # per stop update / entity, by reason
    stu_count: int = 0
    entity_count: int = 0
    before_header: int = 0  # accepted updates whose time is earlier than the header


def _identity(trip) -> tuple[str, str, bool] | str:
    """-> (trip_id, start_date, plain) or a reject reason."""
    if trip.HasField("trip_id") and trip.trip_id:
        tid, sd, plain = trip.trip_id, trip.start_date, True
    elif trip.HasField("modified_trip") and trip.modified_trip.affected_trip_id:
        m = trip.modified_trip
        tid, sd, plain = m.affected_trip_id, m.start_date, False
    else:
        return "no_trip_id"
    if "\x00" in tid or "\x00" in sd:
        return "bad_id"  # NUL breaks COPY
    return (tid, sd, plain) if sd else "no_start_date"


def extract(msg) -> Extracted:
    out = Extracted()
    header_ts = msg.header.timestamp
    for ent in msg.entity:
        if not ent.HasField("trip_update"):
            continue
        out.entity_count += 1
        tu = ent.trip_update
        ident = _identity(tu.trip)
        if isinstance(ident, str):
            out.rejects[ident] += 1
            continue
        tid, sd, plain = ident
        try:
            date = parse_service_date(sd)
        except ValueError:
            out.rejects["bad_start_date"] += 1
            continue
        key = (date, tid)
        rel = tu.trip.schedule_relationship
        if rel == TRIP_CANCELED:
            out.cancels.add(key)
            continue
        if rel != pb.TripDescriptor.SCHEDULED:  # ADDED / DUPLICATED / ...: nothing to compare to
            out.rejects[f"trip_{pb.TripDescriptor.ScheduleRelationship.Name(rel).lower()}"] += 1
            continue
        out.stu_count += len(tu.stop_time_update)
        seqs = out.stops.setdefault(key, {})
        for stu in tu.stop_time_update:
            seq = stu.stop_sequence
            if not stu.HasField("stop_sequence"):
                out.rejects["no_stop_sequence"] += 1
                continue
            if stu.schedule_relationship == STOP_NO_DATA:
                out.rejects["stop_no_data"] += 1
                continue
            ev = None
            if stu.schedule_relationship != STOP_SKIPPED:
                ev = stu.departure if stu.departure.HasField("time") else stu.arrival
                if not ev.HasField("time"):
                    out.rejects["no_time"] += 1
                    continue
            # plain entity beats a modified_trip entity for the same trip within one snapshot
            if not plain and seq in seqs and seqs[seq][2] is None:
                continue
            pred = ev.time if ev else None
            if (
                pred is not None and abs(pred - header_ts) > MAX_TIME_SKEW
            ) or "\x00" in stu.stop_id:
                out.rejects["bad_time" if "\x00" not in stu.stop_id else "bad_id"] += 1
                continue
            if pred is not None and pred < header_ts:
                out.before_header += 1
            seqs[seq] = (
                pred,
                ev.scheduled_time if ev and ev.HasField("scheduled_time") else None,
                None if plain else stu.stop_id,
            )
    for key in out.cancels:  # a canceled trip has no usable stop updates
        out.stops.pop(key, None)
    return out
