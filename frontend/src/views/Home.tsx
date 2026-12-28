import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { getLeaderboard, getLeaderboardIndex, getMeta, getRoutes } from '../data/client'
import type { Meta, Route, RouteSummary, Stats } from '../data/contract'
import { Search } from '../components/Search'
import { Empty, Hundred, Notice, Plate, Status, Strip, StripKey, Toggle, routeFor } from '../components/ui'
import { fmtDate, fmtDateTime, fmtInt, fmtMonth, fmtRate, places, routeLabel } from '../lib/format'
import { MIN_OBS, isLowCoverage, network, per100, rankRoutes } from '../lib/stats'

/** Collector is "catching up" when its last flush is > 2 h before the export. */
export const isStale = (m: Meta) => !m.collector.last_flush_at || new Date(m.generated_at).getTime() - new Date(m.collector.last_flush_at).getTime() > 2 * 3600_000

const routeUrl = (id: string) => `/route/${encodeURIComponent(id)}`

function Network({ routes, meta }: { routes: RouteSummary[]; meta: Meta }) {
  const s = network(routes)
  const p = per100(s)
  if (!p) return null
  return (
    <section className="wrap grid items-start gap-x-16 gap-y-8 pt-20 lg:grid-cols-[2fr_3fr]">
      <div className="space-y-5">
        <h2 className="text-4xl sm:text-5xl">{p.early > p.late ? 'Edmonton buses run early more often than late' : 'Edmonton buses run late more often than early'}</h2>
        <p className="max-w-prose text-xl leading-snug">Each square is one stop arrival in 100, across every route we can measure, over the last 28 days.</p>
        <p className="max-w-prose text-soft">On time means up to {Math.abs(meta.on_time_window.min_secs / 60)} minute early or {meta.on_time_window.max_secs / 60} minutes late. Anything earlier counts against the route, because you can miss a bus that leaves early.</p>
      </div>
      <Hundred s={s} />
    </section>
  )
}

function Row({ route, s }: { route: Route; s: Stats }) {
  return (
    <li className="border-b border-line">
      <Link to={routeUrl(route.route_id)} className="grid grid-cols-[4.5rem_1fr] items-center gap-x-4 gap-y-2 py-3 leading-tight no-underline hover:bg-alt md:grid-cols-[4.5rem_minmax(0,2fr)_minmax(0,3fr)_7rem]">
        <Plate route={route} />
        <span className="font-semibold">{places(route.long_name).join(' – ')}</span>
        <span className="col-span-2 md:col-span-1"><Strip s={s} /></span>
        <span className="col-span-2 text-sm text-soft md:col-span-1 md:text-right">{s.trips_cancelled ? `${fmtRate(s.cancel_rate)} cancelled` : 'None cancelled'}</span>
      </Link>
    </li>
  )
}

