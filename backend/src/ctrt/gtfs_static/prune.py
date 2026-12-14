"""Delete schedule versions that nothing needs any more."""

import logging
from datetime import date

import psycopg

from ctrt.db import transaction

log = logging.getLogger(__name__)

# A version is deletable only if ALL hold:
#  (a) it is not the newest version,
#  (b) no observation / trip_cancellation row references it (those FKs have no cascade),
#  (c) its end_date is in the past (so a version covering today is never deleted).
_CANDIDATES = """
select v.id
from schedule_version v
where v.id <> (select max(id) from schedule_version)
  and v.end_date < %(today)s
  and not exists (select 1 from observation o join trip t on t.trip_idx = o.trip_idx
                  where t.version_id = v.id)
  and not exists (select 1 from trip_cancellation c join trip t on t.trip_idx = c.trip_idx
                  where t.version_id = v.id)
order by v.id
"""


def prune_schedules(conn: psycopg.Connection, today: date, *, dry_run: bool = False) -> list[int]:
    """Delete (or with ``dry_run`` just list) prunable versions. Child rows cascade."""
    with transaction(conn) as cur:
        ids = [r[0] for r in cur.execute(_CANDIDATES, {"today": today}).fetchall()]
        if ids and not dry_run:
            cur.execute("delete from schedule_version where id = any(%s)", (ids,))
    log.info("prune-schedules: %s %s", "would delete" if dry_run else "deleted", ids or "nothing")
    return ids
