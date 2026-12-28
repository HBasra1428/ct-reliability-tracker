import type { ReactNode } from 'react'
import type { UseQueryResult } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import type { Route, Stats } from '../data/contract'
import { NotFound } from '../data/client'
import type { Tile } from '../lib/stats'
import { fmtInt, fmtRate, routeLabel } from '../lib/format'
import { isLowCoverage } from '../lib/stats'

export const Skeleton = ({ h = 'h-24' }: { h?: string }) => (
  <div role="status" aria-label="Loading" className={`${h} animate-pulse rounded-lg bg-slate-200 dark:bg-slate-800`} />
)

export function ErrorState({ error, retry }: { error: Error; retry: () => void }) {
  return (
    <div role="alert" className="rounded-lg border border-red-300 bg-red-50 p-4 text-sm dark:border-red-900 dark:bg-red-950">
      <p className="font-medium">Couldn’t load this data.</p>
      <p className="text-slate-600 dark:text-slate-400">{error.message}</p>
      <button onClick={retry} className="mt-2 rounded border border-slate-400 px-3 py-1 hover:bg-white dark:hover:bg-slate-900">Retry</button>
    </div>
  )
}

export const Empty = ({ children }: { children: ReactNode }) => (
  <p className="rounded-lg border border-dashed border-slate-300 p-4 text-sm text-slate-600 dark:border-slate-700 dark:text-slate-400">{children}</p>
)

/** Loading / error / not-found / data states for one query. */
export function Status<T>({ q, notFound, h, children }: { q: UseQueryResult<T>; notFound?: ReactNode; h?: string; children: (d: T) => ReactNode }) {
  if (q.isPending) return <Skeleton h={h} />
  if (q.error) return q.error instanceof NotFound && notFound ? <Empty>{notFound}</Empty> : <ErrorState error={q.error} retry={() => void q.refetch()} />
  return <>{children(q.data)}</>
}

export function RouteBadge({ route }: { route: Route }) {
  const c = route.color
  const dark = c ? [0, 2, 4].reduce((a, i) => a + parseInt(c.slice(i, i + 2), 16) * [0.299, 0.587, 0.114][i / 2], 0) < 150 : true
  return (
    <span className="inline-block min-w-12 rounded px-2 py-0.5 text-center text-sm font-bold" style={{ background: c ? `#${c}` : '#475569', color: dark ? '#fff' : '#0f172a' }}>
      {routeLabel(route)}
    </span>
  )
}

export function Toggle<T extends string | number>({ value, options, onChange, label }: { value: T; options: { v: T; label: string }[]; onChange: (v: T) => void; label: string }) {
  return (
    <div role="group" aria-label={label} className="inline-flex overflow-hidden rounded-lg border border-slate-300 dark:border-slate-700">
      {options.map((o) => (
        <button key={o.v} aria-pressed={o.v === value} onClick={() => onChange(o.v)}
          className={`px-3 py-1.5 text-sm ${o.v === value ? 'bg-blue-700 font-medium text-white' : 'hover:bg-slate-100 dark:hover:bg-slate-800'}`}>
          {o.label}
        </button>
      ))}
    </div>
  )
}

export function Tiles({ tiles }: { tiles: Tile[] }) {
  return (
    <dl className="grid grid-cols-2 gap-3 md:grid-cols-5">
      {tiles.map((t) => (
        <div key={t.key} className="rounded-lg border border-slate-200 p-3 dark:border-slate-800">
          <dt className="text-sm text-slate-600 dark:text-slate-400">{t.label}</dt>
          <dd className={`text-2xl font-semibold tabular-nums ${t.empty ? 'text-slate-500 dark:text-slate-400' : ''}`}>{t.value}</dd>
          <dd className="mt-1 text-xs text-slate-600 dark:text-slate-400">{t.empty && t.value === 'n/a' ? 'No data for this period.' : t.help}</dd>
        </div>
      ))}
    </dl>
  )
}

/** The honest-numbers line shown under every set of stats. */
export function StatsNote({ s }: { s: Stats }) {
  return (
    <div className="space-y-2 text-sm text-slate-600 dark:text-slate-400">
      <p>
        Based on <b>n = {fmtInt(s.n)}</b> stop arrivals{s.n_low_conf > 0 && <> (plus {fmtInt(s.n_low_conf)} low-confidence predictions excluded)</>}
        {' '}and {fmtInt(s.trips_scheduled)} scheduled trips ({fmtInt(s.trips_cancelled)} cancelled, {fmtInt(s.trips_observed)} observed). Collector coverage {fmtRate(s.coverage)}.
      </p>
      {isLowCoverage(s) && (
        <p role="note" className="rounded border border-amber-400 bg-amber-50 p-2 text-amber-900 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-200">
          Coverage is below 95%: the collector was down for part of this period, so some trips were never seen. That is a gap in our data, not good service. The missing-trips rate leaves those hours out.
        </p>
      )}
    </div>
  )
}

/** Leaderboard and trip files carry only the route key; label it from routes.json, falling back to the key. */
export const routeFor = (key: string, routes?: Route[]): Route => routes?.find((r) => r.route_id === key) ?? { route_id: key, short_name: null, long_name: null, route_type: null, color: null }

export const RouteLink = ({ route }: { route: Route }) => (
  <Link to={`/route/${encodeURIComponent(route.route_id)}`} className="inline-flex items-center gap-2">
    <RouteBadge route={route} /> <span>{route.long_name}</span>
  </Link>
)
