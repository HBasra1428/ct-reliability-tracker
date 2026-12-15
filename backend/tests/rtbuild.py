"""Build small synthetic GTFS-RT snapshots for the collector tests."""

from google.transit import gtfs_realtime_pb2 as pb

SKIPPED = pb.TripUpdate.StopTimeUpdate.SKIPPED
SCHEDULED = pb.TripDescriptor.SCHEDULED


def stu(seq, dep=None, arr=None, stop_id="s", sched=None, skipped=False):
    u = pb.TripUpdate.StopTimeUpdate(stop_sequence=seq, stop_id=stop_id)
    if skipped:
        u.schedule_relationship = SKIPPED
    if dep is not None:
        u.departure.time = dep
        if sched is not None:
            u.departure.scheduled_time = sched
    if arr is not None:
        u.arrival.time = arr
    return u


def entity(trip_id, date, stus, *, modified=False, rel=SCHEDULED):
    e = pb.FeedEntity(id=trip_id)
    t = e.trip_update.trip
    if modified:
        t.modified_trip.affected_trip_id = trip_id
        t.modified_trip.start_date = date
        t.modified_trip.start_time = "10:00:00"
    elif trip_id:
        t.trip_id, t.start_date = trip_id, date
    t.schedule_relationship = rel
    e.trip_update.stop_time_update.extend(stus)
    return e


def snapshot(ts, *entities, version="2.0"):
    m = pb.FeedMessage()
    if version:
        m.header.gtfs_realtime_version = version
    if ts is not None:
        m.header.timestamp = ts
    m.entity.extend(entities)
    return m
