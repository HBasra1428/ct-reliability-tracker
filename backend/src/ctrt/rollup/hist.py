"""The one definition of the delay histogram bins (plan section 4).

SQL mirror: ctrt_delay_bin (migration 0005).

Bin 0 = delay < -600 s; bins 1..40 = 60 s wide from -600; bin 41 = >= 1800 s.
"""

BIN_EDGES = tuple(range(-600, 1801, 60))  # 41 finite edges -> 42 bins
N_BINS = len(BIN_EDGES) + 1


def bin_index(delay_secs: int) -> int:
    return min(N_BINS - 1, max(0, (delay_secs + 600) // 60 + 1))


def merge(hists) -> list[int]:
    hists = [list(h) for h in hists]
    if any(len(h) != N_BINS for h in hists):
        raise ValueError(f"every histogram must have {N_BINS} bins")
    return [sum(col) for col in zip(*hists, strict=True)] if hists else [0] * N_BINS


def percentile(hist, q: float) -> float | None:
    """Linear interpolation inside the bin holding rank q*n; the open-ended bins use their edge."""
    n = sum(hist)
    if n == 0:
        return None
    target, cum = q * n, 0
    for i, c in enumerate(hist):
        if c and cum + c >= target:
            if i == 0:
                return float(BIN_EDGES[0])
            if i == N_BINS - 1:
                return float(BIN_EDGES[-1])
            return BIN_EDGES[i - 1] + 60 * (target - cum) / c
        cum += c
    raise AssertionError("unreachable: q must be in [0, 1]")
