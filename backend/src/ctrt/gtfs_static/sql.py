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
