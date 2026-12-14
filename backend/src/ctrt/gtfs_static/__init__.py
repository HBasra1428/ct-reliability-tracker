"""Static GTFS schedule: versioned importer (W2). Nothing here ever mutates an existing version."""

from datetime import date

import psycopg

from ctrt.gtfs_static.sql import ACTIVE_VERSIONS_SQL, TRIP_LOOKUP_SQL, VERSION_COVERS_DATE

__all__ = ["ACTIVE_VERSIONS_SQL", "VERSION_COVERS_DATE", "active_versions", "resolve_trips"]


def active_versions(conn: psycopg.Connection, service_date: date) -> list[int]:
    """Ids of the schedule versions whose date range covers ``service_date``, newest first.

    Uses the shared rule in :mod:`ctrt.gtfs_static.sql` (inclusive ``start_date``/``end_date``).
    More than one id is normal around a schedule change: try them in order and use the first
    that contains the trip. Returns ``[]`` if no version covers the date.
    """
    rows = conn.execute(ACTIVE_VERSIONS_SQL, {"service_date": service_date}).fetchall()
    return [r[0] for r in rows]


def resolve_trips(
    conn: psycopg.Connection, service_date: date, trip_ids: list[str]
) -> dict[str, tuple[int, int]]:
    """``trip_id -> (trip_idx, version_id)`` from the newest version covering ``service_date``
    that contains the trip. Unknown trip_ids are absent from the result."""
    rows = conn.execute(
        TRIP_LOOKUP_SQL, {"service_date": service_date, "trip_ids": list(trip_ids)}
    ).fetchall()
    return {t: (idx, v) for t, idx, v in rows}
