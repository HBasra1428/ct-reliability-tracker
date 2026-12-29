import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useParams } from 'react-router-dom'
import * as Plot from '@observablehq/plot'
import { getMeta, getRoutes, getStopIndex, getTrips } from '../data/client'
import { ChartCard } from '../components/PlotFigure'
import { Empty, Status, routeFor } from '../components/ui'
import { plate, usePalette } from '../lib/colors'
import { unpack } from '../lib/columnar'
import { destination, fmtClock, fmtDate, fmtDelay, routeLabel } from '../lib/format'
import { tripStory } from '../lib/story'
import { useTitle } from '../lib/title'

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
  useTitle(trip && `Route ${routeLabel(routeFor(routeId, routes.data))}, ${fmtClock(trip.first_scheduled_secs)}, ${fmtDate(serviceDate)}`)
  const win = meta.data?.on_time_window
  const options = useMemo<Plot.PlotOptions>(() => ({
    x: { label: 'Stop order →', labelOffset: 40, tickFormat: 'd', ticks: Math.min(pts.length, window.innerWidth < 500 ? 6 : 12) }, y: { label: 'Delay (min)', grid: true }, marginLeft: 44, marginBottom: 46, height: 320,
    marks: [
      Plot.rectY([{}], { y1: (win?.min_secs ?? -60) / 60, y2: (win?.max_secs ?? 300) / 60, fill: p.ontime, fillOpacity: 0.1 }),
      Plot.ruleY([0], { strokeOpacity: 0.5 }),
      Plot.line(pts.filter((d) => d.mins != null), { x: 'i', y: 'mins', stroke: p.ontime, strokeWidth: 2 }),
      Plot.dot(pts.filter((d) => d.mins != null), { x: 'i', y: 'mins', r: 4, stroke: p.ontime, strokeWidth: 2, fill: (d) => (d.lowConf ? 'transparent' : p.ontime), tip: true, title: (d) => `${d.i}. ${d.name}\nscheduled ${fmtClock(d.schedSecs)}\ndelay ${fmtDelay(d.delay)}${d.lowConf ? '\nlow confidence (prediction made long before arrival)' : ''}` }),
      Plot.dot(pts.filter((d) => d.skipped), { x: 'i', y: 0, symbol: 'times', r: 6, stroke: p.cancel, strokeWidth: 2, tip: true, title: (d) => `${d.i}. ${d.name}\nstop skipped` }),
    ],
  }), [pts, p, win])
  return (
    trips.data && trip ? (
      <>
        <header style={plate(routeFor(routeId, routes.data).color)}>
          <div className="wrap space-y-4 py-8 sm:py-12">
            <p className="text-xl font-bold"><Link to={`/route/${encodeURIComponent(routeId)}?date=${serviceDate}`}>All route {routeLabel(routeFor(routeId, routes.data))} trips</Link></p>
            <h1 className="text-[clamp(2.5rem,7vw,5.5rem)] leading-[.95]">{fmtClock(trip.first_scheduled_secs)} to {destination(trip.headsign, routeLabel(routeFor(routeId, routes.data))) ?? 'unknown destination'}</h1>
            <p className="text-xl font-bold">{fmtDate(trips.data.service_date)}</p>
          </div>
        </header>
        <div className="wrap space-y-14 pt-10">
          {trip.cancelled ? <Empty>This trip was cancelled, so there are no stop times to chart.</Empty>
            : pts.length === 0 ? <Empty>No stops were observed for this trip.</Empty> : (
              <>
                <p className="max-w-[32ch] text-3xl leading-tight font-bold text-balance sm:text-4xl">{tripStory(pts, name)}</p>
                <ChartCard title="Delay at each stop" label={`Delay at each of ${pts.length} stops; ${tripStory(pts, name)}`} options={options}
                  caption="The shaded band is on time. A hollow dot is a prediction made long before the bus arrived, so it is less certain. A cross is a stop the bus skipped."
                  table={{ head: ['#', 'Stop', 'Scheduled', 'Delay', 'Updates', 'Note'], rows: pts.map((d) => [d.i, d.name, fmtClock(d.schedSecs), d.skipped ? 'skipped' : fmtDelay(d.delay), d.nUpdates, d.lowConf ? 'low confidence' : '']) }} />
              </>
            )}
        </div>
      </>
    ) : (
      <div className="wrap py-10">
        <Status q={trips} h="h-96" notFound={<>No per-trip data for this route on {fmtDate(serviceDate)}. <Status q={meta}>{(m) => <>Trip detail is kept for the last {m.timeline_days} days.{m.data_start && <> Route statistics go back to {fmtDate(m.data_start)}.</>}</>}</Status> <Link to={`/route/${encodeURIComponent(routeId)}`}>Back to the route</Link>.</>}>
          {() => <Empty>Trip {tripId} isn’t in this day’s file. <Link to={`/route/${encodeURIComponent(routeId)}`}>Back to the route</Link>.</Empty>}
        </Status>
      </div>
    )
  )
}
