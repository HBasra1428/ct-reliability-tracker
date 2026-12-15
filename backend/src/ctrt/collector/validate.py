"""Header validation (spec pitfall #5)."""

FUTURE_SKEW_SECS = 60
STALE_SECS = 300


def check_header(msg, now: float, last_ts: int) -> tuple[str, int | None]:
    """-> (verdict, header timestamp). verdict: ok | stale | duplicate | invalid:<why>.

    ``duplicate`` covers an equal OR older timestamp (an out-of-order snapshot is never ingested).
    """
    if not msg.header.HasField("gtfs_realtime_version"):
        return "invalid:no_version", None
    if not msg.header.HasField("timestamp") or msg.header.timestamp <= 0:
        return "invalid:no_timestamp", None
    ts = msg.header.timestamp
    if ts > now + FUTURE_SKEW_SECS:
        return "invalid:future_timestamp", ts
    if ts <= last_ts:
        return "duplicate", ts
    return ("stale" if now - ts > STALE_SECS else "ok"), ts