const RECENT = 'recent'
function Ranking({ routes, meta }: { routes: RouteSummary[]; meta: Meta }) {
  const months = useQuery({ queryKey: ['lbIndex'], queryFn: getLeaderboardIndex }).data ?? []
  const [period, setPeriod] = useState(RECENT)
  const [side, setSide] = useState<'worst' | 'best'>('worst')
  const [regular, setRegular] = useState(true)
  const [all, setAll] = useState(false)
  const recent = period === RECENT
  const lb = useQuery({ queryKey: ['lb', period], queryFn: () => getLeaderboard(period), enabled: !recent })
  const ranked = rankRoutes(routes, meta, regular)
  const list = (rows: { route: Route; s: Stats }[]) => rows.length === 0 ? <Empty>No route has enough arrivals to rank yet (at least {fmtInt(MIN_OBS)}).</Empty> : (
    <>
      {rows.some((r) => isLowCoverage(r.s)) && <Notice>Our collector was down for part of this period, so these figures leave some hours out.</Notice>}
      <StripKey />
      <ol className="border-t-4 border-ink">{rows.map((r) => <Row key={r.route.route_id} {...r} />)}</ol>
    </>
  )
  const recentRows = (side === 'worst' ? ranked : [...ranked].reverse()).map((r) => ({ route: r as Route, s: r.last28 }))
  return (
    <section className="wrap space-y-6 pt-24">
      <h2 className="text-4xl sm:text-5xl">{side === 'worst' ? 'Least reliable routes' : 'Most reliable routes'}</h2>
      <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
        <Toggle label="Ranking" value={side} onChange={setSide} options={[{ v: 'worst', label: 'Least' }, { v: 'best', label: 'Most' }]} />
        <label className="font-bold">Period{' '}
          <select value={period} onChange={(e) => setPeriod(e.target.value)} className="ml-1 h-11 border-2 border-ink bg-ground px-3">
            <option value={RECENT}>Last 28 days</option>
            {months.map((x) => <option key={x.month} value={x.month}>{fmtMonth(x.month)}, 10 routes</option>)}
          </select>
        </label>
        {recent && <label className="flex min-h-11 items-center gap-2 font-bold"><input type="checkbox" checked={!regular} onChange={(e) => setRegular(!e.target.checked)} className="size-5 accent-ontime" />Include school and other infrequent routes</label>}
      </div>
      {recent ? list(all ? recentRows : recentRows.slice(0, 10)) : <Status q={lb} h="h-96">{(l) => list(l[side].map((r) => ({ route: routeFor(r.route, routes), s: r })))}</Status>}
      {recent && recentRows.length > 10 && (
        <button onClick={() => setAll(!all)} className="h-12 bg-ink px-6 font-bold text-ground active:translate-y-px">{all ? 'Show only 10 routes' : `Show all ${recentRows.length} routes`}</button>
      )}
      <p className="max-w-prose text-soft">Ranked by the share of arrivals on time. Routes with fewer than {fmtInt(MIN_OBS)} recorded arrivals are not ranked{recent && regular && ', and routes with fewer than 10 trips a day are left out unless you include them'}.</p>
    </section>
  )
}

export function Home() {
  const meta = useQuery({ queryKey: ['meta'], queryFn: getMeta })
  const routes = useQuery({ queryKey: ['routes'], queryFn: getRoutes })
  const busiest = [...(routes.data ?? [])].filter((r) => r.last28).sort((a, b) => b.last28!.n - a.last28!.n).slice(0, 8)
  const n = network(routes.data ?? []).n
  return (
    <>
      <section className="bg-sign pt-10 pb-14 text-sign-ink sm:pt-16 sm:pb-20">
        <div className="wrap space-y-8">
          <h1 className="text-[clamp(3.1rem,10.6vw,9.5rem)] leading-[.88]">How often your bus is on time</h1>
          <Search big />
          {busiest.length > 0 && (
            <div className="flex flex-wrap items-center gap-2">
              <span className="mr-2 font-bold">Busiest routes</span>
              {busiest.map((r) => <Link key={r.route_id} to={routeUrl(r.route_id)} aria-label={`Route ${routeLabel(r)}, ${r.long_name}`} className="flex h-11 min-w-14 items-center justify-center bg-sign-ink px-3 text-xl font-black text-white tabular-nums no-underline hover:bg-white hover:text-sign-ink active:translate-y-px"><span className="translate-y-[.06em]">{routeLabel(r)}</span></Link>)}
            </div>
          )}
          <div className="max-w-prose space-y-1 font-medium">
            <p>Edmonton Transit’s app shows where a bus is now. This site shows how it usually runs{n > 0 && <>, from {fmtInt(n)} stop arrivals in the last 28 days</>}.</p>
            {meta.data && <p>{meta.data.data_start ? <>Data since {fmtDate(meta.data.data_start)}, </> : <>No data collected yet, </>}last updated {fmtDateTime(meta.data.generated_at)}</p>}
            {meta.data && isStale(meta.data) && <p role="status">The collector is catching up, so the newest hours may be missing.</p>}
            {meta.error && <p role="alert">Couldn’t load data status: {meta.error.message}</p>}
          </div>
        </div>
      </section>
      <Status q={routes} h="h-96">{(r) => meta.data ? <><Network routes={r} meta={meta.data} /><Ranking routes={r} meta={meta.data} /></> : null}</Status>
    </>
  )
}
