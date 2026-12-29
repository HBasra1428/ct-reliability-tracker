import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import * as Plot from '@observablehq/plot'
import { getMeta, getRoute, getRoutes, getTrips } from '../data/client'
import type { Meta, RouteFile, Stats, WindowKey } from '../data/contract'
import { ChartCard } from '../components/PlotFigure'
import { Empty, Figures, Hundred, Status, StatsNote, Strip, StripKey, Toggle } from '../components/ui'
import { plate, usePalette } from '../lib/colors'
import { destination, fmtBandTime, fmtClock, fmtDate, fmtDelay, fmtInt, fmtPct, fmtRate, places, routeLabel } from '../lib/format'
import { MIN_OBS, fillDays, per100 } from '../lib/stats'
import { useTitle } from '../lib/title'

const WINDOWS = [{ v: '7d' as const, label: '7 days' }, { v: '28d' as const, label: '28 days' }, { v: '90d' as const, label: '90 days' }]

const DAYS = ['Weekdays', 'Weekends']

/** The slots a rider should plan around: worst and best with enough arrivals to mean something. */
function Extremes({ file, win, meta }: { file: RouteFile; win: WindowKey; meta: Meta }) {
  const slots = file.windows[win].by_band.filter((x) => x.n >= MIN_OBS && x.on_time_pct != null).sort((a, b) => a.on_time_pct! - b.on_time_pct!)
  if (slots.length < 2) return null
  const line = (label: string, x: (typeof slots)[number]) => {
    const b = meta.time_bands.find((t) => t.id === x.time_band)
    return (
      <div className="border-t-4 border-ink pt-3">
        <dt className="font-bold text-soft">{label}</dt>
        <dd className="text-2xl leading-tight font-black">{DAYS[x.day_type]}, {b?.label ?? 'other'}</dd>
        <dd>{per100(x)?.on} in 100 on time{b && <>, {fmtBandTime(b.start)} to {fmtBandTime(b.end)}</>}</dd>
      </div>
    )
  }
  return <dl className="grid gap-6 sm:grid-cols-2">{line('Least reliable', slots[0])}{line('Most reliable', slots[slots.length - 1])}</dl>
}

