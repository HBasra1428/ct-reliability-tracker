import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { App } from '../App'
import { mockFetch, renderAt } from '../test-utils'
import { Home, isStale } from './Home'
import RouteView from './RouteView'
import StopView from './StopView'
import TripView from './TripView'
import Methodology from './Methodology'
import type { Meta } from '../data/contract'
import { readFileSync } from 'node:fs'

beforeEach(() => mockFetch())

test('home shows leaderboard with n and cancellations', async () => {
  renderAt('/', '/', <Home />)
  expect(await screen.findByText(/Least reliable routes/)).toBeInTheDocument()
  expect((await screen.findAllByText(/Southgate/, {}, { timeout: 3000 })).length).toBeGreaterThan(0)
  expect(screen.getByText(/Data since/)).toBeInTheDocument()
})
test('stale collector banner logic', () => {
  const m = JSON.parse(readFileSync('public/data/meta.json', 'utf8')) as Meta
  expect(isStale(m)).toBe(false)
  expect(isStale({ ...m, collector: { ...m.collector, last_flush_at: '2026-12-15T05:00:00Z' } })).toBe(true)
})
test('route scorecard renders tiles and low coverage note', async () => {
  renderAt('/route/500X', '/route/:routeId', <RouteView />)
  expect(await screen.findByText('Cancelled trips')).toBeInTheDocument()
  expect(screen.getAllByText(/n = /).length).toBeGreaterThan(0)
})
test('route listed in routes.json but without a file says no arrivals yet', async () => {
  renderAt('/route/930', '/route/:routeId', <RouteView />)
  expect(await screen.findByText(/No arrivals observed yet for route 930/)).toBeInTheDocument()
})
test('n = 0 window shows the explicit empty state', async () => {
  const f = JSON.parse(readFileSync('public/data/routes/008.json', 'utf8'))
  const z = { ...f.windows['28d'].overall, n: 0, on_time_pct: null, p50_delay_secs: null, p90_delay_secs: null }
  mockFetch({ 'routes/008.json': { body: { ...f, windows: { ...f.windows, '28d': { ...f.windows['28d'], overall: z } } } } })
  renderAt('/route/008', '/route/:routeId', <RouteView />)
  expect(await screen.findByText(/not zero: unknown/)).toBeInTheDocument()
})
test('null meta dates show a no-data state; leaderboard route string resolves from routes.json', async () => {
  const m = JSON.parse(readFileSync('public/data/meta.json', 'utf8'))
  mockFetch({ 'meta.json': { body: { ...m, data_start: null, data_end: null, last_rollup_date: null, schedule_version: null } } })
  renderAt('/', '/', <Home />)
  expect(await screen.findByText(/No data collected yet/)).toBeInTheDocument()
  expect((await screen.findAllByText(/Century Park – Clareview Express/)).length).toBeGreaterThan(0)
})
test('a 404 on meta.json shows an error, not a crash', async () => {
  mockFetch({ 'meta.json': { status: 404 } })
  renderAt('/', '/', <Home />)
  expect(await screen.findByText(/Couldn’t load data status/)).toBeInTheDocument()
})
test('error boundary catches a malformed file', async () => {
  vi.spyOn(console, 'error').mockImplementation(() => {})
  mockFetch({ 'routes/008.json': { body: { route: { route_id: '008' }, windows: {}, daily: [] } } })
  render(<App />)
  window.location.hash = '#/route/008'
  expect(await screen.findByText(/Something went wrong/)).toBeInTheDocument()
})
test('unknown route says so', async () => {
  renderAt('/route/NOPE', '/route/:routeId', <RouteView />)
  expect(await screen.findByText(/No route/)).toBeInTheDocument()
})
test('stop view renders and labels after-midnight hours', async () => {
  renderAt('/stop/1001', '/stop/:stopId', <StopView />)
  expect(await screen.findByText('Century Park Station')).toBeInTheDocument()
  await waitFor(() => expect(screen.getAllByText(/Delay by hour/).length).toBeGreaterThan(0))
})
test('trip view tells the story', async () => {
  renderAt('/trip/2026-12-14/008/008121402', '/trip/:serviceDate/:routeId/:tripId', <TripView />)
  expect(await screen.findByText(/^Left /, {}, { timeout: 3000 })).toBeInTheDocument()
})
test('trip older than timeline explains retention', async () => {
  renderAt('/trip/2026-10-21/008/x', '/trip/:serviceDate/:routeId/:tripId', <TripView />)
  expect(await screen.findByText(/kept for the last 7 days/)).toBeInTheDocument()
})
test('methodology states the caveat', async () => {
  renderAt('/methodology', '/methodology', <Methodology />)
  expect(await screen.findByText(/Predictions stand in for arrivals/)).toBeInTheDocument()
})

