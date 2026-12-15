"""Merge rollup rows into ``Stats``. Counts are summed and histograms merged; ratios are
recomputed from the sums, never averaged."""

from ctrt.export.models import Stats

# shortcut: duplicate of ctrt.rollup.hist until W5 merges; switch then.
# Bins (plan section 4): 0 = < -600 s; 1..40 = [-600 + 60(i-1), -600 + 60i); 41 = >= +1800 s.
N_BINS = 42


def _edges(i: int) -> tuple[int, int]:
    """Finite edges of bin ``i``; the under/overflow bins collapse to their one finite edge."""
    if i == 0:
        return -600, -600
    if i == N_BINS - 1:
        return 1800, 1800
    lo = -600 + 60 * (i - 1)
    return lo, lo + 60


def hist_merge(hists) -> list[int]:
    out = [0] * N_BINS
    for h in hists:
        for i, c in enumerate(h):
            out[i] += c
    return out


def hist_percentile(hist: list[int], q: float) -> int | None:
    """Linear interpolation inside the bin that holds the q-quantile; None when empty."""
    total = sum(hist)
    if total == 0:
        return None
    target, seen = q * total, 0
    for i, c in enumerate(hist):
        if c and seen + c >= target:
            lo, hi = _edges(i)
            return round(lo + (target - seen) / c * (hi - lo))
        seen += c
    return round(_edges(N_BINS - 1)[0])  # unreachable for q <= 1


def _pct(num: int, den: int) -> float | None:
    return round(100 * num / den, 1) if den else None


def stats(rows) -> Stats:
    """``rows``: route_daily_rollup dicts. Empty input gives n = 0 and nulls."""
    rows = list(rows)
    s = {k: sum(r[k] for r in rows) for k in (
        "n", "n_on_time", "n_early", "n_late", "n_low_conf",
        "trips_scheduled", "trips_observed", "trips_cancelled",
    )}  # fmt: skip
    hist = hist_merge(r["delay_hist"] for r in rows)
    sched = s["trips_scheduled"]
    cov = sum(float(r["coverage"]) * r["trips_scheduled"] for r in rows)  # trip-weighted
    return Stats(
        n=s["n"],
        on_time_pct=_pct(s["n_on_time"], s["n"]),
        early_pct=_pct(s["n_early"], s["n"]),
        late_pct=_pct(s["n_late"], s["n"]),
        p50_delay_secs=hist_percentile(hist, 0.5),
        p90_delay_secs=hist_percentile(hist, 0.9),
        trips_scheduled=sched,
        trips_observed=s["trips_observed"],
        trips_cancelled=s["trips_cancelled"],
        cancel_rate=_pct(s["trips_cancelled"], sched),
        missing_rate=_pct(sched - s["trips_observed"] - s["trips_cancelled"], sched),
        coverage=round(100 * cov / sched, 1) if sched else None,
        n_low_conf=s["n_low_conf"],
    )
