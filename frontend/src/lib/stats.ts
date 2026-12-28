import type { Meta, RouteSummary, Stats } from '../data/contract'
import { fmtDelay, fmtPct, fmtRate } from './format'

export interface Tile { key: string; label: string; value: string; help: string; empty: boolean }

/** Stats → KPI tiles. n = 0 gives explicit "n/a" values, never 0. */
export function statsToTiles(s: Stats): Tile[] {
  const t = (key: string, label: string, v: string, help: string, empty = s.n === 0): Tile => ({ key, label, value: v, help, empty })
  return [
    t('on_time', 'On time', fmtPct(s.on_time_pct), 'Arrivals from 1 minute early to 5 minutes late.'),
    t('p50', 'Typical delay', fmtDelay(s.p50_delay_secs), 'Half of arrivals were later than this and half were earlier, in minutes:seconds.'),
    t('p90', 'Slowest 1 in 10', fmtDelay(s.p90_delay_secs), '1 arrival in 10 was this late or later.'),
    t('cancel', 'Cancelled trips', fmtRate(s.cancel_rate), `${s.trips_cancelled} of ${s.trips_scheduled} scheduled trips were cancelled.`, s.cancel_rate == null),
    t('missing', 'Missing trips', fmtRate(s.missing_rate), 'Scheduled and not cancelled, but never seen in the feed. Counts only the hours our collector was running.', s.missing_rate == null),
  ]
}
export const isLowCoverage = (s: Stats) => s.coverage != null && s.coverage < 95

/** Whole arrivals out of 100, always adding up to 100. null when nothing was observed. */
export function per100(s: Pick<Stats, 'on_time_pct' | 'late_pct'>): { early: number; on: number; late: number } | null {
  if (s.on_time_pct == null || s.late_pct == null) return null
  const on = Math.round(s.on_time_pct), late = Math.min(100 - on, Math.round(s.late_pct))
  return { early: 100 - on - late, on, late }
}

/** One entry per calendar day, null where there is no data, so a line chart breaks instead of bridging the gap. */
export function fillDays<T extends { service_date: string; on_time_pct: number | null }>(days: T[]): { date: Date; on_time_pct: number | null }[] {
  if (!days.length) return []
  const at = new Map(days.map((d) => [Date.parse(d.service_date), d.on_time_pct]))
  const first = Math.min(...at.keys()), last = Math.max(...at.keys())
  return Array.from({ length: (last - first) / 86_400_000 + 1 }, (_, i) => first + i * 86_400_000).map((t) => ({ date: new Date(t), on_time_pct: at.get(t) ?? null }))
}

/** All routes together, weighted by arrivals. */
export function network(routes: RouteSummary[]) {
  const seen = routes.flatMap((r) => (r.last28?.n ? [r.last28] : []))
  const n = seen.reduce((a, s) => a + s.n, 0)
  const pct = (k: 'on_time_pct' | 'late_pct') => (n ? seen.reduce((a, s) => a + s.n * (s[k] ?? 0), 0) / n : null)
  return { n, on_time_pct: pct('on_time_pct'), late_pct: pct('late_pct') }
}

export const MIN_OBS = 500 // same floor as the monthly leaderboard export
const MIN_TRIPS_PER_DAY = 10
/** Routes with enough arrivals, least on time first. `regular` leaves out school specials and other routes with a few trips a day. */
export function rankRoutes(routes: RouteSummary[], meta: Meta, regular: boolean): (RouteSummary & { last28: Stats })[] {
  const span = meta.data_start && meta.data_end ? (Date.parse(meta.data_end) - Date.parse(meta.data_start)) / 86_400_000 + 1 : 28
  const days = Math.min(28, span)
  return routes
    .filter((r): r is RouteSummary & { last28: Stats } => r.last28 != null && r.last28.n >= MIN_OBS && r.last28.on_time_pct != null && (!regular || r.last28.trips_scheduled >= MIN_TRIPS_PER_DAY * days))
    .sort((a, b) => a.last28.on_time_pct! - b.last28.on_time_pct! || (b.last28.p90_delay_secs ?? 0) - (a.last28.p90_delay_secs ?? 0))
}
