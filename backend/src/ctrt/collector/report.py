"""``ctrt report``: the Gate B numbers for one service date."""

from datetime import date, timedelta

from ctrt.config import get_settings
from ctrt.db import connect
from ctrt.timeutil import service_day_anchor


def run(service_date: date | None) -> int:
    s = get_settings()
    conn = connect("report")
    q = lambda sql, *p: conn.execute(sql, p).fetchone()  # noqa: E731
    if service_date is None:
        service_date = q("select max(service_date) from observation")[0]
        if service_date is None:
            print("no observations yet")
            return 1
    d = service_date
    t0 = service_day_anchor(d, s.agency_tz)
    t1 = t0 + timedelta(hours=24)
    n, trips, one, p5, p25, p50, p75, p95, huge = q(
        "select count(*), count(distinct trip_idx), count(*) filter (where n_updates = 1), "
        "percentile_cont(0.05) within group (order by delay_secs), "
        "percentile_cont(0.25) within group (order by delay_secs), "
        "percentile_cont(0.5) within group (order by delay_secs), "
        "percentile_cont(0.75) within group (order by delay_secs), "
        "percentile_cont(0.95) within group (order by delay_secs), "
        "count(*) filter (where abs(delay_secs) > 7200) "
        "from observation where service_date = %s",
        d,
    )
    skipped = q("select count(*) from observation where service_date=%s and stop_rel=1", d)[0]
    lead_hi, lead_neg = q(
        "select count(*) filter (where lead_secs > %s), count(*) filter (where lead_secs < 0) "
        "from ctrt_observation_v where service_date = %s and stop_rel = 0",
        s.max_pred_lead_secs,
        d,
    )
    canc = q("select count(*) from trip_cancellation where service_date=%s", d)[0]
    raw, keys, ups, unm, fl, fl_ok, bef, mism = q(
        "select coalesce(sum(raw_updates),0), coalesce(sum(buffered_keys),0), "
        "coalesce(sum(upserted),0), coalesce(sum(unmatched),0), count(*), "
        "count(*) filter (where ok), "
        "coalesce(sum((detail->>'before_header')::int),0), "
        "coalesce(sum((detail->>'sched_time_mismatch')::int),0) "
        "from flush_log where flushed_at >= %s and flushed_at < %s",
        t0,
        t1,
    )
    polls, ok, dup, nbytes = q(
        "select count(*), count(*) filter (where ok), count(*) filter (where duplicate), "
        "coalesce(sum(bytes),0) from fetch_log where fetched_at >= %s and fetched_at < %s",
        t0,
        t1,
    )
    gap = q(
        "select max(g) from (select fetched_at - lag(fetched_at) over (order by fetched_at) g "
        "from fetch_log where ok and fetched_at >= %s and fetched_at < %s) x",
        t0,
        t1,
    )[0]
    rej: dict[str, int] = {}
    for (detail,) in conn.execute(
        "select detail->'flush_rejects' from flush_log where flushed_at >= %s and flushed_at < %s",
        (t0, t1),
    ):
        for k, v in (detail or {}).items():
            rej[k] = rej.get(k, 0) + v
    pct = lambda a, b: f"{100 * a / b:.1f}%" if b else "n/a"  # noqa: E731
    f = lambda x: "n/a" if x is None else f"{x:.0f}"  # noqa: E731
    print(f"service date {d}  (wall window {t0:%Y-%m-%d %H:%M}Z .. +24h)")
    print(f"observations      {n}  distinct trips {trips}  skipped stops {skipped}")
    print(f"n_updates = 1     {pct(one, n)}")
    print(f"delay secs        p5 {f(p5)}  p25 {f(p25)}  p50 {f(p50)}  p75 {f(p75)}  p95 {f(p95)}")
    print(f"|delay| > 2 h     {huge}   (should be ~0; else pitfall #2)")
    print(
        f"lead > {s.max_pred_lead_secs} s      {pct(lead_hi, n - skipped)} of timed rows"
        f"   post-pass (lead < 0) {pct(lead_neg, n - skipped)}"
    )
    print(f"cancellations     {canc}")
    print(
        f"flushes           {fl} ({fl_ok} ok)  raw_updates {raw}  buffered_keys {keys}  "
        f"upserted {ups}"
    )
    print(f"dedup ratio       {raw / keys:.1f}x" if keys else "dedup ratio       n/a")
    print(f"unmatched         {unm} = {pct(unm, keys)} of buffered keys   by reason {rej}")
    print(f"updates before header {bef}   our schedule != feed scheduled_time {mism} trip-stops")
    print(
        f"fetch_log         {polls} polls  ok {pct(ok, polls)}  duplicate {pct(dup, polls)}  "
        f"longest gap between ok fetches {gap}"
    )
    print(f"downloaded        {nbytes / 1e6:.1f} MB")
    conn.close()
    return 0
