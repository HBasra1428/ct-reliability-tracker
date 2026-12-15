"""In-memory merge of snapshots: last snapshot wins per trip-stop; ``seen`` = feed header ts."""

import heapq
from dataclasses import dataclass, field

N_MAX = 32767  # observation.n_updates is smallint


@dataclass
class Buffer:
    cap: int = 400_000
    # (date, trip_id) -> {seq: (pred|None, feed_sched|None, mod_stop_id|None, seen, n)}
    stops: dict = field(default_factory=dict)
    # (date, trip_id) -> [first_seen, last_seen, n]
    cancels: dict = field(default_factory=dict)
    keys: int = 0
    raw_updates: int = 0  # stop updates received since the last clear
    dropped: int = 0

    def add(self, ex, header_ts: int) -> None:
        self.raw_updates += ex.stu_count
        for key, seqs in ex.stops.items():
            mine = self.stops.setdefault(key, {})
            for seq, (pred, fsched, mod) in seqs.items():
                old = mine.get(seq)
                if old is None:
                    self.keys += 1
                    n = 1
                else:
                    n = min(old[4] + 1, N_MAX)
                mine[seq] = (pred, fsched, mod, header_ts, n)
        for key in ex.cancels:
            c = self.cancels.get(key)
            if c is None:
                self.cancels[key] = [header_ts, header_ts, 1]
            else:
                c[0], c[1], c[2] = min(c[0], header_ts), max(c[1], header_ts), min(c[2] + 1, N_MAX)

    @property
    def full(self) -> bool:
        return self.keys >= self.cap

    def trim(self) -> int:
        """Flush keeps failing and the cap is hit: drop the oldest entries (down to 90%)."""
        excess = self.keys - int(self.cap * 0.9)
        if excess <= 0:
            return 0
        oldest = heapq.nsmallest(
            excess, ((v[3], k, s) for k, seqs in self.stops.items() for s, v in seqs.items())
        )
        for _, k, s in oldest:
            del self.stops[k][s]
            if not self.stops[k]:
                del self.stops[k]
        self.keys -= len(oldest)
        self.dropped += len(oldest)
        return len(oldest)

    def rows(self):
        for (date, tid), seqs in self.stops.items():
            for seq, (pred, fsched, mod, seen, n) in seqs.items():
                yield date, tid, seq, pred, fsched, mod, seen, n

    def clear(self) -> None:
        self.stops, self.cancels, self.keys, self.raw_updates = {}, {}, 0, 0