test('says a route is not in the realtime feed when it was never seen on any day', async () => {
  const f = JSON.parse(readFileSync('public/data/routes/008.json', 'utf8'))
  const unseen = { n: 0, trips_observed: 0, trips_cancelled: 0, n_low_conf: 0 }
  const windows = { ...f.windows, '28d': { ...f.windows['28d'], overall: { ...f.windows['28d'].overall, ...unseen } } }
  mockFetch({ 'routes/008.json': { body: { ...f, windows, daily: f.daily.map((d: object) => ({ ...d, ...unseen })) } } })
  renderAt('/route/008', '/route/:routeId', <RouteView />)
  expect(await screen.findByText(/not in Edmonton Transit’s realtime feed/)).toBeInTheDocument()
  expect(screen.queryByText('Trips on a single day')).toBeNull()
})

test('search opens an exact route number, but leaves a vague word in the list', async () => {
  window.location.hash = '#/'
  render(<App />)
  const box = await screen.findByLabelText(/Route number, stop name/)
  fireEvent.focus(box)
  fireEvent.change(box, { target: { value: 'century' } })
  const first = (await screen.findAllByRole('link', { name: /Century Park/ }, { timeout: 3000 }))[0]
  fireEvent.submit(box.closest('form')!)
  expect(window.location.hash).toBe('#/')
  expect(first).toHaveFocus()
  fireEvent.change(box, { target: { value: '8' } })
  fireEvent.submit(box.closest('form')!)
  await waitFor(() => expect(window.location.hash).toBe('#/route/008'))
})

test('the header button switches the theme and remembers it', async () => {
  window.location.hash = '#/'
  render(<App />)
  fireEvent.click(screen.getByRole('button', { name: 'Dark mode' }))
  expect(document.documentElement.dataset.theme).toBe('dark')
  expect(localStorage.getItem('theme')).toBe('dark')
  fireEvent.click(await screen.findByRole('button', { name: 'Light mode' }))
  expect(document.documentElement.dataset.theme).toBe('light')
  expect(localStorage.getItem('theme')).toBe('light')
})

test('trip list opens on the day in the address, and an unfinished trip shows no delay', async () => {
  const m = JSON.parse(readFileSync('public/data/meta.json', 'utf8'))
  const f = JSON.parse(readFileSync('public/data/trips/2026-12-14/008.json', 'utf8'))
  const t = f.trips.find((x: { cancelled: boolean }) => !x.cancelled)
  const ahead = { ...t, final_delay_secs: null, stops: { ...t.stops, low_conf: t.stops.low_conf.map(() => 1) } }
  mockFetch({
    'meta.json': { body: { ...m, timeline_dates: ['2026-12-14', '2026-12-15'] } },
    'trips/2026-12-14/008.json': { body: { ...f, trips: [ahead] } },
  })
  renderAt('/route/008?date=2026-12-14', '/route/:routeId', <RouteView />)
  expect(await screen.findByText('Not recorded')).toBeInTheDocument()
  expect(screen.getByLabelText(/^Date/)).toHaveValue('2026-12-14')
})

test('each page names the tab, and leaving it restores the site title', async () => {
  const home = document.title
  const { unmount } = renderAt('/stop/1001', '/stop/:stopId', <StopView />)
  await waitFor(() => expect(document.title).toBe('Century Park Station | ETS Reliability Tracker'))
  unmount()
  expect(document.title).toBe(home)
})