function TimeOfDay({ file, win, meta }: { file: RouteFile; win: WindowKey; meta: Meta }) {
  const cell = (dt: number, b: number) => file.windows[win].by_band.find((x) => x.day_type === dt && x.time_band === b)
  return (
    <section className="space-y-6">
      <h2 className="text-3xl sm:text-4xl">By time of day</h2>
      <StripKey />
      <table className="block w-full md:table">
        <thead className="hidden md:table-header-group"><tr className="text-left text-xl"><td />{DAYS.map((d) => <th key={d} scope="col" className="pb-2 pl-6 font-bold">{d}</th>)}</tr></thead>
        <tbody className="block md:table-row-group">
          {meta.time_bands.map((b) => (
            <tr key={b.id} className="block border-t border-line py-4 md:table-row md:py-0">
              <th scope="row" className="block text-left leading-tight font-bold md:table-cell md:w-44 md:py-4 md:align-top"><span className="text-xl">{b.label}</span> <span className="font-normal text-soft md:block">{fmtBandTime(b.start)}–{fmtBandTime(b.end)}</span></th>
              {[0, 1].map((dt) => {
                const c = cell(dt, b.id)
                return (
                  <td key={dt} className="mt-3 block md:mt-0 md:table-cell md:py-4 md:pl-6 md:align-top">
                    <span className="text-sm font-bold md:hidden">{DAYS[dt]}</span>
                    {!c || c.n === 0 || c.on_time_pct == null ? <span className="hatch flex h-9 items-center"><span className="bg-ground pr-3 text-soft">No arrivals recorded</span></span>
                      : <><Strip s={c} tall /><span className="text-sm text-soft">{fmtInt(c.n)} arrivals</span></>}
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}

function DailyCharts({ file, win }: { file: RouteFile; win: WindowKey }) {
  const p = usePalette()
  const sc = file.windows[win]
  const days = useMemo(() => file.daily.filter((d) => d.service_date >= sc.from && d.service_date <= sc.to).map((d) => ({ ...d, date: new Date(d.service_date + 'T00:00:00Z'), low: d.coverage != null && d.coverage < 95, cancel_pct: d.cancel_rate })), [file, sc])
  const lowDays = days.filter((d) => d.low)
  const base = { x: { type: 'utc' as const, label: null }, marginLeft: 44, marginBottom: 40, height: 280 }
  const onTime = useMemo<Plot.PlotOptions>(() => ({
    ...base, y: { domain: [0, 100], label: 'On time %', grid: true },
    marks: [
      Plot.ruleX(lowDays, { x: 'date', stroke: p.muted, strokeOpacity: 0.4, strokeWidth: 6 }),
      Plot.line(fillDays(days), { x: 'date', y: 'on_time_pct', stroke: p.ontime, strokeWidth: 2 }),
      Plot.dot(days, { x: 'date', y: 'on_time_pct', fill: p.ontime, r: 2.5, tip: true, title: (d) => `${d.service_date}\nOn time ${fmtPct(d.on_time_pct)}\nn = ${d.n}\nCoverage ${fmtRate(d.coverage)}` }),
    ],
  }), [days, lowDays, p]) // eslint-disable-line react-hooks/exhaustive-deps
  const cancel = useMemo<Plot.PlotOptions>(() => ({
    ...base, height: 180, y: { label: 'Cancelled %', grid: true, zero: true },
    marks: [Plot.rectY(days.filter((d) => d.cancel_pct != null), { x: 'date', interval: 'day', y: 'cancel_pct', fill: p.cancel, tip: true, title: (d) => `${d.service_date}\nCancelled ${fmtRate(d.cancel_rate)} (${d.trips_cancelled} of ${d.trips_scheduled})`, insetLeft: 1, insetRight: 1 }), Plot.ruleY([0])],
  }), [days, p]) // eslint-disable-line react-hooks/exhaustive-deps
  const cancelled = days.reduce((a, d) => a + d.trips_cancelled, 0)
  const table = { head: ['Date', 'On time', 'Cancelled', 'n', 'Coverage'], rows: days.map((d) => [d.service_date, fmtPct(d.on_time_pct), fmtRate(d.cancel_rate), d.n, fmtRate(d.coverage)]) }
  const ctable = { head: ['Date', 'Cancelled', 'Scheduled'], rows: days.map((d) => [d.service_date, fmtRate(d.cancel_rate), d.trips_scheduled]) }
  return (
    <div className="space-y-16">
      <ChartCard title="Day by day" label={`Daily on-time percentage for ${days.length} days`} options={onTime} table={table}
        caption="Share of arrivals on time each day. On days with a grey bar our collector was down for part of the day. A gap in the line means no data." />
      {/* An all-zero bar chart has no scale to draw, so it would show full bars. */}
      {cancelled > 0 && <ChartCard title="Cancelled trips by day" label={`Daily cancellation rate for ${days.length} days`} options={cancel} table={ctable}
        caption="Share of scheduled trips cancelled that day." />}
    </div>
  )
}

function TripList({ routeId, label, meta }: { routeId: string; label: string; meta: Meta }) {
  const dates = [...meta.timeline_dates].sort().reverse()
  // In the address, so Back from a trip returns to the same day.
  const [params, setParams] = useSearchParams()
  const date = dates.find((d) => d === params.get('date')) ?? dates[0]
  const q = useQuery({ queryKey: ['trips', date, routeId], queryFn: () => getTrips(date, routeId), enabled: !!date })
  return (
    <section className="space-y-6">
      <h2 className="text-3xl sm:text-4xl">Trips on one day</h2>
      <p className="max-w-prose text-soft">Pick a trip to see its delay at every stop. Single trips are kept for {meta.timeline_days} days. “Not recorded” means the bus had not got that far when this page was updated, or our collector was down.</p>
      {dates.length === 0 ? <Empty>No single trips are published yet.</Empty> : (
        <>
          <label className="block font-bold">Date{' '}
            <select value={date} onChange={(e) => setParams({ date: e.target.value }, { replace: true })} className="ml-1 h-11 border-2 border-ink bg-ground px-3">
              {dates.map((d) => <option key={d} value={d}>{fmtDate(d)}</option>)}
            </select>
          </label>
          <Status q={q} h="h-24" notFound={`No trip data for this route on ${fmtDate(date)}. The route may not have run, or the collector was down.`}>
            {(f) => f.trips.length === 0 ? <Empty>No trips were recorded for this route on {fmtDate(date)}.</Empty> : (
              <ul className="gap-x-12 border-t-4 border-ink md:columns-2">
                {[...f.trips].sort((a, b) => (a.first_scheduled_secs ?? Infinity) - (b.first_scheduled_secs ?? Infinity)).map((t) => (
                  <li key={t.trip_id} className="break-inside-avoid border-b border-line">
                    <Link to={`/trip/${date}/${encodeURIComponent(routeId)}/${encodeURIComponent(t.trip_id)}`} className="grid min-h-12 grid-cols-[6rem_1fr_auto] items-center gap-x-3 py-2 leading-tight tabular-nums no-underline hover:bg-alt">
                      <b>{fmtClock(t.first_scheduled_secs)}</b><span>{destination(t.headsign, label) ?? 'Unknown destination'}</span>
                      {t.cancelled ? <b className="bg-ink px-2 py-0.5 text-ground">Cancelled</b> 
                        : t.final_delay_secs == null ? <span className="text-soft">{t.stops.delay.some((d, i) => d != null && !t.stops.low_conf[i]) ? 'End not recorded' : 'Not recorded'}</span>
                        : <span aria-label={`arrived ${fmtDelay(t.final_delay_secs)}`}>{fmtDelay(t.final_delay_secs)}</span>}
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
  const label = routeLabel(file.route)
  const name = file.route.long_name
  const own = name?.startsWith(label) ?? false // "Capital Line" already says "Capital"
  useTitle(own ? name! : `Route ${label}${name ? `, ${name}` : ''}`)
  const stops = own ? [] : places(name)
  return (
    <>
      <header style={plate(file.route.color)}>
        <h1 className="wrap flex flex-wrap items-center gap-x-10 gap-y-4 py-8 sm:py-12">
          <span className="sr-only">Route </span>
          <span className={`leading-[.8] tracking-tighter tabular-nums ${label.length > 4 ? 'text-[clamp(4rem,12vw,9rem)]' : 'text-[clamp(7rem,20vw,15rem)]'}`}><span className="inline-block translate-y-[.06em]">{own ? name : label}</span></span>
          <span className="text-[clamp(1.6rem,4vw,3.25rem)] leading-[1.05] font-extrabold">{stops.map((x) => <span key={x} className="block">{x}</span>)}</span>
        </h1>
      </header>
      <div className="wrap space-y-20 pt-10">
        {!inFeed ? (
          <Empty>This route is not in Edmonton Transit’s realtime feed, so we can’t measure it. That says nothing about how reliable it is: its trips are scheduled, but the feed has never reported on them.</Empty>
        ) : (
          <>
            <section className="space-y-10">
              <div className="flex flex-wrap items-center gap-x-5 gap-y-3">
                <Toggle label="Time window" value={win} onChange={setWin} options={WINDOWS} />
                <span className="text-soft">{fmtDate(sc.from)} to {fmtDate(sc.to)}</span>
              </div>
              {s.n === 0 ? <Empty>No arrivals were observed for this route in this period, so there are no statistics to show (not zero: unknown). It may be new, rerouted or not yet seen in the feed.</Empty> : (
                <>
                  <div className="grid items-start gap-x-16 gap-y-8 lg:grid-cols-[2fr_3fr] lg:grid-rows-[auto_1fr]">
                    <h2 className="text-4xl sm:text-5xl">On time {per100(s)?.on} times in 100</h2>
                    <div className="lg:col-start-2 lg:row-span-2 lg:row-start-1"><Hundred s={s} /></div>
                    <Extremes file={file} win={win} meta={meta} />
                  </div>
                  <StatsNote s={s} />
                </>
              )}
            </section>
            {s.n > 0 && (
              <>
                <TimeOfDay file={file} win={win} meta={meta} />
                <section className="space-y-6"><h2 className="text-3xl sm:text-4xl">Delays and cancelled trips</h2><Figures s={s} /></section>
                <DailyCharts file={file} win={win} />
              </>
            )}
            <TripList routeId={file.route.route_id} label={label} meta={meta} />
          </>
        )}
      </div>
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
    file.data && meta.data ? <Scorecard key={routeId} file={file.data} meta={meta.data} />
      : <div className="wrap py-10"><Status q={file} h="h-96" notFound={<RouteMissing id={routeId} />}>{() => <Status q={meta} h="h-96">{() => null}</Status>}</Status></div>
  )
}
