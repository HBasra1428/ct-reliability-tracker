import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useParams } from 'react-router-dom'
import * as Plot from '@observablehq/plot'
import { getMeta, getRoutes, getStopIndex, getTrips } from '../data/client'
import { ChartCard } from '../components/PlotFigure'
import { Empty, Status, routeFor } from '../components/ui'
import { usePalette } from '../lib/colors'
import { unpack } from '../lib/columnar'
import { fmtClock, fmtDate, fmtDelay } from '../lib/format'
import { tripStory } from '../lib/story'

export default function TripView() {
  const { serviceDate = '', routeId = '', tripId = '' } = useParams()
  const p = usePalette()
  const trips = useQuery({ queryKey: ['trips', serviceDate, routeId], queryFn: () => getTrips(serviceDate, routeId) })
  const stops = useQuery({ queryKey: ['stopIndex'], queryFn: getStopIndex })
  const meta = useQuery({ queryKey: ['meta'], queryFn: getMeta })
  const routes = useQuery({ queryKey: ['routes'], queryFn: getRoutes })
  const names = useMemo(() => new Map((stops.data ?? []).map((s) => [s.stop_id, s.name])), [stops.data])
  const name = (id: string | null) => (id ? names.get(id) ?? `stop ${id}` : 'an unknown stop')
  const trip = trips.data?.trips.find((t) => t.trip_id === tripId)
  const pts = useMemo(() => (trip ? unpack(trip.stops).map((s, i) => ({ ...s, i: i + 1, name: name(s.stopId), mins: s.delay == null ? null : s.delay / 60 })) : []), [trip, names]) // eslint-disable-line react-hooks/exhaustive-deps
  const win = meta.data?.on_time_window
  const options = useMemo<Plot.PlotOptions>(() => ({
    x: { label: 'Stop order →', tickFormat: 'd', ticks: Math.min(pts.length, 12) }, y: { label: 'Delay (min)', grid: true }, marginLeft: 44, height: 300,
    marks: [
      Plot.rectY([{}], { y1: (win?.min_secs ?? -60) / 60, y2: (win?.max_secs ?? 300) / 60, fill: p.blue, fillOpacity: 0.1 }),
      Plot.ruleY([0], { strokeOpacity: 0.5 }),
      Plot.line(pts.filter((d) => d.mins != null), { x: 'i', y: 'mins', stroke: p.blue, strokeWidth: 2 }),
      Plot.dot(pts.filter((d) => d.mins != null), { x: 'i', y: 'mins', r: 4, stroke: p.blue, strokeWidth: 2, fill: (d) => (d.lowConf ? 'transparent' : p.blue), tip: true, title: (d) => `${d.i}. ${d.name}\nscheduled ${fmtClock(d.schedSecs)}\ndelay ${fmtDelay(d.delay)}${d.lowConf ? '\nlow confidence (prediction made long before arrival)' : ''}` }),
      Plot.dot(pts.filter((d) => d.skipped), { x: 'i', y: 0, symbol: 'times', r: 6, stroke: p.orange, strokeWidth: 2, tip: true, title: (d) => `${d.i}. ${d.name}\nstop skipped` }),
    ],
  }), [pts, p, win])
  return (
    <Status q={trips} h="h-96" notFound={<>No per-trip data for this route on {fmtDate(serviceDate)}. <Status q={meta}>{(m) => <>Trip detail is kept for the last {m.timeline_days} days.{m.data_start && <> Route statistics go back to {fmtDate(m.data_start)}.</>}</>}</Status> <Link to={`/route/${encodeURIComponent(routeId)}`}>Back to the route</Link>.</>}>
      {(f) => !trip ? <Empty>Trip {tripId} isn’t in this day’s file. <Link to={`/route/${encodeURIComponent(routeId)}`}>Back to the route</Link>.</Empty> : (
        <>
          <header className="space-y-1">
            <p className="text-sm"><Link to={`/route/${encodeURIComponent(routeId)}`}>← Route {routeFor(f.route, routes.data).short_name ?? f.route}</Link></p>
            <h1 className="text-2xl font-bold">{fmtClock(trip.first_scheduled_secs)} to {trip.headsign ?? 'unknown destination'}</h1>
            <p className="text-sm text-slate-600 dark:text-slate-400">{fmtDate(f.service_date)} · trip {trip.trip_id}</p>
          </header>
          {trip.cancelled ? (
            <Empty>This trip was cancelled, so there are no stop times to chart.</Empty>
          ) : pts.length === 0 ? <Empty>No stops were observed for this trip.</Empty> : (
            <>
              <p className="text-lg">{tripStory(pts, name)}</p>
              <ChartCard title="Delay along the route" label={`Delay at each of ${pts.length} stops; ${tripStory(pts, name)}`} options={options}
                caption="Shaded band = on time. Hollow dots = low-confidence prediction (made long before arrival). × = stop skipped. Hover or tap a dot for the stop."
                table={{ head: ['#', 'Stop', 'Scheduled', 'Delay', 'Updates', 'Note'], rows: pts.map((d) => [d.i, d.name, fmtClock(d.schedSecs), d.skipped ? 'skipped' : fmtDelay(d.delay), d.nUpdates, d.lowConf ? 'low confidence' : '']) }} />
            </>
          )}
        </>
      )}
    </Status>
  )
}
