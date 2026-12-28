import type { CSSProperties, ReactNode } from 'react'
import type { UseQueryResult } from '@tanstack/react-query'
import type { Route, Stats } from '../data/contract'
import { NotFound } from '../data/client'
import { fmtInt, fmtRate, routeLabel } from '../lib/format'
import { isLowCoverage, per100, statsToTiles } from '../lib/stats'
import { plate } from '../lib/colors'

export const Skeleton = ({ h = 'h-24' }: { h?: string }) => (
  <div role="status" aria-label="Loading" className={`${h} animate-pulse bg-alt`} />
)

export function ErrorState({ error, retry }: { error: Error; retry: () => void }) {
  return (
    <div role="alert" className="bg-alt p-5">
      <p className="text-xl font-bold">This data didn’t load.</p>
      <p className="text-soft">{error.message}</p>
      <button onClick={retry} className="mt-3 h-11 bg-ink px-5 font-bold text-ground active:translate-y-px">Try again</button>
    </div>
  )
}

export const Empty = ({ children }: { children: ReactNode }) => <p className="max-w-prose bg-alt p-5">{children}</p>

/** A yellow service notice, as taped to a stop. */
export const Notice = ({ children }: { children: ReactNode }) => <p role="note" className="max-w-prose bg-sign px-5 py-4 font-medium text-sign-ink">{children}</p>

/** Loading / error / not-found / data states for one query. */
export function Status<T>({ q, notFound, h, children }: { q: UseQueryResult<T>; notFound?: ReactNode; h?: string; children: (d: T) => ReactNode }) {
  if (q.isPending) return <Skeleton h={h} />
  if (q.error) return q.error instanceof NotFound && notFound ? <Empty>{notFound}</Empty> : <ErrorState error={q.error} retry={() => void q.refetch()} />
  return <>{children(q.data)}</>
}

/** The route number in the route's own colour. */
export const Plate = ({ route, big = false }: { route: Route; big?: boolean }) => (
  <span className={`inline-flex shrink-0 items-center justify-center rounded-xs font-black tabular-nums ${big ? 'h-16 min-w-20 px-4 text-4xl' : 'h-9 min-w-14 px-2 text-xl'}`} style={plate(route.color)}>
    <span className="translate-y-[.06em]">{routeLabel(route)}</span>
  </span>
)

export function Toggle<T extends string | number>({ value, options, onChange, label }: { value: T; options: { v: T; label: string }[]; onChange: (v: T) => void; label: string }) {
  return (
    <div role="group" aria-label={label} className="inline-flex border-2 border-ink">
      {options.map((o) => (
        <button key={o.v} aria-pressed={o.v === value} onClick={() => onChange(o.v)}
          className={`h-11 px-4 font-bold ${o.v === value ? 'bg-ink text-ground' : 'hover:bg-alt'}`}>
          {o.label}
        </button>
      ))}
    </div>
  )
}

const PARTS = [
  { k: 'early', label: 'early', box: 'bg-early', text: 'text-on-early' },
  { k: 'on', label: 'on time', box: 'bg-ontime', text: 'text-on-ontime' },
  { k: 'late', label: 'late', box: 'bg-late', text: 'text-on-late' },
] as const
type Split = Pick<Stats, 'on_time_pct' | 'late_pct'>
const say = (p: { early: number; on: number; late: number }) => `Out of 100 arrivals: ${p.early} early, ${p.on} on time, ${p.late} late`

/** One square per arrival in 100, with the three counts. The site's main picture. */
export function Hundred({ s }: { s: Split }) {
  const p = per100(s)
  if (!p) return null
  const cells = PARTS.flatMap((x) => Array.from({ length: p[x.k] }, () => x.box))
  return (
    <div>
      <div className="hundred" role="img" aria-label={say(p)}>{cells.map((c, i) => <i key={i} className={c} style={{ '--i': i } as CSSProperties} />)}</div>
      <dl className="mt-5 grid grid-cols-3 gap-3" aria-hidden="true">
        {PARTS.map((x) => (
          <div key={x.k} className="flex flex-col">
            <dt className="order-2 flex items-center gap-2 font-bold"><span className={`size-3.5 ${x.box}`} />{x.label}</dt>
            <dd className="text-5xl leading-none font-black tabular-nums sm:text-6xl">{p[x.k]}</dd>
          </div>
        ))}
      </dl>
    </div>
  )
}

/** The same split as a single bar, for lists. The on-time share carries its number. */
export function Strip({ s, tall = false }: { s: Split; tall?: boolean }) {
  const p = per100(s)
  if (!p) return null
  return (
    <span role="img" aria-label={say(p)} className={`flex w-full gap-0.5 ${tall ? 'h-9' : 'h-6'}`}>
      {PARTS.map((x) => p[x.k] > 0 && (
        <span key={x.k} className={`flex items-center overflow-hidden px-1.5 font-bold tabular-nums ${x.box} ${x.text} ${tall ? 'text-lg' : 'text-sm'}`} style={{ width: `${p[x.k]}%` }}>
          {p[x.k] >= 12 && <span className="translate-y-[.06em]">{p[x.k]}</span>}
        </span>
      ))}
    </span>
  )
}
export const StripKey = () => (
  <p className="flex flex-wrap gap-x-5 gap-y-1 font-bold"><span className="w-full sm:w-auto">Out of 100 arrivals:</span>{PARTS.map((x) => <span key={x.k} className="flex items-center gap-2"><span className={`size-3.5 ${x.box}`} />{x.label}</span>)}</p>
)

/** The remaining figures, set like a fares table. On time is left out: the squares already say it. */
export function Figures({ s }: { s: Stats }) {
  return (
    <dl className="border-t-4 border-ink">
      {statsToTiles(s).filter((t) => t.key !== 'on_time').map((t) => (
        <div key={t.key} className="grid grid-cols-[1fr_auto] items-baseline gap-x-6 border-b border-line py-4">
          <dt className="text-xl font-bold">{t.label}</dt>
          <dd className={`text-3xl font-black tabular-nums ${t.empty ? 'text-soft' : ''}`}>{t.value}</dd>
          <dd className="col-span-2 max-w-prose text-soft">{t.empty && t.value === 'n/a' ? 'No data for this period.' : t.help}</dd>
        </div>
      ))}
    </dl>
  )
}

/** Sample size and coverage, shown under every set of figures. */
export function StatsNote({ s }: { s: Stats }) {
  return (
    <div className="space-y-4">
      <p className="max-w-prose text-soft">
        Based on n = {fmtInt(s.n)} stop arrivals{s.n_low_conf > 0 && <> ({fmtInt(s.n_low_conf)} low-confidence predictions left out)</>}
        {' '}and {fmtInt(s.trips_scheduled)} scheduled trips: {fmtInt(s.trips_observed)} observed, {fmtInt(s.trips_cancelled)} cancelled. Collector coverage {fmtRate(s.coverage)}.
      </p>
      {isLowCoverage(s) && <Notice>Our collector was down for part of this period, so some trips were never recorded. That is a gap in our data and says nothing about the service.</Notice>}
    </div>
  )
}

/** Leaderboard and trip files carry only the route key; label it from routes.json, falling back to the key. */
export const routeFor = (key: string, routes?: Route[]): Route => routes?.find((r) => r.route_id === key) ?? { route_id: key, short_name: null, long_name: null, route_type: null, color: null }
