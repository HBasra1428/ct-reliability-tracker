import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useParams } from 'react-router-dom'
import * as Plot from '@observablehq/plot'
import { getMeta, getRoute, getRoutes, getTrips } from '../data/client'
import type { Meta, RouteFile, Stats, WindowKey } from '../data/contract'
import { ChartCard } from '../components/PlotFigure'
import { Empty, RouteBadge, Status, StatsNote, Tiles, Toggle } from '../components/ui'
import { usePalette, heat } from '../lib/colors'
import { fmtBandTime, fmtClock, fmtDate, fmtDelay, fmtPct, fmtRate } from '../lib/format'
import { statsToTiles } from '../lib/stats'

const WINDOWS = [{ v: '7d' as const, label: '7 days' }, { v: '28d' as const, label: '28 days' }, { v: '90d' as const, label: '90 days' }]

function HeatGrid({ file, win, meta }: { file: RouteFile; win: WindowKey; meta: Meta }) {
  const sc = file.windows[win]
  const cell = (dt: number, b: number) => sc.by_band.find((x) => x.day_type === dt && x.time_band === b)
  return (
    <section className="space-y-2">
      <h2 className="font-semibold">On-time % by time of day</h2>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[22rem] border-separate border-spacing-1 text-center text-sm tabular-nums">
          <thead><tr><th /><th scope="col" className="font-medium">Weekday</th><th scope="col" className="font-medium">Weekend</th></tr></thead>
          <tbody>
            {meta.time_bands.map((b) => (
              <tr key={b.id}>
                <th scope="row" className="pr-2 text-left font-medium">{b.label}<span className="block text-xs font-normal text-slate-600 dark:text-slate-400">{fmtBandTime(b.start)}–{fmtBandTime(b.end)}</span></th>
                {[0, 1].map((dt) => {
                  const c = cell(dt, b.id)
                  if (!c || c.n === 0 || c.on_time_pct == null) return <td key={dt} className="hatch rounded p-2 text-xs text-slate-600 dark:text-slate-400">no data</td>
                  const h = heat(c.on_time_pct)
                  return <td key={dt} className="rounded p-2" style={{ background: h.bg, color: h.fg }}><b>{fmtPct(c.on_time_pct, 0)}</b><span className="block text-xs opacity-90">n = {c.n.toLocaleString('en-CA')}</span></td>
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-slate-600 dark:text-slate-400">Hatched cells: the route had no observed arrivals in that slot (for example no weekend service). Darker blue = more on time.</p>
    </section>
  )
}

function DailyCharts({ file, win }: { file: RouteFile; win: WindowKey }) {
  const p = usePalette()
  const sc = file.windows[win]
  const days = useMemo(() => file.daily.filter((d) => d.service_date >= sc.from && d.service_date <= sc.to).map((d) => ({ ...d, date: new Date(d.service_date + 'T00:00:00Z'), low: d.coverage != null && d.coverage < 95, cancel_pct: d.cancel_rate })), [file, sc])
  const lowDays = days.filter((d) => d.low)
  const base = { x: { type: 'utc' as const, label: null }, marginLeft: 44, height: 220 }
  const onTime = useMemo<Plot.PlotOptions>(() => ({
    ...base, y: { domain: [0, 100], label: 'On time %', grid: true },
    marks: [
      Plot.ruleX(lowDays, { x: 'date', stroke: p.muted, strokeOpacity: 0.4, strokeWidth: 6 }),
      Plot.line(days, { x: 'date', y: 'on_time_pct', stroke: p.blue, strokeWidth: 2 }),
      Plot.dot(days, { x: 'date', y: 'on_time_pct', fill: p.blue, r: 2.5, tip: true, title: (d) => `${d.service_date}\nOn time ${fmtPct(d.on_time_pct)}\nn = ${d.n}\nCoverage ${fmtRate(d.coverage)}` }),
    ],
  }), [days, lowDays, p]) // eslint-disable-line react-hooks/exhaustive-deps
  const cancel = useMemo<Plot.PlotOptions>(() => ({
    ...base, height: 140, y: { label: 'Cancelled %', grid: true, zero: true },
    marks: [Plot.rectY(days.filter((d) => d.cancel_pct != null), { x: 'date', interval: 'day', y: 'cancel_pct', fill: p.orange, tip: true, title: (d) => `${d.service_date}\nCancelled ${fmtRate(d.cancel_rate)} (${d.trips_cancelled} of ${d.trips_scheduled})`, insetLeft: 1, insetRight: 1 }), Plot.ruleY([0])],
  }), [days, p]) // eslint-disable-line react-hooks/exhaustive-deps
  const table = { head: ['Date', 'On time', 'Cancelled', 'n', 'Coverage'], rows: days.map((d) => [d.service_date, fmtPct(d.on_time_pct), fmtRate(d.cancel_rate), d.n, fmtRate(d.coverage)]) }
  const ctable = { head: ['Date', 'Cancelled', 'Scheduled'], rows: days.map((d) => [d.service_date, fmtRate(d.cancel_rate), d.trips_scheduled]) }
  return (
    <div className="space-y-3">
      <ChartCard title="Daily on-time %" label={`Daily on-time percentage for ${days.length} days`} options={onTime} table={table}
        caption={<><span className="inline-block h-2 w-2 rounded-full align-middle" style={{ background: p.blue }} /> On-time % per day. <span className="inline-block h-3 w-1.5 align-middle opacity-60" style={{ background: p.muted }} /> Grey bar: collector was down for part of that day (coverage under 95%), so the day is incomplete, not good service. Gaps in the line: no data.</>} />
      <ChartCard title="Daily cancellations" label={`Daily cancellation rate for ${days.length} days`} options={cancel} table={ctable}
        caption={<><span className="inline-block h-2 w-3 align-middle" style={{ background: p.orange }} /> Share of scheduled trips cancelled that day.</>} />
    </div>
  )
}

function TripList({ routeId, meta }: { routeId: string; meta: Meta }) {
  const dates = [...meta.timeline_dates].sort().reverse()
  const [date, setDate] = useState(dates[0])
  const q = useQuery({ queryKey: ['trips', date, routeId], queryFn: () => getTrips(date, routeId), enabled: !!date })
  return (
    <section className="space-y-2">
      <h2 className="font-semibold">Trips on a single day</h2>
      <p className="text-sm text-slate-600 dark:text-slate-400">Per-trip detail is kept for the last {meta.timeline_days} days; {meta.data_start && <>route statistics above go back to {fmtDate(meta.data_start)}.</>}</p>
      {dates.length === 0 ? <Empty>No per-trip timelines are published yet.</Empty> : (
        <>
          <label className="text-sm">Date{' '}
            <select value={date} onChange={(e) => setDate(e.target.value)} className="rounded border border-slate-300 bg-transparent px-2 py-1 dark:border-slate-700">
              {dates.map((d) => <option key={d} value={d} className="text-slate-900">{fmtDate(d)}</option>)}
            </select>
          </label>
          <Status q={q} h="h-24" notFound={`No trip data for this route on ${fmtDate(date)}. The route may not have run, or the collector was down.`}>
            {(f) => f.trips.length === 0 ? <Empty>No trips were recorded for this route on {fmtDate(date)}.</Empty> : (
              <ul className="grid gap-1 text-sm sm:grid-cols-2">
                {[...f.trips].sort((a, b) => (a.first_scheduled_secs ?? Infinity) - (b.first_scheduled_secs ?? Infinity)).map((t) => (
                  <li key={t.trip_id}>
                    <Link to={`/trip/${date}/${encodeURIComponent(routeId)}/${encodeURIComponent(t.trip_id)}`} className="flex justify-between gap-2 rounded border border-slate-200 px-2 py-1.5 dark:border-slate-800">
                      <span>{fmtClock(t.first_scheduled_secs)} → {t.headsign ?? 'unknown'}</span>
                      <span className={`tabular-nums ${t.cancelled ? 'font-semibold text-orange-700 dark:text-orange-400' : ''}`}>{t.cancelled ? 'Cancelled' : `final ${fmtDelay(t.final_delay_secs)}`}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </Status>
        </>
      )}
    </section>
  )
}

function Scorecard({ file, meta }: { file: RouteFile; meta: Meta }) {
  const [win, setWin] = useState<WindowKey>('28d')
  const sc = file.windows[win]
  const s: Stats = sc.overall
  // Same rule as the export's in_feed: scheduled, but never once in the realtime feed (e.g. LRT).
  const inFeed = file.daily.some((d) => d.trips_observed + d.trips_cancelled + d.n_low_conf > 0)
  return (
    <>
      <header className="space-y-3">
        <div className="flex flex-wrap items-center gap-3">
          <RouteBadge route={file.route} />
          <h1 className="text-2xl font-bold">{file.route.long_name ?? `Route ${file.route.route_id}`}</h1>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <Toggle label="Time window" value={win} onChange={setWin} options={WINDOWS} />
          <span className="text-sm text-slate-600 dark:text-slate-400">{fmtDate(sc.from)} – {fmtDate(sc.to)}</span>
        </div>
      </header>
      {!inFeed ? (
        <Empty>This route is not in Edmonton Transit’s realtime feed, so we can’t measure it. That says nothing about how reliable it is: its trips are scheduled, but the feed has never reported on them.</Empty>
      ) : s.n === 0 ? (
        <Empty>No arrivals were observed for this route in this period, so there are no statistics to show (not zero: unknown). It may be new, rerouted or not yet seen in the feed.</Empty>
      ) : (
        <>
          <Tiles tiles={statsToTiles(s)} />
          <StatsNote s={s} />
          <HeatGrid file={file} win={win} meta={meta} />
          <DailyCharts file={file} win={win} />
        </>
      )}
      {inFeed && <TripList routeId={file.route.route_id} meta={meta} />}
    </>
  )
}

/** A route in routes.json without a route file simply has no observations yet (last28 is null). */
function RouteMissing({ id }: { id: string }) {
  const known = useQuery({ queryKey: ['routes'], queryFn: getRoutes }).data?.some((r) => r.route_id === id)
  return known ? <>No arrivals observed yet for route {id}.</> : <>No route “{id}” in the data. <Link to="/">Search for a route</Link>.</>
}

export default function RouteView() {
  const { routeId = '' } = useParams()
  const file = useQuery({ queryKey: ['route', routeId], queryFn: () => getRoute(routeId) })
  const meta = useQuery({ queryKey: ['meta'], queryFn: getMeta })
  return (
    <Status q={file} h="h-96" notFound={<RouteMissing id={routeId} />}>
      {(f) => <Status q={meta}>{(m) => <Scorecard key={routeId} file={f} meta={m} />}</Status>}
    </Status>
  )
}
