import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useParams } from 'react-router-dom'
import * as Plot from '@observablehq/plot'
import { getMeta, getRoutes, getStop } from '../data/client'
import type { HourStats, StopFile } from '../data/contract'
import { ChartCard } from '../components/PlotFigure'
import { Search } from '../components/Search'
import { Empty, Status, Toggle } from '../components/ui'
import { usePalette } from '../lib/colors'
import { fmtDelay, fmtHour, fmtPct } from '../lib/format'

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
      Plot.rectY([{}], { y1: win.min / 60, y2: win.max / 60, fill: p.blue, fillOpacity: 0.1 }),
      Plot.ruleY([0], { strokeOpacity: 0.5 }),
      Plot.ruleX(rows, { x: 'label', y1: 'p10m', y2: 'p90m', stroke: p.blue }),
      Plot.barY(rows, { x: 'label', y1: 'p25m', y2: 'p75m', fill: p.blue, fillOpacity: 0.55, stroke: p.blue }),
      Plot.tickY(rows, { x: 'label', y: 'p50m', stroke: p.blue, strokeWidth: 3, tip: true, title: (d: HourStats) => `${fmtHour(d.hour)}\nmedian ${fmtDelay(d.p50)}\np25–p75 ${fmtDelay(d.p25)} to ${fmtDelay(d.p75)}\np10–p90 ${fmtDelay(d.p10)} to ${fmtDelay(d.p90)}\nn = ${d.n}` }),
    ],
  }), [rows, p, win]) // eslint-disable-line react-hooks/exhaustive-deps
  const bars = useMemo<Plot.PlotOptions>(() => ({
    x, y: { domain: [0, 100], label: 'On time %', grid: true }, marginLeft: 44, marginBottom: 50, height: 210,
    marks: [Plot.barY(rows, { x: 'label', y: 'on_time_pct', fill: p.blue, tip: true, title: (d: HourStats) => `${fmtHour(d.hour)}\nOn time ${fmtPct(d.on_time_pct)}\nn = ${d.n}` }), Plot.ruleY([0])],
  }), [rows, p]) // eslint-disable-line react-hooks/exhaustive-deps
  const thin = hours.filter((h) => h.n === 0)
  const note = thin.length > 0 && <>Not enough data for: {thin.map((h) => fmtHour(h.hour)).join(', ')}. Those hours are left blank, not zero.</>
  const table = { head: ['Hour', 'n', 'On time', 'p10', 'p25', 'median', 'p75', 'p90'], rows: hours.map((h) => [fmtHour(h.hour), h.n, h.n ? fmtPct(h.on_time_pct) : 'not enough data', fmtDelay(h.p10), fmtDelay(h.p25), fmtDelay(h.p50), fmtDelay(h.p75), fmtDelay(h.p90)]) }
  return (
    <div className="space-y-3">
      <ChartCard title="Delay by hour" label={`Delay distribution by hour at this stop on ${day}s`} options={box} table={table}
        caption={<>Box = middle half of arrivals (p25–p75), line = p10–p90, thick tick = median. Shaded band = on time. {note}</>} />
      <ChartCard title="On-time % by hour" label={`On-time percentage by hour at this stop on ${day}s`} options={bars} table={table} />
    </div>
  )
}

export default function StopView() {
  const { stopId = '' } = useParams()
  const [day, setDay] = useState<'weekday' | 'weekend'>('weekday')
  const stop = useQuery({ queryKey: ['stop', stopId], queryFn: () => getStop(stopId) })
  const routes = useQuery({ queryKey: ['routes'], queryFn: getRoutes })
  const meta = useQuery({ queryKey: ['meta'], queryFn: getMeta })
  return (
    <>
      <Search kind="stop" />
      <Status q={stop} h="h-96" notFound={<>No data for stop “{stopId}”. Only stops with at least one hour of observations are published.</>}>
        {(f) => (
          <>
            <header className="space-y-2">
              <h1 className="text-2xl font-bold">{f.stop.name}</h1>
              <p className="text-sm text-slate-600 dark:text-slate-400">{f.stop.stop_code && <>Stop #{f.stop.stop_code} · </>}Data window {f.window_start} to {f.window_end}</p>
              <Toggle label="Day type" value={day} onChange={setDay} options={[{ v: 'weekday', label: 'Weekdays' }, { v: 'weekend', label: 'Weekends' }]} />
              <p className="text-sm">Routes serving this stop:{' '}
                {f.routes.map((id, i) => <span key={id}>{i > 0 && ', '}<Link to={`/route/${encodeURIComponent(id)}`}>{routes.data?.find((r) => r.route_id === id)?.short_name ?? id}</Link></span>)}
              </p>
            </header>
            {f[day].hours.every((h) => h.n === 0) ? <Empty>No observations at this stop on {day === 'weekday' ? 'weekdays' : 'weekends'}.</Empty>
              : <Status q={meta}>{(m) => <Charts file={f} day={day} win={{ min: m.on_time_window.min_secs, max: m.on_time_window.max_secs }} />}</Status>}
          </>
        )}
      </Status>
    </>
  )
}
