import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useParams } from 'react-router-dom'
import * as Plot from '@observablehq/plot'
import { getMeta, getRoutes, getStop } from '../data/client'
import type { HourStats, StopFile } from '../data/contract'
import { ChartCard } from '../components/PlotFigure'
import { Empty, Plate, Status, Toggle, routeFor } from '../components/ui'
import { usePalette } from '../lib/colors'
import { fmtDate, fmtDelay, fmtHour, fmtPct, routeLabel } from '../lib/format'
import { useTitle } from '../lib/title'

const min = (s: number | null) => (s == null ? null : s / 60)
const axisLabel = (h: number) => (h >= 24 ? `${h - 24}*` : String(h))

function Charts({ file, day, win }: { file: StopFile; day: 'weekday' | 'weekend'; win: { min: number; max: number } }) {
  const p = usePalette()
  // Full hour range: hours the export omitted are filled as "not enough data", never dropped or zero.
  const given = file[day].hours
  const lo = Math.min(...given.map((h) => h.hour)), hi = Math.max(...given.map((h) => h.hour))
  const hours: HourStats[] = Array.from({ length: hi - lo + 1 }, (_, i) => given.find((h) => h.hour === lo + i) ?? { hour: lo + i, n: 0, on_time_pct: null, p10: null, p25: null, p50: null, p75: null, p90: null })
  const withData = hours.filter((h) => h.n > 0 && h.p50 != null)
  const domain = hours.map((h) => axisLabel(h.hour))
  const rows = withData.map((h) => ({ ...h, label: axisLabel(h.hour), p10m: min(h.p10), p25m: min(h.p25), p50m: min(h.p50), p75m: min(h.p75), p90m: min(h.p90) }))
  const x = { domain, label: 'Scheduled hour (* = after midnight)', labelOffset: 36, tickFormat: (d: string) => (window.innerWidth < 500 && domain.indexOf(d) % 2 ? '' : d) }
  const box = useMemo<Plot.PlotOptions>(() => ({
    x, y: { label: 'Delay (min)', grid: true }, marginLeft: 44, marginBottom: 50, height: 290,
    marks: [
      Plot.rectY([{}], { y1: win.min / 60, y2: win.max / 60, fill: p.ontime, fillOpacity: 0.1 }),
      Plot.ruleY([0], { strokeOpacity: 0.5 }),
      Plot.ruleX(rows, { x: 'label', y1: 'p10m', y2: 'p90m', stroke: p.ontime }),
      Plot.barY(rows, { x: 'label', y1: 'p25m', y2: 'p75m', fill: p.ontime, fillOpacity: 0.55, stroke: p.ontime }),
      Plot.tickY(rows, { x: 'label', y: 'p50m', stroke: p.ontime, strokeWidth: 3, tip: true, title: (d: HourStats) => `${fmtHour(d.hour)}\nmedian ${fmtDelay(d.p50)}\np25–p75 ${fmtDelay(d.p25)} to ${fmtDelay(d.p75)}\np10–p90 ${fmtDelay(d.p10)} to ${fmtDelay(d.p90)}\nn = ${d.n}` }),
    ],
  }), [rows, p, win]) // eslint-disable-line react-hooks/exhaustive-deps
  const bars = useMemo<Plot.PlotOptions>(() => ({
    x, y: { domain: [0, 100], label: 'On time %', grid: true }, marginLeft: 44, marginBottom: 50, height: 210,
    marks: [Plot.barY(rows, { x: 'label', y: 'on_time_pct', fill: p.ontime, tip: true, title: (d: HourStats) => `${fmtHour(d.hour)}\nOn time ${fmtPct(d.on_time_pct)}\nn = ${d.n}` }), Plot.ruleY([0])],
  }), [rows, p]) // eslint-disable-line react-hooks/exhaustive-deps
  const thin = hours.filter((h) => h.n === 0)
  const note = thin.length > 0 && <>Not enough data for {thin.map((h) => fmtHour(h.hour)).join(', ')}. Those hours are blank, which does not mean zero.</>
  const table = { head: ['Hour', 'n', 'On time', 'p10', 'p25', 'median', 'p75', 'p90'], rows: hours.map((h) => [fmtHour(h.hour), h.n, h.n ? fmtPct(h.on_time_pct) : 'not enough data', fmtDelay(h.p10), fmtDelay(h.p25), fmtDelay(h.p50), fmtDelay(h.p75), fmtDelay(h.p90)]) }
  return (
    <div className="space-y-16">
      <ChartCard title="On time by hour" label={`On-time percentage by hour at this stop on ${day}s`} options={bars} table={table} caption={note} />
      <ChartCard title="Delay by hour" label={`Delay distribution by hour at this stop on ${day}s`} options={box} table={table}
        caption="Each box holds the middle half of arrivals and its thick line is the typical one. The thin line covers 8 arrivals in 10. The shaded band is on time." />
    </div>
  )
}

export default function StopView() {
  const { stopId = '' } = useParams()
  const [day, setDay] = useState<'weekday' | 'weekend'>('weekday')
  const stop = useQuery({ queryKey: ['stop', stopId], queryFn: () => getStop(stopId) })
  const routes = useQuery({ queryKey: ['routes'], queryFn: getRoutes })
  const meta = useQuery({ queryKey: ['meta'], queryFn: getMeta })
  useTitle(stop.data?.stop.name)
  return (
    stop.data ? (
      <>
        <header className="bg-sign text-sign-ink">
          <div className="wrap space-y-6 py-8 sm:py-12">
            <h1 className="max-w-[18ch] text-[clamp(2.5rem,7vw,5.5rem)] leading-[.95]">{stop.data.stop.name}</h1>
            {stop.data.stop.stop_code && <p className="text-2xl font-bold">Stop {stop.data.stop.stop_code}</p>}
            <ul aria-label="Routes at this stop" className="flex flex-wrap gap-2">
              {stop.data.routes.map((id) => { const r = routeFor(id, routes.data); return <li key={id}><Link to={`/route/${encodeURIComponent(id)}`} aria-label={`Route ${routeLabel(r)}`} className="block no-underline active:translate-y-px"><Plate route={r} big /></Link></li> })}
            </ul>
          </div>
        </header>
        <div className="wrap space-y-12 pt-10">
          <div className="flex flex-wrap items-center gap-x-5 gap-y-3">
            <Toggle label="Day type" value={day} onChange={setDay} options={[{ v: 'weekday', label: 'Weekdays' }, { v: 'weekend', label: 'Weekends' }]} />
            <span className="text-soft">{fmtDate(stop.data.window_start)} to {fmtDate(stop.data.window_end)}</span>
          </div>
          {stop.data[day].hours.every((h) => h.n === 0) ? <Empty>No arrivals were recorded at this stop on {day === 'weekday' ? 'weekdays' : 'weekends'}.</Empty>
            : <Status q={meta}>{(m) => <Charts file={stop.data} day={day} win={{ min: m.on_time_window.min_secs, max: m.on_time_window.max_secs }} />}</Status>}
        </div>
      </>
    ) : <div className="wrap py-10"><Status q={stop} h="h-96" notFound={<>No data for stop “{stopId}”. Only stops with at least one hour of arrivals are published.</>}>{() => null}</Status></div>
  )
}
