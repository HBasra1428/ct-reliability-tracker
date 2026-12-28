"""Merge rollup rows into ``Stats``. Counts are summed and histograms merged; ratios are
recomputed from the sums, never averaged."""

from ctrt.export.models import Stats
from ctrt.rollup.hist import merge, percentile

MIN_COVERAGE = 0.95  # same line as the site's low-coverage warning


def _p(hist, q) -> int | None:
    v = percentile(hist, q)
    return None if v is None else round(v)


def _pct(num: int, den: int) -> float | None:
    return round(100 * num / den, 1) if den else None


def stats(rows) -> Stats:
    """``rows``: route_daily_rollup dicts. Empty input gives n = 0 and nulls."""
    rows = list(rows)
    s = {k: sum(r[k] for r in rows) for k in (
        "n", "n_on_time", "n_early", "n_late", "n_low_conf",
        "trips_scheduled", "trips_observed", "trips_cancelled",
    )}  # fmt: skip
    hist = merge(r["delay_hist"] for r in rows)
    sched = s["trips_scheduled"]
    cov = sum(float(r["coverage"]) * r["trips_scheduled"] for r in rows)  # trip-weighted
    # Trips we could not have seen (collector down, route not in the feed) are not missing trips.
    covered = [r for r in rows if r["in_feed"] and float(r["coverage"]) >= MIN_COVERAGE]
    covered_sched = sum(r["trips_scheduled"] for r in covered)
    covered_seen = sum(r["trips_observed"] + r["trips_cancelled"] for r in covered)
    return Stats(
        n=s["n"],
        on_time_pct=_pct(s["n_on_time"], s["n"]),
        early_pct=_pct(s["n_early"], s["n"]),
        late_pct=_pct(s["n_late"], s["n"]),
        p50_delay_secs=_p(hist, 0.5),
        p90_delay_secs=_p(hist, 0.9),
        trips_scheduled=sched,
        trips_observed=s["trips_observed"],
        trips_cancelled=s["trips_cancelled"],
        cancel_rate=_pct(s["trips_cancelled"], sched),
        missing_rate=_pct(covered_sched - covered_seen, covered_sched),
        coverage=round(100 * cov / sched, 1) if sched else None,
        n_low_conf=s["n_low_conf"],
    )
