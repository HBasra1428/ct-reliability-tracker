import type { Stats } from '../data/contract'
import { fmtDelay, fmtPct, fmtRate } from './format'

export interface Tile { key: string; label: string; value: string; help: string; empty: boolean }

/** Stats → KPI tiles. n = 0 gives explicit "n/a" values, never 0. */
export function statsToTiles(s: Stats): Tile[] {
  const t = (key: string, label: string, v: string, help: string, empty = s.n === 0): Tile => ({ key, label, value: v, help, empty })
  return [
    t('on_time', 'On time', fmtPct(s.on_time_pct), 'Share of stop arrivals within the on-time window (1 min early to 5 min late).'),
    t('p50', 'Median delay', fmtDelay(s.p50_delay_secs), 'Half of arrivals were later than this, half earlier. Minutes:seconds.'),
    t('p90', 'Slow-day delay (p90)', fmtDelay(s.p90_delay_secs), '1 arrival in 10 was this late or worse.'),
    t('cancel', 'Cancelled trips', fmtRate(s.cancel_rate), `${s.trips_cancelled} of ${s.trips_scheduled} scheduled trips were cancelled.`, s.cancel_rate == null),
    t('missing', 'Missing trips', fmtRate(s.missing_rate), 'Scheduled, never cancelled, but never seen in the feed. Counts only time bands when our collector was running (95%+ coverage).', s.missing_rate == null),
  ]
}
export const isLowCoverage = (s: Stats) => s.coverage != null && s.coverage < 95
